"""Spor I: scenarieværdi, EPS-basis og P/E-illusion.
Input er model og TTM-tal; output er scenariedict, fair PV og EPS-/multipelmål."""

from typing import NamedTuple

import re
from engine.config import num, safe_div, taksonomi
from engine.helpers import kerne_bro, scenarie_fremtidig_kurs, ttm



class ScenarierResultat(NamedTuple):
    V: object
    fx_foer: object
    median_aar: object
    orig_base_mult: object
    anker: object
    anker_anvendt: object
    anker_kilde: object
    anker_uklare_scenarier: object
    bear_flat_pv: object
    df: object
    downside_bear: object
    eps_basis: object
    eps_basis_navn: object
    eps_core: object
    eps_ttm: object
    fair_pv: object
    max_rating: object
    mos: object
    mos_base: object
    ni_core: object
    own_median_kilde: object
    own_median_mult: object
    pe_core: object
    pe_illusion: object
    pe_ttm: object
    peer_median_for_anker: object
    red_pa: object
    risk_reward: object
    scen: object
    spot_mult: object
    t_years: object
    upside_base: object


def _rt1_scenarier(T, _fx, _fx_rec, cap_sw, ebit, ebit_core, ebt, errors, ke, m, max_rating, moat_spread, notes, other_income, price, shares, t_eff, t_eff_substituted, warnings):
    V = m.get("valuation", {})
    t_years = V["time_horizon_years"] if num(V.get("time_horizon_years")) else 2.0
    # DISKONTERING VED AARETS UDGANG: (1+Ke)^t uden halvaarsjustering. Valget er bindende og skal
    # foelge den flerfasede DCF og terminalvaerdien; skiftes den, skiftes alle tre.
    df = (1 + ke) ** t_years
    spot_mult = V.get("spot_multiple")

    # Analytikerens multipel BRUGES; ankeret staar kun side om side i `metrics.multipel_benchmark`, og
    # der er intet Moat-daemper-loft paa hans tal.
    own_median_mult = V.get("historical_median_multiple_5y")
    own_median_kilde = str(V.get("historical_median_multiple_kilde") or "").strip()
    # Medianens ALDER skal kunne laeses: '5y' er en median af de aar, der findes, og der kraeves mindst tre.
    _median_aar = len(re.findall(r"FY\d{4}", own_median_kilde))
    peer_median_for_anker = m.get("peer_median_multiple")
    _anker_dele = [("egen 5-års median", own_median_mult), ("branchens median", peer_median_for_anker)]
    _anker_fundet = [(navn, v) for navn, v in _anker_dele if num(v)]
    anker = (sum(v for _, v in _anker_fundet) / len(_anker_fundet)) if _anker_fundet else None
    anker_kilde = (None if not _anker_fundet else
                   "begge" if len(_anker_fundet) == 2 else
                   ("egen" if _anker_fundet[0][0] == "egen 5-års median" else "peer"))

    _base_scen_raa = (V.get("scenarios") or {}).get("base") or {}
    _base_em_raa = _base_scen_raa.get("exit_multiple")
    if num(_base_em_raa):
        _orig_base_mult = _base_em_raa
    else:
        _base_fp_raa, _base_eps_raa = _base_scen_raa.get("future_price"), _base_scen_raa.get("eps")
        _orig_base_mult = (safe_div(_base_fp_raa, _base_eps_raa) if num(_base_eps_raa) else None)
    anker_anvendt = bool(num(_orig_base_mult) and _orig_base_mult > 0)
    anker_uklare_scenarier = []

    scen, fair_pv, prob_sum = {}, 0.0, 0.0
    for n in ("bull", "base", "bear"):
        s = V["scenarios"][n]
        _n_eps = s.get("eps")
        _n_em = s.get("exit_multiple")
        _n_p = s["probability"]
        future = scenarie_fremtidig_kurs(s, _n_eps, _n_em)
        implied_mult = _n_em if num(_n_em) else safe_div(future, _n_eps)
        if anker_anvendt:
            if n == "base":
                # Analytikerens EGET tal - ikke et loft, ikke et anker; grenen er beholdt, saa vaerdien er bit-identisk.
                implied_mult = _orig_base_mult
                if num(_n_eps):
                    future = _n_eps * implied_mult
            elif num(implied_mult):
                if num(_n_eps):
                    future = _n_eps * implied_mult
                # Multiplen kendes uden EPS, saa future_price kan ikke genudledes; 'future' beholder sin vaerdi.
            else:
                # Ren 'future_price' UDEN eps: der er ingen multipel at skalere; scenariet listes som ujusteret.
                anker_uklare_scenarier.append(n)
        pv = future / df
        scen[n] = {"probability": _n_p, "eps": _n_eps, "exit_multiple": implied_mult,
                   "future_price": future, "pv": pv, "weighted_pv": _n_p * pv}
        fair_pv += _n_p * pv
        prob_sum += _n_p
    # Fair value er i regnskabsvalutaen; per-aktie-vaerdier, der moeder kursen, omsaettes med den
    # erklaerede kurs, kun naar formaalet er "pris".
    _fx_foer = {}
    if _fx_rec:
        _fx_foer["fair_pv"] = fair_pv
        for _n in ("bull", "base", "bear"):
            for _k in ("eps", "future_price", "pv", "weighted_pv"):
                if num(scen[_n].get(_k)):
                    scen[_n][_k] = scen[_n][_k] * _fx
        fair_pv = fair_pv * _fx
    if abs(prob_sum - 1.0) > 0.005:
        errors.append(f"Scenariesandsynligheder summerer til {prob_sum:.3f}, ikke 1,0.")
    if anker_anvendt:
        taksonomi("information",
                  f"[Multipel-benchmark] ℹ️ Analytikerens base-multipel {_orig_base_mult:.2f}x "
                  f"bruges. Bull og Bear står uændrede - der er intet at "
                  f"skalere, når modellens eget tal bruges. Benchmarks står i "
                  f"metrics.multipel_benchmark.", errors, warnings, notes)
    elif num(anker) and _orig_base_mult is None:
        taksonomi("information",
                  f"[Multipel-benchmark] ℹ️ Anker {anker:.2f}x findes (kilde: "
                  f"{'begge' if anker_kilde == 'begge' else anker_kilde}), men Base-scenariets egen "
                  f"multipel kan ikke udledes (mangler 'eps' sammen med enten 'exit_multiple' eller "
                  f"'future_price') - analytikerens tal findes ikke.", errors, warnings, notes)

    # En exit-multipel siger intet om, hvor hårdt et scenarie er - det gør EPS'en. Derfor regnes den
    # implicitte vækst i EPS og i nettoindtjeningen; et Bear med voksende overskud er ikke et stress-scenarie.
    eps_ttm = safe_div(T.get("net_income"), shares)
    if _fx_rec and num(eps_ttm):
        _fx_foer["eps_ttm"] = eps_ttm
        eps_ttm = eps_ttm * _fx
    pe_ttm = safe_div(price, eps_ttm)
    # Kerneindtjening: driftsresultat minus nettorente, beskattet. Det rapporterede nettoresultat kan
    # baere poster, der ikke er drift, saa sammenligningsgrundlaget skal vaere det samme.
    netto_rente_ttm = (T.get("interest_paid") or 0) - (T.get("interest_income") or 0)
    # Kernen baerer ogsaa finansieringens omkostninger F: positiv F traekkes fra, negativ laegges til;
    # et tal i T vinder altid over modelblokken finansposter_udledt.
    _fu = m.get("finansposter_udledt")
    if isinstance(_fu, dict) and not num(T.get("other_financial_net")):
        _fu_t, _, _fu_uden, _ = ttm({"other_financial_net": _fu.get("fy")},
                                    {"other_financial_net": _fu.get("ytd_current")},
                                    {"other_financial_net": _fu.get("ytd_prior")}, None)
        if num(_fu_t.get("other_financial_net")):
            T["other_financial_net"] = _fu_t["other_financial_net"]
            if _fu_uden:
                taksonomi("information",
                          "[Finansposter] ℹ️ finansposter_udledt mangler et YTD-tal; "
                          "F er helaarstallet (ikke en rullende 12-maaneders periode).",
                          errors, warnings, notes)
    _f_finans = T.get("other_financial_net")
    finans_oevrige_ttm = _f_finans if num(_f_finans) else 0.0
    ni_core = ((ebit_core - netto_rente_ttm - finans_oevrige_ttm) * (1 - t_eff)
               if num(ebit_core) else None)
    eps_core = safe_div(ni_core, shares)
    if _fx_rec and num(eps_core):
        _fx_foer["eps_core"] = eps_core
        eps_core = eps_core * _fx
    pe_core = safe_div(price, eps_core) if num(eps_core) and eps_core > 0 else None
    # Et manglende spot_multiple udledes af samme grundlag, som EPS-grundlaget maales imod.
    if spot_mult is None:
        spot_mult = pe_core if num(pe_core) else pe_ttm
    pe_illusion = (pe_core / pe_ttm - 1) if (num(pe_core) and num(pe_ttm) and pe_ttm > 0 and pe_core > 0) else None
    if pe_illusion is not None and pe_illusion > 0.20:
        _ppa = T.get("ppa_amortization") or 0.0
        if not t_eff_substituted and num(ebt) and ebt > 0:
            _bro_holder, _bro_afvigelse = kerne_bro(T.get("net_income"), ni_core, t_eff,
                                                   other_income or 0.0, cap_sw, ppa_amort=_ppa)
        else:
            _bro_holder, _bro_afvigelse = None, None
        if _bro_holder:
            _bro_txt = (
                f" Forskellen er poster uden for driften efter skat: andre indtaegter "
                f"{other_income or 0:,.1f}, aktiveret software {cap_sw:,.1f} og PPA-amortisering {_ppa:,.1f}."
                if _ppa > 0 else
                f" Forskellen er poster uden for driften efter skat: andre indtaegter "
                f"{other_income or 0:,.1f} og aktiveret software {cap_sw:,.1f}.")
        elif _bro_holder is None:
            _bro_txt = (" Skatten er ikke regnskabets egen effektive sats her, saa broen mellem de to "
                        "resultater kan ikke lukkes.")
        else:
            _bro_txt = (f" Aarsagen kan ikke laeses ud af modellen: EBIT {ebit:,.1f}, andre indtaegter "
                        f"{other_income or 0:,.1f} og nettorente {netto_rente_ttm:,.1f} giver ikke EBT "
                        f"{ebt:,.1f}, saa de {_bro_afvigelse:,.1f} (efter skat), der mangler i broen, kommer fra "
                        f"felter, der ikke stemmer - eller fra en post, modellen ikke har.")
        taksonomi("information",
                  f"[P/E-illusion] Rapporteret P/E {pe_ttm:,.1f}x mod kerne-P/E {pe_core:,.1f}x: resultatet pr. "
                  f"aktie er {eps_ttm:,.2f} rapporteret mod {eps_core:,.2f} paa driften, altsaa "
                  f"{pe_illusion:+.0%} hoejere. Den rapporterede multipel beskriver ikke driften og kan ikke "
                  f"laeses som \"billig\".{_bro_txt} Motoren vaerdiansaetter paa kerne-EPS, saa Fair PV er "
                  f"uaendret - det er laesningen af den rapporterede multipel, der er forkert.",
                  errors, warnings, notes)
    # Grundlaget for enhver sammenligning med scenariernes EPS; er kernen negativ, findes der ikke et grundlag.
    eps_basis = eps_core if (num(eps_core) and eps_core > 0) else None
    eps_basis_navn = "kerne-EPS" if eps_basis is not None else None
    # Positivt rapporteret resultat paa en negativ kerne betyder, at hele overskuddet er driftsfremmed.
    if num(eps_ttm) and eps_ttm > 0 and num(eps_core) and eps_core <= 0:
        msg = (f"[Kerneindtjening] Rapporteret EPS {eps_ttm:,.2f} er positiv, men kerne-EPS er "
               f"{eps_core:,.2f}: hele overskuddet kommer fra poster uden for driften "
               f"(Core EBIT {ebit_core:,.1f}, nettorente {netto_rente_ttm:,.1f}). Scenariernes "
               f"vaekst og spot-multiplen kan ikke efterproeves mod et grundlag, der ikke findes. "
               f"Normalisér indtjeningen, foer vaerdiansaettelsen laenes op ad den.")
        max_rating = taksonomi("økonomi", msg, errors, warnings, notes, max_rating, loft="HOLD")
    red_pa = (m["assumed_share_reduction_pa"]
              if num(m.get("assumed_share_reduction_pa")) else 0.0)
    # Bear-indtjeningsvaekst over 15,0 % p.a. klemmes til praecis 15,0 % i kursvalutaen;
    # loftet erstattes af et realistisk stress-scenarie.
    if (num(eps_core) and eps_core > 0 and num(eps_basis) and eps_basis > 0
            and num(t_years) and t_years > 0 and red_pa < 1
            and num(scen["bear"].get("eps")) and num(scen["bear"].get("future_price"))
            and num(scen["bear"].get("pv")) and num(scen["bear"].get("exit_multiple"))):
        _bg0 = ((scen["bear"]["eps"] / eps_basis) ** (1 / t_years)) * (1 - red_pa) - 1
        if _bg0 > 0.15:
            _fra_eps, _fra_pv = scen["bear"]["eps"], scen["bear"]["pv"]
            _ny_eps = eps_basis * ((1 + 0.15) / (1 - red_pa)) ** t_years
            _mult = scen["bear"].get("exit_multiple")
            scen["bear"]["klemt_15pct"] = {"fra_eps": _fra_eps, "fra_pv": _fra_pv,
                                          "fra_cagr": _bg0}
            scen["bear"]["eps"] = _ny_eps
            scen["bear"]["future_price"] = scen["bear"]["future_price"] + (_ny_eps - _fra_eps) * _mult
            scen["bear"]["pv"] = scen["bear"]["future_price"] / df
            scen["bear"]["weighted_pv"] = scen["bear"]["probability"] * scen["bear"]["pv"]
            fair_pv += scen["bear"]["probability"] * (scen["bear"]["pv"] - _fra_pv)
    for n in ("bull", "base", "bear"):
        e_s, cagr = scen[n]["eps"], None
        # Maales mod KERNEN, ikke mod det rapporterede resultat: ellers kan et oppustet grundlag slukke
        # nedside-kontrollen, netop hvor den skal virke.
        if num(e_s) and e_s > 0 and num(eps_basis) and eps_basis > 0 and num(t_years) and t_years > 0:
            cagr = (e_s / eps_basis) ** (1 / t_years) - 1
        scen[n]["implied_eps_cagr"] = cagr
        scen[n]["implied_earnings_cagr"] = (1 + cagr) * (1 - red_pa) - 1 if cagr is not None else None
    # Referencepunkt, ikke en anbefaling: hvad Bear ville vaere vaerd med flad indtjening og kun tilbagekoeb.
    bear_flat_pv = None
    if num(eps_basis) and eps_basis > 0 and num(scen["bear"]["exit_multiple"]) and red_pa < 1:
        bear_flat_pv = (eps_basis / ((1 - red_pa) ** t_years)) * scen["bear"]["exit_multiple"] / df
    mos = safe_div(fair_pv - price, fair_pv) if fair_pv > 0 else None
    mos_base = safe_div(scen["base"]["pv"] - price, scen["base"]["pv"]) if scen["base"]["pv"] > 0 else None
    upside_base = scen["base"]["pv"] / price - 1
    downside_bear = scen["bear"]["pv"] / price - 1
    # Sikkerhedsmarginen dividerer med vaerdien og har ingen bund; divideret med KURSEN kan den ikke
    # komme under -100 % og kan sammenlignes paa tvaers. Regnes paa den bindende vaerdi.
    if downside_bear >= 0:
        risk_reward = "Ingen downside i Bear-case (asymmetrisk) - kontrollér at Bear er et reelt stress-scenarie"
        warnings.append("[Bear] Bear-case PV ligger over kursen: enten er casen asymmetrisk, eller Bear er for mild.")
    else:
        risk_reward = abs(upside_base / downside_bear)
    return ScenarierResultat(
        V=V,
        fx_foer=_fx_foer,
        median_aar=_median_aar,
        orig_base_mult=_orig_base_mult,
        anker=anker,
        anker_anvendt=anker_anvendt,
        anker_kilde=anker_kilde,
        anker_uklare_scenarier=anker_uklare_scenarier,
        bear_flat_pv=bear_flat_pv,
        df=df,
        downside_bear=downside_bear,
        eps_basis=eps_basis,
        eps_basis_navn=eps_basis_navn,
        eps_core=eps_core,
        eps_ttm=eps_ttm,
        fair_pv=fair_pv,
        max_rating=max_rating,
        mos=mos,
        mos_base=mos_base,
        ni_core=ni_core,
        own_median_kilde=own_median_kilde,
        own_median_mult=own_median_mult,
        pe_core=pe_core,
        pe_illusion=pe_illusion,
        pe_ttm=pe_ttm,
        peer_median_for_anker=peer_median_for_anker,
        red_pa=red_pa,
        risk_reward=risk_reward,
        scen=scen,
        spot_mult=spot_mult,
        t_years=t_years,
        upside_base=upside_base,
    )
