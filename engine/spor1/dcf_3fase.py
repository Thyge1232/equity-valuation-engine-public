"""Spor I: 3-fase DCF, vedligeholdelses-DCF og terminalværdi.
Input er model og NOPAT/FCFF; output er DCF-værdi, følsomhed og multipelbenchmark."""

from typing import NamedTuple

import copy
from engine.config import (
    CYKLUS_GAELD_NOPAT_LOFT, FASE1_AAR_BRED, FASE1_AAR_INGEN, FASE1_MOAT_SPREAD_BRED,
    FASE1_MOAT_SPREAD_SMAL, FASE_KONVERGENS_AAR, MODEL_STI_NOEGLE, NEGATIV_REGEL_BASE,
    NEGATIV_REGEL_BASE_LABEL, fase1_aar_for_moat_spread, g, num, safe_div, strengeste, taksonomi
)
from engine.helpers import (
    fundamental_flertrins_pe, reinvestering, vedligeholdelses_sti_maal, wacc_vaegtet
)



# Vilkaarene afgoeres i _h70_vilkaar(), som baade dcf_3fase og dual_valuation kalder.
# CYKLUS_GAELD_NOPAT_LOFT og FASE_KONVERGENS_AAR staar som POLICY-konstanter i config.py.


class Dcf3FaseResultat(NamedTuple):
    D: object
    dcf_growth_capex: object
    dcf_ok: object
    dcf_pv_share: object
    dcf_pv_share_norm: object
    fase1_aar_brugt: object
    fase1_aar_model: object
    fase1_kilde: object
    max_rating: object
    multipel_benchmark: object
    reinvestering_afkast: object
    reinvestering_kilde: object
    ronic_kilde: object
    ronic_spaend_tekst: object
    ronic_t: object
    sensitivity: object
    sensitivity_basis: object
    sensitivity_norm: object
    sensitivity_rf: object
    terminal_tal: object
    turnaround_pv_share: object
    turnaround_tv_share: object
    tv_share: object
    tv_share_norm: object


def _rt1_dcf_3fase(_base_navn, _fx, _fx_foer, _fx_rec, _orig_base_mult, beta, capex, dcf_base, dcf_label, erp, errors, gross_debt, k_pref, kd, ke, m, market_cap, max_rating, moat_spread, nci, net_debt, nopat, notes, own_median_kilde, own_median_mult, peer_median_for_anker, preferred, rf, roic, shares, t_shield, wacc, warnings, wd, we, wp, rd_adjusted=None, roic_tangible=None):
    D = m.get("dcf")
    dcf_pv_share, tv_share, sensitivity = None, None, None
    # Terminalens NOPAT/FCF og kilden til terminal-RONIC'en. Staar TOMT, naar terminalen
    # ikke blev regnet - et manglende svar maa ikke laeses som et svar.
    terminal_tal, ronic_t, ronic_kilde = {}, None, None
    dcf_pv_share_norm, dcf_growth_capex = None, None
    sensitivity_norm, sensitivity_basis = None, None
    tv_share_norm = None
    sensitivity_rf = None
    turnaround_pv_share, turnaround_tv_share = None, None
    reinvestering_afkast, reinvestering_kilde = None, None
    ronic_spaend_tekst = ""
    ronic_t = None
    dcf_ok = True
    if D:
        if not num(D.get("terminal_g")):
            errors.append("[DCF] 'terminal_g' mangler eller er ikke et tal.")
            dcf_ok = False
        for ph in ("phase1", "phase2"):
            yrs, gr = g(D, ph, "years"), g(D, ph, "growth")
            if not num(yrs) or yrs <= 0 or int(yrs) != yrs:
                errors.append(f"[DCF] '{ph}.years' mangler eller er ikke et positivt heltal.")
                dcf_ok = False
            if not num(gr):
                errors.append(f"[DCF] '{ph}.growth' mangler.")
                dcf_ok = False
    # Fase 1's LAENGDE saettes af motoren efter 'moat_spread'; kun 'years' aendres. Uden tal staar
    # modellens 'dcf.phase1.years' uaendret.
    fase1_aar_model, fase1_aar_brugt, fase1_kilde = None, None, None
    if D and dcf_ok:
        fase1_aar_model = D["phase1"]["years"]
        fase1_aar_brugt = fase1_aar_model
        if num(moat_spread):
            fase1_aar_brugt = fase1_aar_for_moat_spread(moat_spread)
            if moat_spread >= FASE1_MOAT_SPREAD_BRED:
                fase1_kilde = f"bred konkurrencefordel (moat_spread {moat_spread:+.2%} ≥ {FASE1_MOAT_SPREAD_BRED:.0%})"
            elif moat_spread >= FASE1_MOAT_SPREAD_SMAL:
                fase1_kilde = (f"glidende fase 1 (moat_spread {moat_spread:+.2%} i spændet "
                               f"{FASE1_MOAT_SPREAD_SMAL:.0%}-{FASE1_MOAT_SPREAD_BRED:.0%}-point: ret linje "
                               f"fra {FASE1_AAR_INGEN} år ved {FASE1_MOAT_SPREAD_SMAL:.0%}-point til "
                               f"{FASE1_AAR_BRED} år ved {FASE1_MOAT_SPREAD_BRED:.0%}-point, afrundet til hele år)")
            else:
                fase1_kilde = f"ingen dokumenteret konkurrencefordel (moat_spread {moat_spread:+.2%} < {FASE1_MOAT_SPREAD_SMAL:.0%})"
            if fase1_aar_brugt != fase1_aar_model:
                D = copy.deepcopy(D)
                D["phase1"] = dict(D["phase1"])
                D["phase1"]["years"] = fase1_aar_brugt
            taksonomi("information",
                      f"[DCF-fase1] ℹ️ Fase 1 sat til {fase1_aar_brugt} år efter {fase1_kilde}, "
                      f"mod modellens egne {fase1_aar_model} år.", errors, warnings, notes)


    # multipel_benchmark: de fire multipler side om side; analytikerens bruges, de tre andre er
    # benchmarks med deres grundlag. 'afvigelse' er analytikerens afstand til baandet.
    _D_fund = (m.get("dcf") or {})
    # Organisk afkast paa ny kapital = det bedste af ROIC og ROIC paa
    # materielle aktiver; VEEV's 'roic_tangible' er null, og saa staar ROIC alene.
    _ronic_org = [x for x in (roic, roic_tangible) if num(x) and x > 0]
    _ronic_org = max(_ronic_org) if _ronic_org else roic
    _fund_pe = fundamental_flertrins_pe(
        ke, _D_fund.get("terminal_g"), (_D_fund.get("phase1") or {}).get("growth"),
        (_D_fund.get("phase2") or {}).get("growth"),
        fase1_aar_brugt if num(fase1_aar_brugt) else (_D_fund.get("phase1") or {}).get("years"),
        (_D_fund.get("phase2") or {}).get("years"), nopat, shares, _ronic_org)
    if _fund_pe is None:
        _fund_grund = ("kan ikke regnes: ingen brugbar RONIC (returns.roic), ingen NOPAT/aktieantal/"
                       "vækststi eller Ke ≤ g_T - eller værdien i år 2 er ≤ 0, og et negativt P/E "
                       "skrives ikke som et tal")
    elif not (num(nopat) and num(shares)):
        _fund_grund = "regnet, men NOPAT/aktieantal kan ikke skrives med"
    else:
        _d_ph1 = (_D_fund.get("phase1") or {}).get("growth")
        _d_ph2 = (_D_fund.get("phase2") or {}).get("growth")
        _d_gt = _D_fund.get("terminal_g")
        _a1 = fase1_aar_brugt if num(fase1_aar_brugt) else (_D_fund.get("phase1") or {}).get("years")
        _fund_grund = (f"flertrins (RONIC_T = Ke): NOPAT/aktie {nopat:,.4f}/{shares:,.4f} ført frem "
                       f"med fase-1 {_d_ph1!r} i {_a1} år og fase-2 {_d_ph2!r} i 2 år; derefter de "
                       f"resterende fase-1-år og fase-2 i {(_D_fund.get('phase2') or {}).get('years')} "
                       f"år, så terminal med g_T {_d_gt!r}. Reinvesteringen hentes fra motorens egen "
                       f"reinvestering()")
    _b_egen = own_median_mult if num(own_median_mult) else None
    _b_branche = peer_median_for_anker if num(peer_median_for_anker) else None
    _bench_alle = [x for x in (_b_egen, _b_branche, _fund_pe) if num(x)]
    # Baandet er de tre gyldige ankre - den fundamentale flertrins-P/E er nu et
    # ligeværdigt anker, og medianen af dem er base-multiplen.
    _bench_baand = [x for x in (_fund_pe, _b_branche, _b_egen) if num(x) and x > 0]
    if num(_orig_base_mult) and _orig_base_mult > 0 and _bench_baand:
        _hi, _lo = max(_bench_baand), min(_bench_baand)
        _over = _orig_base_mult / _hi - 1
        _under = (_orig_base_mult / _lo - 1) if _lo > 0 else None
        _afv = (_over if _over > 0
                else (_under if (_under is not None and _under < 0) else 0.0))
    else:
        _afv, _hi, _lo = None, None, None
    multipel_benchmark = {
        "analytiker": _orig_base_mult, "analytiker_grundlag": (
            "modellens 'valuation.scenarios.base.exit_multiple'; den er altid erstattet af "
            "3-anker-medianen"),
        "egen_5aars_median": _b_egen, "egen_5aars_kilde": own_median_kilde or None,
        "branche_forward_pe": _b_branche,
        "branche_grundlag": ("Damodarans Forward PE for branchen - samme tal som modellens "
                             "'peer_median_multiple'") if _b_branche else None,
        "fundamental_flertrins_pe": _fund_pe, "fundamental_grund": _fund_grund,
        "benchmark_hoejeste": _hi, "benchmark_laveste": _lo,
        "afvigelse": _afv,
        "afvigelse_grundlag": ("analytikerens base-multipel mod [laveste; hoejeste] af de tre gyldige "
                               "ankre: egen 5-aars median, branche-P/E (forward) og den fundamentale "
                               "flertrins-P/E"),
        "benchmark_alle": _bench_alle,
        # De tre ankre udstilles for alle, ogsaa naar skoen_begrundelse siger 'gyldig';
        # reglen kan ikke undtages, saa baandet skal kunne maales paa hver model.
        "_bench_baand": _bench_baand,
    }

    def dcf_value(w, gt, start, afkast_ny_kapital=None, nopat_start=None,
                  ronic_terminal=None, terminal_ud=None, nul_vaekst=False, fade_afkast=None):
        """Nutidsvaerdi af pengestroemmen; med afkast OG NOPAT betales vaeksten: reinvestering_t =
        (NOPAT_t - NOPAT_t-1) / afkast. Terminalen: FCF_{T+1} = NOPAT_{T+1} x (1 - g_T/RONIC_T)."""
        betaler = (num(afkast_ny_kapital) and afkast_ny_kapital > 0
                   and num(nopat_start) and nopat_start > 0)
        fader = (not betaler and fade_afkast is not None
                 and (nul_vaekst or (num(fade_afkast) and fade_afkast > 0))
                 and num(nopat_start) and nopat_start > 0)
        f, n, pv_sum, yr = start, nopat_start, 0.0, 0
        for ph in ("phase1", "phase2"):
            # JSON skelner ikke mellem 3 og 3.0, og range() tager kun heltal; uden int() crasher motoren.
            for _ in range(int(D[ph]["years"])):
                yr += 1
                g = min(0.0, D[ph]["growth"]) if nul_vaekst else D[ph]["growth"]
                f *= (1 + g)
                if betaler:
                    fri = f - reinvestering(n, g, afkast_ny_kapital)
                elif fader:
                    _lam = min(1.0, yr / float(FASE_KONVERGENS_AAR))
                    _re = 0.0 if nul_vaekst else (reinvestering(n, g, fade_afkast) or 0.0)
                    fri = (1.0 - _lam) * f + _lam * (n * (1 + g) - _re)
                else:
                    fri = f
                if num(n) and n > 0:
                    n *= (1 + g)
                pv_sum += fri / (1 + w) ** yr
        if w <= gt:
            return pv_sum, None
        if num(n) and n > 0:
            # Terminalen betaler sin vaekst til RONIC_T, ogsaa paa vedligeholdelses-stien; uden et
            # saerskilt steady-state-skoen er RONIC_T = WACC, ikke historisk ROIC.
            ronic = ronic_terminal if (num(ronic_terminal) and ronic_terminal > 0) else w
            nopat_t1 = n * (1 + gt)
            fri_t = nopat_t1 * (1 - gt / ronic)
            if terminal_ud is not None:
                terminal_ud.update({"nopat_t1": nopat_t1, "fcf_t1": fri_t, "ronic": ronic})
        else:
            fri_t = f * (1 + gt)
        return pv_sum, (fri_t / (w - gt)) / (1 + w) ** yr

    if D and dcf_ok and dcf_base is not None:
        if D["terminal_g"] >= wacc:
            errors.append(f"[DCF] Terminalvækst {D['terminal_g']:.2%} ≥ WACC {wacc:.2%}: Gordon-modellen er udefineret.")
        # g <= Rf er et huskrav, men terminalvaekst over Rf er en vurdering, ikke en fejl - intet loft.
        # Terminal-RONIC bestemmes FOER negativ-grenen, saa vedligeholdelses-sporet faar samme terminal_* som grundstien.
        if D["terminal_g"] < wacc:
            # Terminal-RONIC er et SAERSKILT steady-state-skoen; standard RONIC_T = WACC. Over WACC kraever det
            # BEGGE felter, 'terminal_ronic' OG 'terminal_ronic_begrundelse'; ellers bruges WACC.
            _ronic_felt, _ronic_tekst = m.get("terminal_ronic"), m.get("terminal_ronic_begrundelse")
            _ronic_begrundet = isinstance(_ronic_tekst, str) and _ronic_tekst.strip() != ""
            if not num(_ronic_felt):
                ronic_t = None
                ronic_kilde = (f"WACC {wacc:.2%} (standard: intet 'terminal_ronic' angivet - i "
                               f"terminalen har konkurrencen udlignet merafkastet)")
                if _ronic_felt is not None:
                    warnings.append(
                        f"[DCF-terminal] 'terminal_ronic' er {_ronic_felt!r} og ikke et tal. "
                        f"Feltet kan derfor ikke bruges, og terminalen regnes med WACC "
                        f"{wacc:.2%} som RONIC.")
            elif _ronic_felt > 0 and (_ronic_felt <= wacc + 1e-12 or _ronic_begrundet):
                ronic_t = _ronic_felt
                ronic_kilde = (f"modellens 'terminal_ronic' {_ronic_felt:.2%}"
                               + (f" (begrundelse: {_ronic_tekst.strip()})" if _ronic_begrundet else
                                  " (under WACC - et lavere afkast er ikke et optimistisk skoen og "
                                  "kraever ingen begrundelse)"))
                if _ronic_begrundet:
                    notes.append(
                        f"[DCF-terminal] Terminal-RONIC = {_ronic_felt:.2%} fra modellens "
                        f"'terminal_ronic' ({_ronic_tekst.strip()}). Spænd over WACC: "
                        f"{_ronic_felt - wacc:+.2%} i evigheden.")
            else:
                ronic_t = None
                ronic_kilde = (f"WACC {wacc:.2%} (standard: 'terminal_ronic' "
                               f"{_ronic_felt:.2%} kunne ikke bruges)")
                if _ronic_felt > wacc + 1e-12:
                    warnings.append(
                        f"[DCF-terminal] Modellen angiver 'terminal_ronic' {_ronic_felt:.2%}, men "
                        f"ingen 'terminal_ronic_begrundelse'. Et spænd over WACC ({wacc:.2%}) er en "
                        f"påstand om en varig konkurrencefordel og kræver sin begrundelse; uden den "
                        f"bruges WACC, og merafkastet i evigheden er sat til nul. Skriv den varige "
                        f"fordel ind i 'terminal_ronic_begrundelse', hvis spændet skal stå.")
                else:
                    warnings.append(
                        f"[DCF-terminal] 'terminal_ronic' {_ronic_felt:.2%} er ikke et positivt "
                        f"afkast og kan ikke bruges. Terminalen regnes med WACC {wacc:.2%}.")
        if D["terminal_g"] < wacc:
            ronic_spaend_tekst = _ronic_spaend_tekst(ronic_t, wacc)
        if dcf_base <= 0:
            # Vedligeholdelses-stien er en diagnostisk sti; den bliver kun metodens tal, naar
            # alle seks vilkaar i _h70_vilkaar() er opfyldt (se den funktion nedenfor).
            _mcx = m.get("maintenance_capex")
            _h70_klar = False
            if D["terminal_g"] < wacc and num(nopat) and nopat > 0 and num(_mcx):
                _mcx = float(_mcx)
                if 0 < _mcx <= capex + 1e-6 and dcf_base + (capex - _mcx) > 0:
                    dcf_growth_capex = capex - _mcx
                    eff_roic_vedl = max([x for x in (roic, roic_tangible) if num(x) and x > 0], default=roic)
                    (dcf_pv_share_norm, tv_share_norm, sensitivity_norm,
                     reinvestering_afkast, reinvestering_kilde) = _vedligeholdelses_dcf(
                        dcf_value, m, rd_adjusted, eff_roic_vedl, wacc, D["terminal_g"],
                        dcf_base + dcf_growth_capex, nopat, net_debt, shares, ronic_t,
                        _fx_rec, _fx, _fx_foer, True, terminal_ud=terminal_tal)
                    _h70_klar = _h70_vilkaar(m, capex, dcf_base, moat_spread, nopat,
                                             dcf_pv_share_norm, net_debt,
                                             cyklus_maalt=_cyklus_maalt_fra_model(m, capex))
            if _h70_klar:
                warnings.append(
                    f"[DCF] Start-{dcf_label} er {dcf_base:,.1f} ≤ 0: en 3-fase DCF på en negativ "
                    "pengestrøm er ikke meningsfuld, og DCF'en springes over. Investeringscyklussen "
                    "er målt, NOPAT er positiv, ROIC er over WACC, og balancen bærer gælden, så "
                    "HOLD / SPECULATIVE-stemplet er fjernet på disse seks vilkår. Andre regler kan "
                    "stadig sætte rating-loftet. Vedligeholdelses-DCF'en "
                    f"{dcf_pv_share_norm:,.2f} pr. aktie er metodens tal.")
            else:
                _sti_besked = (" En modelleret 'turnaround_path' giver casen en efterprøvelig værdi, men "
                               "hæver ikke loftet: HOLD / SPECULATIVE er en institutionel regel, ikke et "
                               "resultat af beregningen."
                               if m.get("turnaround_path") is None else
                               " Værdien af den modellerede vending står nedenfor; loftet står uændret.")
                warnings.append(f"[DCF] Start-{dcf_label} er {dcf_base:,.1f} ≤ 0: en 3-fase DCF på en negativ pengestrøm er ikke "
                                "meningsfuld. DCF springes over, og rating-loftet er HOLD / SPECULATIVE. "
                                "'turnaround_justification' dokumenterer casen, men ophæver ikke loftet."
                                + _sti_besked)
                max_rating = strengeste(max_rating, "HOLD / SPECULATIVE")
            notes.append(f"[DCF-base] Reglen læser '{dcf_label}' ({_base_navn}); erklæret base for "
                         f"negativ-reglen er {NEGATIV_REGEL_BASE} ('{NEGATIV_REGEL_BASE_LABEL}').")
        elif D["terminal_g"] < wacc:
            if not (num(nopat) and nopat > 0):
                taksonomi(
                    "matematikfejl",
                    f"[DCF-terminal] Terminalen kan ikke betale for sin vækst: driftsresultatet "
                    f"efter skat (NOPAT) er {nopat}, og reinvesteringsraten g_T/RONIC_T kan derfor "
                    f"ikke regnes. Terminalstrømmen står på den gamle form "
                    f"pengestrøm x (1 + g_T), hvilket forudsætter et uendeligt afkast på ny "
                    f"kapital. Værdien er derfor ikke efterprøvet i terminalen.",
                    errors, warnings, notes)
            # GRUNDSTIEN: 5-aars konvergens mod NOPAT - reinvestering med fade.
            _fade_r = ((rd_adjusted or {}).get("roic_rd_adjusted")
                       if num((rd_adjusted or {}).get("roic_rd_adjusted")) else roic)
            _gs_nul = bool(num(_fade_r) and _fade_r <= 0)
            pv_ops, pv_tv = dcf_value(wacc, D["terminal_g"], dcf_base, nopat_start=nopat,
                                      ronic_terminal=ronic_t, terminal_ud=terminal_tal,
                                      nul_vaekst=_gs_nul, fade_afkast=_fade_r)
            if not _gs_nul and num(_fade_r) and _fade_r > 0 and num(nopat) and nopat > 0:
                _tud_0 = {}
                _po_0, _pt_0 = dcf_value(wacc, D["terminal_g"], dcf_base, nopat_start=nopat,
                                         ronic_terminal=ronic_t, terminal_ud=_tud_0,
                                         nul_vaekst=True, fade_afkast=_fade_r)
                if pv_tv is not None and _pt_0 is not None and (pv_ops + pv_tv) < (_po_0 + _pt_0):
                    pv_ops, pv_tv, _gs_nul = _po_0, _pt_0, True
                    terminal_tal.update(_tud_0)
            ev_dcf = pv_ops + pv_tv
            dcf_pv_share = (ev_dcf - net_debt) / shares
            if _fx_rec:
                _fx_foer["dcf_pv_share"] = dcf_pv_share
                dcf_pv_share = dcf_pv_share * _fx
            tv_share = safe_div(pv_tv, ev_dcf)
            mcx = m.get("maintenance_capex")
            if num(mcx):
                if mcx <= 0 or mcx > capex + 1e-6:
                    errors.append(f"[DCF] 'maintenance_capex' {mcx:,.1f} skal ligge mellem 0 og aarets faktiske capex "
                                  f"{capex:,.1f}. Vedligeholdelses-capex er en delmaengde af capex, ikke et frit skoen.")
                else:
                    dcf_growth_capex = capex - mcx
                    if not (num(nopat) and nopat > 0):
                        errors.append(
                            f"[Reinvestering] Vækst-capex på {dcf_growth_capex:,.1f} lægges tilbage "
                            f"i pengestrømmen, men driftsresultatet efter skat er {nopat:,.1f}. "
                            f"Reinvesteringen er indtjeningens vækst divideret med afkastet på ny "
                            f"kapital, og med et NOPAT, der ikke er positivt, kan den ikke regnes. "
                            f"Uden afgiften ville selskabet få væksten foræret.")
                    else:
                        eff_roic_vedl = max([x for x in (roic, roic_tangible) if num(x) and x > 0], default=roic)
                        (dcf_pv_share_norm, tv_share_norm, sensitivity_norm,
                         reinvestering_afkast, reinvestering_kilde) = _vedligeholdelses_dcf(
                            dcf_value, m, rd_adjusted, eff_roic_vedl, wacc, D["terminal_g"],
                            dcf_base + dcf_growth_capex, nopat, net_debt, shares, ronic_t,
                            _fx_rec, _fx, _fx_foer, True)
            sensitivity = []
            for dw in (-0.01, 0.0, 0.01):
                row = []
                for dg in (-0.01, 0.0, 0.01):
                    po, pt = dcf_value(wacc + dw, D["terminal_g"] + dg, dcf_base, nopat_start=nopat,
                                       ronic_terminal=ronic_t, nul_vaekst=_gs_nul, fade_afkast=_fade_r)
                    row.append(round((po + pt - net_debt) / shares * (_fx if _fx_rec else 1.0), 2)
                               if pt is not None else None)
                sensitivity.append({"wacc": round(wacc + dw, 4), "values_by_g": row})
            # Hvilken pengestroem tabellen staar paa; uden den kan tabellen ikke knyttes til vaerdien ovenover.
            sensitivity_basis = "faktisk capex"
            # Rf-foelsomhed: Ke og WACC regnes om gennem de samme vaegte og t_shield som WACC-udregningen.
            sensitivity_rf = []
            for drf in (-0.01, 0.0, 0.01):
                rf_dw = rf + drf
                # Samme Ke-formel som hovedberegningen; ellers maaler tabellen en anden motor.
                ke_dw = rf_dw + beta * erp
                wacc_dw = wacc_vaegtet(ke_dw, kd, k_pref, t_shield, market_cap, gross_debt, net_debt, preferred, nci)
                if D["terminal_g"] < wacc_dw:
                    po_r, pt_r = dcf_value(wacc_dw, D["terminal_g"], dcf_base, nopat_start=nopat,
                                           ronic_terminal=ronic_t, nul_vaekst=_gs_nul, fade_afkast=_fade_r)
                    v = (round((po_r + pt_r - net_debt) / shares * (_fx if _fx_rec else 1.0), 2)
                         if pt_r is not None else None)
                else:
                    v = None
                sensitivity_rf.append({"rf": round(rf_dw, 4), "ke": round(ke_dw, 4),
                                       "wacc": round(wacc_dw, 4), "value": v})
    return Dcf3FaseResultat(
        D=D,
        dcf_growth_capex=dcf_growth_capex,
        dcf_ok=dcf_ok,
        dcf_pv_share=dcf_pv_share,
        dcf_pv_share_norm=dcf_pv_share_norm,
        fase1_aar_brugt=fase1_aar_brugt,
        fase1_aar_model=fase1_aar_model,
        fase1_kilde=fase1_kilde,
        max_rating=max_rating,
        multipel_benchmark=multipel_benchmark,
        reinvestering_afkast=reinvestering_afkast,
        reinvestering_kilde=reinvestering_kilde,
        ronic_kilde=ronic_kilde,
        ronic_spaend_tekst=ronic_spaend_tekst,
        ronic_t=ronic_t,
        sensitivity=sensitivity,
        sensitivity_basis=sensitivity_basis,
        sensitivity_norm=sensitivity_norm,
        sensitivity_rf=sensitivity_rf,
        terminal_tal=terminal_tal,
        turnaround_pv_share=turnaround_pv_share,
        turnaround_tv_share=turnaround_tv_share,
        tv_share=tv_share,
        tv_share_norm=tv_share_norm,
    )


def _cyklus_maalt_fra_model(m, capex):
    """Maaler investeringscyklus fra regnskabshistorik med TTM/FY-YTD-omsaetning."""
    _ttm_rev = g(m, "ttm", "revenue")
    if not num(_ttm_rev):
        _fy_r, _yc_r, _yp_r = g(m, "fy", "revenue"), g(m, "ytd_current", "revenue"), g(m, "ytd_prior", "revenue")
        _ttm_rev = (_fy_r + _yc_r - _yp_r) if (num(_fy_r) and num(_yc_r) and num(_yp_r)) else _fy_r
    return vedligeholdelses_sti_maal(
        m.get(MODEL_STI_NOEGLE), ttm_omsaetning=_ttm_rev, ttm_capex=capex, ticker=m.get("ticker"))[0]


def _vedligeholdelses_dcf(dcf_value, m, rd_adjusted, roic, wacc, terminal_g, start, nopat,
                          net_debt, shares, ronic_t, fx_rec, fx, fx_foer, ronic_i_foelsomhed=True,
                          terminal_ud=None):
    """Vedligeholdelses-DCF'en: vaerdi, terminalandel, foelsomhedstabel og afkastets kilde."""
    r_ny = m.get("incremental_roic")
    if num(r_ny):
        r_ny_kilde = "angivet afkast paa ny kapital"
    elif num((rd_adjusted or {}).get("roic_rd_adjusted")):
        r_ny = rd_adjusted["roic_rd_adjusted"]
        r_ny_kilde = ("R&D-justeret ROIC (historisk proxy, intet "
                      "'incremental_roic' angivet)")
    else:
        r_ny, r_ny_kilde = roic, "historisk ROIC (intet 'incremental_roic' angivet)"
    # Afkast <= 0 giver nulvaekst; ved r_ny > 0 tages max(pv, pv_nulvaekst) atomisk.
    nulvaekst = bool(num(r_ny) and r_ny <= 0)
    tud_v = {} if terminal_ud is not None else None
    po_n, pt_n = dcf_value(wacc, terminal_g, start, afkast_ny_kapital=r_ny, nopat_start=nopat,
                           ronic_terminal=ronic_t, terminal_ud=tud_v, nul_vaekst=nulvaekst)
    if not nulvaekst and num(r_ny) and r_ny > 0:
        tud_0 = {} if terminal_ud is not None else None
        po_0, pt_0 = dcf_value(wacc, terminal_g, start, afkast_ny_kapital=r_ny, nopat_start=nopat,
                               ronic_terminal=ronic_t, terminal_ud=tud_0, nul_vaekst=True)
        if pt_n is not None and pt_0 is not None and (po_n + pt_n) < (po_0 + pt_0):
            po_n, pt_n, nulvaekst, tud_v = po_0, pt_0, True, tud_0
            r_ny_kilde += " (nulvaekst-gulv)"
    if terminal_ud is not None and tud_v is not None:
        terminal_ud.update(tud_v)
    pv_share = (po_n + pt_n - net_debt) / shares
    tv_share = safe_div(pt_n, po_n + pt_n) if num(pt_n) else None
    if fx_rec and num(pv_share):
        fx_foer["dcf_pv_share_norm"] = pv_share
        pv_share = pv_share * fx
    sensitivity = []
    for dw in (-0.01, 0.0, 0.01):
        row = []
        for dg in (-0.01, 0.0, 0.01):
            po_v, pt_v = dcf_value(wacc + dw, terminal_g + dg, start,
                                   afkast_ny_kapital=r_ny, nopat_start=nopat,
                                   ronic_terminal=ronic_t if ronic_i_foelsomhed else None,
                                   nul_vaekst=nulvaekst)
            row.append(round((po_v + pt_v - net_debt) / shares * (fx if fx_rec else 1.0), 2)
                       if pt_v is not None else None)
        sensitivity.append({"wacc": round(wacc + dw, 4), "values_by_g": row})
    return pv_share, tv_share, sensitivity, r_ny, r_ny_kilde


def _ronic_spaend_tekst(ronic_t, wacc):
    _ronic_t_tekst = ronic_t if (num(ronic_t) and ronic_t > 0) else wacc
    _ronic_sp = _ronic_t_tekst - wacc
    if _ronic_sp > 1e-12:
        return (
            f" Værdikabelse i terminalen: RONIC {_ronic_t_tekst:.2%} mod WACC "
            f"{wacc:.2%}, altså et spænd på {_ronic_sp:+.2%} - væksten skaber værdi, "
            f"fordi den varige investering kaster mere af sig end kapitalens pris.")
    if _ronic_sp < -1e-12:
        return (
            f" Værdikabelse i terminalen: RONIC {_ronic_t_tekst:.2%} mod WACC "
            f"{wacc:.2%}, altså et spænd på {_ronic_sp:+.2%} - væksten koster værdi, "
            f"fordi den varige investering kaster mindre af sig end kapitalens pris.")
    return (
        f" Værdikabelse i terminalen: RONIC {_ronic_t_tekst:.2%} mod WACC "
        f"{wacc:.2%}, altså et spænd på {_ronic_sp:+.2%} - væksten hverken skaber "
        f"eller koster værdi. Standard-RONIC_T er WACC, så spændet er 0, medmindre "
        f"modellen har erklæret et andet 'terminal_ronic' med sin begrundelse.")


def _h70_vilkaar(m, capex, dcf_base, moat_spread, nopat, dcf_pv_share_norm, net_debt,
                 cyklus_maalt=None):
    """Seks faelles vilkaar for maalt cyklus-DCF og vedligeholdelses-DCF."""
    return (m.get("investment_cycle_flag") is True
            and bool(cyklus_maalt)
            and num(nopat) and nopat > 0
            and num(moat_spread) and moat_spread > 0
            and num(dcf_pv_share_norm) and dcf_pv_share_norm > 0
            and num(net_debt) and net_debt <= CYKLUS_GAELD_NOPAT_LOFT * nopat)
