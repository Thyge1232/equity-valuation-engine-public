"""Inputvalidering (typer, enheder, valuta, spor I) og entity-gate — fail-closed.
Input er modeldict; output er lister af fejltekster eller et HARD STOP-resultat."""
from __future__ import annotations

import math
import re

from engine.config import (
    BENCHMARK_RF, BETA_AFVIGELSE_GRAENSE, BETA_BRANCHE_METADATA, BETA_BRANCHE_METADATA_REGION,
    BETA_BRANCHE_VAEGT, ENGINE_VERSION, FINANSIELLE_BRANCHER, IKKE_NEGATIVE_BALANCE,
    IKKE_NEGATIVE_DRIFT, KENDTE_RATINGS, POLICY, REQUIRED_BALANCE_KEYS, REQUIRED_TTM_KEYS,
    RISK_SCORE_RANGE, SBC_TREATMENTS, TEMPLATES, g, normaliser_rating, num, safe_div
)


TEKSTFELTER = {"sbc_treatment", "sbc_share_count_rationale", "turnaround_justification",
               "dual_valuation_override_reason", "accounting_standard",
               "erp_market", "beta_branche",
               # 'reporting_currency' er regnskabsvalutaen, adskilt fra 'currency' (kursens valuta).
               "reporting_currency", "fx_rate_date", "fx_rate_source",
               "historical_median_multiple_kilde",
               "terminal_ronic_begrundelse",
               "beta_begrundelse",
               "erp_begrundelse",
               "erp_kilde", "erp_dato",
               "cyclical",
               "multipel_begrundelse",
               "entity_type",
               "entity_type_kilde",
               "entity_type_begrundelse",
               "statutory_tax_rate_kilde",
               "spot_price_date",
               "peer_set",
               "felt_status",
               "finansposter_udledt",
               "analytiker_veto"}


EKSTRA_TALFELTER = {"preferred_coupon", "rf_override", "tax_rate_ceiling", "tax_rate_floor",
                    "gross_buyback_rate_pa",
                    "fx_rate_to_price_currency",
                    "beta_unlevered", "target_debt_to_equity",
                    # Steady-state-afkast på ny kapital i terminalen; standard er WACC, og et spænd OVER
                    # WACC kræver 'terminal_ronic_begrundelse'.
                    "terminal_ronic"}


OBJEKT_LISTE_FELTER = {"dual_bro"}


DEPRECATED_FELTER = {
    "country_risk_premium": (
        "[Landerisiko] Feltet 'country_risk_premium' er fjernet 26-09-2026: "
        "0 af modellernes 28 modeller brugte det, og et risikobidrag uden virkning maa ikke "
        "staa tavst i en model. Fjern feltet, eller tag landerisikoen ind som en "
        "eksplicit, dokumenteret modelaendring."),
    "valuation.required_mos": (
        "[Sikkerhedsmargin] Feltet 'valuation.required_mos' er fjernet 26-09-2026: "
        "0 af modellernes 28 modeller brugte det, saa et krav i modellen kunne ikke udloeses og "
        "stod tavst. Kravet kommer nu altid fra husets trappe. Fjern feltet, eller tag "
        "kravet ind som en eksplicit, testet modelaendring."),
}


ENHED_LED = ("kilde", "normaliseret", "model", "rapport")


ENHED_KRAV = ("amount", "currency", "scale", "period", "source")


ENHED_KANONISK_SKALA = "mio."


ENHED_FAKTOR = {"mio.": 1.0, "tusinder": 1000.0, "milliarder": 0.001, "stykker": 1e6}


ENHED_KONTRAKT_FELTER = {"enheder"}


VALUTA_FELTER = ("from_currency", "to_currency", "rate", "rate_date", "source", "purpose", "method")


VALUTA_KRAV_ALLE = ("from_currency", "to_currency", "rate_date", "source", "purpose", "method")


VALUTA_PURPOSES = ("pris", "regnskab")


VALUTA_METODER = ("spot", "periodegennemsnit")


VALUTA_OVERRIDE_FELTER = ("rate", "source", "grund")


VALUTA_KONTRAKT_FELTER = {"valuta", "valuta_override"}


ENTITY_TYPER = ("corporate", "bank", "insurance")


def validate_track_1(m: dict) -> list[str]:
    """Validerer Spor I-input (pris, aktier, beta, ERP, regnskabstal, scenarier); returnerer fejltekster."""
    e = validate_common(m)
    for f in ("spot_price", "diluted_shares"):
        if not num(m.get(f)) or m[f] <= 0:
            e.append(f"Obligatorisk felt '{f}' mangler eller er ≤ 0.")
    if not num(m.get("beta")) or m.get("beta", -1) < 0:
        e.append("Obligatorisk felt 'beta' mangler eller er negativ.")
    if not num(m.get("erp")) or not (0 < m.get("erp", -1) < 0.20):
        e.append("Obligatorisk felt 'erp' mangler eller ligger uden for 0-20 %.")
    src_name = "ttm" if m.get("ttm") else ("fy" if m.get("fy") else None)
    if not src_name:
        e.append("Mangler regnskabstal: angiv 'ttm' eller 'fy' (+ 'ytd_current'/'ytd_prior').")
    else:
        src = m[src_name]
        for k in REQUIRED_TTM_KEYS:
            if not num(src.get(k)):
                e.append(f"Obligatorisk driftspost '{k}' mangler eller er ikke et tal i '{src_name}'. "
                         "En manglende post er ikke nul - den ville forvride pengestrøm, skat eller kapitalafkast.")
        # 'sbc' skal være et TAL, ikke kun en nøgle, i den blok TTM regnes af.
        for _sbc_navn, _sbc_blok in ((src_name, src),) + tuple(
                (k, m[k]) for k in ("ytd_current", "ytd_prior") if isinstance(m.get(k), dict)):
            if not num(_sbc_blok.get("sbc")):
                e.append(f"Posten 'sbc' (aktiebaseret vederlæggelse) mangler eller er ikke et tal i "
                         f"'{_sbc_navn}'. Angiv den eksplicit - også som 0, hvis selskabet reelt ikke har "
                         "aktieaflønning. Udeladelse giver et gratis pas til udvandingen.")
        for k in IKKE_NEGATIVE_DRIFT:
            v = src.get(k)
            if num(v) and v < 0:
                e.append(f"'{src_name}.{k}' = {v:,.1f} er negativ. Posten kan ikke vaere negativ - "
                         "kontrollér fortegnet i den hentede regnskabslinje.")
        if num(src.get("revenue")) and src["revenue"] == 0:
            e.append(f"'{src_name}.revenue' er 0. Et selskab uden omsaetning kan ikke vaerdiansaettes "
                     "paa multipler og pengestroemme - kontrollér, om posten blev hentet.")
        B = m.get("balance") or {}
        for k in IKKE_NEGATIVE_BALANCE:
            v = B.get(k)
            if num(v) and v < 0:
                e.append(f"'balance.{k}' = {v:,.1f} er negativ. Posten kan ikke vaere negativ - "
                         "kontrollér fortegnet i den hentede regnskabslinje.")
        for k in REQUIRED_BALANCE_KEYS:
            if not num(B.get(k)):
                e.append(f"Obligatorisk balancepost '{k}' mangler eller er ikke et tal i 'balance'. "
                         "Mangler gælden, kollapser nettogælden til en overskudskasse, og EV bliver for lav.")
    for f in ("tax_rate_override", "statutory_tax_rate", "rf_override"):
        v = m.get(f)
        if v is not None and (not num(v) or not (0 <= v <= 0.60)):
            e.append(f"'{f}' = {v} er uden for et meningsfuldt interval (0-60 %).")
    sc = g(m, "valuation", "scenarios") or {}
    for n in ("bull", "base", "bear"):
        s = sc.get(n)
        if not s:
            e.append(f"Scenarie '{n}' mangler.")
            continue
        p = s.get("probability")
        if not num(p) or not (0 <= p <= 1):
            e.append(f"Scenarie '{n}': 'probability' mangler eller ligger uden for 0-1.")
        fp, eps_v, mult_v = s.get("future_price"), s.get("eps"), s.get("exit_multiple")
        if num(mult_v) and mult_v <= 0:
            e.append(f"Scenarie '{n}': 'exit_multiple' skal være > 0.")
        if num(fp) and fp <= 0:
            e.append(f"Scenarie '{n}': 'future_price' {fp} er ≤ 0. En aktie kan ikke have negativ værdi; "
                     "et konkursscenarie modelleres som en kurs tæt på 0, ikke som et negativt tal.")
        if not num(fp) and num(eps_v) and num(mult_v) and eps_v <= 0:
            e.append(f"Scenarie '{n}': 'eps' {eps_v} ≤ 0 kan ikke ganges med en multipel til et kursmål "
                     "(det giver en negativ kurs). Angiv 'future_price' direkte for tabsscenarier.")
        if not (num(fp) or (num(eps_v) and num(mult_v))):
            e.append(f"Scenarie '{n}': angiv enten future_price eller eps + exit_multiple.")
    spot_mult = g(m, "valuation", "spot_multiple")
    if spot_mult is not None and (not num(spot_mult) or spot_mult <= 0):
        e.append("'valuation.spot_multiple' skal være > 0.")
    # 'share_count' betyder, at SBC IKKE trækkes fra pengestrømmen; så skal udvandingen
    # være modelleret med et tal, ellers slipper aktieaflønningen gratis igennem.
    mode = (m.get("sbc_treatment") or "").strip().lower()
    if mode and mode not in SBC_TREATMENTS:
        e.append(f"Ukendt 'sbc_treatment': '{mode}'. Vælg 'cashflow'.")
    elif mode == "share_count":
        # 'share_count' er lukket i motor v3.3 (FCFF før SBC delt med nutidens aktieantal);
        # kan genåbnes, når aktieantallet fremskrives år for år.
        e.append("'sbc_treatment' = 'share_count' er lukket i motor v3.3: udvandingen indgik ikke i "
                 "værdien pr. aktie, så SBC slap gratis gennem værdiansættelsen. Brug 'cashflow', "
                 "hvor SBC trækkes fra pengestrømmen.")
        dil = m.get("sbc_dilution_pa")
        if not num(dil) or dil <= 0:
            e.append("'sbc_treatment' = 'share_count' kræver en modelleret årlig udvanding i 'sbc_dilution_pa' (> 0). "
                     "Uden et tal er valget en erklæring, ikke en model, og SBC forsvinder ud af værdiansættelsen.")
        elif not str(m.get("sbc_share_count_rationale") or "").strip():
            e.append("'sbc_treatment' = 'share_count' kræver 'sbc_share_count_rationale': hvordan er udvandingen udledt "
                     "(fx 3-årig netto-tildeling modregnet tilbagekøb)?")
        red = m.get("assumed_share_reduction_pa")
        if num(dil) and num(red) and red > 0 and red > 0:
            if red + dil > (m.get("gross_buyback_rate_pa") or float("inf")):
                e.append(f"Antaget fald i aktieantal {red:.2%} p.a. plus udvanding {dil:.2%} p.a. overstiger den angivne "
                         f"brutto-tilbagekøbsrate. Nettotallet skal være tilbagekøb minus udvanding.")
    # Analysehorisonten ganges på hver scenarieberegning; er den 0, bliver diskonterings-
    # faktoren 1,0, og en fremtidig kurs behandles som kontant i dag.
    t_h = g(m, "valuation", "time_horizon_years")
    if t_h is not None and (not num(t_h) or t_h <= 0):
        e.append(f"'valuation.time_horizon_years' = {t_h!r} skal vaere et positivt tal. "
                 "Uden en horisont er en fremtidig kurs ikke tilbagediskonteret.")
    red_v = m.get("assumed_share_reduction_pa")
    if num(red_v) and not (0 <= red_v < 1):
        e.append(f"'assumed_share_reduction_pa' = {red_v} skal ligge mellem 0 og 1 (0-100 % p.a.). "
                 "Et fald paa 100 % eller mere efterlader ingen aktier at regne pr. aktie paa.")
    # Uden alle tre scorer springer vækst_loftets risikolofter over; valideringen skal stoppe.
    R = m.get("risk_scores") or {}
    for k in ("accounting", "balance", "structural"):
        if not num(R.get(k)):
            e.append(f"[Spor I] Risikoscoren 'risk_scores.{k}' mangler eller er ikke et tal; alle tre "
                     "(risk_scores.accounting/balance/structural) kræves for at teste Trin 6.")
    return e


def validate_common(m: dict) -> list[str]:
    """Validerer fælles felter (motorversion, Rf, valuta, rating, enheder); returnerer fejltekster."""
    e = []
    mv = str(m.get("engine_version") or "").strip()
    if mv and mv.split(".")[0] != ENGINE_VERSION.split(".")[0]:
        e.append(f"Modellen er bygget til motor v{mv}, men denne motor er v{ENGINE_VERSION}. "
                 "Hovedversionerne skal stemme, ellers kan felter betyde noget andet, end modellen antager.")
    ccy = m.get("currency") or "USD"
    rf = m.get("rf_override") if m.get("rf_override") is not None else BENCHMARK_RF.get(ccy)
    if not num(rf) or not (0 <= rf <= 0.20):
        _rf_slut = " Motoren gætter ikke en rente - beregningen ville være uden sandhedsværdi."
        if m.get("rf_override") is not None:
            e.append(f"'rf_override' = {m.get('rf_override')!r} er ikke en rente mellem 0 og 20 %." + _rf_slut)
        elif str(ccy or "").strip().upper() in BENCHMARK_RF:
            e.append(f"Valutakoden '{ccy}' er ikke skrevet som tabellens '{str(ccy).strip().upper()}' "
                     "(macro_benchmarks.md), så Rf-benchmarket findes ikke, og 'rf_override' mangler." + _rf_slut)
        else:
            e.append(f"Valuta '{ccy}' har intet fastlåst Rf-benchmark (macro_benchmarks.md), og 'rf_override' "
                     "mangler." + _rf_slut)
    # 'reporting_currency' standard er 'currency', så ingen model flytter sig; forskellige
    # og uden kurs er HARD STOP.
    e += valuta_fejl(m)
    _r = normaliser_rating(m.get("formal_rating"))
    if _r and _r not in KENDTE_RATINGS:
        e.append(f"Rating '{m.get('formal_rating')}' er ikke en af de kendte ({', '.join(sorted(KENDTE_RATINGS))}). "
                 "En ukendt rating ville stiltiende taelle som 'ikke et koeb' og springe alle BUY-krav over.")
    e += type_fejl(m)
    R = m.get("risk_scores") or {}
    lo, hi = RISK_SCORE_RANGE
    for dim in ("accounting", "balance", "structural"):
        v = R.get(dim)
        if v is not None and (not num(v) or not (lo <= v <= hi)):
            e.append(f"Risikoscore '{dim}' = {v} ligger uden for skalaen [{lo:.1f}, {hi:.1f}] og bryder risikomatricens kalibrering.")
    e += deprecated_felter_fejl(m)
    # Enhedskæden er et krav for ALLE spor, som valuta/Rf.
    e += enheds_fejl(m)
    return e


def entity_gate(model: dict) -> dict | None:
    """Stopper ikke-understøttede entity-typer eller spor-konflikter; returnerer None når modellen må køre."""
    raw = model.get("entity_type")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return entity_stop(model,
                           "'entity_type' mangler i modellens rod. Klassifikationen kan ikke "
                           "udledes af tallene og gættes aldrig: skriv 'corporate' "
                           "(driftsvirksomhed). 'bank' og 'insurance' er kendte, men ikke "
                           "understøttet i dette spor.")
    ent = str(raw).strip().lower()
    if ent in ("bank", "insurance"):
        return entity_stop(model,
                           f"'entity_type' = '{ent}' er kendt, men ikke understøttet: "
                           "denne motor dækker kun driftsselskaber (Spor I), og EV/WACC/DCF "
                           "er forkerte begreber for den. Der regnes ikke.")
    if ent not in ENTITY_TYPER:
        return entity_stop(model,
                           f"Ukendt 'entity_type': {raw!r}. Kendte værdier er "
                           f"{', '.join(ENTITY_TYPER)} - og en ukendt klassifikation gættes "
                           "aldrig.")
    track = str(model.get("track") or "").strip().upper()
    if ent == "corporate" and track != "I":
        return entity_stop(model,
                           "'entity_type' = 'corporate' maa kun koere Spor I, men modellen "
                           f"skriver {model.get('track')!r}. Klassifikation og ruting er "
                           "uenige, og motoren vælger ikke selv et spor.")
    return None


def type_fejl(m: dict) -> list[str]:
    """Validerer typer og struktur mod skabelonen; returnerer en liste af fejltekster."""
    fejl = []
    skabelon = TEMPLATES.get(normaliser_spor(m.get("track"))) or TEMPLATES.get("I") or {}

    def gaa(sk, mo, sti):
        for k, forventet in sk.items():
            if k not in mo:
                continue
            v = mo[k]
            if v is None:
                continue
            if isinstance(forventet, dict):
                if not isinstance(v, dict):
                    fejl.append(f"[Type] '{sti}{k}' skal vaere et objekt med felter, men er {type(v).__name__}. "
                                "Udelad feltet, hvis det ikke bruges - beregningen slaar op i blokken, "
                                "og et tomt felt er ikke det samme som ingen blok.")
                else:
                    gaa(forventet, v, f"{sti}{k}.")
            elif isinstance(forventet, (list, tuple)):
                # Listefelter: skabelonens liste betyder en liste af tal, ikke et enkelt tal eller en
                # tekst. Reglen udledes af skabelonen.
                if not isinstance(v, (list, tuple)):
                    fejl.append(f"[Type] '{sti}{k}' skal vaere en liste af tal, men er "
                                f"{type(v).__name__}.")
                elif any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in v):
                    fejl.append(f"[Type] '{sti}{k}' skal kun indeholde tal. Et element uden et tal "
                                f"kan ikke indgaa i en beregning.")
            elif isinstance(forventet, bool):
                if not isinstance(v, bool):
                    fejl.append(f"[Type] '{sti}{k}' = {v!r} skal vaere sandt eller falsk.")
            elif isinstance(forventet, (int, float)) or (forventet is None and k not in TEKSTFELTER and k != "splits"):
                # NaN og +/-inf er float, men ikke tal.
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    fejl.append(f"[Type] '{sti}{k}' = {v!r} er ikke et tal (eller er NaN eller uendelig). "
                                "Feltet gaar direkte ind i beregningen, og et forsoeg paa at regne paa det "
                                "ville vaelte motoren.")
    gaa(skabelon, m, "")
    sp = m.get("splits")
    if sp is not None and not (isinstance(sp, (list, tuple)) and all(
            isinstance(x, (list, tuple)) and len(x) == 2 and isinstance(x[0], str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x[0]) and isinstance(x[1], (int, float))
            and not isinstance(x[1], bool) and math.isfinite(x[1]) and x[1] > 0 for x in sp)):
        fejl.append("[Type] 'splits' skal vaere en liste af [\"AAAA-MM-DD\", forhold > 0].")
    # En model må angive 'ttm' direkte; skabelonen har ikke blokken, så formen prøves her.
    if isinstance(m.get("ttm"), dict) and isinstance(skabelon.get("fy"), dict):
        gaa(skabelon["fy"], m["ttm"], "ttm.")
    elif "ttm" in m and m["ttm"] is not None and not isinstance(m["ttm"], dict):
        fejl.append(f"[Type] 'ttm' skal vaere et objekt med periodens tal, men er {type(m['ttm']).__name__}.")
    for k in sorted(EKSTRA_TALFELTER):
        v = m.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)):
            fejl.append(f"[Type] '{k}' = {v!r} er ikke et tal (eller er NaN eller uendelig). Feltet gaar "
                        "direkte ind i beregningen.")
    # 'dual_bro' er en liste af objekter; en bro af tekster eller et enkelt tal ville give
    # TypeError eller en tom sum, der ser ud som en bro.
    _bro = m.get("dual_bro")
    if _bro is not None:
        if not isinstance(_bro, (list, tuple)):
            fejl.append(f"[Type] 'dual_bro' skal vaere en liste af poster, men er "
                        f"{type(_bro).__name__}.")
        else:
            for _i, _p in enumerate(_bro):
                if not isinstance(_p, dict):
                    fejl.append(f"[Type] 'dual_bro[{_i}]' skal vaere et objekt med 'post' og "
                                f"'beloeb', men er {type(_p).__name__}.")
                elif not str(_p.get("post") or "").strip():
                    fejl.append(f"[Type] 'dual_bro[{_i}]' mangler 'post': en bro uden en navngivet "
                                "post kan ikke laeses.")
                elif isinstance(_p.get("beloeb"), bool) or not isinstance(_p.get("beloeb"), (int, float)):
                    fejl.append(f"[Type] 'dual_bro[{_i}].beloeb' = {_p.get('beloeb')!r} er ikke et "
                                "tal. Beloebet er pr. aktie og indgaar i broens sum.")
    return fejl


def normaliser_spor(x) -> str:
    """Normaliserer sporværdien til store bogstaver og enkelt mellemrum."""
    return " ".join(str(x or "").split()).upper()


def _enhed_ligner(a, b) -> bool:
    if a is None or b is None:
        return False
    if b == 0:
        return abs(a) <= 1e-9
    return abs(a - b) <= abs(b) * 1e-9


def enheds_fejl(m: dict) -> list[str]:
    """Kontrollerer enhedskæden (kilde, normaliseret, model, rapport); returnerer fejl eller tom liste."""
    blok = m.get("enheder")
    if blok is None:
        return []
    if not isinstance(blok, dict):
        return [f"[Enhed] 'enheder' skal vaere et objekt med leddene "
                f"{', '.join(ENHED_LED)}, men er {type(blok).__name__}."]
    fejl = []
    kanon_ccy = str(m.get("reporting_currency") or m.get("currency") or "").strip().upper()
    led = {}
    for navn in ENHED_LED:
        d = blok.get(navn)
        if d is None:
            continue
        if not isinstance(d, dict):
            fejl.append(f"[Enhed] Leddet '{navn}' skal vaere et record med "
                        f"{', '.join(ENHED_KRAV)}, men er {type(d).__name__}.")
            continue
        led[navn] = d
        for f in ENHED_KRAV:
            v = d.get(f)
            if v is None or (isinstance(v, str) and not v.strip()):
                fejl.append(f"[Enhed] Leddet '{navn}' mangler '{f}'. Kontrakten kraever alle fem "
                            f"felter: {', '.join(ENHED_KRAV)}.")
        if d.get("amount") is not None and not num(d.get("amount")):
            fejl.append(f"[Enhed] Leddet '{navn}' har 'amount' = {d.get('amount')!r}, som ikke er et "
                        "tal. Et beloeb, der ikke kan konverteres, kan ikke efterproeves.")
        if d.get("scale") is not None and str(d.get("scale")).strip().lower() not in ENHED_FAKTOR:
            fejl.append(f"[Enhed] Leddet '{navn}' har skalaen {d.get('scale')!r}; kendte skalaer er "
                        f"{', '.join(sorted(ENHED_FAKTOR))}. Et ukendt navn kan ikke konverteres og "
                        "maa ikke regnes videre i.")

    def skal(navn):
        d = led.get(navn) or {}
        return str(d.get("scale") or ENHED_KANONISK_SKALA).strip().lower()

    def ccy(navn):
        d = led.get(navn) or {}
        return str(d.get("currency") or kanon_ccy).strip().upper()

    def amt(navn):
        return (led.get(navn) or {}).get("amount")

    if "model" in led:
        if skal("model") != ENHED_KANONISK_SKALA:
            fejl.append(f"[Enhed] Leddet 'model' erklaerer skalaen {led['model'].get('scale')!r}; "
                        f"motorens regnestykke og maskinblokken er i {ENHED_KANONISK_SKALA!r}. En model "
                        "i en anden skala ville blive regnet 1.000 (eller 1.000.000) forkert.")
        if kanon_ccy and ccy("model") != kanon_ccy:
            fejl.append(f"[Enhed] Leddet 'model' erklaerer valutaen {led['model'].get('currency')!r}; "
                        f"modellens valuta er {kanon_ccy!r}. Beloeb i to valutaer kan ikke laegges "
                        "sammen uden en kurs.")

    for a, b in zip(ENHED_LED, ENHED_LED[1:]):
        if a not in led and b not in led:
            continue
        if ccy(a) != ccy(b):
            _rek = valuta_par(m, ccy(a), ccy(b))
            if _rek is None:
                fejl.append(f"[Enhed] Valuta-uenighed mellem '{a}' ({ccy(a)}) og '{b}' ({ccy(b)}): "
                            "enhedskaeden kan ikke skifte valuta uden en kurs.")
                continue
            if skal(a) not in ENHED_FAKTOR or skal(b) not in ENHED_FAKTOR:
                continue
            _va, _vb = amt(a), amt(b)
            if _va is None or _vb is None:
                fejl.append(f"[Enhed] Valuta-skiftet mellem '{a}' ({ccy(a)}) og '{b}' ({ccy(b)}) "
                            f"har en kurs ({_rek['rate_brugt']:g}), men begge leds 'amount' skal "
                            "staa til at efterproeve konverteringen.")
                continue
            _forventet = _va * ENHED_FAKTOR[skal(b)] / ENHED_FAKTOR[skal(a)] * _rek["rate_brugt"]
            if not _enhed_ligner(_vb, _forventet):
                fejl.append(f"[Enhed] Valuta-konverteringen mellem '{a}' ({ccy(a)}) og '{b}' "
                            f"({ccy(b)}) rammer ikke: {_va} x {_rek['rate_brugt']:g} = "
                            f"{_forventet:g}, men '{b}' siger {_vb}.")
            continue
        if skal(a) == skal(b):
            va, vb = amt(a), amt(b)
            if va is not None and vb is not None and not _enhed_ligner(vb, va):
                fejl.append(f"[Enhed] Amount-uenighed mellem '{a}' ({va}) og '{b}' ({vb}): samme "
                            f"skala {skal(a)!r}, forskellige tal.")
            continue
        if b == "rapport":
            fejl.append(f"[Enhed] Leddet 'rapport' kan ikke staa i {skal(b)!r}, naar 'model' staar i "
                        f"{skal(a)!r}: maskinblokken skriver modellens tal raat (fmt), saa en omregnet "
                        "rapport-enhed findes ikke i udskriften.")
            continue
        if skal(a) not in ENHED_FAKTOR or skal(b) not in ENHED_FAKTOR:
            continue
        va, vb = amt(a), amt(b)
        if va is None or vb is None:
            fejl.append(f"[Enhed] Skalaen skifter fra {skal(a)!r} ('{a}') til {skal(b)!r} ('{b}'), "
                        "men begge leds 'amount' skal staa til at efterproeve konverteringen - "
                        "mindst ét mangler, og en uefterproevet konvertering maa ikke regnes videre.")
            continue
        forventet = va * ENHED_FAKTOR[skal(b)] / ENHED_FAKTOR[skal(a)]
        if not _enhed_ligner(vb, forventet):
            fejl.append(f"[Enhed] Uenighed mellem '{a}' og '{b}': {va} {skal(a)} = {forventet:g} "
                        f"{skal(b)}, men '{b}' siger {vb}. Enhederne kan ikke bringes i "
                        "overensstemmelse, og motoren regner ikke videre paa dem.")
    return fejl


def _valuta_kode(x) -> str:
    return str(x or "").strip().upper()


def valuta_fejl(m: dict) -> list[str]:
    """Kontrollerer valuta- og omregningsblokken; returnerer fejltekster eller tom liste."""
    fejl = []
    blok = m.get("valuta")
    ccy = _valuta_kode(m.get("currency") or "USD")
    rap = _valuta_kode(m.get("reporting_currency"))
    legacy = m.get("fx_rate_to_price_currency")
    if blok is None:
        if rap and rap != ccy and not (num(legacy) and legacy > 0):
            fejl.append(f"[Valuta] Regnskabet er angivet i '{rap}', kursen i '{ccy}'. Valutaerne er "
                        "forskellige, og ingen kurs er angivet - angiv 'valuta' "
                        "(from_currency/to_currency/rate/rate_date/source/purpose/method) eller "
                        "'fx_rate_to_price_currency' (med 'fx_rate_date' og 'fx_rate_source'). Kursens valuta er 'currency' ('USD', naar det mangler).")
        return fejl
    if not isinstance(blok, dict):
        return [f"[Valuta] 'valuta' skal vaere et objekt med felterne {', '.join(VALUTA_FELTER)}, "
                f"men er {type(blok).__name__}."]
    for f in VALUTA_KRAV_ALLE:
        v = blok.get(f)
        if v is None or (isinstance(v, str) and not v.strip()):
            fejl.append(f"[Valuta] 'valuta.{f}' mangler. Kontrakten kraever alle syv felter "
                        f"({', '.join(VALUTA_FELTER)}): en kurs uden kilde, dato, formaal og "
                        "metode kan ikke efterproeves.")
    _r = blok.get("rate")
    if _r is None:
        fejl.append("[Valuta] 'valuta.rate' mangler. En konvertering uden en kurs kan ikke "
                    "regnes, og et beloeb maa ikke viderefoeres i den forkerte valuta.")
    elif not num(_r) or _r <= 0:
        fejl.append(f"[Valuta] 'valuta.rate' = {_r!r} er ikke et positivt tal. En kurs paa nul "
                    "eller derunder kan ikke konvertere et beloeb.")
    fra, til = _valuta_kode(blok.get("from_currency")), _valuta_kode(blok.get("to_currency"))
    if fra and not re.fullmatch(r"[A-Z]{3}", fra):
        fejl.append(f"[Valuta] 'valuta.from_currency' = {blok.get('from_currency')!r} er ikke en "
                    "tre-bogstavs valutakode.")
    if til and not re.fullmatch(r"[A-Z]{3}", til):
        fejl.append(f"[Valuta] 'valuta.to_currency' = {blok.get('to_currency')!r} er ikke en "
                    "tre-bogstavs valutakode.")
    if fra and til and fra == til:
        fejl.append(f"[Valuta] 'valuta.from_currency' og 'valuta.to_currency' er begge {fra!r}: "
                    "en konvertering mellem samme valuta er en no-op og skjuler en manglende kurs.")
    p = str(blok.get("purpose") or "").strip().lower()
    if p and p not in VALUTA_PURPOSES:
        fejl.append(f"[Valuta] 'valuta.purpose' = {blok.get('purpose')!r}; kendte formaal er "
                    f"{', '.join(VALUTA_PURPOSES)}. Formaalet afgoer, om kursen maa flytte prisen "
                    "eller regnskabstallene.")
    me = str(blok.get("method") or "").strip().lower()
    if me and me not in VALUTA_METODER:
        fejl.append(f"[Valuta] 'valuta.method' = {blok.get('method')!r}; kendte metoder er "
                    f"{', '.join(VALUTA_METODER)}. Metoden erklaeres pr. anvendelse - motoren "
                    "har ingen 'spot altid'-doktrin.")
    # Er regnskabet i en anden valuta end kursen, skal fair value omsættes, og kun en
    # 'pris'-kurs gør det.
    if rap and rap != ccy and p != "pris" and valuta_omregning(m)[1] is None:
        fejl.append(f"[Valuta] Regnskabet er i '{rap}', kursen i '{ccy}': det kræver en 'valuta'-blok "
                    f"med purpose 'pris' (from_currency '{rap}', to_currency '{ccy}'). Blokken her har "
                    f"purpose '{p or 'ikke angivet'}' og omsætter ikke fair value til kursens valuta.")
    if p == "pris":
        # Uden 'reporting_currency' er regnskabsvalutaen 'currency'.
        if fra and fra != (rap or ccy):
            fejl.append(f"[Valuta] 'valuta.from_currency' = {fra} mod regnskabsvalutaen {rap or ccy} "
                        "('reporting_currency', eller 'currency' uden den): pris-konverteringen skal "
                        "gaa FRA regnskabsvalutaen.")
        if til and til != ccy:
            fejl.append(f"[Valuta] 'valuta.to_currency' = {til} mod 'currency' = {ccy}: "
                        "pris-konverteringen skal gaa TIL kursens valuta - ellers maales fair "
                        "value mod en pris i den forkerte valuta.")
        if not rap and fra and fra == ccy:
            fejl.append(f"[Valuta] 'valuta.from_currency' = {fra} er lig kursens valuta, og "
                        "'reporting_currency' er ikke angivet: der er ingen anden "
                        "regnskabsvaluta at konvertere fra.")
    ov = m.get("valuta_override")
    if ov is not None:
        if not isinstance(ov, dict):
            fejl.append(f"[Valuta] 'valuta_override' skal vaere et objekt med felterne "
                        f"{', '.join(VALUTA_OVERRIDE_FELTER)}, men er {type(ov).__name__}.")
        else:
            for f in ("source", "grund"):
                v = ov.get(f)
                if v is None or (isinstance(v, str) and not v.strip()):
                    fejl.append(f"[Valuta] 'valuta_override.{f}' mangler: en override maa ikke "
                                f"tilsidesaette den kanoniske kurs {blok.get('rate')} uden en "
                                "forklaring med kilde og grund.")
            if ov.get("rate") is not None and (not num(ov.get("rate")) or ov["rate"] <= 0):
                fejl.append(f"[Valuta] 'valuta_override.rate' = {ov.get('rate')!r} er ikke et "
                            "positivt tal.")
    return fejl


def valuta_par(m: dict, fra: str, til: str):
    """Slår en gyldig regnskabskurs op mellem to valutaer; returnerer None hvis den mangler."""
    blok = m.get("valuta")
    if not isinstance(blok, dict):
        return None
    if str(blok.get("purpose") or "").strip().lower() != "regnskab":
        return None
    if _valuta_kode(blok.get("from_currency")) != fra or _valuta_kode(blok.get("to_currency")) != til:
        return None
    rate = blok.get("rate")
    if not num(rate) or rate <= 0:
        return None
    return {"rate_brugt": float(rate), "rate_kanonisk": rate, "source": blok.get("source"),
            "rate_date": blok.get("rate_date"), "method": blok.get("method")}


def valuta_omregning(m: dict):
    """Returnerer pris-omregningsfaktoren og dens oprindelse; (1.0, None) når ingen kurs bruges."""
    blok = m.get("valuta")
    rap = _valuta_kode(m.get("reporting_currency"))
    ccy = _valuta_kode(m.get("currency"))
    if isinstance(blok, dict) and str(blok.get("purpose") or "").strip().lower() == "pris":
        rate_k = blok.get("rate")
        rate_b, brugt_override = rate_k, False
        ov = m.get("valuta_override")
        if isinstance(ov, dict) and num(ov.get("rate")):
            rate_b, brugt_override = ov["rate"], True
        if not num(rate_b):
            return 1.0, None
        rec = {"from_currency": _valuta_kode(blok.get("from_currency")),
               "to_currency": _valuta_kode(blok.get("to_currency")),
               "rate_kanonisk": rate_k, "rate_brugt": float(rate_b),
               "rate_date": blok.get("rate_date"), "source": blok.get("source"),
               "purpose": "pris", "method": blok.get("method"),
               "override": brugt_override,
               "override_kilde": (ov.get("source") if brugt_override else None),
               "override_grund": (ov.get("grund") if brugt_override else None)}
        return float(rate_b), rec
    if blok is None and rap and rap != ccy and num(m.get("fx_rate_to_price_currency")) \
            and m["fx_rate_to_price_currency"] > 0:
        rate = float(m["fx_rate_to_price_currency"])
        rec = {"from_currency": rap, "to_currency": ccy, "rate_kanonisk": rate, "rate_brugt": rate,
               "rate_date": m.get("fx_rate_date"),
               "source": m.get("fx_rate_source") or "fx_rate_to_price_currency (legacy, FORSLAG 6)",
               "purpose": "pris", "method": "ikke erklaeret (legacy-sti)",
               "override": False, "override_kilde": None, "override_grund": None}
        return rate, rec
    return 1.0, None


def deprecated_felter_fejl(m: dict) -> list[str]:
    """Returnerer fejltekster for fjernede felter, der stadig findes i modellen."""
    fejl = []
    for sti, besked in sorted(DEPRECATED_FELTER.items()):
        node, findes = m, True
        for del_ in sti.split("."):
            if isinstance(node, dict) and del_ in node:
                node = node[del_]
            else:
                findes = False
                break
        if findes:
            fejl.append(besked)
    return fejl


def beta_relevering(m: dict, t_shield: float) -> tuple:
    """Genberegner beta med Hamada fra beta_unlevered og D/E; ugyldige input falder tilbage til beta."""
    bu, de = m.get("beta_unlevered"), m.get("target_debt_to_equity")
    if not (num(bu) and num(de)):
        return m.get("beta"), None
    if bu < 0 or de < 0:
        # Et negativt input er en tastefejl, ikke en model: fald tilbage til det angivne beta.
        return m.get("beta"), None
    beta_l = bu * (1 + (1 - t_shield) * de)
    note = (f"{POLICY} [Beta-relevering] Beta {beta_l:.3f} regnet med Hamada: beta_U {bu:.3f} × "
            f"(1 + (1 − {t_shield:.1%}) × D/E {de:.3f}), i stedet for det angivne 'beta' "
            f"({m.get('beta')}).")
    return beta_l, note


def bund_beta(m: dict, t_shield: float, market_cap, gross_debt,
              marked: str = "USA", net_debt=None) -> dict | None:
    """Finder og regearer branchebeta; returnerer None hvis branche eller kapitaldata mangler."""
    branche = str(m.get("beta_branche") or "").strip() or None
    if not branche:
        return None
    # EM har én kanal: global/US ugearet beta fra engine/data/beta.json; landerisikoen bæres i ERP.
    # Er branchen ikke i den globale tabel, falder opslaget tilbage som før (region, så global).
    _region = BETA_BRANCHE_METADATA_REGION.get(marked) or {}
    if marked == "EM" and branche in BETA_BRANCHE_METADATA:
        _meta = BETA_BRANCHE_METADATA[branche]
        _kilde = "engine/data/beta.json"
        _metode = ("EM-kanal: global/US ugearet beta fra engine/data/beta.json; landerisikoen bæres i ERP "
                   "(6,00 %)")
    elif branche in _region:
        _meta = _region[branche]
        _kilde = "betaEurope.xls" if marked == "EUROPA" else "betaemerg.xls"
        _metode = None
    else:
        _meta = BETA_BRANCHE_METADATA.get(branche) or {}
        _kilde = "engine/data/beta.json"
        _metode = ("USA-tabel (branchen mangler i %s)" % marked) if marked != "USA" else None
    beta_u = _meta.get("beta_unlevered")
    if not num(beta_u):
        return None
    # Gearingsforholdet er markedsvaerdien af nettogaelden, ikke bruttogaelden;
    # nettokasse giver D/E = 0, som wacc_vaegtet. Uden net_debt (ældre enhedskald) bruges brutto.
    if not (num(market_cap) and market_cap > 0 and num(gross_debt)):
        return None
    _gaeld = max(0.0, net_debt) if num(net_debt) else gross_debt
    d_e = _gaeld / market_cap
    if branche in FINANSIELLE_BRANCHER and num(_meta.get("beta_levered")):
        return {"branche": branche, "beta_unlevered": beta_u, "d_e": d_e,
                "beta_leveret": _meta["beta_levered"],
                "metode": _metode or "gearet_branchebeta", "gearet": True,
                "kilde": _kilde, "market_cap": market_cap, "gross_debt": gross_debt,
                "net_debt": net_debt}
    beta_l, _ = beta_relevering({"beta_unlevered": beta_u, "target_debt_to_equity": d_e,
                                 "beta": m.get("beta")}, t_shield)
    if not (num(beta_l) and beta_l > 0):
        return None
    ud = {"branche": branche, "beta_unlevered": beta_u, "d_e": d_e, "beta_leveret": beta_l,
          "kilde": _kilde, "market_cap": market_cap, "gross_debt": gross_debt,
          "net_debt": net_debt}
    if _metode:
        ud["metode"] = _metode
    return ud


def vaelg_beta(m: dict, t_shield: float, market_cap, gross_debt,
               marked: str = "USA", net_debt=None) -> tuple:
    """Vælger beta efter modellens regler og returnerer (beta, branchebeta, noter, advarsler)."""
    noter, advarsler = [], []
    bu, de = m.get("beta_unlevered"), m.get("target_debt_to_equity")
    if num(bu) and num(de):
        # Eksplicit Hamada-relevering vinder over husreglen og en tekstbegrundelse.
        valgt_beta, note = beta_relevering(m, t_shield)
        bb = None
        if note:
            noter.append(note)
        if str(m.get("beta_begrundelse") or "").strip():
            # Både relevering og en begrundelse for regressionsbetaen: tavshed ville skjule en modstrid.
            noter.append(f"{POLICY} [Beta] Modellen har BEGGE dele: 'beta_unlevered' + "
                         f"'target_debt_to_equity' (brugt) og 'beta_begrundelse'. Den "
                         f"eksplicitte relevering vinder.")
    elif str(m.get("beta_begrundelse") or "").strip():
        # En dokumenteret regressionsbeta står før bottom-up: et dokumenteret valg overskrives
        # ikke af en husregel.
        valgt_beta = m.get("beta")
        noter.append(f"{POLICY} [Beta] Regressionsbetaen {valgt_beta} bruges efter "
                     f"'beta_begrundelse': {str(m['beta_begrundelse']).strip()}"
                     + (f" (kilde: {str(m['beta_source']).strip()})"
                        if str(m.get("beta_source") or "").strip() else ""))
        bb = None
    else:
        bb = bund_beta(m, t_shield, market_cap, gross_debt, marked, net_debt)
        if bb is not None:
            reg = m.get("beta")
            if num(reg) and reg > 0:
                valgt_beta = BETA_BRANCHE_VAEGT * bb["beta_leveret"] + (1.0 - BETA_BRANCHE_VAEGT) * reg
                _vasicek_txt = (f" Vasicek-vaegtet 2/3 branche ({bb['beta_leveret']:.3f}) "
                                f"+ 1/3 regression ({reg:.3f}) = {valgt_beta:.3f}.")
            else:
                valgt_beta = bb["beta_leveret"]
                _vasicek_txt = f" Regressionsbetaen ({reg}) er kontrol."
            _g_txt = "nettogæld" if num(net_debt) else "bruttogæld"
            _g_val = max(0.0, net_debt) if num(net_debt) else bb["gross_debt"]
            if bb.get("gearet"):
                noter.append(
                    f"{POLICY} [Beta] Bottom-up: Damodarans gearede branche-beta for "
                    f"'{bb['branche']}' = {bb['beta_leveret']:.3f} (kolonnen \"Beta\" i {bb['kilde']}), "
                    f"brugt direkte uden Hamada - gaelden er raavare. D/E = {bb['d_e']:.3f} "
                    f"({_g_txt} {_g_val:,.1f} / markedsværdi "
                    f"{bb['market_cap']:,.1f}).{_vasicek_txt}")
            else:
                noter.append(
                    f"{POLICY} [Beta] Bottom-up: Damodarans ugearede branche-beta for "
                    f"'{bb['branche']}' = {bb['beta_unlevered']:.3f} (kolonnen \"Unlevered beta "
                    f"corrected for cash\" i {bb['kilde']}), regearet med markedsværdi-D/E = "
                    f"{bb['d_e']:.3f} ({_g_txt} {_g_val:,.1f} / markedsværdi "
                    f"{bb['market_cap']:,.1f}): branchebeta = {bb['beta_leveret']:.3f}.{_vasicek_txt}")
            if str(bb.get("metode") or "").startswith("USA-tabel"):
                noter.append(f"{POLICY} [Beta] Branchen er ikke i regionens tabel: "
                             f"{bb['metode']}; USA's tabel bruges.")
            if num(m.get("beta")) and abs(valgt_beta - m["beta"]) > BETA_AFVIGELSE_GRAENSE:
                _grund_txt = (f"gearet {bb['beta_leveret']:.3f}" if bb.get("gearet")
                              else f"beta_U {bb['beta_unlevered']:.3f}")
                advarsler.append(
                    f"[Beta] Bottom-up beta {valgt_beta:.3f} (branche '{bb['branche']}', "
                    f"{_grund_txt}, D/E {bb['d_e']:.3f}) afviger "
                    f"{abs(valgt_beta - m['beta']):.3f} fra regressionsbetaen {m['beta']:.3f} - "
                    f"mere end den tilladte {BETA_AFVIGELSE_GRAENSE:.2f}. Motoren bruger "
                    f"bottom-up; forskellen skal forklares eller regressionsbetaen begrundes i "
                    f"'beta_begrundelse'.")
        else:
            valgt_beta = m.get("beta")
            _bb_navn = str(m.get("beta_branche") or "").strip()
            if _bb_navn and _bb_navn not in BETA_BRANCHE_METADATA:
                advarsler.append(f"[Beta] beta_branche '{_bb_navn}' findes ikke i branchetabellen; "
                                 f"ingen branchebeta")
            if num(valgt_beta):
                _grund4 = ("beta_branche mangler" if not _bb_navn else
                           f"beta_branche '{_bb_navn}' findes ikke i branchetabellen"
                           if _bb_navn not in BETA_BRANCHE_METADATA else "markedsværdi eller bruttogæld mangler")
                _kilde4 = str(m.get("beta_source") or "").strip()
                noter.append(f"{POLICY} [Beta] Ingen branchebeta ({_grund4}): modellens beta {valgt_beta} bruges "
                             f"direkte (gearet regressionsbeta, ingen Hamada-omregning)"
                             + (f"; kilde: {_kilde4}" if _kilde4 else ""))
    return valgt_beta, bb, noter, advarsler


def rd_kapitalisering(rd_history, ebit_core, invested_capital, t_eff):
    """Kapitaliserer R&D og returnerer justeret EBIT, NOPAT, kapital og ROIC; None ved for lidt historik."""
    if not isinstance(rd_history, list) or len(rd_history) < 2:
        return None
    if not all(num(v) for v in rd_history):
        return None
    R = list(reversed(rd_history))  # R[0] = seneste (TTM/FY), R[N] = aeldste
    N = len(R) - 1
    rd_asset = sum(R[k] * (N - k) / N for k in range(N))
    rd_amortization = sum(R[k] for k in range(1, N + 1)) / N
    ebit_adj = ebit_core + R[0] - rd_amortization
    nopat_adj = ebit_adj * (1 - t_eff)
    invested_capital_adj = invested_capital + rd_asset
    roic_adj = safe_div(nopat_adj, invested_capital_adj) if invested_capital_adj > 0 else None
    return {"n_years": N, "rd_asset": rd_asset, "rd_amortization": rd_amortization,
            "ebit_rd_adjusted": ebit_adj, "nopat_rd_adjusted": nopat_adj,
            "invested_capital_rd_adjusted": invested_capital_adj, "roic_rd_adjusted": roic_adj}


def entity_stop(model: dict, grund: str) -> dict:
    """Bygger et HARD STOP-resultat for en ugyldig eller ikke-understøttet entity_type."""
    raw = model.get("track")
    track = str(raw).strip().upper() if raw is not None else None
    return {"metrics": {"track": track or "mangler",
                        "entity_type": model.get("entity_type"),
                        "formal_rating": normaliser_rating(model.get("formal_rating"))},
            "calculation_status": "NOT_CALCULATED",
            "gate": {"verdict": "HARD STOP", "max_rating": "n/a", "warnings": [], "notes": [],
                     "entity_stop": True,
                     "errors": [f"[Entity] {grund}"]}}
