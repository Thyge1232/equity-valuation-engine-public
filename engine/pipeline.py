"""Pipeline: 8-trins Spor I-flow, run() og officiel evaluering af en modelfil.
Input er en modeldict eller -fil; output er resultatet med metrics, gate og diagnostik."""
from __future__ import annotations

import json
import math
import os
from datetime import date

from engine.anchoring import laes_skoen_begrundelse, skoen_anker
from engine.config import (
    BENCHMARK_RF, ENGINE_VERSION, ERP_HUS_DATO, ERP_HUS_KILDE, MODEL_STI_NOEGLE, POLICY,
    POLICY_AENDRING, POLICY_VERSION, SKOEN_EPS_KILDE_NOEGLE, case_profil, normaliser_rating, num,
    rf_proveniens, safe_div, strengeste, uden_tomme_blokke
)
from engine.estimates import SKOEN_BEGRUNDELSE_GRUPPER, _konsensus_hold_loft, _skoen_anker_ukendt
from engine.formatting import diagnostik
from engine.gates import _koebsgraelse, laes_kvittering, officiel_dom
from engine.helpers import FLERFASET_AAR
from engine.history import (
    forrige_koersel, model_talfelter, skoen_aendringer, skoen_fra_model, uskrevne_skoen
)
from engine.plausibility import plausibilitet
from engine.provenance import (
    beta_foelsomhed_beregn, fire_modulstatusser, git_head, kerne_finansposter_beregn,
    kilde_identitet, markedsdata, model_forklaringsgab_beregn, naer_graense_markoer, semantik,
    vaerdiansaettelsens_art
)
from engine.spor1.balance_kapital import _rt1_balance_kapital
from engine.spor1.dcf_3fase import _rt1_dcf_3fase
from engine.spor1.dual_valuation import _rt1_dual_valuation
from engine.spor1.indgang_skat import _rt1_indgang_skat
from engine.spor1.scenarier import _rt1_scenarier
from engine.spor1.tre_vaerdier_kontroller import _rt1_tre_vaerdier_kontroller
from engine.spor1.vaekst_loft import _rt1_vaekst_loft
from engine.spor1.vending_gate_port import _rt1_vending_gate_port
from engine.validation import _valuta_kode, entity_gate, validate_track_1


def evaluate_model_file(model_sti: str) -> dict:
    """Den ENESTE vej til et officielt resultat: beregning + kildeport + dom. run() er den
    rene matematik; kommandolinjen og rapportkontrollen går begge her igennem."""
    with open(model_sti, encoding="utf-8") as f:
        model = json.load(f)
    # Modellens sti gives i dens dict under en nøgle, så reglen om den målte
    # investeringscyklus kan finde regnskabshistorik_<TIC>.json; uden stien tier reglen.
    model[MODEL_STI_NOEGLE] = os.path.abspath(model_sti)
    kvit = laes_kvittering(model_sti)
    # Stabilitetsreglen og kildeporten ligger i én vej, som diagnoseproeven ogsaa kalder.
    res, _ = officiel_dom(model, kvit)
    # Spor II/III og en stoppet beregning får samme diagnose med alle grupper 'ukendt', så
    # alle 28 bærer feltet; skrevet EFTER dommen og vagtet af MODULSTATUS_DIAGNOSTIK.
    _M24D = res.setdefault("metrics", {})
    # EPS-kilden og basen uden konsensus vises i koebstest (diagnose).
    _kt24 = _M24D.get("koebstest")
    if isinstance(_kt24, dict):
        _kt24["eps_kilde"] = res.get("eps_kilde") or "model"
        _kt24["eps_uden_konsensus"] = res.get("eps_uden_konsensus")
    if "skoen_anker" not in _M24D:
        _M24D["skoen_anker"] = _skoen_anker_ukendt(
            "Spor %s eller en stoppet beregning - der er intet at ankre"
            % (str(_M24D.get("track") or "?")))

    if "skoen_stabilitet" not in _M24D:
        _M24D["skoen_stabilitet"] = {"status": "ingen alternativ"}
    # De fire statusser og valutakilden skrives HER, efter dommen, som topnøgler uden for
    # metrics (maskinblokken uberoert, ingen beslutningsregel kan læse dem).
    fire_modulstatusser(res, kvit)
    # Markøren skrives i 'metrics' (en markør PÅ en model, ikke en status OM kørslen);
    # to_markdown() læser kun navngivne felter.
    _M186 = res.setdefault("metrics", {})
    _kk186 = _koebsgraelse(_M186)
    _M186["naer_graense"] = naer_graense_markoer(
        _M186.get("margin_of_safety"), _M186.get("required_mos_applied"),
        (_M186.get("market") or {}).get("spot_price"), _M186.get("vaerdi_central"),
        koebskurs=(math.floor(_kk186 * 100) / 100
                   if (_kk186 is not None and _kk186 > 0) else None))
    # Kildeidentiteten og markedet som egne blokke UDEN FOR metrics/gate - de læses af
    # snapshottet og nedstrømslæserne, ikke af maskinblokken.
    res["kilder"] = kilde_identitet(model_sti, kvit, model)
    res["markedsdata"] = markedsdata(model, kvit)
    # EFTER dommen: diagnostikken forklarer et færdigt resultat og indgår ikke i det.
    res["diagnostik"] = diagnostik(res, model, kvit)
    # Beta-følsomheden: EFTER dommen, topnøgle uden for metrics/gate, ingen læser.
    res["beta_foelsomhed"] = beta_foelsomhed_beregn(model, res, kvit)
    # 'Modellen forklarer ikke kursen': topnøgle efter dommen, ingen læser, én linje i
    # maskinblokken når kriteriet er sandt.
    res["model_forklaringsgab"] = model_forklaringsgab_beregn(res)
    # 'Et manglende felt tæller som 0 og meldes som diagnose': topnøgle efter dommen,
    # ingen læser, ingen linje i maskinblokken.
    res["kerne_finansposter"] = kerne_finansposter_beregn(res)
    # Værdiansættelsens art og status: topnøgler efter dommen, uden for metrics, ingen læser.
    _v20e = vaerdiansaettelsens_art(res)
    res["valuation_kind"] = _v20e["kind"]
    res["valuation_status"] = _v20e["status"]
    # Plausibilitetslaget er også EFTER dommen og lever i sin egen topnøgle.
    res["plausibilitet"] = plausibilitet(model, res)
    # Skønnene SKAL med i resultatet (uden for metrics), ellers kan et ændret skøn ikke ses
    # bagefter; 'skoen_aendringer' er forskellen til seneste gemte kørsel fra en anden dag.
    res["skoen"] = skoen_fra_model(model)
    res["model_felter"] = model_talfelter(model)
    # De fire definitioner skrives i svaret, uden for metrics/gate, så ingen beslutningsregel
    # læser dem. Staar HER og uden 'return res'.
    res["semantik"] = semantik(res)
    # Snapshottet gemmes som 'engine_<TIC>.json'; giver 'model_<TIC>' intet, prøves
    # søskendenavnet, før 'ingen tidligere' meldes.
    _forrige = forrige_koersel(model_sti, ikke_dato=date.today().isoformat())
    if _forrige is None:
        _basenavn = os.path.basename(model_sti)
        if _basenavn.startswith("model_"):
            _soeskende = os.path.join(os.path.dirname(os.path.abspath(model_sti)),
                                      "engine_" + _basenavn[len("model_"):])
            if os.path.abspath(_soeskende) != os.path.abspath(model_sti):
                _forrige = forrige_koersel(_soeskende, ikke_dato=date.today().isoformat())
    if _forrige is None:
        res["skoen_aendringer"] = []
        res["skoen_uskrevne"] = []
        res["skoen_grund"] = "ingen tidligere koersel at sammenligne med"
    else:
        _foer, _navn = _forrige
        res["skoen_aendringer"] = skoen_aendringer(_foer, res)
        # Felter der flyttede sig UDEN at stå i SKOENFELTER: listens egen vagt mod et glemt skøn.
        res["skoen_uskrevne"] = uskrevne_skoen(_foer, res)
        res["skoen_grund"] = _navn
    return res


def run(model: dict) -> dict:
    """Vælger spor. Et ukendt eller manglende spor må ALDRIG falde tilbage til Spor I: sporet
    afgør, hvilke nøgletal der er gyldige, så en klassifikationsfejl ville blive et gyldigt
    resultat regnet med de forkerte begreber (fx EV og WACC på en bank)."""
    model = uden_tomme_blokke(model)
    # Klassifikationen prøves FØR rutingen: 'insurance' og ukendt/manglende stopper uden
    # beregning; konflikt mellem klassifikation og track er et stop.
    _entity_stop = entity_gate(model)
    if _entity_stop is not None:
        return _entity_stop
    raw = model.get("track")
    track = str(raw).strip().upper() if raw is not None else None
    if track not in TRACKS:
        return {"metrics": {"track": track or "mangler", "formal_rating": normaliser_rating(model.get("formal_rating"))},
                "calculation_status": "NOT_CALCULATED",
                "gate": {"verdict": "HARD STOP", "max_rating": "n/a", "warnings": [], "notes": [],
                         "errors": [f"Ukendt eller manglende spor: {raw!r}. Tilladte værdier er 'I' (driftsvirksomheder). "
                                    "Sporet gættes aldrig."]}}
    out = TRACKS[track](model)
    # En track-funktion, der når sin beregning, melder CALCULATED; de tre fatal-grene sætter
    # selv NOT_CALCULATED, og setdefault bevarer deres svar.
    out.setdefault("calculation_status", "CALCULATED")
    # Klassifikationens herkomst; noten er information og står i maskinblokken.
    _ek = model.get("entity_type_kilde")
    if not (isinstance(_ek, str) and _ek.strip()):
        out.setdefault("gate", {}).setdefault("notes", []).append(
            f"[Entity-kilde] 'entity_type' = {str(model.get('entity_type')).strip().lower()!r} er "
            "erklæret uden 'entity_type_kilde'. Klassifikationen styrer rutingen (kun 'corporate' "
            "beregnes; 'bank' og 'insurance' stopper), og uden en navngiven kilde (fil:linje eller "
            "URL) kan den ikke efterprøves. Noten flytter ingen dom.")
    # Selvbeskrivende output: engine_<TICKER>.json viser hvad, hvornår og fra hvilken motor;
    # commit-feltet skrives ved HVERT snapshot.
    _head = git_head()
    out.setdefault("metrics", {}).update({
        "engine_version": ENGINE_VERSION,
        # Policy-identiteten skrives sammen med kode-versionen, så et snapshot kan forklare en
        # adfærdsændring som POLICY og ikke som en ny beregning.
        "policy_version": POLICY_VERSION,
        "policy_aendring": POLICY_AENDRING,
        "git_commit": _head["sha"],
        "git_commit_aarsag": _head["aarsag"],
        "ticker": (model.get("ticker") or "").strip().upper() or None,
        "company": (model.get("company") or "").strip() or None,
        "analysis_date": (model.get("analysis_date") or "").strip() or None,
    })
    # Case-profilen sættes EFTER dommen og læser den kun; intet andet læser feltet, så det
    # kan ikke flytte en rating.
    out["metrics"]["case_profil"] = case_profil(model, out["metrics"], out.get("gate") or {})
    return out


def run_track_1(m: dict) -> dict:
    """Beregner Spor I for en allerede valideret model og returnerer metrics og gate.
    Valideringsfejl og manglende Rf-benchmark giver HARD STOP uden beregning."""
    errors, warnings, notes = [], [], []
    # Rating-loftet sættes her, før sporets regler: taksonomi() skriver til det fra første
    # regel. 'BUY' er 'intet loft' - den værdi strengeste() strammer fra.
    max_rating = "BUY"
    fatal = validate_track_1(m)
    if fatal:
        return {"metrics": {"track": "I", "formal_rating": normaliser_rating(m.get("formal_rating"))},
                "calculation_status": "NOT_CALCULATED",
                "gate": {"verdict": "HARD STOP", "max_rating": "n/a", "errors": fatal, "warnings": [], "notes": []}}

    ccy = m.get("currency", "USD")
    # Rf følger REGNSKABETS valuta; mangler den et benchmark og 'rf_override', er HARD STOP
    # den eneste sikre dom - motoren gætter ikke en rente.
    rf_ccy = _valuta_kode(m.get("reporting_currency")) or ccy
    if m.get("rf_override") is None and rf_ccy not in BENCHMARK_RF:
        return {"metrics": {"track": "I", "formal_rating": normaliser_rating(m.get("formal_rating"))},
                "calculation_status": "NOT_CALCULATED",
                "gate": {"verdict": "HARD STOP", "max_rating": "n/a", "errors": errors + [
                    f"Regnskabsvalutaen '{rf_ccy}' (reporting_currency) har intet fastlåst Rf-benchmark "
                    f"(macro_benchmarks.md), og 'rf_override' mangler. Rf skal følge regnskabets valuta, ikke "
                    f"kursens ('{ccy}'). Motoren gætter ikke en rente - beregningen ville være uden sandhedsværdi."],
                         "warnings": [], "notes": []}}
    indgang_res = _rt1_indgang_skat(ccy, errors, m, notes, rf_ccy, warnings)

    balance_res = _rt1_balance_kapital(indgang_res.T, indgang_res.capex, ccy, indgang_res.cfo, indgang_res.ebit_core, errors, indgang_res.interest_paid, indgang_res.is_buy, m, max_rating, indgang_res.nopat, notes, indgang_res.rev, indgang_res.rf, indgang_res.sbc, indgang_res.t_eff, indgang_res.t_shield, warnings)
    max_rating = balance_res.max_rating

    scenarier_res = _rt1_scenarier(indgang_res.T, balance_res.fx, balance_res.fx_rec, indgang_res.cap_sw, indgang_res.ebit, indgang_res.ebit_core, indgang_res.ebt, errors, balance_res.ke, m, max_rating, balance_res.moat_spread, notes, indgang_res.other_income, balance_res.price, balance_res.shares, indgang_res.t_eff, indgang_res.t_eff_substituted, warnings)
    max_rating = scenarier_res.max_rating

    dcf_res = _rt1_dcf_3fase(balance_res.base_navn, balance_res.fx, scenarier_res.fx_foer, balance_res.fx_rec, scenarier_res.orig_base_mult, balance_res.beta, indgang_res.capex, balance_res.dcf_base, balance_res.dcf_label, balance_res.erp, errors, balance_res.gross_debt, balance_res.k_pref, balance_res.kd, balance_res.ke, m, balance_res.market_cap, max_rating, balance_res.moat_spread, balance_res.nci, balance_res.net_debt, indgang_res.nopat, notes, scenarier_res.own_median_kilde, scenarier_res.own_median_mult, scenarier_res.peer_median_for_anker, balance_res.preferred, indgang_res.rf, balance_res.roic, balance_res.shares, indgang_res.t_shield, balance_res.wacc, warnings, balance_res.wd, balance_res.we, balance_res.wp, rd_adjusted=balance_res.rd_adjusted, roic_tangible=balance_res.roic_tangible)
    max_rating = dcf_res.max_rating
    vending_res = _rt1_vending_gate_port(balance_res.B, dcf_res.D, indgang_res.T, balance_res.erp_h, balance_res.fx, balance_res.fx_rec, scenarier_res.anker_anvendt, scenarier_res.bear_flat_pv, balance_res.beta, indgang_res.capex, ccy, indgang_res.da, balance_res.dcf_base, balance_res.dcf_label, dcf_res.dcf_ok, scenarier_res.eps_basis, scenarier_res.eps_basis_navn, scenarier_res.eps_core, scenarier_res.eps_ttm, balance_res.erp, errors, balance_res.fcf_sbc_reported, indgang_res.is_buy, m, max_rating, scenarier_res.mos, dcf_res.multipel_benchmark, balance_res.net_debt, notes, scenarier_res.pe_core, scenarier_res.pe_ttm, indgang_res.rating, scenarier_res.red_pa, balance_res.roic, scenarier_res.scen, balance_res.shares, scenarier_res.spot_mult, scenarier_res.t_years, dcf_res.turnaround_pv_share, dcf_res.turnaround_tv_share, balance_res.wacc, warnings, rd_adjusted=balance_res.rd_adjusted)
    max_rating = vending_res.max_rating
    vaekst_res = _rt1_vaekst_loft(balance_res.B, indgang_res.T, balance_res.fx, balance_res.fx_rec, vending_res.acc, vending_res.bal, vending_res.base_mult, dcf_res.dcf_growth_capex, indgang_res.ebit_core, balance_res.equity, errors, balance_res.ev, balance_res.fcf, balance_res.fcff, balance_res.fcff_sbc, balance_res.g_fcff, balance_res.g_fcff_sbc, balance_res.goodwill, balance_res.goodwill_pct, balance_res.goodwill_samlet, indgang_res.is_buy, m, max_rating, balance_res.moat_spread, indgang_res.nopat, notes, balance_res.rdcf, scenarier_res.red_pa, indgang_res.rev, indgang_res.rf, balance_res.roic, dcf_res.ronic_t, vending_res.salgsgulv, scenarier_res.scen, balance_res.shares, vending_res.struc, indgang_res.t_eff, balance_res.wacc, warnings, rd_adjusted=balance_res.rd_adjusted, eps_kilde=(m.get(SKOEN_EPS_KILDE_NOEGLE) or "model"))
    max_rating = vaekst_res.max_rating

    dual_res = _rt1_dual_valuation(dcf_res.D, indgang_res.T, scenarier_res.median_aar, indgang_res.capex, balance_res.dcf_base, dcf_res.dcf_growth_capex, dcf_res.dcf_pv_share, dcf_res.dcf_pv_share_norm, errors, scenarier_res.fair_pv, indgang_res.is_buy, m, max_rating, balance_res.moat_spread, scenarier_res.mos, indgang_res.nopat, notes, scenarier_res.own_median_mult, balance_res.price, dcf_res.reinvestering_afkast, dcf_res.reinvestering_kilde, dcf_res.ronic_spaend_tekst, scenarier_res.scen, dcf_res.sensitivity, dcf_res.sensitivity_basis, dcf_res.sensitivity_norm, dcf_res.terminal_tal, vending_res.turnaround_pv_share, balance_res.wacc, warnings, net_debt=balance_res.net_debt)
    max_rating = dual_res.max_rating
    # Under 5 gange indtjeningen er næsten altid et input, der gik galt - ikke et køb;
    # motoren kan ikke vide hvilket, men den kan sige det.
    kontroller_res = _rt1_tre_vaerdier_kontroller(indgang_res.T, scenarier_res.V, dual_res.dcf_metodegrundlag, dual_res.dcf_metodevaerdi, dual_res.dcf_status, dual_res.dcf_statusgrund, balance_res.fx, scenarier_res.fx_foer, balance_res.fx_rec, scenarier_res.orig_base_mult, dual_res.scen_status, dual_res.scen_statusgrund, dual_res.scenarie_effektiv, dual_res.zone_afstand, scenarier_res.anker_anvendt, vending_res.base_mult, scenarier_res.bear_flat_pv, vending_res.buybacks, balance_res.cash, dcf_res.dcf_pv_share, balance_res.debt, scenarier_res.df, indgang_res.ebit_core, scenarier_res.eps_basis, scenarier_res.eps_basis_navn, scenarier_res.eps_core, scenarier_res.eps_ttm, errors, scenarier_res.fair_pv, dual_res.fair_pv_effective, indgang_res.is_buy, m, max_rating, dual_res.mos, notes, indgang_res.other_income, balance_res.price, indgang_res.rev, indgang_res.sbc, balance_res.sbc_treatment, scenarier_res.scen, dual_res.sensitivity_basis, balance_res.shares, vaekst_res.total_rf, indgang_res.ttm_fallback, dcf_res.tv_share, dcf_res.tv_share_norm, warnings,
                                                  primaer_metode=dual_res.pm.get("metode"),
                                                  dcf_bindende_sti=dual_res.dcf_bindende_sti)
    max_rating = kontroller_res.max_rating

    metrics = {
        "track": "I", "currency": ccy, "rf": indgang_res.rf, "rf_proveniens": rf_proveniens(rf_ccy),
        "multipel_benchmark": dcf_res.multipel_benchmark,
        # Hvilken beta Ke blev regnet på, og hvor den kom fra.
        "beta": {"regression": m.get("beta"),
                 "unlevered": (balance_res.beta_bottom_up or {}).get("beta_unlevered"),
                 "target_debt_to_equity": (balance_res.beta_bottom_up or {}).get("d_e"),
                 "branche": (balance_res.beta_bottom_up or {}).get("branche"),
                 "kilde": (f"bottom-up (Damodaran, {balance_res.beta_bottom_up['kilde']}: "
                           f"\"{'Beta' if balance_res.beta_bottom_up.get('gearet') else 'Unlevered beta corrected for cash'}\")"
                           + (f" - {balance_res.beta_bottom_up['metode']}"
                              if balance_res.beta_bottom_up.get("metode") else "")
                           if balance_res.beta_bottom_up else
                           ("modellens Hamada-relevering"
                            if any("[Beta-relevering]" in _n for _n in balance_res.beta_noter) else
                            "beta_begrundelse" if str(m.get("beta_begrundelse") or "").strip()
                            else "regressionsbeta ('beta')")),
                 "brugt": balance_res.beta},
        # Hvilken ERP Ke blev regnet på, og hvor den kom fra.
        "erp": {"anvendt": balance_res.erp,
                "standard": (balance_res.erp_h or {}).get("standard"),
                "kilde": (balance_res.erp_h or {}).get("kilde"),
                "kilde_felt": (ERP_HUS_KILDE if (balance_res.erp_h or {}).get("kilde") == "husets standard"
                               else (balance_res.erp_h or {}).get("kilde")),
                "dato": ERP_HUS_DATO,
                "models_erp": (balance_res.erp_h or {}).get("models_erp"),
                "begrundelse": (balance_res.erp_h or {}).get("begrundelse"),
                "afviger": (balance_res.erp_h or {}).get("afviger")},
        "ke": balance_res.ke, "wacc": balance_res.wacc, "wacc_gross_weights": balance_res.wacc_gross,
        "rentejustering_andel_af_fcff": safe_div(balance_res.add_back - balance_res.non_op_income_after_tax, balance_res.dcf_base)
        if num(balance_res.dcf_base) and balance_res.dcf_base else None,
        "wacc_floored_at_ke": bool(balance_res.net_debt <= 0 and balance_res.gross_debt > 0), "t_eff": indgang_res.t_eff, "t_shield": indgang_res.t_shield,
        "ttm_basis": indgang_res.ttm_basis, "ttm_keys_without_ytd": indgang_res.ttm_fallback,
        "sbc_treatment": balance_res.sbc_treatment, "sbc_material": balance_res.sbc_material, "dcf_cash_flow_basis": balance_res.dcf_label,
        # Pengestrømmen loft-reglen og case-profilen regner på, så de ikke udleder den hver for
        # sig og bliver uenige.
        "dcf_start_flow": balance_res.dcf_base,
        "ttm": {**indgang_res.T, "capex_abs": indgang_res.capex, "ebit_core": indgang_res.ebit_core, "nopat": indgang_res.nopat, "capex_intensity": balance_res.capex_intensity,
                "fcf_reported": balance_res.fcf, "fcf_reported_after_sbc": balance_res.fcf_sbc_reported, "fcff": balance_res.fcff, "fcff_after_sbc": balance_res.fcff_sbc,
                "non_operating_interest_income_removed": balance_res.non_op_income_after_tax,
                "owner_earnings": balance_res.owner_earnings},
        # Arbejdskapitalens kredsløb i metrics; nøglerne indgår i INGEN regel, og None betyder
        # 'ikke oplyst', ikke 'nul dage'.
        "working_capital": {"dso": vaekst_res.nwc["dso"], "dio": vaekst_res.nwc["dio"], "dpo": vaekst_res.nwc["dpo"],
                            "ccc": vaekst_res.nwc["ccc"], "nwc": vaekst_res.nwc["nwc"],
                            "missing_inputs": list(vaekst_res.nwc["mangler"])},
        "balance": {"operating_cash_buffer": balance_res.buffer, "surplus_cash": balance_res.surplus_cash, "gross_debt": balance_res.gross_debt, "net_debt": balance_res.net_debt,
                    "invested_capital": balance_res.invested_capital, "goodwill_pct_of_equity": balance_res.goodwill_pct,
                    "gross_ppe_additions": vending_res.gross_additions,
                    # HVAD forholdet er talt på, så maskinblokken kan skrive det rigtige navn på rækken.
                    "goodwill_med_immaterielle": bool(balance_res.goodwill_samlet != balance_res.goodwill),
                    "noncontrolling_interests": balance_res.nci},
        "market": {"diluted_shares": balance_res.shares, "spot_price": balance_res.price, "market_cap": balance_res.market_cap, "ev": balance_res.ev,
                   "eps_ttm": scenarier_res.eps_ttm, "pe_ttm": scenarier_res.pe_ttm,
                   "net_income_core": scenarier_res.ni_core, "eps_core": scenarier_res.eps_core, "pe_core": scenarier_res.pe_core,
                   "pe_illusion": scenarier_res.pe_illusion,
                   "eps_basis_used": scenarier_res.eps_basis_navn,
                   "ev_ebit": safe_div(balance_res.ev, indgang_res.ebit_core) if indgang_res.ebit_core > 0 else None,
                   "fcff_yield_on_ev": safe_div(balance_res.fcff, balance_res.ev), "fcf_yield_on_market_cap": safe_div(balance_res.fcf, balance_res.market_cap),
                   "fcff_after_sbc_yield_on_ev": safe_div(balance_res.fcff_sbc, balance_res.ev),
                   "owner_earnings_yield": balance_res.owner_earnings_yield},
        "returns": {"roic": balance_res.roic, "roic_tangible": balance_res.roic_tangible, "moat_spread": balance_res.moat_spread,
                    "rd_adjusted": balance_res.rd_adjusted},
        "reverse_dcf": {"g_fcff": balance_res.g_fcff, "g_fcff_after_sbc": balance_res.g_fcff_sbc, "g_fcf_reported_for_reference": balance_res.g_reported,
                        # Grundlaget skrives sammen med tallet: et tal uden sin parring kan ikke vurderes.
                        "g_fcf_reported_basis": balance_res.g_reported_grundlag,
                        # De fire basisfelter for g_fcff er DOKUMENTATION med nul læsesteder; en regel, der
                        # læser dem, er en ny politikbeslutning.
                        "fcff_basis": balance_res.fcff_basis,
                        "fcff_fallback_reason": balance_res.fcff_fallback_grund,
                    # Feltet er BEKRÆFTET SOM DIAGNOSTIK (0 læsere i beslutningslogikken). Falsifikation:
                    # læser en regel det, eller flytter et basisfelt en dom, er målingen falsk.
                        "fcff_g_direction": balance_res.fcff_retning,
                        "fcff_economic_effect": balance_res.fcff_effekt,
                        "g_after_sbc_cycle_adjusted": vaekst_res.g_cyklus,
                        "required_growth_5y": vaekst_res.g5, "required_growth_5y_cycle_adjusted": vaekst_res.g5_cyklus,
                        "required_growth_horizon_years": FLERFASET_AAR, "rf": indgang_res.rf, "wacc": balance_res.wacc},
        "scenarios": {"horizon_years": scenarier_res.t_years, "discount_factor": scenarier_res.df, **scenarier_res.scen},
        # 'exit_multiple_anchor' er DOKUMENTATION, ikke et input; 'rolle' gør det maskinlæsbart,
        # 'laeses_af' navngiver den ene læser.
        "exit_multiple_anchor": {
            "rolle": "dokumentation - ikke et input",
            "laeses_af": "kun interne tests (ingen produktionsregel)",
            "model_base_multiple": scenarier_res.orig_base_mult, "anchor": scenarier_res.anker, "anchor_source": scenarier_res.anker_kilde,
            "own_median_multiple": scenarier_res.own_median_mult, "own_median_kilde": scenarier_res.own_median_kilde or None,
            "peer_median_multiple": scenarier_res.peer_median_for_anker,
            "used_base_multiple": (scenarier_res.orig_base_mult if scenarier_res.anker_anvendt else scenarier_res.orig_base_mult),
            "applied": scenarier_res.anker_anvendt,
            "unadjusted_scenarios": scenarier_res.anker_uklare_scenarier,
        },
        "bear_flat_earnings_reference_pv": scenarier_res.bear_flat_pv,
        "fair_pv": scenarier_res.fair_pv, "fair_pv_effective": dual_res.fair_pv_effective, "margin_of_safety": dual_res.mos, "margin_of_safety_base": scenarier_res.mos_base,
        # De tre værdier og de tre marginer: 'margin_of_safety' er på FAIR VALUE,
        # 'margin_of_safety_forsigtig' er den porten måler kursen imod.
        "vaerdi_forsigtig": kontroller_res.vaerdi_forsigtig, "vaerdi_central": kontroller_res.vaerdi_central,
        "vaerdi_optimistisk": kontroller_res.vaerdi_optimistisk, "vaerdi_grundlag": kontroller_res.vaerdi_grundlag,
        "vaerdi_semantik": kontroller_res.vaerdi_semantik,
        "margin_of_safety_central": kontroller_res.mos_central,
        "margin_of_safety_forsigtig": kontroller_res.mos_forsigtig,
        "metodestatus": {
            "dcf": {"status": dual_res.dcf_status, "grundlag": dual_res.dcf_statusgrund},
            "scenarie": {"status": dual_res.scen_status, "grundlag": dual_res.scen_statusgrund},
        },
        "primaer_metode": dict(dual_res.pm),
        "fald_til_fair_value": safe_div(dual_res.fair_pv_effective - balance_res.price, balance_res.price) if num(dual_res.fair_pv_effective) and balance_res.price else None,
        "upside_base": scenarier_res.upside_base, "downside_bear": scenarier_res.downside_bear, "risk_reward": scenarier_res.risk_reward,
        "dcf": {"pv_per_share": dcf_res.dcf_pv_share, "pv_per_share_maintenance_capex": dcf_res.dcf_pv_share_norm,
                "pv_per_share_turnaround_path": vending_res.turnaround_pv_share,
                "turnaround_terminal_value_share": vending_res.turnaround_tv_share,
                "growth_capex": dcf_res.dcf_growth_capex, "terminal_value_share": dcf_res.tv_share, "sensitivity_wacc_x_g": dual_res.sensitivity,
                "terminal_value_share_maintenance_capex": dcf_res.tv_share_norm,
                "dcf_bindende_sti": dual_res.dcf_bindende_sti,
                "sensitivity_basis": dual_res.sensitivity_basis,
                "sensitivity_rf": dcf_res.sensitivity_rf,
                # 'phase1_years_model' er modellens egen, 'phase1_years_used' den DCF'en blev regnet med.
                "phase1_years_model": dcf_res.fase1_aar_model, "phase1_years_used": dcf_res.fase1_aar_brugt,
                "phase1_source": dcf_res.fase1_kilde},
        "dual_valuation_state": dual_res.dual_valuation_state,
        "metode_marginer": kontroller_res.metode_marginer,
        "capital_use": {"buybacks": vending_res.buybacks, "dividends": vending_res.dividends, "acquisitions": vending_res.acq, "total": vending_res.capital_use, "liquidity_gap_vs_sbc_fcf": vending_res.liquidity_gap},
        # De sande salgsgulve; et SELL bliver HOLD, når den pessimistiske side bryder
        # realismekravet. Tom liste = ingen gulv.
        "salgsgulv": vending_res.salgsgulv,
        "risk": {"accounting": vending_res.acc, "balance": vending_res.bal, "structural": vending_res.struc, "base_total": vaekst_res.base_rf, "penalty": vaekst_res.penalty,
                 "total": vaekst_res.total_rf, "cash_conversion_3y": vaekst_res.cc},
        "t_eff_substituted": indgang_res.t_eff_substituted,
        "formal_rating": indgang_res.rating, "buy_limit": scenarier_res.V.get("buy_limit"),
        "required_mos_applied": kontroller_res.krav, "required_mos_source": kontroller_res.krav_kilde,
        "buy_limit_implied_mos": safe_div(dual_res.fair_pv_effective - scenarier_res.V["buy_limit"], dual_res.fair_pv_effective) if num(scenarier_res.V.get("buy_limit")) and dual_res.fair_pv_effective else None,
    }
    metrics["skoen_begrundelse_status"] = laes_skoen_begrundelse(m)
    metrics["skoen_anker"] = skoen_anker(m, metrics)
    # En uanvendelig konsensus med et snapshot loefter ratingen til HOLD.
    if _konsensus_hold_loft(metrics["skoen_anker"], metrics["skoen_begrundelse_status"]):
        max_rating = strengeste(max_rating, "HOLD")
        _kk = metrics["skoen_anker"]["anker_konsensus"]
        warnings.append(f"{POLICY} [Konsensus] Yahoo-konsensus kan ikke bruges ({_kk.get('grund')}) "
                        "- scenarie-EPS er sprogmodellens ukontrollerede skoen: rating maks. HOLD.")
    # Ren ikke-blokerende advarsel når konsensus' seneste_regnskab er > 15 d nyere.
    _rb = ((metrics["skoen_anker"].get("anker_konsensus") or {}).get("regnskab_bagud") or {})
    if _rb.get("bagud") is True:
        warnings.append(
            f"[Regnskab-bagud] Yahoo-konsensus ({_rb.get('seneste_regnskab')}) er "
            f"{_rb.get('dage_bagud')} dage nyere end modellens regnskab "
            f"({_rb.get('model_period_end')}) (> {_rb.get('sloeer_dage')} d) — "
            "kun advarsel uden rating-loft."
        )
    _sb_blok = m.get("skoen_begrundelse")
    metrics["skoen_begrundelse_ukendte"] = (sorted(set(_sb_blok) - set(SKOEN_BEGRUNDELSE_GRUPPER))
                                            if isinstance(_sb_blok, dict) else [])


    # Alternativets dom har ingen magt, saa der er intet alternativ at maale stabiliteten mod.
    metrics["skoen_stabilitet"] = {"status": "ingen alternativ"}
    if balance_res.fx_rec:
        metrics["valuta"] = {**balance_res.fx_rec, "faktor": balance_res.fx, "vaerdier_foer": scenarier_res.fx_foer,
                             "konverterede_felter": sorted(set(scenarier_res.fx_foer)
                                                           | {"scenarie_pv", "future_price"})}
    # Terminalens egne tal og kilden til RONIC_T sættes kun, når terminalen blev regnet;
    # 'dcf_pv_share' kan ikke bruges som vagt.
    if dcf_res.terminal_tal:
        metrics["dcf"].update({
            "terminal_ronic": dcf_res.terminal_tal.get("ronic"),
            "terminal_ronic_source": dcf_res.ronic_kilde,
            "terminal_nopat_t1": dcf_res.terminal_tal.get("nopat_t1"),
            "terminal_fcf_t1": dcf_res.terminal_tal.get("fcf_t1"),
        })
    if isinstance(m.get("cyclical"), dict):
        metrics["cyclical"] = m.get("cyclical")
    # Bear-alarmen er en ADVARSEL, ikke et loft; den sættes sidst, så advarselslinjernes
    # rækkefølge er uændret.
    _bear_alarm_ben, _bear_alarm_linjer = dual_res.bear_alarm
    if _bear_alarm_ben:
        warnings.append(f"{POLICY} Bear-alarm: " + "; ".join(_bear_alarm_linjer) + ". Forklaring kræves.")
    return {"metrics": metrics, "gate": {"verdict": kontroller_res.verdict, "max_rating": max_rating, "errors": errors, "warnings": warnings, "notes": notes}}


TRACKS = {"I": run_track_1}
