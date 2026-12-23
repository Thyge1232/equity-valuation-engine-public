"""Spor I: dual-valuation, metodevalg og vedligeholdelses-DCF.
Input er DCF- og scenarietal; output er metodevalg, dual-state og bindende værdi."""

from typing import NamedTuple

from engine.config import (
    DUAL_GAB_ADVARSEL, DUAL_GAB_GRAENSE, MODEL_STI_NOEGLE, POLICY, num, safe_div, strengeste,
    taksonomi
)
from engine.gates import dcf_bindende_vaerdi
from engine.helpers import (
    VEDLIGEHOLD_CAPEX_OVER_MEDIAN, bear_alarm_to_ben, dcf_metodestatus, dcf_sti_aarsag,
    dual_bro_kontrol, dual_gab_naevner, dual_gab_zone, primaer_metode, scenarie_metodestatus,
    vedligeholdelses_sti_grundlag, vedligeholdelses_sti_maal
)
from engine.spor1.dcf_3fase import _h70_vilkaar


class DualValuationResultat(NamedTuple):
    bear_alarm: object
    dcf_metodegrundlag: object
    dcf_metodevaerdi: object
    dcf_status: object
    dcf_statusgrund: object
    pm: object
    scen_status: object
    scen_statusgrund: object
    scenarie_effektiv: object
    zone_afstand: object
    dual_valuation_state: object
    fair_pv_effective: object
    max_rating: object
    mos: object
    sensitivity: object
    sensitivity_basis: object
    dcf_bindende_sti: object


def _rt1_dual_valuation(D, T, _median_aar, capex, dcf_base, dcf_growth_capex, dcf_pv_share, dcf_pv_share_norm, errors, fair_pv, is_buy, m, max_rating, moat_spread, mos, nopat, notes, own_median_mult, price, reinvestering_afkast, reinvestering_kilde, ronic_spaend_tekst, scen, sensitivity, sensitivity_basis, sensitivity_norm, terminal_tal, turnaround_pv_share, wacc, warnings, net_debt=None):
    _cyklus_maal = vedligeholdelses_sti_maal(
        m.get(MODEL_STI_NOEGLE), ttm_omsaetning=T.get("revenue"), ttm_capex=capex,
        ticker=m.get("ticker"))
    _cyklus_maalt = _cyklus_maal[0]
    _cyklus_grundlag = vedligeholdelses_sti_grundlag(_cyklus_maal)
    _cyklus_godkendt = bool(_h70_vilkaar(
        m, capex, dcf_base, moat_spread, nopat, dcf_pv_share_norm, net_debt,
        cyklus_maalt=_cyklus_maalt))
    # Status pr. metode FOER dual-blokken; zone-reglen maa kun fyre, naar BEGGE metoder er brugbare.
    _dcf_metodevaerdi = dcf_bindende_vaerdi(dcf_pv_share, dcf_pv_share_norm if _cyklus_godkendt else None)
    if _dcf_metodevaerdi is None:
        _dcf_metodegrundlag = "DCF pr. aktie findes ikke for denne model"
    elif _cyklus_godkendt:
        _dcf_metodegrundlag = (f"vedligeholdelses-DCF på målt investeringscyklus "
                               f"{dcf_pv_share_norm:.2f} pr. aktie")
    elif _cyklus_maalt and not _cyklus_godkendt:
        _dcf_metodegrundlag = (f"DCF pr. aktie {dcf_pv_share:.2f} (vedligeholdelses-stien afvist "
                               "under de seks vilkaar)")
    else:
        _dcf_metodegrundlag = (f"DCF pr. aktie {dcf_pv_share:.2f} (ingen maalt investeringscyklus: "
                               f"{_cyklus_grundlag.strip()})")
    # Startaaret maales FOER terminalaaret; paa en godkendt cyklus er startpengestroemmen
    # den cyklus-normaliserede FCFF, ikke den raa dcf_base.
    _start_fcf = (dcf_base + dcf_growth_capex) if (_cyklus_godkendt and num(dcf_growth_capex)) else dcf_base
    if num(_start_fcf) and num(nopat) and nopat > 0:
        _fcf_over_nopat, _fcf_hvor = _start_fcf / nopat, "i startaaret"
    elif num(terminal_tal.get("nopat_t1")) and terminal_tal["nopat_t1"] > 0 and num(terminal_tal.get("fcf_t1")):
        _fcf_over_nopat, _fcf_hvor = terminal_tal["fcf_t1"] / terminal_tal["nopat_t1"], "i terminalaaret"
    else:
        _fcf_over_nopat, _fcf_hvor = None, None
    _inv_cyklus_dual = bool(m.get("investment_cycle_flag"))
    _maint_dual = m.get("maintenance_capex")
    _dcf_status, _dcf_statusgrund = dcf_metodestatus(
        dcf_findes=D is not None, dcf_vaerdi=_dcf_metodevaerdi, start_fcff=dcf_base,
        turnaround=turnaround_pv_share is not None,
        fcf_over_nopat=_fcf_over_nopat, fcf_hvor=_fcf_hvor,
        investeringscyklus_uden_sti=_inv_cyklus_dual and not num(_maint_dual))
    # Samme seks vilkaar som i dcf_3fase; status er VALID_WITH_WARNING, aldrig VALID.
    _h70_klar = (_h70_vilkaar(m, capex, dcf_base, moat_spread, nopat, dcf_pv_share_norm,
                              net_debt, cyklus_maalt=_cyklus_maalt)
                 if num(dcf_base) and dcf_base <= 0 else False)
    if _h70_klar and num(dcf_pv_share_norm) and dcf_pv_share_norm > 0:
        _dcf_metodevaerdi = dcf_pv_share_norm
        _dcf_metodegrundlag = (f"vedligeholdelses-DCF {dcf_pv_share_norm:.2f} pr. aktie "
                               "(løst på de seks vilkår)")
        _dcf_status = "VALID_WITH_WARNING"
        _dcf_statusgrund = ("start-FCFF er negativ, men investeringscyklussen er maalt, NOPAT > 0, "
                            "ROIC > WACC og balancen baerer: vedligeholdelses-DCF'en er metodens tal")
    # [TV-dominans] maales paa den sti, der baerer metodens tal (norm eller raa).
    dcf_bindende_sti = "norm" if (_h70_klar or _cyklus_godkendt) else "raa"
    # Alarmen maales ÉN gang og baeres til baade scenariestatus og [Politik]-advarslen, saa de ikke kan svare hver sin vej.
    _bear_alarm = bear_alarm_to_ben(scen.get("bear", {}).get("exit_multiple"),
                                     scen.get("base", {}).get("exit_multiple"), own_median_mult,
                                     _median_aar)
    _scen_status, _scen_statusgrund = scenarie_metodestatus(
        (scen.get("base") or {}).get("eps"), _bear_alarm)

    # Under 10 % er metoderne konsistente; derover er et uforklaret gab en NOTE, ikke et loft.
    # Den bindende vaerdi er primaer_metode's tal.
    _pm_maalt_grundlag = (_cyklus_grundlag if _cyklus_godkendt
                          else " vedligeholdelses-stien afvist under de seks vilkår."
                          if _cyklus_maalt else _cyklus_grundlag)
    _pm = primaer_metode(
        track="I", dcf_status=_dcf_status, dcf_statusgrund=_dcf_statusgrund,
        investeringscyklus=bool(m.get("investment_cycle_flag")),
        har_vedligeholdelses_sti=bool(num(dcf_pv_share_norm)),
        investeringscyklus_maalt=_cyklus_godkendt, maalt_grundlag=_pm_maalt_grundlag,
        scen_status=_scen_status, scen_statusgrund=_scen_statusgrund,
        dcf_vaerdi=_dcf_metodevaerdi, vedligehold_vaerdi=dcf_pv_share_norm,
        scen_vaerdi=fair_pv, dcf_metodegrundlag=_dcf_metodegrundlag)
    _pm["vedligeholdelses_fravalg"] = _vedligeholdelses_fravalg(
        _cyklus_maal, _cyklus_godkendt, dcf_pv_share, dcf_pv_share_norm)
    # Den BINDENDE vaerdi er den primaere metodes tal og laeses FOER dual-blokken.
    if (num(dcf_pv_share_norm) and num(dcf_pv_share)
            and dcf_pv_share_norm < dcf_pv_share and not _cyklus_godkendt):
        _mindre, _ronic = dcf_sti_aarsag(dcf_growth_capex, reinvestering_afkast, wacc)
        warnings.append(
            f"{POLICY} [DCF-sti] Vedligeholdelses-DCF'en giver "
            f"{dcf_pv_share_norm:.2f} pr. aktie mod den almindelige DCF's "
            f"{dcf_pv_share:.2f} - altsaa en LAVERE vaerdi. {_mindre}; her baerer stiens "
            f"reinvesteringsafgift ({_ronic}) tallet og ikke capex. Stien vaelges ikke, fordi "
            f"{_pm['vedligeholdelses_fravalg']}; at den er lavere, er ikke grunden.")
    _pm_vaerdi = _pm["vaerdi"] if num(_pm["vaerdi"]) else fair_pv
    # Naar vedligeholdelses-stien er primaer, baerer DCF-metodens tal 100 % pvn.
    if _pm["metode"] == "vedligeholdelses_dcf" and num(_dcf_metodevaerdi):
        _pm_vaerdi = _dcf_metodevaerdi
    # Scenariemetodens EGET tal; de tre vaerdier bruger det og ikke 'fair_pv_effective', ellers taelles metoden to gange.
    _scenarie_effektiv = fair_pv
    fair_pv_effective = _pm_vaerdi
    if dcf_bindende_sti == "norm" and num(dcf_pv_share_norm) and sensitivity_norm:
        sensitivity = sensitivity_norm
        sensitivity_basis = "vedligeholdelses-capex"
    # Sikkerhedsmargenen hoerer til den BINDENDE vaerdi; 'margin_of_safety' er margenen
    # paa fair_pv_effective.
    if num(_pm_vaerdi) and _pm_vaerdi > 0:
        mos = safe_div(_pm_vaerdi - price, _pm_vaerdi)
    # Fair PV <= 0 baerer ingen margen; loft HOLD / SPECULATIVE, og mos nulstilles.
    if num(fair_pv_effective) and fair_pv_effective <= 0:
        errors.append(f"Fair PV {fair_pv_effective:.2f} ≤ 0: værdiansættelsen er ikke meningsfuld.")
        max_rating = strengeste(max_rating, "HOLD / SPECULATIVE")
        mos = None
    _zone_dcf = (_dcf_metodevaerdi if ((_pm["metode"] == "vedligeholdelses_dcf" or _h70_klar)
                 and num(_dcf_metodevaerdi)) else dcf_pv_share)
    dual_valuation_state = "ikke_testet" if _zone_dcf is None else "ok"
    # Over DUAL_GAB_GRAENSE viser maskinblokken margenen paa BEGGE metoder; tallet dannes her, saa to
    # parallelle gab ikke kan skride fra hinanden.
    _zone_afstand = None
    _begge_brugbare = (_dcf_status != "NOT_RELIABLE" and _scen_status != "NOT_RELIABLE")
    if _zone_dcf is not None and fair_pv > 0 and not _begge_brugbare:
        _afvist = "DCF" if _dcf_status == "NOT_RELIABLE" else "scenarieværdien"
        _grund = (_dcf_statusgrund if _dcf_status == "NOT_RELIABLE" else _scen_statusgrund) or "grund ikke angivet"
        dual_valuation_state = "ikke_testet"
        taksonomi("information",
                  f"{POLICY} [Dual-valuation] Multipel-PV {fair_pv:.2f} mod DCF-PV {_zone_dcf:.2f} maales "
                  f"IKKE: {_afvist} er NOT_RELIABLE ({_grund}). Der er derfor ingen zone og intet krav om en "
                  "bro - tilstanden staar 'ikke_testet', fordi grundlaget er afvist, og ikke fordi gabet er "
                  "konsistent.", errors, warnings, notes)
    elif _zone_dcf is not None and fair_pv > 0 and dual_gab_naevner(fair_pv, _zone_dcf) is None:
        dual_valuation_state = "ikke_testet"
        taksonomi("information",
                  f"{POLICY} [Dual-valuation] Multipel-PV {fair_pv:.2f} mod DCF-PV {_zone_dcf:.2f} "
                  f"maales IKKE: den neutrale naevner (V1+V2)/2 = {(fair_pv + _zone_dcf) / 2:.2f} er "
                  "ikke et positivt tal, og et gab maalt i forhold til den er ikke et gab. Der er derfor "
                  "ingen zone og intet krav om en bro - tilstanden staar 'ikke_testet', fordi forholdet "
                  "ikke kan regnes.", errors, warnings, notes)
    elif _zone_dcf is not None and fair_pv > 0:
        # Naevneren er NEUTRAL, (V1+V2)/2, og laeser ikke _pm_vaerdi; taeleren er multiplen mod motorens gaeldende DCF.
        _zone_ref = dual_gab_naevner(fair_pv, _zone_dcf)
        forskel = fair_pv - _zone_dcf
        diff = abs(forskel) / _zone_ref
        _zone_afstand = diff
        gab_zone = dual_gab_zone(diff)
        # Reglen maales kun ved aktiv vedligeholdelsessti eller erklæret 'incremental_roic';
        # en inaktiv maintenance_capex uden maalt cyklus (NOW) loefter ikke ratingen.
        _l5_aktiv = bool(_cyklus_godkendt or _h70_klar or num(m.get("incremental_roic")))
        _reinvestering_advarsel, _reinvestering_loft = _reinvestering_l5(
            D, m, dcf_pv_share, dcf_pv_share_norm, dcf_growth_capex, _l5_aktiv,
            reinvestering_afkast, reinvestering_kilde, ronic_spaend_tekst)
        _bro_ok, _bro_sum, _bro_tekst = dual_bro_kontrol(m.get("dual_bro"), forskel)
        _moat_kontekst = (f" Moat-spændet (ROIC−WACC) er {moat_spread:+.2%}; det er kontekst og "
                          "indgaar ikke i afgørelsen."
                          if num(moat_spread) else "")
        if gab_zone == "over" and forskel < 0:
            dual_valuation_state = "under_rammen"
            taksonomi("information",
                      f"[Dual-valuation] Multipel-PV (scenarieværdi) {fair_pv:.2f} mod motorens "
                      f"gældende DCF {_zone_dcf:.2f}: uenigheden er {diff:.1%} af den neutrale "
                      f"nævner (V1+V2)/2 = {_zone_ref:.2f}, altsaa over {DUAL_GAB_GRAENSE:.0%}. "
                      f"RETNINGEN er den omvendte: det er MULTIPLEN (scenarieværdien {fair_pv:.2f}), "
                      f"der ligger UNDER DCF'en ({_zone_dcf:.2f}), og ikke DCF'en under multiplen. "
                      "Der er derfor intet krav om en bro og intet stop: et lavere skoen over "
                      "multipelværdien er den forsigtige side af uenigheden, ikke en "
                      "multiplekspansion, og det kan ikke afvises med et manglende tal. Den bindende "
                      f"værdi fastholdes på den primaere metodes tal {fair_pv_effective:.2f} - det er "
                      f"multiplen {fair_pv:.2f}, der er den konservative her - og Fair PV staar "
                      f"uændret på {fair_pv_effective:.2f}." + _moat_kontekst, errors, warnings, notes)
        elif gab_zone == "over":
            msg = (f"[Dual-valuation] Multipel-PV (scenarieværdi) {fair_pv:.2f} mod motorens "
                   f"gældende DCF {_zone_dcf:.2f}: uenigheden er {diff:.1%} af den neutrale "
                   f"nævner (V1+V2)/2 = {_zone_ref:.2f}, altsaa over {DUAL_GAB_GRAENSE:.0%}.")
            reason = str(m.get("dual_valuation_override_reason") or "").strip()
            if _bro_ok:
                dual_valuation_state = "bro"
                warnings.append(msg + f" {_bro_tekst} Fair PV fastholdes på {fair_pv:.2f}."
                                  + _moat_kontekst)
            else:
                # Uden bro er gabet uforklaret; fair value roeres ikke.
                dual_valuation_state = "uforklaret"
                if _bro_sum is not None:
                    _bro_tekst = (f"Broen findes, men holder ikke: {_bro_tekst}")
                # Gabet er INFORMATION, ikke et loft - ogsaa over 25 %; fair value roeres ikke, og dommen er GODKENDT.
                taksonomi(
                    "information",
                    msg + f" {_bro_tekst.rstrip('.')}. Rekalibrér, eller giv en 'dual_bro' hvis poster "
                    "rammer forskellen." + _moat_kontekst,
                    errors, warnings, notes)
                if m.get("investment_cycle_flag") and reason:
                    if dcf_pv_share_norm is None:
                        dual_valuation_state = "ukvantificeret"
                        errors.append(msg + " 'investment_cycle_flag' kræver 'maintenance_capex': den del af årets capex, der holder "
                                            "driften kørende uden vækst. Uden et tal er investeringscyklussen en påstand, ikke en "
                                            "model, og motoren kan ikke afgøre, om den lave DCF er midlertidig eller retvisende.")
        elif gab_zone == "bro_kraevet":
            # 10-25 %-zonen kraever en BRO; et uforklaret gab baerer intet loft - beskeden er en NOTE.
            msg = (f"[Dual-valuation] Multipel-PV (scenarieværdi) {fair_pv:.2f} mod motorens "
                   f"gældende DCF {_zone_dcf:.2f}: uenigheden er {diff:.1%} af den neutrale "
                   f"nævner (V1+V2)/2 = {_zone_ref:.2f} og ligger i "
                   f"{DUAL_GAB_ADVARSEL:.0%}-{DUAL_GAB_GRAENSE:.0%}-zonen.")
            if forskel < 0:
                dual_valuation_state = "under_rammen"
                taksonomi("information",
                          f"[Dual-valuation] Multipel-PV (scenarieværdi) {fair_pv:.2f} mod motorens "
                          f"gældende DCF {_zone_dcf:.2f}: uenigheden er {diff:.1%} af den neutrale "
                          f"nævner (V1+V2)/2 = {_zone_ref:.2f} og ligger i "
                          f"{DUAL_GAB_ADVARSEL:.0%}-{DUAL_GAB_GRAENSE:.0%}-zonen. RETNINGEN er den "
                          f"omvendte: det er MULTIPLEN (scenarieværdien {fair_pv:.2f}), der ligger "
                          f"UNDER DCF'en ({_zone_dcf:.2f}), og ikke DCF'en under multiplen. "
                          "Samme regel som over 25 % - der er derfor intet krav om en bro og "
                          "intet loft: et lavere skoen over multipelværdien er den forsigtige side "
                          f"af uenigheden, og den bindende vaerdi fastholdes paa {fair_pv_effective:.2f}."
                          + _moat_kontekst, errors, warnings, notes)
            elif _bro_ok:
                dual_valuation_state = "bro"
                warnings.append(msg + f" {_bro_tekst} Fair PV fastholdes på {fair_pv:.2f}."
                                  + _moat_kontekst)
            else:
                _retning = ("Et højere skøn over multipelværdien (EPS eller exit-multipel op)"
                            if fair_pv > _zone_dcf else
                            "Et lavere skøn over multipelværdien (EPS eller exit-multipel ned)")
                dual_valuation_state = "uforklaret"
                notes.append(
                    f"{POLICY} " + msg + f" Zonen kræver en bro: {_bro_tekst} Uden en bro der rammer "
                    f"forskellen er gabet uforklaret - ikke et stop, for gabet er under "
                    f"{DUAL_GAB_GRAENSE:.0%}. {_retning} flytter gabet op over "
                    f"{DUAL_GAB_GRAENSE:.0%}, hvor gabet også er uforklaret, til en bro forklarer det; "
                    f"et udsving den anden vej "
                    f"lukker gabet." + _moat_kontekst)
        # [Reinvestering]-advarslen skrives HER, efter zonens, og kun i 'over'-zonen (fair_pv > _zone_dcf); loft HOLD ved rate >= 1,0.
        if gab_zone == "over" and forskel > 0 and _reinvestering_advarsel:
            warnings.append(_reinvestering_advarsel)
            if _reinvestering_loft:
                max_rating = strengeste(max_rating, "HOLD")
    return DualValuationResultat(
        bear_alarm=_bear_alarm,
        dcf_metodegrundlag=_dcf_metodegrundlag,
        dcf_metodevaerdi=_dcf_metodevaerdi,
        dcf_status=_dcf_status,
        dcf_statusgrund=_dcf_statusgrund,
        pm=_pm,
        scen_status=_scen_status,
        scen_statusgrund=_scen_statusgrund,
        scenarie_effektiv=_scenarie_effektiv,
        zone_afstand=_zone_afstand,
        dual_valuation_state=dual_valuation_state,
        fair_pv_effective=fair_pv_effective,
        max_rating=max_rating,
        mos=mos,
        sensitivity=sensitivity,
        sensitivity_basis=sensitivity_basis,
        dcf_bindende_sti=dcf_bindende_sti,
    )


def _reinvestering_l5(D, m, dcf_pv_share, dcf_pv_share_norm, dcf_growth_capex, _l5_aktiv,
                      reinvestering_afkast, reinvestering_kilde, ronic_spaend_tekst):
    """Reinvesteringsreglen: teksten og loftet for reinvesteringsraten; skriver intet selv."""
    _reinvestering_advarsel, _reinvestering_loft = None, None
    # 'eller' - hvert afkastfelt taeller alene, naar det er et tal.
    # Rammen (pv_norm) maa findes, ellers kan advarslen ikke siges, og reglen tier.
    if (_l5_aktiv and num(dcf_pv_share_norm) and ((num(reinvestering_afkast) and reinvestering_afkast <= 0)
            or (num(m.get("incremental_roic")) and m["incremental_roic"] <= 0))):
        _ramme_ende = "top" if (not num(dcf_pv_share) or dcf_pv_share_norm >= dcf_pv_share) else "bund"
        _sti_tekst = _reinvestering_sti_tekst(reinvestering_afkast, D["terminal_g"])
        _reinvestering_advarsel = (
            f"{POLICY} [Reinvestering] Rammens {_ramme_ende} {dcf_pv_share_norm:.2f} lægger "
            f"{dcf_growth_capex:,.1f} vækst-capex tilbage i pengestrømmen, men afkastet på ny "
            f"kapital er {reinvestering_afkast:.1%} (grundlag: {reinvestering_kilde}), så væksten "
            f"destruerer værdi og betales ikke: {_sti_tekst}. Rating maks. HOLD.")
        _reinvestering_loft = "HOLD"
    elif _l5_aktiv and num(reinvestering_afkast) and reinvestering_afkast > 0:
        _maks_g = max(D["phase1"]["growth"], D["phase2"]["growth"], D["terminal_g"])
        _grad = _maks_g / reinvestering_afkast
        _ramme_ende = "top" if (not num(dcf_pv_share) or dcf_pv_share_norm >= dcf_pv_share) else "bund"
        # 'grad' = g / afkast paa ny kapital, en andel af DRIFTSOVERSKUDDET, ikke af pengestroemmen.
        _besked = (f"[Reinvestering] Rammens {_ramme_ende} {dcf_pv_share_norm:.2f} lægger "
                   f"{dcf_growth_capex:,.1f} vækst-capex tilbage i pengestrømmen, og "
                   f"væksten betales derfor med {_grad:.0%} af driftsoverskuddet "
                   f"(reinvesteringsrate) i det dyreste år (højeste vækst {_maks_g:.1%} ÷ "
                   f"{reinvestering_afkast:.1%}). Grundlag: {reinvestering_kilde}."
                   + ronic_spaend_tekst)
        if _grad >= 1.0:
            _reinvestering_advarsel = (
                f"{POLICY} " + _besked + f" Reinvesteringsraten er {_grad:.0%} af "
                f"driftsoverskuddet (NOPAT): væksten koster mere, end den kaster af sig. Enten er "
                f"vækstantagelsen for høj, eller også er afkastet på ny kapital det. "
                f"Rating maks. HOLD.")
            _reinvestering_loft = "HOLD"
        elif not num(m.get("incremental_roic")):
            _reinvestering_advarsel = (
                _besked + " Uden 'incremental_roic' antages nye investeringer at "
                "give samme afkast som den kapital, selskabet allerede har - hvilket "
                "sjældent holder for et selskab, der netop er i en investeringscyklus.")
        else:
            _reinvestering_advarsel = _besked
    return _reinvestering_advarsel, _reinvestering_loft


def _vedligeholdelses_fravalg(maal, godkendt, dcf_pv, norm_pv):
    """Kort grund til at vedligeholdelses-stien ikke bærer DCF'en. Kun godkendelsen afgør valget
    (en lavere sti vælges også), så "lavere" er aldrig grunden. None = ingen sti eller godkendt."""
    if not num(norm_pv) or godkendt:
        return None
    maalt, ratio, median, aar, _fil, grund = maal
    if maalt:
        return "capex-cyklussen er målt, men stien er afvist under de seks vilkår"
    if ratio is None or not median:
        return f"capex-intensiteten kan ikke måles ({grund})"
    return (f"capex/omsætning er {int(round(ratio / median * 100, 6)) / 100:.2f}x egen {aar}-års median "
            f"(kræver mindst {1 + VEDLIGEHOLD_CAPEX_OVER_MEDIAN:.2f}x)")


def _reinvestering_sti_tekst(afkast, terminal_g):
    """Beskriver den sti, dcf_3fase faktisk regnede - 0 vaekst naar det anvendte
    afkast (reinvestering_afkast) er <= 0, ogsaa naar det er fallbacken."""
    if num(afkast) and afkast <= 0:
        return ("stien er regnet med 0 vækst i fase 1 og 2 og kun "
                f"terminalvækst {terminal_g:.1%}")
    return ("stien er regnet uden reinvesteringsafgift i fase 1 og 2, så hele væksten "
            f"bæres af pengestrømmen (terminalvækst {terminal_g:.1%})")
