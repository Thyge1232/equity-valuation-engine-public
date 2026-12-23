from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ingestion import facts as fakta_kontrakt
from ingestion import xbrl_facts as xf

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "xbrl"

MAPPED_FLOW = (
    "revenue", "cogs", "ebit", "ebt", "tax", "net_income", "cfo", "capex", "sbc", "da",
    "interest_paid", "interest_income", "weighted_average_diluted_shares", "buybacks",
    "dividends", "acquisitions",
)
MAPPED_BALANCE = (
    "equity", "net_ppe_current", "net_ppe_prior", "goodwill",
    "accounts_receivable", "inventory", "accounts_payable",
)
TILLADTE_EKSTRA_KONCEPTER = {
    "PaymentsToAcquireProductiveAssets",
    "Depreciation",
    "AmortizationOfIntangibleAssets",
}

REAL = {
    "MSFT": {
        "cik": 789019,
        "cik_tekst": "0000789019",
        "entity": "MICROSOFT CORP",
        "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json",
        "hentet": "2026-12-23",
        "original_sha256": "8c1903c041f5c27e86ed15f37debb1f41882b7904bba129ef9edc76478b1e8ea",
        "trimmed_sha256": "94941f533071ba409a2e53e5b57ed39f1d65f5487e663eb56ec1187884b118a6",
        "lf_sha256": "1b58af986ba42c426dbe72a2f6769507581e054edcd1d86c0c4aef0594ab8a69",
        "facts": 694,
    },
    "NVDA": {
        "cik": 1045810,
        "cik_tekst": "0001045810",
        "entity": "NVIDIA CORP",
        "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json",
        "hentet": "2026-12-23",
        "original_sha256": "7988499a02062e73c52c5e49154dcd9c69f82a1d0809af3b5432f087e701de66",
        "trimmed_sha256": "495a9f50c9920dd9203f92be09492e9f10b7c09cbcb2fc7d8580baf342b8e5ca",
        "lf_sha256": "e624290d38e65bf87330f55abd57d4496580bf79ec4fc8c6dc4dade7f03b8bb5",
        "facts": 841,
    },
    "WMT": {
        "cik": 104169,
        "cik_tekst": "0000104169",
        "entity": "Walmart Inc.",
        "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000104169.json",
        "hentet": "2026-12-23",
        "original_sha256": "05aff527f9a1343daa31292b3747885b9dc4dade59223c65e2e142698f9fe93b",
        "trimmed_sha256": "742bcd01ca1f9acb8293c63f6694ea86d3342d2911a0d2fb119c602c3a13c438",
        "lf_sha256": "fea75bd5fd452d84f78148c3d8bca81a2b6e6e1a55c9c8a0ba4b7f6ca1f75ca1",
        "facts": 879,
    },
    "CAT": {
        "cik": 18230,
        "cik_tekst": "0000018230",
        "entity": "CATERPILLAR INC",
        "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000018230.json",
        "hentet": "2026-12-23",
        "original_sha256": "0fe50d57bf90ee91f2997ca309353b4b86c2adc192ba9c469623ea7c2f52cfb7",
        "trimmed_sha256": "413a8c758c1b87a244e4e86d7d5b8a00882af1701663a98b3ec59fedf70b397d",
        "lf_sha256": "a94e2336e55edbd31de98a073940137a4c8b77813e2eff2942bb1fef6cae2851",
        "facts": 603,
    },
}
SYNTHETIC_SHA256 = {
    "MSFT": "5c104043e7c4d5c738c40462e244e39ca5d0abd23599bceeb31574351a3d97f4",
    "NVDA": "ed0145371badae03e6f1b4e59f59461eedc62995e20fd1016935695b88bd4d8f",
}


def _fixture(navn: str) -> dict:
    return json.loads((FIXTURES / navn).read_text(encoding="utf-8"))


def _model(eksempel: str, filnavn: str) -> dict:
    return json.loads((ROOT / "examples" / eksempel / filnavn).read_text(encoding="utf-8"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_fixture_readme_har_kilder_trimregel_og_matcher_filer():
    readme = (FIXTURES / "README.md").read_text(encoding="utf-8")
    assert "2026-12-23" in readme
    assert "SEC" in readme

    for tic, info in REAL.items():
        fil = FIXTURES / f"{tic}_companyfacts_real.json"
        raa = fil.read_bytes()
        raa_sha = _sha256(raa)
        lf_sha = _sha256(raa.replace(b"\r\n", b"\n"))
        assert lf_sha == info["lf_sha256"]
        assert raa_sha in (info["trimmed_sha256"], info["lf_sha256"])
        assert info["url"] in readme
        assert info["cik_tekst"] in readme
        assert info["hentet"] in readme
        assert info["original_sha256"] in readme
        assert info["trimmed_sha256"] in readme
        assert info["lf_sha256"] in readme

    for tic, forventet_sha in SYNTHETIC_SHA256.items():
        fil = FIXTURES / f"{tic}_companyfacts_synthetic.json"
        assert _sha256(fil.read_bytes()) == forventet_sha
        assert forventet_sha in readme
        assert f"{tic}_companyfacts_synthetic.json" in readme


@pytest.mark.parametrize("tic", ["MSFT", "NVDA", "WMT", "CAT"])
def test_real_fixture_er_trimmet_sec_uddrag(tic):
    info = REAL[tic]
    data = _fixture(f"{tic}_companyfacts_real.json")
    assert data["cik"] == info["cik"]
    assert data["entityName"] == info["entity"]
    assert set(data["facts"]) == {"us-gaap", "dei"}

    tilladte_koncepter = {
        k.concept for m in xf.FELT_MAPPING.values() for k in m.alle_koncepter()
    } | TILLADTE_EKSTRA_KONCEPTER
    koncepter = set()
    for taksonomi, node in data["facts"].items():
        assert taksonomi in ("us-gaap", "dei")
        for koncept, cnode in node.items():
            koncepter.add(koncept)
            assert "description" not in cnode
            assert isinstance(cnode.get("label"), str) and cnode["label"]
            for raekker in cnode["units"].values():
                for entry in raekker:
                    assert entry["end"] >= "2024-01-01"
    assert koncepter <= tilladte_koncepter
    if tic in ("MSFT", "NVDA", "CAT"):
        assert {"Depreciation", "AmortizationOfIntangibleAssets"} <= koncepter
    if tic == "NVDA":
        assert "PaymentsToAcquireProductiveAssets" in koncepter
    if tic == "WMT":
        assert "DepreciationAmortizationAndAccretionNet" in koncepter
    assert koncepter & {
        "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
    }
    if tic == "MSFT":
        assert "Revenues" not in koncepter
    if tic == "NVDA":
        assert "Revenues" in koncepter


@pytest.mark.parametrize("tic", ["MSFT", "NVDA", "WMT", "CAT"])
def test_real_fixture_til_dokument_og_udtraek_er_ok(tic):
    info = REAL[tic]
    data = _fixture(f"{tic}_companyfacts_real.json")
    fakta = xf.udtraek_fakta(data, ticker=tic)
    doc = xf.til_dokument(data, ticker=tic)

    assert len(fakta) == info["facts"]
    assert len(doc["facts"]) == info["facts"]
    assert doc["status"] == "OK" and doc["status_koder"] == []
    assert fakta_kontrakt.valider_dokument(doc).status == "OK"
    assert doc["sources"][0]["url"] == info["url"]
    assert doc["sources"][0]["entity"] == info["entity"]


def test_real_msft_konkrete_vaerdier_og_modelmatch():
    model = _model("MICROSOFT", "model_MSFT.json")
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_real.json"), ticker="MSFT")

    rev = xf.vaelg_faktum(
        fakta, "revenue", slut_dato="2026-06-30", varighed="FY",
    )
    assert rev["value"] == 331_839_000_000
    assert rev["concept"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert rev["start"] == "2025-07-01" and rev["end"] == "2026-06-30"
    assert rev["accn"] == "0001193125-26-323660"
    assert rev["filed"] == "2026-07-29" and rev["form"] == "10-K"

    fy = xf.map_felter(
        fakta, periode_type="duration", slut_dato="2026-06-30", varighed="FY",
    )
    assert fy["revenue"] == pytest.approx(331839.0)
    assert fy["cfo"] == pytest.approx(182935.0)
    assert fy["capex"] == pytest.approx(115948.0)
    assert fy["sbc"] == pytest.approx(12405.0)
    assert fy["da"] is None and fy["acquisitions"] is None
    assert xf.vaelg_faktum(
        fakta, "capex", slut_dato="2026-06-30", varighed="FY",
    )["concept"] == "PaymentsToAcquirePropertyPlantAndEquipment"

    for blok, slut, varighed in (
        ("fy", "2026-06-30", "FY"),
        ("ytd_current", "2026-09-30", "3M"),
        ("ytd_prior", "2025-09-30", "3M"),
    ):
        mapped = xf.map_felter(
            fakta, periode_type="duration", slut_dato=slut, varighed=varighed,
        )
        for felt in MAPPED_FLOW:
            model_vaerdi = model[blok].get(felt)
            if model_vaerdi is None:
                continue
            if felt in ("da", "acquisitions"):
                assert mapped[felt] is None, (blok, felt)
            else:
                assert mapped[felt] == pytest.approx(model_vaerdi), (blok, felt)

    balance = xf.map_felter(fakta, periode_type="instant", slut_dato="2026-09-30")
    for felt in MAPPED_BALANCE:
        assert balance[felt] == pytest.approx(model["balance"][felt]), felt
    for felt in (
        "cash_and_st_investments", "total_debt", "operating_leases", "intangibles",
    ):
        assert balance[felt] == pytest.approx(model["balance"][felt]), felt
    # Kasse er total-tagget (64.509), ikke total + dele (dobbeltregning).
    assert balance["cash_and_st_investments"] == pytest.approx(64509.0)

    # da er bevidst fallback for MSFT: Depreciation + AmortizationOfIntangibleAssets
    # i 10-K'et er 34.300 + 4.700 = 39.000 mio., ikke modellens 38.534 mio.
    raa = _fixture("MSFT_companyfacts_real.json")["facts"]["us-gaap"]
    da_dele = {}
    for concept in ("Depreciation", "AmortizationOfIntangibleAssets"):
        faktum = xf.vaelg_faktum(
            fakta, "da", slut_dato="2026-06-30", varighed="FY",
        )
        assert faktum is None
        raekker = raa[concept]["units"]["USD"]
        da_dele[concept] = next(
            r["val"] for r in raekker
            if r.get("start") == "2025-07-01" and r.get("end") == "2026-06-30"
        )
    assert da_dele == {
        "Depreciation": 34_300_000_000,
        "AmortizationOfIntangibleAssets": 4_700_000_000,
    }
    assert sum(da_dele.values()) / 1_000_000.0 == pytest.approx(39000.0)
    assert sum(da_dele.values()) / 1_000_000.0 != pytest.approx(model["fy"]["da"])


def test_real_nvda_konkrete_vaerdier_og_modelmatch():
    model = _model("NVIDIA", "model_NVDA.json")
    fakta = xf.udtraek_fakta(_fixture("NVDA_companyfacts_real.json"), ticker="NVDA")

    fy = xf.map_felter(
        fakta, periode_type="duration", slut_dato="2026-01-25", varighed="FY",
    )
    ytd_c = xf.map_felter(
        fakta, periode_type="duration", slut_dato="2026-10-25", varighed="9M",
    )
    ytd_p = xf.map_felter(
        fakta, periode_type="duration", slut_dato="2025-10-26", varighed="9M",
    )

    assert fy["revenue"] == pytest.approx(215938.0)
    assert ytd_c["revenue"] == pytest.approx(293681.0)
    assert fy["cfo"] == pytest.approx(102718.0)
    assert ytd_c["cfo"] == pytest.approx(122675.0)
    assert fy["capex"] == pytest.approx(6042.0)
    assert ytd_c["capex"] == pytest.approx(8856.0)
    assert ytd_p["capex"] == pytest.approx(4758.0)

    for slut, varighed in (
        ("2026-01-25", "FY"), ("2026-10-25", "9M"), ("2025-10-26", "9M"),
    ):
        capex = xf.vaelg_faktum(fakta, "capex", slut_dato=slut, varighed=varighed)
        assert capex["concept"] == "PaymentsToAcquireProductiveAssets"

    for blok, mapped in (
        ("fy", fy), ("ytd_current", ytd_c), ("ytd_prior", ytd_p),
    ):
        for felt in MAPPED_FLOW:
            model_vaerdi = model[blok].get(felt)
            if model_vaerdi is None:
                continue
            if felt == "interest_paid":
                assert mapped[felt] is None, (blok, felt)
            else:
                assert mapped[felt] == pytest.approx(model_vaerdi), (blok, felt)

    balance = xf.map_felter(fakta, periode_type="instant", slut_dato="2026-10-25")
    for felt in MAPPED_BALANCE:
        if felt == "net_ppe_prior":
            continue
        assert balance[felt] == pytest.approx(model["balance"][felt]), felt
    for felt in (
        "cash_and_st_investments", "total_debt", "operating_leases", "intangibles",
        "preferred_stock", "marketable_equity_securities",
    ):
        assert balance[felt] == pytest.approx(model["balance"][felt]), felt
    assert balance["cash_and_st_investments"] == pytest.approx(53512.0)
    assert balance["preferred_stock"] == pytest.approx(0.0)
    # Modellens net_ppe_prior (10.383) er FY-balancen pr. fy.period_end, ikke
    # den umiddelbare foregående kvartalsbalance (14.285).
    assert balance["net_ppe_prior"] == pytest.approx(14285.0)
    fy_balance = xf.map_felter(fakta, periode_type="instant", slut_dato="2026-01-25")
    assert fy_balance["net_ppe_current"] == pytest.approx(model["balance"]["net_ppe_prior"])
    assert fy_balance["net_ppe_current"] == pytest.approx(10383.0)


def test_real_wmt_og_cat_sammensatte_felter_og_sumdriver():
    wmt = xf.udtraek_fakta(_fixture("WMT_companyfacts_real.json"), ticker="WMT")
    wmt_bal = xf.map_felter(wmt, periode_type="instant", slut_dato="2026-10-31")
    assert wmt_bal["cash_and_st_investments"] is None  # mangler kortfristede investeringer
    assert wmt_bal["total_debt"] == pytest.approx(45183.0)
    assert wmt_bal["operating_leases"] == pytest.approx(15126.0)
    assert wmt_bal["supplier_finance_programs"] == pytest.approx(7500.0)
    assert wmt_bal["noncontrolling_interests"] == pytest.approx(6245.0)
    # Indefinite-lived intangibles er kun oplyst i årsregnskabet (samme seneste <= dato).
    assert wmt_bal["intangibles"] == pytest.approx(4300.0)
    wmt_fy = xf.map_felter(wmt, periode_type="instant", slut_dato="2026-01-31")
    assert wmt_fy["intangibles"] == pytest.approx(4300.0)

    cat = xf.udtraek_fakta(_fixture("CAT_companyfacts_real.json"), ticker="CAT")
    cat_q3 = xf.map_felter(cat, periode_type="instant", slut_dato="2026-09-30")
    assert cat_q3["cash_and_st_investments"] is None
    assert cat_q3["operating_leases"] == pytest.approx(570.0)  # seneste årsbalance
    assert cat_q3["noncontrolling_interests"] == pytest.approx(-1.0)
    assert cat_q3["supplier_finance_programs"] == pytest.approx(936.0)
    assert cat_q3["intangibles"] == pytest.approx(409.0)
    cat_fy = xf.map_felter(cat, periode_type="instant", slut_dato="2025-12-31")
    assert cat_fy["supplier_finance_programs"] == pytest.approx(936.0)
    # LongTermDebtNoncurrent findes, men LongTermDebtCurrent mangler: total_debt må
    # ikke blive en delsum (og ShortTermBorrowings indgår ikke i total_debt).
    assert cat_fy["total_debt"] is None


def test_operating_leases_er_bevidst_noncurrent_linje():
    mapping = xf.FELT_MAPPING["operating_leases"]
    assert mapping.sumregel is None
    assert [k.concept for k in mapping.koncepter] == ["OperatingLeaseLiabilityNoncurrent"]
    # Modellernes operating_leases er linjen "Operating lease liabilities"/"Long-term
    # operating lease liabilities" (den langfristede del); motorens balance_kapital
    # bruger feltet uændret. Total inkl. kortfristet del mappes bevidst ikke.
    for tic, dato, forventet in (
        ("MSFT", "2026-09-30", 21719.0),
        ("NVDA", "2026-10-25", 5777.0),
        ("WMT", "2026-10-31", 15126.0),
        ("CAT", "2025-12-31", 570.0),
    ):
        fakta = xf.udtraek_fakta(_fixture(f"{tic}_companyfacts_real.json"), ticker=tic)
        mapped = xf.map_felter(fakta, periode_type="instant", slut_dato=dato)
        assert mapped["operating_leases"] == pytest.approx(forventet), tic


def test_nye_mappinger_faktiske_vaerdier_fortegn_og_periode():
    def fakta_for(tic):
        return xf.udtraek_fakta(_fixture(f"{tic}_companyfacts_real.json"), ticker=tic)

    msft = fakta_for("MSFT")
    msft_fy = xf.map_felter(
        msft, periode_type="duration", slut_dato="2026-06-30", varighed="FY",
    )
    assert msft_fy["share_tax_withholding"] == pytest.approx(5600.0)
    assert msft_fy["nci_distributions"] is None
    msft_q1 = xf.map_felter(
        msft, periode_type="duration", slut_dato="2026-09-30", varighed="3M",
    )
    assert msft_q1["share_tax_withholding"] == pytest.approx(1500.0)
    valgt = xf.vaelg_faktum(
        msft, "share_tax_withholding", slut_dato="2026-06-30", varighed="FY",
    )
    assert valgt["start"] == "2025-07-01" and valgt["end"] == "2026-06-30"
    assert valgt["concept"] == "PaymentsRelatedToTaxWithholdingForShareBasedCompensation"
    assert xf.FELT_MAPPING["share_tax_withholding"].fortegn == 1

    nvda = fakta_for("NVDA")
    nvda_fy = xf.map_felter(
        nvda, periode_type="duration", slut_dato="2026-01-25", varighed="FY",
    )
    assert nvda_fy["share_tax_withholding"] == pytest.approx(7948.0)
    assert nvda_fy["interest_income"] == pytest.approx(2300.0)
    nvda_9m = xf.map_felter(
        nvda, periode_type="duration", slut_dato="2026-10-25", varighed="9M",
    )
    assert nvda_9m["share_tax_withholding"] == pytest.approx(6238.0)
    assert nvda_9m["interest_income"] == pytest.approx(1618.0)
    valgt_int = xf.vaelg_faktum(
        nvda, "interest_income", slut_dato="2026-01-25", varighed="FY",
    )
    assert valgt_int["start"] == "2025-01-27" and valgt_int["end"] == "2026-01-25"
    nvda_bal = xf.map_felter(nvda, periode_type="instant", slut_dato="2026-10-25")
    assert nvda_bal["marketable_equity_securities"] == pytest.approx(44219.0)
    assert nvda_bal["preferred_stock"] == pytest.approx(0.0)

    wmt = fakta_for("WMT")
    wmt_fy = xf.map_felter(
        wmt, periode_type="duration", slut_dato="2026-01-31", varighed="FY",
    )
    assert wmt_fy["nci_distributions"] == pytest.approx(439.0)
    assert wmt_fy["interest_income"] == pytest.approx(368.0)
    assert xf.FELT_MAPPING["nci_distributions"].fortegn == 1
    valgt_nci = xf.vaelg_faktum(
        wmt, "nci_distributions", slut_dato="2026-01-31", varighed="FY",
    )
    assert valgt_nci["concept"] == "PaymentsOfDividendsMinorityInterest"
    assert valgt_nci["start"] == "2025-02-01" and valgt_nci["end"] == "2026-01-31"
    wmt_9m = xf.map_felter(
        wmt, periode_type="duration", slut_dato="2026-10-31", varighed="9M",
    )
    assert wmt_9m["interest_income"] == pytest.approx(260.0)
    wmt_bal = xf.map_felter(wmt, periode_type="instant", slut_dato="2026-10-31")
    assert wmt_bal["supplier_finance_programs"] == pytest.approx(7500.0)
    assert wmt_bal["noncontrolling_interests"] == pytest.approx(6245.0)
    wmt_old_bal = xf.map_felter(wmt, periode_type="instant", slut_dato="2025-01-31")
    assert wmt_old_bal["marketable_equity_securities"] == pytest.approx(3041.0)

    cat = fakta_for("CAT")
    cat_fy = xf.map_felter(cat, periode_type="instant", slut_dato="2025-12-31")
    assert cat_fy["supplier_finance_programs"] == pytest.approx(936.0)
    cat_q3 = xf.map_felter(cat, periode_type="instant", slut_dato="2026-09-30")
    assert cat_q3["noncontrolling_interests"] == pytest.approx(-1.0)
    assert cat_q3["intangibles"] == pytest.approx(409.0)
