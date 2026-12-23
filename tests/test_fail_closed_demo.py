"""Bevidst fail-closed-demo på en muteret kopi i ``tmp_path``.

``examples/NVIDIA`` er nu et ærligt, grønt SEC-eksempel med XBRL-fakta. Den tidligere
HARD STOP-demo er flyttet hertil: testene muterer en kopi af eksemplet og viser, at en
manipuleret XBRL-fakta giver ``forkert_vaerdi`` i audit, ``hard_stops`` i kvitteringen og
``HARD STOP``/``BLOCKED`` i motoren. ``examples/**`` muteres aldrig.
"""
from __future__ import annotations

import json

import pytest

from conftest import _run, audit_cmd


def _manipuler_nvda_revenue(doc: dict) -> None:
    """Ændrer NVDA's FY2026-omsætning i en kopi af faktafilen (samme form som fixturen)."""
    ramte = 0
    for faktum in doc["facts"]:
        if (
            faktum["taxonomy"] == "us-gaap"
            and faktum["concept"] == "Revenues"
            and faktum["unit"] == "USD"
            and faktum["period_start"] == "2025-01-27"
            and faktum["period_end"] == "2026-01-25"
        ):
            assert faktum["value"] == 215_938_000_000
            faktum["value"] = 240_000_000_000
            ramte += 1
    assert ramte == 1


def test_muteret_fakta_giver_audit_fejl_og_engine_hard_stop(copy_example, run_engine, tmp_path):
    model = copy_example("nvidia")
    fakta_sti = model.parent / "fakta_NVDA.json"
    doc = json.loads(fakta_sti.read_text(encoding="utf-8"))
    _manipuler_nvda_revenue(doc)
    fakta_sti.write_text(
        json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    out = tmp_path / "audit.json"
    r = _run(audit_cmd() + [str(model), "--json", str(out)])
    assert r.returncode == 1
    audit_res = json.loads(out.read_text(encoding="utf-8"))[0]
    rec = audit_res["fields"]["fy.revenue"]
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(240000.0)
    assert any("fy.revenue" in e and "Faktum" in e for e in audit_res["errors"])
    assert len(audit_res["errors"]) == 1

    kvit = json.loads((model.parent / "kilde_NVDA.json").read_text(encoding="utf-8"))
    assert kvit["schema_version"] == 5
    assert kvit["hard_stops"] == 1
    assert "fakta_NVDA.json" in kvit["kildefiler"]

    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert res["gate"]["max_rating"] == "HOLD"
    assert res["metrics"]["engine_decision"] == "BLOCKED"
    assert res["metrics"]["final_decision"] == "BLOCKED"
    assert any(
        "[Kildedækning]" in e and "1 af modellens tal" in e
        for e in res["gate"]["errors"]
    )


def test_ugyldig_fakta_fejler_lukket(copy_example, run_engine, tmp_path):
    model = copy_example("nvidia")
    (model.parent / "fakta_NVDA.json").write_text(
        json.dumps({"schema_version": 1}), encoding="utf-8",
    )

    out = tmp_path / "audit_ugyldig.json"
    r = _run(audit_cmd() + [str(model), "--json", str(out)])
    assert r.returncode == 1
    audit_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert any("[Fakta]" in e and "Ugyldigt fakta-dokument" in e for e in audit_res["errors"])
    assert audit_res["errors"]
    assert audit_res["checked"] == 0 and audit_res["confirmed"] == 0
    assert not any(
        k.startswith(("fy.", "ytd_", "balance.")) for k in audit_res["fields"]
    )
    assert "fakta" not in audit_res

    kvit = json.loads((model.parent / "kilde_NVDA.json").read_text(encoding="utf-8"))
    assert kvit["schema_version"] == 5
    assert kvit["hard_stops"] == len(audit_res["errors"])
    assert kvit["hard_stops"] > 0

    rc, res = run_engine(model)
    assert rc == 1
    assert res["gate"]["verdict"] == "HARD STOP"
    assert res["gate"]["max_rating"] == "HOLD"
    assert res["metrics"]["engine_decision"] == "BLOCKED"
    assert any("[Kildedækning]" in e for e in res["gate"]["errors"])
