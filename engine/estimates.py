"""Skøn- og BRB-hjælpere (basisrater, anker, konsensus, skønbegrundelse).
Input er BRB-tabeller og modeldata; output er klasser, percentiler og ankerstørrelser."""
from __future__ import annotations

import json
import os
import re

from engine.config import (
    BRB_KLASSER, BRB_NETTO_FULD, BRB_SALG_FULD, DEFLATOR_2015, MODEL_STI_NOEGLE,
    VALUTA_USD_METADATA, num
)


BRB_NETTO_FULD_TABEL = {"Full Universe": BRB_NETTO_FULD}


BRB_SALG_FULD_TABEL = {"Full Universe": BRB_SALG_FULD}


SKOEN_PCT_INDRE = (0.20, 0.80)


SKOEN_PCT_YDRE = (0.10, 0.90)


SKOEN_HISTORIK_VAEGT = 0.5


SKOEN_HORISONT_IX = 1


TERMINAL_ANKER_MAKS = 0.025


TERMINAL_BAAND_PP = 0.01


_F24_11_GRUND = ("prioren placerer modellens egen scenarievaekst (implied_earnings_cagr) - ankeret "
                 "er ikke uafhaengigt af skoennet")


PRIOR_HORISONT_IX = 0


def brb_kanter(etiket):
    """Omsætter en BRB-klasseetikette til (lav, høj) som decimaltal; ukendt format kaster ValueError."""
    if etiket.startswith("<("):
        return -1.0, -float(etiket[2:-1]) / 100.0
    if etiket.startswith(">"):
        return float(etiket[1:]) / 100.0, 1.0
    m = re.match(r"[(](\d+)[)]-[(](\d+)[)]$", etiket)
    if m:
        return -float(m.group(1)) / 100.0, -float(m.group(2)) / 100.0
    m = re.match(r"[(](\d+)[)]-0$", etiket)
    if m:
        return -float(m.group(1)) / 100.0, 0.0
    a, b = etiket.split("-")
    return float(a) / 100.0, float(b) / 100.0


def brb_percentil(tabel, klasse, ix, raekker, vaerdi):
    """Beregner percentilen for en værdi i en BRB-tabel; None hvis klassen eller totalvægten mangler."""
    if klasse not in tabel:
        return None
    vaegte = [tabel[klasse][i][ix] for i in range(len(raekker))]
    total = sum(vaegte)
    if not total:
        return None
    over = 0.0
    for v, etiket in zip(vaegte, raekker):
        lo, hi = brb_kanter(etiket)
        v = v / total
        if vaerdi <= lo:
            over += v
        elif vaerdi < hi:
            over += v * (hi - vaerdi) / (hi - lo)
    return {"andel_over": over, "percentil": 1.0 - over, "kolonne_sum": total,
            "kolonne_afvigelse_fra_100_pct": total - 1.0}


def brb_kvantil(tabel, klasse, ix, raekker, p):
    """Beregner kvantilen p i en BRB-tabel; None hvis klassen mangler eller vægtene er nul."""
    if klasse not in tabel:
        return None
    vaegte = [tabel[klasse][i][ix] for i in range(len(raekker))]
    total = sum(vaegte)
    if not total:
        return None
    maal = 1.0 - p
    if maal <= 0.0:
        return brb_kanter(raekker[-1])[1]
    akkum = 0.0
    for i in range(len(raekker) - 1, -1, -1):
        v = vaegte[i] / total
        if akkum + v < maal:
            akkum += v
            continue
        lo, hi = brb_kanter(raekker[i])
        if maal <= akkum:
            return lo
        return hi - (maal - akkum) / v * (hi - lo)
    return brb_kanter(raekker[0])[0]


def brb_klasse(omsaetning, valuta):
    """Placerer omsætning i en BRB-størrelsesklasse efter valuta og deflator.
    Returnerer (klasse, grund, mega) med None når input ikke kan bruges."""
    if not isinstance(omsaetning, (int, float)) or isinstance(omsaetning, bool) or omsaetning <= 0:
        return None, "modellen har ingen brugbar omsaetning", None
    kode = (valuta or "USD").strip().upper() or "USD"
    if kode != "USD":
        # Regnskabsvalutaen maa ikke flytte klassen; alias foelges, kursen bruges KUN her.
        post = VALUTA_USD_METADATA.get(kode) or {}
        if "alias" in post:
            post = VALUTA_USD_METADATA.get(post["alias"]) or {}
        kurs, fastsat = post.get("usd_pr_enhed"), str(post.get("fastsat") or "")
        ym = fastsat.split("-")
        gyldig_dato = len(ym) == 2 and len(ym[0]) == 4 and len(ym[1]) == 2 and all(p.isdigit() for p in ym) and 1 <= int(ym[1]) <= 12
        if not num(kurs) or kurs <= 0 or not gyldig_dato:
            return None, (f"modellens valuta er {valuta}, og den staar ikke gyldigt i "
                          f"VALUTA_USD_METADATA, saa klassen kan ikke bestemmes"), None
        omsaetning = omsaetning * kurs
    omsaetning = omsaetning / DEFLATOR_2015["faktor"]
    for navn, lo, hi in BRB_KLASSER:
        if lo <= omsaetning < hi:
            mega = ">$50,000 Mn" if omsaetning >= 50000.0 else None
            return navn, None, mega
    return None, "omsaetningen falder uden for modellernes klasser", None


INFLATION_HUS = 0.02


def _historik_omsaetning_cagr(model: dict):
    model_sti = model.get(MODEL_STI_NOEGLE)
    if not model_sti:
        return None, None, "modellens filsti er ikke oplyst"
    mappe = os.path.dirname(os.path.abspath(model_sti))
    tic = str(model.get("ticker") or "").strip().upper()
    sti = os.path.join(mappe, "regnskabshistorik_%s.json" % tic) if tic else None
    if not (sti and os.path.exists(sti)):
        try:
            kandidater = sorted(f for f in os.listdir(mappe)
                                if f.startswith("regnskabshistorik_") and f.endswith(".json"))
        except OSError as ex:
            return None, None, "historikmappen kunne ikke laeses (" + type(ex).__name__ + ")"
        if len(kandidater) == 1:
            sti = os.path.join(mappe, kandidater[0])
        else:
            return None, None, ("der er ingen regnskabshistorik_%s.json, og mappen har %d "
                                "kandidater (%s)" % (tic or "?", len(kandidater),
                                                     ", ".join(kandidater) or "ingen"))
    fil = os.path.basename(sti)
    try:
        with open(sti, "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError) as ex:
        return None, None, fil + " kan ikke laeses (" + type(ex).__name__ + ")"
    raa = {}
    for label, blok in (d.get("aar") or {}).items():
        v = ((blok or {}).get("vaerdier") or {}).get("omsaetning")
        if not num(v):
            continue
        try:
            aar_tal = int(str(label).strip().upper().replace("FY", ""))
        except ValueError:
            continue
        raa[aar_tal] = v
    if not raa:
        return None, None, fil + " har 0 aar med omsaetning - vaekstankeret kan ikke dannes"
    slut_aar = max(raa)
    kandidat = [a for a in raa if a <= slut_aar - 5]
    if kandidat:
        start_aar = max(kandidat)
    else:
        start_aar = min(raa)
    n = slut_aar - start_aar
    if n < 3:
        return None, None, "under 3 aars omsaetning i historikken"
    start, slut = raa[start_aar], raa[slut_aar]
    if start <= 0 or slut <= 0:
        return None, None, ("omsaetningen kan ikke give en CAGR (start %r, slut %r)"
                            % (start, slut))
    cagr = (slut / start) ** (1.0 / n) - 1.0
    grundlag = "FY%d -> FY%d (%d aar), %s" % (start_aar, slut_aar, n, fil)
    return cagr, grundlag, None


SKOEN_EPS_GRUPPER = ("scenarie_eps_base", "scenarie_eps_bear", "scenarie_eps_bull",
                     "anker_konsensus")


SCENARIE_EPS_BASIS_TOLERANCE = 0.25


_F32_S2_GRUND = ("Bear og Bull er sprogmodellens skoen; P20/P80 som anker er selv et skoen, og "
                 "det goer sandsynlighedsankeret tautologisk - gruppen vises som diagnose uden "
                 "magt")


_F32_S3_GRUND = ("Damodarans forventede EPS-vaekst pr. branche er konsensus paa brancheniveau, "
                 "ukorrigeret for analytikernes optimisme - en diagnose uden magt")


KONSENSUS_EPS_KOLONNE = "Expected Growth in EPS - Next 5 years"


def _splitfaktor(splits, filed):
    if filed is None or splits is None:
        return None
    f = 1.0
    for dato, forhold in splits:
        if dato > str(filed):
            f *= forhold
    return f


def _historik_kerne_cagr(model: dict) -> dict:
    ud = {"ni": None, "ni_n": None, "eps": None, "eps_n": None, "s": None, "grundlag": None,
          "fejl": None, "s_fejl": None}
    model_sti = model.get(MODEL_STI_NOEGLE)
    if not model_sti:
        ud["fejl"] = "modellens filsti er ikke oplyst"
        return ud
    mappe = os.path.dirname(os.path.abspath(model_sti))
    tic = str(model.get("ticker") or "").strip().upper()
    sti = os.path.join(mappe, "regnskabshistorik_%s.json" % tic) if tic else None
    if not (sti and os.path.exists(sti)):
        try:
            kandidater = sorted(f for f in os.listdir(mappe)
                                if f.startswith("regnskabshistorik_") and f.endswith(".json"))
        except OSError as ex:
            ud["fejl"] = "historikmappen kunne ikke laeses (" + type(ex).__name__ + ")"
            return ud
        if len(kandidater) == 1:
            sti = os.path.join(mappe, kandidater[0])
        else:
            ud["fejl"] = ("der er ingen regnskabshistorik_%s.json, og mappen har %d kandidater "
                          "(%s)" % (tic or "?", len(kandidater), ", ".join(kandidater) or "ingen"))
            return ud
    fil = os.path.basename(sti)
    try:
        with open(sti, "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError) as ex:
        ud["fejl"] = fil + " kan ikke laeses (" + type(ex).__name__ + ")"
        return ud
    ni, eps, manglende_dato = {}, {}, []
    for label, blok in (d.get("aar") or {}).items():
        try:
            aar_tal = int(str(label).strip().upper().replace("FY", ""))
        except ValueError:
            continue
        v = (blok or {}).get("vaerdier") or {}
        if num(v.get("nettoresultat")):
            ni[aar_tal] = v["nettoresultat"]
        e = v.get("udvandet_eps")
        if num(e):
            filed = (((blok or {}).get("kilde") or {}).get("udvandet_eps") or {}).get("filed")
            fk = _splitfaktor(model.get("splits"), filed)
            if fk is None:
                manglende_dato.append("FY%d" % aar_tal)
            else:
                eps[aar_tal] = e / fk
    if not ni:
        ud["fejl"] = fil + " har 0 aar med nettoresultat - EPS-ankeret kan ikke dannes"
        return ud

    def _cagr(serie):
        aar = sorted(serie)
        if not aar:
            return None, None
        slut = aar[-1]
        for n in (5, 4, 3):
            start, ende = serie.get(slut - n), serie.get(slut)
            if num(start) and num(ende) and start > 0 and ende > 0:
                return (ende / start) ** (1.0 / n) - 1.0, n
        return None, None

    ni_c, ni_n = _cagr(ni)
    eps_c, eps_n = _cagr(eps)
    ud.update({"ni": ni_c, "ni_n": ni_n, "eps": eps_c, "eps_n": eps_n})
    if ni_c is None:
        ud["fejl"] = fil + " giver ingen positiv nettoindkomst-CAGR over 3-5 aar"
        return ud
    ud["grundlag"] = "egen nettoindkomst-CAGR %.4f (%d aar) fra %s" % (ni_c, ni_n, fil)
    if eps_c is None:
        ud["s_fejl"] = ("aktieantallets vaekst kunne ikke regnes: EPS-historikken giver ingen "
                        "brugbar CAGR" + (" (splitdatoen mangler for %s)"
                                          % ", ".join(manglende_dato) if manglende_dato else ""))
    elif eps_n != ni_n:
        ud["s_fejl"] = ("aktieantallets vaekst kunne ikke regnes: EPS' %d-aars vindue er ikke "
                        "nettoindkomstens %d-aars vindue" % (eps_n, ni_n))
    else:
        ud["s"] = (1.0 + ni_c) / (1.0 + eps_c) - 1.0
    return ud


def _skoen_anker_ukendt(grund):
    ud = {"inflation": INFLATION_HUS, "version": "2026-10-01"}
    for navn in ("sandsynligheder", "fase1_vaekst", "fase2_vaekst", "terminal_vaekst",
                 "multipel"):
        ud[navn] = {"model": None, "anker": None, "anker_grundlag": None, "zone": "ukendt",
                    "mangler": [grund],
                    "anker_uafhaengigt": False if navn == "sandsynligheder" else True}
        if navn == "sandsynligheder":
            ud[navn]["anker_grund"] = _F24_11_GRUND
        if navn == "fase1_vaekst":
            ud[navn].update({"percentil": None, "p10": None, "p20": None, "p50": None,
                             "p80": None, "p90": None, "tabel": None})
    for navn in SKOEN_EPS_GRUPPER:
        ud[navn] = {"model": None, "anker": None, "anker_grundlag": None, "zone": "ukendt",
                    "mangler": [grund], "percentil": None,
                    "anker_uafhaengigt": navn in ("scenarie_eps_base", "anker_konsensus")}
        if navn in ("scenarie_eps_bear", "scenarie_eps_bull"):
            ud[navn]["anker_grund"] = _F32_S2_GRUND
        if navn == "anker_konsensus":
            ud[navn]["rolle"] = _F32_S3_GRUND
    return ud


def _konsensus_dato(model, snap):
    # Reference-datoen kommer fra modellen, aldrig maskinens dagsdato.
    for v in (model.get("spot_price_date"), model.get("analysis_date"),
              (snap or {}).get("hentet")):
        if v:
            return v
    return None


def _brugt_vaekst(ud_poster, status, navn, raa):
    # Spejler anvend_skoen_anker: fasen regnes kun paa et anker, der faktisk blev sat ind.
    z = (ud_poster or {}).get(navn) or {}
    if (status or {}).get(navn) == "gyldig":
        return raa
    if z.get("kilde") == "konsensus" and num(z.get("anker")):
        return z["anker"]
    if (z.get("zone") not in ("ydre", "uden_for") or not num(z.get("anker"))
            or not num(z.get("model"))):
        return raa
    if navn == "terminal_vaekst":
        return z["anker"] if z["anker"] < z["model"] else raa
    p50 = z.get("p50")
    return (z["anker"] if p50 is not None
            and abs(z["anker"] - p50) < abs(z["model"] - p50) else raa)


def _konsensus_snapshot(model: dict):
    # konsensus_<TIC>.json i modelmappen; None naar filen mangler, saa et manglende snapshot
    # ikke bliver et loft. En model uden for repoets eksempelmapper arver aldrig andres snapshots.
    tic = str(model.get("ticker") or "").strip().upper()
    sti_model = model.get(MODEL_STI_NOEGLE)
    if not (tic and sti_model):
        return None
    mappe = os.path.dirname(os.path.abspath(sti_model))
    try:
        with open(os.path.join(mappe, "konsensus_%s.json" % tic), encoding="utf-8") as fh:
            snap = json.load(fh)
    except (OSError, ValueError):
        return None
    return snap if isinstance(snap, dict) else None


def _konsensus_fase1_ben(kons, p50_salg):
    # Vaegten paa n_rev alene; uden rev_ok eller friskhed står basisrate-benet.
    if not isinstance(kons, dict) or not kons.get("rev_ok"):
        return None
    if not (kons.get("friskhed") or {}).get("ok"):
        return None
    w = kons.get("veagt_rev") or 0.0
    return ((1.0 - w) * p50_salg + w * kons["g_rev_kons_5y"]
            if num(kons.get("g_rev_kons_5y")) else p50_salg)


def _konsensus_scenarie_eps(k: dict):
    # Ved 5 <= n_eps < 10 vejer konsensus halvt med basisrate-stien.
    low, avg, high = k.get("eps_low_T"), k.get("eps_avg_T"), k.get("eps_high_T")
    if k.get("veagt_eps") == 0.5 and num(k.get("eps_basisrate_T")):
        w, b = 0.5, k["eps_basisrate_T"]
        low, avg, high = ((None if not num(x) else w * x + w * b) for x in (low, avg, high))
    if not all(num(x) for x in (low, avg, high)):
        return None
    return {"bear": low, "base": avg, "bull": high}


def _konsensus_hold_loft(anker, status):
    # Uanvendelig konsensus med et snapshot giver max_rating HOLD; uden snapshot
    # intet loft, og en gyldig begrundelse ophaever det.
    k = (anker or {}).get("anker_konsensus") or {}
    return bool(k.get("har_snapshot") and k.get("brugbar") is False
                and (status or {}).get("scenarie_eps_base") != "gyldig")


SKOEN_GRUPPER = ("sandsynligheder", "fase1_vaekst", "fase2_vaekst", "terminal_vaekst", "multipel")


SKOEN_BEGRUNDELSE_GRUPPER = SKOEN_GRUPPER + ("scenarie_eps_base",)


SKOEN_BEGRUNDELSE_TOLERANCE = 0.005


_KILDE_RE = re.compile(r"^(?P<sti>.+):(?P<linje>\d+)$")


_TAL_RE = re.compile(r"-?\d[\d.,]*")


_SELVHENVISNING_RE = re.compile(r"(^|/)(model_[^/]*\.json|engine_[^/]*\.json|ANALYSE_[^/]*\.md)$|(^|/)historik/")


SKOEN_LINJETYPER = {
    "omsaetning": (re.compile(r"\b(revenues?|net sales|sales|oms(æ|ae)tning|turnover|royalt\w*|subscriptions?)\b"),
                   re.compile(r"\b(cost of|deferred|unearned|per share|marketing|proceeds|marketable|securities)\b")),
    "driftsresultat": (re.compile(r"\b(operating (income|profit|result)|income from operations|ebit|driftsresultat)\b"),
                       None),
    "nettoresultat": (re.compile(r"\b(net (income|profit|earnings)|profit for the|(å|aa)rets resultat)\b"),
                      re.compile(r"\btax(es)? on\b")),
    "resultat_pr_aktie": (re.compile(r"\b(per share|earnings per|diluted|basic|eps)\b"), None),
    "bruttoresultat": (re.compile(r"\bgross (profit|margin)\b"), None),
    "kontantstroem_drift": (re.compile(r"\b(cash (provided by|used in|generated (by|from)) operat|cash flows? from operat"
                                       r"|free cash flow)"), None),
    # En multipel-begrundelse skal citere en multipel, ikke en EPS- eller omsaetningslinje.
    "multipel": (re.compile(r"\b(multiples?|multipl\w*|p/e|pe ratio|ev/ebit(da)?|price\s*[/ ]?\s*earnings)\b"
                            r"|\d\s*[x×]"), None),
}


SKOEN_TILLADTE_LINJETYPER = dict(
    {g: tuple(t for t in SKOEN_LINJETYPER if t != "multipel")
     for g in ("sandsynligheder", "scenarie_eps_base")},
    multipel=("multipel",),
    **{g: tuple(t for t in SKOEN_LINJETYPER if t not in ("resultat_pr_aktie", "multipel"))
       for g in ("fase1_vaekst", "fase2_vaekst", "terminal_vaekst")})


def _tal_paa_linjen(linje):
    ud = []
    for m in _TAL_RE.finditer(linje):
        raa = m.group(0).rstrip(".,")
        if not raa:
            continue
        er_pct = linje[m.end():].lstrip().startswith("%")
        for tekst in (raa.replace(",", ""), raa.replace(".", "").replace(",", ".")):
            try:
                v = float(tekst)
            except ValueError:
                continue
            ud.append((v, er_pct))
    return ud


_PERIODE_RE = re.compile(r"\b(q[1-4]|h[12]|fy\s*'?\d{2,4}|fy|fiscal( year)?|(19|20)\d{2})\b")


def _linje_etiket(linje, gruppe=None):
    if "|" in linje:
        for celle in linje.split("|"):
            c = _PERIODE_RE.sub(" ", celle.strip().lower()).strip(" ·:,-")
            if c and any(t.isalpha() for t in c):
                return " ".join(c.split())
        if gruppe == "multipel":
            # En tabelcelle som '14x'/'14×' er selv en multipel-etiket ('×' er ikke alpha).
            for celle in linje.split("|"):
                c = " ".join(celle.strip().lower().split())
                if c and any(t.isdigit() for t in c) and ("x" in c or "×" in c):
                    return c
        return ""
    t = _PERIODE_RE.sub(" ", linje.lower())
    m = re.search(r"\d", t)
    return " ".join((t[:m.start()] if m else t).split()).strip(" ·:,-")


def _linje_baerer_driver(gruppe, linje):
    etiket = _linje_etiket(linje, gruppe)
    for typ in SKOEN_TILLADTE_LINJETYPER.get(gruppe, ()):
        match, undtagen = SKOEN_LINJETYPER[typ]
        if match.search(etiket) and not (undtagen is not None and undtagen.search(etiket)):
            return True
    return False
