from __future__ import annotations

import ast
import copy
import json
from pathlib import Path

import pytest

from audit import facts_matcher as fm
from ingestion import facts as fakta_kontrakt
from ingestion import xbrl_facts as xf

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "xbrl"


def _fixture(navn: str) -> dict:
    return json.loads((FIXTURES / navn).read_text(encoding="utf-8"))


_DOKUMENTER: dict[str, dict] = {}
_REAL_DOKUMENTER: dict[str, dict] = {}


def _dokument(navn: str) -> dict:
    """Syntetisk edge-case-dokument til de oprindelige unit-tests."""
    if navn not in _DOKUMENTER:
        _DOKUMENTER[navn] = xf.til_dokument(
            _fixture(f"{navn}_companyfacts_synthetic.json"), ticker=navn
        )
    return copy.deepcopy(_DOKUMENTER[navn])


def _real_dokument(navn: str) -> dict:
    """Kanonisk dokument bygget fra det trimmede SEC-companyfacts-uddrag."""
    if navn not in _REAL_DOKUMENTER:
        _REAL_DOKUMENTER[navn] = xf.til_dokument(
            _fixture(f"{navn}_companyfacts_real.json"), ticker=navn
        )
    return copy.deepcopy(_REAL_DOKUMENTER[navn])


def _minimal_dokument(*, value=0, unit="USD", currency="USD", expected_unit="USD", sign=1) -> dict:
    faktum = {
        "id": "xbrl:TEST:us-gaap:PaymentsOfDividendsCommonStock:USD:2025-01-01:2025-12-31:a1",
        "source": "xbrl",
        "label": "Payments of dividends, common stock",
        "concept": "PaymentsOfDividendsCommonStock",
        "taxonomy": "us-gaap",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "period_type": "duration",
        "fy": 2025,
        "fp": "FY",
        "unit": unit,
        "currency": currency,
        "value": value,
        "locator": {"accn": "0000000000-26-000001", "filed": "2026-02-01", "form": "10-K"},
        "dimensions": {},
    }
    doc = {
        "schema_version": 1,
        "ticker": "TEST",
        "sources": [{"source": "xbrl", "url": "https://example.invalid/companyfacts.json"}],
        "status": "OK",
        "status_koder": [],
        "field_map": {
            "dividends": [{
                "taxonomy": "us-gaap",
                "concept": "PaymentsOfDividendsCommonStock",
                "unit": expected_unit,
                "sign": sign,
                "period_type": "duration",
                "role": "latest",
            }],
        },
        "facts": [faktum],
    }
    fakta_kontrakt.valider_dokument(doc)
    return doc


def _find_fact(doc: dict, **kriterier) -> dict:
    for f in doc["facts"]:
        match = True
        for noegle, forventet in kriterier.items():
            if noegle.startswith("locator."):
                if f["locator"].get(noegle.split(".", 1)[1]) != forventet:
                    match = False
                    break
            elif f.get(noegle) != forventet:
                match = False
                break
        if match:
            return f
    raise AssertionError(f"fandt ingen fact med {kriterier}")


def test_kendte_msft_fakta_bekraeftes_med_proveniens():
    doc = _dokument("MSFT")

    rec = fm.match_felt(
        doc, "revenue", 331839.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec["status"] == "bekraeftet"
    assert rec["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert rec["taxonomy"] == "us-gaap"
    assert rec["enhed"] == "USD"
    assert rec["skala"] == "mio."
    assert rec["fortegn"] == 1
    assert rec["periode"] == {
        "start": "2025-07-01", "end": "2026-06-30", "type": "duration",
    }
    assert rec["accn"] == "0000950170-26-000001"
    assert rec["filed"] == "2026-07-30"
    assert rec["form"] == "10-K"
    assert rec["kolonne_bevist"] is True
    assert rec["kilde"].startswith("https://data.sec.gov/")

    # Restatement: seneste filed (10-Q/A) vinder over den oprindelige 10-Q.
    q1 = fm.match_felt(
        doc, "revenue", 92279.0, period_type="duration", end="2026-09-30",
        varighed="3M", form="10-Q",
    )
    assert q1["status"] == "bekraeftet"
    assert q1["accn"] == "0000950170-26-000015"
    assert q1["form"] == "10-Q/A"
    assert q1["periode"]["start"] == "2026-07-01"

    for felt, vaerdi in (
        ("cogs", 106374.0), ("ebit", 155237.0), ("ebt", 165934.0), ("tax", 32185.0),
        ("net_income", 133749.0), ("cfo", 182935.0), ("capex", 115948.0),
        ("sbc", 12405.0), ("da", 38534.0), ("interest_paid", 1500.0),
        ("buybacks", 22271.0), ("dividends", 26445.0), ("acquisitions", 1743.0),
    ):
        r = fm.match_felt(
            doc, felt, vaerdi, period_type="duration", end="2026-06-30", varighed="FY",
        )
        assert r["status"] == "bekraeftet", (felt, r)
        assert r["enhed"] == "USD" and r["fortegn"] == 1

    shares = fm.match_felt(
        doc, "weighted_average_diluted_shares", 7453.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert shares["status"] == "bekraeftet"
    assert shares["enhed"] == "shares"

    balance = fm.match_felter(
        doc,
        {
            "equity": 470509.0,
            "goodwill": 119646.0,
            "net_ppe_current": 346844.0,
            "net_ppe_prior": 313076.0,
            "accounts_receivable": 62084.0,
            "inventory": 1835.0,
            "accounts_payable": 42625.0,
        },
        block="balance",
    )
    assert all(r["status"] == "bekraeftet" for r in balance.values()), balance
    assert "balance.equity" in balance and "equity" not in balance
    assert balance["balance.net_ppe_current"]["periode"]["end"] == "2026-09-30"
    assert balance["balance.net_ppe_prior"]["periode"]["end"] == "2026-06-30"


def test_kendte_nvda_fakta_og_periodevalg_3m_9m_fy():
    doc = _dokument("NVDA")

    def rev(vaerdi, **filtre):
        return fm.match_felt(doc, "revenue", vaerdi, period_type="duration", **filtre)

    assert rev(215938.0, end="2026-01-25", varighed="FY")["status"] == "bekraeftet"
    assert rev(293681.0, end="2026-10-25", varighed="9M")["status"] == "bekraeftet"
    assert rev(147811.0, end="2025-10-26", varighed="9M")["status"] == "bekraeftet"

    q3 = rev(57006.0, end="2025-10-26", varighed="3M")
    assert q3["status"] == "bekraeftet"
    assert q3["periode"] == {
        "start": "2025-07-28", "end": "2025-10-26", "type": "duration",
    }
    assert q3["fp"] == "Q3"

    # Samme slutdato har både 3M og 9M: uden varighed/start afvises tvetydigheden.
    tvetydig = rev(147811.0, end="2025-10-26")
    assert tvetydig["status"] == fm.STATUS_SVAGT
    assert "tvetydig" in tvetydig["grund"]

    for felt, vaerdi in (
        ("ebit", 130387.0), ("ebt", 141450.0), ("tax", 21383.0),
        ("net_income", 120067.0), ("cfo", 102718.0), ("capex", 6042.0),
        ("interest_paid", 259.0), ("buybacks", 40086.0), ("dividends", 974.0),
    ):
        r = fm.match_felt(
            doc, felt, vaerdi, period_type="duration", end="2026-01-25", varighed="FY",
        )
        assert r["status"] == "bekraeftet", (felt, r)

    balance = fm.match_felter(
        doc,
        {
            "equity": 266666.0,
            "goodwill": 26451.0,
            "net_ppe_current": 19227.0,
            "net_ppe_prior": 10383.0,
            "shares_outstanding_current": 24063.0,
        },
        period_type="instant",
    )
    assert all(r["status"] == "bekraeftet" for r in balance.values()), balance
    assert "equity" in balance and "balance.equity" not in balance


def test_adapter_validerer_dokumentkontrakten_selv():
    base = _dokument("MSFT")
    ugyldige = []
    ikke_ok = []

    def _variant(samling, mutator):
        doc = copy.deepcopy(base)
        mutator(doc)
        samling.append(doc)

    _variant(ugyldige, lambda d: d.update(schema_version=999))
    _variant(ugyldige, lambda d: d.update(schema_version=1.0))
    _variant(ugyldige, lambda d: d.update(schema_version="1"))
    _variant(ugyldige, lambda d: d.update(status_koder=["TVETYDIGT_TABELVALG"]))
    _variant(ugyldige, lambda d: d.update(status="LEGACY", status_koder=["TVETYDIGT_TABELVALG"]))
    _variant(ugyldige, lambda d: d.update(status_koder=["UKENDT_KODE"]))
    _variant(ugyldige, lambda d: d.update(status="MAYBE"))
    _variant(ugyldige, lambda d: d.pop("field_map"))
    _variant(ugyldige, lambda d: d.pop("facts"))
    _variant(ugyldige, lambda d: d.pop("sources"))
    _variant(ugyldige, lambda d: d["field_map"]["revenue"][0].update(sign=1.0))
    _variant(ugyldige, lambda d: d["field_map"]["revenue"][0].update(sign=True))
    _variant(ikke_ok, lambda d: d.update(status="INVALID", status_koder=[]))
    _variant(ikke_ok, lambda d: d.update(status="LEGACY", status_koder=[]))

    for doc in ugyldige:
        with pytest.raises(ValueError):
            fakta_kontrakt.valider_dokument(doc)
    for doc in ugyldige + ikke_ok:
        rec = fm.match_felt(
            doc, "revenue", 331839.0,
            period_type="duration", end="2026-06-30", varighed="FY",
        )
        assert rec["status"] == fm.STATUS_MANGLER, rec
        assert rec["grund"]
    for doc in ikke_ok:
        assert fakta_kontrakt.valider_dokument(doc).status in ("INVALID", "LEGACY")

    with_fejl = copy.deepcopy(base)
    with_fejl["schema_version"] = 999
    assert "schema_version" in fm.match_felt(
        with_fejl, "revenue", 331839.0, period_type="duration", end="2026-06-30",
    )["grund"]
    with_fejl = copy.deepcopy(base)
    with_fejl["status_koder"] = ["TVETYDIGT_TABELVALG"]
    assert "statuskoder" in fm.match_felt(
        with_fejl, "revenue", 331839.0, period_type="duration", end="2026-06-30",
    )["grund"]
    with_fejl = copy.deepcopy(base)
    with_fejl["status"] = "INVALID"
    with_fejl["status_koder"] = []
    assert "dokumentstatus" in fm.match_felt(
        with_fejl, "revenue", 331839.0, period_type="duration", end="2026-06-30",
    )["grund"]


def test_stram_xbrl_tolerance_og_nul_er_praecis():
    doc_02 = _minimal_dokument(value=200_000)
    rec = fm.match_felt(doc_02, "dividends", 0.7, block="fy", end="2025-12-31", varighed="FY")
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(0.2)

    doc_100 = _minimal_dokument(value=100_000_000)
    for model_vaerdi, forventet in (
        (100.009, "bekraeftet"),
        (99.991, "bekraeftet"),
        (100.011, "forkert_vaerdi"),
        (99.989, "forkert_vaerdi"),
    ):
        r = fm.match_felt(
            doc_100, "dividends", model_vaerdi, block="fy", end="2025-12-31", varighed="FY",
        )
        assert r["status"] == forventet, (model_vaerdi, r)

    doc_nul = _minimal_dokument(value=0)
    assert fm.match_felt(
        doc_nul, "dividends", 0.0, block="fy", end="2025-12-31", varighed="FY",
    )["status"] == "bekraeftet"
    assert fm.match_felt(
        doc_nul, "dividends", 0.005, block="fy", end="2025-12-31", varighed="FY",
    )["status"] == "forkert_vaerdi"
    doc_lille = _minimal_dokument(value=4_000)
    assert fm.match_felt(
        doc_lille, "dividends", 0.0, block="fy", end="2025-12-31", varighed="FY",
    )["status"] == "forkert_vaerdi"


def test_instant_kraever_eksakt_balancedato_og_prior_er_naermeste_tidligere():
    doc = _dokument("MSFT")

    assert fm.match_felt(
        doc, "net_ppe_current", 346844.0, block="balance", end="2026-09-30",
    )["status"] == "bekraeftet"
    for ugyldig_dato in ("2030-01-01", "2026-09-29"):
        rec = fm.match_felt(
            doc, "net_ppe_current", 346844.0, block="balance", end=ugyldig_dato,
        )
        assert rec["status"] == fm.STATUS_MANGLER

    prior = fm.match_felt(
        doc, "net_ppe_prior", 313076.0, block="balance", end="2026-09-30",
    )
    assert prior["status"] == "bekraeftet"
    assert prior["periode"]["end"] == "2026-06-30"
    assert fm.match_felt(
        doc, "net_ppe_prior", 313076.0, block="balance", end="2030-01-01",
    )["status"] == fm.STATUS_MANGLER
    assert fm.match_felt(
        doc, "net_ppe_prior", 313076.0, block="balance", end="2026-06-30",
    )["status"] == fm.STATUS_MANGLER


def test_store_heltal_og_ikke_kanoniske_datoer_afvises_paent():
    doc = _dokument("MSFT")
    with pytest.raises(ValueError):
        fm.match_felt(
            doc, "revenue", 10 ** 400,
            period_type="duration", end="2026-06-30", varighed="FY",
        )

    raa = _minimal_dokument(value=1_000_000)
    raa["facts"][0]["value"] = 10 ** 400
    rec = fm.match_felt(raa, "dividends", 1.0, block="fy", varighed="FY")
    assert rec["status"] == fm.STATUS_MANGLER
    assert "numerisk" in rec["grund"]

    for ugyldig in ("20251231", "2025-W01-1", "2025-12-31T00:00:00"):
        with pytest.raises(ValueError):
            fm.match_felt(raa, "dividends", 1.0, block="fy", end=ugyldig)


def test_match_felter_blokpraefiks_og_receipt_integration():
    from audit import receipt

    doc = _dokument("MSFT")
    felter = fm.match_felter(
        doc,
        {"revenue": 331839.0, "cfo": 182935.0, "capex": 115948.0, "sbc": 12405.0},
        block="fy", end="2026-06-30", varighed="FY",
    )
    assert set(felter) == {"fy.revenue", "fy.cfo", "fy.capex", "fy.sbc"}
    assert all(r["status"] == "bekraeftet" for r in felter.values())
    assert all(r["kolonne_bevist"] is True for r in felter.values())

    res = {"model": "model_MSFT.json", "fields": felter, "errors": []}
    kvit = receipt.kvittering(res)
    assert kvit["schema_version"] == 5
    assert kvit["kernefelter"] == 4
    assert kvit["bevist"] == 4
    assert kvit["hard_stops"] == 0
    assert kvit["kritiske_ubeviste"] == []

    klasser = receipt.klasse_bevis(res)
    assert klasser["klasser"]["A"]["felter"] == 3
    assert klasser["klasser"]["A"]["beviste"] == 3
    assert klasser["klasser"]["B"]["felter"] == 1
    assert klasser["klasser"]["B"]["beviste"] == 1
    assert klasser["a_ubeviste"] == []


def test_manipuleret_fact_giver_forkert_vaerdi_med_burde_vaere():
    doc = _dokument("MSFT")
    faktum = _find_fact(
        doc,
        taxonomy="us-gaap",
        concept="RevenueFromContractWithCustomerExcludingAssessedTax",
        unit="USD",
        period_start="2025-07-01",
        period_end="2026-06-30",
    )
    faktum["value"] = 340_000_000_000

    rec = fm.match_felt(
        doc, "revenue", 331839.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec["status"] == "forkert_vaerdi"
    assert rec["burde_vaere"] == pytest.approx(340000.0)
    assert rec["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert rec["accn"] == "0000950170-26-000001"
    assert rec["kolonne_bevist"] is True

    original = _dokument("MSFT")
    forkert_model = fm.match_felt(
        original, "revenue", 999999.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert forkert_model["status"] == "forkert_vaerdi"
    assert forkert_model["burde_vaere"] == pytest.approx(331839.0)


def test_manglende_fact_giver_aldrig_bekraeftet_eller_nul_uden_post():
    doc = _dokument("MSFT")
    for model_vaerdi in (331839.0, 0.0):
        rec = fm.match_felt(
            doc, "revenue", model_vaerdi,
            period_type="duration", end="2030-12-31", varighed="FY",
        )
        assert rec["status"] == fm.STATUS_MANGLER
        assert rec["status"] not in ("bekraeftet", "nul_uden_post", "nul_men_raekke_findes")
        assert "grund" in rec and rec["grund"]

    umappet = fm.match_felt(doc, "other_income_net", 0.0, period_type="duration")
    assert umappet["status"] == fm.STATUS_MANGLER
    assert "field_map" in umappet["grund"]

    tomt = _dokument("MSFT")
    tomt["facts"] = []
    assert fm.match_felt(tomt, "revenue", 331839.0, block="fy", end="2026-06-30")["status"] == "mangler"

    ugyldig = _dokument("MSFT")
    ugyldig["status"] = "INVALID"
    r = fm.match_felt(ugyldig, "revenue", 331839.0, block="fy", end="2026-06-30", varighed="FY")
    assert r["status"] == fm.STATUS_MANGLER
    assert "dokumentstatus" in r["grund"]


def test_eksplicit_nul_fact_bekraeftes_kun_naar_den_er_rapporteret():
    doc = _minimal_dokument(value=0)
    rec = fm.match_felt(doc, "dividends", 0.0, block="fy", end="2025-12-31", varighed="FY")
    assert rec["status"] == "bekraeftet"
    assert "burde_vaere" not in rec

    forkert = fm.match_felt(doc, "dividends", 1.0, block="fy", end="2025-12-31", varighed="FY")
    assert forkert["status"] == "forkert_vaerdi"
    assert forkert["burde_vaere"] == pytest.approx(0.0)

    uden_fact = _minimal_dokument(value=0)
    uden_fact["field_map"]["dividends"][0]["concept"] = "PaymentsOfDividends"
    mangler = fm.match_felt(uden_fact, "dividends", 0.0, block="fy", end="2025-12-31")
    assert mangler["status"] == fm.STATUS_MANGLER
    assert mangler["status"] != "nul_uden_post"


def test_enheds_og_valutamismatch_afvises():
    eur = _minimal_dokument(value=1_000_000, unit="EUR", currency="EUR", expected_unit="USD")
    rec = fm.match_felt(eur, "dividends", 1.0, block="fy", varighed="FY")
    assert rec["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in rec["grund"]
    assert "USD" in rec["grund"] and "EUR" in rec["grund"]

    valuta = _minimal_dokument(value=1_000_000, unit="USD", currency="EUR", expected_unit="USD")
    rec2 = fm.match_felt(valuta, "dividends", 1.0, block="fy", varighed="FY")
    assert rec2["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in rec2["grund"]

    msft = _dokument("MSFT")
    for f in msft["facts"]:
        if (
            f["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
            and f["period_start"] == "2025-07-01"
            and f["period_end"] == "2026-06-30"
            and f["unit"] == "USD"
        ):
            f["unit"] = "GBP"
            f["currency"] = "GBP"
    rec3 = fm.match_felt(
        msft, "revenue", 331839.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec3["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in rec3["grund"]


def test_fortegnsregel_for_betalinger_er_positiv():
    msft = _dokument("MSFT")
    negativ_model = fm.match_felt(
        msft, "capex", -115948.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert negativ_model["status"] == "forkert_vaerdi"
    assert negativ_model["burde_vaere"] == pytest.approx(115948.0)
    assert negativ_model["fortegn"] == 1

    negativ_kilde = _minimal_dokument(value=-1_500_000_000, sign=1)
    r = fm.match_felt(negativ_kilde, "dividends", 1500.0, block="fy", varighed="FY")
    assert r["status"] == "forkert_vaerdi"
    assert r["burde_vaere"] == pytest.approx(-1500.0)


def test_tvetydig_konflikt_og_seneste_filed_afgoeres_deterministisk():
    doc = _dokument("MSFT")
    faktum = _find_fact(
        doc,
        taxonomy="us-gaap",
        concept="RevenueFromContractWithCustomerExcludingAssessedTax",
        unit="USD",
        period_start="2025-07-01",
        period_end="2026-06-30",
    )
    konflikt = copy.deepcopy(faktum)
    konflikt["id"] = "xbrl:MSFT:konflikt"
    konflikt["value"] = 340_000_000_000
    doc["facts"].append(konflikt)

    rec = fm.match_felt(
        doc, "revenue", 331839.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec["status"] == fm.STATUS_SVAGT
    assert "tvetydig" in rec["grund"]
    assert "burde_vaere" not in rec

    # En nyere filed/accn vinder deterministisk over den gamle.
    nyere = copy.deepcopy(konflikt)
    nyere["id"] = "xbrl:MSFT:nyere"
    nyere["locator"]["filed"] = "2026-08-01"
    nyere["locator"]["accn"] = "0000950170-26-000099"
    doc["facts"].append(nyere)
    rec2 = fm.match_felt(
        doc, "revenue", 331839.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec2["status"] == "forkert_vaerdi"
    assert rec2["burde_vaere"] == pytest.approx(340000.0)
    assert rec2["accn"] == "0000950170-26-000099"


def test_adapter_importerer_ikke_ingestion_og_audit_uden_fakta_feiler_lukket(tmp_path):
    import shutil

    kilde = Path(fm.__file__).read_text(encoding="utf-8")
    trae = ast.parse(kilde)
    importerede = []
    for node in ast.walk(trae):
        if isinstance(node, ast.Import):
            importerede.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            importerede.append(node.module or "")
    assert not any("ingestion" in navn for navn in importerede), importerede

    from audit import receipt, source_audit

    assert "facts_matcher" in Path(source_audit.__file__).read_text(encoding="utf-8")
    assert receipt.KVITTERING_SKEMA == 5
    assert receipt.KILDEKONTROL_FORMAT == "kildekontrol/1"

    def _uden_fakta(example):
        maal = tmp_path / example
        shutil.copytree(ROOT / "examples" / example, maal)
        for sti in maal.glob("fakta_*.json"):
            sti.unlink()
        return maal

    msft_mappe = _uden_fakta("MICROSOFT")
    nvda_mappe = _uden_fakta("NVIDIA")
    msft = source_audit.audit(str(msft_mappe / "model_MSFT.json"))
    nvda = source_audit.audit(str(nvda_mappe / "model_NVDA.json"))
    for res in (msft, nvda):
        assert res["errors"] == []
        assert res["checked"] == 0
        assert res["confirmed"] == 0 and res["weak"] == 0
        assert "fakta" not in res
        assert not any(k.startswith(("fy.", "ytd_", "balance.")) for k in res["fields"])
        assert any("Ingen gyldig XBRL-faktafil" in w for w in res["warnings"])
    assert receipt.kvittering(msft)["schema_version"] == 5
    assert receipt.kvittering(msft)["bevist"] == 0
    assert receipt.kvittering(msft)["andel_bevist"] == 0.0
    assert receipt.kvittering(msft)["hard_stops"] == 0


def test_dokument_fejl_er_offentlig_og_public_alias():
    gyldig = _dokument("MSFT")
    assert fm.dokument_fejl(gyldig) is None
    assert fm._dokument_fejl is fm.dokument_fejl

    assert "JSON-objekt" in fm.dokument_fejl([])
    mangler = copy.deepcopy(gyldig)
    mangler.pop("facts")
    assert "facts" in fm.dokument_fejl(mangler)
    ikke_ok = copy.deepcopy(gyldig)
    ikke_ok["status"] = "INVALID"
    ikke_ok["status_koder"] = []
    assert "ikke OK" in fm.dokument_fejl(ikke_ok)


def test_end_before_paa_duration_vaelger_seneste_foer_dato():
    doc = _dokument("NVDA")

    rec = fm.match_felt(
        doc, "revenue", 147811.0, period_type="duration",
        end_before="2026-10-25", varighed="9M",
    )
    assert rec["status"] == "bekraeftet"
    assert rec["periode"] == {
        "start": "2025-01-27", "end": "2025-10-26", "type": "duration",
    }

    # Eksakt end og end_before gælder begge.
    begge = fm.match_felt(
        doc, "revenue", 147811.0, period_type="duration",
        end="2025-10-26", end_before="2026-10-25", varighed="9M",
    )
    assert begge["status"] == "bekraeftet"
    konflikt = fm.match_felt(
        doc, "revenue", 293681.0, period_type="duration",
        end="2026-10-25", end_before="2026-10-25", varighed="9M",
    )
    assert konflikt["status"] == fm.STATUS_MANGLER

    # match_felter sender end_before videre og bevarer blokpræfiks.
    felter = fm.match_felter(
        doc, {"revenue": 147811.0}, block="ytd_prior",
        end_before="2026-10-25", varighed="9M",
    )
    assert set(felter) == {"ytd_prior.revenue"}
    assert felter["ytd_prior.revenue"]["status"] == "bekraeftet"


def test_end_before_paa_instant_og_prior_rolle_bevares():
    doc = _dokument("MSFT")

    nyeste_foer = fm.match_felt(
        doc, "net_ppe_current", 313076.0, block="balance", end_before="2026-09-30",
    )
    assert nyeste_foer["status"] == "bekraeftet"
    assert nyeste_foer["periode"]["end"] == "2026-06-30"

    assert fm.match_felt(
        doc, "net_ppe_current", 313076.0, block="balance", end_before="2026-06-30",
    )["status"] == fm.STATUS_MANGLER

    # Eksakt end og end_before gælder begge også for instant.
    assert fm.match_felt(
        doc, "net_ppe_current", 346844.0, block="balance",
        end="2026-09-30", end_before="2026-10-01",
    )["status"] == "bekraeftet"
    assert fm.match_felt(
        doc, "net_ppe_current", 346844.0, block="balance",
        end="2026-09-30", end_before="2026-09-30",
    )["status"] == fm.STATUS_MANGLER

    prior = fm.match_felt(
        doc, "net_ppe_prior", 313076.0, block="balance", end_before="2026-10-01",
    )
    assert prior["status"] == "bekraeftet"
    assert prior["periode"]["end"] == "2026-06-30"


def test_end_before_valideres_som_kanonisk_iso_dato():
    doc = _dokument("NVDA")
    for ugyldig in ("20261025", "2026-10-25T00:00:00", "2026-02-30"):
        with pytest.raises(ValueError):
            fm.match_felt(doc, "revenue", 147811.0, block="ytd_prior", end_before=ugyldig)


def test_real_msft_fakta_bekraeftes_og_huller_giver_mangler():
    doc = _real_dokument("MSFT")

    rec = fm.match_felt(
        doc, "revenue", 331839.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec["status"] == "bekraeftet"
    assert rec["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert rec["periode"] == {
        "start": "2025-07-01", "end": "2026-06-30", "type": "duration",
    }
    assert rec["accn"] == "0001193125-26-323660"
    assert rec["filed"] == "2026-07-29"
    assert rec["form"] == "10-K"
    assert rec["kilde"].startswith("https://data.sec.gov/")

    for felt, vaerdi, koncept in (
        ("cfo", 182935.0, "NetCashProvidedByUsedInOperatingActivities"),
        ("capex", 115948.0, "PaymentsToAcquirePropertyPlantAndEquipment"),
        ("sbc", 12405.0, "ShareBasedCompensation"),
    ):
        r = fm.match_felt(
            doc, felt, vaerdi, period_type="duration", end="2026-06-30", varighed="FY",
        )
        assert r["status"] == "bekraeftet", (felt, r)
        assert r["concept"] == koncept

    # Rigtige huller i SEC-uddraget giver 'mangler', ikke gæt.
    for felt in ("da", "acquisitions"):
        r = fm.match_felt(
            doc, felt, 1.0, period_type="duration", end="2026-06-30", varighed="FY",
        )
        assert r["status"] == fm.STATUS_MANGLER, (felt, r)
        assert r["grund"]


def test_real_nvda_fakta_og_capex_via_productive_assets():
    doc = _real_dokument("NVDA")

    def rev(vaerdi, **filtre):
        return fm.match_felt(doc, "revenue", vaerdi, period_type="duration", **filtre)

    fy = rev(215938.0, end="2026-01-25", varighed="FY")
    assert fy["status"] == "bekraeftet"
    assert fy["concept"] == "Revenues"
    assert fy["periode"]["start"] == "2025-01-27"
    assert rev(293681.0, end="2026-10-25", varighed="9M")["status"] == "bekraeftet"

    for felt, vaerdi, koncept, end, varighed in (
        ("cfo", 102718.0, "NetCashProvidedByUsedInOperatingActivities", "2026-01-25", "FY"),
        ("cfo", 122675.0, "NetCashProvidedByUsedInOperatingActivities", "2026-10-25", "9M"),
        ("capex", 6042.0, "PaymentsToAcquireProductiveAssets", "2026-01-25", "FY"),
        ("capex", 8856.0, "PaymentsToAcquireProductiveAssets", "2026-10-25", "9M"),
        ("capex", 4758.0, "PaymentsToAcquireProductiveAssets", "2025-10-26", "9M"),
    ):
        r = fm.match_felt(
            doc, felt, vaerdi, period_type="duration", end=end, varighed=varighed,
        )
        assert r["status"] == "bekraeftet", (felt, end, r)
        assert r["concept"] == koncept

    # InterestPaidNet findes ikke for FY2026 i det trimmede uddrag -> mangler.
    assert fm.match_felt(
        doc, "interest_paid", 259.0, period_type="duration", end="2026-01-25", varighed="FY",
    )["status"] == fm.STATUS_MANGLER


def test_real_net_ppe_prior_rolle_latest_og_eksakt_end():
    msft = _real_dokument("MSFT")
    rec = fm.match_felt(
        msft, "net_ppe_prior", 313076.0, block="balance", end="2026-06-30", rolle="latest",
    )
    assert rec["status"] == "bekraeftet"
    assert rec["periode"]["end"] == "2026-06-30"
    assert rec["concept"] == "PropertyPlantAndEquipmentNet"

    # Field-mappens standardrolle er 'prior': samme eksakte end giver året før.
    prior = fm.match_felt(
        msft, "net_ppe_prior", 313076.0, block="balance", end="2026-06-30",
    )
    assert prior["status"] == "forkert_vaerdi"
    assert prior["burde_vaere"] == pytest.approx(283228.0)
    assert prior["periode"]["end"] == "2026-03-31"

    nvda = _real_dokument("NVDA")
    nvda_rec = fm.match_felt(
        nvda, "net_ppe_prior", 10383.0, block="balance", end="2026-01-25", rolle="latest",
    )
    assert nvda_rec["status"] == "bekraeftet"
    assert nvda_rec["periode"]["end"] == "2026-01-25"

    with pytest.raises(ValueError, match="rolle"):
        fm.match_felt(
            msft, "net_ppe_prior", 313076.0, block="balance", end="2026-06-30",
            rolle="nyeste",
        )


def _sum_faktum(
    concept,
    value,
    *,
    start=None,
    end="2025-12-31",
    period_type="instant",
    unit="USD",
    currency="USD",
    accn="accn-1",
    filed="2026-02-01",
    form="10-K",
    taxonomy="us-gaap",
):
    return {
        "id": (
            f"xbrl:TEST:{taxonomy}:{concept}:{unit}:{start or 'instant'}:{end}:{accn}"
        ),
        "source": "xbrl",
        "label": concept,
        "concept": concept,
        "taxonomy": taxonomy,
        "period_start": start,
        "period_end": end,
        "period_type": period_type,
        "fy": 2025,
        "fp": "FY",
        "unit": unit,
        "currency": currency,
        "value": value,
        "locator": {"accn": accn, "filed": filed, "form": form},
        "dimensions": {},
    }


def _sum_dokument(
    facts,
    *,
    field="sum_field",
    total=("TotalTag",),
    parts=(("PartA",), ("PartB",)),
    unit="USD",
    sign=1,
    period_type="instant",
    role="latest",
    allow_total_only=True,
):
    ref = {
        "type": "total_first_sum",
        "total": [{"taxonomy": "us-gaap", "concept": c} for c in total],
        "parts": [
            [{"taxonomy": "us-gaap", "concept": c} for c in gruppe]
            for gruppe in parts
        ],
        "unit": unit,
        "sign": sign,
        "period_type": period_type,
        "role": role,
    }
    if allow_total_only is not None:
        ref["allow_total_only"] = allow_total_only
    return {
        "schema_version": 1,
        "ticker": "TEST",
        "sources": [{"source": "xbrl", "url": "https://example.invalid/companyfacts.json"}],
        "status": "OK",
        "status_koder": [],
        "field_map": {field: [ref]},
        "facts": facts,
    }


def test_sumregel_total_foerst_kun_dele_og_aldrig_dobbeltregning():
    total = _sum_faktum("TotalTag", 1_000_000_000)
    a = _sum_faktum("PartA", 400_000_000)
    b = _sum_faktum("PartB", 600_000_000)
    doc = _sum_dokument([total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    assert fakta_kontrakt.valider_dokument(doc).status == "OK"
    assert fm.dokument_fejl(doc) is None

    rec = fm.match_felt(doc, "sum_field", 1000.0, end="2025-12-31")
    assert rec["status"] == "bekraeftet"
    assert rec["valgt"] == "total" and rec["regel"] == "total_first_sum"
    assert rec["concept"] == "TotalTag"
    assert [d["concept"] for d in rec["dele"]] == ["TotalTag"]
    assert rec["dele"][0]["value"] == 1_000_000_000

    # Total og dele stemmer (1.000) og total-tagget vinder uden dobbelttælling.
    forkert = fm.match_felt(doc, "sum_field", 2000.0, end="2025-12-31")
    assert forkert["status"] == "forkert_vaerdi"
    assert forkert["burde_vaere"] == pytest.approx(1000.0)

    uden_total = _sum_dokument([a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    rec_sum = fm.match_felt(uden_total, "sum_field", 1000.0, end="2025-12-31")
    assert rec_sum["status"] == "bekraeftet"
    assert rec_sum["valgt"] == "sum" and rec_sum["regel"] == "total_first_sum"
    assert rec_sum["concept"] == "PartA + PartB"
    assert rec_sum["taxonomy"] == "sammensat"
    assert rec_sum["periode"] == {
        "start": None, "end": "2025-12-31", "type": "instant",
    }
    assert [d["concept"] for d in rec_sum["dele"]] == ["PartA", "PartB"]
    for delrec, forventet in zip(rec_sum["dele"], (400_000_000, 600_000_000)):
        assert delrec["taxonomy"] == "us-gaap"
        assert delrec["unit"] == "USD" and delrec["currency"] == "USD"
        assert delrec["accn"] == "accn-1" and delrec["filed"] == "2026-02-01"
        assert delrec["period_end"] == "2025-12-31"
        assert delrec["value"] == forventet

    # Total-tag og dele der ikke stemmer overens afvises fail-closed.
    skaev_total = _sum_faktum("TotalTag", 1_100_000_000)
    doc_skaev = _sum_dokument(
        [skaev_total, a, _sum_faktum("PartB", 500_000_000)],
        total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    r = fm.match_felt(doc_skaev, "sum_field", 1000.0, end="2025-12-31")
    assert r["status"] in (fm.STATUS_SVAGT, fm.STATUS_MANGLER)
    assert "stemmer ikke overens" in r["grund"]
    assert "burde_vaere" not in r

    # Total uden dele kræver eksplicit allow_total_only; ellers fail-closed.
    doc_kun_total = _sum_dokument(
        [total], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
        allow_total_only=True,
    )
    assert fm.match_felt(
        doc_kun_total, "sum_field", 1000.0, end="2025-12-31",
    )["status"] == "bekraeftet"
    for manglende_flag in (False, None):
        doc_uden_flag = _sum_dokument(
            [total], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
            allow_total_only=manglende_flag,
        )
        r_flag = fm.match_felt(doc_uden_flag, "sum_field", 1000.0, end="2025-12-31")
        assert r_flag["status"] == fm.STATUS_MANGLER
        assert "manglende del" in r_flag["grund"]


def test_sumregel_foraeldet_total_bruges_ikke_over_aktuelle_dele():
    gammel_total = _sum_faktum("TotalTag", 900_000_000, end="2024-12-31")
    a = _sum_faktum("PartA", 400_000_000, end="2025-12-31")
    b = _sum_faktum("PartB", 600_000_000, end="2025-12-31")
    doc = _sum_dokument(
        [gammel_total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    rec = fm.match_felt(doc, "sum_field", 1000.0)
    assert rec["status"] == "bekraeftet" and rec["valgt"] == "sum"
    assert rec["periode"]["end"] == "2025-12-31"
    old = fm.match_felt(doc, "sum_field", 900.0, end="2024-12-31")
    assert old["status"] == "bekraeftet" and old["valgt"] == "total"
    assert old["periode"]["end"] == "2024-12-31"
    # Samme gamle total afvises, hvis reglen ikke eksplicit tillader total alene.
    doc_stram = _sum_dokument(
        [gammel_total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
        allow_total_only=False,
    )
    assert fm.match_felt(
        doc_stram, "sum_field", 900.0, end="2024-12-31",
    )["status"] == fm.STATUS_MANGLER


def test_sumregel_manglende_del_er_aldrig_nul_eller_gaet():
    a = _sum_faktum("PartA", 400_000_000)
    doc = _sum_dokument([a], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    for model_vaerdi in (400.0, 0.0):
        rec = fm.match_felt(doc, "sum_field", model_vaerdi, end="2025-12-31")
        assert rec["status"] == fm.STATUS_MANGLER
        assert "manglende del" in rec["grund"]
        assert "PartB" in rec["grund"]
        assert rec["status"] not in ("bekraeftet", "nul_uden_post", "nul_men_raekke_findes")
        assert "burde_vaere" not in rec


def test_sumregel_perioder_enheder_filed_og_accn_afvises():
    # Instant: en del mangler på målperioden (seneste fælles dato).
    a = _sum_faktum("PartA", 400_000_000, end="2025-12-31")
    b_old = _sum_faktum("PartB", 600_000_000, end="2025-09-30")
    doc = _sum_dokument([a, b_old], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    rec = fm.match_felt(doc, "sum_field", 1000.0)
    assert rec["status"] == fm.STATUS_MANGLER
    assert "manglende del" in rec["grund"]

    # Duration: samme slutdato, men forskellige startdatoer kan ikke forenes.
    da = _sum_faktum(
        "PartA", 400_000_000, start="2025-01-01", end="2025-12-31",
        period_type="duration",
    )
    db = _sum_faktum(
        "PartB", 600_000_000, start="2025-07-01", end="2025-12-31",
        period_type="duration",
    )
    doc_dur = _sum_dokument(
        [da, db], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
        period_type="duration",
    )
    r_dur = fm.match_felt(doc_dur, "sum_field", 1000.0, end="2025-12-31")
    assert r_dur["status"] == fm.STATUS_SVAGT
    assert "kan ikke forenes om samme periode" in r_dur["grund"]

    # Enheds-/valutamismatch på én del er hård mangler.
    eur = _sum_faktum("PartB", 600_000_000, unit="EUR", currency="EUR")
    doc_eur = _sum_dokument(
        [_sum_faktum("PartA", 400_000_000), eur],
        total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    r_eur = fm.match_felt(doc_eur, "sum_field", 1000.0, end="2025-12-31")
    assert r_eur["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in r_eur["grund"]

    # Uforenelige filed/accn mellem dele afvises.
    b_accn2 = _sum_faktum("PartB", 600_000_000, accn="accn-2")
    doc_accn = _sum_dokument(
        [_sum_faktum("PartA", 400_000_000), b_accn2],
        total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    r_accn = fm.match_felt(doc_accn, "sum_field", 1000.0, end="2025-12-31")
    assert r_accn["status"] == fm.STATUS_SVAGT
    assert "uforenelige filed/accn" in r_accn["grund"]

    # Konflikt i samme concept/accn er tvetydig, ikke stille valg.
    a_konflikt = _sum_faktum("PartA", 450_000_000)
    doc_konflikt = _sum_dokument(
        [_sum_faktum("PartA", 400_000_000), a_konflikt, _sum_faktum("PartB", 600_000_000)],
        total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    r_konflikt = fm.match_felt(doc_konflikt, "sum_field", 1000.0, end="2025-12-31")
    assert r_konflikt["status"] == fm.STATUS_SVAGT
    assert "tvetydige fakta" in r_konflikt["grund"]


def test_sumregel_shares_fortegn_og_end_before_rolle():
    a = _sum_faktum("PartA", 2_000_000, unit="shares", currency=None)
    b = _sum_faktum("PartB", 3_000_000, unit="shares", currency=None)
    doc_aktier = _sum_dokument(
        [a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]], unit="shares",
    )
    r = fm.match_felt(doc_aktier, "sum_field", 5.0, end="2025-12-31")
    assert r["status"] == "bekraeftet" and r["enhed"] == "shares"
    assert [d["unit"] for d in r["dele"]] == ["shares", "shares"]

    doc_neg = _sum_dokument(
        [_sum_faktum("PartA", 400_000_000), _sum_faktum("PartB", 600_000_000)],
        total=["TotalTag"], parts=[["PartA"], ["PartB"]], sign=-1,
    )
    rn = fm.match_felt(doc_neg, "sum_field", -1000.0, end="2025-12-31")
    assert rn["status"] == "bekraeftet" and rn["fortegn"] == -1
    rf = fm.match_felt(doc_neg, "sum_field", 1000.0, end="2025-12-31")
    assert rf["status"] == "forkert_vaerdi" and rf["burde_vaere"] == pytest.approx(-1000.0)

    t2024 = _sum_faktum("TotalTag", 900_000_000, end="2024-12-31")
    t2025 = _sum_faktum("TotalTag", 1_000_000_000, end="2025-12-31")
    doc_tider = _sum_dokument(
        [t2024, t2025], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
    )
    foer = fm.match_felt(doc_tider, "sum_field", 900.0, end_before="2025-12-31")
    assert foer["status"] == "bekraeftet"
    assert foer["periode"]["end"] == "2024-12-31"
    prior = fm.match_felt(
        doc_tider, "sum_field", 900.0, end="2025-12-31", rolle="prior",
    )
    assert prior["status"] == "bekraeftet"
    assert prior["periode"]["end"] == "2024-12-31"

    # Flere total-koncepter: seneste periode vælges; prioritet afgør samme periode.
    t_old = _sum_faktum("OldTotal", 900_000_000, end="2024-12-31")
    t_new = _sum_faktum("NewTotal", 1_000_000_000, end="2025-12-31")
    doc_prio = _sum_dokument(
        [t_old, t_new], total=["OldTotal", "NewTotal"], parts=[["PartA"], ["PartB"]],
    )
    ny = fm.match_felt(doc_prio, "sum_field", 1000.0, end="2025-12-31")
    assert ny["status"] == "bekraeftet" and ny["valgt"] == "total"
    assert ny["concept"] == "NewTotal"


def test_dokument_fejl_afviser_ugyldige_sumrefs():
    total = _sum_faktum("TotalTag", 1_000_000_000)
    a = _sum_faktum("PartA", 400_000_000)
    b = _sum_faktum("PartB", 600_000_000)
    gyldig = _sum_dokument([total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    assert fm.dokument_fejl(gyldig) is None
    assert fakta_kontrakt.valider_dokument(gyldig).status == "OK"
    uden_flag = _sum_dokument(
        [total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]],
        allow_total_only=None,
    )
    assert fm.dokument_fejl(uden_flag) is None
    assert "allow_total_only" not in uden_flag["field_map"]["sum_field"][0]
    assert fakta_kontrakt.valider_dokument(uden_flag).status == "OK"
    ref = gyldig["field_map"]["sum_field"][0]
    assert "taxonomy" not in ref and "concept" not in ref

    def _ugyldig(mutator):
        doc = copy.deepcopy(gyldig)
        mutator(doc["field_map"]["sum_field"][0], doc)
        assert fm.dokument_fejl(doc) is not None
        with pytest.raises(ValueError):
            fakta_kontrakt.valider_dokument(doc)
        rec = fm.match_felt(doc, "sum_field", 1000.0, end="2025-12-31")
        assert rec["status"] == fm.STATUS_MANGLER and rec["grund"]

    _ugyldig(lambda r, d: r.update(type="ukendt_regel"))
    _ugyldig(lambda r, d: r.pop("total"))
    _ugyldig(lambda r, d: r.update(total=[]))
    _ugyldig(lambda r, d: r.update(total="TotalTag"))
    _ugyldig(lambda r, d: r.update(total=[{"taxonomy": "us-gaap"}]))
    _ugyldig(lambda r, d: r.update(parts=[]))
    _ugyldig(lambda r, d: r.update(parts=[[]]))
    _ugyldig(lambda r, d: r.update(parts=[["PartA"]]))
    _ugyldig(lambda r, d: r.update(parts=[[{"concept": "PartA"}]]))
    _ugyldig(lambda r, d: r.update(unit=""))
    _ugyldig(lambda r, d: r.update(sign=0))
    _ugyldig(lambda r, d: r.update(sign=True))
    _ugyldig(lambda r, d: r.update(period_type="snapshot"))
    _ugyldig(lambda r, d: r.update(role="nyeste"))
    _ugyldig(lambda r, d: r.update(allow_total_only="ja"))
    _ugyldig(lambda r, d: r.update(allow_total_only=1))
    _ugyldig(lambda r, d: r.update(type=None, taxonomy=None, concept="PartA"))
    _ugyldig(lambda r, d: r.update(type=None, taxonomy="us-gaap", concept=None))
    _ugyldig(lambda r, d: r.update(type=None, sign=1.0))
    _ugyldig(lambda r, d: d["field_map"].update({"": []}))
    # Gentagne eller overlappende koncepter i total/parts må ikke dobbelttælles.
    _ugyldig(lambda r, d: r.update(total=[
        {"taxonomy": "us-gaap", "concept": "PartA"},
        {"taxonomy": "us-gaap", "concept": "PartA"},
    ]))
    _ugyldig(lambda r, d: r.update(parts=[
        [{"taxonomy": "us-gaap", "concept": "PartA"}],
        [{"taxonomy": "us-gaap", "concept": "PartA"}],
    ]))
    _ugyldig(lambda r, d: r.update(parts=[[
        {"taxonomy": "us-gaap", "concept": "PartA"},
        {"taxonomy": "us-gaap", "concept": "PartA"},
    ]]))
    _ugyldig(lambda r, d: r.update(parts=[
        [{"taxonomy": "us-gaap", "concept": "TotalTag"}],
        [{"taxonomy": "us-gaap", "concept": "PartB"}],
    ]))
    assert ref["type"] == "total_first_sum"


def test_real_sammensatte_felter_total_first_sum_proveniens_og_faldgrupper():
    msft = _real_dokument("MSFT")
    cash = fm.match_felt(
        msft, "cash_and_st_investments", 64509.0, block="balance", end="2026-09-30",
    )
    assert cash["status"] == "bekraeftet" and cash["valgt"] == "total"
    assert cash["concept"] == "CashCashEquivalentsAndShortTermInvestments"
    assert [d["concept"] for d in cash["dele"]] == ["CashCashEquivalentsAndShortTermInvestments"]

    uden_total = copy.deepcopy(msft)
    uden_total["facts"] = [
        f for f in uden_total["facts"]
        if not (
            f["concept"] == "CashCashEquivalentsAndShortTermInvestments"
            and f["period_end"] == "2026-09-30"
        )
    ]
    cash_sum = fm.match_felt(
        uden_total, "cash_and_st_investments", 64509.0, block="balance", end="2026-09-30",
    )
    assert cash_sum["status"] == "bekraeftet" and cash_sum["valgt"] == "sum"
    assert [d["concept"] for d in cash_sum["dele"]] == [
        "CashAndCashEquivalentsAtCarryingValue", "ShortTermInvestments",
    ]
    assert [d["value"] for d in cash_sum["dele"]] == [20_281_000_000, 44_228_000_000]
    assert cash_sum["dele"][0]["accn"] == cash_sum["dele"][1]["accn"]
    assert cash_sum["dele"][0]["filed"] == cash_sum["dele"][1]["filed"]

    td = fm.match_felt(msft, "total_debt", 35481.0, block="balance", end="2026-09-30")
    assert td["status"] == "bekraeftet" and td["valgt"] == "total"
    assert td["concept"] == "LongTermDebt"
    leases = fm.match_felt(
        msft, "operating_leases", 21719.0, block="balance", end="2026-09-30",
    )
    assert leases["status"] == "bekraeftet"
    assert leases["concept"] == "OperatingLeaseLiabilityNoncurrent"
    intang = fm.match_felt(
        msft, "intangibles", 17751.0, block="balance", end="2026-09-30",
    )
    assert intang["status"] == "bekraeftet"
    assert intang["concept"] == "FiniteLivedIntangibleAssetsNet"
    assert fm.match_felt(
        msft, "da", 38534.0, period_type="duration", end="2026-06-30", varighed="FY",
    )["status"] == fm.STATUS_MANGLER

    foer = fm.match_felt(
        msft, "cash_and_st_investments", 76843.0, block="balance",
        end_before="2026-09-30",
    )
    assert foer["status"] == "bekraeftet" and foer["periode"]["end"] == "2026-06-30"
    prior = fm.match_felt(
        msft, "cash_and_st_investments", 76843.0, block="balance",
        end="2026-09-30", rolle="prior",
    )
    assert prior["status"] == "bekraeftet" and prior["periode"]["end"] == "2026-06-30"

    nvda = _real_dokument("NVDA")
    nvda_cash = fm.match_felt(
        nvda, "cash_and_st_investments", 53512.0, block="balance", end="2026-10-25",
    )
    assert nvda_cash["status"] == "bekraeftet" and nvda_cash["valgt"] == "sum"
    assert [d["concept"] for d in nvda_cash["dele"]] == [
        "CashAndCashEquivalentsAtCarryingValue", "DebtSecuritiesCurrent",
    ]
    assert [d["value"] for d in nvda_cash["dele"]] == [29_089_000_000, 24_423_000_000]
    assert nvda_cash["dele"][0]["accn"] == nvda_cash["dele"][1]["accn"]
    nvda_intang = fm.match_felt(
        nvda, "intangibles", 4056.0, block="balance", end="2026-10-25",
    )
    assert nvda_intang["status"] == "bekraeftet" and nvda_intang["valgt"] == "total"
    pref = fm.match_felt(
        nvda, "preferred_stock", 0.0, block="balance", end="2026-10-25",
    )
    assert pref["status"] == "bekraeftet" and "burde_vaere" not in pref

    wmt = _real_dokument("WMT")
    td_total = fm.match_felt(wmt, "total_debt", 45183.0, block="balance", end="2026-10-31")
    assert td_total["status"] == "bekraeftet" and td_total["valgt"] == "total"
    assert td_total["concept"] == "DebtLongtermAndShorttermCombinedAmount"
    # Den gamle delsum inkl. ShortTermBorrowings (57.460) er ikke total_debt.
    td_fejl = fm.match_felt(wmt, "total_debt", 57460.0, block="balance", end="2026-10-31")
    assert td_fejl["status"] == "forkert_vaerdi"
    assert td_fejl["burde_vaere"] == pytest.approx(45183.0)

    wmt_uden_total = copy.deepcopy(wmt)
    wmt_uden_total["facts"] = [
        f for f in wmt_uden_total["facts"]
        if f["concept"] != "DebtLongtermAndShorttermCombinedAmount"
    ]
    td_dele = fm.match_felt(
        wmt_uden_total, "total_debt", 45183.0, block="balance", end="2026-10-31",
    )
    assert td_dele["status"] == "bekraeftet" and td_dele["valgt"] == "sum"
    assert [d["concept"] for d in td_dele["dele"]] == [
        "LongTermDebtNoncurrent", "LongTermDebtCurrent",
    ]
    assert [d["value"] for d in td_dele["dele"]] == [
        41_962_000_000, 3_221_000_000,
    ]
    assert len({(d["filed"], d["accn"]) for d in td_dele["dele"]}) == 1
    assert fm.match_felt(
        wmt_uden_total, "total_debt", 57460.0, block="balance", end="2026-10-31",
    )["status"] == "forkert_vaerdi"

    # Konflikt mellem total-tag og dele afvises fail-closed i begge retninger.
    konflikt_total = copy.deepcopy(wmt)
    for f in konflikt_total["facts"]:
        if (
            f["concept"] == "DebtLongtermAndShorttermCombinedAmount"
            and f["period_end"] == "2026-10-31"
        ):
            f["value"] = 45_999_000_000
    for model_vaerdi in (45183.0, 45999.0):
        r_konflikt = fm.match_felt(
            konflikt_total, "total_debt", model_vaerdi, block="balance",
            end="2026-10-31",
        )
        assert r_konflikt["status"] in (fm.STATUS_SVAGT, fm.STATUS_MANGLER)
        assert "stemmer ikke overens" in r_konflikt["grund"]

    konflikt_del = copy.deepcopy(wmt)
    for f in konflikt_del["facts"]:
        if f["concept"] == "LongTermDebtCurrent" and f["period_end"] == "2026-10-31":
            f["value"] = 4_000_000_000
    r_konflikt_del = fm.match_felt(
        konflikt_del, "total_debt", 45183.0, block="balance", end="2026-10-31",
    )
    assert r_konflikt_del["status"] in (fm.STATUS_SVAGT, fm.STATUS_MANGLER)
    assert "stemmer ikke overens" in r_konflikt_del["grund"]

    for model_vaerdi in (13432.0, 0.0):
        mangler = fm.match_felt(
            wmt, "cash_and_st_investments", model_vaerdi, block="balance",
            end="2026-10-31",
        )
        assert mangler["status"] == fm.STATUS_MANGLER
        assert "manglende del" in mangler["grund"]
        assert "burde_vaere" not in mangler
    assert fm.match_felt(
        wmt, "supplier_finance_programs", 7500.0, block="balance", end="2026-10-31",
    )["status"] == "bekraeftet"
    assert fm.match_felt(
        wmt, "noncontrolling_interests", 6245.0, block="balance", end="2026-10-31",
    )["status"] == "bekraeftet"
    wmt_intang = fm.match_felt(
        wmt, "intangibles", 4300.0, block="balance", end="2026-01-31",
    )
    assert wmt_intang["status"] == "bekraeftet"
    assert wmt_intang["concept"] == "IndefiniteLivedIntangibleAssetsExcludingGoodwill"

    cat = _real_dokument("CAT")
    cat_cash = fm.match_felt(
        cat, "cash_and_st_investments", 7929.0, block="balance", end="2026-09-30",
    )
    assert cat_cash["status"] == fm.STATUS_MANGLER and "manglende del" in cat_cash["grund"]
    cat_debt = fm.match_felt(
        cat, "total_debt", 30696.0, block="balance", end="2025-12-31",
    )
    assert cat_debt["status"] == fm.STATUS_MANGLER
    assert "manglende del" in cat_debt["grund"]
    nci = fm.match_felt(
        cat, "noncontrolling_interests", -1.0, block="balance", end="2026-09-30",
    )
    assert nci["status"] == "bekraeftet" and nci["fortegn"] == 1
    assert fm.match_felt(
        cat, "noncontrolling_interests", 1.0, block="balance", end="2026-09-30",
    )["status"] == "forkert_vaerdi"


def test_real_nye_mappinger_vaerdier_fortegn_og_periode():
    msft = _real_dokument("MSFT")
    nvda = _real_dokument("NVDA")
    wmt = _real_dokument("WMT")
    cat = _real_dokument("CAT")

    r = fm.match_felt(
        msft, "share_tax_withholding", 5600.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert r["status"] == "bekraeftet" and r["fortegn"] == 1
    assert r["concept"] == "PaymentsRelatedToTaxWithholdingForShareBasedCompensation"
    assert r["periode"] == {
        "start": "2025-07-01", "end": "2026-06-30", "type": "duration",
    }
    assert fm.match_felt(
        msft, "share_tax_withholding", 5599.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )["status"] == "forkert_vaerdi"
    assert fm.match_felt(
        msft, "share_tax_withholding", 1500.0,
        period_type="duration", end="2026-09-30", varighed="3M",
    )["status"] == "bekraeftet"
    assert fm.match_felt(
        nvda, "share_tax_withholding", 7948.0,
        period_type="duration", end="2026-01-25", varighed="FY",
    )["periode"]["start"] == "2025-01-27"
    assert fm.match_felt(
        nvda, "share_tax_withholding", 6238.0,
        period_type="duration", end="2026-10-25", varighed="9M",
    )["status"] == "bekraeftet"

    wmt_nci_dist = fm.match_felt(
        wmt, "nci_distributions", 439.0,
        period_type="duration", end="2026-01-31", varighed="FY",
    )
    assert wmt_nci_dist["status"] == "bekraeftet" and wmt_nci_dist["fortegn"] == 1
    assert wmt_nci_dist["concept"] == "PaymentsOfDividendsMinorityInterest"
    assert wmt_nci_dist["periode"] == {
        "start": "2025-02-01", "end": "2026-01-31", "type": "duration",
    }
    assert fm.match_felt(
        msft, "nci_distributions", 0.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )["status"] == fm.STATUS_MANGLER

    nvda_int = fm.match_felt(
        nvda, "interest_income", 2300.0,
        period_type="duration", end="2026-01-25", varighed="FY",
    )
    assert nvda_int["status"] == "bekraeftet" and nvda_int["fortegn"] == 1
    assert nvda_int["periode"]["start"] == "2025-01-27"
    assert fm.match_felt(
        nvda, "interest_income", 1618.0,
        period_type="duration", end="2026-10-25", varighed="9M",
    )["status"] == "bekraeftet"
    assert fm.match_felt(
        wmt, "interest_income", 260.0,
        period_type="duration", end="2026-10-31", varighed="9M",
    )["periode"]["start"] == "2026-02-01"
    assert fm.match_felt(
        wmt, "interest_income", 368.0,
        period_type="duration", end="2026-01-31", varighed="FY",
    )["periode"]["start"] == "2025-02-01"
    assert fm.match_felt(
        msft, "interest_income", 0.0,
        period_type="duration", end="2026-06-30", varighed="FY",
    )["status"] == fm.STATUS_MANGLER

    nvda_equity = fm.match_felt(
        nvda, "marketable_equity_securities", 44219.0,
        block="balance", end="2026-10-25",
    )
    assert nvda_equity["status"] == "bekraeftet"
    assert nvda_equity["concept"] == "EquitySecuritiesFvNi"
    assert nvda_equity["periode"]["end"] == "2026-10-25"
    assert fm.match_felt(
        wmt, "marketable_equity_securities", 3041.0,
        block="balance", end="2025-01-31",
    )["status"] == "bekraeftet"
    pref = fm.match_felt(
        nvda, "preferred_stock", 0.0, block="balance", end="2026-10-25",
    )
    assert pref["status"] == "bekraeftet" and "burde_vaere" not in pref
    assert fm.match_felt(
        nvda, "preferred_stock", 1.0, block="balance", end="2026-10-25",
    )["burde_vaere"] == pytest.approx(0.0)

    for doc, tic, end, forventet in (
        (wmt, "WMT", "2026-10-31", 7500.0),
        (cat, "CAT", "2025-12-31", 936.0),
    ):
        sup = fm.match_felt(
            doc, "supplier_finance_programs", forventet, block="balance", end=end,
        )
        assert sup["status"] == "bekraeftet" and sup["fortegn"] == 1
        assert sup["concept"] == "SupplierFinanceProgramObligation"
        assert sup["periode"]["end"] == end
    assert fm.match_felt(
        wmt, "noncontrolling_interests", 6245.0, block="balance", end="2026-10-31",
    )["status"] == "bekraeftet"
    cat_nci = fm.match_felt(
        cat, "noncontrolling_interests", -1.0, block="balance", end="2026-09-30",
    )
    assert cat_nci["status"] == "bekraeftet" and cat_nci["fortegn"] == 1
    assert cat_nci["periode"]["end"] == "2026-09-30"
    cat_forkert = fm.match_felt(
        cat, "noncontrolling_interests", 1.0, block="balance", end="2026-09-30",
    )
    assert cat_forkert["status"] == "forkert_vaerdi"
    assert cat_forkert["burde_vaere"] == pytest.approx(-1.0)


@pytest.mark.parametrize(
    "tic, datoer, felter",
    [
        ("MSFT", ["2026-09-30", "2026-06-30"], ["cash_and_st_investments", "total_debt", "intangibles"]),
        ("NVDA", ["2026-10-25", "2026-07-26"], ["cash_and_st_investments", "total_debt", "intangibles"]),
        ("WMT", ["2026-10-31"], ["cash_and_st_investments", "total_debt"]),
        ("WMT", ["2026-01-31"], ["cash_and_st_investments", "total_debt", "intangibles"]),
        ("CAT", ["2026-09-30", "2025-12-31"], ["cash_and_st_investments", "total_debt", "intangibles"]),
    ],
)
def test_parity_map_felter_og_facts_matcher_for_sumfelter(tic, datoer, felter):
    data = _fixture(f"{tic}_companyfacts_real.json")
    fakta = xf.udtraek_fakta(data, ticker=tic)
    doc = xf.til_dokument(data, ticker=tic)
    for end in datoer:
        mapped = xf.map_felter(fakta, periode_type="instant", slut_dato=end)
        for felt in felter:
            verdi = mapped[felt]
            if verdi is None:
                rec = fm.match_felt(doc, felt, 0.0, block="balance", end=end)
                assert rec["status"] in (fm.STATUS_MANGLER, fm.STATUS_SVAGT), (
                    tic, end, felt, rec,
                )
            else:
                rec = fm.match_felt(doc, felt, verdi, block="balance", end=end)
                assert rec["status"] == fm.STATUS_BEKRAEFTET, (
                    tic, end, felt, verdi, rec,
                )


def test_parity_sumregel_konflikt_mellem_map_felter_og_matcher():
    data = _fixture("WMT_companyfacts_real.json")
    muteret = copy.deepcopy(data)
    us_gaap = muteret["facts"]["us-gaap"]
    us_gaap["DebtLongtermAndShorttermCombinedAmount"]["units"]["USD"] = [
        {**row, "val": 45_999_000_000}
        if row.get("end") == "2026-10-31" else row
        for row in us_gaap["DebtLongtermAndShorttermCombinedAmount"]["units"]["USD"]
    ]
    fakta = xf.udtraek_fakta(muteret, ticker="WMT")
    mapped = xf.map_felter(fakta, periode_type="instant", slut_dato="2026-10-31")
    assert mapped["total_debt"] is None
    doc = xf.til_dokument(muteret, ticker="WMT")
    for model_vaerdi in (45183.0, 45999.0):
        rec = fm.match_felt(
            doc, "total_debt", model_vaerdi, block="balance", end="2026-10-31",
        )
        assert rec["status"] in (fm.STATUS_SVAGT, fm.STATUS_MANGLER)
        assert "stemmer ikke overens" in rec["grund"]


def test_metadata_valideres_like_i_begge_validatorer():
    for meta in (
        {"valgfri_nul": True},
        {"valgfri_nul": False},
    ):
        doc = _minimal_dokument()
        doc["field_map"]["dividends"][0].update(meta)
        assert fm.dokument_fejl(doc) is None, meta
        assert fakta_kontrakt.valider_dokument(doc).status == "OK"

    # Bagudkompatibel ref uden metadata.
    for doc in (_minimal_dokument(),):
        assert fm.dokument_fejl(doc) is None
        assert fakta_kontrakt.valider_dokument(doc).status == "OK"

    # Tagløs metadata-only valgfri_nul-ref er gyldig i begge validatorer.
    tagloes = _minimal_dokument()
    tagloes["field_map"]["pension_deficit"] = [{
        "unit": "USD", "sign": 1, "period_type": "instant", "role": "latest",
        "valgfri_nul": True,
    }]
    assert fm.dokument_fejl(tagloes) is None
    assert fakta_kontrakt.valider_dokument(tagloes).status == "OK"
    uden_flag = _minimal_dokument()
    uden_flag["field_map"]["pension_deficit"] = [{
        "unit": "USD", "sign": 1, "period_type": "instant", "role": "latest",
    }]
    assert fm.dokument_fejl(uden_flag) is not None
    with pytest.raises(ValueError):
        fakta_kontrakt.valider_dokument(uden_flag)

    for meta in (
        {"valgfri_nul": "ja"},
        {"valgfri_nul": 1},
        {"valgfri_nul": None},
        {"ukendt_metadata": True},
        {"undtagelse": "globalt flag er ikke tilladt"},
    ):
        doc = _minimal_dokument()
        doc["field_map"]["dividends"][0].update(meta)
        assert fm.dokument_fejl(doc) is not None, meta
        with pytest.raises(ValueError):
            fakta_kontrakt.valider_dokument(doc)

    # Metadata og ukendte nøgler valideres også på sumregler og konceptreferencer.
    total = _sum_faktum("TotalTag", 1_000_000_000)
    a = _sum_faktum("PartA", 400_000_000)
    b = _sum_faktum("PartB", 600_000_000)
    gyldig = _sum_dokument([total, a, b], total=["TotalTag"], parts=[["PartA"], ["PartB"]])
    med_meta = copy.deepcopy(gyldig)
    med_meta["field_map"]["sum_field"][0]["valgfri_nul"] = False
    assert fm.dokument_fejl(med_meta) is None
    assert fakta_kontrakt.valider_dokument(med_meta).status == "OK"
    for meta in ({"valgfri_nul": "ja"}, {"undtagelse": ""}, {"ukendt": 1}):
        doc = copy.deepcopy(gyldig)
        doc["field_map"]["sum_field"][0].update(meta)
        assert fm.dokument_fejl(doc) is not None, meta
        with pytest.raises(ValueError):
            fakta_kontrakt.valider_dokument(doc)
    doc = copy.deepcopy(gyldig)
    doc["field_map"]["sum_field"][0]["total"][0]["extra"] = 1
    assert fm.dokument_fejl(doc) is not None
    with pytest.raises(ValueError):
        fakta_kontrakt.valider_dokument(doc)


def test_valgfri_nul_kun_praecis_nul_uden_fact():
    msft = _real_dokument("MSFT")
    rec = fm.match_felt(msft, "preferred_stock", 0.0, block="balance", end="2026-09-30")
    assert rec["status"] == fm.STATUS_NUL_UDEN_POST == "nul_uden_post"
    assert rec["valgfri_nul"] is True
    assert "valgfri_nul" in rec["grund"]
    assert rec["kilde"].startswith("https://data.sec.gov/")
    assert "taxonomy" not in rec and "concept" not in rec

    ikke_nul = fm.match_felt(
        msft, "preferred_stock", 10.0, block="balance", end="2026-09-30",
    )
    assert ikke_nul["status"] == fm.STATUS_MANGLER
    assert ikke_nul.get("valgfri_nul") is True
    assert "kun modelværdi 0" in ikke_nul["grund"]
    assert ikke_nul["status"] != fm.STATUS_NUL_UDEN_POST

    # pension_deficit er tagløs valgfri_nul: 0 uden fact -> nul_uden_post, ikke-nul -> mangler.
    pension_nul = fm.match_felt(
        msft, "pension_deficit", 0.0, block="balance", end="2026-09-30",
    )
    assert pension_nul["status"] == fm.STATUS_NUL_UDEN_POST
    assert pension_nul["valgfri_nul"] is True
    assert "taxonomy" not in pension_nul and "concept" not in pension_nul
    afvist = fm.match_felt(
        msft, "pension_deficit", 1.0, block="balance", end="2026-09-30",
    )
    assert afvist["status"] == fm.STATUS_MANGLER
    assert afvist["status"] != fm.STATUS_NUL_UDEN_POST

    # NVDA har et faktisk 0-fact: det bruges normalt (bekraeftet/forkert), ikke nul_uden_post.
    nvda = _real_dokument("NVDA")
    fact = fm.match_felt(nvda, "preferred_stock", 0.0, block="balance", end="2026-10-25")
    assert fact["status"] == fm.STATUS_BEKRAEFTET
    assert fact["taxonomy"] == "us-gaap" and fact["concept"] == "PreferredStockValueOutstanding"
    forkert = fm.match_felt(nvda, "preferred_stock", 1.0, block="balance", end="2026-10-25")
    assert forkert["status"] == fm.STATUS_FORKERT_VAERDI
    assert forkert["burde_vaere"] == pytest.approx(0.0)

    # WMT har en faktisk ikke-nul-post: valgfri_nul er ikke en vej til 0.
    wmt = _real_dokument("WMT")
    sup = fm.match_felt(
        wmt, "supplier_finance_programs", 7500.0, block="balance", end="2026-10-31",
    )
    assert sup["status"] == fm.STATUS_BEKRAEFTET
    assert sup["concept"] == "SupplierFinanceProgramObligation"
    sup_nul = fm.match_felt(
        wmt, "supplier_finance_programs", 0.0, block="balance", end="2026-10-31",
    )
    assert sup_nul["status"] == fm.STATUS_FORKERT_VAERDI
    assert sup_nul["burde_vaere"] == pytest.approx(7500.0)
    uden_for_perioden = fm.match_felt(
        wmt, "supplier_finance_programs", 0.0, block="balance", end="2030-01-01",
    )
    assert uden_for_perioden["status"] == fm.STATUS_NUL_UDEN_POST
    ikke_nul_uden_fact = fm.match_felt(
        wmt, "supplier_finance_programs", 5.0, block="balance", end="2030-01-01",
    )
    assert ikke_nul_uden_fact["status"] == fm.STATUS_MANGLER

    # Et fact i en anden enhed er stadig en mangel, ikke nul_uden_post.
    msft_eur = copy.deepcopy(msft)
    msft_eur["facts"].append(_sum_faktum(
        "PreferredStockValue", 0, end="2026-09-30", unit="EUR", currency="EUR",
    ))
    rec_eur = fm.match_felt(
        msft_eur, "preferred_stock", 0.0, block="balance", end="2026-09-30",
    )
    assert rec_eur["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in rec_eur["grund"]
    assert rec_eur["status"] != fm.STATUS_NUL_UDEN_POST


def test_undtagelsesfelter_bruger_fakta_og_afviser_forkerte_vaerdier():
    msft = _real_dokument("MSFT")
    for felt in ("da", "acquisitions"):
        rec = fm.match_felt(
            msft, felt, 1.0, period_type="duration", end="2026-06-30", varighed="FY",
        )
        assert rec["status"] == fm.STATUS_MANGLER
        assert rec["ingen_fakta"] is True
        assert "dokumenteret_undtagelse" not in rec
        assert "undtagelse" not in rec
        assert rec["status"] != fm.STATUS_NUL_UDEN_POST

    nvda = _real_dokument("NVDA")
    model_nvda = json.loads(
        (ROOT / "examples" / "NVIDIA" / "model_NVDA.json").read_text(encoding="utf-8")
    )
    for felt, koncept in (
        ("da", "DepreciationDepletionAndAmortization"),
        ("acquisitions", "PaymentsToAcquireBusinessesNetOfCashAcquired"),
    ):
        rec = fm.match_felt(
            nvda, felt, model_nvda["fy"][felt],
            period_type="duration", end="2026-01-25", varighed="FY",
        )
        assert rec["status"] == fm.STATUS_BEKRAEFTET, (felt, rec)
        assert rec["taxonomy"] == "us-gaap" and rec["concept"] == koncept
        assert "dokumenteret_undtagelse" not in rec

    rec_int = fm.match_felt(
        nvda, "interest_paid", 259.0,
        period_type="duration", end="2026-01-25", varighed="FY",
    )
    assert rec_int["status"] == fm.STATUS_MANGLER
    assert rec_int["ingen_fakta"] is True
    assert "dokumenteret_undtagelse" not in rec_int
    # InterestExpense/InterestExpenseNonoperating må aldrig være kandidater.
    assert all(
        koncept.concept not in ("InterestExpense", "InterestExpenseNonoperating")
        for koncept in xf.FELT_MAPPING["interest_paid"].alle_koncepter()
    )

    rec_sh = fm.match_felt(
        nvda, "shares_outstanding_current", 24063.0, block="balance", end="2026-10-25",
    )
    assert rec_sh["status"] == fm.STATUS_MANGLER
    assert rec_sh["ingen_fakta"] is True
    assert "dokumenteret_undtagelse" not in rec_sh

    # Et gyldigt fact bruges normalt; et forkert/afrundet fact afvises.
    msft_da = copy.deepcopy(msft)
    msft_da["facts"].append(_sum_faktum(
        "DepreciationDepletionAndAmortization", 39_000_000_000,
        start="2025-07-01", end="2026-06-30", period_type="duration",
    ))
    rec_da = fm.match_felt(
        msft_da, "da", 38534.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec_da["status"] == fm.STATUS_FORKERT_VAERDI
    assert rec_da["burde_vaere"] == pytest.approx(39000.0)
    assert "dokumenteret_undtagelse" not in rec_da
    rec_da_ok = fm.match_felt(
        msft_da, "da", 39000.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec_da_ok["status"] == fm.STATUS_BEKRAEFTET
    assert rec_da_ok["concept"] == "DepreciationDepletionAndAmortization"

    nvda_sh = copy.deepcopy(nvda)
    nvda_sh["facts"].append(_sum_faktum(
        "EntityCommonStockSharesOutstanding", 24_000_000_000,
        end="2026-10-25", unit="shares", currency=None, taxonomy="dei",
    ))
    afrundet = fm.match_felt(
        nvda_sh, "shares_outstanding_current", 24063.0, block="balance", end="2026-10-25",
    )
    assert afrundet["status"] == fm.STATUS_FORKERT_VAERDI
    assert afrundet["burde_vaere"] == pytest.approx(24000.0)
    nvda_sh["facts"].append(_sum_faktum(
        "EntityCommonStockSharesOutstanding", 24_063_000_000,
        end="2026-10-25", unit="shares", currency=None, taxonomy="dei",
        accn="accn-2", filed="2026-11-01",
    ))
    praecis = fm.match_felt(
        nvda_sh, "shares_outstanding_current", 24063.0, block="balance", end="2026-10-25",
    )
    assert praecis["status"] == fm.STATUS_BEKRAEFTET

    # Et fact med forkert enhed på en undtagelse er en hård mangel, ikke undtagelse/nul.
    msft_da_eur = copy.deepcopy(msft)
    msft_da_eur["facts"].append(_sum_faktum(
        "DepreciationDepletionAndAmortization", 38_534_000_000,
        start="2025-07-01", end="2026-06-30", period_type="duration",
        unit="EUR", currency="EUR",
    ))
    rec_da_eur = fm.match_felt(
        msft_da_eur, "da", 38534.0, period_type="duration", end="2026-06-30", varighed="FY",
    )
    assert rec_da_eur["status"] == fm.STATUS_MANGLER
    assert "enhedsmismatch" in rec_da_eur["grund"]
    assert "ingen_fakta" not in rec_da_eur


def test_end_before_vaelger_nyeste_periode_frem_for_foraeldet_tag():
    gammelt_tag = {
        "concept": "PaymentsToAcquirePropertyPlantAndEquipment",
        "currency": "USD",
        "dimensions": {},
        "fp": "Q3",
        "fy": 2020,
        "id": "xbrl:NVDA:us-gaap:PaymentsToAcquirePropertyPlantAndEquipment:USD:2019-01-28:2019-10-27:old",
        "label": "Payments to Acquire Property, Plant, and Equipment",
        "locator": {"accn": "0001045810-19-000170", "filed": "2019-11-14", "form": "10-Q"},
        "period_end": "2019-10-27",
        "period_start": "2019-01-28",
        "period_type": "duration",
        "source": "xbrl",
        "taxonomy": "us-gaap",
        "unit": "USD",
        "value": 344_000_000,
    }
    nyere_tag = {
        "concept": "PaymentsToAcquireProductiveAssets",
        "currency": "USD",
        "dimensions": {},
        "fp": "Q3",
        "fy": 2026,
        "id": "xbrl:NVDA:us-gaap:PaymentsToAcquireProductiveAssets:USD:2025-01-27:2025-10-26:new",
        "label": "Payments to Acquire Productive Assets",
        "locator": {"accn": "0001045810-25-000230", "filed": "2025-11-19", "form": "10-Q"},
        "period_end": "2025-10-26",
        "period_start": "2025-01-27",
        "period_type": "duration",
        "source": "xbrl",
        "taxonomy": "us-gaap",
        "unit": "USD",
        "value": 4_758_000_000,
    }
    doc = {
        "schema_version": 1,
        "ticker": "NVDA",
        "sources": [{"source": "xbrl", "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json"}],
        "status": "OK",
        "status_koder": [],
        "field_map": {
            "capex": [
                {"taxonomy": "us-gaap", "concept": "PaymentsToAcquirePropertyPlantAndEquipment",
                 "unit": "USD", "sign": 1, "period_type": "duration", "role": "latest"},
                {"taxonomy": "us-gaap", "concept": "PaymentsToAcquireProductiveAssets",
                 "unit": "USD", "sign": 1, "period_type": "duration", "role": "latest"},
            ],
        },
        "facts": [gammelt_tag, nyere_tag],
    }

    rec = fm.match_felt(doc, "capex", 4758.0, block="ytd_prior", end_before="2026-10-25", varighed="9M")
    assert rec["status"] == "bekraeftet"
    assert rec["concept"] == "PaymentsToAcquireProductiveAssets"
    assert rec["periode"]["end"] == "2025-10-26"
