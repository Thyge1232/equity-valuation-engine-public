from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from conftest import ROOT, _run, audit_cmd

FIXTURES = ROOT / "tests" / "fixtures" / "xbrl"


def _skriv_fakta(mappe: Path, tic: str, *, filnavn: str | None = None, mutator=None) -> Path:
    """Skriver et kanonisk fakta-dokument fra XBRL-fixturen til modelmappen."""
    from ingestion import facts as fakta_kontrakt
    from ingestion import xbrl_facts as xf

    raa = json.loads((FIXTURES / f"{tic}_companyfacts_real.json").read_text(encoding="utf-8"))
    doc = xf.til_dokument(raa, ticker=tic)
    if mutator is not None:
        mutator(doc)
    sti = mappe / (filnavn or f"fakta_{tic}.json")
    sti.write_text(fakta_kontrakt.til_json(doc), encoding="utf-8")
    return sti


def _fjern_fakta(mappe: Path) -> None:
    """Fjerner medfølgende faktafiler i en tmp-kopi, så en test måler uden-fakta-stien."""
    for sti in mappe.glob("fakta_*.json"):
        sti.unlink()


def _examples_snapshot() -> dict[str, str]:
    return {
        str(sti.relative_to(ROOT)): hashlib.sha256(sti.read_bytes()).hexdigest()
        for sti in sorted((ROOT / "examples").rglob("*"))
        if sti.is_file()
    }


@pytest.mark.parametrize("example,tic", [("microsoft", "MSFT"), ("nvidia", "NVDA")])
def test_eksempel_fakta_er_kanonisk_genereret_fra_real_fixture(example, tic):
    from ingestion import facts as fakta_kontrakt
    from ingestion import xbrl_facts as xf

    raa = json.loads((FIXTURES / f"{tic}_companyfacts_real.json").read_text(encoding="utf-8"))
    doc = xf.til_dokument(raa, ticker=tic)
    genereret = fakta_kontrakt.til_json(doc)
    sti = ROOT / "examples" / example.upper() / f"fakta_{tic}.json"
    indhold = sti.read_text(encoding="utf-8").replace("\r\n", "\n")

    assert indhold == genereret
    assert fakta_kontrakt.valider_dokument(json.loads(indhold)).status == "OK"
    for felt, mapping in xf.FELT_MAPPING.items():
        for ref in doc["field_map"][felt]:
            assert ref.get("valgfri_nul") is (True if mapping.valgfri_nul else None)
            assert "undtagelse" not in ref
    assert "pension_deficit" in doc["field_map"] and "diluted_shares" in doc["field_map"]
    assert doc["sources"][0]["url"].startswith("https://data.sec.gov/api/xbrl/companyfacts/CIK")


@pytest.mark.parametrize("example,tic", [("microsoft", "MSFT"), ("nvidia", "NVDA")])
def test_auto_detect_bruger_fakta_som_primaer_evidens(copy_example, example, tic):
    from audit import source_audit

    model = copy_example(example)
    _skriv_fakta(model.parent, tic)

    res = source_audit.audit(str(model))

    assert res["errors"] == []
    assert f"fakta_{tic}.json" in res["filings"]
    fakta_dok = json.loads((model.parent / f"fakta_{tic}.json").read_text(encoding="utf-8"))
    assert res["fakta"]["fil"] == f"fakta_{tic}.json"
    assert res["fakta"]["schema_version"] == 1
    assert res["fakta"]["facts"] == len(fakta_dok["facts"])
    daekning = res["fakta"]["daekning"]
    assert set(daekning) == {
        "mappede", "fallback", "svage", "mangler", "valgfri_nul", "undtagelser", "grunde",
    }
    blokfelter = {
        k for k in res["fields"]
        if k.split(".", 1)[0] in ("fy", "ytd_current", "ytd_prior", "balance")
    }
    umappede = {
        k for k in blokfelter if k.split(".", 1)[1] not in fakta_dok["field_map"]
    }
    assert daekning["fallback"] == []
    assert set(daekning["mangler"]) == umappede
    if tic == "MSFT":
        assert set(daekning["valgfri_nul"]) == {
            "balance.pension_deficit", "balance.preferred_stock",
            "balance.supplier_finance_programs",
        }
        assert set(daekning["undtagelser"]) == {
            "fy.da", "ytd_current.da", "ytd_prior.da",
            "fy.acquisitions", "ytd_current.acquisitions", "ytd_prior.acquisitions",
        }
    else:
        assert set(daekning["valgfri_nul"]) == {
            "balance.pension_deficit", "balance.supplier_finance_programs",
        }
        assert set(daekning["undtagelser"]) == {
            "fy.interest_paid", "balance.shares_outstanding_current",
        }
    for noegle in set(daekning["valgfri_nul"]) | set(daekning["undtagelser"]):
        assert daekning["grunde"].get(noegle)

    if tic == "MSFT":
        revenue_concept = "RevenueFromContractWithCustomerExcludingAssessedTax"
        capex_concept = "PaymentsToAcquirePropertyPlantAndEquipment"
        fy_slut = "2026-06-30"
    else:
        revenue_concept = "Revenues"
        capex_concept = "PaymentsToAcquireProductiveAssets"
        fy_slut = "2026-01-25"

    for noegle in ("fy.revenue", "ytd_current.revenue", "ytd_prior.revenue"):
        rec = res["fields"][noegle]
        assert rec["status"] == "bekraeftet", (noegle, rec)
        assert rec["taxonomy"] == "us-gaap"
        assert rec["concept"] == revenue_concept
        assert rec["kilde"].startswith("https://data.sec.gov/")
        assert "raekke" not in rec
        assert rec["skala"] == "mio."
    for noegle in ("fy.capex", "ytd_current.capex", "ytd_prior.capex"):
        rec = res["fields"][noegle]
        assert rec["status"] == "bekraeftet", (noegle, rec)
        assert rec["taxonomy"] == "us-gaap"
        assert rec["concept"] == capex_concept
        assert rec["kilde"].startswith("https://data.sec.gov/")
        assert "raekke" not in rec
    for noegle in ("balance.equity", "balance.net_ppe_current", "balance.net_ppe_prior"):
        rec = res["fields"][noegle]
        assert rec["status"] == "bekraeftet", (noegle, rec)
        assert rec["taxonomy"] == "us-gaap"
        assert rec["concept"]
        assert rec["kilde"].startswith("https://data.sec.gov/")
        assert "raekke" not in rec
    assert res["fields"]["balance.net_ppe_prior"]["periode"]["end"] == fy_slut

    # Umappede felter skal ikke give støj i noterne.
    assert not any("cash_and_st_investments" in note for note in res["notes"])
    assert not any("operating_leases" in note for note in res["notes"])

    if tic == "NVDA":
        # NVDA-labels har ingen 'ended'-dato: ytd_prior findes via end_before.
        assert res["fields"]["ytd_prior.revenue"]["periode"]["end"] == "2025-10-26"
        assert res["fields"]["ytd_current.revenue"]["periode"]["end"] == "2026-10-25"
        # Aktiv, data-drevet undtagelse: InterestPaidNet findes ikke for FY2026.
        rec = res["fields"]["fy.interest_paid"]
        assert rec["status"] == "mangler"
        assert rec["dokumenteret_undtagelse"] is True
        assert rec["undtagelse"]
        assert "raekke" not in rec
        # Aktiv undtagelse på shares_outstanding_current forbliver ubevist.
        rec_sh = res["fields"]["balance.shares_outstanding_current"]
        assert rec_sh["status"] == "mangler"
        assert rec_sh["dokumenteret_undtagelse"] is True
    else:
        assert res["fields"]["ytd_prior.revenue"]["periode"]["end"] == "2025-09-30"
        assert res["fields"]["ytd_current.revenue"]["periode"]["end"] == "2026-09-30"
        # Rigtige huller: D&A og acquisitions er data-drevne undtagelser i model-JSON.
        for felt in ("fy.da", "fy.acquisitions"):
            rec = res["fields"][felt]
            assert rec["status"] == "mangler"
            assert rec["dokumenteret_undtagelse"] is True
            assert rec["undtagelse"]
            assert "raekke" not in rec and "concept" not in rec


def test_cli_eksplicit_fakta_flag(copy_example, tmp_path):
    model = copy_example("microsoft")
    fakta = _skriv_fakta(model.parent, "MSFT", filnavn="valgt_fakta.json")
    kvit_foer = (model.parent / "kilde_MSFT.json").read_bytes()
    out = tmp_path / "audit.json"

    r = _run(audit_cmd() + [
        str(model), "--fakta", str(fakta), "--no-write", "--json", str(out),
    ])

    assert r.returncode == 0, r.stderr
    res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert res["errors"] == []
    assert "valgt_fakta.json" in res["filings"]
    assert res["fields"]["fy.revenue"]["status"] == "bekraeftet"
    assert res["fields"]["fy.revenue"]["taxonomy"] == "us-gaap"
    assert "raekke" not in res["fields"]["fy.revenue"]
    assert (model.parent / "kilde_MSFT.json").read_bytes() == kvit_foer


def test_manglende_og_ugyldig_fakta_fejler_lukket(copy_example, tmp_path):
    from audit import source_audit

    model = copy_example("microsoft")
    _fjern_fakta(model.parent)
    baseline = source_audit.audit(str(model))
    assert baseline["errors"] == []
    assert any("Ingen gyldig XBRL-faktafil" in w for w in baseline["warnings"])
    assert baseline["checked"] == 0 and baseline["confirmed"] == 0
    assert "fakta" not in baseline
    assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in baseline["fields"])

    manglende = source_audit.audit(str(model), fakta_fil=str(tmp_path / "findes_ikke.json"))
    assert any("[Fakta]" in e and "findes ikke" in e for e in manglende["errors"])
    assert manglende["checked"] == 0 and manglende["confirmed"] == 0
    assert manglende["fields"] == baseline["fields"]
    assert "fakta" not in manglende

    ugyldig_json = model.parent / "ugyldig.json"
    ugyldig_json.write_text("{ikke json", encoding="utf-8")
    res_json = source_audit.audit(str(model), fakta_fil=str(ugyldig_json))
    assert any("[Fakta]" in e for e in res_json["errors"])
    assert res_json["fields"] == baseline["fields"]
    assert res_json["checked"] == 0 and res_json["confirmed"] == 0

    ugyldigt_dok = model.parent / "fakta_MSFT.json"
    ugyldigt_dok.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    res_dok = source_audit.audit(str(model))
    assert any("[Fakta]" in e and "Ugyldigt fakta-dokument" in e for e in res_dok["errors"])
    assert res_dok["fields"] == baseline["fields"]
    assert res_dok["checked"] == 0 and res_dok["confirmed"] == 0
    assert "fakta" not in res_dok


def test_manipuleret_fakta_giver_forkert_vaerdi_og_error(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    ramte = []

    def manipuler(doc):
        for faktum in doc["facts"]:
            if (
                faktum["taxonomy"] == "us-gaap"
                and faktum["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
                and faktum["unit"] == "USD"
                and faktum["period_start"] == "2025-07-01"
                and faktum["period_end"] == "2026-06-30"
            ):
                assert faktum["value"] == 331_839_000_000
                faktum["value"] = 340_000_000_000
                ramte.append(faktum)
        assert len(ramte) == 1

    _skriv_fakta(model.parent, "MSFT", mutator=manipuler)
    res = source_audit.audit(str(model))

    rec = res["fields"]["fy.revenue"]
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(340000.0)
    assert rec["taxonomy"] == "us-gaap"
    assert rec["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert any("fy.revenue" in e and "Faktum" in e for e in res["errors"])
    assert rec["status"] != "nul_uden_post"
    assert "fy.revenue" in res["fakta"]["daekning"]["mappede"]
    assert not any("fy.revenue" in note for note in res["notes"])


def test_manglende_eller_manipuleret_fakta_kan_ikke_give_nul_uden_post(copy_example):
    from audit import facts_matcher as fm
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["fy"]["revenue"] = 0.0
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # Gyldigt fakta med en anden vaerdi giver forkert_vaerdi, ikke nul_uden_post.
    sti = _skriv_fakta(model.parent, "MSFT")
    res = source_audit.audit(str(model))
    assert res["fields"]["fy.revenue"]["status"] == "forkert_vaerdi"
    assert res["fields"]["fy.revenue"]["status"] != "nul_uden_post"
    assert res["fields"]["fy.revenue"]["taxonomy"] == "us-gaap"

    # Manglende revenue-fakta giver 'mangler' i adapteren og ingen bekræftelse.
    def fjern_revenue(doc):
        doc["facts"] = [
            f for f in doc["facts"]
            if not (
                f["taxonomy"] == "us-gaap"
                and f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            )
        ]

    _skriv_fakta(model.parent, "MSFT", mutator=fjern_revenue)
    doc = json.loads(sti.read_text(encoding="utf-8"))
    adapter_rec = fm.match_felt(
        doc, "revenue", 0.0, block="fy", end="2026-06-30", varighed="FY",
    )
    assert adapter_rec["status"] == fm.STATUS_MANGLER
    assert adapter_rec["status"] != "nul_uden_post"

    res2 = source_audit.audit(str(model))
    assert res2["fields"]["fy.revenue"]["status"] == "mangler"
    assert res2["fields"]["fy.revenue"]["status"] != "nul_uden_post"
    assert any(
        "fy.revenue" in e and "XBRL-fakta" in e and "mangler" in e
        for e in res2["errors"]
    )
    assert "fy.revenue" in res2["fakta"]["daekning"]["mangler"]
    assert "XBRL-fakta er 'mangler'" in res2["fakta"]["daekning"]["grunde"]["fy.revenue"]


def test_kvittering_binder_faktafil_og_roerer_ikke_eksempler(copy_example):
    from audit import receipt, source_audit

    foer = _examples_snapshot()
    model = copy_example("microsoft")
    fakta = _skriv_fakta(model.parent, "MSFT")

    res = source_audit.audit(str(model))
    sti = receipt.skriv_kvittering(str(model), res)

    assert Path(sti) == model.parent / "kilde_MSFT.json"
    kvit = json.loads(Path(sti).read_text(encoding="utf-8"))
    assert kvit["schema_version"] == 5
    assert "fakta_MSFT.json" in kvit["kildefiler"]
    assert kvit["kildefiler_sha256"]["fakta_MSFT.json"] == receipt.filaftryk(str(fakta))
    assert _examples_snapshot() == foer


def test_audit_uden_fakta_bekraefter_intet(copy_example):
    from audit import source_audit

    for example, tic in (("microsoft", "MSFT"), ("nvidia", "NVDA")):
        model = copy_example(example)
        _fjern_fakta(model.parent)
        res = source_audit.audit(str(model))
        assert res["errors"] == []
        assert any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
        assert res["checked"] == 0 and res["confirmed"] == 0 and res["weak"] == 0
        assert res["filings"] == []
        assert "fakta" not in res
        assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in res["fields"])
        assert res["fields"]["rod.spot_price"]["status"] == "ingen_kilde"


def test_ekstern_fakta_afvises_uden_forkert_hash(copy_example, tmp_path):
    from audit import receipt, source_audit

    model = copy_example("microsoft")
    _fjern_fakta(model.parent)
    baseline = source_audit.audit(str(model))
    # Ekstern fil uden for modelmappen med samme basename som en lokalt placeret fil.
    ekstern = _skriv_fakta(tmp_path, "MSFT")
    dekoy = model.parent / "fakta_MSFT.json"
    dekoy.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")

    res = source_audit.audit(str(model), fakta_fil=str(ekstern))
    assert any("[Fakta]" in e and "modelmappen" in e for e in res["errors"])
    assert res["fields"] == baseline["fields"]
    assert res["checked"] == 0 and res["confirmed"] == 0 and res["weak"] == 0
    assert "fakta" not in res
    assert res["filings"] == []

    out = tmp_path / "ekstern.json"
    r = _run(audit_cmd() + [
        str(model), "--fakta", str(ekstern), "--no-write", "--json", str(out),
    ])
    assert r.returncode == 1
    cli_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert any("[Fakta]" in e and "modelmappen" in e for e in cli_res["errors"])
    assert cli_res["fields"] == baseline["fields"]

    sti = receipt.skriv_kvittering(str(model), res)
    kvit = json.loads(Path(sti).read_text(encoding="utf-8"))
    assert "fakta_MSFT.json" not in kvit["kildefiler"]
    assert "fakta_MSFT.json" not in kvit["kildefiler_sha256"]
    assert kvit["kildefiler"] == []
    assert kvit["kildefiler_sha256"] == {}


def test_ads_model_bekraefter_vaegtet_aktietal_med_faktafil(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["ads_ratio"] = 2.0
    data["modelenhed"] = "ADS"
    data["diluted_shares"] = float(data["diluted_shares"]) * 2
    for blok in ("fy", "ytd_current", "ytd_prior"):
        if "weighted_average_diluted_shares" in data[blok]:
            data[blok]["weighted_average_diluted_shares"] = (
                float(data[blok]["weighted_average_diluted_shares"]) * 2
            )
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _skriv_fakta(model.parent, "MSFT")

    res = source_audit.audit(str(model))
    for blok in ("fy", "ytd_current", "ytd_prior"):
        rec = res["fields"][f"{blok}.weighted_average_diluted_shares"]
        assert rec["status"] == "bekraeftet", (blok, rec)
        assert rec["taxonomy"] == "us-gaap"
        assert rec["ads_forhold"] == 2.0


def test_cli_afviser_all_og_fakta_sammen(tmp_path):
    r = _run(audit_cmd() + ["--all", str(ROOT), "--fakta", str(tmp_path / "fakta.json")])
    assert r.returncode == 2
    assert "kan ikke kombineres" in r.stderr
    assert "fakta_<TIC>.json" in r.stderr


def test_tidlig_retur_uden_gyldig_fakta(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    _fjern_fakta(model.parent)

    baseline = source_audit.audit(str(model))
    assert baseline["errors"] == []
    assert any("Ingen gyldig XBRL-faktafil" in w for w in baseline["warnings"])
    assert baseline["checked"] == 0
    assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in baseline["fields"])
    baseline_fields = baseline["fields"]

    manglende = source_audit.audit(str(model), fakta_fil=str(model.parent / "findes_ikke.json"))
    assert any("[Fakta]" in e and "findes ikke" in e for e in manglende["errors"])
    assert any("Ingen gyldig XBRL-faktafil" in w for w in manglende["warnings"])
    assert manglende["fields"] == baseline_fields
    assert "fakta" not in manglende

    ugyldig = model.parent / "ugyldig_fakta.json"
    ugyldig.write_text("{ikke json", encoding="utf-8")
    res_ugyldig = source_audit.audit(str(model), fakta_fil=str(ugyldig))
    assert any("[Fakta]" in e for e in res_ugyldig["errors"])
    assert any("Ingen gyldig XBRL-faktafil" in w for w in res_ugyldig["warnings"])
    assert res_ugyldig["fields"] == baseline_fields

    ugyldigt_dok = model.parent / "fakta_MSFT.json"
    ugyldigt_dok.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
    res_dok = source_audit.audit(str(model))
    assert any("[Fakta]" in e for e in res_dok["errors"])
    assert any("Ingen gyldig XBRL-faktafil" in w for w in res_dok["warnings"])
    assert res_dok["fields"] == baseline_fields
    assert "fakta" not in res_dok


def test_tom_mappe_uden_fakta_bevarer_tidlig_retur(tmp_path):
    import shutil

    from audit import source_audit

    mappe = tmp_path / "TOM"
    mappe.mkdir()
    model = mappe / "model_MSFT.json"
    shutil.copyfile(ROOT / "examples" / "MICROSOFT" / "model_MSFT.json", model)

    res = source_audit.audit(str(model))
    assert res["errors"] == []
    assert any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
    assert res["checked"] == 0

    manglende = source_audit.audit(str(model), fakta_fil=str(mappe / "mangler.json"))
    assert any("[Fakta]" in e and "findes ikke" in e for e in manglende["errors"])
    assert any("Ingen gyldig XBRL-faktafil" in w for w in manglende["warnings"])
    assert manglende["checked"] == 0


@pytest.mark.parametrize("example,tic", [("microsoft", "MSFT"), ("nvidia", "NVDA")])
def test_fakta_giver_xbrl_only_tal(copy_example, example, tic):
    from audit import receipt, source_audit

    model = copy_example(example)
    assert not list(model.parent.glob("10K_*.md"))
    assert not list(model.parent.glob("10Q_*.md"))
    fakta = _skriv_fakta(model.parent, tic)

    res = source_audit.audit(str(model))

    assert not any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
    assert not any("[Fakta]" in w for w in res["warnings"])
    assert res["filings"] == [f"fakta_{tic}.json"]
    assert res["fakta"]["fil"] == f"fakta_{tic}.json"
    if tic == "MSFT":
        assert res["confirmed"] == 47
        assert res["weak"] == 0
        assert res["no_source"] == 2
        assert res["zero_no_line"] == 3
        assert res["errors"] == []
        assert sum(1 for r in res["fields"].values() if r["status"] == "mangler") == 6
        for noegle in ("fy.da", "ytd_current.da", "ytd_prior.da",
                       "fy.acquisitions", "ytd_current.acquisitions",
                       "ytd_prior.acquisitions"):
            rec = res["fields"][noegle]
            assert rec["status"] == "mangler"
            assert rec["dokumenteret_undtagelse"] is True
            assert rec["undtagelse"]
        for noegle in ("balance.pension_deficit", "balance.preferred_stock",
                       "balance.supplier_finance_programs"):
            rec = res["fields"][noegle]
            assert rec["status"] == "nul_uden_post"
            assert rec["valgfri_nul"] is True
            assert rec["grund"]
        assert res["fields"]["ytd_current.diluted_shares"]["status"] == "bekraeftet"
    else:
        assert res["confirmed"] == 57
        assert res["weak"] == 0
        assert res["no_source"] == 5
        assert res["zero_no_line"] == 2
        assert res["errors"] == []
        assert sum(1 for r in res["fields"].values() if r["status"] == "mangler") == 2
        for noegle in ("fy.interest_paid", "balance.shares_outstanding_current"):
            rec = res["fields"][noegle]
            assert rec["status"] == "mangler"
            assert rec["dokumenteret_undtagelse"] is True
            assert rec["undtagelse"]
        for noegle in ("balance.pension_deficit", "balance.supplier_finance_programs"):
            rec = res["fields"][noegle]
            assert rec["status"] == "nul_uden_post" and rec["valgfri_nul"] is True
        assert res["fields"]["ytd_current.diluted_shares"]["status"] == "bekraeftet"
    for noegle in ("fy.revenue", "ytd_current.revenue", "ytd_prior.revenue", "balance.equity"):
        rec = res["fields"][noegle]
        assert rec["status"] == "bekraeftet", (noegle, rec)
        assert rec["taxonomy"] == "us-gaap"
        assert rec["kilde"].startswith("https://data.sec.gov/")
        assert "raekke" not in rec
    for rec in res["fields"].values():
        if rec.get("status") == "bekraeftet":
            assert rec.get("taxonomy")
            assert "raekke" not in rec
            assert rec.get("kilde", "").startswith("https://data.sec.gov/")
    daekning = res["fakta"]["daekning"]
    assert daekning["fallback"] == []
    assert "fy.revenue" in daekning["mappede"]
    assert "fy.revenue" not in daekning["mangler"]

    sti = receipt.skriv_kvittering(str(model), res)
    assert Path(sti) == model.parent / f"kilde_{tic}.json"
    kvit = json.loads(Path(sti).read_text(encoding="utf-8"))
    assert kvit["schema_version"] == 5
    assert kvit["kildefiler"] == [f"fakta_{tic}.json"]
    assert kvit["kildefiler_sha256"][f"fakta_{tic}.json"] == receipt.filaftryk(str(fakta))


@pytest.mark.parametrize(
    "example,tic,kernefelter,bevist,andel,central",
    [
        ("microsoft", "MSFT", 41, 37, 0.9024, 409.7748320032173),
        ("nvidia", "NVDA", 42, 40, 0.9524, 139.58702127925542),
    ],
)
def test_xbrl_only_holder_engine_gate_groen(
    copy_example, example, tic, kernefelter, bevist, andel, central, run_engine,
):
    from audit import receipt, source_audit

    model = copy_example(example)
    assert not list(model.parent.glob("10K_*.md"))
    assert not list(model.parent.glob("10Q_*.md"))

    res = source_audit.audit(str(model), kraev_xbrl=True)
    assert res["errors"] == []
    assert res["filings"] == [f"fakta_{tic}.json"]
    kvit = receipt.kvittering(res)
    assert kvit["schema_version"] == 5
    assert kvit["hard_stops"] == 0
    assert kvit["kritiske_ubeviste"] == []
    assert kvit["kernefelter"] == kernefelter
    assert kvit["bevist"] == bevist
    assert kvit["andel_bevist"] == andel
    assert kvit["andel_bevist"] >= 0.90

    sti = receipt.skriv_kvittering(str(model), res)
    kvit_fil = json.loads(Path(sti).read_text(encoding="utf-8"))
    assert kvit_fil["schema_version"] == 5
    assert kvit_fil["hard_stops"] == 0
    assert kvit_fil["kritiske_ubeviste"] == []
    assert kvit_fil["kernefelter"] == kernefelter
    assert kvit_fil["bevist"] == bevist
    assert kvit_fil["andel_bevist"] == andel
    assert kvit_fil["kildefiler"] == [f"fakta_{tic}.json"]
    assert kvit_fil["kildefiler_sha256"][f"fakta_{tic}.json"] == receipt.filaftryk(
        str(model.parent / f"fakta_{tic}.json")
    )

    rc, eng = run_engine(model)
    assert rc == 0
    assert eng["gate"]["verdict"] == "GODKENDT"
    assert eng["gate"]["max_rating"] == "BUY"
    assert eng["gate"]["errors"] == []
    assert eng["metrics"]["engine_decision"] == "HOLD"
    assert eng["metrics"]["final_decision"] == "HOLD"
    assert eng["metrics"]["vaerdi_central"] == pytest.approx(central, rel=1e-9)


@pytest.mark.parametrize("example,tic", [("microsoft", "MSFT"), ("nvidia", "NVDA")])
def test_daekningsoversigt_mappede_mangler_undtagelser(copy_example, example, tic):
    from audit import source_audit

    model = copy_example(example)
    fakta = _skriv_fakta(model.parent, tic)
    field_map = set(json.loads(fakta.read_text(encoding="utf-8"))["field_map"])

    res = source_audit.audit(str(model))
    daekning = res["fakta"]["daekning"]
    noegler = {
        "mappede", "fallback", "svage", "mangler", "valgfri_nul", "undtagelser", "grunde",
    }
    assert set(daekning) == noegler
    mappede = set(daekning["mappede"])
    fallback = set(daekning["fallback"])
    svage = set(daekning["svage"])
    mangler = set(daekning["mangler"])
    valgfri_nul = set(daekning["valgfri_nul"])
    undtagelser = set(daekning["undtagelser"])
    grupper = (mappede, fallback, svage, mangler, valgfri_nul, undtagelser)
    for i, a in enumerate(grupper):
        for b in grupper[i + 1:]:
            assert a.isdisjoint(b)
    blokfelter = {
        k for k in res["fields"]
        if k.split(".", 1)[0] in ("fy", "ytd_current", "ytd_prior", "balance")
    }
    assert mappede | fallback | svage | mangler | valgfri_nul | undtagelser == blokfelter
    assert fallback == set() and svage == set()
    assert "fy.revenue" in mappede
    assert len(mappede) >= 10
    umappede = {k for k in blokfelter if k.split(".", 1)[1] not in field_map}
    assert mangler == umappede
    assert "balance.supplier_finance_programs" in valgfri_nul
    if tic == "MSFT":
        assert valgfri_nul == {
            "balance.pension_deficit", "balance.preferred_stock",
            "balance.supplier_finance_programs",
        }
        assert undtagelser == {
            k for k in blokfelter if k.split(".", 1)[1] in ("da", "acquisitions")
        }
    else:
        assert valgfri_nul == {
            "balance.pension_deficit", "balance.supplier_finance_programs",
        }
        assert undtagelser == {"fy.interest_paid", "balance.shares_outstanding_current"}
    for noegle in mappede:
        rec = res["fields"][noegle]
        assert rec["status"] in ("bekraeftet", "forkert_vaerdi")
        assert rec["taxonomy"]
        assert rec["kilde"].startswith("https://data.sec.gov/")
    for noegle in valgfri_nul:
        rec = res["fields"][noegle]
        assert rec["status"] == "nul_uden_post" and rec["valgfri_nul"] is True
    for noegle in undtagelser:
        assert noegle in daekning["grunde"]
        assert "dokumenteret undtagelse" in daekning["grunde"][noegle]
    for noegle in fallback | svage | mangler | valgfri_nul | undtagelser:
        assert noegle in daekning["grunde"]


def test_daekning_viser_manglende_felt_i_fakta(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def fjern_revenue(doc):
        doc["facts"] = [
            f for f in doc["facts"]
            if not (
                f["taxonomy"] == "us-gaap"
                and f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            )
        ]

    _skriv_fakta(model.parent, "MSFT", mutator=fjern_revenue)

    res = source_audit.audit(str(model))
    daekning = res["fakta"]["daekning"]
    assert "fy.revenue" in daekning["mangler"]
    assert "fy.revenue" not in daekning["mappede"]
    assert "fy.revenue" not in daekning["fallback"]
    assert daekning["fallback"] == []
    assert "fy.revenue" in daekning["grunde"]
    assert "XBRL-fakta er 'mangler'" in daekning["grunde"]["fy.revenue"]
    assert res["fields"]["fy.revenue"]["status"] == "mangler"
    assert any(
        "fy.revenue" in e and "XBRL-fakta" in e and "mangler" in e
        for e in res["errors"]
    )


def test_kraev_xbrl_uden_faktafil_giver_synlig_fejl(copy_example, tmp_path):
    from audit import source_audit

    model = copy_example("microsoft")
    _fjern_fakta(model.parent)

    res = source_audit.audit(str(model), kraev_xbrl=True)
    assert any(
        "[XBRL-krav]" in e and "kræver en gyldig faktafil" in e for e in res["errors"]
    )
    assert any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
    assert res["checked"] == 0 and res["confirmed"] == 0
    assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in res["fields"])
    assert "fakta" not in res

    # Standard uden flag bekræfter heller intet.
    standard = source_audit.audit(str(model))
    assert standard["errors"] == []
    assert standard["checked"] == 0 and standard["confirmed"] == 0
    assert any("Ingen gyldig XBRL-faktafil" in w for w in standard["warnings"])
    assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in standard["fields"])

    out = tmp_path / "krav.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(out)])
    assert r.returncode == 1
    assert "[XBRL-krav]" in r.stdout
    cli_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert cli_res["checked"] == 0 and cli_res["confirmed"] == 0
    assert any("[XBRL-krav]" in e and "kræver en gyldig faktafil" in e for e in cli_res["errors"])

    out2 = tmp_path / "uden_krav.json"
    r2 = _run(audit_cmd() + [str(model), "--no-write", "--json", str(out2)])
    assert r2.returncode == 0
    cli_uden = json.loads(out2.read_text(encoding="utf-8"))[0]
    assert cli_uden["errors"] == []
    assert cli_uden["checked"] == 0 and cli_uden["confirmed"] == 0


def test_kendte_xbrl_felter_matcher_ingestion_mapping():
    from audit import source_audit
    from ingestion import xbrl_facts

    assert source_audit.KENDTE_XBRL_FELTER == frozenset(xbrl_facts.FELT_MAPPING)
    assert source_audit.VALGFRI_NUL_FELTER == frozenset(
        felt for felt, mapping in xbrl_facts.FELT_MAPPING.items() if mapping.valgfri_nul
    )
    assert source_audit.VALGFRI_NUL_FELTER <= source_audit.KENDTE_XBRL_FELTER
    assert not hasattr(source_audit, "_KOMPLET_FELTMAP")
    assert not hasattr(source_audit, "_berig_feltmeta")
    assert not hasattr(source_audit, "MODELBUNDNE_UNDTAGELSER")


def test_valgfri_nul_whitelist_er_praecis():
    from audit import source_audit
    from ingestion import xbrl_facts

    whitelist = {"pension_deficit", "preferred_stock", "supplier_finance_programs"}
    assert source_audit.VALGFRI_NUL_FELTER == whitelist
    assert {f for f, m in xbrl_facts.FELT_MAPPING.items() if m.valgfri_nul} == whitelist
    for forbudt in (
        "revenue", "cfo", "total_debt", "cash_and_st_investments", "equity",
        "net_income", "ebit", "ebt", "tax", "capex", "sbc", "da", "diluted_shares",
    ):
        assert forbudt not in source_audit.VALGFRI_NUL_FELTER, forbudt
        assert xbrl_facts.FELT_MAPPING[forbudt].valgfri_nul is False, forbudt


@pytest.mark.parametrize(
    "example,tic,forventet",
    [
        (
            "microsoft", "MSFT",
            {
                "confirmed": 47,
                "weak": 0,
                "zero_no_line": 3,
                "no_source": 2,
                "valgfri_nul": {
                    "balance.pension_deficit", "balance.preferred_stock",
                    "balance.supplier_finance_programs",
                },
                "undtagelser": {
                    "fy.da", "ytd_current.da", "ytd_prior.da",
                    "fy.acquisitions", "ytd_current.acquisitions",
                    "ytd_prior.acquisitions",
                },
                "mangler": {
                    "fy.capitalized_software", "fy.other_income_net",
                },
                "kernefelter": 41,
                "bevist": 37,
                "andel": 0.9024,
            },
        ),
        (
            "nvidia", "NVDA",
            {
                "confirmed": 57,
                "weak": 0,
                "zero_no_line": 2,
                "no_source": 5,
                "valgfri_nul": {
                    "balance.pension_deficit", "balance.supplier_finance_programs",
                },
                "undtagelser": {
                    "fy.interest_paid", "balance.shares_outstanding_current",
                },
                "mangler": {
                    "balance.non_marketable_securities", "fy.capitalized_software",
                    "fy.other_income_net", "ytd_current.other_income_net",
                    "ytd_prior.other_income_net",
                },
                "kernefelter": 42,
                "bevist": 40,
                "andel": 0.9524,
            },
        ),
    ],
)
def test_kraev_xbrl_er_groen_med_valgfri_nul_og_undtagelser(
    copy_example, tmp_path, example, tic, forventet,
):
    from audit import receipt, source_audit

    model = copy_example(example)
    assert not list(model.parent.glob("10K_*.md"))
    assert not list(model.parent.glob("10Q_*.md"))
    _fjern_fakta(model.parent)
    _skriv_fakta(model.parent, tic)

    res = source_audit.audit(str(model), kraev_xbrl=True)
    assert res["errors"] == []
    assert not any("[XBRL-krav]" in e for e in res["errors"])
    assert res["confirmed"] == forventet["confirmed"]
    assert res["weak"] == forventet["weak"]
    assert res["zero_no_line"] == forventet["zero_no_line"]
    assert res["no_source"] == forventet["no_source"]
    daekning = res["fakta"]["daekning"]
    assert daekning["fallback"] == []
    assert set(daekning["valgfri_nul"]) == forventet["valgfri_nul"]
    assert set(daekning["undtagelser"]) == forventet["undtagelser"]
    assert set(daekning["mangler"]) == forventet["mangler"]
    kvit = receipt.kvittering(res)
    assert kvit["schema_version"] == 5
    assert kvit["hard_stops"] == 0
    assert kvit["kritiske_ubeviste"] == []
    assert kvit["kernefelter"] == forventet["kernefelter"]
    assert kvit["bevist"] == forventet["bevist"]
    assert kvit["andel_bevist"] == forventet["andel"]

    if tic == "NVDA":
        # Gyldige facts for da/acquisitions bruges fortsat normalt.
        for felt, koncept in (
            ("fy.da", "DepreciationDepletionAndAmortization"),
            ("fy.acquisitions", "PaymentsToAcquireBusinessesNetOfCashAcquired"),
        ):
            rec = res["fields"][felt]
            assert rec["status"] == "bekraeftet"
            assert rec["taxonomy"] == "us-gaap" and rec["concept"] == koncept
    else:
        # Aktive undtagelser uden fact forbliver ubeviste, også under strict.
        for noegle in forventet["undtagelser"]:
            rec = res["fields"][noegle]
            assert rec["status"] == "mangler"
            assert rec["dokumenteret_undtagelse"] is True
            assert "raekke" not in rec
    for noegle in forventet["undtagelser"]:
        assert res["fields"][noegle]["status"] == "mangler"
        assert res["fields"][noegle]["dokumenteret_undtagelse"] is True

    ud = tmp_path / f"krav_{tic}.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(ud)])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[XBRL-krav]" not in r.stdout
    cli_res = json.loads(ud.read_text(encoding="utf-8"))[0]
    assert cli_res["errors"] == []
    assert cli_res["confirmed"] == forventet["confirmed"]
    assert cli_res["weak"] == forventet["weak"]
    assert cli_res["filings"] == [f"fakta_{tic}.json"]
    assert receipt.kvittering(cli_res)["hard_stops"] == 0


def test_manglende_metadata_og_felter_i_faktafil_er_fail_closed(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def fjern_meta(doc):
        # Muteret faktafil: nye felter og valgfri_nul-metadata mangler.
        doc["field_map"].pop("pension_deficit", None)
        doc["field_map"].pop("diluted_shares", None)
        for refs in doc["field_map"].values():
            for ref in refs:
                ref.pop("valgfri_nul", None)
                ref.pop("undtagelse", None)

    fakta = _skriv_fakta(model.parent, "MSFT", mutator=fjern_meta)
    doc = json.loads(fakta.read_text(encoding="utf-8"))
    assert "pension_deficit" not in doc["field_map"]
    assert "diluted_shares" not in doc["field_map"]
    assert all("valgfri_nul" not in ref for refs in doc["field_map"].values() for ref in refs)

    res = source_audit.audit(str(model), kraev_xbrl=True)
    assert any("[XBRL-krav]" in e for e in res["errors"])
    for noegle in (
        "balance.preferred_stock", "balance.supplier_finance_programs",
        "balance.pension_deficit", "ytd_current.diluted_shares",
    ):
        rec = res["fields"][noegle]
        assert rec["status"] == "mangler", (noegle, rec)
        assert rec["status"] not in ("nul_uden_post", "bekraeftet")
        assert any("[XBRL-krav]" in e and noegle in e for e in res["errors"]), noegle
    daekning = res["fakta"]["daekning"]
    assert daekning["valgfri_nul"] == []
    assert set(daekning["mangler"]) >= {
        "balance.preferred_stock", "balance.supplier_finance_programs",
        "balance.pension_deficit", "ytd_current.diluted_shares",
    }
    # Undtagelsesfelterne er uafhængige af den muterede field_map og virker fortsat.
    assert len(daekning["undtagelser"]) == 6


def test_valgfri_nul_ikke_nul_uden_fact_giver_xbrl_krav_fejl(copy_example, tmp_path):
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["balance"]["preferred_stock"] = 12.5
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _skriv_fakta(model.parent, "MSFT")

    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["balance.preferred_stock"]
    assert rec["status"] == "mangler"
    assert rec["status"] != "nul_uden_post"
    assert rec.get("xbrl_krav")
    assert any(
        "[XBRL-krav]" in e and "balance.preferred_stock" in e for e in res["errors"]
    )
    daekning = res["fakta"]["daekning"]
    assert "balance.preferred_stock" not in daekning["valgfri_nul"]
    assert "balance.preferred_stock" in daekning["mangler"]

    out = tmp_path / "ikke_nul.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(out)])
    assert r.returncode == 1
    assert "[XBRL-krav]" in r.stdout
    cli_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert cli_res["fields"]["balance.preferred_stock"]["status"] == "mangler"


def test_kraev_xbrl_statisk_mapping_har_veto_over_muteret_metadata(copy_example):
    from audit import facts_matcher as fm
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["fy"]["revenue"] = 0.0
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def muter(doc):
        doc["facts"] = [
            f for f in doc["facts"]
            if not (
                f["taxonomy"] == "us-gaap"
                and f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            )
        ]
        for ref in doc["field_map"]["revenue"]:
            ref["valgfri_nul"] = True

    fakta = _skriv_fakta(model.parent, "MSFT", mutator=muter)
    doc = json.loads(fakta.read_text(encoding="utf-8"))
    # Adapteren følger dokumentets metadata ...
    assert fm.match_felt(
        doc, "revenue", 0.0, block="fy", end="2026-06-30", varighed="FY",
    )["status"] == fm.STATUS_NUL_UDEN_POST
    # ... men auditens statiske whitelist har veto, så feltet afvises fail-closed.
    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["fy.revenue"]
    assert rec["status"] == "mangler"
    assert rec.get("xbrl_krav")
    assert any("[XBRL-krav]" in e and "fy.revenue" in e for e in res["errors"])
    assert "fy.revenue" in res["fakta"]["daekning"]["mangler"]
    assert "fy.revenue" not in res["fakta"]["daekning"]["valgfri_nul"]


def test_model_uden_xbrl_exceptions_er_ikke_undtaget(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    _skriv_fakta(model.parent, "MSFT")
    data = json.loads(model.read_text(encoding="utf-8"))
    data.pop("xbrl_exceptions", None)
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    res = source_audit.audit(str(model), kraev_xbrl=True)
    for felt in (
        "fy.da", "ytd_current.da", "ytd_prior.da",
        "fy.acquisitions", "ytd_current.acquisitions", "ytd_prior.acquisitions",
    ):
        rec = res["fields"][felt]
        assert rec["status"] == "mangler"
        assert rec.get("xbrl_krav")
        assert "dokumenteret_undtagelse" not in rec
        assert any("[XBRL-krav]" in e and felt in e for e in res["errors"])
    assert res["fakta"]["daekning"]["undtagelser"] == []


def test_ugyldige_og_foraeldede_xbrl_exceptions_ignoreres(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    _skriv_fakta(model.parent, "MSFT")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["xbrl_exceptions"] = {
        "fy.da": {"reason": "", "period_end": "2026-06-30"},
        "ytd_current.da": {"reason": "grund", "period_end": "2026-13-01"},
        "ytd_prior.da": {"reason": "grund"},
        "fy.acquisitions": {"reason": "grund", "period_end": "2025-06-30"},
        "ytd_current.acquisitions": "ikke et objekt",
        "ytd_prior.acquisitions": {
            "reason": "grund", "period_end": "2025-09-30", "ekstra": 1,
        },
        "ukendt.da": {"reason": "grund", "period_end": "2026-06-30"},
        "fy.bogus": {"reason": "grund", "period_end": "2026-06-30"},
        "balance.": {"reason": "grund", "period_end": "2026-09-30"},
    }
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    res = source_audit.audit(str(model), kraev_xbrl=True)
    for felt in (
        "fy.da", "ytd_current.da", "ytd_prior.da",
        "fy.acquisitions", "ytd_current.acquisitions", "ytd_prior.acquisitions",
    ):
        rec = res["fields"][felt]
        assert rec["status"] == "mangler"
        assert rec.get("xbrl_krav")
        assert "dokumenteret_undtagelse" not in rec
        assert any("[XBRL-krav]" in e and felt in e for e in res["errors"])
    assert res["fakta"]["daekning"]["undtagelser"] == []
    assert any("ignoreret" in n for n in res["notes"])
    assert any("forældet" in n for n in res["notes"])
    assert any("ukendt" in n for n in res["notes"])
    assert any("ikke et kendt XBRL-mappet felt" in n for n in res["notes"])
    assert any("ukendte felter" in n for n in res["notes"])


def test_valgfri_nul_alle_tre_tilfaelde_i_audit(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def tilfoej_preferred(doc, vaerdi):
        skabelon = next(
            f for f in doc["facts"]
            if f["taxonomy"] == "us-gaap" and f["unit"] == "USD"
            and f["period_type"] == "instant" and f["period_end"] == "2026-09-30"
        )
        nyt = dict(skabelon)
        nyt["id"] = (
            "xbrl:MSFT:us-gaap:PreferredStockValue:USD:instant:2026-09-30:"
            f"test-{vaerdi}"
        )
        nyt["concept"] = "PreferredStockValue"
        nyt["label"] = "Preferred stock value"
        nyt["value"] = vaerdi
        nyt["locator"] = {
            **skabelon["locator"],
            "accn": "0000000000-26-000002",
            "filed": "2026-11-01",
        }
        doc["facts"].append(nyt)

    # 1) Fact findes og er 0: normal bekræftelse (ikke nul_uden_post).
    _skriv_fakta(
        model.parent, "MSFT", mutator=lambda doc: tilfoej_preferred(doc, 0),
    )
    res_nul_fact = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res_nul_fact["fields"]["balance.preferred_stock"]
    assert rec["status"] == "bekraeftet"
    assert rec["taxonomy"] == "us-gaap" and rec["concept"] == "PreferredStockValue"
    assert rec["status"] != "nul_uden_post"
    assert "balance.preferred_stock" in res_nul_fact["fakta"]["daekning"]["mappede"]
    assert res_nul_fact["errors"] == []

    # 2) Fact findes og er != 0, model er 0: forkert_vaerdi/hard stop, aldrig nul_uden_post.
    _skriv_fakta(
        model.parent, "MSFT", mutator=lambda doc: tilfoej_preferred(doc, 5_000_000),
    )
    res_forkert = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res_forkert["fields"]["balance.preferred_stock"]
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(5.0)
    assert rec["status"] != "nul_uden_post"
    # Forkert fact er den generiske mismatch-fejl (hard stop), ikke [XBRL-krav].
    assert any("balance.preferred_stock" in e and "[XBRL-krav]" not in e
               for e in res_forkert["errors"])
    assert not any("[XBRL-krav]" in e and "balance.preferred_stock" in e
                   for e in res_forkert["errors"])
    assert "balance.preferred_stock" in res_forkert["fakta"]["daekning"]["mappede"]
    assert "balance.preferred_stock" not in res_forkert["fakta"]["daekning"]["valgfri_nul"]

    # 3) Model != 0 uden fact: mangler/fejl, ikke nul_uden_post.
    data = json.loads(model.read_text(encoding="utf-8"))
    data["balance"]["pension_deficit"] = 7.5
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _skriv_fakta(model.parent, "MSFT")
    res_ikke_nul = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res_ikke_nul["fields"]["balance.pension_deficit"]
    assert rec["status"] == "mangler"
    assert rec["status"] != "nul_uden_post"
    assert rec.get("xbrl_krav")
    assert any("[XBRL-krav]" in e and "balance.pension_deficit" in e
               for e in res_ikke_nul["errors"])


def test_undtagelse_bruger_faktisk_fact_og_fanger_forkert_vaerdi(copy_example):
    from audit import source_audit

    model = copy_example("nvidia")

    def muter(doc):
        ramte = []
        for faktum in doc["facts"]:
            if (
                faktum["taxonomy"] == "us-gaap"
                and faktum["concept"] == "DepreciationDepletionAndAmortization"
                and faktum["unit"] == "USD"
                and faktum["period_start"] == "2025-01-27"
                and faktum["period_end"] == "2026-01-25"
            ):
                faktum["value"] = 9_999_000_000
                ramte.append(faktum)
        assert len(ramte) == 1

    _skriv_fakta(model.parent, "NVDA", mutator=muter)
    res = source_audit.audit(str(model))
    rec = res["fields"]["fy.da"]
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(9999.0)
    assert "dokumenteret_undtagelse" not in rec
    assert any("fy.da" in e and "Faktum" in e for e in res["errors"])
    assert "fy.da" not in res["fakta"]["daekning"]["undtagelser"]


def test_aktiv_undtagelse_overstyres_af_gyldigt_og_forkert_fact(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def tilfoej_da(doc, vaerdi):
        skabelon = next(
            f for f in doc["facts"]
            if f["taxonomy"] == "us-gaap" and f["unit"] == "USD"
            and f["period_type"] == "duration"
            and f["period_start"] == "2025-07-01" and f["period_end"] == "2026-06-30"
        )
        nyt = dict(skabelon)
        nyt["id"] = (
            "xbrl:MSFT:us-gaap:DepreciationDepletionAndAmortization:USD:"
            f"2025-07-01:2026-06-30:test-{vaerdi}"
        )
        nyt["concept"] = "DepreciationDepletionAndAmortization"
        nyt["label"] = "Depreciation, Depletion and Amortization"
        nyt["value"] = vaerdi
        doc["facts"].append(nyt)

    # MSFT fy.da er en aktiv undtagelse (period_end 2026-06-30), men et gyldigt fact vinder.
    _skriv_fakta(model.parent, "MSFT", mutator=lambda doc: tilfoej_da(doc, 38_534_000_000))
    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["fy.da"]
    assert rec["status"] == "bekraeftet"
    assert rec["taxonomy"] == "us-gaap"
    assert rec["concept"] == "DepreciationDepletionAndAmortization"
    assert "dokumenteret_undtagelse" not in rec
    assert res["errors"] == []
    assert "fy.da" in res["fakta"]["daekning"]["mappede"]
    assert "fy.da" not in res["fakta"]["daekning"]["undtagelser"]

    # Et forkert fact på et aktivt undtagelsesfelt er fortsat forkert_vaerdi/hard stop.
    _skriv_fakta(model.parent, "MSFT", mutator=lambda doc: tilfoej_da(doc, 9_999_000_000))
    res_forkert = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res_forkert["fields"]["fy.da"]
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(9999.0)
    assert "dokumenteret_undtagelse" not in rec
    assert any("fy.da" in e and "Faktum" in e for e in res_forkert["errors"])
    assert "fy.da" not in res_forkert["fakta"]["daekning"]["undtagelser"]


def test_valgfri_nul_gaelder_kun_balanceblokken(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    data = json.loads(model.read_text(encoding="utf-8"))
    data["ytd_current"]["preferred_stock"] = 0.0
    model.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _skriv_fakta(model.parent, "MSFT")

    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["ytd_current.preferred_stock"]
    assert rec["status"] != "nul_uden_post"
    assert rec["status"] == "mangler"
    assert rec.get("xbrl_krav")
    assert any(
        "[XBRL-krav]" in e and "ytd_current.preferred_stock" in e for e in res["errors"]
    )
    assert "ytd_current.preferred_stock" not in res["fakta"]["daekning"]["valgfri_nul"]


@pytest.mark.parametrize(
    "indhold",
    ["{ikke json", json.dumps({"schema_version": 1})],
    ids=["ugyldig_json", "ugyldigt_schema"],
)
def test_kraev_xbrl_med_ugyldig_faktafil(copy_example, tmp_path, indhold):
    from audit import source_audit

    model = copy_example("microsoft")
    (model.parent / "fakta_MSFT.json").write_text(indhold, encoding="utf-8")

    res = source_audit.audit(str(model), kraev_xbrl=True)
    assert any("[Fakta]" in e for e in res["errors"])
    assert any(
        "[XBRL-krav]" in e and "kræver en gyldig faktafil" in e for e in res["errors"]
    )
    assert any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
    assert "fakta" not in res
    assert res["checked"] == 0 and res["confirmed"] == 0
    assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in res["fields"])

    out = tmp_path / "ugyldig_fakta.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(out)])
    assert r.returncode == 1
    assert "[XBRL-krav]" in r.stdout
    cli_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert any("[Fakta]" in e for e in cli_res["errors"])
    assert any("[XBRL-krav]" in e for e in cli_res["errors"])
    assert cli_res["checked"] == 0 and cli_res["confirmed"] == 0


def test_kraev_xbrl_med_all_kraever_fakta_per_model(copy_example, tmp_path):
    import shutil

    model = copy_example("microsoft")
    rod = tmp_path / "projekt"
    mappe = rod / "examples" / "MICROSOFT"
    shutil.copytree(model.parent, mappe)
    _fjern_fakta(mappe)

    r = _run(audit_cmd() + ["--all", str(rod), "--kraev-xbrl", "--no-write"])
    assert r.returncode == 1
    assert "[XBRL-krav]" in r.stdout
    assert "kræver en gyldig faktafil" in r.stdout

    _skriv_fakta(mappe, "MSFT")
    r2 = _run(audit_cmd() + ["--all", str(rod), "--kraev-xbrl", "--no-write"])
    assert "kræver en gyldig faktafil" not in r2.stdout


def test_kraev_xbrl_statisk_mapping_kan_ikke_omgaas_af_muteret_field_map(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def fjern_revenue_fra_field_map(doc):
        assert "revenue" in doc["field_map"]
        doc["field_map"].pop("revenue")

    _skriv_fakta(model.parent, "MSFT", mutator=fjern_revenue_fra_field_map)

    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["fy.revenue"]
    assert rec["status"] == "mangler"
    assert rec.get("xbrl_krav")
    assert "raekke" not in rec and "kilde" not in rec
    assert any("[XBRL-krav]" in e and "fy.revenue" in e for e in res["errors"])
    daekning = res["fakta"]["daekning"]
    assert "fy.revenue" in daekning["mangler"]
    assert "fy.revenue" not in daekning["fallback"]
    assert "XBRL-fakta er 'mangler'" in daekning["grunde"]["fy.revenue"]


def test_kraev_xbrl_afviser_manglende_fact_og_umappet_felt_giver_ingen_kilde(
    copy_example, tmp_path,
):
    from audit import source_audit

    model = copy_example("microsoft")

    def fjern_revenue_og_umappe_other_income(doc):
        doc["facts"] = [
            f for f in doc["facts"]
            if not (
                f["taxonomy"] == "us-gaap"
                and f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            )
        ]
        doc["field_map"].pop("other_income_net", None)

    _skriv_fakta(model.parent, "MSFT", mutator=fjern_revenue_og_umappe_other_income)

    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["fy.revenue"]
    assert rec["status"] == "mangler"
    assert "raekke" not in rec and "kilde" not in rec
    assert rec.get("xbrl_krav")
    assert any(
        "[XBRL-krav]" in e and "fy.revenue" in e and "'mangler'" in e
        for e in res["errors"]
    )
    # Bevidst umappet felt er ingen kilde og bekræftes ikke.
    umappet = res["fields"]["fy.other_income_net"]
    assert umappet["status"] == "ingen_kilde"
    assert not any("fy.other_income_net" in e for e in res["errors"])
    daekning = res["fakta"]["daekning"]
    assert daekning["fallback"] == []
    assert "fy.other_income_net" in daekning["mangler"]
    assert "fy.revenue" in daekning["mangler"]

    # Standard uden flag: samme mangler, men uden [XBRL-krav].
    standard = source_audit.audit(str(model))
    assert standard["fields"]["fy.revenue"]["status"] == "mangler"
    assert standard["fields"]["fy.other_income_net"]["status"] == "ingen_kilde"
    assert standard["fakta"]["daekning"]["fallback"] == []
    assert any(
        "fy.revenue" in e and "XBRL-fakta" in e and "mangler" in e
        for e in standard["errors"]
    )
    assert not any("[XBRL-krav]" in e for e in standard["errors"])

    out = tmp_path / "krav_mangler.json"
    r = _run(audit_cmd() + [str(model), "--kraev-xbrl", "--no-write", "--json", str(out)])
    assert r.returncode == 1
    assert "[XBRL-krav]" in r.stdout
    cli_res = json.loads(out.read_text(encoding="utf-8"))[0]
    assert cli_res["fields"]["fy.revenue"]["status"] == "mangler"
    assert any("[XBRL-krav]" in e and "fy.revenue" in e for e in cli_res["errors"])


def test_kraev_xbrl_afviser_svagt_xbrl_felt(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")

    def lav_konflikt(doc):
        konflikt = None
        for faktum in doc["facts"]:
            if (
                faktum["taxonomy"] == "us-gaap"
                and faktum["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
                and faktum["unit"] == "USD"
                and faktum["period_start"] == "2025-07-01"
                and faktum["period_end"] == "2026-06-30"
            ):
                konflikt = dict(faktum)
                break
        assert konflikt is not None
        konflikt["id"] = f"{konflikt['id']}-konflikt"
        konflikt["value"] = 340_000_000_000
        doc["facts"].append(konflikt)

    _skriv_fakta(model.parent, "MSFT", mutator=lav_konflikt)
    res = source_audit.audit(str(model), kraev_xbrl=True)
    rec = res["fields"]["fy.revenue"]
    assert rec["status"] == "svagt"
    assert rec.get("xbrl_krav")
    assert any(
        "[XBRL-krav]" in e and "fy.revenue" in e and "'svagt'" in e
        for e in res["errors"]
    )
    daekning = res["fakta"]["daekning"]
    assert "fy.revenue" in daekning["svage"]
    assert "fy.revenue" not in daekning["mangler"]
    assert "XBRL-fakta er 'svagt'" in daekning["grunde"]["fy.revenue"]

    # Uden --kraev-xbrl kategoriseres et svagt XBRL-felt fortsat som svagt uden fejl.
    res2 = source_audit.audit(str(model))
    assert res2["errors"] == []
    assert res2["fields"]["fy.revenue"]["status"] == "svagt"
    assert not res2["fields"]["fy.revenue"].get("xbrl_krav")
    daekning2 = res2["fakta"]["daekning"]
    assert "fy.revenue" in daekning2["svage"]
    assert "fy.revenue" not in daekning2["mangler"]
    assert daekning2["fallback"] == []
    assert "XBRL-fakta er 'svagt'" in daekning2["grunde"]["fy.revenue"]


def test_eksplicit_fakta_har_forrang_for_auto_detect(copy_example):
    from audit import source_audit

    model = copy_example("microsoft")
    _skriv_fakta(model.parent, "MSFT")

    ramte = []

    def manipuler(doc):
        for faktum in doc["facts"]:
            if (
                faktum["taxonomy"] == "us-gaap"
                and faktum["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
                and faktum["unit"] == "USD"
                and faktum["period_start"] == "2025-07-01"
                and faktum["period_end"] == "2026-06-30"
            ):
                assert faktum["value"] == 331_839_000_000
                faktum["value"] = 340_000_000_000
                ramte.append(faktum)
        assert len(ramte) == 1

    eksplicit = _skriv_fakta(
        model.parent, "MSFT", filnavn="valgt_fakta.json", mutator=manipuler,
    )

    res_auto = source_audit.audit(str(model))
    assert res_auto["fakta"]["fil"] == "fakta_MSFT.json"
    assert res_auto["fields"]["fy.revenue"]["status"] == "bekraeftet"
    assert "fakta_MSFT.json" in res_auto["filings"]
    assert "valgt_fakta.json" not in res_auto["filings"]

    res_eksp = source_audit.audit(str(model), fakta_fil=str(eksplicit))
    assert res_eksp["fakta"]["fil"] == "valgt_fakta.json"
    assert res_eksp["fields"]["fy.revenue"]["status"] == "forkert_vaerdi"
    assert res_eksp["fields"]["fy.revenue"]["burde_vaere"] == pytest.approx(340000.0)
    assert "valgt_fakta.json" in res_eksp["filings"]
    assert "fakta_MSFT.json" not in res_eksp["filings"]
