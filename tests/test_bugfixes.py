from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest

from engine.config import IKKE_NEGATIVE_DRIFT
from engine.consensus import vurder_konsensus
from engine.formatting import diagnostik
from engine.gates import motorens_koebsbeslutning
from engine.inputlag import anvend_skoen_anker, run_med_anker
from engine.spor1.balance_kapital import _rt1_balance_kapital
from engine.spor1.indgang_skat import _rt1_indgang_skat
from engine.spor1.scenarier import _rt1_scenarier
from engine.spor1.tre_vaerdier_kontroller import _rt1_tre_vaerdier_kontroller
from engine.spor1.vaekst_loft import _ni_kerne_ratio
from engine.validation import validate_common, validate_track_1

ROOT = Path(__file__).resolve().parents[1]


def _msft_model() -> dict:
    return json.loads((ROOT / "examples" / "MICROSOFT" / "model_MSFT.json").read_text(encoding="utf-8"))


# 1. vaekst_loft._ni_kerne_ratio removes other_income_net
def test_ni_kerne_ratio_fjerner_other_income_net():
    T = {
        "net_income": 200.0,
        "ppa_amortization": 10.0,
        "capitalized_software": 5.0,
        "other_income_net": 100.0,
    }
    # Med t_eff=0.20: 200 + (10 - 5 - 100) * 0.80 = 200 - 76 = 124
    assert _ni_kerne_ratio(T, 100.0, 0.20) == pytest.approx(1.24)
    # Uden t_eff: 200 - 100 = 100
    assert _ni_kerne_ratio(T, 100.0, None) == pytest.approx(1.0)


# 2a. balance_kapital._tilbage uses FX-converted market_cap
def test_balance_kapital_tilbage_bruger_fx_omregnet_market_cap():
    m = _msft_model()
    m["reporting_currency"] = "USD"
    m["currency"] = "DKK"
    m["valuta"] = {
        "purpose": "pris",
        "from_currency": "USD",
        "to_currency": "DKK",
        "rate": 10.0,
        "source": "test",
        "rate_date": "2026-12-24",
        "method": "spot",
    }
    m["spot_price"] = 1000.0  # = 100 USD
    m["balance"]["shares_outstanding_current"] = None
    m["diluted_shares"] = 10.0  # market_cap = 1000 USD
    m["balance"]["weighted_average_diluted_shares"] = 10.0
    T = {
        "buybacks": 50.0,  # 5 % af 1000 USD, men kun 0,5 % af 10000 DKK
        "interest_income": 0.0,
        "delta_nwc": 0.0,
    }
    warnings: list[str] = []
    _rt1_balance_kapital(
        T, 10.0, "USD", 100.0, 100.0, [], 5.0, False, m, "BUY", 80.0, [], 500.0, 0.04, 10.0, 0.21, 0.21, warnings
    )
    assert any("5.0%" in w and "[Aktieantal]" in w for w in warnings), warnings


# 2b. balance_kapital treats JSON null for interest_*_in_cfo as True (is not False)
def test_balance_kapital_interest_in_cfo_null_bevarer_addback():
    m_default = _msft_model()
    m_default.pop("interest_paid_in_cfo", None)
    m_default.pop("interest_income_in_cfo", None)
    m_default["balance"]["cash_and_st_investments"] = 1000.0
    m_default["balance"]["total_debt"] = 200.0
    m_null = copy.deepcopy(m_default)
    m_null["interest_paid_in_cfo"] = None
    m_null["interest_income_in_cfo"] = None
    T = {"buybacks": 0.0, "interest_income": 20.0, "delta_nwc": 0.0}
    r_def = _rt1_balance_kapital(
        T, 10.0, "USD", 200.0, 150.0, [], 15.0, False, m_default, "BUY", 120.0, [], 500.0, 0.04, 10.0, 0.21, 0.21, []
    )
    r_nul = _rt1_balance_kapital(
        T, 10.0, "USD", 200.0, 150.0, [], 15.0, False, m_null, "BUY", 120.0, [], 500.0, 0.04, 10.0, 0.21, 0.21, []
    )
    assert r_nul.fcff == pytest.approx(r_def.fcff)
    assert r_nul.non_op_income_after_tax == pytest.approx(r_def.non_op_income_after_tax)


# 2c. balance_kapital subtracts preferred even when nci != 0
def test_balance_kapital_trækker_preferred_fra_ved_nci():
    m_base = _msft_model()
    m_base["balance"]["preferred_stock"] = 100.0
    m_base["preferred_coupon"] = 0.05
    m_base["balance"]["noncontrolling_interests"] = 0.0
    m_nci = copy.deepcopy(m_base)
    m_nci["balance"]["noncontrolling_interests"] = 50.0
    T = {"buybacks": 0.0, "interest_income": 0.0, "delta_nwc": 0.0}
    r_base = _rt1_balance_kapital(
        T, 10.0, "USD", 200.0, 150.0, [], 10.0, False, m_base, "BUY", 120.0, [], 500.0, 0.04, 10.0, 0.21, 0.21, []
    )
    r_nci = _rt1_balance_kapital(
        T, 10.0, "USD", 200.0, 150.0, [], 10.0, False, m_nci, "BUY", 120.0, [], 500.0, 0.04, 10.0, 0.21, 0.21, []
    )
    # Med _equity_er_moderselskabets=True trækkes preferred stadig fra (kun nci undlades),
    # så invested_capital stiger med nci (50) — ikke preferred + nci (150).
    assert r_nci.invested_capital - r_base.invested_capital == pytest.approx(50.0)


# 3. tre_vaerdier_kontroller converts price by FX in [Netto-udvanding]
def test_tre_vaerdier_netto_udvanding_bruger_fx_omregnet_pris():
    warnings: list[str] = []
    scen = {
        "base": {"pv": 100.0, "future_price": 120.0, "eps": 6.0, "exit_multiple": 20.0},
        "bull": {"pv": 120.0, "future_price": 140.0, "eps": 7.0, "exit_multiple": 20.0},
        "bear": {"pv": 80.0, "future_price": 90.0, "eps": 4.5, "exit_multiple": 20.0},
    }
    _rt1_tre_vaerdier_kontroller(
        T={"ebt": 100.0, "tax": 20.0, "net_income": 80.0},
        V={"scenarios": scen},
        _dcf_metodegrundlag="test",
        _dcf_metodevaerdi=100.0,
        _dcf_status="VALID",
        _dcf_statusgrund="",
        _fx=10.0,
        _fx_foer=1.0,
        _fx_rec=True,
        _orig_base_mult=20.0,
        _scen_status="VALID",
        _scen_statusgrund="",
        _scenarie_effektiv=100.0,
        _zone_afstand=None,
        anker_anvendt=None,
        base_mult=20.0,
        bear_flat_pv=80.0,
        buybacks=0.0,
        cash=100.0,
        dcf_pv_share=100.0,
        debt=0.0,
        df=1.2,
        ebit_core=100.0,
        eps_basis=5.0,
        eps_basis_navn="kerne-EPS",
        eps_core=5.0,
        eps_ttm=5.0,
        errors=[],
        fair_pv=100.0,
        fair_pv_effective=100.0,
        is_buy=False,
        m={"valuation": {"scenarios": scen}},
        max_rating="BUY",
        mos=0.0,
        notes=[],
        other_income=0.0,
        price=1000.0,  # 100 USD i DKK
        rev=500.0,
        sbc=200.0,  # 200 / 100 USD = 2.00 mio. aktier (ikke 0.20)
        sbc_treatment="",
        scen=scen,
        sensitivity_basis="test",
        shares=10.0,
        total_rf=1.0,
        ttm_fallback=[],
        tv_share=0.5,
        tv_share_norm=0.5,
        warnings=warnings,
    )
    assert any("[Netto-udvanding]" in w and "2.00 mio." in w for w in warnings), warnings


# 4a/4b. indgang_skat handles null floor/ceiling and respects statutory_tax_rate in else branch
def test_indgang_skat_null_graenser_og_statutory_tax_i_else():
    m = _msft_model()
    m["tax_rate_floor"] = None
    m["tax_rate_ceiling"] = None
    m["tax_rate_override"] = None
    m["statutory_tax_rate"] = 0.125
    m["statutory_tax_rate_kilde"] = "Irland"
    m["currency"] = "EUR"
    m["reporting_currency"] = "EUR"
    m["rf_override"] = 0.03
    # Tving else-grenen (raw_t = 0.50 > t_ceil = 0.45)
    m["ytd_current"] = None
    m["ytd_prior"] = None
    m["allow_fy_as_ttm"] = True
    m["ttm"] = None
    m["fy"]["ebt"] = 100.0
    m["fy"]["tax"] = 50.0
    errors: list[str] = []
    r = _rt1_indgang_skat("EUR", errors, m, [], "EUR", [])
    assert r.t_eff == pytest.approx(0.125)
    assert not any("slaaet op paa VALUTAEN" in e for e in errors), errors


# 5. scenarier handles null time_horizon_years without TypeError
def test_scenarier_time_horizon_years_null():
    m = _msft_model()
    m["valuation"]["time_horizon_years"] = None
    T = {"net_income": 100.0, "ppa_amortization": 0.0, "capitalized_software": 0.0}
    r = _rt1_scenarier(
        T, 1.0, False, 0.0, 100.0, 100.0, 100.0, [], 0.10, m, "BUY", 0.05, [], 0.0, 400.0, 100.0, 0.21, False, []
    )
    assert r.t_years == pytest.approx(2.0)


# 6a. consensus freshness checks dato < naeste
def test_consensus_friskhed_afviser_dato_efter_naeste_regnskab():
    snap = {
        "hentet": "2026-10-20",
        "seneste_regnskab": "2026-09-30",
        "naeste_regnskab": "2026-10-28",
        "0y": {"eps_avg": 10.0, "eps_low": 9.5, "eps_high": 10.5, "n_eps": 10},
        "+1y": {"eps_avg": 12.0, "eps_low": 11.0, "eps_high": 13.0, "n_eps": 10},
        "year_ago_eps_1y": 10.0,
        "trend_growth_1y": 0.20,
    }
    res = vurder_konsensus(snap, eps_core=10.0, dato=date(2026, 12, 24), p50_ni=0.08, p50_salg=0.06, horisont_aar=2.0)
    assert res["friskhed"]["ok"] is False
    assert "dato 2026-12-24 >= naeste_regnskab 2026-10-28" in res["eps_metode_grund"]


# 6b. consensus step A rejects non-positive eps1["low"]
def test_consensus_trin_a_afviser_negativ_eps1_low():
    snap = {
        "hentet": "2026-12-20",
        "seneste_regnskab": "2026-09-30",
        "naeste_regnskab": "2027-01-28",
        "0y": {"eps_avg": 10.0, "eps_low": 9.5, "eps_high": 10.5, "n_eps": 10},
        "+1y": {"eps_avg": 12.0, "eps_low": -1.0, "eps_high": 15.0, "n_eps": 10},
        "year_ago_eps_1y": 10.0,
        "trend_growth_1y": 0.20,
    }
    res = vurder_konsensus(snap, eps_core=10.0, dato=date(2026, 12, 24), p50_ni=0.08, p50_salg=0.06, horisont_aar=2.0)
    assert res["eps_metode"] != "0y_1y"
    assert "0 < low <= avg <= high" in res["eps_metode_grund"]


# 7. gates._mp_ydre does not block when multipel is already replaced
def test_gates_mp_ydre_spaerrer_ikke_naar_erstattet():
    def _metrics(erstattet: bool) -> dict:
        return {
            "market": {"spot_price": 50.0},
            "vaerdi_forsigtig": 90.0,
            "vaerdi_central": 100.0,
            "vaerdi_optimistisk": 110.0,
            "required_mos_applied": 0.20,
            "risk": {"total": 10.0},
            "skoen_anker": {
                "multipel": {
                    "zone": "ydre",
                    "erstattet": erstattet,
                    "model": 35.0,
                    "anker": 25.0,
                }
            },
        }

    gate = {"verdict": "GODKENDT", "max_rating": "BUY", "errors": [], "warnings": []}
    kd = {"andel_bevist": 1.0, "kritiske_ubeviste": []}
    svar_erstattet = motorens_koebsbeslutning(_metrics(True), gate, "I", kildedaekning=kd, model={})
    svar_ikke_erstattet = motorens_koebsbeslutning(_metrics(False), gate, "I", kildedaekning=kd, model={})
    assert svar_erstattet["beslutning"] == "BUY"
    assert svar_ikke_erstattet["beslutning"] == "HOLD"
    assert svar_ikke_erstattet["grund"] == "skoen_uden_for_baand"


# 8a. inputlag._mekanisk_risiko does not turn roic=None into 0
def test_inputlag_mekanisk_risiko_bruger_ikke_nul_for_manglende_roic():
    m = _msft_model()
    orig_rs = copy.deepcopy(m["risk_scores"])
    M1 = {
        "ticker": "TEST",
        "wacc": 0.10,
        "balance": {"net_debt": -100.0},
        "ttm": {"nopat": 100.0, "cfo": 100.0, "ebit_core": 100.0},
        "return_vs_wacc": {"roic": None, "roic_tangible": None},
    }
    kopi, _ = anvend_skoen_anker(m, {}, {}, M1)
    # Med roic=None og roic_tangible=None skal structural ikke overskrives til 4.0.
    assert kopi["risk_scores"] == orig_rs


# 8b. inputlag does not set maintenance_capex = 0.0 when da == 0.0
def test_inputlag_da_nul_saetter_ikke_maintenance_capex_nul(monkeypatch):
    import engine.inputlag as inputlag_mod

    m = _msft_model()
    m["maintenance_capex"] = 25000.0
    m.setdefault("ttm", {})
    orig_run = inputlag_mod.run
    seen: list[dict] = []

    def fake_run(model_in):
        res = orig_run(model_in)
        seen.append(copy.deepcopy(model_in))
        if len(seen) == 1:
            res["metrics"]["ttm"]["da"] = 0.0
            res["metrics"]["ttm"]["da_materiel"] = 0.0
        return res

    monkeypatch.setattr(inputlag_mod, "run", fake_run)
    monkeypatch.setattr(inputlag_mod, "vedligeholdelses_sti_maal", lambda *a, **kw: (True, "test", {}))
    run_med_anker(m)
    assert len(seen) >= 2
    assert seen[1]["maintenance_capex"] == pytest.approx(25000.0)


# 9. formatting.diagnostik strips formal_rating and buy_limit from proeve
def test_diagnostik_fjerner_formal_rating_og_buy_limit(monkeypatch):
    import engine.formatting as fmt_mod

    m = _msft_model()
    m["formal_rating"] = "BUY"
    m["valuation"]["buy_limit"] = 9999.0
    seen_proever: list[dict] = []
    orig_off = fmt_mod.officiel_dom

    def spy_off(proeve, kvit):
        seen_proever.append(copy.deepcopy(proeve))
        return orig_off(proeve, kvit)

    monkeypatch.setattr(fmt_mod, "officiel_dom", spy_off)
    res, _ = orig_off(m, None)
    diagnostik(res, m, None)
    assert seen_proever
    for p in seen_proever:
        assert "formal_rating" not in p
        assert "buy_limit" not in (p.get("valuation") or {})


# 10. validation handles currency: null and rejects negative capitalized_software
def test_validation_currency_null_og_negativ_capitalized_software():
    assert "capitalized_software" in IKKE_NEGATIVE_DRIFT
    m = _msft_model()
    m["currency"] = None
    # validate_common må ikke crashe på None; falder tilbage til USD
    validate_common(m)
    m2 = _msft_model()
    m2["fy"]["capitalized_software"] = -5.0
    m2["ytd_current"] = None
    m2["ytd_prior"] = None
    m2["ttm"] = None
    errs = validate_track_1(m2)
    assert any("capitalized_software" in e and "negativ" in e for e in errs), errs
