from __future__ import annotations

import ast
from pathlib import Path

import pytest

from engine.spor1.balance_kapital import BalanceKapitalResultat
from engine.spor1.dcf_3fase import Dcf3FaseResultat
from engine.spor1.dual_valuation import DualValuationResultat
from engine.spor1.indgang_skat import IndgangSkatResultat
from engine.spor1.scenarier import ScenarierResultat
from engine.spor1.tre_vaerdier_kontroller import TreVaerdierResultat
from engine.spor1.vaekst_loft import VaekstLoftResultat
from engine.spor1.vending_gate_port import VendingGatePortResultat

KONTRAKTER = [
    (IndgangSkatResultat, (
        "T", "cap_sw", "capex", "cfo", "da", "ebit", "ebit_core", "ebt", "interest_paid",
        "is_buy", "nopat", "other_income", "rating", "rev", "rf", "sbc", "t_eff",
        "t_eff_substituted", "t_shield", "ttm_basis", "ttm_fallback",
    )),
    (BalanceKapitalResultat, (
        "B", "base_navn", "beta_noter", "erp_h", "fcff_basis", "fx", "fx_rec", "add_back",
        "beta", "beta_bottom_up", "buffer", "capex_intensity", "cash", "dcf_base", "dcf_label",
        "debt", "equity", "erp", "ev", "fcf", "fcf_sbc_reported", "fcff", "fcff_effekt",
        "fcff_fallback_grund", "fcff_retning", "fcff_sbc", "g_fcff", "g_fcff_sbc", "g_reported",
        "g_reported_grundlag", "goodwill", "goodwill_pct", "goodwill_samlet", "gross_debt",
        "invested_capital", "k_pref", "kd", "ke", "market_cap", "max_rating", "moat_spread",
        "nci", "net_debt", "non_op_income_after_tax", "owner_earnings", "owner_earnings_yield",
        "preferred", "price", "rd_adjusted", "rdcf", "roic", "roic_tangible", "sbc_material",
        "sbc_treatment", "shares", "surplus_cash", "wacc", "wacc_gross", "wd", "we", "wp",
    )),
    (ScenarierResultat, (
        "V", "fx_foer", "median_aar", "orig_base_mult", "anker", "anker_anvendt", "anker_kilde",
        "anker_uklare_scenarier", "bear_flat_pv", "df", "downside_bear", "eps_basis",
        "eps_basis_navn", "eps_core", "eps_ttm", "fair_pv", "max_rating", "mos", "mos_base",
        "ni_core", "own_median_kilde", "own_median_mult", "pe_core", "pe_illusion", "pe_ttm",
        "peer_median_for_anker", "red_pa", "risk_reward", "scen", "spot_mult", "t_years",
        "upside_base",
    )),
    (Dcf3FaseResultat, (
        "D", "dcf_growth_capex", "dcf_ok", "dcf_pv_share", "dcf_pv_share_norm", "fase1_aar_brugt",
        "fase1_aar_model", "fase1_kilde", "max_rating", "multipel_benchmark",
        "reinvestering_afkast", "reinvestering_kilde", "ronic_kilde", "ronic_spaend_tekst",
        "ronic_t", "sensitivity", "sensitivity_basis", "sensitivity_norm", "sensitivity_rf",
        "terminal_tal", "turnaround_pv_share", "turnaround_tv_share", "tv_share", "tv_share_norm",
    )),
    (VendingGatePortResultat, (
        "acc", "acq", "bal", "base_mult", "buybacks", "capital_use", "dividends",
        "gross_additions", "liquidity_gap", "max_rating", "salgsgulv", "struc",
        "turnaround_pv_share", "turnaround_tv_share",
    )),
    (VaekstLoftResultat, (
        "nwc", "base_rf", "cc", "g5", "g5_cyklus", "g_cyklus", "max_rating", "penalty", "total_rf",
    )),
    (DualValuationResultat, (
        "bear_alarm", "dcf_metodegrundlag", "dcf_metodevaerdi", "dcf_status", "dcf_statusgrund",
        "pm", "scen_status", "scen_statusgrund", "scenarie_effektiv", "zone_afstand",
        "dual_valuation_state", "fair_pv_effective", "max_rating", "mos", "sensitivity",
        "sensitivity_basis", "dcf_bindende_sti",
    )),
    (TreVaerdierResultat, (
        "krav", "krav_kilde", "max_rating", "metode_marginer", "mos_central", "mos_forsigtig",
        "vaerdi_central", "vaerdi_forsigtig", "vaerdi_grundlag", "vaerdi_optimistisk",
        "vaerdi_semantik", "verdict",
    )),
]


MODULER = {
    IndgangSkatResultat: ("engine/spor1/indgang_skat.py", "_rt1_indgang_skat"),
    BalanceKapitalResultat: ("engine/spor1/balance_kapital.py", "_rt1_balance_kapital"),
    ScenarierResultat: ("engine/spor1/scenarier.py", "_rt1_scenarier"),
    Dcf3FaseResultat: ("engine/spor1/dcf_3fase.py", "_rt1_dcf_3fase"),
    VendingGatePortResultat: ("engine/spor1/vending_gate_port.py", "_rt1_vending_gate_port"),
    VaekstLoftResultat: ("engine/spor1/vaekst_loft.py", "_rt1_vaekst_loft"),
    DualValuationResultat: ("engine/spor1/dual_valuation.py", "_rt1_dual_valuation"),
    TreVaerdierResultat: ("engine/spor1/tre_vaerdier_kontroller.py", "_rt1_tre_vaerdier_kontroller"),
}

RENAMEDE = {
    (BalanceKapitalResultat, "base_navn"): "_base_navn",
    (BalanceKapitalResultat, "beta_noter"): "_beta_noter",
    (BalanceKapitalResultat, "erp_h"): "_erp_h",
    (BalanceKapitalResultat, "fcff_basis"): "_fcff_basis",
    (BalanceKapitalResultat, "fx"): "_fx",
    (BalanceKapitalResultat, "fx_rec"): "_fx_rec",
    (ScenarierResultat, "fx_foer"): "_fx_foer",
    (ScenarierResultat, "median_aar"): "_median_aar",
    (ScenarierResultat, "orig_base_mult"): "_orig_base_mult",
    (VaekstLoftResultat, "nwc"): "_nwc",
    (DualValuationResultat, "bear_alarm"): "_bear_alarm",
    (DualValuationResultat, "dcf_metodegrundlag"): "_dcf_metodegrundlag",
    (DualValuationResultat, "dcf_metodevaerdi"): "_dcf_metodevaerdi",
    (DualValuationResultat, "dcf_status"): "_dcf_status",
    (DualValuationResultat, "dcf_statusgrund"): "_dcf_statusgrund",
    (DualValuationResultat, "pm"): "_pm",
    (DualValuationResultat, "scen_status"): "_scen_status",
    (DualValuationResultat, "scen_statusgrund"): "_scen_statusgrund",
    (DualValuationResultat, "scenarie_effektiv"): "_scenarie_effektiv",
    (DualValuationResultat, "zone_afstand"): "_zone_afstand",
    (TreVaerdierResultat, "krav"): "_krav",
    (TreVaerdierResultat, "krav_kilde"): "_krav_kilde",
}


@pytest.mark.parametrize("klasse, felter", KONTRAKTER)
def test_resultat_fields_matcher_gammel_rækkefølge(klasse, felter):
    assert issubclass(klasse, tuple)
    assert klasse._fields == felter
    assert all(not f.startswith("_") for f in klasse._fields)


@pytest.mark.parametrize("klasse, felter", KONTRAKTER)
def test_retur_kwargs_mapner_rigtige_gamle_variable(klasse, felter):
    fil, funktionsnavn = MODULER[klasse]
    src = (Path(__file__).resolve().parents[1] / fil).read_text(encoding="utf-8")
    fn = next(n for n in ast.parse(src).body
              if isinstance(n, ast.FunctionDef) and n.name == funktionsnavn)
    ret = max((n for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None),
              key=lambda n: n.lineno)
    call = ret.value
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    assert call.func.id == klasse.__name__
    forventet = {f: RENAMEDE.get((klasse, f), f) for f in felter}
    faktisk = {kw.arg: kw.value.id for kw in call.keywords}
    assert faktisk == forventet
