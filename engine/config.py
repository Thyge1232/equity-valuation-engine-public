"""Konfiguration, data og basisfunktioner: makrodata, Rf/skat/ERP/beta, taksonomi og tærskler.
Indlæser engine/data og docs/macro_benchmarks.md; output er konstanter og opslag."""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date


_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _til_frozenset_tekst(v):
    """Validerer en liste af tekster og returnerer et frozenset."""
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise TypeError("en liste af tekster")
    return frozenset(v)


def _til_tuple_liste(v):
    """Validerer en liste og returnerer en tuple."""
    if not isinstance(v, list):
        raise TypeError("en liste")
    return tuple(v)


def _til_tuple_raekker(v):
    """Validerer en liste af rækker og returnerer tuples af tuples."""
    if not isinstance(v, list) or not all(isinstance(r, list) for r in v):
        raise TypeError("en liste af rækker (lister)")
    return tuple(tuple(r) for r in v)


def _tupler(v):
    """Validerer en liste af rækker og returnerer tuples."""
    if not isinstance(v, list) or not all(isinstance(r, list) for r in v):
        raise TypeError("en liste af rækker (lister)")
    return [tuple(r) for r in v]


def _tupler_pr_noegle(v):
    """Validerer et objekt af rækkelister og returnerer tuples pr. nøgle."""
    if not isinstance(v, dict):
        raise TypeError("et objekt med lister af rækker")
    for r in v.values():
        if not isinstance(r, list) or not all(isinstance(x, list) for x in r):
            raise TypeError("et objekt med lister af rækker")
    return {k: _tupler(r) for k, r in v.items()}


_TYPE = {
    "SOFTWARE_BRANCHER": _til_frozenset_tekst,
    "BRB_REKKE_NI": _til_tuple_liste, "BRB_REKKE_SALG": _til_tuple_liste,
    "BRB_KLASSER": _til_tuple_raekker,
    "BRB_NETTO_FULD": _tupler, "BRB_SALG_FULD": _tupler,
    "BRB_NETTO_DECIL": _tupler_pr_noegle, "BRB_SALG_DECIL": _tupler_pr_noegle,
}


_PAAKRAEVEDE_FILER = ("basisrater.json", "beta.json", "konsensus.json", "makro.json")


_PAAKRAEVEDE_NOEGLER = {
    "BENCHMARK_RF_METADATA": "makro.json",
    "STATUTORY_TAX_METADATA": "makro.json",
    "BETA_BRANCHE_METADATA": "beta.json",
    "BETA_BRANCHE_METADATA_REGION": "beta.json",
    "SOFTWARE_BRANCHER": "beta.json",
    "BRB_REKKE_NI": "basisrater.json",
    "BRB_NETTO_FULD": "basisrater.json",
    "BRB_NETTO_DECIL": "basisrater.json",
    "BRB_KLASSER": "basisrater.json",
    "BRB_REKKE_SALG": "basisrater.json",
    "BRB_SALG_FULD": "basisrater.json",
    "BRB_SALG_DECIL": "basisrater.json",
    "DEFLATOR_2015": "basisrater.json",
    "KONSENSUS_EPS_5Y": "konsensus.json",
    "VALUTA_USD_METADATA": "makro.json",
}


def laes(fil: str, mappe: str | None = None) -> dict:
    """Navn -> værdi fra én datafil, med typerne genskabt; ValueError ved manglende fil eller ugyldigt indhold."""
    mappe = _DATA if mappe is None else mappe
    sti = os.path.join(mappe, fil)
    try:
        with open(sti, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError as exc:
        raise ValueError(f"{fil}: datafilen findes ikke i '{mappe}'") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"{fil}: ugyldig JSON ({exc})") from exc
    except OSError as exc:
        raise ValueError(f"{fil}: kunne ikke læses ({exc})") from exc
    if not isinstance(d, dict):
        raise ValueError(f"{fil}: JSON-roden skal være et objekt, ikke {type(d).__name__}")
    ud = {}
    for k, v in d.items():
        if k.startswith("_"):
            continue
        konverter = _TYPE.get(k)
        if konverter is None:
            ud[k] = v
            continue
        try:
            ud[k] = konverter(v)
        except TypeError as exc:
            raise ValueError(
                f"{fil}: nøglen '{k}' har en ugyldig type {type(v).__name__}; forventede {exc}"
            ) from exc
    return ud


def _loes_valuta_metadata(raa, fil: str = "makro.json") -> dict:
    """Opløser alias i VALUTA_USD_METADATA; ValueError hvis et alias ikke findes."""
    if not isinstance(raa, dict):
        raise ValueError(
            f"{fil}: nøglen 'VALUTA_USD_METADATA' skal være et objekt, ikke {type(raa).__name__}"
        )
    ud = {}
    for k, v in raa.items():
        if isinstance(v, dict) and "alias" in v:
            alias = v["alias"]
            if not isinstance(alias, str) or alias not in raa:
                raise ValueError(
                    f"{fil}: VALUTA_USD_METADATA['{k}'] peger på et ugyldigt alias {alias!r}; "
                    "nøglen findes ikke i VALUTA_USD_METADATA"
                )
            ud[k] = raa[alias]
        else:
            ud[k] = v
    return ud


def indlaes_data(mappe: str | None = None) -> dict:
    """Indlæser alle JSON-datafiler i mappen (standard engine/data) og validerer nøgler og typer."""
    mappe = _DATA if mappe is None else mappe
    if not os.path.isdir(mappe):
        raise ValueError(f"Datamappen '{mappe}' findes ikke eller er ikke en mappe")
    filer = sorted(f for f in os.listdir(mappe) if f.endswith(".json"))
    for fil in _PAAKRAEVEDE_FILER:
        if fil not in filer:
            raise ValueError(f"Datafilen '{fil}' mangler i '{mappe}'")
    alle = {}
    for fil in filer:
        alle.update(laes(fil, mappe=mappe))
    for noegle, fil in _PAAKRAEVEDE_NOEGLER.items():
        if noegle not in alle:
            raise ValueError(f"{fil}: påkrævet nøgle '{noegle}' mangler i datasættet")
    alle["VALUTA_USD_METADATA"] = _loes_valuta_metadata(
        alle["VALUTA_USD_METADATA"], _PAAKRAEVEDE_NOEGLER["VALUTA_USD_METADATA"])
    return alle


_ALLE = indlaes_data()
BENCHMARK_RF_METADATA = _ALLE["BENCHMARK_RF_METADATA"]
STATUTORY_TAX_METADATA = _ALLE["STATUTORY_TAX_METADATA"]
BETA_BRANCHE_METADATA = _ALLE["BETA_BRANCHE_METADATA"]
BETA_BRANCHE_METADATA_REGION = _ALLE["BETA_BRANCHE_METADATA_REGION"]
SOFTWARE_BRANCHER = _ALLE["SOFTWARE_BRANCHER"]
BRB_REKKE_NI = _ALLE["BRB_REKKE_NI"]
BRB_NETTO_FULD = _ALLE["BRB_NETTO_FULD"]
BRB_NETTO_DECIL = _ALLE["BRB_NETTO_DECIL"]
BRB_KLASSER = _ALLE["BRB_KLASSER"]
BRB_REKKE_SALG = _ALLE["BRB_REKKE_SALG"]
BRB_SALG_FULD = _ALLE["BRB_SALG_FULD"]
BRB_SALG_DECIL = _ALLE["BRB_SALG_DECIL"]
DEFLATOR_2015 = _ALLE["DEFLATOR_2015"]
KONSENSUS_EPS_5Y = _ALLE["KONSENSUS_EPS_5Y"]
VALUTA_USD_METADATA = _ALLE["VALUTA_USD_METADATA"]


BENCHMARK_RF = {k: v["rate"] for k, v in BENCHMARK_RF_METADATA.items()}


RF_MAKS_ALDER_MAANEDER = 12


def _macro_dok_sektion(sti: str, overskrift_praefiks: str):
    ud, inde = [], False
    with open(sti, encoding="utf-8") as fh:
        for linje in fh:
            if linje.startswith("## "):
                inde = linje.startswith(overskrift_praefiks)
                continue
            if inde:
                ud.append(linje)
    return ud


def laes_rf_dokument(sti: str | None = None) -> dict:
    """Læser Rf-benchmarks fra macro_benchmarks.md.
    Returnerer tom dict hvis sektionen mangler; kaster FileNotFoundError hvis filen ikke findes."""
    if sti is None:
        sti = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs",
                           "macro_benchmarks.md")
    ud = {}
    for linje in _macro_dok_sektion(sti, "## 1."):
            celle = [c.strip() for c in linje.strip().strip("|").split("|")]
            if len(celle) != 4 or not re.fullmatch(r"[A-Z]{3}", celle[0]):
                continue
            raa = celle[2].replace("*", "").replace("%", "").replace("\u00a0", "").strip()
            if "," in raa:
                raa = raa.replace(".", "").replace(",", ".")
            try:
                rate = float(raa) / 100.0
            except ValueError:
                continue
            ud[celle[0]] = {"rate": rate, "benchmark": celle[1],
                            "vejledende": "vejledende" in celle[3].lower()}
    return ud


def rf_alder_maaneder(ccy: str, i_dag=None):
    """Returnerer Rf-benchmarkets alder i måneder, eller None hvis valutaen eller datoen mangler."""
    md = BENCHMARK_RF_METADATA.get(ccy)
    if not md:
        return None
    try:
        aar, mnr = (int(x) for x in str(md.get("fastsat", "")).split("-")[:2])
    except ValueError:
        return None
    i_dag = i_dag or date.today()
    return (i_dag.year - aar) * 12 + (i_dag.month - mnr)


def rf_proveniens(ccy: str, i_dag=None):
    """Returnerer Rf-benchmarkets oprindelse og alder, eller None for ukendt valuta."""
    md = BENCHMARK_RF_METADATA.get(ccy)
    if not md:
        return None
    return {"rate": md["rate"], "benchmark": md["benchmark"], "fastsat": md["fastsat"],
            "status": md["status"], "alder_maaneder": rf_alder_maaneder(ccy, i_dag)}


def rf_alder_advarsel(ccy: str, i_dag=None):
    """Returnerer en advarselstekst hvis Rf-benchmarket er for gammelt; ellers None."""
    alder = rf_alder_maaneder(ccy, i_dag)
    if alder is None or alder <= RF_MAKS_ALDER_MAANEDER:
        return None
    md = BENCHMARK_RF_METADATA[ccy]
    return (f"{POLICY} [Rf-lås] Rf for {ccy} ({md['rate']:.2%}, {md['benchmark']}) blev fastsat "
            f"{md['fastsat']} - altså {alder} måneder siden. En rente er markedsdata og forældes i uger, "
            f"ikke i år: opdatér BENCHMARK_RF_METADATA og macro_benchmarks.md §1, og kør analyserne igen.")


STATUTORY_TAX = {k: v["rate"] for k, v in STATUTORY_TAX_METADATA.items()}


STATUTORY_TAX_MAKS_ALDER_MAANEDER = 12


ENTYDIG_SKAT_VALUTA = {"USD", "DKK", "SEK", "JPY"}


def statutory_tax_alder_maaneder(ccy: str, i_dag=None):
    """Returnerer skattesatsens alder i måneder, eller None hvis valutaen eller datoen mangler."""
    md = STATUTORY_TAX_METADATA.get(ccy)
    if not md:
        return None
    try:
        aar, mnr = (int(x) for x in str(md.get("fastsat", "")).split("-")[:2])
    except ValueError:
        return None
    i_dag = i_dag or date.today()
    return (i_dag.year - aar) * 12 + (i_dag.month - mnr)


def statutory_tax_alder_advarsel(ccy: str, i_dag=None):
    """Returnerer en advarselstekst hvis skattesatsen er for gammel; ellers None."""
    alder = statutory_tax_alder_maaneder(ccy, i_dag)
    if alder is None or alder <= STATUTORY_TAX_MAKS_ALDER_MAANEDER:
        return None
    md = STATUTORY_TAX_METADATA[ccy]
    return (f"{POLICY} [Skat-sats] Den lovbestemte skattesats for {ccy} ({md['rate']:.1%}) blev fastsat "
            f"{md['fastsat']} - altså {alder} måneder siden. Skattelovgivning ændrer sig sjældnere end en "
            "rente, men den kan ændre sig: kontrollér satsen og opdatér STATUTORY_TAX_METADATA.")


ERP_MARKET_BY_CCY = {
    "USD": "USA",
    "EUR": "EUROPA", "DKK": "EUROPA", "SEK": "EUROPA", "CHF": "EUROPA", "GBP": "EUROPA",
}


ERP_BAND_METADATA = {
    "USA":    {"lav": 0.0450, "hoej": 0.0500, "fastsat": "2026-09"},
    "EUROPA": {"lav": 0.0500, "hoej": 0.0550, "fastsat": "2026-09"},
    "EM":     {"lav": 0.0550, "hoej": 0.0650, "fastsat": "2026-09"},
}


ERP_HUS_STANDARD = {"USA": 0.0475, "EUROPA": 0.0525, "EM": 0.0600}


ERP_HUS_KILDE = "Damodaran årsdata"


ERP_HUS_DATO = "2026-01"


MAANEDER = ("januar", "februar", "marts", "april", "maj", "juni", "juli",
            "august", "september", "oktober", "november", "december")


def erp_afvigelse_dokumenteret(tekst) -> bool:
    """Afgør om en ERP-begrundelse indeholder både dato og en faglig begrundelse."""
    t = str(tekst or "").strip().lower()
    if len(t) < 8:
        return False
    dato = (re.search('\\b\\d{4}-\\d{2}(-\\d{2})?\\b', t) or re.search('\\b\\d{1,2}[-/.]\\d{1,2}[-/.]\\d{2,4}\\b', t)
            or any(m in t for m in MAANEDER))
    if not dato:
        return False
    uden_tal = re.sub('\\d', " ", t)
    return any(len(w) >= 3 and w not in MAANEDER
               and w not in ("den", "der", "fra", "for", "med")
               for w in uden_tal.split())


def vaelg_erp(marked: str, model: dict) -> dict:
    """Vælger husets eller modellens ERP med oprindelse; dokumenterede afvigelser bevares."""
    hus = ERP_HUS_STANDARD.get(marked)
    begrundelse = str(model.get("erp_begrundelse") or "").strip()
    eget = model.get("erp")
    ud = {"standard": hus, "anvendt": eget, "kilde": "modellens 'erp'",
          "begrundelse": None, "models_erp": eget,
          "afviger": (bool(num(hus) and num(eget) and abs(eget - hus) > 1e-9)
                      if (num(hus) and num(eget)) else None)}
    if not num(hus):
        return ud
    if num(eget) and abs(eget - hus) <= 1e-9:
        ud["kilde"] = "husets standard"
        return ud
    if erp_afvigelse_dokumenteret(begrundelse):
        ud["kilde"] = "erp_begrundelse"
        ud["begrundelse"] = begrundelse
        ekstra = []
        if str(model.get("erp_kilde") or "").strip():
            ekstra.append(f"kilde: {str(model['erp_kilde']).strip()}")
        if str(model.get("erp_dato") or "").strip():
            ekstra.append(f"dato: {str(model['erp_dato']).strip()}")
        if ekstra:
            ud["kilde"] += " (" + ", ".join(ekstra) + ")"
        return ud
    ud["anvendt"] = hus
    ud["kilde"] = "husets standard"
    return ud


FINANSIELLE_BRANCHER = frozenset({"Bank (Money Center)", "Financial Svcs. (Non-bank & Insurance)"})


BETA_AFVIGELSE_GRAENSE = 0.25


def erp_marked(ccy: str, erklaeret=None) -> str:
    """Returnerer ERP-markedet fra erklæringen eller udledt af valutaen."""
    if erklaeret:
        e = str(erklaeret).strip().upper()
        if e in ERP_BAND_METADATA:
            return e
    return ERP_MARKET_BY_CCY.get(ccy, "EM")


def laes_erp_dokument(sti: str | None = None) -> dict:
    """Læser ERP-intervaller og standarder fra macro_benchmarks.md.
    Returnerer tom dict hvis sektionen mangler; kaster FileNotFoundError hvis filen ikke findes."""
    if sti is None:
        sti = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs",
                           "macro_benchmarks.md")
    ud = {}
    for linje in _macro_dok_sektion(sti, "## 2."):
            celle = [c.strip() for c in linje.strip().strip("|").split("|")]
            if len(celle) != 4:
                continue
            navn = celle[0]
            if navn.strip().upper() == "USA":
                marked = "USA"
            elif "europ" in navn.lower():
                marked = "EUROPA"
            elif "emerging" in navn.lower():
                marked = "EM"
            else:
                continue
            m_interval = re.search(r"([\d,]+)\s*-\s*([\d,]+)\s*%", celle[1])
            if not m_interval:
                continue
            lav = float(m_interval.group(1).replace(",", ".")) / 100.0
            hoej = float(m_interval.group(2).replace(",", ".")) / 100.0
            std_raw = celle[2].replace("%", "").replace(",", ".").strip()
            std = float(std_raw) / 100.0 if std_raw and std_raw != "-" else None
            ud[marked] = {"lav": lav, "hoej": hoej, "standard": std}
    return ud


REGNSKABSSTANDARDER = ("US_GAAP", "IFRS", "OTHER")


STANDARD_MED_BUNDET_RENTE = {"US_GAAP"}


BUY_RATINGS = {"BUY", "STRONG BUY", "ACCUMULATE"}


KENDTE_RATINGS = {"BUY", "STRONG BUY", "ACCUMULATE", "HOLD", "HOLD / SPECULATIVE", "SELL", "AVOID", "N/A"}


def normaliser_rating(x) -> str:
    """Normaliserer en ratingtekst til kanonisk engelsk form; ukendte værdier bevares."""
    r = " ".join(str(x or "").split()).upper().replace("O\u0338", "Ø")
    return {"KOEB": "BUY", "KØB": "BUY",
            "STAERKT KOEB": "STRONG BUY", "STÆRKT KØB": "STRONG BUY",
            "BEHOLD": "HOLD", "SAELG": "SELL", "SÆLG": "SELL",
            "UNDGAA": "AVOID", "UNDGÅ": "AVOID"}.get(r, r)


LOFT_RANG = {"BUY": 0, "STRONG BUY": 0, "ACCUMULATE": 0,
             "HOLD": 1, "HOLD / SPECULATIVE": 2, "SELL": 3, "AVOID": 3}


def strengeste(nuvaerende: str, nyt: str) -> str:
    """Returnerer den strengeste af to ratinglofter; ukendte loft bevares uændret."""
    if nyt not in LOFT_RANG:
        return nuvaerende
    return nyt if LOFT_RANG[nyt] > LOFT_RANG.get(nuvaerende, 0) else nuvaerende


ENGINE_SPAERRET = "BLOCKED"


ENGINE_ORD = ("BUY", "HOLD", "SELL", "BLOCKED")


ENGINE_RETNING = {"BUY": 1, "HOLD": 0, "SELL": -1, "BLOCKED": -1, "AVOID": -1}


KONTROLKLASSER = ("datafejl", "matematikfejl", "økonomi", "politik", "information")


SPAERRENDE_KLASSER = ("datafejl", "matematikfejl")


def taksonomi(klasse, msg, errors, warnings, notes, max_rating="BUY", loft="HOLD",
              ufravigeligt=False):
    """Klassificerer en besked og lægger den i errors, warnings eller notes; ukendt klasse kaster ValueError."""
    if klasse not in KONTROLKLASSER:
        raise ValueError(f"ukendt kontrolklasse {klasse!r}; tilladte er {KONTROLKLASSER}")
    if klasse in SPAERRENDE_KLASSER or (klasse == "politik" and ufravigeligt):
        errors.append(msg)
        return max_rating
    if klasse == "information":
        notes.append(msg)
        return max_rating
    warnings.append(msg)
    if loft is None:
        return max_rating
    return strengeste(max_rating, loft) if max_rating in LOFT_RANG else max_rating


MINDSTE_MOS = ((6.0, 0.10), (9.0, 0.15), (11.0, 0.20), (float("inf"), 0.30))


RISIKO_LOFT = 11.0


def mindste_mos(risiko_total, trappe=None):
    """Returnerer det krævede sikkerhedsmargin ud fra risikoscoren; ukendt score giver 15 %."""
    if not num(risiko_total):
        return 0.15
    for graense, krav in (MINDSTE_MOS if trappe is None else trappe):
        if risiko_total <= graense:
            return krav
    return 0.30


KILDEKRAV_FOR_KOEB = 0.90


KILDEKONSISTENS_TOLERANCE = 5e-5


KILDEKONTROL_FORMAT = "kildekontrol/1"


KILDEKONTROL_SKEMA = 1


NEGATIV_REGEL_BASE = "ttm.fcff_after_sbc"


NEGATIV_REGEL_BASE_LABEL = "FCFF efter SBC"


DCF_BASER = {None: (NEGATIV_REGEL_BASE, NEGATIV_REGEL_BASE_LABEL),
             "cashflow": (NEGATIV_REGEL_BASE, NEGATIV_REGEL_BASE_LABEL)}


def _dcf_base_for(sbc_treatment):
    return DCF_BASER.get(sbc_treatment)


SBC_TREATMENTS = {"cashflow", "share_count"}


SEMANTIK_DEFINITIONER = {
    "base_periode": (
        "Base daekker EPS VED HORISONTENS UDGANG (forward), ikke et TTM-tal; grundlaget er "
        "'kerne-EPS' (eps_core), og vaeksten maales over 'metrics.scenarios.horizon_years' aar."),
    "retning": (
        "Afhaengigheden mellem EPS og pengestroem loeber EN VEJ: scenariets EPS laeses ind i "
        "scenariegrenen, pengestroemmen laeses ind i DCF-grenen, og ingen skrivning til "
        "scenarietabellen laeser DCF, FCFF, FCF eller en fair vaerdi. Ingen cyklus."),
    "vaerdipapirer": (
        "En langsigtet vaerdipapirpost er overskudskasse KUN naar modellen erklaerer den likvid "
        "med 'balance.long_term_investments_is_surplus_cash' = true; uden erklaeringen taeller "
        "posten ikke — den blinde modregning, der kan skabe en kunstig nettokasse. En NOTERET "
        "aktiepost ('balance.marketable_equity_securities', niveau 1) taeller derimod altid: den "
        "er likvid pr. definition, og dens afkast er fjernet fra kerne-EPS."),
    "pengestroemsbase": (
        "Pengestroemsbasen i negativ-reglen er 'ttm.fcff_after_sbc' (FCFF efter SBC) — det tal "
        "loft-reglen, DCF'ens startpengestroem og den omvendte DCF laeser."),
}


SEMANTIK_RAEKKEFOELGE = ("base_periode", "retning", "vaerdipapirer", "pengestroemsbase")


SEMANTIK_PENGEHOEMME = ("capex", "cfo", "fcff", "fcf", "sbc", "fair_pv", "pv_per_share",
                        "dcf_start_flow", "dcf_base")


SEMANTIK_EPS_BASIS = "kerne-EPS"


IKKE_NEGATIVE_DRIFT = ("revenue", "sbc", "ppa_amortization", "capitalized_software")


IKKE_NEGATIVE_BALANCE = ("cash_and_st_investments", "total_debt", "operating_leases",
                         "preferred_stock", "supplier_finance_programs",
                         "non_marketable_securities")


POLICY = "[Politik]"


VENDING_MIN_AAR = 3


VENDING_START_TOLERANCE = 0.05


VENDING_KONVERGENS_TOLERANCE = 0.02


def g(d, *keys, default=None):
    """Slår en nøglesti op i indlejrede dicts; returnerer default hvis noget mangler."""
    for k in keys:
        if not isinstance(d, dict) or d.get(k) is None:
            return default
        d = d[k]
    return d


def num(x):
    """Returnerer True for endelige tal (ikke bool), ellers False."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def safe_div(a, b):
    """Dividerer a med b når begge er gyldige tal og b != 0; ellers None."""
    return a / b if num(a) and num(b) and b != 0 else None


ENGINE_VERSION = "3.40"


POLICY_VERSION = "2026.11.11"


POLICY_AENDRING = "vedligeholdelses-DCF"


STOP_TEKST = ("Beregningen er stoppet, før der blev regnet: inputvalideringen fejlede (fejlen "
              "står i maskinblokken), og der findes derfor ingen motorberegning af "
              "fair værdi, sikkerhedsmargin eller købstærskel. Gamle tal i analysen står kun "
              "som historik/analytikerinput, når de eksplicit er mærket som sådan, og de må "
              "ikke læses som aktuelle motorresultater.")


KVITTERING_SKEMA_KRAEVET = 5


RENTEBETYDNING_GRAENSE = 0.10


STOERRELSESVAGT_GRAENSE = 6.0


REQUIRED_TTM_KEYS = ("revenue", "ebit", "ebt", "tax", "net_income", "cfo", "capex")


REQUIRED_BALANCE_KEYS = ("cash_and_st_investments", "total_debt", "equity")


CORE_TTM_KEYS = ("revenue", "ebit", "cfo", "capex")


RISK_SCORE_RANGE = (1.0, 5.0)


DUAL_GAB_GRAENSE = 0.25


DUAL_GAB_ADVARSEL = 0.10


DUAL_BRO_TOLERANCE = 0.05


DUAL_TILSTANDE = ("ikke_testet", "ok", "bro", "uforklaret", "ukvantificeret", "under_rammen")


DUAL_TILSTANDE_UDGAAET = ("forklaret_af_moat", "indrammet", "ramme_for_bred", "over_rammen")


FASE1_MOAT_SPREAD_BRED = 0.10


FASE1_MOAT_SPREAD_SMAL = 0.03


FASE1_AAR_BRED = 10


FASE1_AAR_INGEN = 5


def fase1_aar_for_moat_spread(moat_spread):
    """Returnerer antallet af DCF-fase-1-år ud fra moat_spread; None hvis spændet mangler."""
    if not num(moat_spread):
        return None
    if moat_spread >= FASE1_MOAT_SPREAD_BRED:
        return FASE1_AAR_BRED
    if moat_spread < FASE1_MOAT_SPREAD_SMAL:
        return FASE1_AAR_INGEN
    brak = ((moat_spread - FASE1_MOAT_SPREAD_SMAL)
            / (FASE1_MOAT_SPREAD_BRED - FASE1_MOAT_SPREAD_SMAL))
    return int(FASE1_AAR_INGEN + brak * (FASE1_AAR_BRED - FASE1_AAR_INGEN) + 0.5)


MULTIPEL_AFVIGELSE_GRAENSE = 0.25


CYKLUS_GAELD_NOPAT_LOFT = 4.0


FASE_KONVERGENS_AAR = 5


BETA_BRANCHE_VAEGT = 2.0 / 3.0


IKKE_SUMMERBARE = {"weighted_average_diluted_shares"}


_SPOR1_TRIN = ('vending_gate_port', 'tre_vaerdier_kontroller', 'dual_valuation', 'balance_kapital', 'dcf_3fase', 'vaekst_loft', 'scenarier', 'indgang_skat',)


_INGEN_KVITTERING = object()


CASE_PROFILER = ("NORMAL", "TURNAROUND", "SPECULATIVE", "IKKE KLASSIFICERET")


CASE_AFGOERENDE = ("pengestrømmen til DCF", "risikoscoren", "kerne-EBIT", "egenkapitalen")


def case_profil(m: dict, metrics: dict, gate: dict) -> dict:
    """Klassificerer casen som NORMAL, TURNAROUND, SPECULATIVE eller IKKE KLASSIFICERET med grundlag."""
    M, G = metrics or {}, gate or {}
    track = M.get("track")
    if track != "I":
        return {"case": "IKKE KLASSIFICERET",
                "grundlag": (f"Spor {track or 'mangler'}: profilerne bygger på fri pengestrøm og en "
                             f"risikoscore i Spor I's form, og ingen af Spor I's {len(CASE_AFGOERENDE)} "
                             "afgørende tal findes i dette spor")}
    if G.get("verdict") == "HARD STOP" and "rf" not in M:
        return {"case": "IKKE KLASSIFICERET",
                "grundlag": (f"inputvalideringen fejlede, så ingen af de {len(CASE_AFGOERENDE)} "
                             "afgørende tal blev regnet")}

    ttm = M.get("ttm") if isinstance(M.get("ttm"), dict) else {}
    dcf = M.get("dcf") if isinstance(M.get("dcf"), dict) else {}
    _risk = M.get("risk")
    risk_total = _risk.get("total") if isinstance(_risk, dict) else M.get("risk_total")
    dcf_start, ebit_core = M.get("dcf_start_flow"), ttm.get("ebit_core")
    equity = (m.get("balance") or {}).get("equity")
    sti = m.get("turnaround_path")
    verificeret = dcf.get("pv_per_share_turnaround_path") is not None

    grunde = []
    if num(dcf_start) and dcf_start <= 0:
        grunde.append(f"pengestrømmen til DCF er {fmt(dcf_start)} og ikke positiv")
    if num(risk_total) and risk_total >= RISIKO_LOFT:
        grunde.append(f"samlet risikoscore {fmt(risk_total)} er ≥ {RISIKO_LOFT:g}")
    if num(equity) and equity <= 0:
        grunde.append(f"egenkapitalen er {fmt(equity)} og ikke positiv")
    if num(ebit_core) and ebit_core <= 0:
        grunde.append(f"kerne-EBIT er {fmt(ebit_core)} og ikke positiv")

    mangler = [navn for navn, vaerdi in (("pengestrømmen til DCF", dcf_start), ("risikoscoren", risk_total),
                                         ("kerne-EBIT", ebit_core)) if not num(vaerdi)]
    if equity is None:
        mangler.append("egenkapitalen")

    # Tallene skrives med blokkens egen formatering (fmt); samme tal i to notationer kan
    # læses som to forskellige.
    if verificeret:
        aar = len(sti) if isinstance(sti, (list, tuple)) else 0
        grundlag = (f"en modelleret vendingssti på {aar} år er efterprøvet og er "
                    f"{fmt(dcf['pv_per_share_turnaround_path'])} pr. aktie")
        if grunde:
            grundlag += "; loftet står uanset: " + "; ".join(grunde)
        return {"case": "TURNAROUND", "grundlag": grundlag}
    if grunde:
        return {"case": "SPECULATIVE", "grundlag": "; ".join(grunde)}
    if sti is not None:
        return {"case": "IKKE KLASSIFICERET",
                "grundlag": (f"en angivet vendingssti på {len(sti) if isinstance(sti, (list, tuple)) else 0} "
                             "år holdt ikke kontrollen, så casen er hverken en efterprøvet vending eller "
                             "normal drift")}
    if mangler:
        return {"case": "IKKE KLASSIFICERET",
                "grundlag": (f"{len(mangler)} af {len(CASE_AFGOERENDE)} afgørende tal mangler: "
                             + ", ".join(mangler))}
    return {"case": "NORMAL",
            "grundlag": (f"pengestrømmen til DCF {fmt(dcf_start)} og kerne-EBIT {fmt(ebit_core)} er positive, "
                         f"risikoscoren {fmt(risk_total)} er under {RISIKO_LOFT:g}, og egenkapitalen er positiv")}


def fmt(x, pct=False, dec=2):
    """Formaterer et tal som dansk maskinblokstal; None giver 'n/a' og tekst returneres uændret."""
    if x is None:
        return "n/a"
    if isinstance(x, str):
        return x
    return f"{x*100:.{dec}f} %" if pct else f"{x:,.{dec}f}"


def fmt_da(x, pct=False, dec=2):
    """Formaterer et tal med dansk decimal- og tusindseparator; None giver 'n/a'."""
    if x is None:
        return "n/a"
    if isinstance(x, str):
        return x
    if pct:
        return f"{x*100:.{dec}f}".replace(".", ",") + " %"
    # Tusindseparatoren er U+00A0, ikke et almindeligt mellemrum, der er ombrydningspunkt
    # i markdown.
    hel, _, dec_del = f"{x:,.{dec}f}".partition(".")
    return hel.replace(",", "\u00a0") + ("," + dec_del if dec_del else "")


TEMPLATES = {
    "I": {
        "engine_version": ENGINE_VERSION,
        "entity_type": "corporate",
        "entity_type_kilde": "",
        "entity_type_begrundelse": None,
        "track": "I", "ticker": "TICK", "company": "Selskab", "currency": "USD", "analysis_date": "YYYY-MM-DD",
        "spot_price": 0.0, "diluted_shares": 0.0, "beta": 1.0, "erp": 0.0475,
        "erp_market": None, "beta_branche": None, "cost_of_debt_pretax": 0.05,
        "splits": None,  # [['AAAA-MM-DD', nye aktier pr. gammel]]; [] = kontrolleret, ingen splits; None = uafklaret

        # 'reporting_currency' er regnskabsvalutaen, adskilt fra 'currency' (kursens).
        "reporting_currency": None, "fx_rate_date": None, "fx_rate_source": None,
        "statutory_tax_rate": None, "statutory_tax_rate_kilde": None,
        "interest_paid_in_cfo": True, "interest_income_in_cfo": True,
        # US_GAAP / IFRS / OTHER afgør, OM renternes plads skal angives, ikke hvad den er.
        "accounting_standard": None,
        "allow_fy_as_ttm": False,
        "ppa_included_in_da": True,
        # Ved 'share_count' skal udvandingen være et tal med begrundelse, ellers slipper SBC
        # gratis ud af værdiansættelsen.
        "sbc_treatment": None, "sbc_dilution_pa": None, "sbc_share_count_rationale": None,
        "fy": {"label": "FY2026", "period_end": "YYYY-MM-DD", "revenue": 0, "ebit": 0, "ebt": 0, "tax": 0, "net_income": 0,
               "cfo": 0, "capex": 0, "sbc": 0, "da": 0, "ppa_amortization": 0, "interest_paid": 0, "interest_income": 0, "buybacks": 0, "dividends": 0,
               "acquisitions": 0, "nci_distributions": 0, "share_tax_withholding": 0, "other_income_net": 0, "capitalized_software": 0,
               "other_financial_net": None,
               # Vareforbrug er ikke et kernefelt: en bank eller REIT oplyser det ikke; nævner for DIO/DPO.
               "cogs": None,
               "weighted_average_diluted_shares": None},
        "ytd_current": {"label": "Q_ FY__ YTD", "revenue": 0, "ebit": 0, "ebt": 0, "tax": 0, "net_income": 0, "cfo": 0, "capex": 0, "sbc": 0, "da": 0, "ppa_amortization": 0, "interest_paid": 0, "interest_income": 0, "buybacks": 0, "dividends": 0, "acquisitions": 0, "nci_distributions": 0, "share_tax_withholding": 0, "other_income_net": 0, "other_financial_net": None, "cogs": None, "weighted_average_diluted_shares": None},
        "ytd_prior": {"label": "Q_ FY__ YTD (året før)", "revenue": 0, "ebit": 0, "ebt": 0, "tax": 0, "net_income": 0, "cfo": 0, "capex": 0, "sbc": 0, "da": 0, "ppa_amortization": 0, "interest_paid": 0, "interest_income": 0, "buybacks": 0, "dividends": 0, "acquisitions": 0, "nci_distributions": 0, "share_tax_withholding": 0, "other_income_net": 0, "other_financial_net": None, "cogs": None, "weighted_average_diluted_shares": None},
        "balance": {"period_end": "YYYY-MM-DD", "cash_and_st_investments": 0, "total_debt": 0, "operating_leases": 0, "pension_deficit": 0,
                    "preferred_stock": 0, "supplier_finance_programs": 0, "noncontrolling_interests": 0, "equity": 0, "goodwill": 0, "net_ppe_current": None,
                    "net_ppe_prior": None, "had_goodwill_impairment": False, "fixed_costs_30_days": None,
                    # Noterede aktieinvesteringer (niveau 1) er den eneste balancepost i overskudskassen
                    # uden flag.
                    "marketable_equity_securities": None,
                    "non_marketable_securities": None,
                    # Arbejdskapitalens tre rækker står som null, ikke 0: 0 betyder 'set efter, findes ikke'.
                    "accounts_receivable": None, "inventory": None, "accounts_payable": None,
                    # Udestående aktier PÅ BALANCEDAGEN, i samme enhed som 'diluted_shares'.
                    "shares_outstanding_current": None},
        "valuation": {"spot_multiple": 0.0, "time_horizon_years": 2, "buy_limit": None,
                      "historical_median_multiple_5y": None, "historical_median_multiple_kilde": None,
                      "scenarios": {"bull": {"probability": 0.25, "eps": 0, "exit_multiple": 0},
                                    "base": {"probability": 0.50, "eps": 0, "exit_multiple": 0},
                                    "bear": {"probability": 0.25, "eps": 0, "exit_multiple": 0}}},
        "dcf": {"phase1": {"years": 5, "growth": 0.08}, "phase2": {"years": 5, "growth": 0.04}, "terminal_g": 0.02},
        "base_case": {"years": 2, "revenue": None, "ebit": None, "historical_max_ebit_margin": None, "industry_type": "general"},
        "risk_scores": {"accounting": None, "balance": None, "structural": None},
        "risk_score_rationale": {"accounting": "", "balance": "", "structural": ""},  # påkrævet ved BUY
        "three_year": {"cfo_sum": None, "net_income_sum": None, "buybacks_sum": None, "fcf_sum": None, "net_debt_change": None, "diluted_shares_3y_ago": None},
        "beta_source": "", "eps_basis_note": "", "maintenance_capex": None, "assumed_share_reduction_pa": None, "delta_nwc": None, "peer_median_multiple": None, "historical_median_ebit_margin": None,
        # R&D-kapitalisering: ÆLDSTE element først, sidste er seneste TTM/FY, samme valuta/skala.
        "rd_expense_history": [], "rd_source": "",
        # Arbejdskapitalens mål-CCC i dage er et SKØN, analytikeren sætter; motoren regner det
        # ikke ud af historikken.
        "ccc_target": None,
        # Procentpoint; motoren læser ikke feltet, det står for modellernes skyld.
        "rule_of_40": {"revenue_growth_pct": None, "fcf_margin_pct": None},
        "debt_maturing_within_36m": None, "commitments_3y": None,
        # Afkast på NY kapital: reinvestering = vækst / afkast; tomt felt => historisk afkast.
        "incremental_roic": None,
        "tax_rate_override": None, "turnaround_justification": None,
        # Aar-for-aar pengestrømme i en vending: første år den MÅLTE strøm, sidste år positivt og
        # konvergeret mod terminalvæksten. Hæver IKKE rating-loftet.
        "turnaround_path": [0.0, 0.0, 0.0],
        "investment_cycle_flag": False, "dual_valuation_override_reason": None,
        # Forklaring på en base-multipel uden for båndet; et SUPPLEMENT, der ikke kan løfte loftet.
        "multipel_begrundelse": None,
        # 'cyclical' er INFORMATION; motoren vælger ikke. None, ikke en udfyldt blok.
        "cyclical": None,
        "formal_rating": "HOLD",
        "skoen_begrundelse": {},
        "analytiker_veto": None,

    },
}


MODEL_STI_NOEGLE = "_model_sti"


ALT_BESLUTNING_NOEGLE = "_alt_beslutning"


SKOEN_EPS_KILDE_NOEGLE = "_skoen_eps_kilde"


def uden_tomme_blokke(model: dict) -> dict:
    """Fjerner None-blokke, der findes som dict i skabelonen; returnerer modellen uændret ellers."""
    if not isinstance(model, dict):
        return model
    tomme = [k for k, v in model.items()
             if v is None and any(isinstance((t or {}).get(k), dict) for t in TEMPLATES.values())]
    if not tomme:
        return model
    ny = dict(model)
    for k in tomme:
        del ny[k]
    return ny
