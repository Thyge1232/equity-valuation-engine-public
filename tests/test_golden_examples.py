from __future__ import annotations

import json

import pytest

from conftest import ROOT

ENGINE_GOLDEN = {
    "MICROSOFT": {
        "model": "model_MSFT.json",
        "verdict": "GODKENDT",
        "max_rating": "BUY",
        "errors_count": 0,
        "metrics": {
            "engine_decision": "HOLD",
            "final_decision": "HOLD",
            "vaerdi_central": 409.7748320032173,
            "vaerdi_forsigtig": 281.77414113343576,
            "vaerdi_optimistisk": 537.7755228729987,
            "wacc": 0.10620833333333334,
            "ke": 0.10620833333333334,
            "margin_of_safety": 0.21474670742921081,
        },
        "ttm": {
            "revenue": 346445.0,
            "ebit": 163191.0,
            "cfo": 195878.0,
            "capex": 135921.0,
            "sbc": 12556.0,
            "net_income": 142631.0,
        },
    },
    "NVIDIA": {
        "model": "model_NVDA.json",
        "verdict": "GODKENDT",
        "max_rating": "BUY",
        "errors_count": 0,
        "metrics": {
            "engine_decision": "HOLD",
            "final_decision": "HOLD",
            "vaerdi_central": 139.58702127925542,
            "vaerdi_forsigtig": 92.3146372896605,
            "vaerdi_optimistisk": 186.85940526885034,
            "wacc": 0.11966666666666667,
            "ke": 0.11966666666666667,
            "margin_of_safety": -0.33543285896447667,
        },
        "ttm": {
            "revenue": 361808.0,
            "ebit": 239090.0,
            "cfo": 158863.0,
            "capex": 10140.0,
            "sbc": 7675.0,
            "net_income": 226257.0,
        },
    },
}

AUDIT_GOLDEN = {
    "MICROSOFT": {
        "model": "model_MSFT.json",
        "fakta": "fakta_MSFT.json",
        "checked": 58,
        "confirmed": 47,
        "weak": 0,
        "zero_no_line": 3,
        "no_source": 2,
        "errors": 0,
        "field_status": {"fy.revenue": "bekraeftet", "fy.interest_paid": "bekraeftet"},
    },
    "NVIDIA": {
        "model": "model_NVDA.json",
        "fakta": "fakta_NVDA.json",
        "checked": 66,
        "confirmed": 57,
        "weak": 0,
        "zero_no_line": 2,
        "no_source": 5,
        "errors": 0,
        "field_status": {"fy.revenue": "bekraeftet"},
    },
}

RECEIPT_FILES = {
    "MICROSOFT": "kilde_MSFT.json",
    "NVIDIA": "kilde_NVDA.json",
}

FAKTA_FILES = {
    "MICROSOFT": "fakta_MSFT.json",
    "NVIDIA": "fakta_NVDA.json",
}

FORVENTEDE_KVITTERINGSNOEGLER = {
    "model",
    "schema_version",
    "kernefelter",
    "bevist",
    "andel_bevist",
    "uden_kolonnebevis",
    "ser_opdigtet_ud",
    "svage_felter",
    "kritiske_felter",
    "kritiske_ubeviste",
    "hard_stops",
    "kurs",
    "model_sha256",
    "efterproevet",
    "kildefiler",
    "kildefiler_sha256",
    "raa_kilder",
    "raa_kilder_grund",
    "kildekontrol",
}


@pytest.mark.parametrize("example", sorted(ENGINE_GOLDEN))
def test_engine_golden(example):
    from engine.pipeline import evaluate_model_file

    expected = ENGINE_GOLDEN[example]
    res = evaluate_model_file(str(ROOT / "examples" / example / expected["model"]))
    gate = res["gate"]
    assert gate["verdict"] == expected["verdict"]
    assert gate["max_rating"] == expected["max_rating"]
    assert len(gate["errors"]) == expected["errors_count"]

    metrics = res["metrics"]
    for felt, forventet in expected["metrics"].items():
        if isinstance(forventet, float):
            assert metrics[felt] == pytest.approx(forventet, rel=1e-9), felt
        else:
            assert metrics[felt] == forventet, felt
    for felt, forventet in expected["ttm"].items():
        assert metrics["ttm"][felt] == pytest.approx(forventet, rel=1e-9), felt


@pytest.mark.parametrize("example", sorted(AUDIT_GOLDEN))
def test_audit_golden(example):
    from audit import source_audit

    expected = AUDIT_GOLDEN[example]
    res = source_audit.audit(str(ROOT / "examples" / example / expected["model"]))
    assert res["model"] == expected["model"]
    assert res["fakta"]["fil"] == expected["fakta"]
    assert res["filings"] == [expected["fakta"]]
    assert res["checked"] == expected["checked"]
    assert res["confirmed"] == expected["confirmed"]
    assert res["weak"] == expected["weak"]
    assert res["zero_no_line"] == expected["zero_no_line"]
    assert res["no_source"] == expected["no_source"]
    assert len(res["errors"]) == expected["errors"]
    for felt, status in expected["field_status"].items():
        assert res["fields"][felt]["status"] == status


@pytest.mark.parametrize("example", sorted(RECEIPT_FILES))
def test_kvittering_selvkonsistens(example):
    from audit import receipt

    mappe = ROOT / "examples" / example
    filnavn = RECEIPT_FILES[example]
    data = json.loads((mappe / filnavn).read_text(encoding="utf-8"))
    assert data["schema_version"] == 5 == receipt.KVITTERING_SKEMA
    assert FORVENTEDE_KVITTERINGSNOEGLER <= set(data)
    assert data["kildefiler"] == [FAKTA_FILES[example]]
    assert set(data["kildefiler_sha256"]) == {FAKTA_FILES[example]}
    assert data["hard_stops"] == 0
    assert data["kritiske_ubeviste"] == []
    assert data["kildekontrol"]["format"] == receipt.KILDEKONTROL_FORMAT
    assert data["kildekontrol"]["skema"] == receipt.KILDEKONTROL_SKEMA
    assert data["kildekontrol"] == receipt.kildekontrol(data)
    assert data["model_sha256"] == receipt.modelaftryk(str(mappe / data["model"]))
    for navn, sha in data["kildefiler_sha256"].items():
        assert sha == receipt.filaftryk(str(mappe / navn))
