"""Spor I: balance, kapitalstruktur, FCFF og WACC.
Input er model og TTM-tal; output er balance-/kapitalmål, FCFF og opdateret ratingloft."""

from typing import NamedTuple

import os
import re
from engine.config import (
    DCF_BASER, ERP_HUS_DATO, ERP_HUS_KILDE, MODEL_STI_NOEGLE, POLICY, REGNSKABSSTANDARDER,
    SBC_TREATMENTS, STANDARD_MED_BUNDET_RENTE, STOERRELSESVAGT_GRAENSE, erp_marked, num, safe_div,
    taksonomi, vaelg_erp
)
from engine.helpers import wacc_vaegtet
from engine.validation import rd_kapitalisering, vaelg_beta, valuta_omregning



# Selskabets eget udtraek = filnavnene i _H46_UDTRAEK herunder; modellen og analyser maa ikke
# kunne vaere eget belaeg. Skrevet lokalt, fordi motoren ikke importerer source_audit.
_H46_UDTRAEK = re.compile(r"(10K|10Q|20F|6K|STATEMENTS)_[\w.\-]*\.md")


class BalanceKapitalResultat(NamedTuple):
    B: object
    base_navn: object
    beta_noter: object
    erp_h: object
    fcff_basis: object
    fx: object
    fx_rec: object
    add_back: object
    beta: object
    beta_bottom_up: object
    buffer: object
    capex_intensity: object
    cash: object
    dcf_base: object
    dcf_label: object
    debt: object
    equity: object
    erp: object
    ev: object
    fcf: object
    fcf_sbc_reported: object
    fcff: object
    fcff_effekt: object
    fcff_fallback_grund: object
    fcff_retning: object
    fcff_sbc: object
    g_fcff: object
    g_fcff_sbc: object
    g_reported: object
    g_reported_grundlag: object
    goodwill: object
    goodwill_pct: object
    goodwill_samlet: object
    gross_debt: object
    invested_capital: object
    k_pref: object
    kd: object
    ke: object
    market_cap: object
    max_rating: object
    moat_spread: object
    nci: object
    net_debt: object
    non_op_income_after_tax: object
    owner_earnings: object
    owner_earnings_yield: object
    preferred: object
    price: object
    rd_adjusted: object
    rdcf: object
    roic: object
    roic_tangible: object
    sbc_material: object
    sbc_treatment: object
    shares: object
    surplus_cash: object
    wacc: object
    wacc_gross: object
    wd: object
    we: object
    wp: object


def _rt1_balance_kapital(T, capex, ccy, cfo, ebit_core, errors, interest_paid, is_buy, m, max_rating, nopat, notes, rev, rf, sbc, t_eff, t_shield, warnings):
    B = m["balance"]
    debt, cash = B["total_debt"], B["cash_and_st_investments"]
    buffer = max(0.02 * rev, B.get("fixed_costs_30_days") or 0)
    cash, _kasse_rente, lti, mes, nms = _vaerdipapirer_til_kasse(B, cash, notes, t_shield)
    surplus_cash = max(0.0, cash - buffer)
    _overskud_rente = max(0.0, _kasse_rente - buffer)
    leases, pension = B.get("operating_leases") or 0, B.get("pension_deficit") or 0
    if pension < 0:
        taksonomi("information",
                  f"[Pension] 'pension_deficit' er {pension:,.1f}, altsaa et pensionsOVERSKUD, som "
                  "saenker finansieringsbehovet. Det findes (Amrize og ServiceNow har det), men det "
                  "er ogsaa signaturen paa et vendt fortegn - bekraeft mod balancen.",
                  errors, warnings, notes)
    preferred, supplier_fin = B.get("preferred_stock") or 0, B.get("supplier_finance_programs") or 0
    nci = B.get("noncontrolling_interests") or 0
    if nci < 0:
        taksonomi("information",
                  f"[Minoriteter] 'noncontrolling_interests' er {nci:,.1f}: minoritetsejerne har en "
                  "underskudssaldo, som SAENKER broen fra EV til egenkapital. Det findes (Amrize), men "
                  "det er ogsaa signaturen paa et vendt fortegn - bekraeft mod balancen.",
                  errors, warnings, notes)
    gross_debt = debt + leases + pension + preferred + supplier_fin + nci  # finansieringskrav (brutto) inkl. minoriteter
    net_debt = gross_debt - surplus_cash                                  # EV↔equity-broen
    equity, goodwill = B["equity"], B.get("goodwill") or 0

    shares = m["diluted_shares"]
    price = m["spot_price"]
    _vejet = None
    for _blok in ("ytd_current", "fy", "ttm"):
        _v = (m.get(_blok) or {}).get("weighted_average_diluted_shares")
        if num(_v):
            _vejet = _v
            break
    _udestaaende = (m.get("balance") or {}).get("shares_outstanding_current")
    if num(_vejet) and _vejet > 0:
        _afv = shares / _vejet - 1
        if abs(_afv) > 0.01:
            _msg = (f"[Aktieantal] Modellen dividerer med {shares:,.1f} aktier, men periodens vejede "
                    f"gennemsnit af udvandede aktier er {_vejet:,.1f} ({_afv:+.1%} fra hinanden). "
                    f"Scenariernes EPS er regnet på det vejede gennemsnit, så en anden divisor "
                    f"giver en markedsværdi, der ikke svarer til den indtjening, den bygger på. "
                    f"Ret divisoren: 'diluted_shares' skal ligge inden for 1 % af periodens vejede "
                    f"gennemsnit af udvandede aktier ({_vejet:,.1f}, samme periode som scenariernes EPS). "
                    f"En anden divisor kan ikke erklæres - fejlen er en datafejl og stopper uanset, "
                    f"hvad der skrives.")
            taksonomi("datafejl", _msg, errors, warnings, notes)
    else:
        warnings.append(
            "[Aktieantal] 'weighted_average_diluted_shares' mangler, så divisoren kan ikke holdes "
            "op mod den indtjening, scenarierne bygger på.")
    # Regnskabsvalutaen er regnevalutaen: kursen omsaettes TIL regnskabsvalutaen her, og pris-kursen
    # gaar den modsatte vej (x _fx).
    _fx, _fx_rec = valuta_omregning(m)
    market_cap = shares * (price / _fx if _fx_rec else price)
    if num(_udestaaende) and _udestaaende > 0 and num(shares) and shares > 0:
        _spaend = _udestaaende / shares - 1
        if abs(_spaend) > 0.02:
            taksonomi("information",
                      f"[Aktieantal] På balancedagen var der {_udestaaende:,.1f} aktier mod de "
                      f"{shares:,.1f}, motoren dividerer med ({_spaend:+.1%}). Det vejede gennemsnit "
                      f"hører til den indtjening, der er tjent OVER perioden; antallet på balancedagen "
                      f"hører til den værdi, en aktie har I DAG. Enhver værdi pr. aktie herunder ligger "
                      f"{abs(_spaend):.1%} fra den, det andet tal ville give.", errors, warnings, notes)
    elif num(T.get("buybacks")) and T["buybacks"] > 0 and num(market_cap) and market_cap > 0:
        _tilbage = T["buybacks"] / market_cap
        if _tilbage > 0.01:
            _msg = (f"[Aktieantal] Modellen køber aktier tilbage for {T['buybacks']:,.1f}, altså "
                    f"{_tilbage:.1%} af markedsværdien, men angiver ikke "
                    f"'balance.shares_outstanding_current'. Tilbagekøb gør det vejede gennemsnit, "
                    f"motoren dividerer med ({shares:,.1f}), højere end antallet ved periodens "
                    f"slutning - og markedsværdien, EV, FCF-yieldet og Reverse DCF'ens g hviler på "
                    f"det tal. Aflæs antallet på balancedagen i regnskabet og sæt det ind.")
            warnings.append(_msg)
    # Stoerrelsesvagten er en HARD STOP uden [Politik]/[MoS]/[Kildedækning]-maerkat, saa fejlen
    # lander i 'matematik' og ikke kan dispenseres.
    for _stoerrelse_navn, _stoerrelse_kilde, _stoerrelse_felt in (
            ("kasse", "balance.cash_and_st_investments", B["cash_and_st_investments"]),
            ("total_debt", "balance.total_debt", debt),
            ("leasing", "balance.operating_leases", leases),
            ("pension", "balance.pension_deficit", pension),
            ("praeference", "balance.preferred_stock", preferred),
            ("leverandoerfinansiering", "balance.supplier_finance_programs", supplier_fin),
            ("minoriteter", "balance.noncontrolling_interests", nci),
            ("langfristede vaerdipapirer", "balance.long_term_investments",
             lti if B.get("long_term_investments_is_surplus_cash") is True else None),
            ("noterede aktier", "balance.marketable_equity_securities", mes),
            ("unoterede værdipapirer", "balance.non_marketable_securities", nms)):
        if num(_stoerrelse_felt) and _stoerrelse_felt > STOERRELSESVAGT_GRAENSE * market_cap:
            errors.append(
                f"[Størrelse] '{_stoerrelse_kilde}' = {_stoerrelse_felt:,.1f} er "
                f"{_stoerrelse_felt / market_cap:.1f}x markedsværdien ({market_cap:,.1f} = "
                f"{shares:,.1f} aktier × {price:,.2f}"
                + (f" ÷ kursfaktor {_fx:g}" if _fx_rec else "")
                + f"). Grænsen er {STOERRELSESVAGT_GRAENSE:.1f}x "
                "(målt over 43 modeller: største rigtige forhold 0,86 - DDI/kasse, "
                "mindste ×1000-skalafejl 39,97). En skalafejl (fx tusinder læst som millioner) "
                "passerer ellers tavst ved HOLD.")
    ev = market_cap + net_debt

    # FCFF skal vaere ugearet og fri for afkast af overskudskassen, som allerede ligger i EV-broen,
    # ellers taelles kassen to gange.
    fcf = (cfo - capex) if num(cfo) else None
    # Renter staar i driften under amerikansk praksis, men kan staa under finansiering/investering under
    # IFRS; justeres der for dem alligevel, traekkes de fra to gange. Derfor kraeves 'accounting_standard'.
    _standard = str(m.get("accounting_standard") or "").strip().upper() or None
    if _standard and _standard not in REGNSKABSSTANDARDER:
        errors.append(f"[Regnskabsstandard] '{m.get('accounting_standard')}' er ukendt. "
                      f"Vælg {' eller '.join(REGNSKABSSTANDARDER)}.")
        _standard = None
    if _standard is None:
        _msg = ("[Regnskabsstandard] 'accounting_standard' mangler. Standarden afgør, om renternes "
                "plads i pengestrømsopgørelsen er bundet eller et valg, selskabet selv har truffet - "
                "og motoren har hidtil gættet den ud fra valutaen. Et selskab kan rapportere i dollar "
                "under IFRS. Vælg " + " / ".join(REGNSKABSSTANDARDER) + ".")
        errors.append(_msg)
    if _standard not in STANDARD_MED_BUNDET_RENTE:
        _mangler = [f for f in ("interest_paid_in_cfo", "interest_income_in_cfo") if m.get(f) is None]
        if _mangler:
            _hvem = (f"regnskabsstandarden er {_standard}" if _standard
                     else f"regnskabsstandarden ikke er angivet (valuta {ccy})")
            _msg = (f"[Renteplacering] {', '.join(_mangler)} er ikke angivet, og {_hvem}. Motoren "
                    f"antager da, at renterne står i driftens pengestrøm. Under IFRS er placeringen "
                    f"selskabets eget valg - står de under finansiering eller investering, justerer "
                    f"motoren for beløb, pengestrømmen ikke indeholder, altså et fradrag to gange. "
                    f"Læs placeringen i selskabets egen pengestrømsopgørelse og angiv begge felter.")
            errors.append(_msg)
    interest_in_cfo = m.get("interest_paid_in_cfo") is not False
    interest_income = T.get("interest_income")
    surplus_share = (_overskud_rente / _kasse_rente) if _kasse_rente > 0 else 0.0
    non_op_income_after_tax = None
    if fcf is None:
        fcff = fcff_sbc = None
    else:
        add_back = (interest_paid or 0) * (1 - t_shield) if interest_in_cfo else 0.0
        non_op_income_after_tax = ((interest_income or 0) * surplus_share * (1 - t_shield)
                                   if m.get("interest_income_in_cfo") is not False else 0.0)
        fcff = fcf + add_back - non_op_income_after_tax
        fcff_sbc = fcff - sbc
        _fcff_basis = "addback_applied"
        _fcff_dir = "not_applicable"
        if debt > 0 and interest_paid is None and interest_in_cfo:
            _led = [(_n, (m.get(_b) or {}).get("interest_paid"))
                    for _n, _b in (("året", "fy"), ("år-til-dato", "ytd_current"),
                                   ("samme periode sidste år", "ytd_prior"))]
            _tomme = [_n for _n, _v in _led if not num(_v)]
            _fyldte = [_n for _n, _v in _led if num(_v)]
            _hvad = ("Alle tre led mangler." if len(_tomme) == 3 else
                     f"{', '.join(_fyldte).capitalize()} står allerede i modellen; "
                     f"det er {' og '.join(_tomme)}, der mangler.")
            _fcff_basis = "reported_fallback"
            _fcff_dir = "g_overstated"
            _msg_fcff = (
                      "[FCFF] Selskabet har gæld, men 'interest_paid' mangler i TTM: FCFF sættes = rapporteret FCF, "
                      f"altså uden rentetillæg (retningen står i metrics.reverse_dcf.fcff_g_direction: "
                      f"{_fcff_dir!r}). TTM-broen er året + år-til-dato − samme periode sidste år, så ét tomt led "
                      f"slår hele tallet ud. {_hvad} Aflæs 'Interest paid' i pengestrømsnotens afsnit om betalte "
                      "renter og skatter - det er et KONTANTBELØB og ikke resultatopgørelsens renteudgift. "
                      "En manglende post er ikke nul: uden renten er pengestrømmen ikke målt.")
            # Hvert tomt led erklaeret IKKE_RAPPORTERET med belaeg fil:linje giver politik med loft HOLD;
            # alt andet er datafejl = HARD STOP.
            _belag = _h46_belag(m)
            if _belag:
                _l21 = f"{POLICY} " + _msg_fcff + f" Erklæret ikke rapporteret, belæg {_belag}."
                # Kun den dokumenterede note fritages for reglen, naar renten er bevist
                # uvaesentlig mod baade NOPAT (< 2 %) og normaliseret FCFF (< 5 %).
                _kd_h75 = m.get("cost_of_debt_pretax")
                _mcx_h75 = m.get("maintenance_capex")
                _ref_fcff = fcff_sbc
                if num(fcff_sbc) and num(_mcx_h75) and 0 < _mcx_h75 <= capex + 1e-6:
                    _ref_fcff = fcff_sbc + (capex - _mcx_h75)
                _rente_m = (gross_debt * _kd_h75 * (1 - t_shield)
                            if num(gross_debt) and num(_kd_h75) else None)
                _h75_fri = (num(_kd_h75) and _kd_h75 > 0 and num(_rente_m)
                            and num(nopat) and nopat > 0 and _rente_m < 0.02 * nopat
                            and num(_ref_fcff) and _ref_fcff > 0
                            and _rente_m < 0.05 * _ref_fcff)
                if _h75_fri:
                    warnings.append(
                        _l21 + f" Den maksimale rente-effekt efter skat er {_rente_m:,.1f}, altså "
                        f"{_rente_m / nopat:.2%} af NOPAT og {_rente_m / _ref_fcff:.2%} af "
                        "normaliseret FCFF; posten bærer advarslen og ikke HOLD-loftet.")
                else:
                    max_rating = taksonomi("politik", _l21, errors, warnings, notes, max_rating,
                                           loft="HOLD")
            else:
                taksonomi("datafejl", _msg_fcff, errors, warnings, notes)
        if interest_income is None and _overskud_rente > 0.10 * market_cap:
            taksonomi("datafejl",
                      f"[FCFF] Overskudskassen er {_overskud_rente/market_cap:.0%} af markedsværdien, men 'interest_income' "
                      "mangler: kassens afkast bliver liggende i FCFF, samtidig med at kassen trækkes ud i EV-broen "
                      "(dobbelttælling, som overvurderer værdien). Aflæs renteindtægten fra resultatopgørelsen.",
                      errors, warnings, notes)
    fcf_sbc_reported = (fcf - sbc) if fcf is not None else None
    # Owner Earnings = CFO - vedligeholdelses-capex - SBC. Capex er et SKOEN og regnes kun, naar det er
    # angivet; 0.0 er et eksplicit skoen, derfor num() og ikke sandhedstest.
    _mcx_oe = m.get("maintenance_capex")
    owner_earnings = (cfo - _mcx_oe - sbc) if num(_mcx_oe) else None
    owner_earnings_yield = safe_div(owner_earnings, market_cap) if owner_earnings is not None else None
    capex_intensity = safe_div(capex, rev)

    # SBC-behandling skal vaelges eksplicit, naar SBC er vaesentlig: at traekke den fra OG indregne
    # udvanding straffer SBC to gange.
    sbc_treatment = (m.get("sbc_treatment") or "").lower().strip() or None
    if sbc_treatment and sbc_treatment not in SBC_TREATMENTS:
        errors.append(f"[SBC] 'sbc_treatment' = '{sbc_treatment}' er ukendt. Vælg 'cashflow'.")
        sbc_treatment = None
    sbc_material = bool(sbc) and ((num(rev) and rev > 0 and sbc / rev > 0.05)
                                  or (num(fcff) and fcff > 0 and sbc / fcff > 0.10))
    if sbc_material and not sbc_treatment:
        msg = (f"[SBC] SBC ({sbc:,.1f}) er væsentlig, men 'sbc_treatment' mangler. Vælg 'cashflow' (SBC trækkes fra "
               "pengestrømmen, og aktieantallet holdes fast). Uden valget regnes der konservativt "
               "(SBC trukket fra).")
        taksonomi("datafejl", msg, errors, warnings, notes)
    _base_navn, dcf_label = DCF_BASER.get(sbc_treatment, DCF_BASER[None])
    dcf_base = fcff_sbc

    # Kapitalomkostning: vaegtene bygger paa brutto-finansieringskrav; ved NETTOKASSE gulv WACC = Ke,
    # ellers puster bruttovaegte nutidsvaerdien op.
    _marked_beta = erp_marked(ccy, m.get("erp_market"))
    beta, beta_bottom_up, _beta_noter, _beta_advarsler = vaelg_beta(
        m, t_shield, market_cap, gross_debt, _marked_beta, net_debt)
    notes.extend(_beta_noter)
    warnings.extend(_beta_advarsler)
    # Husets ERP pr. marked er standarden; modellens eget tal bruges kun, naar 'erp_begrundelse' baerer
    # en kilde OG en dato.
    _erp_h = vaelg_erp(_marked_beta, m)
    erp = _erp_h["anvendt"]
    if num(_erp_h["standard"]) and _erp_h["kilde"] == "husets standard":
        if _erp_h["afviger"]:
            notes.append(
                f"{POLICY} [ERP] Husets standard for markedet er {_erp_h['standard']:.2%} "
                f"(macro_benchmarks.md §2, {ERP_HUS_KILDE}, {ERP_HUS_DATO}). Modellen skriver "
                f"{_erp_h['models_erp']:.2%} uden en 'erp_begrundelse' med kilde og dato, saa Ke "
                f"regnes paa husets tal. Skal modellens eget tal bruges, skal begrundelsen staa i "
                f"'erp_begrundelse'.")
        else:
            notes.append(
                f"{POLICY} [ERP] Husets standard for markedet: {_erp_h['standard']:.2%} "
                f"(macro_benchmarks.md §2, {ERP_HUS_KILDE}, {ERP_HUS_DATO}). Modellen bruger "
                f"samme tal.")
    elif str(_erp_h["kilde"]).startswith("erp_begrundelse"):
        notes.append(
            f"{POLICY} [ERP] Modellens ERP {_erp_h['anvendt']:.2%} afviger fra husets "
            f"{_erp_h['standard']:.2%} og bruges efter 'erp_begrundelse': "
            f"{_erp_h['begrundelse']}.")
    ke = rf + beta * erp
    kd, k_pref = m.get("cost_of_debt_pretax") or 0, m.get("preferred_coupon") or 0
    total_cap = market_cap + gross_debt
    we = (market_cap + nci) / total_cap if total_cap else 1.0
    wd = (gross_debt - preferred - nci) / total_cap if total_cap else 0.0
    wp = preferred / total_cap if total_cap else 0.0
    wacc_gross = we * ke + wd * kd * (1 - t_shield) + wp * k_pref
    # WACC vaegtes med nettofinansieringskravet; reglen staar i wacc_vaegtet().
    wacc = wacc_vaegtet(ke, kd, k_pref, t_shield, market_cap, gross_debt, net_debt, preferred, nci)
    if net_debt <= 0 and gross_debt > 0:
        warnings.append(f"{POLICY} [WACC] Nettokasse ({net_debt:,.1f}): driften er ikke gældsfinansieret, så WACC sættes = Ke "
                        f"({ke:.2%}) i stedet for den bruttovægtede {wacc_gross:.2%}. Bruttovægtene ville regne "
                        "kapitalomkostningen på en større kapitalbase end den EV, pengestrømmen diskonteres mod.")
    # Et manglende input er ikke en oekonomisk omkostning paa nul: gaeld til 0 % traekker WACC ned og
    # haever enhver nutidsvaerdi. Under 5 % af kapitalbasen er virkningen forsvindende.
    gaeld_uden_pref = gross_debt - preferred - nci
    vaesentlig_gaeld = total_cap > 0 and gaeld_uden_pref > 0.05 * total_cap
    if gaeld_uden_pref > 0 and kd == 0:
        msg = (f"[WACC] Rentebaerende gaeld/leasing {gaeld_uden_pref:,.1f} "
               f"({gaeld_uden_pref/total_cap:.0%} af kapitalbasen), men 'cost_of_debt_pretax' mangler eller er 0. "
               "Nul er ikke et manglende tal: det fjerner baade gaeldsomkostningen og skatteskjoldet og "
               "traekker WACC kunstigt ned. Aflaes den effektive rente (renteudgift / gennemsnitlig "
               "rentebaerende gaeld) og angiv den.")
        (errors if vaesentlig_gaeld else warnings).append(msg)
    if preferred > 0 and k_pref == 0:
        msg = (f"[WACC] Praeferenceaktier {preferred:,.1f}, men 'preferred_coupon' mangler eller er 0. "
               "Kuponen er en reel omkostning og skal angives.")
        errors.append(msg)

    # Et angivet 'noncontrolling_interests' betyder, at egenkapitalen er moderselskabets andel;
    # en samlet egenkapitallinje indeholder dem og de traekkes ud.
    _equity_er_moderselskabets = nci != 0
    invested_capital = (equity + gross_debt - surplus_cash
                        - preferred - (0 if _equity_er_moderselskabets else nci))
    roic = safe_div(nopat, invested_capital) if invested_capital > 0 else None
    roic_tangible = safe_div(nopat, invested_capital - goodwill) if (invested_capital - goodwill) > 0 else None
    moat_spread = (roic - wacc) if roic is not None else None
    rd_adjusted = rd_kapitalisering(m.get("rd_expense_history"), ebit_core, invested_capital, t_eff)
    # Goodwill-reglen hviler paa den SAMLEDE opkoebte post (goodwill plus immaterielle aktiver);
    # hvor goodwill-linjen allerede er summen, ville forholdet fordobles - derfor vaernet her.
    intangibles = B.get("intangibles")
    goodwill_samlet, _dobbelt = goodwill, False
    if num(intangibles) and intangibles > 0:
        if abs(intangibles - goodwill) < 1e-9:
            _dobbelt = True
            errors.append(
                f"[Goodwill] 'intangibles' ({intangibles:,.1f}) er PRAECIS lig 'goodwill'. Det er "
                f"signaturen paa en sammenlagt balancelinje - regnskabet opgoer de to under ét, og "
                f"begge felter er skrevet fra den samme raekke. Laegges de sammen, taelles posten to "
                f"gange, og forholdet til egenkapitalen fordobles. Reglen bruger derfor goodwill "
                f"alene. Find den raekke, der opgoer de immaterielle aktiver ALENE - findes den "
                f"ikke, har selskabet ikke tallet, og 'intangibles' skal staa tomt.")
        else:
            goodwill_samlet = goodwill + intangibles
    goodwill_pct = safe_div(goodwill_samlet, equity) if equity > 0 else None

    # --- Reverse DCF: g = (EV·WACC − FCFF)/(EV + FCFF) ---
    def rdcf(f):
        return (ev * wacc - f) / (ev + f) if num(f) and (ev + f) != 0 else None
    # g_reported er samme regnestykke paa den URENSEDE pengestroem (CFO - capex), maalt med EV og WACC
    # med vilje: forskellen til g_fcff er rentetillaegget. Tallet baerer ingen regel.
    g_fcff, g_fcff_sbc, g_reported = rdcf(fcff), rdcf(fcff_sbc), rdcf(fcf)
    g_reported_grundlag = ("egenkapitalpengestroem (CFO - capex) maalt med EV og WACC - et foer/efter-tal "
                           "for rentetillaegget, ikke en egenkapital-formel (netto-laaneoptagelsen findes "
                           "ikke i modellen)")
    if _fcff_basis == "reported_fallback":
        fcff_fallback_grund = ("'interest_paid' kunne ikke dannes for TTM: aaret OG begge "
                               "sammenligningsled staar tomme i TTM-broen (aaret + aar-til-dato "
                               "- samme periode sidste aar), saa rentetillaegget kendes ikke.")
        fcff_retning = "g_overstated"
        fcff_effekt = ("det manglende led er lagt ind som nul i stedet for rentetillaegget. "
                       "Maalt 27-09-2026 har INGEN model i datasættet en negativ 'interest_paid' "
                       "(20 positive, 10 nul, 0 negative), saa udeladelsen kan kun traekke FCFF "
                       "ned og g op - retningen er maalt. Hvor MEGET g flytter sig, kan ikke "
                       "opgoeres her: det manglende led ER det manglende input.")
    else:
        fcff_fallback_grund = None
        fcff_retning = "unknown"
        fcff_effekt = None
    if fcff is not None and fcff <= 0:
        notes.append("Reverse DCF på negativ/nul FCFF: g > WACC betyder, at markedet forudsætter fuld vending af pengestrømmen.")
    return BalanceKapitalResultat(
        B=B,
        base_navn=_base_navn,
        beta_noter=_beta_noter,
        erp_h=_erp_h,
        fcff_basis=_fcff_basis,
        fx=_fx,
        fx_rec=_fx_rec,
        add_back=add_back,
        beta=beta,
        beta_bottom_up=beta_bottom_up,
        buffer=buffer,
        capex_intensity=capex_intensity,
        cash=cash,
        dcf_base=dcf_base,
        dcf_label=dcf_label,
        debt=debt,
        equity=equity,
        erp=erp,
        ev=ev,
        fcf=fcf,
        fcf_sbc_reported=fcf_sbc_reported,
        fcff=fcff,
        fcff_effekt=fcff_effekt,
        fcff_fallback_grund=fcff_fallback_grund,
        fcff_retning=fcff_retning,
        fcff_sbc=fcff_sbc,
        g_fcff=g_fcff,
        g_fcff_sbc=g_fcff_sbc,
        g_reported=g_reported,
        g_reported_grundlag=g_reported_grundlag,
        goodwill=goodwill,
        goodwill_pct=goodwill_pct,
        goodwill_samlet=goodwill_samlet,
        gross_debt=gross_debt,
        invested_capital=invested_capital,
        k_pref=k_pref,
        kd=kd,
        ke=ke,
        market_cap=market_cap,
        max_rating=max_rating,
        moat_spread=moat_spread,
        nci=nci,
        net_debt=net_debt,
        non_op_income_after_tax=non_op_income_after_tax,
        owner_earnings=owner_earnings,
        owner_earnings_yield=owner_earnings_yield,
        preferred=preferred,
        price=price,
        rd_adjusted=rd_adjusted,
        rdcf=rdcf,
        roic=roic,
        roic_tangible=roic_tangible,
        sbc_material=sbc_material,
        sbc_treatment=sbc_treatment,
        shares=shares,
        surplus_cash=surplus_cash,
        wacc=wacc,
        wacc_gross=wacc_gross,
        wd=wd,
        we=we,
        wp=wp,
    )


def _h46_belag(m):
    """'fil:linje' hvis HVERT tomt interest_paid-led er erklaeret IKKE_RAPPORTERET med et belaeg i
    selskabets eget udtraek; linjen skal rumme baade 'blev IKKE fundet' og 'betalt rente'. Ellers None."""
    sti = m.get(MODEL_STI_NOEGLE)
    if not sti:
        return None
    led = ("ttm",) if isinstance(m.get("ttm"), dict) and m.get("ttm") else ("fy", "ytd_current", "ytd_prior")
    belag, filer = [], {}
    for _b in led:
        if num((m.get(_b) or {}).get("interest_paid")):
            continue
        e = (m.get("felt_status") or {}).get(f"{_b}.interest_paid")
        if not isinstance(e, dict) or e.get("status") != "IKKE_RAPPORTERET":
            return None
        r = re.search(r"([\w.\-]+):(\d+)", str(e.get("belag") or ""))
        if not r or not _H46_UDTRAEK.fullmatch(r.group(1)) or int(r.group(2)) < 1:
            return None
        try:
            if r.group(1) not in filer:
                with open(os.path.join(os.path.dirname(sti), r.group(1)), encoding="utf-8") as f:
                    filer[r.group(1)] = f.read().split("\n")
            linje = filer[r.group(1)][int(r.group(2)) - 1]
        except (OSError, IndexError, ValueError):
            return None
        if "blev IKKE fundet" not in linje or "betalt rente" not in linje:
            return None
        belag.append(f"{r.group(1)}:{r.group(2)}")
    return ", ".join(dict.fromkeys(belag)) or None


def _vaerdipapirer_til_kasse(B, cash, notes, t_shield):
    """Medregn likvide/noterede/unoterede (netto af t_shield) vaerdipapirer i kassen."""
    lti = B.get("long_term_investments")
    if B.get("long_term_investments_is_surplus_cash") is True and num(lti) and lti > 0:
        cash = cash + lti
        notes.append(f"[Langfristede værdipapirer] {lti:,.1f} tælles som overskudskasse, fordi modellen "
                     "erklærer dem likvide (long_term_investments_is_surplus_cash).")
    _kasse_rente = cash  # aktieposter (mes/nms) baerer udbytte/kursvinding, ikke renteindtægt
    mes = B.get("marketable_equity_securities")
    if num(mes) and mes > 0:
        cash = cash + mes
        notes.append(f"[Noterede aktieinvesteringer] {mes:,.1f} tælles som overskudskasse: posten er "
                     "noteret (niveau 1) og afkastet er fjernet fra kerne-EPS.")
    nms = B.get("non_marketable_securities")
    if num(nms) and nms > 0:
        _nms_net = nms * (1.0 - t_shield)
        cash = cash + _nms_net
        notes.append(f"[Unoterede værdipapirer] {nms:,.1f} medregnes netto efter latent skat "
                     f"({t_shield:.1%}) som {_nms_net:,.1f} i overskudskassen.")
    return cash, _kasse_rente, lti, mes, nms
