"""Delte matematik- og værdiansættelseshjælpere (DCF, TTM, multipler, WACC).
Input er tal og modelblokke; output er beregnede værdier og statustekster."""
from __future__ import annotations

import json
import os
import statistics

from engine.config import (
    DUAL_BRO_TOLERANCE, DUAL_GAB_ADVARSEL, DUAL_GAB_GRAENSE, IKKE_SUMMERBARE,
    VENDING_KONVERGENS_TOLERANCE, VENDING_MIN_AAR, VENDING_START_TOLERANCE, fmt, num, safe_div
)


def vendingssti_fejl(sti, start_pengestroem, terminal_g):
    """Validerer en vendingssti; returnerer en liste af fejltekster (tom ved gyldig sti)."""
    f = []
    if not isinstance(sti, (list, tuple)):
        return [f"'turnaround_path' skal vaere en liste af pengestroemme aar for aar, men er "
                f"{type(sti).__name__}."]
    if any(not isinstance(x, (int, float)) or isinstance(x, bool) for x in sti):
        return ["'turnaround_path' skal kun indeholde tal. Et aar uden et tal kan ikke diskonteres."]
    if len(sti) < VENDING_MIN_AAR:
        f.append(f"'turnaround_path' har {len(sti)} aar. En vending kraever mindst {VENDING_MIN_AAR} - "
                 "under det er stien to tal og en forhaabning, ikke en model.")
        return f
    if num(start_pengestroem):
        afvig = abs(sti[0] - start_pengestroem)
        graense = max(abs(start_pengestroem) * VENDING_START_TOLERANCE, 1e-9)
        if afvig > graense:
            f.append(f"Foerste aar i stien er {sti[0]:,.1f}, men den maalte pengestroem er "
                     f"{start_pengestroem:,.1f}. Stien skal begynde dér, hvor selskabet er "
                     f"(inden for {VENDING_START_TOLERANCE:.0%}) - ellers er vendingen forudsat i aar 1 "
                     f"i stedet for modelleret.")
    positiv_set = False
    for i, x in enumerate(sti, start=1):
        if x > 0:
            positiv_set = True
        elif positiv_set:
            f.append(f"Pengestroemmen er positiv tidligere i stien, men aar {i} er {x:,.1f}. En vending "
                     "gaar én vej; svinger driften tilbage i minus, kan terminalvaerdien ikke beregnes "
                     "paa sidste aar.")
            break
    if sti[-1] <= 0:
        f.append(f"Sidste aar i stien er {sti[-1]:,.1f} ≤ 0. Terminalvaerdien regnes paa sidste aar, og "
                 "en vending, der ikke naar en positiv pengestroem, har ingen terminalvaerdi.")
    if len(sti) >= 2 and sti[-2] > 0 and sti[-1] > 0 and num(terminal_g):
        sidste_vaekst = sti[-1] / sti[-2] - 1
        if sidste_vaekst > terminal_g + VENDING_KONVERGENS_TOLERANCE:
            f.append(f"Sidste aars vaekst i stien er {sidste_vaekst:+.1%}, men terminalvaeksten er "
                     f"{terminal_g:+.1%}. Terminalvaerdien regnes paa sidste aar, saa stien skal vaere "
                     f"konvergeret dér (hoejst terminalvaeksten + "
                     f"{VENDING_KONVERGENS_TOLERANCE:.0%}). Ellers hviler hele vaerdien paa, at "
                     f"vaeksten braekker af praecis naar modellen stopper.")
    return f


def reinvestering(nopat_foer, vaekst, afkast_ny_kapital):
    """Beregner reinvesteringen for en vækstrate; returnerer None ved ugyldige eller ikke-positive input."""
    if not (num(nopat_foer) and num(vaekst) and num(afkast_ny_kapital)):
        return None
    if afkast_ny_kapital <= 0 or nopat_foer <= 0:
        return None
    return (nopat_foer * (1 + vaekst) - nopat_foer) / afkast_ny_kapital


def fundamental_flertrins_pe(ke, terminal_g, g_fase1, g_fase2, fase1_aar, fase2_aar,
                             nopat_ttm, shares, ronic_vaekst):
    """Beregner en fundamental flertrins-P/E i båndet [5; 60]; returnerer None hvis input ikke kan bruges."""
    if not all(num(x) for x in (ke, terminal_g, g_fase1, g_fase2, fase1_aar, fase2_aar,
                                nopat_ttm, shares, ronic_vaekst)):
        return None
    if shares <= 0 or nopat_ttm <= 0 or ronic_vaekst <= 0 or not (ke > terminal_g):
        return None
    a1, a2 = int(fase1_aar), int(fase2_aar)
    if a1 < 0 or a2 < 0:
        return None
    x = nopat_ttm / shares
    for t in (1, 2):
        x *= 1 + (g_fase1 if t <= a1 else g_fase2)
    x2 = x
    if x2 <= 0:
        return None
    x_t, t, pv_sum = x2, 2, 0.0
    for _ in range(max(a1 + a2 - 2, 0)):
        t += 1
        g_t = g_fase1 if t <= a1 else g_fase2
        x_t *= 1 + g_t
        afgift = reinvestering(x_t, g_t, ronic_vaekst)
        if afgift is None:
            return None
        pv_sum += (x_t - afgift) / (1 + ke) ** (t - 2)
    x_term = x_t * (1 + terminal_g)
    afgift_term = reinvestering(x_term, terminal_g, ke)  # RONIC_T = Ke
    if afgift_term is None:
        return None
    udbetaling_term = x_term - afgift_term
    if udbetaling_term <= 0:
        return None
    pv_sum += (udbetaling_term / (ke - terminal_g)) / (1 + ke) ** (t - 2)
    if pv_sum <= 0:
        return None
    # Domænebåndet [5,0x; 60,0x] holder opkøbsgoodwill og ekstremt lav WACC ude.
    return min(60.0, max(5.0, pv_sum / x2))


FLERFASET_AAR = 5


def kraevet_vaekst(ev, wacc, start_flow, aar=FLERFASET_AAR, terminal_g=0.025,
                   afkast_ny_kapital=None, nopat_start=None, ronic_terminal=None,
                   terminal_ud=None):
    """Løser den vækst, der giver nutidsværdi = EV; returnerer None hvis den ikke findes."""
    # Når terminalen betaler for sin vækst, er det RONIC_T og ikke WACC, der skal ligge over
    # g_T; ellers overstiger reinvesteringsraten hele indtjeningen.
    _ronic_t = ronic_terminal if (num(ronic_terminal) and ronic_terminal > 0) else wacc
    if (not (num(ev) and num(wacc) and num(start_flow)) or start_flow <= 0
            or terminal_g >= _ronic_t):
        return None
    lo, hi = -0.90, 3.0
    # Med en reinvesteringsafgift vokser nutidsværdien kun, så længe væksten kan finansieres;
    # over afkastet på ny kapital bliver pengestrømmen negativ, og søgningen stoppes.
    if num(afkast_ny_kapital) and afkast_ny_kapital > 0:
        hi = min(hi, afkast_ny_kapital * 0.999)
        if hi <= lo:
            return None

    # Vækst koster kapital: afgiften er DCF'ens egen reinvesteringsfunktion, så motoren
    # ikke giver to svar på ét spørgsmål.
    betaler = (num(afkast_ny_kapital) and afkast_ny_kapital > 0
               and num(nopat_start) and nopat_start > 0)

    # Terminalen regnes altid med DCF'ens RONIC_T; vagten ovenfor afviser g_T >= RONIC_T,
    # så nutidsværdien er ikke-aftagende. Rækker væksten ikke, er svaret None.

    def nutidsvaerdi(g, terminal_ud=None):
        f, n, pv = start_flow, nopat_start, 0.0
        for i in range(1, aar + 1):
            f *= (1 + g)
            if betaler:
                pv += (f - reinvestering(n, g, afkast_ny_kapital)) / (1 + wacc) ** i
            else:
                pv += f / (1 + wacc) ** i
            # NOPAT fremskrives med samme vækst som pengestrømmen (dcf_value: n *= (1+g)).
            if num(n) and n > 0:
                n *= (1 + g)
        # Terminalåret: vedligeholdelses-stien 'betaler'; ellers NOPAT_{T+1} x (1 - g_T/RONIC_T).
        nopat_t1 = n * (1 + terminal_g) if (num(n) and n > 0) else None
        if betaler:
            fri_t = f * (1 + terminal_g) - reinvestering(n, terminal_g, afkast_ny_kapital)
            ronic_brugt = None
        elif nopat_t1 is not None:
            _ronic_g = _ronic_t
            fri_t = nopat_t1 * (1 - terminal_g / _ronic_g)
            ronic_brugt = _ronic_g
        else:
            fri_t = f * (1 + terminal_g)
            ronic_brugt = None
        if terminal_ud is not None:
            terminal_ud.clear()
            if ronic_brugt is not None:
                terminal_ud.update({"nopat_t1": nopat_t1, "fcf_t1": fri_t,
                                    "ronic": ronic_brugt})
        return pv + (fri_t / (wacc - terminal_g)) / (1 + wacc) ** aar

    if nutidsvaerdi(hi, terminal_ud) < ev:
        return None  # selv 300 % om aaret raekker ikke - tallet ville vildlede
    for _ in range(200):
        midt = (lo + hi) / 2
        if nutidsvaerdi(midt, terminal_ud) < ev:
            lo = midt
        else:
            hi = midt
    return (lo + hi) / 2


def dcf_vaerdi_ny_terminal(g, f0, n0, w, gt, ronic, aar=FLERFASET_AAR):
    """Beregner DCF-værdi med en ny terminalformel og afkastkrav på ny kapital."""
    f, n, pv = f0, n0, 0.0
    for i in range(1, aar + 1):
        f *= (1 + g)
        pv += f / (1 + w) ** i
        n *= (1 + g)
    fri_t = n * (1 + gt) * (1 - gt / ronic)
    return pv + (fri_t / (w - gt)) / (1 + w) ** aar


def dual_gab_zone(gab: float) -> str:
    """Klassificerer et dual-gab som 'ok', 'bro_kraevet' eller 'over'."""
    if gab > DUAL_GAB_GRAENSE:
        return "over"
    return "bro_kraevet" if gab >= DUAL_GAB_ADVARSEL else "ok"


def dual_gab_naevner(v1, v2):
    """Returnerer den neutrale nævner (V1+V2)/2, eller None hvis den ikke er positiv."""
    if not (num(v1) and num(v2)):
        return None
    mid = (v1 + v2) / 2.0
    return mid if mid > 0 else None


BEAR_ALARM_MEDIAN_RATIO = 0.90


def bear_alarm_to_ben(bear_multipel, base_multipel, median_multipel, median_aar=None):
    """Returnerer (ben, linjer) når Bear-multiplen er tæt på den historiske median; ellers tomme lister."""
    ben, linjer = [], []
    if (num(bear_multipel) and num(median_multipel) and median_multipel > 0
            and bear_multipel / median_multipel >= BEAR_ALARM_MEDIAN_RATIO):
        ben.append("ekstern")
        aar = f" ({median_aar} aar)" if median_aar else ""
        linjer.append(f"EKSTERN historisk plausibilitet: Bear-multiplen {bear_multipel:.2f}x er "
                      f"{bear_multipel / median_multipel:.0%} af selskabets egen femaarsmedian "
                      f"{median_multipel:.2f}x{aar} (graensen er {BEAR_ALARM_MEDIAN_RATIO:.0%})")
    return ben, linjer


def dual_bro_kontrol(bro, forskel):
    """Efterprøver en dual-bro mod gabet; returnerer (ok, sum, tekst) og afviser ugyldige poster."""
    if not isinstance(bro, (list, tuple)) or not bro:
        return False, None, "der er ingen 'dual_bro' i modellen"
    dele, sum_ = [], 0.0
    for i, p in enumerate(bro):
        if not isinstance(p, dict):
            return False, None, (f"post {i + 1} er ikke et objekt med 'post' og 'beloeb', men "
                                 f"{type(p).__name__}")
        b = p.get("beloeb")
        if isinstance(b, bool) or not isinstance(b, (int, float)):
            return False, None, (f"post {i + 1} ('{str(p.get('post') or '?')[:40]}') har intet tal i "
                                 f"'beloeb' - et beloeb pr. aktie kan ikke vaere tekst eller tomt")
        dele.append(f"{str(p.get('post') or '?')[:60]} {b:+,.2f}")
        sum_ += float(b)
    if abs(forskel) < 1e-12:
        return False, sum_, "forskellen er nul, og en bro kan ikke forklare et gab, der ikke er der"
    afvigelse = abs(sum_ - forskel)
    tekst = (f"Broen summerer til {sum_:+,.2f} pr. aktie mod forskellen {forskel:+,.2f} "
             f"(afvigelse {afvigelse:,.2f} = {afvigelse / abs(forskel):.1%} af forskellen; grænsen "
             f"er {DUAL_BRO_TOLERANCE:.0%}): " + "; ".join(dele) +
             ". Motoren efterprøver summen, ikke posternes faglige kvalitet.")
    # Tolerancen er relativ og lille, så et brøk som præcis 5,0 % ikke afvises af
    # flydende-komma-støj; den flytter ikke grænsen.
    if afvigelse <= DUAL_BRO_TOLERANCE * abs(forskel) + 1e-9 * max(1.0, abs(forskel)):
        return True, sum_, tekst
    return False, sum_, tekst + (f" Summen rammer altså IKKE forskellen inden for "
                                 f"{DUAL_BRO_TOLERANCE:.0%}.")


FCF_NOPAT_LAV, FCF_NOPAT_HOEJ = 0.5, 2.0


def dcf_metodestatus(dcf_findes, dcf_vaerdi, start_fcff, turnaround, fcf_over_nopat=None,
                     fcf_hvor=None, investeringscyklus_uden_sti=False):
    """Returnerer (status, grund) for om DCF'en er VALID, VALID_WITH_WARNING eller NOT_RELIABLE."""
    if not num(start_fcff):
        return ("NOT_RELIABLE",
                "start-FCFF kan ikke maales, saa DCF'ens indgang er ikke efterproevet")
    if start_fcff <= 0:
        return ("NOT_RELIABLE",
                f"start-FCFF er {fmt(start_fcff)} og ikke positiv: DCF'en beskriver en pengestroem, "
                "der ikke er der")
    if not dcf_findes:
        return ("NOT_RELIABLE",
                "der er ingen 3-fase DCF at regne paa (modellen har ingen 'dcf'-blok)")
    if not num(dcf_vaerdi):
        return ("NOT_RELIABLE",
                "DCF-blokken gav ingen pengestroemsvaerdi pr. aktie, saa metoden har intet tal")
    if turnaround:
        return ("NOT_RELIABLE",
                "case-profilen er TURNAROUND: pengestroemmen er midlertidig, og DCF'en beskriver "
                "ikke den drift, selskabet skal tilbage til")
    adv = []
    if investeringscyklus_uden_sti:
        adv.append("erklaeret investeringscyklus uden 'maintenance_capex' (vedligeholdelses-stien "
                   "findes ikke)")
    if num(fcf_over_nopat):
        if fcf_over_nopat < FCF_NOPAT_LAV:
            adv.append(f"FCF/NOPAT {fcf_over_nopat:.3f} {fcf_hvor or ''} ligger under "
                       f"{FCF_NOPAT_LAV:g}: svag kontantkonvertering")
    else:
        adv.append("FCF/NOPAT kan ikke maales (pengestroem og NOPAT er ikke begge positive tal)")
    if adv:
        return "VALID_WITH_WARNING", "; ".join(adv)
    return "VALID", f"FCF/NOPAT {fcf_over_nopat:.3f} {fcf_hvor or ''}"


def scenarie_metodestatus(eps_base, bear_alarm):
    """Returnerer (status, grund) for scenarieværdien ud fra Base-EPS og Bear-alarmen."""
    if not num(eps_base) or eps_base <= 0:
        return ("NOT_RELIABLE",
                f"EPS i Base er {fmt(eps_base)} og ikke positiv: scenarievægten hviler på et tab")
    ben, linjer = bear_alarm
    if ben:
        return "VALID_WITH_WARNING", "; ".join(linjer)
    return "VALID", ""


PRIMAER_METODER = ("dcf", "vedligeholdelses_dcf", "scenarievaerdi")


VEDLIGEHOLD_CAPEX_OVER_MEDIAN = 0.25


def vedligeholdelses_sti_maal(model_sti, ttm_omsaetning=None, ttm_capex=None, ticker=None):
    """Måler capex-intensitet mod historisk median; returnerer (målt, ratio, median, antal år, fil, grund)."""
    if not model_sti:
        return False, None, None, 0, None, "modelstien er ikke oplyst"
    mappe = os.path.dirname(os.path.abspath(model_sti))
    navn = "regnskabshistorik_%s.json"
    tic_fil = os.path.basename(model_sti)[len("model_"):-len(".json")]
    tic = (str(ticker).strip().upper() if ticker else "") or None
    sti = os.path.join(mappe, navn % tic) if tic else None
    valgt = "tickeren '%s'" % tic if sti and os.path.exists(sti) else None
    if not (sti and os.path.exists(sti)):
        # Fald tilbage til mappens ENESTE historikfil; er der flere, gættes der ikke.
        kandidater = sorted(f for f in os.listdir(mappe)
                            if f.startswith("regnskabshistorik_") and f.endswith(".json"))
        if len(kandidater) == 1:
            sti = os.path.join(mappe, kandidater[0])
            valgt = "mappens eneste historikfil"
        else:
            return (False, None, None, 0, None,
                    "der er ingen regnskabshistorik_%s.json, og mappen har %d kandidater (%s)"
                    % (tic or tic_fil, len(kandidater), ", ".join(kandidater) or "ingen"))
    fil = os.path.basename(sti)
    try:
        with open(sti, "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError) as ex:
        return (False, None, None, 0, fil,
                "%s kan ikke laeses (%s)" % (fil, type(ex).__name__))
    ratios = []
    for blok in (d.get("aar") or {}).values():
        v = (blok or {}).get("vaerdier") or {}
        o, c = v.get("omsaetning"), v.get("capex")
        if num(o) and o > 0 and num(c):
            ratios.append(abs(c) / o)
    if len(ratios) < 2:
        return (False, None, None, len(ratios), fil,
                "%s har %d aar med baade omsaetning og capex (der kraeves 2)"
                % (fil, len(ratios)))
    median = statistics.median(ratios)
    oms, cap = ttm_omsaetning, ttm_capex
    if not (num(oms) and oms > 0 and num(cap) and median > 0):
        return (False, None, median, len(ratios), fil,
                "TTM-tallene kan ikke bruges (omsaetning %s, capex %s, median %.4f)"
                % (oms, cap, median))
    ratio = abs(cap) / oms
    maalt = bool(ratio >= (1.0 + VEDLIGEHOLD_CAPEX_OVER_MEDIAN) * median)
    return (maalt, ratio, median, len(ratios), fil, "laest fra %s (%s)" % (fil, valgt))


def vedligeholdelses_sti_grundlag(maal):
    """Formulerer grundlaget for vedligeholdelses-stiens capex-måling som tekst."""
    _, ratio, median, aar, fil, grund = maal
    krav = (f"kravet er mindst {VEDLIGEHOLD_CAPEX_OVER_MEDIAN:.0%} over medianen; er den "
            "ikke opfyldt, vaelges vedligeholdelses-DCF'en ikke")
    if ratio is None or median is None:
        return (f" capex-intensiteten kan IKKE maales: {grund} - og uden en historik er "
                "investeringscyklussen en pastaand og ikke en maaling.")
    return (f" capex/omsaetning TTM er {ratio:.2%} mod selskabets egen median {median:.2%} "
            f"({aar} aar i {fil}), altsaa {ratio / median:.2f}x - {krav}.")


def primaer_metode(track=None, dcf_status=None, dcf_statusgrund="", investeringscyklus=False,
                   har_vedligeholdelses_sti=False, scen_status=None, scen_statusgrund="",
                   dcf_vaerdi=None, vedligehold_vaerdi=None, scen_vaerdi=None,
                   dcf_metodegrundlag="", investeringscyklus_maalt=False, maalt_grundlag=""):
    """Vælger primær metode og returnerer dict med metode, værdi og begrundelse."""
    if str(track or "").strip().upper() != "I":
        return {"metode": "ukendt", "vaerdi": None,
                "grundlag": f"Spor {track!r} er ikke understøttet; kun Spor I beregnes."}
    if dcf_status == "NOT_RELIABLE":
        metode, vaerdi = "scenarievaerdi", scen_vaerdi
        grund = (f"DCF'ens status er NOT_RELIABLE ({dcf_statusgrund or 'grund ikke angivet'}), saa "
                 "pengestroemmen kan ikke normaliseres, og DCF'en kan derfor ikke vaelges. "
                 "Scenarieværdien er primaer, som i dag; den primaere metodes tal er "
                 f"{fmt(scen_vaerdi)}.")
    elif dcf_status == "VALID_WITH_WARNING":
        metode, vaerdi = "scenarievaerdi", scen_vaerdi
        grund = (f"DCF'ens status er VALID_WITH_WARNING ({dcf_statusgrund or 'grund ikke angivet'}): "
                 "DCF'en har et tal, men baerer en advarsel, den ikke selv kan ophaeve, og et tal "
                 "med forbehold maa ikke vaelges som det baerende (et usikkert belaeg giver ikke "
                 "det beroligende svar). Scenarieværdien er derfor "
                 f"primaer, og DCF'en er krydstjek; den primaere metodes tal er {fmt(scen_vaerdi)}.")
    elif investeringscyklus and har_vedligeholdelses_sti and investeringscyklus_maalt:
        metode, vaerdi = "vedligeholdelses_dcf", vedligehold_vaerdi
        grund = ("Erklaeret investeringscyklus med vedligeholdelses-sti, og cyklussen er MAALT"
                 f"{str(maalt_grundlag or '').rstrip('.')}: en del af aarets capex er vaekstinvestering, og den faktiske "
                 "pengestroem er derfor midlertidig lav. Vedligeholdelses-DCF'en er den primaere, "
                 "og den raa DCF og scenarieværdien er krydstjek; den primaere metodes tal er "
                 f"{fmt(vedligehold_vaerdi)}.")
    elif investeringscyklus and har_vedligeholdelses_sti:
        aarsag = (" Flaget 'investment_cycle_flag' staar derfor ikke alene om at vaelge "
                  "vedligeholdelses-DCF'en: cyklussen skal vaere maalt." + (maalt_grundlag or ""))
        if dcf_status == "VALID":
            metode, vaerdi = "dcf", dcf_vaerdi
            grund = (f"DCF'ens status er VALID ({dcf_statusgrund or 'grund ikke angivet'}), og "
                     "vedligeholdelses-stien er ikke valgt." + aarsag + " Primaer metodens tal er "
                     f"{fmt(dcf_vaerdi)} ({dcf_metodegrundlag or 'grundlag ikke oplyst'}).")
        else:
            metode, vaerdi = "scenarievaerdi", scen_vaerdi
            grund = (f"DCF'ens status er {dcf_status or 'ikke oplyst'}, og reglen vaelger derfor "
                     "ikke DCF'en." + aarsag + " Scenarieværdien er primaer, som i dag.")
    elif dcf_status == "VALID":
        metode, vaerdi = "dcf", dcf_vaerdi
        grund = (f"DCF'ens status er VALID ({dcf_statusgrund or 'grund ikke angivet'}), saa "
                 "pengestroemmen kan normaliseres og DCF'en vaelges som den primaere metode; "
                 "scenarieværdien er krydstjek. Primaer metodens tal er "
                 f"{fmt(dcf_vaerdi)} ({dcf_metodegrundlag or 'grundlag ikke oplyst'}).")
    else:
        metode, vaerdi = "scenarievaerdi", scen_vaerdi
        grund = (f"DCF'ens status er {dcf_status or 'ikke oplyst'}, og reglen vaelger derfor ikke "
                 "DCF'en. Scenarieværdien er primaer, som i dag.")
    if not num(vaerdi):
        if metode != "scenarievaerdi" and num(scen_vaerdi):
            grund += (f" Den primaere metode gav intet tal, saa vaerdien falder tilbage til "
                      f"scenarieværdien {scen_vaerdi:.2f}.")
            metode, vaerdi = "scenarievaerdi", scen_vaerdi
        elif metode != "dcf" and num(dcf_vaerdi):
            grund += (f" Den primaere metode gav intet tal, saa vaerdien falder tilbage til DCF'en "
                      f"{dcf_vaerdi:.2f}.")
            metode, vaerdi = "dcf", dcf_vaerdi
    if metode != "scenarievaerdi":
        grund += (" Den bindende vaerdi (fair_pv_effective) er derfor denne metodes tal, og krydstjekket, "
                  "den anden metodes tal, maales fra den.")
    return {"metode": metode, "vaerdi": vaerdi, "grundlag": grund}


def dcf_sti_aarsag(vaekst_capex=None, ronic_ny=None, wacc=None) -> tuple:
    """Returnerer (investeringsgrund, ronic-grund) som forklarende tekster til DCF-stien."""
    if num(vaekst_capex) and vaekst_capex > 0:
        mindre = "En sti, der fratrakker MINDRE investering, maa ikke give en lavere vaerdi"
    else:
        mindre = ("Stien fratraekker ikke mindre investering end grundstien (vaekst-capex "
                  + (f"{vaekst_capex:,.1f}" if num(vaekst_capex) else "ikke oplyst") + ")")
    if num(ronic_ny) and num(wacc) and ronic_ny <= wacc:
        ronic = f"dNOPAT/RONIC med lav RONIC {ronic_ny:.1%} mod WACC {wacc:.1%}"
    else:
        ronic = "dNOPAT/RONIC"
    return mindre, ronic


def tre_vaerdier(metoder, bull_pv=None):
    """Beregner (forsigtig, central, optimistisk, grundlag) af brugbare metoder; None hvis ingen er brugbare."""
    poster = list(metoder)
    brugbare = [p for p in poster if p["status"] != "NOT_RELIABLE" and num(p["vaerdi"])]
    if not brugbare:
        return (None, None, None,
                "ingen af metoderne er brugbare: " +
                "; ".join(f"{p['navn']} ({p['status']}: {p.get('statusgrundlag') or 'grund ikke angivet'})"
                          for p in poster) +
                ". Der er derfor ingen vaerdi at saette - hverken forsigtig, central eller optimistisk")
    vaerdier = [p["vaerdi"] for p in brugbare]
    forsigtig, central = min(vaerdier), sum(vaerdier) / len(vaerdier)
    # Bull-PV er scenariets eget tal; kun de brugbare metoders vaerdier baerer 'optimistisk'.
    # 'bull_pv' bevares for kaldekompatibilitet og indgaar ikke.
    optimistisk = max(vaerdier)
    _laveste = ("den eneste brugbare metode" if len(brugbare) == 1
                else f"den laveste af de {len(brugbare)} brugbare metoder")
    _samme = "den samme" if len(brugbare) == 1 else "de samme"
    dele = [f"forsigtig = {_laveste}, central = gennemsnittet "
            f"af {_samme} uden vaegt, optimistisk = den højeste af de brugbare metoders vaerdier"]

    def _vis(p):
        return (f"{p['navn']} {fmt(p['vaerdi'])} ({p['status']}"
                + (f": {p['statusgrundlag']}" if p.get("statusgrundlag") else "")
                + (f"; {p['vaerdigrundlag']}" if p.get("vaerdigrundlag") else "") + ")")

    dele.append("brugbare: " + "; ".join(_vis(p) for p in brugbare))
    udeladte = [p for p in poster if p not in brugbare]
    if udeladte:
        dele.append("udeholdt: " + "; ".join(
            f"{p['navn']} ({p['status']}: {p.get('statusgrundlag') or 'grund ikke angivet'})"
            for p in udeladte))
    if len(brugbare) == 1:
        dele.append("kun én metode er brugbar, saa forsigtig = central = den")
    return forsigtig, central, optimistisk, ". ".join(dele)


def ttm(fy, ytd_cur, ytd_prior, ttm_direct):
    """TTM = seneste helår + aktuel YTD - sidste års YTD. Direkte TTM-input vinder, hvis givet.
    Poster uden YTD får helårstallet, som IKKE er en rullende 12-måneders periode og aldrig
    må ske i stilhed: skaf YTD-tallene eller erklær FY som proxy."""
    if ttm_direct:
        # Et direkte TTM-blok vinder, men skal være enig med de perioder, det skulle udledes af;
        # to sandheder om samme regnskabslinje kan motoren ikke vælge imellem.
        conflicts = []
        if fy and ytd_cur and ytd_prior:
            for k, v in ttm_direct.items():
                if k in IKKE_SUMMERBARE:
                    continue
                a, c, pr = fy.get(k), ytd_cur.get(k), ytd_prior.get(k)
                if all(num(x) for x in (a, c, pr, v)):
                    mech = a + c - pr
                    if abs(mech - v) > max(abs(v) * 0.01, 0.01):
                        conflicts.append((k, v, mech))
        return dict(ttm_direct), "direct", [], conflicts
    if not fy:
        return {}, "none", [], []
    out, fell_back = {}, []
    noegler = list(fy) + [k for k in (ytd_cur or {}) if k in IKKE_SUMMERBARE and k not in fy]
    for k in noegler:
        v = fy.get(k)
        c, p = (ytd_cur or {}).get(k), (ytd_prior or {}).get(k)
        if k in IKKE_SUMMERBARE:
            if num(c):
                out[k] = c
            elif num(v):
                out[k] = v
        elif not num(v):
            continue
        elif num(c) and num(p):
            out[k] = v + c - p
        else:
            out[k] = v
            fell_back.append(k)
    return out, ("computed" if not fell_back else "fy_proxy"), fell_back, []


NWC_BALANCE_FELTER = ("accounts_receivable", "inventory", "accounts_payable")


def kerne_bro(ni_rapporteret, ni_kerne, t_eff, andre_indtaegter, aktiveret_software, ppa_amort=0.0):
    """Efterprøver kerne-broen mellem rapporteret og justeret nettoresultat; returnerer (holder, afvigelse)."""
    if not (num(ni_rapporteret) and num(ni_kerne) and num(t_eff)):
        return None, None
    afvigelse = ((ni_rapporteret - ni_kerne)
                 - (1 - t_eff) * ((andre_indtaegter or 0.0) + (aktiveret_software or 0.0) - (ppa_amort or 0.0)))
    return abs(afvigelse) <= max(abs(ni_rapporteret) * 0.005, 0.5), afvigelse


def nwc_kredsloeb(B: dict, omsaetning, vareforbrug) -> dict:
    """Beregner DSO, DIO, DPO, CCC og NWC fra balancen; manglende tal giver None og vises i 'mangler'."""
    ar, inv, ap = B.get("accounts_receivable"), B.get("inventory"), B.get("accounts_payable")
    dso = safe_div(ar * 365, omsaetning) if (num(ar) and num(omsaetning) and omsaetning > 0) else None
    dio = safe_div(inv * 365, vareforbrug) if (num(inv) and num(vareforbrug) and vareforbrug > 0) else None
    dpo = safe_div(ap * 365, vareforbrug) if (num(ap) and num(vareforbrug) and vareforbrug > 0) else None
    return {
        "dso": dso, "dio": dio, "dpo": dpo,
        "ccc": (dso + dio - dpo) if (num(dso) and num(dio) and num(dpo)) else None,
        # Netto arbejdskapital kræver alle tre rækker; et tomt varelager er ikke et nul.
        "nwc": (ar + inv - ap) if (num(ar) and num(inv) and num(ap)) else None,
        "mangler": [f for f in NWC_BALANCE_FELTER if not num(B.get(f))],
    }


def scenarie_fremtidig_kurs(s: dict, eps, multipel):
    """Returnerer scenariets fremtidige kurs fra future_price eller eps × multipel."""
    if num(s.get("future_price")):
        return s.get("future_price")
    if not num(eps):
        return None
    return eps * multipel if num(multipel) else None


MULTIPEL_EKSTREM_GRAENSE = 1.0


def wacc_vaegtet(ke, kd, k_pref, t_shield, market_cap, gross_debt, net_debt, preferred, nci):
    """Beregner WACC vægtet med nettofinansieringskravet; ved nettokasse returneres Ke."""
    if net_debt <= 0 and gross_debt > 0:
        return ke
    total_cap = market_cap + gross_debt
    _s = min(1.0, max(net_debt, 0.0) / (1.0 * gross_debt)) if gross_debt > 0 else 1.0
    if _s >= 1.0:
        we = (market_cap + nci) / total_cap if total_cap else 1.0
        wd = (gross_debt - preferred - nci) / total_cap if total_cap else 0.0
        wp = preferred / total_cap if total_cap else 0.0
        return we * ke + wd * kd * (1 - t_shield) + wp * k_pref
    _tot = market_cap + _s * gross_debt
    return (((market_cap + _s * nci) * ke + _s * (gross_debt - preferred - nci) * kd * (1 - t_shield)
             + _s * preferred * k_pref) / _tot) if _tot else ke
