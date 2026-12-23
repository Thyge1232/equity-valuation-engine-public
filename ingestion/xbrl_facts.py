"""Rå XBRL-fakta fra SEC's ``companyfacts``-endpoint (US-GAAP/dei).

Modulet henter/parser ``companyfacts`` og laver en eksplicit, prioriteret mapping fra
US-GAAP/dei-koncepter til modellens kernefelter. Den kanoniske fakta-JSON bruges af
``audit/source_audit.py`` som eneste kilde til XBRL-evidens for modellens felter.

Antagelser og rammer:
- Kun ``facts["us-gaap"]`` og ``facts["dei"]`` læses. Extension-tags og ukendte koncepter
  ignoreres pænt.
- ``companyfacts`` antages ikke at indeholde dimensionsmetadata eller extension-tags.
  Sammensatte felter (fx kasse + værdipapirer, gæld + leasing) er beskrevet som små,
  eksplicitte regler i ``FELT_MAPPING`` og udregnes først i ``audit/facts_matcher.py``
  (proveniensbevarende); ingestion opfinder aldrig syntetiske totalfakta.
- Rå kildfakta indeholder rå USD/antal og periode/proveniens. Konvertering til modellens
  ``mio.`` (del med 1e6) sker først i ``konverter_til_mio``/``map_felter``.
- Betalingskoncepter som ``PaymentsToAcquirePropertyPlantAndEquipment``,
  ``PaymentsForRepurchaseOfCommonStock``, ``PaymentsOfDividendsCommonStock``,
  ``PaymentsToAcquireBusinessesNetOfCashAcquired`` og ``InterestPaidNet`` rapporteres som
  positive beløb i XBRL. Modellen gemmer samme størrelse som positivt tal (mio. USD), så
  fortegnsreglen er +1 for disse felter — betalinger vendes ikke til negative.
- ``InterestPaidNet``/``InterestPaid`` er kontant betalt rente; ``InterestExpense`` er
  periodiseret rente og indgår bevidst ikke som kandidat for ``interest_paid``.
- TTM er ikke et XBRL-tag; en TTM-værdi må beregnes som ``FY + YTD_current - YTD_prior``
  og kræves aldrig som en enkelt fact.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

from audit import facts_matcher as _facts_matcher

from . import facts as fakta_kontrakt
from . import sec_client

TAXONOMIER = ("us-gaap", "dei")
ENHED_USD = "USD"
ENHED_SHARES = "shares"
VARIGHED_INTERVALLER = {
    "3M": (75, 105),
    "6M": (160, 200),
    "9M": (250, 290),
    "FY": (330, 400),
}


class XbrlError(Exception):
    """Grundfejl for XBRL-fakta."""


class XbrlHTTPError(XbrlError):
    """Uventet HTTP-status ved hentning af companyfacts."""


class XbrlParseError(XbrlError):
    """Ugyldig JSON eller ugyldigt companyfacts-dokument."""


class XbrlEnhedsfejl(XbrlError):
    """Fact har en anden enhed/valuta end det forventede felt."""


@dataclass(frozen=True)
class Koncept:
    """Ét XBRL-koncept med taksonomi."""

    taxonomy: str
    concept: str


@dataclass(frozen=True)
class Sumregel:
    """Deklarativ total-først-sumregel for et sammensat modelfelt.

    ``total`` er prioriterede total-koncepter (første fundne for perioden vinder).
    ``dele`` er gensidigt udelukkende dele; hver del er en prioriteret liste af
    alternativer for samme post. Findes både et total-tag og alle dele for samme
    periode, skal total svare til delsummen; ellers afvises feltet fail-closed.
    ``allow_total_only`` markerer eksplicit, at et dokumenteret total-tag må bruges
    alene, når delene ikke (komplet) findes for perioden.
    """

    total: tuple[Koncept, ...]
    dele: tuple[tuple[Koncept, ...], ...]
    allow_total_only: bool = False


@dataclass(frozen=True)
class FeltMapping:
    """Mapping for ét modelfelt.

    ``koncepter`` er i prioriteret rækkefølge (for simple felter er det kandidaterne;
    for sammensatte felter er de et eksplicit enkelt-tag-fallback efter sumreglen).
    ``fortegn`` anvendes ved konvertering til modelværdi. ``rolle`` er kun relevant
    for instant-felter: ``nyeste`` er seneste balancedato og ``forrige`` er den
    næstseneste distinkte balancedato.

    ``valgfri_nul`` markerer en reel balancelinje, hvor modelværdi præcis 0 og ingen
    fact for perioden er en gyldig ``nul_uden_post`` (ikke generel "manglende = 0").
    Kun sekundære balanceposter på en eksplicit whitelist må være ``valgfri_nul``.
    """

    koncepter: tuple[Koncept, ...]
    enhed: str = ENHED_USD
    fortegn: int = 1
    periode_type: str = "duration"
    rolle: str = "nyeste"
    sumregel: Sumregel | None = None
    valgfri_nul: bool = False

    def alle_koncepter(self) -> tuple[Koncept, ...]:
        """Alle koncepter mappingen læser (sumreglens dele/totaler plus fallbacks)."""
        kilder: list[Koncept] = []
        if self.sumregel is not None:
            kilder.extend(self.sumregel.total)
            for gruppe in self.sumregel.dele:
                kilder.extend(gruppe)
        kilder.extend(self.koncepter)
        ud: list[Koncept] = []
        set_koncepter: set[Koncept] = set()
        for k in kilder:
            if k not in set_koncepter:
                set_koncepter.add(k)
                ud.append(k)
        return tuple(ud)


def _k(taxonomy: str, concept: str) -> Koncept:
    return Koncept(taxonomy, concept)


# Modulniveau-mapping, nem at udvide med flere plausible standard US-GAAP-tags.
FELT_MAPPING: dict[str, FeltMapping] = {
    # Resultatopgørelse og pengestrømme (duration).
    "revenue": FeltMapping((
        _k("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        _k("us-gaap", "Revenues"),
        _k("us-gaap", "SalesRevenueNet"),
    )),
    "cogs": FeltMapping((
        _k("us-gaap", "CostOfRevenue"),
        _k("us-gaap", "CostOfGoodsAndServicesSold"),
    )),
    "ebit": FeltMapping((
        _k("us-gaap", "OperatingIncomeLoss"),
    )),
    "ebt": FeltMapping((
        _k("us-gaap", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest"),
        _k("us-gaap",
           "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
    )),
    "tax": FeltMapping((
        _k("us-gaap", "IncomeTaxExpenseBenefit"),
    )),
    "net_income": FeltMapping((
        _k("us-gaap", "NetIncomeLoss"),
        _k("us-gaap", "ProfitLoss"),
    )),
    "cfo": FeltMapping((
        _k("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),
        _k("us-gaap", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
    )),
    "capex": FeltMapping((
        _k("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),
        _k("us-gaap", "PaymentsToAcquireProductiveAssets"),
    )),
    "sbc": FeltMapping((
        _k("us-gaap", "ShareBasedCompensation"),
        _k("us-gaap", "AllocatedShareBasedCompensationExpense"),
    )),
    # Et samlet D&A-tag findes ikke entydigt for alle selskaber; en afvigende delsum må
    # ikke gættes og kan dokumenteres som xbrl_exceptions i modeldata.
    "da": FeltMapping((
        _k("us-gaap", "DepreciationDepletionAndAmortization"),
        _k("us-gaap", "DepreciationAndAmortization"),
        _k("us-gaap", "DepreciationAmortizationAndAccretionNet"),
    )),
    # InterestPaidNet/InterestPaid er kontant betalt rente; InterestExpenseNonoperating er
    # periodiseret rente og må aldrig bruges som erstatning.
    "interest_paid": FeltMapping((
        _k("us-gaap", "InterestPaidNet"),
        _k("us-gaap", "InterestPaid"),
    )),
    "weighted_average_diluted_shares": FeltMapping((
        _k("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
    ), enhed=ENHED_SHARES),
    # Rod-divisoren 'diluted_shares' er samme periodevægtede aktietal som
    # weighted_average_diluted_shares; ADS-håndteringen sker i source_audit.
    "diluted_shares": FeltMapping((
        _k("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding"),
    ), enhed=ENHED_SHARES),
    "buybacks": FeltMapping((
        _k("us-gaap", "PaymentsForRepurchaseOfCommonStock"),
        _k("us-gaap", "PaymentsForRepurchaseOfEquity"),
    )),
    "dividends": FeltMapping((
        _k("us-gaap", "PaymentsOfDividendsCommonStock"),
        _k("us-gaap", "PaymentsOfDividends"),
    )),
    # Manglende standardtag/standardrække for acquisitions kan dokumenteres som
    # xbrl_exceptions i modeldata; et gyldigt fact bruges ellers normalt.
    "acquisitions": FeltMapping((
        _k("us-gaap", "PaymentsToAcquireBusinessesNetOfCashAcquired"),
        _k("us-gaap", "PaymentsToAcquireBusinessesGross"),
    )),
    "interest_income": FeltMapping((
        _k("us-gaap", "InvestmentIncomeInterest"),
    )),
    "nci_distributions": FeltMapping((
        _k("us-gaap", "PaymentsOfDividendsMinorityInterest"),
        _k("us-gaap", "PaymentsToMinorityShareholders"),
    )),
    "share_tax_withholding": FeltMapping((
        _k("us-gaap", "PaymentsRelatedToTaxWithholdingForShareBasedCompensation"),
    )),
    # Balance (instant).
    "equity": FeltMapping((
        _k("us-gaap", "StockholdersEquity"),
        _k("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
    ), periode_type="instant"),
    "cash_and_st_investments": FeltMapping(
        (),
        periode_type="instant",
        sumregel=Sumregel(
            total=(_k("us-gaap", "CashCashEquivalentsAndShortTermInvestments"),),
            dele=(
                (_k("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),),
                (
                    _k("us-gaap", "ShortTermInvestments"),
                    _k("us-gaap", "MarketableSecuritiesCurrent"),
                    _k("us-gaap", "DebtSecuritiesCurrent"),
                ),
            ),
            allow_total_only=True,
        ),
    ),
    # Modellernes total_debt er langfristet gæld inkl. kortfristet del (LongTermDebt eller
    # DebtLongtermAndShorttermCombinedAmount = noncurrent + current). ShortTermBorrowings er
    # en separat gældspost og indgår ikke, da den ikke er en del af modellernes
    # total_debt-definition. Total-tag og dele skal stemme overens, når begge findes;
    # total-tag alene er kun tilladt som dokumenteret ækvivalent total.
    "total_debt": FeltMapping(
        (),
        periode_type="instant",
        sumregel=Sumregel(
            total=(
                _k("us-gaap", "DebtLongtermAndShorttermCombinedAmount"),
                _k("us-gaap", "LongTermDebt"),
            ),
            dele=(
                (_k("us-gaap", "LongTermDebtNoncurrent"),),
                (_k("us-gaap", "LongTermDebtCurrent"),),
            ),
            allow_total_only=True,
        ),
    ),
    # Bevidst noncurrent-only: modellernes 'operating_leases' er linjen "Operating lease
    # liabilities"/"Long-term operating lease liabilities" (den langfristede del), og
    # motorens balance_kapital bruger modellens felt uændret. Total OperatingLeaseLiability
    # inkl. den kortfristede del mappes ikke, da det ville ændre modellernes nøgletal.
    "operating_leases": FeltMapping((
        _k("us-gaap", "OperatingLeaseLiabilityNoncurrent"),
    ), periode_type="instant"),
    # Reelle balancelinjer som selskaberne ikke har: kun modelværdi præcis 0 uden fact for
    # perioden er en gyldig 'nul_uden_post'; en ikke-nul modelværdi er fortsat 'mangler'.
    "preferred_stock": FeltMapping((
        _k("us-gaap", "PreferredStockValue"),
        _k("us-gaap", "PreferredStockValueOutstanding"),
    ), periode_type="instant", valgfri_nul=True),
    "supplier_finance_programs": FeltMapping((
        _k("us-gaap", "SupplierFinanceProgramObligation"),
    ), periode_type="instant", valgfri_nul=True),
    # Reelt balancenøglefelt uden entydigt XBRL-tag (funded status/fondsaktiver og bredere
    # pensionsbegreb): model 0 + ingen fact er gyldig 'nul_uden_post' uden falsk tag.
    "pension_deficit": FeltMapping((), periode_type="instant", valgfri_nul=True),
    "noncontrolling_interests": FeltMapping((
        _k("us-gaap", "MinorityInterest"),
    ), periode_type="instant"),
    "intangibles": FeltMapping(
        (
            _k("us-gaap", "FiniteLivedIntangibleAssetsNet"),
            _k("us-gaap", "IndefiniteLivedIntangibleAssetsExcludingGoodwill"),
        ),
        periode_type="instant",
        sumregel=Sumregel(
            total=(_k("us-gaap", "IntangibleAssetsNetExcludingGoodwill"),),
            dele=(
                (_k("us-gaap", "FiniteLivedIntangibleAssetsNet"),),
                (_k("us-gaap", "IndefiniteLivedIntangibleAssetsExcludingGoodwill"),),
            ),
            allow_total_only=True,
        ),
    ),
    "marketable_equity_securities": FeltMapping((
        _k("us-gaap", "EquitySecuritiesFvNi"),
    ), periode_type="instant"),
    "net_ppe_current": FeltMapping((
        _k("us-gaap", "PropertyPlantAndEquipmentNet"),
    ), periode_type="instant", rolle="nyeste"),
    "net_ppe_prior": FeltMapping((
        _k("us-gaap", "PropertyPlantAndEquipmentNet"),
    ), periode_type="instant", rolle="forrige"),
    "goodwill": FeltMapping((
        _k("us-gaap", "Goodwill"),
    ), periode_type="instant"),
    # Et dei-tal kan være cover-page-afrundet og må ikke accepteres med løs tolerance;
    # selskabsspecifikke afvigelser dokumenteres som xbrl_exceptions i modeldata.
    "shares_outstanding_current": FeltMapping((
        _k("dei", "EntityCommonStockSharesOutstanding"),
    ), enhed=ENHED_SHARES, periode_type="instant"),
    "accounts_receivable": FeltMapping((
        _k("us-gaap", "AccountsReceivableNetCurrent"),
        _k("us-gaap", "AccountsReceivableNet"),
    ), periode_type="instant"),
    "inventory": FeltMapping((
        _k("us-gaap", "InventoryNet"),
    ), periode_type="instant"),
    "accounts_payable": FeltMapping((
        _k("us-gaap", "AccountsPayableCurrent"),
    ), periode_type="instant"),
}

# Felter, der bevidst ikke er gættet (manglende entydig US-GAAP-definition).
# Et manglende samlet D&A-tag eller en afvigende delsum for 'da' må ikke gættes;
# selskabsspecifikke forhold dokumenteres som xbrl_exceptions i modeldata.
IKKE_DAEKKET_V1: dict[str, str] = {
    "other_income_net": (
        "Afledt residualpost mellem EBIT og EBT; felterne OtherNonoperatingIncomeExpense og "
        "NonoperatingIncomeExpense dækker forskellige begreber på tværs af selskaber. "
        "Bevidst fallback."
    ),
    "capitalized_software": "Ikke et entydigt cashflow-tag; bevidst fallback.",
    "ppa_amortization": "Ingen entydig standardtag for PPA-amortisering alene; bevidst fallback.",
    "long_term_investments": (
        "Flere standardkoncepter (LongTermInvestments/OtherLongTermInvestments) med "
        "forskellig afgrænsning; bevidst fallback."
    ),
    "non_marketable_securities": (
        "Flere koncepter for unoterede værdipapirer; bevidst fallback."
    ),
    "net_income_to_common_ttm": (
        "TTM er ikke et XBRL-tag; beregnes som FY + YTD_current - YTD_prior."
    ),
}


def _koncept_periodetyper() -> dict[tuple[str, str], frozenset[str]]:
    """Mapper (taxonomi, koncept) til de periode-typer mappingen forventer."""
    typer: dict[tuple[str, str], set[str]] = {}
    for mapping in FELT_MAPPING.values():
        for k in mapping.alle_koncepter():
            typer.setdefault((k.taxonomy, k.concept), set()).add(mapping.periode_type)
    return {noegle: frozenset(vaerdier) for noegle, vaerdier in typer.items()}


def _iso_dato(vaerdi):
    """Parser en kanonisk ISO-dato (YYYY-MM-DD) eller returnerer None."""
    if not isinstance(vaerdi, str):
        return None
    try:
        dato = dt.date.fromisoformat(vaerdi)
    except ValueError:
        return None
    return dato if dato.isoformat() == vaerdi else None


def udtraek_fakta(companyfacts: dict, ticker: str = "") -> list[dict]:
    """Returnerer normaliserede, rå XBRL-fakta for koncepter i ``FELT_MAPPING``.

    Kun ``us-gaap`` og ``dei`` læses; ukendte koncepter og malformed elementer ignoreres
    pænt. Hver fact bærer rå værdi/enhed og periode/proveniens med stabil nøgleflade.
    """
    if not isinstance(companyfacts, dict):
        return []
    facts = companyfacts.get("facts")
    if not isinstance(facts, dict):
        return []
    koncept_typer = _koncept_periodetyper()
    ud: list[dict] = []
    for taxonomy in TAXONOMIER:
        taxonomi_data = facts.get(taxonomy)
        if not isinstance(taxonomi_data, dict):
            continue
        for concept, node in taxonomi_data.items():
            typer = koncept_typer.get((taxonomy, concept))
            if typer is None or not isinstance(node, dict):
                continue
            units = node.get("units")
            if not isinstance(units, dict):
                continue
            for unit, raekker in units.items():
                if not isinstance(unit, str) or not isinstance(raekker, list):
                    continue
                for entry in raekker:
                    if not isinstance(entry, dict):
                        continue
                    vaerdi = entry.get("val")
                    if isinstance(vaerdi, bool) or not isinstance(vaerdi, (int, float)):
                        continue
                    try:
                        flydende = float(vaerdi)
                    except OverflowError:
                        continue
                    if not math.isfinite(flydende):
                        continue
                    slut = _iso_dato(entry.get("end"))
                    if slut is None:
                        continue
                    start_raa = entry.get("start")
                    start = None
                    if start_raa is not None:
                        start = _iso_dato(start_raa)
                        if start is None or start > slut:
                            continue
                    period_type = "duration" if start is not None else "instant"
                    if period_type not in typer:
                        continue
                    duration_days = (slut - start).days if start is not None else None
                    ud.append({
                        "ticker": str(ticker or ""),
                        "taxonomy": taxonomy,
                        "concept": concept,
                        "unit": unit,
                        "value": vaerdi,
                        "start": start.isoformat() if start is not None else None,
                        "end": slut.isoformat(),
                        "period_type": period_type,
                        "duration_days": duration_days,
                        "form": entry.get("form"),
                        "fy": entry.get("fy"),
                        "fp": entry.get("fp"),
                        "accn": entry.get("accn"),
                        "filed": entry.get("filed"),
                        "frame": entry.get("frame"),
                    })
    ud.sort(key=lambda f: (
        f["taxonomy"], f["concept"], f["unit"], f["end"], f["start"] or "",
        f["period_type"], str(f["filed"] or ""), str(f["accn"] or ""), f["value"],
    ))
    return ud


def konverter_til_mio(faktum: dict, *, forventet_enhed: str = ENHED_USD, fortegn: int = 1) -> float:
    """Konverterer en rå fact (USD eller antal aktier) til modellens ``mio.``.

    Deler med 1e6 og afviser en anden enhed/valuta end ``forventet_enhed``.
    """
    if not isinstance(faktum, dict):
        raise XbrlParseError("Faktum skal være et dict.")
    enhed = faktum.get("unit")
    if enhed != forventet_enhed:
        raise XbrlEnhedsfejl(
            f"Uventet enhed {enhed!r} for faktum; forventede {forventet_enhed!r}."
        )
    vaerdi = faktum.get("value")
    if isinstance(vaerdi, bool) or not isinstance(vaerdi, (int, float)):
        raise XbrlParseError(f"Faktum har ikke en numerisk værdi: {vaerdi!r}.")
    try:
        flydende = float(vaerdi)
    except OverflowError as exc:
        raise XbrlParseError(f"Faktum har en for stor værdi: {vaerdi!r}.") from exc
    if not math.isfinite(flydende):
        raise XbrlParseError(f"Faktum har en ikke-endelig værdi: {vaerdi!r}.")
    return flydende * fortegn / 1_000_000.0


def companyfacts_url(cik) -> str:
    """Bygger SEC's companyfacts-URL for et CIK-nummer."""
    if isinstance(cik, bool):
        raise ValueError("CIK skal være et heltal eller et cifferstreng.")
    tekst = str(cik).strip()
    if not tekst.isdigit():
        raise ValueError(f"CIK skal kun indeholde cifre, fik {cik!r}.")
    return f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(tekst):010d}.json"


def hent_companyfacts(cik, *, hent_svar=None, **hent_kwargs) -> dict:
    """Henter og parser companyfacts for ``cik`` via SEC-klienten (cache/retry).

    ``hent_svar`` og øvrige nøgleord sendes videre til ``sec_client.hent_svar``, så
    HTTP-funktion, clock og cache kan injiceres i offline tests.
    """
    url = companyfacts_url(cik)
    hent = sec_client.hent_svar if hent_svar is None else hent_svar
    svar = hent(url, **hent_kwargs)
    status = getattr(svar, "status_code", None)
    if status != 200:
        raise XbrlHTTPError(f"Kunne ikke hente companyfacts for CIK {cik} (HTTP {status}).")
    try:
        data = svar.json()
    except (ValueError, TypeError, AttributeError) as exc:
        raise XbrlParseError(f"Ugyldig JSON i companyfacts for CIK {cik}: {exc}") from exc
    if not isinstance(data, dict):
        raise XbrlParseError(f"companyfacts for CIK {cik} er ikke et JSON-objekt.")
    return data


def _normaliser_varighed(varighed):
    if varighed is None:
        return None
    noegle = str(varighed).strip().upper()
    if noegle not in VARIGHED_INTERVALLER:
        raise ValueError(f"Ukendt varighed {varighed!r}; brug en af {sorted(VARIGHED_INTERVALLER)}.")
    return noegle


def _form_familie(form):
    if not isinstance(form, str) or not form.strip():
        return None
    return form.split("/", 1)[0].strip().upper()


def _form_passer(faktum_form, onsket_form) -> bool:
    if onsket_form is None:
        return True
    if not isinstance(faktum_form, str):
        return False
    if faktum_form.strip().upper() == str(onsket_form).strip().upper():
        return True
    return _form_familie(faktum_form) == _form_familie(onsket_form)


def _fy_passer(faktum_fy, onsket_fy) -> bool:
    if onsket_fy is None:
        return True
    return faktum_fy is not None and str(faktum_fy) == str(onsket_fy)


def _fp_passer(faktum_fp, onsket_fp) -> bool:
    if onsket_fp is None:
        return True
    return faktum_fp is not None and str(faktum_fp).strip().upper() == str(onsket_fp).strip().upper()


def _periode_kandidater(
    fakta: list[dict],
    mapping: FeltMapping,
    *,
    slut_dato,
    start_dato,
    varighed,
    form,
    fy,
    fp,
):
    """Filtrerer facts på periode/varighed/form/fy/fp og vælger målperioden."""
    if mapping.periode_type == "instant" and start_dato is not None:
        raise ValueError("start_dato kan ikke bruges på instant-felter.")
    kompatible = []
    for f in fakta:
        if f.get("period_type") != mapping.periode_type:
            continue
        if not _form_passer(f.get("form"), form):
            continue
        if not _fy_passer(f.get("fy"), fy):
            continue
        if not _fp_passer(f.get("fp"), fp):
            continue
        if mapping.periode_type == "duration":
            if start_dato is not None and f.get("start") != start_dato:
                continue
            if slut_dato is not None and f.get("end") != slut_dato:
                continue
            if varighed is not None:
                dage = f.get("duration_days")
                lav, hoej = VARIGHED_INTERVALLER[varighed]
                if not isinstance(dage, int) or not (lav <= dage <= hoej):
                    continue
        else:
            if slut_dato is not None and not (isinstance(f.get("end"), str) and f["end"] <= slut_dato):
                continue
        kompatible.append(f)
    if not kompatible:
        return "ingen", []

    if mapping.periode_type == "duration":
        if slut_dato is None:
            seneste_slut = max(f.get("end") or "" for f in kompatible)
            kompatible = [f for f in kompatible if f.get("end") == seneste_slut]
        if start_dato is None:
            starter = {f.get("start") for f in kompatible}
            if len(starter) > 1:
                return "tvetydig", []
        return "fundet", kompatible

    if slut_dato is None:
        slut_dato_effektiv = max(f.get("end") or "" for f in kompatible)
    else:
        slut_dato_effektiv = max((f.get("end") or "") for f in kompatible
                                 if (f.get("end") or "") <= slut_dato)
    kompatible = [f for f in kompatible if f.get("end") == slut_dato_effektiv]
    if mapping.rolle == "forrige":
        tidligere = [f for f in fakta if f.get("period_type") == mapping.periode_type
                     and _form_passer(f.get("form"), form)
                     and _fy_passer(f.get("fy"), fy)
                     and _fp_passer(f.get("fp"), fp)
                     and isinstance(f.get("end"), str)
                     and f["end"] < slut_dato_effektiv
                     and (slut_dato is None or f["end"] <= slut_dato)]
        if not tidligere:
            return "ingen", []
        forrige_slut = max(f["end"] for f in tidligere)
        kompatible = [f for f in tidligere if f["end"] == forrige_slut]
    return "fundet", kompatible


def _vaelg_for_koncept(
    koncept_fakta: list[dict],
    field: str,
    mapping: FeltMapping,
    *,
    slut_dato,
    start_dato,
    varighed,
    form,
    fy,
    fp,
):
    status, periode_fakta = _periode_kandidater(
        koncept_fakta, mapping, slut_dato=slut_dato, start_dato=start_dato,
        varighed=varighed, form=form, fy=fy, fp=fp,
    )
    if status != "fundet":
        return status, None

    forventet_enhed = mapping.enhed
    enheds_fakta = [f for f in periode_fakta if f.get("unit") == forventet_enhed]
    if not enheds_fakta:
        andre = sorted({str(f.get("unit")) for f in periode_fakta})
        raise XbrlEnhedsfejl(
            f"Feltet '{field}' forventer enhed '{forventet_enhed}', men perioden har kun "
            f"{', '.join(andre) or 'ingen'}."
        )

    def noegle(f: dict) -> tuple[str, str]:
        return str(f.get("filed") or ""), str(f.get("accn") or "")

    seneste = max(noegle(f) for f in enheds_fakta)
    top = [f for f in enheds_fakta if noegle(f) == seneste]
    vaerdier = {f.get("value") for f in top}
    if len(vaerdier) > 1:
        return "tvetydig", None
    top.sort(key=lambda f: (
        str(f.get("frame") or ""), str(f.get("form") or ""),
        str(f.get("start") or ""), str(f.get("end") or ""),
    ))
    valgt = dict(top[0])
    valgt["field"] = field
    return "fundet", valgt


def _vaelg_sumregel_faktum(
    fakta: list[dict],
    field: str,
    mapping: FeltMapping,
    *,
    slut_dato,
    start_dato,
    varighed,
    form,
    fy,
    fp,
):
    """Vælger total eller sum af dele for en ``Sumregel`` (rå facts, ingen syntese).

    Målperioden er den seneste periode, som mindst ét af regelens koncepter dækker.
    Findes et total-tag på perioden, bruges det kun hvis dets værdi stemmer med
    delsummen (når alle dele findes), eller hvis reglen eksplicit tillader
    ``allow_total_only`` uden komplette dele. Ellers returneres ingen værdi, så
    ``map_felter`` fejler lukket ligesom ``facts_matcher``.
    """
    regel = mapping.sumregel
    assert regel is not None

    def vaelg_koncept(koncept: Koncept):
        koncept_fakta = [
            f for f in fakta
            if f.get("taxonomy") == koncept.taxonomy and f.get("concept") == koncept.concept
        ]
        if not koncept_fakta:
            return "ingen", None
        return _vaelg_for_koncept(
            koncept_fakta, field, mapping, slut_dato=slut_dato, start_dato=start_dato,
            varighed=varighed, form=form, fy=fy, fp=fp,
        )

    total_fundet: list[dict] = []
    for koncept in regel.total:
        status, valgt = vaelg_koncept(koncept)
        if status == "fundet":
            total_fundet.append(valgt)
        elif status == "tvetydig":
            return "tvetydig", None

    dele_kandidater: list[list[tuple[int, dict]]] = []
    for gruppe in regel.dele:
        fundet_i_gruppe: list[tuple[int, dict]] = []
        for i, koncept in enumerate(gruppe):
            status, valgt = vaelg_koncept(koncept)
            if status == "fundet":
                fundet_i_gruppe.append((i, valgt))
            elif status == "tvetydig":
                return "tvetydig", None
        dele_kandidater.append(fundet_i_gruppe)

    alle_fundne = total_fundet + [v for gruppe in dele_kandidater for _i, v in gruppe]
    if not alle_fundne:
        return "ingen", None
    maal_slut = max(str(v.get("end") or "") for v in alle_fundne)

    dele: list[dict] = []
    manglende: bool = False
    for gruppe in dele_kandidater:
        paa_maalet = [(i, v) for i, v in gruppe if v.get("end") == maal_slut]
        if not paa_maalet:
            manglende = True
            continue
        paa_maalet.sort(key=lambda par: par[0])
        dele.append(paa_maalet[0][1])

    def dele_er_kompatible() -> bool:
        if not dele:
            return False
        foerste = dele[0]
        for del_faktum in dele[1:]:
            if del_faktum.get("period_type") != foerste.get("period_type"):
                return False
            if del_faktum.get("end") != foerste.get("end"):
                return False
            if (
                foerste.get("period_type") == "duration"
                and del_faktum.get("start") != foerste.get("start")
            ):
                return False
            if del_faktum.get("unit") != foerste.get("unit"):
                return False
            if (
                str(del_faktum.get("filed") or ""), str(del_faktum.get("accn") or "")
            ) != (
                str(foerste.get("filed") or ""), str(foerste.get("accn") or "")
            ):
                return False
        return True

    def dele_vaerdier() -> list[float] | None:
        try:
            vaerdier = [float(d["value"]) for d in dele]
        except (OverflowError, ValueError, TypeError):
            return None
        if not all(math.isfinite(v) for v in vaerdier):
            return None
        return vaerdier

    for valgt in total_fundet:
        if valgt.get("end") != maal_slut:
            continue
        if not manglende:
            if not dele_er_kompatible():
                return "tvetydig", None
            vaerdier = dele_vaerdier()
            if vaerdier is None:
                return "tvetydig", None
            try:
                total_raa = float(valgt.get("value"))
            except (OverflowError, ValueError, TypeError):
                return "tvetydig", None
            if not _facts_matcher.total_stemmer_med_dele(total_raa, vaerdier):
                return "tvetydig", None
            return "fundet", valgt
        if regel.allow_total_only:
            return "fundet", valgt
        return "mangler", None

    if manglende:
        return "mangler", None
    if not dele_er_kompatible():
        return "tvetydig", None
    vaerdier = dele_vaerdier()
    if vaerdier is None:
        return "tvetydig", None
    sum_vaerdi = sum(vaerdier)
    if not math.isfinite(sum_vaerdi):
        return "tvetydig", None
    valgt = dict(dele[0])
    valgt["value"] = sum_vaerdi
    valgt["concept"] = "total_first_sum"
    valgt["field"] = field
    valgt["dele"] = dele
    return "fundet", valgt


def vaelg_faktum(
    fakta: list[dict],
    field: str,
    *,
    slut_dato=None,
    start_dato=None,
    varighed=None,
    form=None,
    fy=None,
    fp=None,
) -> dict | None:
    """Vælger det bedste rå fact for ét modelfelt, eller None ved mangel/tvetydighed.

    Konceptkandidater prøves i ``FELT_MAPPING``-prioritet. For samme koncept/periode/enhed
    vinder seneste ``filed`` (med ``accn`` som deterministisk tie-break); modstridende
    værdier med samme seneste ``filed``/``accn`` afvises som tvetydighed. Sammensatte felter
    bruger total-tag først og ellers sum af gensidigt udelukkende dele; delene skal have
    samme periode, enhed og ``filed``/``accn``. ``start_dato`` på et instant-felt afvises
    med ``ValueError``.
    """
    if field not in FELT_MAPPING:
        raise ValueError(f"Ukendt modelfelt {field!r}.")
    varighed = _normaliser_varighed(varighed)
    if start_dato is not None and _iso_dato(start_dato) is None:
        raise ValueError(f"Ugyldig start_dato {start_dato!r}; forventede ISO YYYY-MM-DD.")
    if slut_dato is not None and _iso_dato(slut_dato) is None:
        raise ValueError(f"Ugyldig slut_dato {slut_dato!r}; forventede ISO YYYY-MM-DD.")
    mapping = FELT_MAPPING[field]
    if mapping.periode_type == "instant" and start_dato is not None:
        raise ValueError(
            f"start_dato kan ikke bruges på instant-feltet '{field}'; "
            "instant-felter har kun en balancedato (end)."
        )
    if mapping.sumregel is not None:
        status, valgt = _vaelg_sumregel_faktum(
            fakta, field, mapping, slut_dato=slut_dato, start_dato=start_dato,
            varighed=varighed, form=form, fy=fy, fp=fp,
        )
        if status == "fundet":
            return valgt
        if status == "tvetydig":
            return None
    for koncept in mapping.koncepter:
        koncept_fakta = [
            f for f in fakta
            if f.get("taxonomy") == koncept.taxonomy and f.get("concept") == koncept.concept
        ]
        if not koncept_fakta:
            continue
        status, valgt = _vaelg_for_koncept(
            koncept_fakta, field, mapping, slut_dato=slut_dato, start_dato=start_dato,
            varighed=varighed, form=form, fy=fy, fp=fp,
        )
        if status == "fundet":
            return valgt
        if status == "tvetydig":
            return None
    return None


def vaelg_felter(
    fakta: list[dict],
    *,
    periode_type=None,
    felter=None,
    slut_dato=None,
    start_dato=None,
    varighed=None,
    form=None,
    fy=None,
    fp=None,
) -> dict[str, dict | None]:
    """Vælger rå facts for alle (eller valgte) felter i ``FELT_MAPPING``.

    Et eksplicit ønsket felt, hvis ``periode_type`` ikke matcher det angivne filter,
    afvises med ``ValueError`` i stedet for at blive sprunget stille over.
    """
    if periode_type is not None and periode_type not in ("duration", "instant"):
        raise ValueError(f"Ukendt periode_type {periode_type!r}; brug 'duration' eller 'instant'.")
    if periode_type == "instant" and start_dato is not None:
        raise ValueError("start_dato kan ikke bruges med periode_type='instant'.")
    if felter is None:
        navne = [
            felt for felt, mapping in FELT_MAPPING.items()
            if periode_type is None or mapping.periode_type == periode_type
        ]
    else:
        navne = list(felter)
        for felt in navne:
            if felt not in FELT_MAPPING:
                raise ValueError(f"Ukendt modelfelt {felt!r}.")
        if periode_type is not None:
            for felt in navne:
                faktisk = FELT_MAPPING[felt].periode_type
                if faktisk != periode_type:
                    raise ValueError(
                        f"Feltet '{felt}' har periode_type '{faktisk}', "
                        f"som ikke matcher filteret '{periode_type}'."
                    )
    ud: dict[str, dict | None] = {}
    for felt in navne:
        ud[felt] = vaelg_faktum(
            fakta, felt, slut_dato=slut_dato, start_dato=start_dato,
            varighed=varighed, form=form, fy=fy, fp=fp,
        )
    return ud


def map_felter(
    data: dict | list[dict],
    *,
    periode_type=None,
    felter=None,
    slut_dato=None,
    start_dato=None,
    varighed=None,
    form=None,
    fy=None,
    fp=None,
) -> dict[str, float | None]:
    """Mapper rå XBRL-fakta til modellens værdier i ``mio.`` (eller None).

    ``data`` kan være et ``companyfacts``-dict eller en liste fra ``udtraek_fakta``.
    Uventet enhed/valuta afvises med ``XbrlEnhedsfejl`` frem for at gætte. Et eksplicit
    felt uden for det valgte ``periode_type``-filter giver ``ValueError``.
    """
    fakta = data if isinstance(data, list) else udtraek_fakta(data)
    valgte = vaelg_felter(
        fakta, periode_type=periode_type, felter=felter,
        slut_dato=slut_dato, start_dato=start_dato, varighed=varighed,
        form=form, fy=fy, fp=fp,
    )
    ud: dict[str, float | None] = {}
    for felt, faktum in valgte.items():
        if faktum is None:
            ud[felt] = None
            continue
        mapping = FELT_MAPPING[felt]
        ud[felt] = konverter_til_mio(
            faktum, forventet_enhed=mapping.enhed, fortegn=mapping.fortegn,
        )
    return ud


def _label_opslag(companyfacts: dict) -> dict[tuple[str, str], str]:
    """Slår XBRL-konceptets label op i companyfacts (tomt kort hvis det mangler)."""
    ud: dict[tuple[str, str], str] = {}
    if not isinstance(companyfacts, dict):
        return ud
    facts_node = companyfacts.get("facts")
    if not isinstance(facts_node, dict):
        return ud
    for taxonomy, node in facts_node.items():
        if not isinstance(node, dict):
            continue
        for concept, cnode in node.items():
            if isinstance(cnode, dict) and isinstance(cnode.get("label"), str):
                ud[(str(taxonomy), str(concept))] = cnode["label"]
    return ud


def _valuta_for_enhed(enhed: str) -> str | None:
    """Valutakode når enheden er en tre-bogstavs valuta (fx USD/EUR); ellers None."""
    if isinstance(enhed, str) and len(enhed) == 3 and enhed.isalpha() and enhed.isupper():
        return enhed
    return None


def _field_map_fra_mapping() -> dict[str, list[dict]]:
    """Afleder dokumentets ``field_map`` fra ``FELT_MAPPING`` i prioriteret rækkefølge.

    Sammensatte felter får først én deklarativ ``total_first_sum``-regel (uden
    ``taxonomy``/``concept``; reglen bærer i stedet ``total``/``parts`` og eventuelt
    ``allow_total_only``) og derefter eventuelle eksplicitte enkelt-tag-fallbacks.
    """
    ud: dict[str, list[dict]] = {}
    for felt, mapping in FELT_MAPPING.items():
        refs: list[dict] = []
        meta: dict = {}
        if mapping.valgfri_nul:
            meta["valgfri_nul"] = True
        if mapping.sumregel is not None:
            regel_ref: dict = {
                "type": "total_first_sum",
                "total": [
                    {"taxonomy": k.taxonomy, "concept": k.concept}
                    for k in mapping.sumregel.total
                ],
                "parts": [
                    [{"taxonomy": k.taxonomy, "concept": k.concept} for k in gruppe]
                    for gruppe in mapping.sumregel.dele
                ],
                "unit": mapping.enhed,
                "sign": mapping.fortegn,
                "period_type": mapping.periode_type,
                "role": "prior" if mapping.rolle == "forrige" else "latest",
            }
            if mapping.sumregel.allow_total_only:
                regel_ref["allow_total_only"] = True
            regel_ref.update(meta)
            refs.append(regel_ref)
        if not mapping.koncepter and mapping.sumregel is None:
            # Bevidst tagløse valgfri_nul-poster (fx pension_deficit) bærer kun
            # metadata og periode/enhed, uden falsk taxonomy/concept.
            if meta:
                refs.append({
                    "unit": mapping.enhed,
                    "sign": mapping.fortegn,
                    "period_type": mapping.periode_type,
                    "role": "prior" if mapping.rolle == "forrige" else "latest",
                    **meta,
                })
        else:
            refs.extend(
                {
                    "taxonomy": k.taxonomy,
                    "concept": k.concept,
                    "unit": mapping.enhed,
                    "sign": mapping.fortegn,
                    "period_type": mapping.periode_type,
                    "role": "prior" if mapping.rolle == "forrige" else "latest",
                    **meta,
                }
                for k in mapping.koncepter
            )
        ud[felt] = refs
    return ud


def _standard_kilder(companyfacts: dict) -> list[dict]:
    kilde: dict = {"source": "xbrl"}
    if isinstance(companyfacts, dict):
        navn = companyfacts.get("entityName")
        if isinstance(navn, str) and navn.strip():
            kilde["entity"] = navn
        try:
            kilde["url"] = companyfacts_url(companyfacts.get("cik"))
        except (ValueError, TypeError):
            pass
    return [kilde]


def til_dokument(companyfacts: dict, *, ticker: str, sources=None) -> dict:
    """Bygger et kanonisk ``ExtractionDocument``-dict ud fra companyfacts og mappingen.

    Rå fakta bevarer kildens værdi og enhed; ``field_map`` bærer kandidatprioritet,
    enhed, fortegn og periode/rolle adskilt fra fakta. Et tomt udtræk (ingen
    genkendte fakta) markeres ``INVALID`` med tomme statuskoder, så adapteren fejler
    lukket i stedet for at bekræfte ingenting.
    """
    raa_fakta = udtraek_fakta(companyfacts, ticker=ticker)
    labels = _label_opslag(companyfacts)
    anvendte_ids: dict[str, int] = {}
    dokument_fakta: list[dict] = []
    for f in raa_fakta:
        tick = str(ticker or f.get("ticker") or "ukendt")
        start = f.get("start") or "instant"
        accn = f.get("accn") or "uden-accn"
        basis = (
            f"xbrl:{tick}:{f['taxonomy']}:{f['concept']}:{f['unit']}:"
            f"{start}:{f['end']}:{accn}"
        )
        antal = anvendte_ids.get(basis, 0) + 1
        anvendte_ids[basis] = antal
        ident = basis if antal == 1 else f"{basis}#{antal}"
        locator = {
            noegle: f.get(noegle)
            for noegle in ("accn", "filed", "form", "frame")
            if f.get(noegle) is not None
        }
        dokument_fakta.append({
            "id": ident,
            "source": "xbrl",
            "label": labels.get((f["taxonomy"], f["concept"]), f["concept"]),
            "concept": f["concept"],
            "taxonomy": f["taxonomy"],
            "period_start": f["start"],
            "period_end": f["end"],
            "period_type": f["period_type"],
            "fy": f["fy"],
            "fp": f["fp"],
            "unit": f["unit"],
            "currency": _valuta_for_enhed(f["unit"]),
            "value": f["value"],
            "locator": locator,
            "dimensions": {},
        })
    dokument = {
        "schema_version": fakta_kontrakt.SCHEMA_VERSION,
        "ticker": str(ticker or ""),
        "sources": _standard_kilder(companyfacts) if sources is None else sources,
        "status": "OK" if dokument_fakta else "INVALID",
        "status_koder": [],
        "field_map": _field_map_fra_mapping(),
        "facts": dokument_fakta,
    }
    fakta_kontrakt.valider_dokument(dokument)
    return dokument


def _kilder_for_lokal_fil(sti: str) -> list[dict]:
    """Proveniens for en lokal inputfil: filsti og sha256 (LF-normaliseret indhold)."""
    try:
        raa = Path(sti).read_bytes()
    except OSError as exc:
        raise XbrlParseError(f"Kunne ikke læse '{sti}': {exc}") from exc
    return [{
        "source": "xbrl",
        "fil": str(sti),
        "sha256": hashlib.sha256(raa.replace(b"\r\n", b"\n")).hexdigest(),
    }]


def _laes_input(sti: str) -> dict:
    try:
        tekst = Path(sti).read_text(encoding="utf-8")
    except OSError as exc:
        raise XbrlParseError(f"Kunne ikke læse '{sti}': {exc}") from exc
    try:
        data = json.loads(tekst)
    except ValueError as exc:
        raise XbrlParseError(f"Ugyldig JSON i '{sti}': {exc}") from exc
    if not isinstance(data, dict):
        raise XbrlParseError(f"'{sti}' indeholder ikke et JSON-objekt.")
    return data


def main(argv=None) -> int:
    """Offline CLI til lokal companyfacts-fil (eller eksplicit SEC-hentning med --cik)."""
    ap = argparse.ArgumentParser(
        prog="python -m ingestion.xbrl_facts",
        description="Udtræk og map rå XBRL companyfacts-fakta (US-GAAP/dei) til modelfelter i mio.",
    )
    kilde = ap.add_mutually_exclusive_group(required=True)
    kilde.add_argument("--input", metavar="FIL", help="lokal companyfacts JSON-fil (ingen netværk)")
    kilde.add_argument("--cik", help="hent companyfacts for CIK fra SEC (kun når eksplicit valgt)")
    ap.add_argument("--ticker", default="", help="ticker til mærkning af fakta")
    ap.add_argument("--json", dest="json_sti", metavar="FIL",
                    help="skriv JSON-rapport til FIL i stedet for stdout")
    ap.add_argument("--format", dest="format", choices=("fakta", "dokument"), default="fakta",
                    help="output: 'fakta' (standard rapport) eller 'dokument' (kanonisk fakta-JSON)")
    ap.add_argument("--slut-dato", dest="slut_dato", help="valgfri ISO-slutdato til periodevalg")
    ap.add_argument("--start-dato", dest="start_dato", help="valgfri ISO-startdato til periodevalg")
    ap.add_argument("--varighed", type=lambda s: s.strip().upper(),
                    choices=sorted(VARIGHED_INTERVALLER), help="periodekategori: 3M, 6M, 9M eller FY")
    ap.add_argument("--form", help="valgfri formfilter, fx 10-K eller 10-Q (amendment accepteres)")
    a = ap.parse_args(argv)
    try:
        if a.input:
            data = _laes_input(a.input)
            kilde_type = "fil"
        else:
            data = hent_companyfacts(a.cik)
            kilde_type = "sec"
        if a.format == "dokument":
            kilder = _kilder_for_lokal_fil(a.input) if a.input else None
            tekst = fakta_kontrakt.til_json(
                til_dokument(data, ticker=a.ticker, sources=kilder)
            )
        else:
            fakta = udtraek_fakta(data, ticker=a.ticker)
            mapped = map_felter(
                fakta, slut_dato=a.slut_dato, start_dato=a.start_dato,
                varighed=a.varighed, form=a.form,
            )
            rapport = {
                "ticker": a.ticker,
                "kilde": kilde_type,
                "fakta_antal": len(fakta),
                "fakta": fakta,
                "mapped_felter": mapped,
            }
            tekst = json.dumps(rapport, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    except (XbrlError, ValueError, sec_client.SecError) as exc:
        print(f"Fejl: {exc}", file=sys.stderr)
        return 1
    if a.json_sti:
        try:
            Path(a.json_sti).write_text(tekst, encoding="utf-8")
        except OSError as exc:
            print(f"Fejl: kunne ikke skrive '{a.json_sti}': {exc}", file=sys.stderr)
            return 1
    else:
        sys.stdout.write(tekst)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
