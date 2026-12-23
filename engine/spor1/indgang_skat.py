"""Spor I: indgangsdata, skat, NOPAT og TTM-basis.
Input er model, valuta og fejl-/advarselslister; output er TTM-tal, NOPAT og skattesatser."""

from typing import NamedTuple

from engine.config import (
    BENCHMARK_RF, BUY_RATINGS, CORE_TTM_KEYS, ENTYDIG_SKAT_VALUTA, POLICY, STATUTORY_TAX,
    normaliser_rating, num, rf_alder_advarsel, safe_div, statutory_tax_alder_advarsel, taksonomi
)
from engine.helpers import ttm


class IndgangSkatResultat(NamedTuple):
    T: object
    cap_sw: object
    capex: object
    cfo: object
    da: object
    ebit: object
    ebit_core: object
    ebt: object
    interest_paid: object
    is_buy: object
    nopat: object
    other_income: object
    rating: object
    rev: object
    rf: object
    sbc: object
    t_eff: object
    t_eff_substituted: object
    t_shield: object
    ttm_basis: object
    ttm_fallback: object


def _rt1_indgang_skat(ccy, errors, m, notes, rf_ccy, warnings):
    rf = m["rf_override"] if m.get("rf_override") is not None else BENCHMARK_RF[rf_ccy]
    bench = BENCHMARK_RF.get(rf_ccy)
    if num(m.get("rf_override")) and (bench is None or abs(m["rf_override"] - bench) > 1e-6):
        ref = f"benchmark {bench:.2%}" if bench is not None else f"valutaen '{rf_ccy}' har intet fastlåst benchmark"
        warnings.append(f"{POLICY} Rf overstyret til {m['rf_override']:.2%} ({ref}). Skal begrundes.")
    _rf_gammel = rf_alder_advarsel(rf_ccy)
    if _rf_gammel:
        taksonomi("information", _rf_gammel, errors, warnings, notes)
    # 21 % bruges kun, naar BAADE valutaen mangler i tabellen OG modellen ikke selv har angivet 'statutory_tax_rate'.
    _stat_angivet = num(m.get("statutory_tax_rate"))
    if ccy not in STATUTORY_TAX and not _stat_angivet:
        warnings.append(f"[Skat] Valuta '{ccy}' har ingen registreret lovbestemt selskabsskat; 21 % anvendes til "
                        "WACC-skatteskjoldet. Angiv 'statutory_tax_rate' for det faktiske land.")
    elif ccy in STATUTORY_TAX and not _stat_angivet:
        _skat_gammel = statutory_tax_alder_advarsel(ccy)
        if _skat_gammel:
            taksonomi("information", _skat_gammel, errors, warnings, notes)

    rating = normaliser_rating(m.get("formal_rating"))
    is_buy = rating in BUY_RATINGS

    T, ttm_basis, ttm_fallback, ttm_conflicts = ttm(m.get("fy"), m.get("ytd_current"), m.get("ytd_prior"), m.get("ttm"))
    # Et klip-og-indsæt, hvor sidste års periode blev den samme som i år, giver en TTM, der i stilhed er lig helåret.
    yc, yp = m.get("ytd_current"), m.get("ytd_prior")
    if yc and yp:
        shared = [k for k in yc if k != "label" and num(yc.get(k)) and num(yp.get(k))]
        if shared and all(abs(yc[k] - yp[k]) < 1e-9 for k in shared):
            errors.append(f"[Periodesammenfald] 'ytd_current' og 'ytd_prior' indeholder de samme tal på alle "
                          f"{len(shared)} poster. Så er TTM i praksis lig helåret, uden at det står nogen steder. "
                          "Kontrollér, at sidste års periode er indtastet.")
    for k, direct, mech in ttm_conflicts:
        errors.append(f"[TTM-afstemning] '{k}': det direkte TTM-tal {direct:,.1f} stemmer ikke med "
                      f"{mech:,.1f}, som modellens egne perioder giver (helår + YTD − YTD, afvigelse "
                      f"{(direct / mech - 1) if mech else float('nan'):+.1%}). Ret det forkerte tal eller "
                      "fjern det ene grundlag - motoren vælger ikke mellem to modstridende regnskabstal.")
    core_fallback = [k for k in CORE_TTM_KEYS if k in ttm_fallback]
    if core_fallback and not m.get("allow_fy_as_ttm"):
        errors.append(f"[TTM] {', '.join(core_fallback)} mangler YTD-tal, så helåret ville blive brugt som TTM. Det er ikke "
                      "en rullende 12-måneders periode og må ikke ske i stilhed: angiv 'ytd_current' og 'ytd_prior', eller "
                      "sæt 'allow_fy_as_ttm': true, hvis regnskabsåret netop er afsluttet og helåret ER det bedste estimat.")
    elif core_fallback:
        ttm_basis = "fy_proxy_declared"
        warnings.append(f"{POLICY} [TTM] Helåret bruges som erklæret TTM-proxy for {', '.join(core_fallback)} "
                        "('allow_fy_as_ttm'). Tallene er ikke rullende 12 måneder.")
    elif ttm_fallback:
        ttm_basis = "computed_partial"
        notes.append(f"TTM: kerneposterne er rullende, men {', '.join(ttm_fallback)} er taget direkte fra helåret (ingen YTD-tal).")
    # Inputvalideringen har garanteret, at kerneposterne findes som tal - derfor ingen 'or 0' her.
    rev, ebit, cfo = T["revenue"], T["ebit"], T["cfo"]
    capex = abs(T["capex"])
    sbc, da = T.get("sbc") or 0, T.get("da")
    ebt, tax = T["ebt"], T["tax"]
    other_income = T.get("other_income_net")
    interest_paid = T.get("interest_paid")

    cap_sw = T.get("capitalized_software") or 0
    ebit_core = _ppa_og_core_ebit(T, m, ebit, da, cap_sw, notes)

    t_floor = m.get("tax_rate_floor") if num(m.get("tax_rate_floor")) else 0.0
    t_ceil = m.get("tax_rate_ceiling") if num(m.get("tax_rate_ceiling")) else 0.45
    raw_t = safe_div(tax, ebt) if ebt > 0 else None
    override = m.get("tax_rate_override")
    # Et normalbaand om den lovbestemte sats skiller varig driftsskat fra et forvraenget enkeltaar.
    _stat_ref = m["statutory_tax_rate"] if num(m.get("statutory_tax_rate")) else STATUTORY_TAX.get(ccy, 0.21)
    _norm_lo, _norm_hi = max(t_floor, 0.5 * _stat_ref), min(t_ceil, 1.5 * _stat_ref)
    t_eff_substituted = False
    if raw_t is not None and _norm_lo <= raw_t <= _norm_hi:
        t_eff = raw_t
    elif num(override):
        t_eff = override
        t_eff_substituted = True
        warnings.append(f"[Skat] Effektiv sats {('%.1f %%' % (raw_t*100)) if raw_t is not None else 'ikke beregnelig (EBT ≤ 0)'} "
                        f"erstattet af override {override:.1%}.")
    elif raw_t is not None and t_floor <= raw_t <= t_ceil:
        t_eff = _stat_ref
        t_eff_substituted = True
        warnings.append(f"[Skat] Effektiv sats {raw_t:.1%} ligger uden for normalbaandet "
                        f"{_norm_lo:.1%}-{_norm_hi:.1%} om den lovbestemte sats {_stat_ref:.1%}; varig "
                        f"driftsskat saettes til {_stat_ref:.1%} til NOPAT. Angiv 'tax_rate_override', "
                        "hvis afvigelsen er varig.")
    else:
        t_eff = _stat_ref
        if ccy not in ENTYDIG_SKAT_VALUTA and not num(m.get("statutory_tax_rate")):
            # Grenen erstatter t_eff (skatten til NOPAT), ikke t_shield; skjoldet i WACC regnes nedenfor.
            _msg = (f"[Skat] Den lovbestemte sats {t_eff:.1%} er slaaet op paa VALUTAEN {ccy}, ikke paa "
                    f"selskabets jurisdiktion. I {ccy}-omraadet spaender satserne vidt - for euro fra "
                    f"12,5 % (Irland) over 25,8 % (Holland) til omkring 30 % (Tyskland) - og satsen "
                    f"erstatter her den effektive skattesats (t_eff) til NOPAT. Angiv "
                    f"'tax_rate_override' (normaliseret sats for selskabets faktiske hjemland).")
            errors.append(_msg)
        t_eff_substituted = True
        errors.append(f"[Skat] Effektiv skattesats {('%.1f %%' % (raw_t*100)) if raw_t is not None else 'kan ikke udledes (EBT ≤ 0)'} "
                      f"ligger uden for {t_floor:.0%}–{t_ceil:.0%}. Angiv 'tax_rate_override' (normaliseret sats).")
    # 0.0 er falsk i Python, saa en erklaeret nul-skat skal respekteres (valideringen tillader 0-60 %).
    # En sats, der afviger fra tabellen, skal baere 'statutory_tax_rate_kilde'; kildetjekket er en NOTE.
    _stat = m.get("statutory_tax_rate")
    _stat_kilde = m.get("statutory_tax_rate_kilde")
    t_shield = _stat if num(_stat) else STATUTORY_TAX.get(ccy, 0.21)
    _stat_tabel = STATUTORY_TAX.get(ccy, 0.21)
    if (num(_stat) and abs(_stat - _stat_tabel) > 1e-9
            and not (isinstance(_stat_kilde, str) and _stat_kilde.strip())):
        _hvor = (f"motorens tabel for {ccy} ({_stat_tabel:.2%})" if ccy in STATUTORY_TAX
                 else f"motorens standard ({_stat_tabel:.2%}); {ccy} har ingen tabelvaerdi")
        taksonomi("information",
                  f"[Skat-kilde] 'statutory_tax_rate' = {_stat:.2%} afviger fra {_hvor}, saa feltet "
                  "omdefinerer skatteskjoldet i WACC og dermed enhver nutidsvaerdi. Angiv "
                  "'statutory_tax_rate_kilde' (fil:linje eller lovgrundlag). Noten flytter ingen dom.",
                  errors, warnings, notes)
    # Her bruges den lovbestemte sats, ikke den effektive: skatteskjoldet gaar ind i WACC og hver nutidsvaerdi.
    nopat = ebit_core * (1 - t_eff)
    return IndgangSkatResultat(
        T=T,
        cap_sw=cap_sw,
        capex=capex,
        cfo=cfo,
        da=da,
        ebit=ebit,
        ebit_core=ebit_core,
        ebt=ebt,
        interest_paid=interest_paid,
        is_buy=is_buy,
        nopat=nopat,
        other_income=other_income,
        rating=rating,
        rev=rev,
        rf=rf,
        sbc=sbc,
        t_eff=t_eff,
        t_eff_substituted=t_eff_substituted,
        t_shield=t_shield,
        ttm_basis=ttm_basis,
        ttm_fallback=ttm_fallback,
    )


def _ppa_og_core_ebit(T, m, ebit, da, cap_sw, notes):
    """Beregner da_materiel og Core EBIT inkl. PPA-amortisering."""
    ppa = T.get("ppa_amortization") or 0.0
    inc_da = m.get("ppa_included_in_da") is not False
    T["da_materiel"] = max(0.0, da - ppa) if (num(da) and inc_da) else da
    ebit_core = (ebit or 0) - cap_sw + ppa
    if cap_sw and ppa > 0:
        notes.append(f"Core EBIT renset for aktiveret software og PPA-amortisering: "
                     f"{ebit:,.1f} − {cap_sw:,.1f} + {ppa:,.1f} = {ebit_core:,.1f}")
    elif ppa > 0:
        notes.append(f"Core EBIT renset for PPA-amortisering: {ebit:,.1f} + {ppa:,.1f} = {ebit_core:,.1f}")
    elif cap_sw:
        notes.append(f"Core EBIT renset for aktiveret software: {ebit} − {cap_sw} = {ebit_core}")
    return ebit_core
