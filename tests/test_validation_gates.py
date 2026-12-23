from __future__ import annotations

import json


def _mutate(model_path, fn):
    data = json.loads(model_path.read_text(encoding="utf-8"))
    fn(data)
    model_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def test_manglende_obligatorisk_felt_giver_hard_stop(run_engine, copy_example):
    model = copy_example("microsoft")
    _mutate(model, lambda m: m.pop("spot_price", None))
    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert res["gate"]["max_rating"] == "n/a"
    assert res["calculation_status"] == "NOT_CALCULATED"
    assert any("spot_price" in e for e in res["gate"]["errors"])


def test_ukendt_valuta_giver_hard_stop(run_engine, copy_example):
    model = copy_example("microsoft")
    _mutate(model, lambda m: m.__setitem__("currency", "XYZ"))
    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert res["calculation_status"] == "NOT_CALCULATED"
    assert any("XYZ" in e and "Rf-benchmark" in e for e in res["gate"]["errors"])


def test_manglende_valutaomregning_giver_hard_stop(run_engine, copy_example):
    model = copy_example("microsoft")
    _mutate(model, lambda m: m.__setitem__("reporting_currency", "EUR"))
    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert any("[Valuta]" in e for e in res["gate"]["errors"])


def test_periodesammenfald_ytd_current_lig_ytd_prior_giver_hard_stop(run_engine, copy_example):
    model = copy_example("microsoft")

    def _same(m):
        m["ytd_prior"] = dict(m["ytd_current"])

    _mutate(model, _same)
    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert any("[Periodesammenfald]" in e for e in res["gate"]["errors"])


def test_risikoscore_uden_for_skalaen_giver_hard_stop(run_engine, copy_example):
    model = copy_example("microsoft")
    _mutate(model, lambda m: m.setdefault("risk_scores", {}).__setitem__("accounting", 99))
    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert any("Risikoscore 'accounting'" in e for e in res["gate"]["errors"])
