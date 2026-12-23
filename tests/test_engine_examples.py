from __future__ import annotations

import pytest

from conftest import ROOT


def test_msft_er_godkendt_og_hold(run_engine):
    rc, res = run_engine(ROOT / "examples/MICROSOFT/model_MSFT.json")
    assert rc == 0
    assert res["gate"]["verdict"] == "GODKENDT"
    assert res["gate"]["max_rating"] == "BUY"
    assert res["gate"]["errors"] == []
    assert res["metrics"]["engine_decision"] == "HOLD"
    assert res["metrics"]["vaerdi_central"] == pytest.approx(409.7748320032173, rel=1e-9)
    assert res["metrics"]["vaerdi_forsigtig"] == pytest.approx(281.77414113343576, rel=1e-9)
    assert res["metrics"]["vaerdi_optimistisk"] == pytest.approx(537.7755228729987, rel=1e-9)
    assert res["metrics"]["wacc"] == pytest.approx(0.10620833333333334, rel=1e-9)


def test_nvda_er_godkendt_og_hold_med_xbrl(run_engine):
    rc, res = run_engine(ROOT / "examples/NVIDIA/model_NVDA.json")
    assert rc == 0
    assert res["gate"]["verdict"] == "GODKENDT"
    assert res["gate"]["max_rating"] == "BUY"
    assert res["gate"]["errors"] == []
    assert res["metrics"]["engine_decision"] == "HOLD"
    assert res["metrics"]["final_decision"] == "HOLD"
    assert res["metrics"]["vaerdi_central"] == pytest.approx(139.58702127925542, rel=1e-9)
    assert res["metrics"]["vaerdi_forsigtig"] == pytest.approx(92.3146372896605, rel=1e-9)
    assert res["metrics"]["vaerdi_optimistisk"] == pytest.approx(186.85940526885034, rel=1e-9)
    assert res["metrics"]["wacc"] == pytest.approx(0.11966666666666667, rel=1e-9)
