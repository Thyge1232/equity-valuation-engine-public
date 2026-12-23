from __future__ import annotations

import importlib.util
import json

import pytest

from conftest import ROOT, _run, audit_cmd


def _run_audit(model_path, out_path):
    r = _run(audit_cmd() + [str(model_path), "--no-write", "--json", str(out_path)])
    return r.returncode, json.loads(out_path.read_text(encoding="utf-8"))[0]


def test_msft_giver_godkendt_kvittering_med_xbrl(tmp_path):
    rc, res = _run_audit(ROOT / "examples/MICROSOFT/model_MSFT.json", tmp_path / "msft.json")
    assert rc == 0
    assert res["errors"] == []
    assert res["confirmed"] == 47
    assert res["weak"] == 0
    assert res["checked"] == 58
    assert res["zero_no_line"] == 3
    assert res["no_source"] == 2
    assert res["filings"] == ["fakta_MSFT.json"]
    assert res["fields"]["fy.revenue"]["status"] == "bekraeftet"
    assert res["fields"]["fy.revenue"]["taxonomy"] == "us-gaap"
    # Aktiv data-drevet undtagelse (xbrl_exceptions) er ikke bevist.
    assert res["fields"]["fy.da"]["status"] == "mangler"
    assert res["fields"]["fy.da"]["dokumenteret_undtagelse"] is True
    assert res["fakta"]["daekning"]["fallback"] == []


def test_nvda_giver_godkendt_kvittering_med_xbrl(tmp_path):
    rc, res = _run_audit(ROOT / "examples/NVIDIA/model_NVDA.json", tmp_path / "nvda.json")
    assert rc == 0
    assert res["errors"] == []
    assert res["confirmed"] == 57
    assert res["weak"] == 0
    assert res["checked"] == 66
    assert res["zero_no_line"] == 2
    assert res["no_source"] == 5
    assert res["filings"] == ["fakta_NVDA.json"]
    assert res["fields"]["fy.revenue"]["status"] == "bekraeftet"
    assert res["fields"]["fy.revenue"]["taxonomy"] == "us-gaap"
    # Data-drevet undtagelse på interest_paid tæller ikke som bevist.
    assert res["fields"]["fy.interest_paid"]["status"] == "mangler"
    assert res["fields"]["fy.interest_paid"]["dokumenteret_undtagelse"] is True
    assert res["fakta"]["daekning"]["fallback"] == []


def test_manipuleret_tal_afvises(copy_example, tmp_path):
    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["fy"]["revenue"] = 999999.0
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    rc, res = _run_audit(model, tmp_path / "tampered.json")
    assert rc == 1
    assert res["fields"]["fy.revenue"]["status"] == "forkert_vaerdi"
    assert res["fields"]["fy.revenue"]["burde_vaere"] == 331839.0
    assert len(res["errors"]) == 1


def test_no_write_og_json_roerer_ikke_kilde_filer(copy_example, tmp_path):
    from audit import receipt

    model = copy_example("microsoft")
    foer = {sti.name: sti.read_bytes() for sti in model.parent.glob("*.json")}
    with open(model, encoding="utf-8") as fh:
        model_res = json.load(fh)
    model_res["fy"]["revenue"] = 999999.0
    model.write_text(json.dumps(model_res, ensure_ascii=False, indent=2), encoding="utf-8")
    foer["model_MSFT.json"] = model.read_bytes()
    kvit_sti = model.parent / "kilde_MSFT.json"

    rc, res = _run_audit(model, tmp_path / "audit.json")
    assert rc == 1
    assert res["fields"]["fy.revenue"]["status"] == "forkert_vaerdi"
    assert kvit_sti.read_bytes() == foer["kilde_MSFT.json"]
    assert receipt.filaftryk(str(model.parent / "fakta_MSFT.json")) == (
        receipt.filaftryk(str(ROOT / "examples/MICROSOFT/fakta_MSFT.json"))
    )


def test_ads_rod_divisor_bevises_via_xbrl_og_erklaeret_forhold(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    for blok in ("fy", "ytd_current", "ytd_prior"):
        data[blok].pop("weighted_average_diluted_shares", None)
    data["diluted_shares"] = 14892.0
    data["modelenhed"] = "ADS"
    data["ads_ratio"] = 2.0
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    res = source_audit.audit(str(model))
    assert res["errors"] == []
    rec = res["fields"]["rod.diluted_shares"]
    assert rec["status"] == "bekraeftet"
    assert rec["ads_forhold"] == 2.0
    assert rec["taxonomy"] == "us-gaap"
    assert rec["concept"] == "WeightedAverageNumberOfDilutedSharesOutstanding"
    assert res["ads_forhold_benyttet"]["felt"] == "rod.diluted_shares"
    assert res["ads_forhold_benyttet"]["forhold"] == 2.0
    assert res["ads_forhold_benyttet"]["blok"] == "ytd_current"


def test_kursnotering_og_ads_validering():
    from audit import evidence

    assert evidence.kursnotering_advarsel({"modelenhed": "ordinaer", "spot_price": 10}) == ""
    assert evidence.kursnotering_advarsel({"ads_ratio": 1.0}) == ""
    adv = evidence.kursnotering_advarsel({"modelenhed": "ADS", "ads_ratio": 2.0})
    assert "kursnotering" in adv
    assert evidence.kursnotering_advarsel(
        {"modelenhed": "ADS", "ads_ratio": 2.0, "kursnotering": "ADS"}
    ) == ""

    for model in (
        {"kursnotering": "ukendt"},
        {"kursnotering": "ordinaer", "modelenhed": "ADS"},
        {"kursnotering": "ADS", "modelenhed": "ADS", "ads_ratio": 0},
        {"kursnotering": "ADS", "modelenhed": "ADS", "ads_ratio": 2.0},
    ):
        ud = {}
        assert evidence.ads_kursnotering_bevis(model, ud) is True
        assert ud["status"] == "ads_felter_ugyldige"
        assert ud.get("grund")

    gyldig = {
        "kursnotering": "ADS", "modelenhed": "ADS", "ads_ratio": 2.0,
        "ads_ratio_kilde": "20-F note: ADS ratio (ADS per share)",
        "kurs_pr_ads": 100.0, "spot_price": 100.0,
    }
    ud = {}
    assert evidence.ads_kursnotering_bevis(gyldig, ud) is False
    assert ud.get("ads") is not None and "status" not in ud

    ud = {}
    assert evidence.ads_kursnotering_bevis({**gyldig, "spot_price": 130.0}, ud) is True
    assert ud["status"] == "ads_kurs_afviger"
    assert "ads" in ud and ud["ads"]["forventet_spot"] == 100.0


def test_svagt_advarsel_bruger_xbrl_vokabular():
    from audit import evidence

    assert evidence.svagt_advarsel(
        {"checked": 10, "zero_no_line": 0, "weak": 2, "fields": {}}) is None
    res = {
        "checked": 10, "zero_no_line": 0, "weak": 3,
        "fields": {
            "fy.a": {"status": "svagt"},
            "fy.b": {"status": "svagt"},
            "fy.c": {"status": "svagt"},
            "fy.d": {"status": "bekraeftet"},
        },
    }
    adv = evidence.svagt_advarsel(res)
    assert adv and "XBRL" in adv and "svagt" in adv
    assert "række" not in adv and "dokument" not in adv


def test_opdelte_moduler_og_offentlig_api():
    import audit.evidence
    import audit.facts_matcher
    import audit.receipt
    import audit.source_audit

    assert importlib.util.find_spec("audit.table_parser") is None
    assert importlib.util.find_spec("audit.field_matcher") is None
    assert not hasattr(audit.source_audit, "table_parser")
    assert not hasattr(audit.source_audit, "field_matcher")
    assert not hasattr(audit.source_audit, "match_field")
    for navn in ("audit", "kvittering", "skriv_kvittering"):
        assert callable(getattr(audit.source_audit, navn))
    assert callable(audit.facts_matcher.match_felt)
    assert callable(audit.receipt.kvittering)
    assert callable(audit.evidence.kurs_bevis)


def test_udtraek_status_kontrakt_er_bevaret():
    from audit import udtraek_status_kontrakt as kontrakt

    assert kontrakt.udtraek_status("## STATUS: OK\n") == ("OK", [])
    assert kontrakt.udtraek_status("uden linje") == ("MANGLER", [])
    assert kontrakt.konsekvens_af_koder(["UKENDT_KODE"]) == (kontrakt.INVALID, ["UKENDT_KODE"])
    assert kontrakt.konsekvens_af_linje("OK", ["TVETYDIGT_TABELVALG"]) == (kontrakt.INVALID, [])
    assert kontrakt.konsekvens_af_linje("MANGLER", []) == (kontrakt.LEGACY, [])
    assert kontrakt.KODE_KONSEKVENS["TVETYDIGT_TABELVALG"] == kontrakt.INVALID


@pytest.mark.parametrize("example,tic", [("microsoft", "MSFT"), ("nvidia", "NVDA")])
def test_kraev_xbrl_cli_er_groen(copy_example, tmp_path, example, tic):
    model = copy_example(example)
    out = tmp_path / f"{tic}.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(out)])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[XBRL-krav]" not in r.stdout
    res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert res["errors"] == []
    assert res["filings"] == [f"fakta_{tic}.json"]
