from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ingestion import facts
from ingestion import xbrl_facts as xf

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "xbrl"


def _fixture(navn: str) -> dict:
    return json.loads((FIXTURES / navn).read_text(encoding="utf-8"))


def _minimal_fact(**overrides) -> dict:
    data = {
        "id": "xbrl:TEST:us-gaap:Revenues:USD:2025-01-01:2025-12-31:accn-1",
        "source": "xbrl",
        "label": "Revenues",
        "concept": "Revenues",
        "taxonomy": "us-gaap",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "period_type": "duration",
        "fy": 2025,
        "fp": "FY",
        "unit": "USD",
        "currency": "USD",
        "value": 123_000_000,
        "locator": {"accn": "accn-1", "filed": "2026-02-01"},
        "dimensions": {},
    }
    data.update(overrides)
    return data


def _minimal_dokument() -> dict:
    return {
        "schema_version": facts.SCHEMA_VERSION,
        "ticker": "TEST",
        "sources": [{"source": "xbrl", "url": "https://example.invalid/companyfacts.json",
                     "sha256": "abc123"}],
        "status": "OK",
        "status_koder": [],
        "field_map": {
            "revenue": [{
                "taxonomy": "us-gaap",
                "concept": "Revenues",
                "unit": "USD",
                "sign": 1,
                "period_type": "duration",
                "role": "latest",
            }],
        },
        "facts": [_minimal_fact()],
    }


def _koer_cli(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", "-m", "ingestion.xbrl_facts", *args],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def test_fact_og_dokument_roundtrip_json():
    raw = _minimal_dokument()
    doc = facts.valider_dokument(raw)
    assert isinstance(doc.facts[0], facts.Fact)
    assert doc.status == facts.KONTRAKT.OK
    assert doc.status_koder == []

    tekst = facts.til_json(doc)
    parsed = json.loads(tekst)
    assert parsed == doc.to_dict()
    assert parsed["schema_version"] == facts.SCHEMA_VERSION == 1
    assert set(parsed["facts"][0]) == set(facts.FACT_NOEGLER)
    assert "scale" not in parsed["facts"][0]

    tilbage = facts.fra_json(tekst)
    assert tilbage == doc
    assert tilbage.to_dict() == raw

    fact_tilbage = facts.Fact.from_dict(raw["facts"][0])
    assert fact_tilbage.to_dict() == raw["facts"][0]


def test_validering_af_version_status_og_statuskoder():
    raw = _minimal_dokument()

    for version in (0, 2, 1.0, "1", True, None):
        bad = copy.deepcopy(raw)
        bad["schema_version"] = version
        with pytest.raises(ValueError, match="schema_version"):
            facts.valider_dokument(bad)

    raw_mangler = copy.deepcopy(raw)
    del raw_mangler["facts"]
    with pytest.raises(ValueError, match="mangler"):
        facts.valider_dokument(raw_mangler)

    ukendt_status = copy.deepcopy(raw)
    ukendt_status["status"] = "MAYBE"
    with pytest.raises(ValueError, match="status"):
        facts.valider_dokument(ukendt_status)

    for status in ("OK", "INVALID"):
        ukendt_kode = copy.deepcopy(raw)
        ukendt_kode["status"] = status
        ukendt_kode["status_koder"] = ["UKENDT_KODE"]
        with pytest.raises(ValueError, match="Ukendt statuskode"):
            facts.valider_dokument(ukendt_kode)

    ok_med_invalid_kode = copy.deepcopy(raw)
    ok_med_invalid_kode["status_koder"] = ["TVETYDIGT_TABELVALG"]
    with pytest.raises(ValueError, match="Status OK"):
        facts.valider_dokument(ok_med_invalid_kode)

    invalid = copy.deepcopy(raw)
    invalid["status"] = "INVALID"
    invalid["status_koder"] = ["TVETYDIGT_TABELVALG"]
    assert facts.valider_dokument(invalid).status_koder == ["TVETYDIGT_TABELVALG"]

    invalid_tom = copy.deepcopy(raw)
    invalid_tom["status"] = "INVALID"
    invalid_tom["status_koder"] = []
    assert facts.valider_dokument(invalid_tom).status == "INVALID"

    legacy = copy.deepcopy(raw)
    legacy["status"] = "LEGACY"
    assert facts.valider_dokument(legacy).status == "LEGACY"

    legacy_med_kode = copy.deepcopy(raw)
    legacy_med_kode["status"] = "LEGACY"
    legacy_med_kode["status_koder"] = ["TVETYDIGT_TABELVALG"]
    with pytest.raises(ValueError, match="LEGACY"):
        facts.valider_dokument(legacy_med_kode)

    ikke_liste = copy.deepcopy(raw)
    ikke_liste["status_koder"] = "TVETYDIGT_TABELVALG"
    with pytest.raises(ValueError, match="status_koder"):
        facts.valider_dokument(ikke_liste)


def test_paakraevede_felter_og_ugyldige_facts_afvises():
    raw = _minimal_dokument()

    for noegle in facts.DOKUMENT_NOEGLER:
        bad = copy.deepcopy(raw)
        del bad[noegle]
        with pytest.raises(ValueError, match="mangler"):
            facts.valider_dokument(bad)

    for mutation in (
        {"id": ""},
        {"source": "web"},
        {"period_type": "snapshot"},
        {"period_start": None},
        {"period_start": "2026-01-01"},
        {"value": float("nan")},
        {"value": 10 ** 400},
        {"value": True},
        {"unit": ""},
        {"concept": ""},
        {"period_end": "ikke-dato"},
        {"period_end": "20251231"},
        {"period_end": "2025-W01-1"},
    ):
        bad = copy.deepcopy(raw)
        bad["facts"] = [_minimal_fact(**mutation)]
        with pytest.raises(ValueError):
            facts.valider_dokument(bad)

    for ugyldigt_fortegn in (1.0, True, 0, 2, -2.0):
        bad_sign = copy.deepcopy(raw)
        bad_sign["field_map"]["revenue"][0]["sign"] = ugyldigt_fortegn
        with pytest.raises(ValueError, match="sign"):
            facts.valider_dokument(bad_sign)

    instant = copy.deepcopy(raw)
    instant["facts"] = [_minimal_fact(period_type="instant", period_start="2025-01-01")]
    with pytest.raises(ValueError):
        facts.valider_dokument(instant)

    dublet = copy.deepcopy(raw)
    dublet["facts"] = [_minimal_fact(), _minimal_fact()]
    with pytest.raises(ValueError, match="dubleret"):
        facts.valider_dokument(dublet)

    ugyldig_kilde = copy.deepcopy(raw)
    ugyldig_kilde["sources"] = [{"source": "web", "url": "https://example.invalid"}]
    with pytest.raises(ValueError, match="source"):
        facts.valider_dokument(ugyldig_kilde)

    ugyldig_ref = copy.deepcopy(raw)
    ugyldig_ref["field_map"] = {"revenue": [{"taxonomy": "us-gaap"}]}
    with pytest.raises(ValueError, match="concept"):
        facts.valider_dokument(ugyldig_ref)


def test_kilder_er_kun_xbrl():
    assert facts.KILDER == ("xbrl",)
    for kilde in ("html", "pdf"):
        bad = _minimal_dokument()
        bad["facts"] = [_minimal_fact(source=kilde)]
        with pytest.raises(ValueError, match="ukendt source"):
            facts.valider_dokument(bad)
        bad_src = _minimal_dokument()
        bad_src["sources"] = [{"source": kilde, "url": "https://example.invalid"}]
        with pytest.raises(ValueError, match="source"):
            facts.valider_dokument(bad_src)


def test_field_map_metadata_roundtrip_og_bagudkompatibilitet():
    # Gammel ref uden metadata er fortsat gyldig.
    gammel = _minimal_dokument()
    assert "valgfri_nul" not in gammel["field_map"]["revenue"][0]
    assert facts.valider_dokument(gammel).status == "OK"

    # Metadata-only valgfri_nul-ref uden falsk taxonomy/concept er gyldig og bevares.
    raw = _minimal_dokument()
    raw["field_map"]["pension_deficit"] = [{
        "unit": "USD", "sign": 1, "period_type": "instant", "role": "latest",
        "valgfri_nul": True,
    }]
    doc = facts.valider_dokument(raw)
    tilbage = facts.fra_json(facts.til_json(doc))
    assert tilbage.to_dict()["field_map"]["pension_deficit"] == raw["field_map"]["pension_deficit"]

    # Ugyldige eller ukendte metadata afvises i den kanoniske kontrakt.
    for meta in (
        {"valgfri_nul": "ja"},
        {"valgfri_nul": None},
        {"ukendt_metadata": True},
        {"undtagelse": "gammelt globalt flag"},
    ):
        bad = _minimal_dokument()
        bad["field_map"]["revenue"][0].update(meta)
        with pytest.raises(ValueError):
            facts.valider_dokument(bad)

    # En tagløs ref uden valgfri_nul er fortsat ugyldig.
    bad = _minimal_dokument()
    bad["field_map"]["pension_deficit"] = [{
        "unit": "USD", "sign": 1, "period_type": "instant", "role": "latest",
    }]
    with pytest.raises(ValueError, match="taxonomy"):
        facts.valider_dokument(bad)


def test_til_dokument_msft_og_nvda_bevarer_raa_fakta():
    for navn, eksempel in (("MSFT", "MICROSOFT"), ("NVDA", "NVIDIA")):
        data = _fixture(f"{navn}_companyfacts_real.json")
        doc = xf.til_dokument(data, ticker=navn)
        assert doc["schema_version"] == facts.SCHEMA_VERSION == 1
        assert doc["ticker"] == navn
        assert doc["status"] == "OK" and doc["status_koder"] == []
        assert doc["sources"][0]["source"] == "xbrl"
        assert len(doc["sources"][0]["url"]) > 0
        assert doc["facts"]

        # Validering og round-trip gennem den kanoniske kontrakt.
        valid = facts.valider_dokument(doc)
        assert facts.fra_json(facts.til_json(doc)).to_dict() == doc
        assert len(valid.facts) == len(doc["facts"])

        raa = xf.udtraek_fakta(data, ticker=navn)
        assert len(doc["facts"]) == len(raa)
        def sorteringsnoegle(raekke):
            return tuple("" if v is None else str(v) for v in raekke)

        raa_noegler = sorted(
            (
                (
                    f["taxonomy"], f["concept"], f["unit"], f["value"],
                    f["start"], f["end"], f["period_type"], f["fy"], f["fp"],
                    f["accn"], f["filed"], f["form"],
                )
                for f in raa
            ),
            key=sorteringsnoegle,
        )
        dok_noegler = sorted(
            (
                (
                    f["taxonomy"], f["concept"], f["unit"], f["value"],
                    f["period_start"], f["period_end"], f["period_type"], f["fy"], f["fp"],
                    f["locator"].get("accn"), f["locator"].get("filed"),
                    f["locator"].get("form"),
                )
                for f in doc["facts"]
            ),
            key=sorteringsnoegle,
        )
        assert dok_noegler == raa_noegler
        assert len({f["id"] for f in doc["facts"]}) == len(doc["facts"])
        for f in doc["facts"]:
            assert set(f) == set(facts.FACT_NOEGLER)
            assert "scale" not in f
            if f["unit"] == "USD":
                assert f["currency"] == "USD"
            elif f["unit"] == "shares":
                assert f["currency"] is None

    msft = xf.til_dokument(_fixture("MSFT_companyfacts_real.json"), ticker="MSFT")
    rev = next(
        f for f in msft["facts"]
        if f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
        and f["period_start"] == "2025-07-01" and f["period_end"] == "2026-06-30"
        and f["unit"] == "USD"
    )
    assert rev["value"] == 331_839_000_000
    assert rev["label"] == "Revenue from Contract with Customer, Excluding Assessed Tax"
    assert rev["locator"]["accn"] == "0001193125-26-323660"
    assert rev["locator"]["filed"] == "2026-07-29"
    assert rev["locator"]["form"] == "10-K"
    assert rev["locator"]["frame"] == "CY2026"

    # Ikke-mappede koncepter i det trimmede uddrag kommer ikke med udtrækket.
    koncepter = {f["concept"] for f in msft["facts"]}
    assert "Depreciation" not in koncepter
    assert "AmortizationOfIntangibleAssets" not in koncepter
    assert "CustomNonGaapMetric" not in koncepter
    assert "ExtensionMetric" not in koncepter


def test_til_dokument_field_map_adskilt_fra_facts():
    doc = xf.til_dokument(_fixture("MSFT_companyfacts_real.json"), ticker="MSFT")
    assert set(doc["field_map"]) == set(xf.FELT_MAPPING)
    for felt, mapping in xf.FELT_MAPPING.items():
        refs = doc["field_map"][felt]
        if mapping.sumregel is not None:
            regel = refs[0]
            assert regel["type"] == "total_first_sum"
            assert "taxonomy" not in regel and "concept" not in regel
            assert isinstance(regel.get("allow_total_only"), bool)
            assert [r["concept"] for r in regel["total"]] == [
                k.concept for k in mapping.sumregel.total
            ]
            assert [[r["concept"] for r in gruppe] for gruppe in regel["parts"]] == [
                [k.concept for k in gruppe] for gruppe in mapping.sumregel.dele
            ]
            simple_refs = refs[1:]
        elif not mapping.koncepter:
            assert len(refs) == 1 and refs[0].get("valgfri_nul") is True
            assert "taxonomy" not in refs[0] and "concept" not in refs[0]
            simple_refs = []
        else:
            simple_refs = refs
        assert [r["concept"] for r in simple_refs] == [k.concept for k in mapping.koncepter]
        assert [r["taxonomy"] for r in simple_refs] == [
            k.taxonomy for k in mapping.koncepter
        ]
        assert all(r["unit"] == mapping.enhed for r in refs)
        assert all(r["sign"] == mapping.fortegn for r in refs)
        assert all(r["period_type"] == mapping.periode_type for r in refs)
        assert all("value" not in r and "id" not in r for r in refs)
        assert all(
            r.get("valgfri_nul") is (True if mapping.valgfri_nul else None)
            for r in refs
        )
        assert all("undtagelse" not in r for r in refs)
    assert doc["field_map"]["net_ppe_prior"][0]["role"] == "prior"
    assert doc["field_map"]["net_ppe_current"][0]["role"] == "latest"
    assert [r["concept"] for r in doc["field_map"]["capex"]] == [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ]
    assert "InterestExpense" not in {
        r["concept"] for r in doc["field_map"]["interest_paid"]
    }
    cash = doc["field_map"]["cash_and_st_investments"]
    assert len(cash) == 1 and cash[0]["type"] == "total_first_sum"
    assert cash[0]["allow_total_only"] is True
    assert [r["concept"] for r in cash[0]["total"]] == [
        "CashCashEquivalentsAndShortTermInvestments",
    ]
    assert [r["concept"] for r in cash[0]["parts"][1]] == [
        "ShortTermInvestments", "MarketableSecuritiesCurrent", "DebtSecuritiesCurrent",
    ]
    assert doc["field_map"]["total_debt"][0]["type"] == "total_first_sum"
    assert [
        [r["concept"] for r in gruppe]
        for gruppe in doc["field_map"]["total_debt"][0]["parts"]
    ] == [["LongTermDebtNoncurrent"], ["LongTermDebtCurrent"]]
    intangibles = doc["field_map"]["intangibles"]
    assert intangibles[0]["type"] == "total_first_sum"
    assert [r["concept"] for r in intangibles[1:]] == [
        "FiniteLivedIntangibleAssetsNet",
        "IndefiniteLivedIntangibleAssetsExcludingGoodwill",
    ]

    for f in doc["facts"]:
        assert "field_map" not in f
        assert "facts" not in f


def test_xbrl_input_kraever_kanoniske_datoer():
    concept = "RevenueFromContractWithCustomerExcludingAssessedTax"
    cf = {
        "facts": {"us-gaap": {concept: {"units": {"USD": [
            {"val": 123, "start": "20250101", "end": "2025-12-31"},
            {"val": 456, "start": "2025-01-01", "end": "20251231"},
            {"val": 789, "start": "2025-01-01", "end": "2025-W01-1"},
        ]}}}},
    }
    assert xf.udtraek_fakta(cf) == []

    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_real.json"))
    for ugyldig in ("20250101", "2025-W01-1"):
        with pytest.raises(ValueError):
            xf.vaelg_faktum(fakta, "revenue", start_dato=ugyldig)
        with pytest.raises(ValueError):
            xf.vaelg_faktum(fakta, "revenue", slut_dato=ugyldig)


def test_til_dokument_tomt_udtraek_er_invalid_og_dokumenterer_konventionen():
    for tomt in ({}, {"facts": {}}, {"facts": {"us-gaap": {}}}):
        doc = xf.til_dokument(tomt, ticker="TOM")
        assert doc["facts"] == []
        assert doc["status"] == "INVALID"
        assert doc["status_koder"] == []
        assert doc["field_map"]
        assert facts.valider_dokument(doc).status == "INVALID"


def test_til_dokument_med_egne_sources():
    data = _fixture("NVDA_companyfacts_real.json")
    kilder = [{"source": "xbrl", "accession": "0001045810-26-000001", "sha256": "deadbeef"}]
    doc = xf.til_dokument(data, ticker="NVDA", sources=kilder)
    assert doc["sources"] == kilder
    assert facts.valider_dokument(doc).sources == kilder


def test_cli_format_dokument_offline(tmp_path):
    fixture = FIXTURES / "MSFT_companyfacts_real.json"
    r = _koer_cli(["--input", str(fixture), "--ticker", "MSFT", "--format", "dokument"])
    assert r.returncode == 0, r.stderr
    parsed = json.loads(r.stdout)
    assert facts.valider_dokument(parsed).status == "OK"

    # Direkte til_dokument beholder SEC-standarden; --input bærer lokal filproveniens.
    default_doc = xf.til_dokument(_fixture("MSFT_companyfacts_real.json"), ticker="MSFT")
    assert default_doc["sources"][0]["url"].startswith("https://data.sec.gov/")
    assert parsed["facts"] == default_doc["facts"]
    assert parsed["field_map"] == default_doc["field_map"]
    assert parsed["status"] == default_doc["status"] == "OK"
    assert len(parsed["sources"]) == 1
    kilde = parsed["sources"][0]
    assert kilde["source"] == "xbrl"
    assert kilde["fil"] == str(fixture)
    forventet_sha = hashlib.sha256(
        fixture.read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()
    assert kilde["sha256"] == forventet_sha
    assert "url" not in kilde
    assert "data.sec.gov" not in json.dumps(parsed["sources"])

    ud = tmp_path / "msft_dokument.json"
    r2 = _koer_cli([
        "--input", str(fixture), "--ticker", "MSFT", "--format", "dokument",
        "--json", str(ud),
    ])
    assert r2.returncode == 0, r2.stderr
    assert r2.stdout == ""
    assert facts.fra_json(ud.read_text(encoding="utf-8")).ticker == "MSFT"

    # Standardformatet er fortsat den gamle rapport.
    r3 = _koer_cli(["--input", str(fixture), "--ticker", "MSFT"])
    assert r3.returncode == 0, r3.stderr
    gammel = json.loads(r3.stdout)
    assert "fakta_antal" in gammel and "mapped_felter" in gammel
    assert "field_map" not in gammel
