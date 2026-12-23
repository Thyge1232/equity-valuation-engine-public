"""Konsensusvurdering og regnskabskontrol (rene funktioner).
Læser kun argumenterne; `vurder_konsensus` kaldes af `skoen_anker`."""
from __future__ import annotations


import datetime


MAKS_ALDER_DAGE = 90


REGNSKAB_BAGUD_SLOER_DAGE = 15


BASIS_INTERVAL = (0.95, 1.05)


GAAP_GRAENSE = 0.05


def _tal(v):
    """Yahoo skriver tal som {'raw': x}; rene tal læses også."""
    return v.get("raw") if isinstance(v, dict) else v


def _dato(v):
    """ISO-dato, date eller epoch-sekunder → date (epoken måles, ikke gættes)."""
    if v is None or isinstance(v, datetime.date) and not isinstance(v, datetime.datetime):
        return v
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, (int, float)):
        return datetime.datetime.fromtimestamp(v, datetime.timezone.utc).date()
    return datetime.date.fromisoformat(str(v)[:10])


def _dato_sikker(v):
    """Parse dato som _dato(), men returnerer None ved manglende eller ugyldigt format."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        return _dato(v)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def tjek_regnskab_mod_konsensus(snapshot, model_period_end):
    """Returnerer ikke-blokerende status for om konsensus' seneste_regnskab er > 15 d nyere end modellen."""
    snap = snapshot if isinstance(snapshot, dict) else {}
    seneste = _dato_sikker(snap.get("seneste_regnskab"))
    model_dato = _dato_sikker(model_period_end)
    dage = (seneste - model_dato).days if (seneste and model_dato) else None
    return {
        "bagud": bool(dage is not None and dage > REGNSKAB_BAGUD_SLOER_DAGE),
        "dage_bagud": dage,
        "sloeer_dage": REGNSKAB_BAGUD_SLOER_DAGE,
        "seneste_regnskab": seneste.isoformat() if seneste else None,
        "model_period_end": model_dato.isoformat() if model_dato else None,
    }


def _dk(x, n=1):
    return f"{x:.{n}f}".replace(".", ",")


def _pct(x):
    return _dk(100 * x) + " %"


def _blok(snapshot, navn):
    b = snapshot.get(navn) or {}
    return {k: _tal(b.get(k)) for k in ("eps_low", "eps_avg", "eps_high", "n_eps", "rev_avg", "n_rev",
                                        "endDate", "slut")}


def _n(b):
    return int(b.get("n_eps") or 0)


def vurder_konsensus(snapshot, eps_core, dato, p50_ni=None, p50_salg=None, horisont_aar=2.0):
    """Snapshot + TTM-kerne-EPS → scenarie-EPS og vækstben; returnerer grund når input ikke kan bruges."""
    dato = _dato(dato)
    b0, b1 = _blok(snapshot, "0y"), _blok(snapshot, "+1y")
    n0, n1, n_rev = _n(b0), _n(b1), min(int(b0.get("n_rev") or 0), int(b1.get("n_rev") or 0))
    eps0 = b0.get("eps_avg")
    eps1 = {s: b1.get(f"eps_{s}") for s in ("low", "avg", "high")}
    metodologi = snapshot.get("methodology")
    hentet = _dato(snapshot.get("hentet"))
    seneste = _dato(snapshot.get("seneste_regnskab"))
    naeste = _dato(snapshot.get("naeste_regnskab"))
    end0 = _dato(b0.get("endDate") or b0.get("slut"))
    ya1 = _tal(snapshot.get("year_ago_eps_1y"))
    trend = _tal(snapshot.get("trend_growth_1y"))
    rev0, rev1 = b0.get("rev_avg"), b1.get("rev_avg")

    # Friskhed måles på hentet mod dato, seneste regnskab og (hvis kendt) næste.
    alder = (dato - hentet).days if (hentet and dato) else None
    friskhed = {
        "hentet": hentet.isoformat() if hentet else None,
        "seneste_regnskab": seneste.isoformat() if seneste else None,
        "naeste_regnskab": naeste.isoformat() if naeste else "ukendt",
        "alder_dage": alder,
    }
    friskhed["ok"] = bool(hentet and seneste and alder is not None and alder <= MAKS_ALDER_DAGE
                          and hentet >= seneste
                          and (naeste is None or (hentet < naeste and (dato is None or dato < naeste))))

    # Fælles nævner eps_0y_avg; intet fradrag i år 1, niveauerne bruges ikke.
    g = {s: (eps1[s] / eps0 - 1) if (eps1[s] is not None and eps0 and eps0 > 0) else None
         for s in ("low", "avg", "high")}
    eps_basisrate_T = eps_core * (1 + p50_ni) ** horisont_aar if (eps_core is not None
                                                                 and p50_ni is not None) else None

    # Dækning og basis-tjek; 5 <= n < 10 giver halv vægt mod basisrate-stien.
    basis = (ya1 / eps0) if (ya1 is not None and eps0 and eps0 > 0) else None
    gaap_afvigelse = ((eps1["avg"] / eps0 - 1) - trend
                      if (eps1["avg"] is not None and eps0 and eps0 > 0 and trend is not None) else None)
    grunde, bro_grunde = [], []
    if n0 < 5:
        grunde.append(f"0y: n_eps={n0} < 5")
    if n1 < 5:
        grunde.append(f"+1y: n_eps={n1} < 5")
    if eps0 is None or eps0 <= 0:
        grunde.append(f"eps_0y_avg={_dk(eps0, 2) if eps0 is not None else 'mangler'} er ikke positiv")
    if eps_core is None or eps_core <= 0:
        grunde.append("eps_core mangler eller er ikke positiv")
    if basis is None:
        grunde.append("basis-tjek kan ikke måles: year_ago_eps_1y mangler")
    elif not (BASIS_INTERVAL[0] <= basis <= BASIS_INTERVAL[1]):
        _grund = (f"basis-tjek: year_ago_eps_1y / eps_0y_avg = {_dk(basis, 4)} "
                  f"uden for [0,95; 1,05]")
        grunde.append(_grund)
        bro_grunde.append(_grund)
    if metodologi == "gaap":
        if trend is None:
            grunde.append("GAAP-tjek kan ikke måles: trend_growth_1y mangler")
        elif gaap_afvigelse is not None and abs(gaap_afvigelse) > GAAP_GRAENSE:
            _grund = (f"GAAP-tjek: |{_pct(eps1['avg'] / eps0 - 1)} − {_pct(trend)}| = "
                      f"{_dk(100 * abs(gaap_afvigelse), 1)} pp > 5 pp")
            grunde.append(_grund)
            bro_grunde.append(_grund)
    if not friskhed["ok"]:
        if not hentet:
            grunde.append("hentet mangler")
        if not seneste:
            grunde.append("seneste_regnskab mangler")
        if alder is None and hentet:
            grunde.append("friskhed kan ikke måles: dato mangler")
        if alder is not None and alder > MAKS_ALDER_DAGE:
            grunde.append(f"snapshot alder_dage={alder} > 90")
        if hentet and seneste and hentet < seneste:
            grunde.append(f"hentet {hentet.isoformat()} < seneste_regnskab {seneste.isoformat()}")
        if hentet and naeste and hentet >= naeste:
            grunde.append(f"hentet {hentet.isoformat()} >= naeste_regnskab {naeste.isoformat()}")
        if dato and naeste and dato >= naeste:
            grunde.append(f"dato {dato.isoformat()} >= naeste_regnskab {naeste.isoformat()}")
    if p50_ni is None:
        grunde.append("p50_ni mangler: år-2-fadet kan ikke bygges")
    if (None not in (eps1["low"], eps1["avg"], eps1["high"])
            and not (0 < eps1["low"] <= eps1["avg"] <= eps1["high"])):
        grunde.append("eps_1y_low/avg/high skal opfylde 0 < low <= avg <= high")

    # Vækstsporet bruges kun ved et målt basis-/GAAP-brud på 0y→+1y-broen;
    # dækning, friskhed, eps_core og p50_ni blokerer.
    metode, metode_grund, fravalgt = None, None, None
    if not grunde:
        metode, g1 = "0y_1y", g
    elif (bro_grunde and len(bro_grunde) == len(grunde) and friskhed["ok"]
          and eps_core is not None and eps_core > 0 and n1 >= 5
          and None not in (eps1["low"], eps1["avg"], eps1["high"])
          and 0 < eps1["low"] <= eps1["avg"] <= eps1["high"]
          and isinstance(trend, (int, float)) and not isinstance(trend, bool) and trend > -1.0):
        g1 = {"low": (1 + trend) * (eps1["low"] / eps1["avg"]) - 1, "avg": trend,
              "high": (1 + trend) * (eps1["high"] / eps1["avg"]) - 1}
        metode, metode_grund = "trend_1y", "; ".join(grunde)
        fravalgt = metode_grund
        grunde = []
    else:
        g1, metode_grund = g, "; ".join(grunde)
    # År 2+ fades mod P50_NI; EPS pr. aktie, så der deles ikke med tilbagekøb.
    g2 = {s: (g1[s] + p50_ni) / 2 if (g1[s] is not None and p50_ni is not None) else None
          for s in ("low", "avg", "high")}
    eps_T = {s: (eps_core * (1 + g1[s]) * (1 + g2[s]) ** (horisont_aar - 1)
                 if (g1[s] is not None and g2[s] is not None and eps_core is not None) else None)
             for s in ("low", "avg", "high")}

    # Omsætningsbenet fades lineært til P50_salg; mangler et ben, vægter det 0.
    g_rev_1y = (rev1 / rev0 - 1) if (rev0 and rev1 is not None and rev0 > 0) else None
    rev_ok = bool(n_rev >= 5 and rev0 and rev0 > 0 and rev1 and rev1 > 0 and p50_salg is not None)
    g_rev_kons_5y = (g_rev_1y + p50_salg) / 2 if (rev_ok and g_rev_1y is not None) else None
    vægt_rev = (1.0 if n_rev >= 10 else 0.5 if n_rev >= 5 else 0.0) if rev_ok else 0.0

    # Risiko: 0y er et delvist realiseret regnskabsår, eps_core er TTM.
    aar_forskydning = ((end0 - seneste).days / 365.25) if (end0 and seneste) else None

    return {
        "brugbar": not grunde,
        "grund": "; ".join(grunde),
        "eps_metode": metode,
        "eps_metode_grund": metode_grund,
        "fravalgt_0y1y_grund": fravalgt,
        "methodology": metodologi,
        "g_eps_low": g1["low"],
        "g_eps_avg": g1["avg"],
        "g_eps_high": g1["high"],
        "g2_low": g2["low"],
        "g2_avg": g2["avg"],
        "g2_high": g2["high"],
        "eps_low_T": eps_T["low"],
        "eps_avg_T": eps_T["avg"],
        "eps_high_T": eps_T["high"],
        "eps_basisrate_T": eps_basisrate_T,
        "veagt_eps": 0.5 if 5 <= min(n0, n1) < 10 else 1.0,
        "rev_ok": rev_ok,
        "g_rev_1y": g_rev_1y,
        "g_rev_kons_5y": g_rev_kons_5y,
        "n_rev": n_rev,
        "veagt_rev": vægt_rev,
        "aar_forskydning": aar_forskydning,
        "gaap_growth_afvigelse": gaap_afvigelse,
        "friskhed": friskhed,
        "eps_0y_avg": eps0,
        "eps_1y_low": eps1["low"],
        "eps_1y_avg": eps1["avg"],
        "eps_1y_high": eps1["high"],
    }


def _er_tal(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def diagnose_konsensus(snapshot, kons, ttm):
    """Returnerer de fem diagnosefelter; ingen af dem læses af motoren."""
    snapshot, kons, ttm = snapshot or {}, kons or {}, ttm or {}
    low, avg, high = (kons.get(n) for n in ("eps_1y_low", "eps_1y_avg", "eps_1y_high"))
    spredning = ((high - low) / avg
                 if _er_tal(low) and _er_tal(avg) and _er_tal(high) and avg > 0 else None)
    trend = (snapshot.get("eps_trend") or {}).get("+1y") or {}
    historik = snapshot.get("earnings_history") or {}
    oi, ni = ttm.get("other_income_net"), ttm.get("net_income")
    stoej = (bool(kons.get("methodology") == "gaap" and abs(oi) >= 0.10 * abs(ni))
             if _er_tal(oi) and _er_tal(ni) else None)
    return {"eps_spredning_1y": spredning,
            "eps_trend_30d_1y": trend.get("chg_30d_pct"),
            "eps_trend_90d_1y": trend.get("chg_90d_pct"),
            "surprise_median_4q": historik.get("surprise_median_4q"),
            "gaap_other_income_stoej": stoej}

