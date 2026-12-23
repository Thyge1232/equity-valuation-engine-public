"""Historik, skøndiff og snapshotsammenligning.
Læser og skriver daterede JSON-snapshots under historik/."""
from __future__ import annotations

import json
import os
import re

from engine.config import num


def _alle_skalarstier(d, pre=""):
    ud = []
    if isinstance(d, dict):
        for k, v in d.items():
            ud += _alle_skalarstier(v, (pre + "." + k) if pre else k)
    elif isinstance(d, list):
        pass
    else:
        ud.append(pre)
    return ud


def model_talfelter(model: dict) -> dict:
    """Returnerer alle skalarværdier i modellen som sti → værdi."""
    return {p: _dyk(model, p) for p in _alle_skalarstier(model)}


def uskrevne_skoen(foer: dict, nu: dict) -> list:
    """Sammenligner to kørslers talfelter og returnerer flyttede felter uden for SKOENFELTER.
    Manglende historik giver en tom liste, medmindre der findes en tidligere metrics-blok."""
    ff, nf = (foer or {}).get("model_felter") or {}, (nu or {}).get("model_felter") or {}
    if not nf:
        return []
    if not ff:
        if not (foer or {}).get("metrics"):
            return []
        return [{"felt": "(hele modellen)", "foer": None, "nu": None,
                 "grund": "historikken har ikke feltet 'model_felter' - koerslen er fra en tidligere version"}]
    ud = []
    for p in sorted(set(ff) | set(nf)):
        a, b = ff.get(p), nf.get(p)
        # Et felt, der ikke fandtes sidst, men findes nu, lukker listens hul: et nyt skøn behøver
        # ikke flytte noget, hvis det føres ens ind i alle 28.
        if p not in ff:
            if p in SKOENFELTER:
                continue
            ud.append({"felt": p, "foer": None, "nu": b, "ny": True})
            continue
        if p not in nf:
            continue
        if _naesten_lign(a, b):
            continue
        if p in SKOENFELTER:
            continue
        ud.append({"felt": p, "foer": a, "nu": b, "ny": False})
    return ud


HISTORIK_NOEGLER = (
    ("fair_pv_effective", "Fair værdi", "{:,.2f}"),
    ("margin_of_safety", "Sikkerhedsmargin", "{:+.1%}"),
    ("wacc", "WACC", "{:.2%}"),
    ("returns.roic", "ROIC", "{:.1%}"),
    ("balance.net_debt", "Nettogæld", "{:,.0f}"),
    ("market.eps_ttm", "EPS (TTM)", "{:,.2f}"),
)


def _dyk(d, sti):
    for del_ in sti.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(del_)
    return d


SKOENFELTER = (
    "valuation.scenarios.bull.probability",
    "valuation.scenarios.base.probability",
    "valuation.scenarios.bear.probability",
    "valuation.scenarios.bull.exit_multiple",
    "valuation.scenarios.base.exit_multiple",
    "valuation.scenarios.bear.exit_multiple",
    # Seks stier (spot_multiple, scenarie-EPS) er analytikerens valg og flyttede sig uden at
    # stå på listen.
    "valuation.spot_multiple",
    "valuation.scenarios.bull.eps",
    "valuation.scenarios.base.eps",
    "valuation.scenarios.bear.eps",
    "valuation.historical_median_multiple_5y",
    "peer_median_multiple",
    "valuation.buy_limit",
    "valuation.time_horizon_years",
    "dcf.phase1.growth",
    "dcf.phase1.years",
    "dcf.phase2.growth",
    "dcf.phase2.years",
    "dcf.terminal_g",
    "beta",
    "erp",
    "base_case.years",
    "beta_source",
    "sbc_treatment",
    # Seks talfastsættende felter skal på listen; rollen, ikke følsomheden, afgør skønsstatus,
    # og statutory_tax_rate overstyrer motorens tabel uden kvittering.
    "statutory_tax_rate",
    "maintenance_capex",
    "assumed_share_reduction_pa",
    "tax_rate_override",
    "rf_override",
    "long_run_growth",
)


def skoen_fra_model(model: dict) -> dict:
    """Udtrækker skønfeltværdier og manglende stier fra modellen."""
    vaerdier, mangler = {}, []
    for sti in SKOENFELTER:
        v = _dyk(model, sti)
        if v is None or isinstance(v, (dict, list)):
            mangler.append(sti)
        else:
            vaerdier[sti] = v
    return {"vaerdier": vaerdier, "mangler": mangler}


def _naesten_lign(x, y) -> bool:
    if isinstance(x, bool) or isinstance(y, bool):
        return x is y
    if num(x) and num(y):
        return abs(x - y) <= 1e-9
    return x == y


def skoen_aendringer(foer: dict, nu: dict) -> list:
    """Returnerer ændrede skønfeltværdier mellem to kørsler; manglende blok giver tom liste eller én note."""
    f, n = (foer or {}).get("skoen") or {}, (nu or {}).get("skoen") or {}
    if not n:
        return []
    if not f:
        if not (foer or {}).get("metrics"):
            return []  # ingen gemt koersel at sammenligne med - ikke et tavst spor
        return [{"felt": "(hele sporet)", "foer": None, "nu": None,
                 "grund": "historikken har ikke feltet 'skoen' - koerslen er fra en tidligere version"}]
    fv, nv = f.get("vaerdier") or {}, n.get("vaerdier") or {}
    ud = []
    for sti in sorted(set(fv) | set(nv)):
        a, b = fv.get(sti), nv.get(sti)
        if sti not in fv or sti not in nv or not _naesten_lign(a, b):
            ud.append({"felt": sti, "foer": a, "nu": b})
    return ud


def gem_historik(json_sti, res, i_dag=None, run_id=None):
    """Gemmer resultatet som dateret JSON under historik/ og returnerer filstien. Navnekollisioner får suffix."""
    from datetime import date
    i_dag = i_dag or date.today().isoformat()
    mappe = os.path.join(os.path.dirname(os.path.abspath(json_sti)), "historik")
    os.makedirs(mappe, exist_ok=True)
    rod = os.path.splitext(os.path.basename(json_sti))[0]
    m = re.search(r"T(\d{6})", run_id or "")
    tid = m.group(1) if m else None
    sti = os.path.join(mappe, f"{rod}_{i_dag}_{tid}.json" if tid else f"{rod}_{i_dag}.json")
    n = 2
    while True:
        try:
            f = open(sti, "x", encoding="utf-8")
            break
        except FileExistsError:
            sti = os.path.join(mappe, f"{rod}_{i_dag}_{tid or 'gen'}-{n}.json")
            n += 1
    with f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    return sti


def forrige_koersel(json_sti, undtagen=None, ikke_dato=None):
    """Finder nyeste tidligere historikfil for modellen; returnerer (data, filnavn) eller None."""
    mappe = os.path.join(os.path.dirname(os.path.abspath(json_sti)), "historik")
    if not os.path.isdir(mappe):
        return None
    rod = os.path.splitext(os.path.basename(json_sti))[0]
    kandidater = sorted(f for f in os.listdir(mappe)
                        if f.startswith(rod + "_") and f.endswith(".json")
                        and os.path.join(mappe, f) != undtagen
                        # HELE dagen springes over, også dagens gentagelser med klokkeslæt i navnet; ellers blev
                        # dagens første forsøg både vidne og reference.
                        and not (ikke_dato and f.startswith(f"{rod}_{ikke_dato}")))
    if not kandidater:
        return None
    with open(os.path.join(mappe, kandidater[-1]), encoding="utf-8") as f:
        return json.load(f), kandidater[-1]


def _skoen_fmt(v) -> str:
    if isinstance(v, bool):
        return "ja" if v else "nej"
    if num(v):
        return f"{v:,.6g}"
    return str(v)


def hvad_aendrede_sig(foer, nu):
    """Bygger læsbare ændringslinjer mellem to kørsler (skøn, nøgletal, loft, stop)."""
    linjer = []
    skoen = skoen_aendringer(foer, nu)
    for a in skoen:
        if a.get("felt") == "(hele sporet)":
            linjer.append(f"[skoen] {a['grund']}")
        else:
            linjer.append(f"[skoen] {a['felt']}: {_skoen_fmt(a['foer'])} → {_skoen_fmt(a['nu'])}")
    # Flyttede felter uden for SKOENFELTER får '[uskrevet skoen?]', ikke '[skoen]': et gæt
    # skal melde sig som et gæt.
    uskrevne = uskrevne_skoen(foer, nu)
    for a in uskrevne:
        if a.get("felt") == "(hele modellen)":
            linjer.append(f"[uskrevet skoen?] {a['grund']}")
        elif a.get("ny"):
            linjer.append(f"[uskrevet skoen?] {a['felt']}: NYT felt = {_skoen_fmt(a['nu'])} "
                          f"(staar ikke i SKOENFELTER)")
        else:
            linjer.append(f"[uskrevet skoen?] {a['felt']}: {_skoen_fmt(a['foer'])} → "
                          f"{_skoen_fmt(a['nu'])} (staar ikke i SKOENFELTER)")
    fm, nm = foer.get("metrics", {}) or {}, nu.get("metrics", {}) or {}
    for noegle, navn, fmt in HISTORIK_NOEGLER:
        a, b = _dyk(fm, noegle), _dyk(nm, noegle)
        if not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
            continue
        if abs(b - a) <= max(abs(a), 1e-12) * 0.005:
            continue
        linjer.append(f"{navn}: {fmt.format(a)} → {fmt.format(b)}")
    fg, ng = foer.get("gate", {}) or {}, nu.get("gate", {}) or {}
    if fg.get("max_rating") != ng.get("max_rating"):
        linjer.append(f"Ratingloft: {fg.get('max_rating')} → {ng.get('max_rating')}")
    fa, na = len(fg.get("errors") or []), len(ng.get("errors") or [])
    if fa != na:
        linjer.append(f"Hard stops: {fa} → {na}")
    # Flyttede et skøn sig uden at noget nøgletal fulgte med, nåede ændringen ikke dommen.
    if (skoen or uskrevne) and not any(not linje.startswith("[") for linje in linjer):
        linjer.append("(skoenet flyttede sig, men intet af de seks noegletal eller loftet fulgte med)")
    return linjer
