"""Skøn-anker og læsning af skønbegrundelser.
Input er model og metrics; output er ankerposter og valideringsstatus."""
from __future__ import annotations

import os

from engine.config import (
    BRB_NETTO_DECIL, BRB_REKKE_NI, BRB_REKKE_SALG, BRB_SALG_DECIL, KONSENSUS_EPS_5Y,
    MODEL_STI_NOEGLE, MULTIPEL_AFVIGELSE_GRAENSE, num
)
from engine.consensus import diagnose_konsensus, tjek_regnskab_mod_konsensus, vurder_konsensus
from engine.estimates import (
    BRB_NETTO_FULD_TABEL, BRB_SALG_FULD_TABEL, INFLATION_HUS, KONSENSUS_EPS_KOLONNE,
    PRIOR_HORISONT_IX, SCENARIE_EPS_BASIS_TOLERANCE, SKOEN_BEGRUNDELSE_GRUPPER,
    SKOEN_BEGRUNDELSE_TOLERANCE, SKOEN_HISTORIK_VAEGT, SKOEN_HORISONT_IX, SKOEN_PCT_INDRE,
    SKOEN_PCT_YDRE, TERMINAL_ANKER_MAKS, TERMINAL_BAAND_PP, _F24_11_GRUND, _F32_S2_GRUND,
    _F32_S3_GRUND, _KILDE_RE, _SELVHENVISNING_RE, _brugt_vaekst, _historik_kerne_cagr,
    _historik_omsaetning_cagr, _konsensus_dato, _konsensus_fase1_ben, _konsensus_scenarie_eps,
    _konsensus_snapshot, _linje_baerer_driver, _linje_etiket, _skoen_anker_ukendt, _tal_paa_linjen,
    brb_klasse, brb_kvantil, brb_percentil
)
from engine.helpers import MULTIPEL_EKSTREM_GRAENSE, kerne_bro


_KONS_FELTER = ("g_eps_low", "g_eps_avg", "g_eps_high", "g2_low", "g2_avg", "g2_high",
                "eps_low_T", "eps_avg_T", "eps_high_T", "eps_basisrate_T", "veagt_eps",
                "aar_forskydning", "gaap_growth_afvigelse", "friskhed",
                "rev_ok", "g_rev_1y", "g_rev_kons_5y", "n_rev", "veagt_rev")


def _anker_udenfor_grund(metrics, V):
    """Grunden til at stå uden for konsensuskæden. En manglende dcf-blok er ikke en grund;
    eps_ttm < 0 standser kun EPS-kæden."""
    if not V:
        return "modellen har ingen valuation.scenarios"
    return None


def skoen_anker(model: dict, metrics: dict) -> dict:
    """Beregner skønankre for vækst, terminalvækst, multipel og EPS ud fra model og metrics.
    Returnerer en ukendt-post, hvis scenarier mangler."""
    V = (model.get("valuation") or {}).get("scenarios") or {}
    D = model.get("dcf") if isinstance(model.get("dcf"), dict) else {}
    grund = _anker_udenfor_grund(metrics, V)
    if grund:
        return _skoen_anker_ukendt(grund)
    ud = {"inflation": INFLATION_HUS, "version": "2026-10-01"}

    ud["sandsynligheder"] = {
        "model": {n: (V.get(n) or {}).get("probability") for n in ("bull", "base", "bear")},
        "anker": None, "anker_grundlag": "fast 25/50/25",
        "zone": "ukendt", "mangler": [], "anker_uafhaengigt": False,
        "anker_grund": _F24_11_GRUND,
    }

    # Nettoindkomst-decilen står før fase 1 og EPS-ankrene, som begge læser dens kvantiler.
    S = metrics.get("scenarios") or {}
    mk = metrics.get("market") or {}
    eps_core, eps_ttm = mk.get("eps_core"), mk.get("eps_ttm")
    T = S.get("horizon_years") if num(S.get("horizon_years")) else None
    rev = (metrics.get("ttm") or {}).get("revenue")
    klasse, klasse_grund, _mega = brb_klasse(rev, model.get("reporting_currency") or model.get("currency"))
    if klasse:
        tabel, kl = BRB_NETTO_DECIL, klasse
        tabelnavn = "nettoindkomst pr. stoerrelsesdecil (Exhibit 4)"
    else:
        tabel, kl = BRB_NETTO_FULD_TABEL, "Full Universe"
        tabelnavn = "nettoindkomst, fuldt univers (Exhibit 2)"
    kv, kv_salg = {}, {}
    for _p in (0.10, 0.20, 0.50, 0.80, 0.90):
        _x = brb_kvantil(tabel, kl, PRIOR_HORISONT_IX, BRB_REKKE_NI, _p)
        kv[_p] = None if _x is None else (1.0 + _x) * (1.0 + INFLATION_HUS) - 1.0
    faelles_mangler = []
    if not klasse:
        faelles_mangler.append(klasse_grund)

    p1 = (D.get("phase1") or {}).get("growth")
    gT = D.get("terminal_g")
    # Snapshottet læses én gang; mangler filen, køres uden konsensus uændret.
    _snap = _konsensus_snapshot(model)
    _kons = _ben = None
    post = {"model": p1, "anker": None, "anker_grundlag": None, "zone": "ukendt",
            "mangler": [], "anker_uafhaengigt": True, "percentil": None, "p10": None,
            "p20": None, "p50": None, "p80": None, "p90": None, "tabel": None}
    salg_tabel, salg_kl = (BRB_SALG_DECIL, klasse) if klasse else (BRB_SALG_FULD_TABEL, "Full Universe")
    for p in ((0.10, 0.20, 0.50, 0.80, 0.90) if num(p1) else (0.50,)):
        x = _salg_kvantil_horisont(salg_tabel, salg_kl, p, (metrics.get("dcf") or {}).get("phase1_years_used"))
        kv_salg[p] = None if x is None else (1.0 + x) * (1.0 + INFLATION_HUS) - 1.0
    if not num(p1):
        post["mangler"] = ["dcf.phase1.growth mangler"]
    else:
        post["tabel"] = ("salgsvaekst pr. stoerrelsesdecil (Exhibit 4)" if klasse
                         else "salgsvaekst, fuldt univers (Exhibit 2)")
        if not klasse:
            post["mangler"].append(klasse_grund)
        g_real = (1.0 + p1) / (1.0 + INFLATION_HUS) - 1.0
        proc = brb_percentil(salg_tabel, salg_kl, SKOEN_HORISONT_IX, BRB_REKKE_SALG, g_real)
        if proc is None:
            post["mangler"].append("basisratens kolonne kunne ikke laeses for klassen %r" % salg_kl)
        else:
            post["percentil"] = proc["percentil"]
            post["p10"], post["p20"], post["p50"] = kv_salg[0.10], kv_salg[0.20], kv_salg[0.50]
            post["p80"], post["p90"] = kv_salg[0.80], kv_salg[0.90]
            hist, hist_grundlag, hist_fejl = _historik_omsaetning_cagr(model)
            median_nom = kv_salg[0.50]
            if median_nom is None or kv_salg[0.10] is None or kv_salg[0.90] is None:
                post["mangler"].append("kvantilerne kunne ikke regnes for klassen %r" % salg_kl)
            else:
                _kons = (vurder_konsensus(_snap, eps_core, _konsensus_dato(model, _snap),
                                          p50_ni=kv[0.50],
                                          p50_salg=median_nom,
                                          horisont_aar=T if num(T) and T > 0 else 2.0)
                         if _snap is not None else None)
                # Benet gates paa omsaetningsbenets EGEN brugbarhed (rev_ok) og
                # friskheden; EPS/GAAP-brugbarheden styrer kun EPS og HOLD-loftet.
                _ben = _konsensus_fase1_ben(_kons, median_nom)
                if _ben is not None:
                    if hist is None:
                        post["mangler"].append(hist_fejl)
                    anker_raa = (median_nom + _ben) / 2.0
                    post["anker_grundlag"] = "75/25 af basisratens median og 1-aars konsensus via konsensusbenet"
                elif hist is None:
                    post["mangler"].append(hist_fejl)
                    anker_raa = median_nom
                    post["anker_grundlag"] = ("basisratens median; egen historik mangler: "
                                              + str(hist_fejl))
                else:
                    anker_raa = (SKOEN_HISTORIK_VAEGT * hist
                                 + (1.0 - SKOEN_HISTORIK_VAEGT) * median_nom)
                    post["anker_grundlag"] = ("%d/%d af egen omsaetnings-CAGR (%s) og "
                                              "basisratens median"
                                              % (SKOEN_HISTORIK_VAEGT * 100,
                                                 (1.0 - SKOEN_HISTORIK_VAEGT) * 100,
                                                 hist_grundlag))
                post["anker"] = min(max(anker_raa, kv_salg[0.10]), kv_salg[0.90])
                pp = post["percentil"]
                if SKOEN_PCT_INDRE[0] - 1e-9 <= pp <= SKOEN_PCT_INDRE[1] + 1e-9:
                    post["zone"] = "indre"
                elif ((SKOEN_PCT_YDRE[0] - 1e-9 <= pp < SKOEN_PCT_INDRE[0] - 1e-9) or
                      (SKOEN_PCT_INDRE[1] + 1e-9 < pp <= SKOEN_PCT_YDRE[1] + 1e-9)):
                    post["zone"] = "ydre"
                else:
                    post["zone"] = "uden_for"
    ud["fase1_vaekst"] = post
    # Uden fase 1 (fx et spor uden DCF) vurderes konsensus alligevel, saa 'brugbar' og grund
    # staar i anker_konsensus og HOLD-loftet kan maales.
    if _kons is None and _snap is not None:
        _kons = vurder_konsensus(_snap, eps_core, _konsensus_dato(model, _snap),
                                 p50_ni=kv[0.50], p50_salg=kv_salg.get(0.50),
                                 horisont_aar=T if num(T) and T > 0 else 2.0)
    _kons = _anvend_h97_eps_stop(kons=_kons, snap=_snap, eps_ttm=eps_ttm)
    # Benets egen sporbarhed i posten - 'brugbar' er EPS/GAAP, ikke benet.
    _kk = _kons or {}
    post.update({"kilde": "konsensus" if _ben is not None else "basisrater",
                 "brugbar": _kk.get("brugbar"), "veagt_rev": _kk.get("veagt_rev"),
                 "g_rev_kons_5y": _kk.get("g_rev_kons_5y"), "g_rev_1y": _kk.get("g_rev_1y"),
                 "n_rev": _kk.get("n_rev")})

    post = {"model": gT, "anker": None, "anker_grundlag": None, "zone": "ukendt",
            "mangler": [], "anker_uafhaengigt": True}
    rf = metrics.get("rf")
    if not num(gT) or not num(rf):
        post["mangler"] = ["dcf.terminal_g eller metrics.rf mangler"]
    else:
        post["anker"] = min(rf, TERMINAL_ANKER_MAKS)
        post["anker_grundlag"] = ("min(rf, 2,5 %%) = min(%.4f, %.4f)"
                                  % (rf, TERMINAL_ANKER_MAKS))
        if gT > rf:
            post["zone"] = "uden_for"
        elif post["anker"] - TERMINAL_BAAND_PP - 1e-12 <= gT <= post["anker"] + 1e-12:
            post["zone"] = "indre"
        else:
            post["zone"] = "ydre"
    ud["terminal_vaekst"] = post

    post = {"model": (D.get("phase2") or {}).get("growth"), "anker": None, "anker_grundlag": None,
            "zone": "ukendt", "mangler": [], "anker_uafhaengigt": True}
    g2 = post["model"]
    if not (num(g2) and num(p1) and num(gT)):
        post["mangler"] = ["dcf.phase2.growth, phase1.growth eller terminal_g mangler"]
    else:
        _sb = metrics.get("skoen_begrundelse_status") or {}

        def _brugt(navn, raa):
            return _brugt_vaekst(ud, _sb, navn, raa)
        b1, bT = _brugt("fase1_vaekst", p1), _brugt("terminal_vaekst", gT)
        lo, hi = sorted((b1, bT))
        post["anker"] = (b1 + bT) / 2.0
        post["anker_grundlag"] = ("midtpunkt mellem brugt fase-1- og brugt "
                                  "terminalvaekst")
        post["zone"] = ("indre" if (lo - 1e-12 <= g2 <= hi + 1e-12) else "uden_for")
    ud["fase2_vaekst"] = post

    afv = (metrics.get("multipel_benchmark") or {}).get("afvigelse")
    post = {"model": (V.get("base") or {}).get("exit_multiple"), "anker": None,
            "anker_grundlag": "intet erstatningsanker", "zone": "ukendt",
            "mangler": [], "anker_uafhaengigt": True}
    if not num(afv):
        post["mangler"] = ["metrics.multipel_benchmark.afvigelse mangler"]
    else:
        post["zone"] = ("indre" if abs(afv) <= MULTIPEL_AFVIGELSE_GRAENSE
                        else "ydre" if abs(afv) <= MULTIPEL_EKSTREM_GRAENSE
                        else "uden_for")
    ud["multipel"] = post

    # Ankerets base er eps_core fra metrics, ALDRIG scenariernes EPS (ellers cirkulært);
    # zonen er modellens eget skøn i samme fordeling som ankeret.

    def _eps_zone(g_imp):
        if not num(g_imp):
            return "ukendt", None
        proc = brb_percentil(tabel, kl, PRIOR_HORISONT_IX, BRB_REKKE_NI,
                             (1.0 + g_imp) / (1.0 + INFLATION_HUS) - 1.0)
        if proc is None:
            return "ukendt", None
        pp = proc["percentil"]
        if SKOEN_PCT_INDRE[0] - 1e-9 <= pp <= SKOEN_PCT_INDRE[1] + 1e-9:
            return "indre", pp
        if ((SKOEN_PCT_YDRE[0] - 1e-9 <= pp < SKOEN_PCT_INDRE[0] - 1e-9) or
                (SKOEN_PCT_INDRE[1] + 1e-9 < pp <= SKOEN_PCT_YDRE[1] + 1e-9)):
            return "ydre", pp
        return "uden_for", pp

    def _eps_post(navn):
        sc = S.get(navn) or {}
        g_imp = sc.get("implied_earnings_cagr")
        kilde = ("implied_earnings_cagr (EPS-vaeksten korrigeret for modellens antagne "
                 "aktieaendring)")
        if not num(g_imp):
            g_imp = sc.get("implied_eps_cagr")
            kilde = "implied_eps_cagr (fallback: den antagne aktieaendring findes ikke)"
        post = {"model": sc.get("eps"), "anker": None, "anker_grundlag": None, "zone": "ukendt",
                "mangler": list(faelles_mangler), "anker_uafhaengigt": True,
                "implicit_vaekst": g_imp, "implicit_kilde": kilde, "percentil": None,
                "p10": kv[0.10], "p20": kv[0.20], "p50": kv[0.50], "p80": kv[0.80],
                "p90": kv[0.90], "tabel": tabelnavn, "klasse": kl, "eps_core": eps_core,
                "horisont_aar": T}
        if not num(g_imp):
            post["mangler"].append("scenariets implicitte vaekst mangler (EPS-grundlaget)")
        else:
            post["zone"], post["percentil"] = _eps_zone(g_imp)
            if post["percentil"] is None:
                post["mangler"].append("basisratens kolonne kunne ikke laeses for klassen %r" % kl)
        return post

    post_base = _eps_post("base")
    post_bear = _eps_post("bear")
    post_bull = _eps_post("bull")
    hv = {}
    if kv[0.50] is None:
        post_base["mangler"].append("kvantilerne kunne ikke regnes for klassen %r" % kl)
    else:
        hv = _historik_kerne_cagr(model)
        if hv.get("ni") is None:
            anker_raa = kv[0.50]
            grund = ("basisratens median; egen historik mangler: "
                     + str(hv.get("fejl")))
            post_base["mangler"].append(hv.get("fejl"))
        else:
            anker_raa = (SKOEN_HISTORIK_VAEGT * hv["ni"]
                         + (1.0 - SKOEN_HISTORIK_VAEGT) * kv[0.50])
            grund = ("%d/%d af %s og basisratens median"
                     % (SKOEN_HISTORIK_VAEGT * 100, (1.0 - SKOEN_HISTORIK_VAEGT) * 100,
                        hv.get("grundlag")))
        g_brugt = anker_raa
        if kv[0.10] is not None and kv[0.90] is not None:
            g_brugt = min(max(anker_raa, kv[0.10]), kv[0.90])
        s = hv.get("s")
        if s is None:
            s = 0.0
            post_base["mangler"].append(hv.get("s_fejl")
                                        or "aktieantallets vaekst kunne ikke regnes")
        post_base["anker_grundlag"] = grund
        post_base["g_ni"] = g_brugt
        post_base["s"] = s
        if not num(eps_core) or eps_core <= 0:
            post_base["mangler"].append(
                "eps_core %r er ikke positiv - der findes ikke et positivt grundlag" % (eps_core,))
        elif not num(T) or T <= 0:
            post_base["mangler"].append("horisonten (metrics.scenarios.horizon_years) mangler")
        else:
            post_base["anker"] = eps_core * ((1.0 + g_brugt) / (1.0 + s)) ** T

    # Afviger eps_core og eps_ttm over 25 % og er det UFORKLARET, er ankerets base ikke
    # efterprøvet: zonen bliver 'ukendt', så spærring ikke hviler på tallet.
    if (num(eps_core) and num(eps_ttm) and eps_ttm != 0
            and abs(eps_core / eps_ttm - 1.0) > SCENARIE_EPS_BASIS_TOLERANCE):
        _T = metrics.get("ttm") or {}
        _te, _subst = metrics.get("t_eff"), metrics.get("t_eff_substituted")
        _nic = mk.get("net_income_core")
        if (_subst or not (num(_T.get("ebt")) and _T.get("ebt") > 0) or not num(_nic)
                or not num(_te)):
            _aarsag = ("den effektive skattesats er erstattet (%r)" % (_te,)
                       if _subst else "EBT er ikke positiv eller mangler")
            _basis_grund = ("grundlaget er uforklaret: eps_core %.2f mod eps_ttm %.2f (%+.0f %%); "
                            "%s, saa kerne-broen kan ikke efterproeves"
                            % (eps_core, eps_ttm, (eps_core / eps_ttm - 1.0) * 100.0, _aarsag))
        else:
            _holder, _afv = kerne_bro(_T.get("net_income"), _nic, _te,
                                      _T.get("other_income_net") or 0.0,
                                      _T.get("capitalized_software") or 0.0,
                                      ppa_amort=_T.get("ppa_amortization") or 0.0)
            _basis_grund = None
            if not _holder:
                _basis_grund = ("grundlaget er uforklaret: eps_core %.2f mod eps_ttm %.2f "
                                "(%+.0f %%); kerne-broen lukker ikke - resten er %.0f mio., som "
                                "modellens egne felter ikke forklarer"
                                % (eps_core, eps_ttm, (eps_core / eps_ttm - 1.0) * 100.0,
                                   _afv if num(_afv) else float("nan")))
        if _basis_grund:
            for _p in (post_base, post_bear, post_bull):
                _p["zone"] = "ukendt"
                _p["mangler"].append(_basis_grund)
    # I ydre/uden_for erstattes Base-EPS kun, når ankeret ligger nærmere midten end
    # modellens; ellers står modellens tal med 'erstattet: false'.
    post_base["anker_percentil"] = None
    post_base["erstattet"] = None
    post_base["erstattet_grund"] = None
    if (post_base.get("zone") in ("ydre", "uden_for") and num(post_base.get("anker"))
            and num(post_base.get("g_ni"))):
        _z_a, _pp_a = _eps_zone(post_base["g_ni"])
        post_base["anker_percentil"] = _pp_a
        _pp_m = post_base.get("percentil")
        if num(_pp_m) and num(_pp_a):
            post_base["erstattet"] = abs(_pp_a - 0.5) < abs(_pp_m - 0.5)
            if not post_base["erstattet"]:
                post_base["erstattet_grund"] = "anker_ikke_naermere"
            # Ankeret skal ligge i modellens Bear..Bull, ellers spærres erstatningen.
            _eb, _eu = post_bear.get("model"), post_bull.get("model")
            if post_base["erstattet"] and ((num(_eb) and post_base["anker"] < _eb)
                                           or (num(_eu) and post_base["anker"] > _eu)):
                post_base["erstattet"] = False
                post_base["erstattet_grund"] = "monotoni_brudt"
        else:
            post_base["erstattet"] = False
            post_base["erstattet_grund"] = "percentilen kunne ikke regnes"
    # Bear og Bull maerkes kun, naar Pass 2 faktisk erstatter EPS (ikke ved gyldig).
    _k_eps = _konsensus_scenarie_eps(_kons) if (_kons or {}).get("brugbar") else None
    _sb_eps = metrics.get("skoen_begrundelse_status") or {}
    if _k_eps and _sb_eps.get("scenarie_eps_base") != "gyldig":
        post_bear.update({"anker": _k_eps["bear"], "erstattet": True,
                          "erstattet_grund": "konsensus"})
        post_bull.update({"anker": _k_eps["bull"], "erstattet": True,
                          "erstattet_grund": "konsensus"})
    post_bear.update({"anker_uafhaengigt": False, "anker_grund": _F32_S2_GRUND})
    post_bull.update({"anker_uafhaengigt": False, "anker_grund": _F32_S2_GRUND})
    ud["scenarie_eps_base"] = post_base
    ud["scenarie_eps_bear"] = post_bear
    ud["scenarie_eps_bull"] = post_bull

    branche = str(model.get("beta_branche") or "").strip() or None
    g_d = KONSENSUS_EPS_5Y.get(branche) if branche else None
    post_d = {"model": None, "anker": g_d, "anker_grundlag": None, "zone": "diagnose",
              "mangler": [], "anker_uafhaengigt": True, "rolle": _F32_S3_GRUND,
              "eps_anker": None, "branche": branche, "eps_core": eps_core, "horisont_aar": T}
    if branche is None:
        post_d["mangler"].append("modellen har intet beta_branche-felt")
    elif g_d is None:
        post_d["mangler"].append("branchen %r findes ikke i den indlejrede konsensus-tabel"
                                 % branche)
    else:
        post_d["anker_grundlag"] = ("histgr.html (januar 2026), kolonnen '%s', branchen %s"
                                    % (KONSENSUS_EPS_KOLONNE, branche))
        if num(eps_core) and num(T) and T > 0:
            post_d["eps_anker"] = eps_core * (1.0 + g_d) ** T
    post_d["damodaran_g_5y"] = g_d
    post_d["damodaran_eps_anker"] = post_d.get("eps_anker")
    post_d["damodaran_kolonne"] = KONSENSUS_EPS_KOLONNE
    # Den daterede Yahoo-konsensus er kilden, naar den er brugbar; Damodaran staar
    # tilbage som diagnose, og eps_anker er uaendret.
    _k = _kons or {}
    post_d["har_snapshot"] = _snap is not None
    post_d["brugbar"] = bool(_k.get("brugbar"))
    post_d["kilde"] = "yahoo" if post_d["brugbar"] else "damodaran"
    post_d["grund"] = _k.get("grund")
    post_d["methodology"] = _k.get("methodology")
    for _felt in _KONS_FELTER:
        post_d[_felt] = _k.get(_felt)
    post_d.update(diagnose_konsensus(_snap, _k, metrics.get("ttm") or {}))
    # base_case saettes mekanisk fra omsaetningskonsensus og uaendret TTM-margin.
    _ttm = metrics.get("ttm") or {}
    _ttm_rev, _ttm_ebit_core = _ttm.get("revenue"), _ttm.get("ebit_core")
    _g1, _g5 = _k.get("g_rev_1y"), _k.get("g_rev_kons_5y")
    if (_k.get("rev_ok") is True and (_k.get("friskhed") or {}).get("ok") is True
            and num(_ttm_rev) and _ttm_rev > 0 and num(_ttm_ebit_core)
            and num(_g1) and num(_g5) and num(T) and T > 0):
        _bc_rev = _ttm_rev * (1.0 + _g1) * (1.0 + _g5) ** (T - 1)
        post_d["base_case"] = {"revenue": _bc_rev,
                               "ebit": _bc_rev * (_ttm_ebit_core / _ttm_rev), "years": T}
    _f1p = ud.get("fase1_vaekst") or {}
    post_d["fase1_growth"] = (_f1p.get("anker") if _f1p.get("kilde") == "konsensus"
                              else None)
    if _snap is not None:
        post_d["regnskab_bagud"] = tjek_regnskab_mod_konsensus(
            _snap, (model.get("balance") or {}).get("period_end"))
    ud["anker_konsensus"] = post_d
    return _anvend_h97_eps_stop(ud=ud, snap=_snap, eps_ttm=eps_ttm)


def _anvend_h97_eps_stop(kons=None, ud=None, snap=None, eps_ttm=None):
    """Ved eps_ttm < 0 bliver kun EPS-kæden ubrugelig; vækstankre, omsætningsbenet og
    HOLD-loftet står. Kaldes før fase 2 og til sidst på ud."""
    if not (num(eps_ttm) and eps_ttm < 0):
        return ud if ud is not None else kons
    grund = ("negativ TTM-bundlinje (eps_ttm %.2f): konsensuskaeden bruges ikke"
             % eps_ttm)
    if isinstance(kons, dict):
        eks = kons.get("grund") or ""
        kons.update({"brugbar": False, "eps_metode": None,
                     "grund": grund + ("; " + eks if eks else "")})
    if ud is None:
        return kons
    _ak = ud.get("anker_konsensus") or {}
    if snap is None:
        _ak.setdefault("mangler", []).append(grund)
        _ak["grund"] = grund
    for _navn in ("scenarie_eps_base", "scenarie_eps_bear", "scenarie_eps_bull"):
        _p = ud.get(_navn)
        if isinstance(_p, dict):
            _p.update({"zone": "ukendt", "anker": None, "erstattet_grund": None,
                       "erstattet": False if _navn == "scenarie_eps_base" else None})
            _p.setdefault("mangler", []).append(grund)
    return ud


def _salg_kvantil_horisont(tabel, klasse, p, aar):
    """Kvantilen i den kolonne, fase 1 faktisk bruger (år); 5-10 år interpoleres lineært."""
    x5 = brb_kvantil(tabel, klasse, 1, BRB_REKKE_SALG, p)
    x10 = brb_kvantil(tabel, klasse, 2, BRB_REKKE_SALG, p)
    if x5 is None or x10 is None or not num(aar):
        return x5
    vaegt = min(max((aar - 5) / 5.0, 0.0), 1.0)
    return x5 + vaegt * (x10 - x5)


def laes_skoen_begrundelse(model, rod=None):
    """Læser og validerer skoen_begrundelse mod model og kildefiler.
    Returnerer status pr. gruppe ('gyldig', 'mangler' eller 'ugyldig: ...')."""
    blok = model.get("skoen_begrundelse")
    if rod is None:
        sti_model = model.get(MODEL_STI_NOEGLE)
        if sti_model:
            # Kilden står fra repo-roden: første mappe over modellen med examples/ eller .git/.
            mappe = os.path.dirname(os.path.abspath(sti_model))
            rod = os.path.dirname(mappe)
            while True:
                if (os.path.isdir(os.path.join(mappe, "examples"))
                        or os.path.isdir(os.path.join(mappe, ".git"))):
                    rod = mappe
                    break
                over = os.path.dirname(mappe)
                if over == mappe:
                    break
                mappe = over
    ud = {}
    for navn in SKOEN_BEGRUNDELSE_GRUPPER:
        post = blok.get(navn) if isinstance(blok, dict) else None
        if post is None:
            ud[navn] = "mangler"
            continue
        if not isinstance(post, dict):
            ud[navn] = "ugyldig: posten er ikke et objekt"
            continue
        driver = post.get("driver")
        if not (isinstance(driver, str) and driver.strip()):
            ud[navn] = "ugyldig: driver mangler"
            continue
        maalt = post.get("maalt")
        if isinstance(maalt, bool) or not isinstance(maalt, (int, float)):
            ud[navn] = "ugyldig: maalt er ikke et tal"
            continue
        kilde = post.get("kilde")
        if isinstance(kilde, str) and (kilde.startswith("http://") or kilde.startswith("https://")):
            ud[navn] = "ugyldig: URL kan ikke efterproeves offline - hent kilden ind i repoet"
            continue
        m = _KILDE_RE.match(kilde) if isinstance(kilde, str) else None
        if not m:
            ud[navn] = "ugyldig: kilde uden linjenummer"
            continue
        sti = m.group("sti").replace("\\", "/")
        if _SELVHENVISNING_RE.search(sti):
            ud[navn] = "ugyldig: selvhenvisning: %s" % sti
            continue
        fuld = os.path.join(rod or "", sti)
        if not os.path.isfile(fuld):
            ud[navn] = "ugyldig: kilden findes ikke: %s" % sti
            continue
        try:
            with open(fuld, encoding="utf-8", errors="replace") as f:
                linjer = f.read().splitlines()
        except OSError:
            ud[navn] = "ugyldig: kilden findes ikke: %s" % sti
            continue
        linjenr = int(m.group("linje"))
        if linjenr < 1 or linjenr > len(linjer):
            ud[navn] = "ugyldig: linjen findes ikke: %s:%d" % (sti, linjenr)
            continue
        # De to grene har samme besked og måles hver for sig, så en mutation af den ene ikke
        # skjuler sig bag den anden.
        kandidater = _tal_paa_linjen(linjer[linjenr - 1])
        if not kandidater:
            ud[navn] = "ugyldig: maalt %s staar ikke paa %s:%d" % (repr(maalt), sti, linjenr)
            continue
        fundet = False
        for v, er_pct in kandidater:
            if not num(maalt):
                continue
            x = maalt * 100.0 if er_pct else maalt
            if abs(v - x) <= SKOEN_BEGRUNDELSE_TOLERANCE * abs(x) or (abs(x) <= 1e-9 and abs(v) <= 1e-9):
                fundet = True
                break
        if not fundet:
            ud[navn] = "ugyldig: maalt %s staar ikke paa %s:%d" % (repr(maalt), sti, linjenr)
            continue
        if not _linje_baerer_driver(navn, linjer[linjenr - 1]):
            ud[navn] = "ugyldig: linjen bærer ikke gruppens driver (%s:%d, etiket %r)" % (
                sti, linjenr, _linje_etiket(linjer[linjenr - 1]))
            continue
        ud[navn] = "gyldig"
    return ud
