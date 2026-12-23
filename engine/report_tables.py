"""Tabel- og regellinjeshjælpere til markdown-rapporten.
Input er resultatet; output er linjer og lister til rapporten."""
from __future__ import annotations

import re


_REGELTAG_RE = re.compile(r"\[([^\[\]]+)\]")


_FASE2_AAR_RE = re.compile(r"og fase-2 i (\d+) år")


def _er_tal(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _sikker_celle(tekst) -> str:
    return re.sub(r"\s+", " ", str(tekst or "")).replace("|", "/").strip()


def fmt_eng(x, pct: bool = False, dec: int = 2) -> str:
    """Formaterer et tal som engelsk talform eller procent; returnerer 'n/a' for ikke-tal."""
    if not _er_tal(x):
        return "n/a"
    return f"{x * 100:.{dec}f}%" if pct else f"{x:,.{dec}f}"


def rens_dobbelt_info(note_tekst: str) -> str:
    """Fjerner indlejret info-ikon i en gate.note, når linjen selv præfikses med '- ℹ️ '."""
    return re.sub(r"\s*ℹ️\s*", " ", str(note_tekst or "")).strip()


def _udtraek_tags(tekst: str) -> list[str]:
    tags = [f"[{m.group(1).strip()}]" for m in _REGELTAG_RE.finditer(str(tekst or ""))]
    return [t for t in tags if t.lower() != "[politik]"]


def _advarsel_loft(adv: str, max_rating: str) -> str | None:
    if str(max_rating or "").upper() in ("", "BUY", "N/A"):
        return None
    lav = adv.lower()
    if any(neg in lav for neg in ("intet rating-loft", "uden rating-loft",
                                  "andre regler kan stadig sætte rating-loftet")):
        return None
    if "hold / speculative" in lav and any(k in lav for k in ("rating maks.", "rating-loft")):
        return "HOLD / SPECULATIVE"
    if any(k in lav for k in ("rating maks. hold", "rating-loft hold", "rating-loftet er hold",
                              "[rating-loft: hold]", "motoren holder dommen på hold",
                              "angiv 'eps_basis_note'")):
        return "HOLD"
    m_tag = re.search(r"\[rating-loft:\s*([^\]]+)\]", adv, re.I)
    if m_tag:
        return m_tag.group(1).strip().upper()
    return None


def aktive_regler_liste(res: dict) -> list[str]:
    """Deterministisk liste over aktive domsflyttende og loft-sættende regler fra gate/diagnostik."""
    metrics = (res or {}).get("metrics") or {}
    gate = (res or {}).get("gate") or {}
    diag = (res or {}).get("diagnostik") or metrics.get("_diagnostik") or {}
    max_rat = str(gate.get("max_rating") or diag.get("rating_loft") or "")
    fund, sete = [], set()

    def _tilfoej(etiket: str) -> None:
        ren = _sikker_celle(etiket)
        if ren and ren not in sete:
            sete.add(ren)
            fund.append(ren)

    for err in gate.get("errors") or []:
        tags = _udtraek_tags(err)
        _tilfoej(f"{tags[0]} (HARD STOP)" if tags else "HARD STOP")

    for adv in gate.get("warnings") or []:
        adv_loft = _advarsel_loft(adv, max_rat)
        if adv_loft:
            tags = _udtraek_tags(adv)
            tag = tags[0] if tags else "[Rating-loft]"
            _tilfoej(f"{tag} (loft {adv_loft})")

    for reg in diag.get("bindende_regler") or []:
        reg_s = str(reg).strip()
        if not reg_s:
            continue
        allerede = any(reg_s in eks for eks in sete)
        if not allerede:
            _tilfoej(reg_s)

    kt = metrics.get("koebstest") or {}
    kt_grund = kt.get("grund")
    if kt_grund in ("ikke_dokumenteret", "rating_loft", "porten_spaerret",
                    "skoen_uden_for_baand", "salg_under_hoejeste_metode",
                    "salg_paa_urealistisk_pessimisme"):
        tag = f"[Koebstest: {kt_grund}]"
        if not any(kt_grund in eks for eks in sete):
            _tilfoej(tag)

    veto = metrics.get("analytiker_veto")
    if isinstance(veto, dict) and veto.get("aktiv") is True:
        _tilfoej(f"[Analytiker-veto] ({veto.get('fra')} -> {veto.get('til')})")
    return fund


def aktive_regler_linje(res: dict) -> str:
    """Bygger rapportlinjen med aktive domsflyttende og loft-sættende regler."""
    regler = aktive_regler_liste(res)
    indhold = " · ".join(regler) if regler else "Ingen."
    return f"**Aktive domsflyttende / loft-sættende regler:** {indhold}"


def _dcf_parametre(res: dict, erstatninger=None, anker_efter=None) -> tuple:
    """Udleder faktisk anvendte (f1_g, f1_aar, f2_g, f2_aar, term_g) til Tabel A uden nye metrics-nøgler."""
    metrics = (res or {}).get("metrics") or {}
    dcf = metrics.get("dcf") or {}
    sa_efter = anker_efter if isinstance(anker_efter, dict) else {}
    sa_foer = metrics.get("skoen_anker") or {}
    skoen_v = ((res or {}).get("skoen") or {}).get("vaerdier") or {}
    mf_v = (res or {}).get("model_felter") or {}
    erst_kort = {}
    for post in (erstatninger or []):
        if isinstance(post, dict) and post.get("gruppe") and _er_tal(post.get("anker")):
            erst_kort[post["gruppe"]] = post["anker"]

    def _vaelg(gruppe: str, skoen_sti: str):
        for kand in (
            (sa_efter.get(gruppe) or {}).get("model"),
            erst_kort.get(gruppe),
            (sa_foer.get(gruppe) or {}).get("model"),
            skoen_v.get(skoen_sti),
            mf_v.get(skoen_sti),
        ):
            if _er_tal(kand):
                return float(kand)
        return None

    f1_g = _vaelg("fase1_vaekst", "dcf.phase1.growth")
    f2_g = _vaelg("fase2_vaekst", "dcf.phase2.growth")
    term_g = _vaelg("terminal_vaekst", "dcf.terminal_g")
    f1_aar = dcf.get("phase1_years_used")
    if not _er_tal(f1_aar):
        f1_aar = dcf.get("phase1_years_model")
    f2_aar = skoen_v.get("dcf.phase2.years")
    if not _er_tal(f2_aar):
        f2_aar = mf_v.get("dcf.phase2.years")
    if not _er_tal(f2_aar):
        fg = ((metrics.get("multipel_benchmark") or {}).get("fundamental_grund") or "")
        m_aar = _FASE2_AAR_RE.search(fg)
        if m_aar:
            f2_aar = int(m_aar.group(1))
    return f1_g, f1_aar, f2_g, f2_aar, term_g


def vaerdi_metoder_tabel_linjer(res: dict, erstatninger=None, anker_efter=None) -> list[str]:
    """Tabel A i rapporten: Værdiansættelsesmetoder & DCF-antagelser (kanonisk engelsk talform)."""
    metrics = (res or {}).get("metrics") or {}
    dcf = metrics.get("dcf") or {}
    ms = metrics.get("metodestatus") or {}
    dcf_ms = ms.get("dcf") or {}
    scen_ms = ms.get("scenarie") or {}
    pm = metrics.get("primaer_metode") or {}
    pm_kode = str(pm.get("metode") or "")
    pm_val = pm.get("vaerdi")

    f1_g, f1_aar, f2_g, f2_aar, term_g = _dcf_parametre(res, erstatninger=erstatninger, anker_efter=anker_efter)
    start_basis = metrics.get("dcf_cash_flow_basis") or "FCFF"
    start_flow = metrics.get("dcf_start_flow")
    nopat = (metrics.get("ttm") or {}).get("nopat")

    dcf_st = dcf_ms.get("status") or "ikke oplyst"
    if pm_kode == "dcf":
        dcf_rolle = f"Primær metode ({dcf_st}, den primaere metodes tal er {fmt_eng(pm_val)})"
    elif dcf_st == "NOT_RELIABLE":
        dcf_rolle = "NOT_RELIABLE (udeholdt: DCF)"
    elif dcf.get("pv_per_share") is None and _er_tal(dcf.get("pv_per_share_maintenance_capex")):
        dcf_rolle = f"Ikke opgjort råt ({dcf_st} på Vedligeholdelses-DCF)"
    else:
        dcf_rolle = f"{dcf_st} (krydstjek)" if _er_tal(dcf.get("pv_per_share")) else dcf_st

    if _er_tal(f1_g) and _er_tal(term_g):
        f1_s = f"Fase 1: {fmt_eng(f1_g, True)}" + (f" ({int(f1_aar)} år)" if _er_tal(f1_aar) else "")
        f2_s = f"Fase 2: {fmt_eng(f2_g, True)}" + (f" ({int(f2_aar)} år)" if _er_tal(f2_aar) else "")
        tv_s = (f", TV-andel {fmt_eng(dcf.get('terminal_value_share'), True, 0)}"
                if _er_tal(dcf.get("terminal_value_share")) else "")
        dcf_ant = (f"Start-{start_basis} {fmt_eng(start_flow)}, NOPAT {fmt_eng(nopat)} · "
                   f"{f1_s} · {f2_s} · terminal_g {fmt_eng(term_g, True)}{tv_s}")
    else:
        dcf_ant = f"Start-{start_basis} {fmt_eng(start_flow)}, NOPAT {fmt_eng(nopat)} · Ingen 3-fase DCF-blok"

    linjer = [
        "",
        "**Værdiansættelsesmetoder & DCF-antagelser:**",
        "| Metode | Værdi pr. aktie | Status / Rolle | Centrale antagelser |",
        "|---|---:|---|---|",
        (f"| 3-fase DCF | {fmt_eng(dcf.get('pv_per_share'))} | "
         f"{_sikker_celle(dcf_rolle)} | {_sikker_celle(dcf_ant)} |"),
    ]

    maint_pv = dcf.get("pv_per_share_maintenance_capex")
    if _er_tal(maint_pv) or pm_kode == "vedligeholdelses_dcf" or dcf.get("dcf_bindende_sti") == "norm":
        if pm_kode == "vedligeholdelses_dcf":
            m_rolle = f"Primær metode ({dcf_st}, den primaere metodes tal er {fmt_eng(pm_val)})"
        elif dcf.get("dcf_bindende_sti") == "norm":
            m_rolle = f"Aktiv DCF-sti ({dcf_st}, krydstjek)"
        else:
            fravalg = pm.get("vedligeholdelses_fravalg")
            m_rolle = f"Beregnet, ikke valgt: {fravalg}" if fravalg else "Beregnet (ikke valgt som DCF-sti)"
        tv_m = (f", TV-andel {fmt_eng(dcf.get('terminal_value_share_maintenance_capex'), True, 0)}"
                if _er_tal(dcf.get("terminal_value_share_maintenance_capex")) else "")
        m_ant = (f"Vækst-capex {fmt_eng(dcf.get('growth_capex'))} · "
                 f"terminal_g {fmt_eng(term_g, True)}{tv_m}")
        linjer.append(f"| Vedligeholdelses-DCF | {fmt_eng(maint_pv)} | "
                      f"{_sikker_celle(m_rolle)} | {_sikker_celle(m_ant)} |")

    turn_pv = dcf.get("pv_per_share_turnaround_path")
    if _er_tal(turn_pv):
        tv_t = fmt_eng(dcf.get("turnaround_terminal_value_share"), True, 0)
        linjer.append(f"| Vendings-DCF | {fmt_eng(turn_pv)} | Modelleret vending (oplysning) | "
                      f"År-for-år pengestrømme · TV-andel {tv_t} |")

    scen_st = scen_ms.get("status") or "ikke oplyst"
    if pm_kode in ("scenarievaerdi", "scenarieværdi"):
        s_rolle = f"Primær metode ({scen_st}, den primaere metodes tal er {fmt_eng(pm_val)})"
    elif pm_kode in ("dcf", "vedligeholdelses_dcf"):
        s_rolle = f"{scen_st} (scenarieværdien er krydstjek)"
    else:
        s_rolle = scen_st
    scenarier = metrics.get("scenarios") or {}
    base_s = scenarier.get("base") or {}
    hor = scenarier.get("horizon_years")
    hor_s = f"Horisont {int(hor)} år" if _er_tal(hor) else "Horisont n/a"
    s_ant = (f"{hor_s}, Ke {fmt_eng(metrics.get('ke'), True)} · "
             f"Base EPS {fmt_eng(base_s.get('eps'))} ({fmt_eng(base_s.get('implied_eps_cagr'), True)} p.a.) "
             f"× {fmt_eng(base_s.get('exit_multiple'), dec=1)}x (25/50/25)")
    linjer.append(f"| Scenariemodel | {fmt_eng(metrics.get('fair_pv'))} | "
                  f"{_sikker_celle(s_rolle)} | {_sikker_celle(s_ant)} |")
    linjer.append("")
    return linjer
