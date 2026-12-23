from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import ROOT
from engine.config import (
    REQUIRED_BALANCE_KEYS,
    REQUIRED_TTM_KEYS,
    RISK_SCORE_RANGE,
    SEMANTIK_RAEKKEFOELGE,
    num,
)
from engine.pipeline import evaluate_model_file
from engine.validation import entity_gate, validate_common, validate_track_1


EKSEMPLER = (
    ROOT / "examples/MICROSOFT/model_MSFT.json",
    ROOT / "examples/NVIDIA/model_NVDA.json",
)
EKSEMPEL_IDS = ("MSFT", "NVDA")

TOPBLOCKE = ("fy", "ytd_current", "ytd_prior", "balance", "valuation", "dcf", "risk_scores")

STABILE_OUTPUT_NOEGLER = {
    "metrics": dict,
    "gate": dict,
    "calculation_status": str,
    "semantik": dict,
    "kilder": dict,
    "markedsdata": dict,
    "diagnostik": dict,
    "model_felter": dict,
}


def _laes(sti: Path) -> dict:
    return json.loads(sti.read_text(encoding="utf-8"))


def _skriv_mutation(tmp_path: Path, sti: Path, fn) -> dict:
    data = _laes(sti)
    fn(data)
    ny = tmp_path / sti.name
    ny.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return _laes(ny)


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_eksempelmodeller_bestaar_validering(sti):
    model = _laes(sti)
    assert validate_common(model) == []
    assert validate_track_1(model) == []
    assert entity_gate(model) is None


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_eksempelmodeller_har_obligatoriske_topblokke(sti):
    model = _laes(sti)
    for blok in TOPBLOCKE:
        assert blok in model
        assert isinstance(model[blok], dict), blok
    assert model["entity_type"] == "corporate"
    assert model["track"] == "I"
    for noegle in REQUIRED_TTM_KEYS:
        assert num(model["fy"].get(noegle)), f"fy.{noegle}"
    for noegle in REQUIRED_BALANCE_KEYS:
        assert num(model["balance"].get(noegle)), f"balance.{noegle}"
    lo, hi = RISK_SCORE_RANGE
    for dim in ("accounting", "balance", "structural"):
        score = model["risk_scores"].get(dim)
        assert num(score), f"risk_scores.{dim}"
        assert lo <= score <= hi
    scenarier = model["valuation"]["scenarios"]
    for navn in ("bull", "base", "bear"):
        assert isinstance(scenarier.get(navn), dict)


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_manglende_entity_type_stoppes_af_entity_gate(tmp_path, sti):
    model = _skriv_mutation(tmp_path, sti, lambda m: m.pop("entity_type"))
    res = entity_gate(model)
    assert res is not None
    assert res["gate"]["verdict"] == "HARD STOP"
    assert res["gate"]["errors"]
    assert any("entity_type" in fejl for fejl in res["gate"]["errors"])


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_deprecated_country_risk_premium_giver_valideringsfejl(tmp_path, sti):
    model = _skriv_mutation(tmp_path, sti, lambda m: m.__setitem__("country_risk_premium", 0.01))
    assert entity_gate(model) is None
    assert any("country_risk_premium" in fejl for fejl in validate_common(model))
    assert any("country_risk_premium" in fejl for fejl in validate_track_1(model))


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_deprecated_valuation_required_mos_giver_valideringsfejl(tmp_path, sti):
    def _saet(m):
        m["valuation"]["required_mos"] = 0.15

    model = _skriv_mutation(tmp_path, sti, _saet)
    assert any("valuation.required_mos" in fejl for fejl in validate_common(model))
    assert any("valuation.required_mos" in fejl for fejl in validate_track_1(model))


@pytest.mark.parametrize("sti", EKSEMPLER, ids=EKSEMPEL_IDS)
def test_outputkontrakt_stabile_topnoegler_og_gate_metrics(sti):
    res = evaluate_model_file(str(sti))
    for noegle, forventet_type in STABILE_OUTPUT_NOEGLER.items():
        assert noegle in res, noegle
        assert isinstance(res[noegle], forventet_type), noegle
    assert res["calculation_status"]
    assert set(res["semantik"]) == set(SEMANTIK_RAEKKEFOELGE)

    gate = res["gate"]
    for noegle in ("verdict", "max_rating", "errors"):
        assert noegle in gate, noegle
    assert isinstance(gate["verdict"], str) and gate["verdict"]
    assert isinstance(gate["max_rating"], str) and gate["max_rating"]
    assert isinstance(gate["errors"], list)
    assert all(isinstance(fejl, str) for fejl in gate["errors"])

    metrics = res["metrics"]
    for noegle in ("engine_decision", "vaerdi_central", "wacc", "ke"):
        assert noegle in metrics, noegle
    assert isinstance(metrics["engine_decision"], str) and metrics["engine_decision"]
    for noegle in ("vaerdi_central", "wacc", "ke"):
        assert num(metrics[noegle]), noegle
