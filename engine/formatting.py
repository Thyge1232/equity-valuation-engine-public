"""Markdown-rapport og diagnostik uden beregningslogik.
Input er resultat og model; output er markdown-tekst og diagnose-dict."""
from __future__ import annotations

import copy
import math

from engine.config import (
    ENGINE_SPAERRET, LOFT_RANG, STOP_TEKST, _INGEN_KVITTERING, fmt, fmt_da, mindste_mos, num
)
from engine.gates import _koebsgraelse, _regeltag, officiel_dom
from engine.report_tables import (
    aktive_regler_linje as _aktive_regler_linje, rens_dobbelt_info as _rens_dobbelt_info,
    vaerdi_metoder_tabel_linjer as _vaerdi_metoder_tabel_linjer
)


def _ppa_trin75_linje(t):
    """Viser PPA-amortisering og materiel D&A i rapporten, kun når PPA > 0."""
    ppa = t.get("ppa_amortization")
    if not (num(ppa) and ppa > 0):
        return None
    da_mat, da_tot = t.get("da_materiel"), t.get("da")
    inc = num(da_tot) and num(da_mat) and abs(da_tot - da_mat) > 1e-6
    return (f"| PPA-amortisering (ppa_amortization) / materiel D&A (da_materiel) | "
            f"{fmt(ppa)} ({'inkl.' if inc else 'ekskl.'} i D&A) / {fmt(da_mat)} |")


def _analytiker_veto_linje(M: dict, _ed):
    """Formaterer aktivt eller afvist analytiker-veto til headeren."""
    _av = M.get("analytiker_veto")
    if not isinstance(_av, dict):
        return None
    if _av.get("aktiv") is True:
        return (f"**Analytiker-veto (nedgradering):** {_av.get('fra')} → {_av.get('til')} "
                f"({_av.get('dato')}) — Tese: {_av.get('tese')} | "
                f"Falsifikation: {_av.get('falsifikation')}")
    return (f"**Analytiker-veto (IGNoreret / udløbet):** afvist ({_av.get('afvist_grund')}) "
            f"— motorens dom {_ed or 'n/a'} gælder uændret")


_GRUND_TEKST = {
    "kurs_over_koebsgraelse": "kursen er over købsgrænsen",
    "alle_betingelser_opfyldt": "kursen er under købsgrænsen og alle krav er opfyldt",
    "ikke_dokumenteret": "utilstrækkelig kildedækning",
    "skoen_uden_for_baand": "et skøn ligger uden for båndet",
    "salg_under_hoejeste_metode": "over salgsgrænsen, men under højeste metode",
    "salg_paa_urealistisk_pessimisme": "salgsgulv aktivt",
}


def _kort_konklusion_linjer(M: dict, G: dict) -> list[str]:
    """Laver et kort beslutningskort øverst i rapporten, så anbefaling og kurs hurtigt kan aflæses."""
    _ed = M.get("engine_decision")
    _fd = M.get("final_decision")
    _anb = _fd or _ed or G.get("max_rating") or "n/a"
    _ikon = "⛔ " if G.get("verdict") == "HARD STOP" else "✅ "
    linjer = [
        "| | |",
        "|---|---|",
        f"| **Anbefaling** | **{_anb}** (dom: {_ikon}{G['verdict']}, rating-loft: {G['max_rating']}) |",
    ]
    _spot = (M.get("market") or {}).get("spot_price")
    if num(_spot):
        linjer.append(f"| **Kurs nu** | {fmt(_spot)} |")
    _vc = M.get("vaerdi_central")
    if num(_vc):
        _mos_c = ((_vc - _spot) / _vc) if (num(_spot) and _vc > 0) else None
        _mos_txt = f" (sikkerhedsmargin {_mos_c * 100:+.2f} %)".replace("-", "−") if num(_mos_c) else ""
        linjer.append(f"| **Central værdi** | {fmt(_vc)}{_mos_txt} |")
    _vf, _vo = M.get("vaerdi_forsigtig"), M.get("vaerdi_optimistisk")
    if num(_vf) and num(_vo):
        linjer.append(f"| **Værdispænd** | {fmt(_vf)} (forsigtig) – {fmt(_vo)} (optimistisk) |")
    _kg = _koebsgraelse(M)
    _grund_kode = (M.get("koebstest") or {}).get("grund")
    _grund = _GRUND_TEKST.get(_grund_kode, "")
    if num(_kg):
        _suffix = f" *({_grund})*" if _grund else ""
        linjer.append(f"| **Købsgrænse** | {fmt(_kg)}{_suffix} |")
    elif _grund:
        linjer.append(f"| **Begrundelse** | {_grund} |")
    linjer.append("")
    return linjer


def to_markdown(res: dict) -> str:
    """Renderer resultatet som markdown-rapport og returnerer teksten.
    Læser kun resultatets metrics/gate og ændrer intet."""
    M, G = res["metrics"], res["gate"]
    L = [f"## INTEGRITETSPORT (maskinoutput fra motoren – Spor {M['track']})", ""]
    L.extend(_kort_konklusion_linjer(M, G))
    _har_rating = bool(str(M.get("formal_rating") or "").strip())
    _dom_linje = f"**Dom:** {'⛔ ' if G['verdict']=='HARD STOP' else '✅ '}{G['verdict']} | **Rating-loft:** {G['max_rating']}"
    if _har_rating or M.get("analytiker_veto") is not None:
        _dom_linje += f" | **Angivet rating:** {M.get('formal_rating') or 'n/a'}"
    L.append(_dom_linje)
    _cp = M.get("case_profil") or {}
    if _cp.get("case"):
        L.append(f"**Case-profil:** {_cp['case']} | **Grundlag:** {_cp.get('grundlag') or 'ikke angivet'}")
    # 'engine_decision' findes kun, når afgoer_dom() er kørt (ikke i run()).
    _ed = M.get("engine_decision")
    _fd = M.get("final_decision")
    if _ed is None and "engine_decision" in M:
        _ed_linje = (f"**Motorens beslutning:** ingen aktiv engine decision i dette spor "
                     f"(Spor {M.get('track') or '?'}: husets koebspolitik er ikke bygget her)")
        if _har_rating:
            _ed_linje += f" | **Analytikerens syn:** {M.get('formal_rating')} (ikke-bindende)"
        L.append(_ed_linje)
    elif _ed:
        if not _har_rating:
            L.append(f"**Motorens beslutning:** {_ed} | **Endelig beslutning:** {_fd or _ed}")
        else:
            _ed_linje = (f"**Motorens beslutning:** {_ed} | **Analytikerens syn:** "
                         f"{M.get('formal_rating')} (ikke-bindende)")
            if _fd and _fd != _ed:
                _ed_linje += f" | **Endelig beslutning:** {_fd}"
            L.append(_ed_linje)
        _ru = M.get("rating_uenighed") or {}
        if _ru.get("retning"):
            if _ed == "SELL":
                L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, "
                         f"motoren siger {_ed} (retning {_ru['retning']:+d}) - motoren fraråder et "
                         f"køb ved denne kurs: kursen ligger over motorens salgsgrænse "
                         f"(centralværdien × (1 + kravet)), så sikkerhedsmarginen er negativ.")
            elif (M.get("koebstest") or {}).get("grund") == "ikke_dokumenteret":
                L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                         f"siger {_ed} (retning {_ru['retning']:+d}) - motoren kan hverken købe eller "
                         f"sælge på et grundlag, der ikke er dokumenteret nok; se kildekravet herunder.")
            elif _ed == ENGINE_SPAERRET:
                L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                         f"siger {_ed} (retning {_ru['retning']:+d}) - porten spaerrer for et koeb: "
                         f"der er en fejl i grundlaget, som skal rettes, foer et koeb kan tages "
                         f"stilling til.")
            elif (M.get("koebstest") or {}).get("grund") == "skoen_uden_for_baand":
                L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                         f"siger {_ed} (retning {_ru['retning']:+d}) - et skøn ligger uden for det "
                         f"bånd, data kan bære, så motoren kan hverken købe eller sælge; se "
                         f"Anker-noten herunder.")
            elif _ed == "BUY" and (M.get("koebstest") or {}).get("grund") == "alle_betingelser_opfyldt":
                L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                         f"siger {_ed} (retning {_ru['retning']:+d}) - kursen ligger under motorens "
                         f"koebskurs (den laveste af central x (1 - kravet) og den forsigtige vaerdi), "
                         f"og alle koebstestens betingelser er "
                         f"opfyldt, så motoren køber, mens analytikeren er mere forsigtig.")
            else:
                _kt_u = M.get("koebstest") or {}
                _k_u, _g_u = _kt_u.get("kurs"), _kt_u.get("koebsgraelse")
                if num(_k_u) and num(_g_u) and _k_u - _g_u < 0:
                    L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                             f"siger {_ed} (retning {_ru['retning']:+d}) - kursen ligger under motorens "
                             f"koebskurs (den laveste af central x (1 - kravet) og den forsigtige vaerdi), "
                             f"men koebstestens oevrige betingelser "
                             f"er ikke opfyldt (grund: {_kt_u.get('grund') or 'n/a'}).")
                else:
                    L.append(f"- ℹ️ **Uenighed:** analytikeren siger {_ru.get('analyst') or 'n/a'}, motoren "
                             f"siger {_ed} (retning {_ru['retning']:+d}) - kursen ligger over motorens koebskurs "
                             f"(den laveste af central x (1 - kravet) og den forsigtige vaerdi), saa "
                             f"der er intet koeb at tage stilling til.")
        _kt = M.get("koebstest") or {}
        if _kt.get("grund") == "ikke_dokumenteret":
            _kk = _kt.get("kildekrav") or {}
            if not _kk.get("kvittering_findes"):
                _hvorfor = "der findes ingen kildekvittering"
            else:
                _dele = []
                if "andel_bevist" in (_kk.get("mangler") or []):
                    _a = _kk.get("andel_bevist")
                    _dele.append((f"kun {_a:.0%}" if num(_a) else "en ukendt andel")
                                 + f" af tallene er bevist mod regnskabet (kravet er {_kk.get('krav'):.0%})")
                if "kritiske_ubeviste" in (_kk.get("mangler") or []):
                    _kr = _kk.get("kritiske_ubeviste")
                    _dele.append((f"{len(_kr)} kritisk{'e' if len(_kr) != 1 else ''} tal er ikke bevist")
                                 if isinstance(_kr, list) else "de kritiske tals dokumentation er ikke oplyst")
                _hvorfor = " og ".join(_dele)
            L.append(f"- ℹ️ **Kildekrav:** motoren ville sige {_kt.get('oprindelig_beslutning')}, men "
                     f"{_hvorfor}. Et køb og et salg kræver begge dokumenterede tal, så svaret er HOLD.")
        elif _kt.get("grund") == "salg_under_hoejeste_metode":
            L.append("- ℹ️ **Salgsspejlet:** kursen ligger under den højeste metodes værdi - salget "
                     "hviler på den laveste.")
        elif _kt.get("grund") == "salg_paa_urealistisk_pessimisme":
            L.append("- ℹ️ **Salgsgulvet:** " + "; ".join(_kt.get("salgsgulv") or []))
        elif _kt.get("grund") == "skoen_uden_for_baand":
            L.append("- ℹ️ **Anker:** et skøn ligger uden for det bånd, data kan bære.")
    _av_linje = _analytiker_veto_linje(M, _ed)
    if _av_linje:
        L.append(_av_linje)
    L.append("")
    if G["verdict"] == "HARD STOP" and "rf" not in M:
        L.append("**Inputvalidering fejlede - ingen beregning udført:**")
        L += [f"- ❌ {e}" for e in G["errors"]]
        # STOP_TEKST skrives for ENHVER stoppet beregning.
        L += ["", STOP_TEKST]
        return "\n".join(L)
    if M["track"] == "I":
        t, b, mk, rv, rd = M["ttm"], M["balance"], M["market"], M["returns"], M["reverse_dcf"]
        L += ["| Nøgletal | Værdi |", "|---|---:|",
              f"| Rf ({M['currency']}) / Ke / WACC | {fmt(M['rf'],True)} / {fmt(M['ke'],True)} / {fmt(M['wacc'],True)}"
              + (f" (bruttovægtet {fmt(M['wacc_gross_weights'],True)}, gulvet ved Ke pga. nettokasse)" if M["wacc_floored_at_ke"]
                 else f" (bruttovægtet {fmt(M['wacc_gross_weights'],True)}, vægtet med nettofinansieringskravet)"
                 if (num(M.get("wacc_gross_weights")) and num(M.get("wacc"))
                     and abs(M["wacc_gross_weights"] - M["wacc"]) > 1e-12) else "") + " |",
              f"| Skat: t_eff (NOPAT) / t_shield (WACC) | {fmt(M['t_eff'],True)} / {fmt(M['t_shield'],True)} |",
              f"| TTM-grundlag / SBC-behandling | {M['ttm_basis']} / {M['sbc_treatment'] or 'ikke valgt (SBC trukket fra pengestrømmen)'} |",
              f"| TTM omsætning / Core EBIT / NOPAT | {fmt(t.get('revenue'))} / {fmt(t['ebit_core'])} / {fmt(t['nopat'])} |",
              f"| TTM CFO / Capex / FCF (rapporteret) | {fmt(t.get('cfo'))} / {fmt(t['capex_abs'])} / {fmt(t['fcf_reported'])} |",
              f"| FCFF / FCFF efter SBC | {fmt(t['fcff'])} / {fmt(t['fcff_after_sbc'])} |",
              f"| Capex-intensitet | {fmt(t['capex_intensity'],True)} |"]
        _ppa_linje = _ppa_trin75_linje(t)
        if _ppa_linje:
            L.append(_ppa_linje)
        L += [
              f"| Driftsbuffer / overskudskasse / nettogæld | {fmt(b['operating_cash_buffer'])} / {fmt(b['surplus_cash'])} / {fmt(b['net_debt'])} |",
              f"| Markedsværdi (diluted) / EV | {fmt(mk['market_cap'])} / {fmt(mk['ev'])} |",
              f"| EPS TTM / P/E (rapporteret) | {fmt(mk['eps_ttm'])} / {fmt(mk['pe_ttm'])}x |",
              # Kernen skal stå ved siden af det rapporterede; læses kun det ene, kan en post uden for
              # driften bære hele multiplen.
              f"| EPS TTM / P/E (kerne: Core EBIT − nettorente, beskattet) | {fmt(mk['eps_core'])} / "
              + (f"{fmt(mk['pe_core'])}x |" if num(mk.get("pe_core")) and mk["pe_core"] > 0
                 else "n/a (kernen er ≤ 0) |")]
        if mk.get("pe_illusion") is not None:
            L.append(f"| P/E-illusion (rapporteret mod kerne, positiv = driften er dyrere) | "
                     f"{fmt(mk['pe_illusion'], True)} |")
        L += [              f"| Grundlag for scenariernes vækst | {mk.get('eps_basis_used') or 'intet - kernen er ≤ 0, vækst kan ikke efterprøves'} |",
              f"| Investeret kapital / ROIC / Tangible ROIC | {fmt(b['invested_capital'])} / {fmt(rv['roic'],True)} / {fmt(rv['roic_tangible'],True)} |",
              f"| Moat spread (ROIC − WACC) | {fmt(rv['moat_spread'],True)} |"]
        _rd = rv.get("rd_adjusted")
        if _rd is not None:
            L.append(f"| R&D-justeret ROIC [heuristik, N={_rd['n_years']} år] | "
                     f"{fmt(_rd['roic_rd_adjusted'],True)} (justeret kapitalbase "
                     f"{fmt(_rd['invested_capital_rd_adjusted'])}; GAAP-ROIC {fmt(rv['roic'],True)}) |")
        L += [
              (f"| Goodwill+immaterielle/EK | {fmt(b['goodwill_pct_of_equity'],True,1)} |"
               if b.get("goodwill_med_immaterielle")
               else f"| Goodwill / egenkapital | {fmt(b['goodwill_pct_of_equity'],True,1)} |"),
              f"| FCFF-yield på EV (før / efter SBC) | {fmt(mk['fcff_yield_on_ev'],True)} / {fmt(mk['fcff_after_sbc_yield_on_ev'],True)} |"]
        if t.get("owner_earnings") is not None:
            L.append(f"| Owner Earnings (CFO − vedligeholdelses-capex [skøn] − SBC) | "
                     f"{fmt(t['owner_earnings'])} (yield på børsværdi "
                     f"{fmt(mk['owner_earnings_yield'],True)}; mod rapporteret FCF efter SBC "
                     f"{fmt(t['fcf_reported_after_sbc'])}) |")
        _IKKE_REK = "NOT AVAILABLE / NOT RECONSTRUCTIBLE"
        L += [
              (f"| Krævet vækst i {rd['required_growth_horizon_years']} år (terminal låst) | "
               f"{fmt(rd['required_growth_5y'],True)}"
               + (f" / renset for vækst-capex {fmt(rd['required_growth_5y_cycle_adjusted'],True)} |"
                  if rd.get("required_growth_5y_cycle_adjusted") is not None else
                  f" / renset for vækst-capex: {_IKKE_REK} (intet vækst-capex erklæret) |")
               if rd.get("required_growth_5y") is not None else
               "| Krævet vækst (terminal låst) | ikke beregnelig (pengestrøm ≤ 0) |"),
              f"| Reverse DCF g (FCFF / efter SBC) vs Rf | {fmt(rd['g_fcff'],True)} / {fmt(rd['g_fcff_after_sbc'],True)} vs {fmt(rd['rf'],True)} |",
              (f"| Reverse DCF g renset for vækst-capex | {fmt(rd['g_after_sbc_cycle_adjusted'],True)} "
               f"(vækst-capex {fmt(M['dcf']['growth_capex'])}) |"
               if rd.get("g_after_sbc_cycle_adjusted") is not None else
               f"| Reverse DCF g renset for vækst-capex | {_IKKE_REK} - intet vækst-capex erklæret |"),
              f"| Diskonteringsfaktor (1+Ke)^t, ved årets udgang | {fmt(M['scenarios']['discount_factor'],dec=4)} (t = {M['scenarios']['horizon_years']}) |"]
        L += ["", "| Scenarie | Sandsynlighed | EPS | EPS-vækst p.a. | Indtjeningsvækst p.a. | Exit-multipel | Fremtidig kurs | PV i dag | Vægtet PV |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for n in ("bull", "base", "bear"):
            s = M["scenarios"][n]
            L.append(f"| {n.title()} | {fmt(s['probability'],True,0)} | {fmt(s['eps'])} | {fmt(s.get('implied_eps_cagr'),True)} | "
                     f"{fmt(s.get('implied_earnings_cagr'),True)} | {fmt(s['exit_multiple'],dec=1)}x | "
                     f"{fmt(s['future_price'])} | {fmt(s['pv'])} | {fmt(s['weighted_pv'])} |")
        # Etiketten bærer '(Scenarier)': den bindende værdi kan være et andet tal end
        # scenariesummen.
        L.append(f"| **Fair PV (Scenarier)** | 100 % | | | | | | | **{fmt(M['fair_pv'])}** |")
        if M.get("bear_flat_earnings_reference_pv") is not None:
            L += ["", f"Referencepunkt: med *flad* nettoindtjening og samme Bear-multipel ville Bear-PV være "
                      f"**{fmt(M['bear_flat_earnings_reference_pv'])}** mod {fmt(M['scenarios']['bear']['pv'])} i modellen."]
        # Linjen navngiver det tal, marginen er regnet på; præfikset '**Margin of Safety**' er
        # uændret.
        _mos_paa = ("Fair PV" if M["fair_pv_effective"] == M["fair_pv"]
                    else f"bindende værdi {fmt(M['fair_pv_effective'])}")
        eff = "" if M["fair_pv_effective"] == M["fair_pv"] else f" (bindende værdi: {fmt(M['fair_pv_effective'])})"
        _bl_txt = (f" | Buy limit {fmt(M['buy_limit'])} ⇒ MoS {fmt(M['buy_limit_implied_mos'],True)}"
                   if M.get("buy_limit") is not None else "")
        L += ["", f"**Margin of Safety** = ({_mos_paa} − kurs) / {_mos_paa} = **{fmt(M['margin_of_safety'],True)}**{eff} "
                  f"(Base-case: {fmt(M['margin_of_safety_base'],True)}) | Risk/Reward {fmt(M['risk_reward'])}{_bl_txt}"]
        _mm = M.get("metode_marginer") or {}
        if num(_mm.get("afstand")) and num(_mm.get("graense")) and _mm["afstand"] > _mm["graense"]:
            _mmd, _mms = _mm.get("dcf") or {}, _mm.get("scenarie") or {}
            L.append(f"**Sikkerhedsmargin på begge metoder** — uenigheden mellem dem er "
                     f"{fmt(_mm['afstand'],True)} af den neutrale nævner (V1+V2)/2, altså over "
                     f"{fmt(_mm['graense'],True,0)}: DCF-metoden {fmt(_mmd.get('vaerdi'))} ⇒ MoS "
                     f"{fmt(_mmd.get('mos'),True)} | scenarieværdien {fmt(_mms.get('vaerdi'))} ⇒ MoS "
                     f"{fmt(_mms.get('mos'),True)}. Den bindende værdi er "
                     f"{fmt(M['fair_pv_effective'])} (MoS {fmt(M['margin_of_safety'],True)}); købsdommen "
                     f"læser den centrale og den forsigtige værdi, salgsprøven den centrale og den "
                     f"optimistiske; begge tal står her, fordi et metodevalg ikke må "
                     f"skjule, hvor langt den anden metode ligger derfra.")
        if M.get("vaerdi_central") is not None:
            _pmo = M.get("primaer_metode") or {}
            _pmt = f" Primær metode: {_pmo.get('metode')} {fmt(_pmo.get('vaerdi'))}." if _pmo else ""
            _ms = M.get("metodestatus") or {}
            _d, _s = _ms.get("dcf") or {}, _ms.get("scenarie") or {}
            _status = (f"Metodestatus: DCF {_d.get('status') or 'ikke oplyst'}"
                       + (f" ({_d['grundlag']})" if _d.get("grundlag") else "")
                       + f" | scenarieværdi {_s.get('status') or 'ikke oplyst'}"
                       + (f" ({_s['grundlag']})" if _s.get("grundlag") else "") + ".")
            # Tallene i dansk form (fmt_da).
            L.append(f"**Tre værdier:** forsigtig {fmt_da(M['vaerdi_forsigtig'])} "
                     f"(MoS {fmt_da(M.get('margin_of_safety_forsigtig'),True)}) "
                     f"| central {fmt_da(M['vaerdi_central'])} (MoS {fmt_da(M.get('margin_of_safety_central'),True)}) "
                     f"| optimistisk {fmt_da(M['vaerdi_optimistisk'])}. {_status}{_pmt}")
            L.extend(_vaerdi_metoder_tabel_linjer(
                res, erstatninger=M.get("skoen_erstatninger"),
                anker_efter=M.get("skoen_anker_efter_erstatning")))
        _mfg = res.get("model_forklaringsgab") or {}
        if _mfg.get("kurs_over_bull"):
            L.append(f"**Kursen ligger over modellens eget Bull-scenarie ({fmt(_mfg.get('forhold'))}×)** — modellen forklarer ikke kursen; dommen er uændret.")
        if _mfg.get("metoder_uenige"):
            L.append(f"**De to værdimetoder er uenige med faktor {fmt(_mfg.get('metodespaend'))}× (forsigtig {fmt(M.get('vaerdi_forsigtig'))}, optimistisk {fmt(M.get('vaerdi_optimistisk'))})** — dommen siger ikke, at kursen er rimelig; den er uændret.")
        _bf = res.get("beta_foelsomhed") or {}
        if _bf.get("dom_afhaenger_af_beta"):
            _bu = _bf.get("bottom_up") or {}
            _rg = _bf.get("regression") or {}
            L.append(f"**Dommen afhænger af betavalget:** bottom-up β "
                     f"{fmt(_bf.get('beta_bottom_up'))} → dom {_bu.get('dom')}; regression β "
                     f"{fmt(_bf.get('beta_regression'))} → dom {_rg.get('dom')}. Flytter: "
                     f"{', '.join(_bf.get('hvad_flytter') or [])}.")
        # Marginen dividerer med værdien og kan gå forbi -800 %; faldet fra kursen har en bund
        # ved -100 %. Begge skal stå, da marginen afgør et køb.
        if M.get("fald_til_fair_value") is not None:
            _f = M["fald_til_fair_value"]
            _retning = "falde" if _f < 0 else "stige"
            L.append(f"**Samme forhold set fra kursen:** kursen skal {_retning} "
                     f"**{fmt(abs(_f),True)}** for at naa den bindende værdi "
                     f"{fmt(M['fair_pv_effective'])} (kurs/værdi "
                     f"{fmt(M['market']['spot_price'] / M['fair_pv_effective'] if M['fair_pv_effective'] else None)}×). "
                     f"Marginen ovenfor divideres med værdien og har ingen bund nedad; dette tal "
                     f"divideres med kursen og kan aldrig komme under −100 %.")
        if M["dcf"].get("pv_per_share_turnaround_path") is not None:
            L.append(f"**Modelleret vending (år-for-år pengestrømme, diskonteret med WACC):** "
                     f"{fmt(M['dcf']['pv_per_share_turnaround_path'])} pr. aktie, terminalværdi "
                     f"{fmt(M['dcf']['turnaround_terminal_value_share'],True,0)} af værdien. "
                     f"Rating-loftet står uændret - en modelleret vending kan efterprøves, men "
                     f"ophæver ikke den institutionelle regel.")
        if M["dcf"]["pv_per_share"] is not None:
            L.append(f"**3-fase DCF ({M['dcf_cash_flow_basis']}, diskonteret med WACC):** {fmt(M['dcf']['pv_per_share'])} pr. aktie, "
                     f"terminalværdi {fmt(M['dcf']['terminal_value_share'],True,0)} af værdien.")
        if M["dcf"]["sensitivity_wacc_x_g"]:
            L += ["", f"**Sensitivitet — pengestrøm: {M['dcf'].get('sensitivity_basis')}:**",
                  "| WACC \\ g | −1 %-pt | basis | +1 %-pt |", "|---|---:|---:|---:|"]
            for row in M["dcf"]["sensitivity_wacc_x_g"]:
                L.append(f"| {fmt(row['wacc'],True)} | " + " | ".join(fmt(v) for v in row["values_by_g"]) + " |")
        if M["dcf"].get("sensitivity_rf"):
            L += ["", "**Rentefølsomhed — fair value ved Rf ±1 %-pt (Ke og WACC regnet om gennem de samme vægte):**",
                  "| Rf | Ke | WACC | Fair value |", "|---|---:|---:|---:|"]
            for row in M["dcf"]["sensitivity_rf"]:
                L.append(f"| {fmt(row['rf'],True)} | {fmt(row['ke'],True)} | {fmt(row['wacc'],True)} | {fmt(row['value'])} |")
        rk = M["risk"]
        pen = f" + strafpoint {rk['penalty']:.1f}" if (rk.get("penalty") or 0) > 0 else ""
        L.append(f"**Risikoprofil:** regnskab {rk['accounting']} + balance {rk['balance']} + struktur {rk['structural']} "
                 f"= basis {fmt(rk['base_total'],dec=1)} / 15,0{pen} ⇒ **samlet belastning {fmt(rk['total'],dec=1)}** (loft 11,0)")
    L += ["", _aktive_regler_linje(res), "",
          "**Kontrolpunkter** (❌ = HARD STOP, ⚠️ = skal adresseres i teksten, [Politik] = institutionel regel, ikke matematik):"]
    L += ([f"- ❌ {e}" for e in G["errors"]] + [f"- ⚠️ {w}" for w in G["warnings"]]
          + [f"- ℹ️ {_rens_dobbelt_info(n)}" for n in G["notes"]])
    if not G["errors"] and not G["warnings"]:
        L.append("- ✅ Ingen brud eller advarsler.")
    return "\n".join(L)


def diagnostik(res: dict, model: dict, kvittering=_INGEN_KVITTERING) -> dict:
    """Beregner købskurs, bindende regler og handlingspunkter efter dommen.
    Returnerer et diagnose-dict uden at påvirke ratingen."""
    M, g = res.get("metrics") or {}, res.get("gate") or {}
    fpv = M.get("fair_pv_effective")
    if not num(fpv):
        fpv = M.get("fair_pv")
    krav = M.get("required_mos_applied")
    if not num(krav):
        krav = mindste_mos((M.get("risk") or {}).get("total"))
    kurs = M.get("market", {}).get("spot_price") or model.get("spot_price")
    ud = {"fair_vaerdi": fpv, "kraevet_margin": krav, "kurs": kurs,
          "koebskurs": None, "afstand_til_koebskurs": None,
          "bindende_regler": [], "hvad_skal_aendres": []}
    _graense = _koebsgraelse(M)
    if _graense is not None and _graense > 0:
        ud["koebskurs"] = math.floor(_graense * 100) / 100
        if num(kurs) and kurs > 0:
            ud["afstand_til_koebskurs"] = round(ud["koebskurs"] / kurs - 1, 4)

    if ud["koebskurs"] and ud["koebskurs"] > 0:
        # Prøven går den officielle vej, og købskursen findes ved gentagelse, fordi
        # WACC og spot-multiplen flytter sig med kursen. Hverken rating eller grænse indsættes.
        _kk = ud["koebskurs"]
        p = {}
        for _ in range(5):
            proeve = copy.deepcopy(model)
            proeve.pop("formal_rating", None)
            proeve["spot_price"] = _kk
            _pv = proeve.setdefault("valuation", {})
            _pv.pop("buy_limit", None)
            # Spot-multiplen skal foelge kursfaldet, saa proeven ikke faar et falsk [EPS-grundlag]-loft.
            if num(kurs) and kurs > 0 and num(_pv.get("spot_multiple")):
                _pv["spot_multiple"] = _pv["spot_multiple"] * (_kk / kurs)
            try:
                p, _ = officiel_dom(proeve, kvittering)
            except Exception as ex:                               # noqa: BLE001
                ud["bindende_regler"].append(f"[Proeven kunne ikke koeres: {type(ex).__name__}]")
                p = {}
                break
            _gr = [x for x in (_koebsgraelse(p.get("metrics") or {}),) if x is not None]
            _lav = min(_gr) if _gr else None
            if _lav is None or _lav >= _kk:
                break
            _ny = math.floor(_lav * 100) / 100
            if _ny == _kk:
                break
            _kk = _ny
        ud["koebskurs"] = _kk
        if num(kurs) and kurs > 0:
            ud["afstand_til_koebskurs"] = round(_kk / kurs - 1, 4)
        if p:
            for e in (p.get("gate") or {}).get("errors") or []:
                if "[Koebsgraense]" in e or "Margin of Safety" in e:
                    continue
                ud["bindende_regler"].append(_regeltag(e))
                ud["hvad_skal_aendres"].append(e)
            for w in (p.get("gate") or {}).get("warnings") or []:
                if w.startswith("[Kildedækning]"):
                    ud["bindende_regler"].append("[Kildedækning]")
                    ud["hvad_skal_aendres"].append(w)
            # Et loft, der foerst binder ved koebskurs, skal navngives med sin regel.
            _mr_kk = (p.get("gate") or {}).get("max_rating")
            if ((p.get("metrics") or {}).get("engine_decision") != "BUY"
                    and LOFT_RANG.get(str(_mr_kk or ""), 0) > LOFT_RANG["BUY"]):
                for w in (p.get("gate") or {}).get("warnings") or []:
                    _w = w.lower()
                    if not any(x in _w for x in (f"[rating-loft: {str(_mr_kk).lower()}]",
                                                 "rating maks. hold", "rating-loftet er hold",
                                                 "angiv 'eps_basis_note'")):
                        continue
                    ud["bindende_regler"].append(
                        _regeltag(w) if w.startswith("[") else f"[Rating-loft: {_mr_kk}]")
                    ud["hvad_skal_aendres"].append(w)
            # Er proevens dom ikke BUY, navngives den regel, der holder den tilbage.
            _grund = ((p.get("metrics") or {}).get("koebstest") or {}).get("grund")
            if (p.get("metrics") or {}).get("engine_decision") != "BUY" and _grund:
                ud["bindende_regler"].append(f"[Koebstest: {_grund}]")
                ud["hvad_skal_aendres"].append(
                    f"Proeven ved koebskursen {_kk:,.2f} gav ikke BUY: {_grund}.")
    ud["bindende_regler"] = sorted(set(ud["bindende_regler"]))
    # Marginen bindes først: står kursen over købskursen, er marginen altid den første
    # bindende regel.
    if num(ud["afstand_til_koebskurs"]) and ud["afstand_til_koebskurs"] < 0:
        ud["bindende_regler"].insert(0, "[Sikkerhedsmargin]")
        ud["hvad_skal_aendres"].insert(
            0, f"Kursen {kurs:,.2f} skal falde {abs(ud['afstand_til_koebskurs']):.1%} til "
               f"{ud['koebskurs']:,.2f}, foer baade kravet paa {krav:.0%} mod den centrale vaerdi og "
               f"den forsigtige vaerdi er opfyldt.")
    ud["foerste_bindende"] = ud["bindende_regler"][0] if ud["bindende_regler"] else None
    ud["rating_loft"] = g.get("max_rating")
    return ud
