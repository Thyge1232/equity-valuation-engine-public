from __future__ import annotations

import copy
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ingestion import sec_client
from ingestion import xbrl_facts as xf

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "xbrl"

MAPPED_FLOW = (
    "revenue", "cogs", "ebit", "ebt", "tax", "net_income", "cfo", "capex", "sbc", "da",
    "interest_paid", "weighted_average_diluted_shares", "buybacks", "dividends", "acquisitions",
)
MAPPED_BALANCE = (
    "equity", "net_ppe_current", "net_ppe_prior", "goodwill",
    "accounts_receivable", "inventory", "accounts_payable",
)


class _FakeSvar:
    """Response-agtigt objekt til offline SEC-klienttests."""

    def __init__(self, status=200, content=b"{}", *, json_data=None, json_fejl=None):
        self.status_code = status
        self.content = content
        self.headers = {"content-type": "application/json"}
        self._json_data = json_data
        self._json_fejl = json_fejl

    @property
    def text(self):
        return self.content.decode("utf-8", errors="replace")

    def json(self):
        if self._json_fejl is not None:
            raise self._json_fejl
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)


def _fixture(navn: str) -> dict:
    return json.loads((FIXTURES / navn).read_text(encoding="utf-8"))


def _model(eksempel: str, filnavn: str) -> dict:
    return json.loads((ROOT / "examples" / eksempel / filnavn).read_text(encoding="utf-8"))


def _fact_node(entries: list[dict], unit: str = "USD") -> dict:
    return {"label": "test", "description": "test", "units": {unit: entries}}


def _entry(val_mio, *, start=None, end, accn="0000000000-26-000001", fy=2026, fp="FY",
           form="10-K", filed="2026-02-01", **extra) -> dict:
    ud = {
        "val": int(round(val_mio * 1_000_000)),
        "end": end,
        "accn": accn,
        "fy": fy,
        "fp": fp,
        "form": form,
        "filed": filed,
    }
    if start is not None:
        ud["start"] = start
    ud.update(extra)
    return ud


def _minimal_companyfacts(us_gaap=None, dei=None) -> dict:
    facts = {}
    if us_gaap is not None:
        facts["us-gaap"] = us_gaap
    if dei is not None:
        facts["dei"] = dei
    return {"cik": 1, "entityName": "TEST", "facts": facts}


def _assert_felter(modell: dict, resultat: dict, felter) -> None:
    for felt in felter:
        forventet = modell.get(felt)
        if forventet is None:
            assert resultat[felt] is None, f"{felt} skulle være None"
        else:
            assert resultat[felt] == pytest.approx(forventet, abs=1e-6), felt


def _koer_cli(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", "-m", "ingestion.xbrl_facts", *args],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )


def test_companyfacts_url():
    for cik in (789019, "789019", "0000789019"):
        assert xf.companyfacts_url(cik) == \
            "https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json"
    assert xf.companyfacts_url(1045810) == \
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json"
    for ugyldig in ("abc", "", "-1", True, None):
        with pytest.raises(ValueError):
            xf.companyfacts_url(ugyldig)


def test_hent_companyfacts_injiceret_hent_svar_og_fejl():
    data = _fixture("NVDA_companyfacts_real.json")
    kald = []

    def fake_hent(url, **kw):
        kald.append((url, kw))
        return _FakeSvar(json_data=data)

    assert xf.hent_companyfacts("0001045810", hent_svar=fake_hent, brug_cache=False) == data
    assert kald == [(xf.companyfacts_url(1045810), {"brug_cache": False})]

    with pytest.raises(xf.XbrlHTTPError, match="404"):
        xf.hent_companyfacts(789019, hent_svar=lambda url, **kw: _FakeSvar(status=404))
    with pytest.raises(xf.XbrlParseError):
        xf.hent_companyfacts(
            789019,
            hent_svar=lambda url, **kw: _FakeSvar(
                json_fejl=json.JSONDecodeError("bad", "{", 0)),
        )
    with pytest.raises(xf.XbrlParseError):
        xf.hent_companyfacts(789019, hent_svar=lambda url, **kw: _FakeSvar(json_data=[]))


def test_hent_companyfacts_via_sec_client_med_cache(tmp_path):
    data = _fixture("MSFT_companyfacts_real.json")
    raw = json.dumps(data).encode("utf-8")
    kald = []

    def http_get(url, headers, timeout):
        kald.append(url)
        return _FakeSvar(status=200, content=raw)

    faelles = dict(
        sleep=lambda _sek: None,
        clock=lambda: 1000.0,
        brug_cache=True,
        cache_mappe=str(tmp_path),
    )
    assert xf.hent_companyfacts(789019, http_get=http_get, **faelles) == data
    assert kald == [xf.companyfacts_url(789019)]

    def forbudt(*args, **kwargs):
        raise AssertionError("skal have brugt cache")

    assert xf.hent_companyfacts(789019, http_get=forbudt, **faelles) == data


def test_udtraek_fakta_raa_format_og_ukendte_koncepter():
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_synthetic.json"), ticker="MSFT")
    forventede_noegler = {
        "ticker", "taxonomy", "concept", "unit", "value", "start", "end", "period_type",
        "duration_days", "form", "fy", "fp", "accn", "filed", "frame",
    }
    assert fakta
    for f in fakta:
        assert set(f) == forventede_noegler
        assert f["ticker"] == "MSFT"
        assert isinstance(f["value"], int)
    koncepter = {f["concept"] for f in fakta}
    assert "CustomNonGaapMetric" not in koncepter
    assert "ExtensionMetric" not in koncepter
    assert "EntityCommonStockSharesOutstanding" in koncepter

    rev = xf.vaelg_faktum(fakta, "revenue", slut_dato="2026-06-30", varighed="FY")
    assert rev["field"] == "revenue"
    assert rev["taxonomy"] == "us-gaap"
    assert rev["unit"] == "USD"
    assert rev["value"] == 331_839_000_000
    assert rev["start"] == "2025-07-01" and rev["end"] == "2026-06-30"
    assert rev["period_type"] == "duration"
    assert rev["duration_days"] == (dt.date(2026, 6, 30) - dt.date(2025, 7, 1)).days
    assert rev["form"] == "10-K" and rev["fy"] == 2026 and rev["fp"] == "FY"
    assert rev["accn"] == "0000950170-26-000001" and rev["filed"] == "2026-07-30"
    assert "frame" in rev

    dei = next(f for f in fakta if f["taxonomy"] == "dei")
    assert dei["period_type"] == "instant"
    assert dei["duration_days"] is None and dei["start"] is None
    nvda_koncepter = {
        f["concept"] for f in xf.udtraek_fakta(_fixture("NVDA_companyfacts_synthetic.json"))
    }
    assert "InvestmentIncomeInterest" in nvda_koncepter
    assert "NvidiaCustomNonGaapMargin" not in nvda_koncepter


def test_udtraek_fakta_tom_og_malformed_haandteres_paent():
    concept_navn = "RevenueFromContractWithCustomerExcludingAssessedTax"
    varianter = [
        None, [], "tekst", {}, {"facts": None}, {"facts": []},
        {"facts": {"us-gaap": None}},
        {"facts": {"us-gaap": {concept_navn: {"units": {"USD": "ikke-liste"}}}}},
        {"facts": {"us-gaap": {concept_navn: {"units": {"USD": [
            {"val": "123", "end": "2025-12-31"},
            {"val": True, "end": "2025-12-31"},
            {"val": float("nan"), "end": "2025-12-31"},
            {"val": 123},
            {"val": 123, "end": "ikke-dato"},
            {"val": 123, "start": "2026-01-01", "end": "2025-12-31"},
            "ikke-et-dict",
        ]}}}}},
    ]
    for data in varianter:
        assert xf.udtraek_fakta(data) == []

    blandet = _minimal_companyfacts({concept_navn: _fact_node([
        {"val": 123, "end": "ikke-dato"},
        {"val": 456, "start": "2025-01-01", "end": "2025-12-31"},
    ])})
    fakta = xf.udtraek_fakta(blandet)
    assert len(fakta) == 1 and fakta[0]["value"] == 456


def test_kendte_msft_vaerdier_matcher_modellen():
    model = _model("MICROSOFT", "model_MSFT.json")
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_synthetic.json"), ticker="MSFT")

    fy = xf.map_felter(fakta, periode_type="duration", slut_dato="2026-06-30", varighed="FY")
    _assert_felter(model["fy"], fy, MAPPED_FLOW)

    ytd_c = xf.map_felter(fakta, periode_type="duration", slut_dato="2026-09-30", varighed="3M")
    _assert_felter(model["ytd_current"], ytd_c, MAPPED_FLOW)

    ytd_p = xf.map_felter(fakta, periode_type="duration", slut_dato="2025-09-30", varighed="3M")
    _assert_felter(model["ytd_prior"], ytd_p, MAPPED_FLOW)

    balance = xf.map_felter(fakta, periode_type="instant")
    _assert_felter(model["balance"], balance, MAPPED_BALANCE)
    assert balance["shares_outstanding_current"] == pytest.approx(7430.0)


def test_kendte_nvda_vaerdier_matcher_modellen():
    model = _model("NVIDIA", "model_NVDA.json")
    fakta = xf.udtraek_fakta(_fixture("NVDA_companyfacts_synthetic.json"), ticker="NVDA")

    fy = xf.map_felter(fakta, periode_type="duration", slut_dato="2026-01-25", varighed="FY")
    _assert_felter(model["fy"], fy, MAPPED_FLOW)

    ytd_c = xf.map_felter(fakta, periode_type="duration", slut_dato="2026-10-25", varighed="9M")
    _assert_felter(model["ytd_current"], ytd_c, MAPPED_FLOW)

    ytd_p = xf.map_felter(fakta, periode_type="duration", slut_dato="2025-10-26", varighed="9M")
    _assert_felter(model["ytd_prior"], ytd_p, MAPPED_FLOW)

    balance = xf.map_felter(fakta, periode_type="instant")
    _assert_felter(model["balance"], balance, MAPPED_BALANCE)
    assert balance["shares_outstanding_current"] == pytest.approx(24063.0)


def test_kandidatprioritet_og_manglende_felter_gaettes_ikke():
    data = _fixture("MSFT_companyfacts_synthetic.json")
    data["facts"]["us-gaap"]["Revenues"] = _fact_node([_entry(
        300000, start="2025-07-01", end="2026-06-30",
        accn="0000950170-26-000099", fy=2026, fp="FY", form="10-K", filed="2026-07-30",
    )])
    args = dict(periode_type="duration", slut_dato="2026-06-30", varighed="FY")
    assert xf.map_felter(data, **args)["revenue"] == pytest.approx(331839.0)

    del data["facts"]["us-gaap"]["RevenueFromContractWithCustomerExcludingAssessedTax"]
    assert xf.map_felter(data, **args)["revenue"] == pytest.approx(300000.0)

    kun_revenue = _minimal_companyfacts({"Revenues": _fact_node([
        _entry(123, start="2025-01-01", end="2025-12-31"),
    ])})
    resultat = xf.map_felter(
        kun_revenue, periode_type="duration", slut_dato="2025-12-31", varighed="FY",
    )
    assert resultat["revenue"] == pytest.approx(123.0)
    assert all(v is None for felt, v in resultat.items() if felt != "revenue")

    tomt = xf.map_felter({})
    assert tomt and all(v is None for v in tomt.values())
    with pytest.raises(ValueError):
        xf.map_felter(kun_revenue, felter=["findes_ikke"])
    with pytest.raises(ValueError, match="goodwill"):
        xf.map_felter(kun_revenue, periode_type="duration", felter=["goodwill"])
    with pytest.raises(ValueError, match="revenue"):
        xf.vaelg_felter(kun_revenue, periode_type="instant", felter=["revenue"])


def test_for_store_tal_og_overflow_afvises_paent():
    concept_navn = "RevenueFromContractWithCustomerExcludingAssessedTax"
    data = _minimal_companyfacts({concept_navn: _fact_node([
        {"val": 10 ** 400, "start": "2025-01-01", "end": "2025-12-31"},
        {"val": 10 ** 400, "end": "2025-12-31"},
    ])})
    assert xf.udtraek_fakta(data) == []

    for vaerdi in (10 ** 400, float("inf"), float("-inf"), float("nan"), True, "1"):
        with pytest.raises(xf.XbrlParseError):
            xf.konverter_til_mio({"unit": "USD", "value": vaerdi})


def test_start_dato_paa_instant_og_duration_uden_start():
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_real.json"))
    with pytest.raises(ValueError, match="start_dato"):
        xf.vaelg_faktum(fakta, "goodwill", start_dato="2025-01-01")
    with pytest.raises(ValueError, match="start_dato"):
        xf.vaelg_felter(fakta, periode_type="instant", start_dato="2025-01-01")
    with pytest.raises(ValueError, match="start_dato"):
        xf.map_felter(
            fakta, periode_type="instant", felter=["goodwill"], start_dato="2025-01-01",
        )
    with pytest.raises(ValueError, match="start_dato"):
        xf.map_felter(fakta, felter=["goodwill"], start_dato="2025-01-01")

    valgt = xf.vaelg_faktum(
        fakta, "revenue", start_dato="2025-07-01", slut_dato="2026-06-30", varighed="FY",
    )
    assert valgt["value"] == 331_839_000_000

    duration_concept = "RevenueFromContractWithCustomerExcludingAssessedTax"
    cf = _minimal_companyfacts({
        duration_concept: _fact_node([
            {"val": 999_000_000, "end": "2025-12-31"},
            {"val": 123_000_000, "start": "2025-01-01", "end": "2025-12-31"},
        ]),
        "Goodwill": _fact_node([
            {"val": 42_000_000, "end": "2025-12-31"},
        ]),
    })
    renset = xf.udtraek_fakta(cf)
    assert len(renset) == 2
    assert {(f["concept"], f["period_type"], f["value"]) for f in renset} == {
        (duration_concept, "duration", 123_000_000),
        ("Goodwill", "instant", 42_000_000),
    }

    kun_uden_start = _minimal_companyfacts({
        duration_concept: _fact_node([{"val": 123, "end": "2025-12-31"}]),
    })
    assert xf.udtraek_fakta(kun_uden_start) == []


def test_periodevalg_3m_9m_fy_og_sammenligningsaar():
    fakta = xf.udtraek_fakta(_fixture("NVDA_companyfacts_real.json"))

    def rev(**kw):
        return xf.map_felter(fakta, periode_type="duration", felter=["revenue"], **kw)["revenue"]

    assert rev(slut_dato="2026-10-25", varighed="9M", form="10-Q") == pytest.approx(293681.0)
    assert rev(slut_dato="2025-10-26", varighed="9M", form="10-Q") == pytest.approx(147811.0)
    assert rev(slut_dato="2025-10-26", varighed="3M", form="10-Q") == pytest.approx(57006.0)
    assert rev(slut_dato="2026-01-25", varighed="FY", form="10-K") == pytest.approx(215938.0)
    # Sammenligningsår ligger i den nyere 10-K med samme filed/accn som FY2026.
    assert rev(slut_dato="2025-01-26", varighed="FY", form="10-K") == pytest.approx(130497.0)
    assert rev(varighed="FY") == pytest.approx(215938.0)

    q3 = xf.vaelg_faktum(
        fakta, "revenue", slut_dato="2025-10-26", varighed="3M", form="10-Q",
    )
    assert q3["start"] == "2025-07-28" and q3["end"] == "2025-10-26"
    # Samme kvartal er gentaget i den nyere 10-Q (FY2027 Q3), som vinder på filed.
    assert q3["fy"] == 2027 and q3["fp"] == "Q3"
    assert q3["accn"] == "0001045810-26-000101" and q3["filed"] == "2026-12-09"

    assert xf.vaelg_faktum(
        fakta, "revenue", slut_dato="2026-10-25", varighed="9M", fy=2026,
    ) is None
    assert xf.vaelg_faktum(
        fakta, "revenue", slut_dato="2026-10-25", varighed="9M", fy=2027, fp="Q3",
    ) is not None
    assert xf.vaelg_faktum(
        fakta, "revenue", slut_dato="2026-01-25", varighed="FY", form="10-Q",
    ) is None


def test_seneste_filed_restatement_og_accn_tiebreak():
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_synthetic.json"))
    q1 = dict(slut_dato="2026-09-30", varighed="3M")

    rev = xf.vaelg_faktum(fakta, "revenue", form="10-Q", **q1)
    assert rev["form"] == "10-Q/A"
    assert rev["accn"] == "0000950170-26-000015"
    assert rev["value"] == 92_279_000_000
    assert xf.vaelg_faktum(fakta, "revenue", form="10-Q/A", **q1)["value"] == 92_279_000_000

    uden_amend = [f for f in fakta if f["accn"] != "0000950170-26-000015"]
    assert xf.vaelg_faktum(uden_amend, "revenue", form="10-Q", **q1)["value"] == 90_000_000_000

    kandidat = dict(rev)
    kandidat.pop("field", None)
    kandidat.update({"accn": "0000950170-26-000099", "value": 95_000_000_000})
    fakta_med = fakta + [kandidat]
    assert xf.vaelg_faktum(fakta_med, "revenue", form="10-Q", **q1)["value"] == 95_000_000_000

    konflikt = dict(kandidat)
    konflikt["value"] = 96_000_000_000
    assert xf.vaelg_faktum(fakta_med + [konflikt], "revenue", form="10-Q", **q1) is None


def test_enheder_valutasammenligning_og_afvisning():
    fakta = xf.udtraek_fakta(_fixture("MSFT_companyfacts_synthetic.json"))
    rev = xf.vaelg_faktum(fakta, "revenue", slut_dato="2026-06-30", varighed="FY")
    assert rev["unit"] == "USD" and rev["value"] == 331_839_000_000
    assert xf.konverter_til_mio(rev) == pytest.approx(331839.0)

    eur = dict(rev, unit="EUR", value=305_000_000_000)
    with pytest.raises(xf.XbrlEnhedsfejl):
        xf.konverter_til_mio(eur)

    shares = xf.vaelg_faktum(
        fakta, "weighted_average_diluted_shares", slut_dato="2026-06-30", varighed="FY",
    )
    assert shares["unit"] == "shares"
    with pytest.raises(xf.XbrlEnhedsfejl):
        xf.konverter_til_mio(shares)
    assert xf.konverter_til_mio(shares, forventet_enhed="shares") == pytest.approx(7453.0)

    only_eur = copy.deepcopy(_fixture("MSFT_companyfacts_synthetic.json"))
    only_eur["facts"]["us-gaap"][
        "RevenueFromContractWithCustomerExcludingAssessedTax"
    ]["units"].pop("USD")
    with pytest.raises(xf.XbrlEnhedsfejl):
        xf.map_felter(
            only_eur, periode_type="duration", slut_dato="2026-06-30",
            varighed="FY", felter=["revenue"],
        )


def test_fortegnsregler_for_betalinger_og_rente():
    fakta = xf.udtraek_fakta(_fixture("NVDA_companyfacts_synthetic.json"))
    vals = xf.map_felter(
        fakta, periode_type="duration", slut_dato="2026-01-25", varighed="FY",
    )
    for felt, forventet in (
        ("capex", 6042.0),
        ("buybacks", 40086.0),
        ("dividends", 974.0),
        ("acquisitions", 1535.0),
        ("interest_paid", 259.0),
    ):
        assert xf.FELT_MAPPING[felt].fortegn == 1
        assert vals[felt] == pytest.approx(forventet)
        assert vals[felt] > 0
        raw = xf.vaelg_faktum(fakta, felt, slut_dato="2026-01-25", varighed="FY")
        assert raw["value"] > 0

    koncepter = {k.concept for m in xf.FELT_MAPPING.values() for k in m.koncepter}
    assert "InterestPaidNet" in koncepter
    assert "InterestExpense" not in koncepter


def test_sammensatte_felter_og_ttm_gaettes_ikke():
    for felt in ("cash_and_st_investments", "total_debt", "intangibles"):
        assert felt in xf.FELT_MAPPING
        assert xf.FELT_MAPPING[felt].sumregel is not None
        assert felt not in xf.IKKE_DAEKKET_V1
    for felt in (
        "operating_leases", "preferred_stock", "supplier_finance_programs",
        "pension_deficit", "noncontrolling_interests", "interest_income",
        "marketable_equity_securities", "diluted_shares",
    ):
        assert felt in xf.FELT_MAPPING
        assert felt not in xf.IKKE_DAEKKET_V1
    for felt in (
        "other_income_net", "capitalized_software", "ppa_amortization",
        "long_term_investments", "non_marketable_securities",
    ):
        assert felt in xf.IKKE_DAEKKET_V1
        assert felt not in xf.FELT_MAPPING
    assert "net_income_to_common_ttm" in xf.IKKE_DAEKKET_V1
    assert xf.FELT_MAPPING["pension_deficit"].valgfri_nul is True
    assert xf.FELT_MAPPING["diluted_shares"].enhed == "shares"
    assert [k.concept for k in xf.FELT_MAPPING["diluted_shares"].alle_koncepter()] == [
        "WeightedAverageNumberOfDilutedSharesOutstanding",
    ]
    assert all("ttm" not in k.concept.lower() for m in xf.FELT_MAPPING.values()
               for k in m.alle_koncepter())
    # MSFT's da er bevidst fallback: Depreciation + AmortizationOfIntangibleAssets
    # findes i fixturen, men summen (39.000) matcher ikke modellens 38.534.
    assert "Depreciation" not in {k.concept for k in xf.FELT_MAPPING["da"].alle_koncepter()}
    assert "AmortizationOfIntangibleAssets" not in {
        k.concept for k in xf.FELT_MAPPING["da"].alle_koncepter()
    }


def test_cli_input_offline_og_json_fil(tmp_path):
    r = _koer_cli([
        "--input", str(FIXTURES / "MSFT_companyfacts_real.json"), "--ticker", "MSFT",
        "--slut-dato", "2026-06-30", "--varighed", "FY", "--form", "10-K",
    ])
    assert r.returncode == 0, r.stderr
    rapport = json.loads(r.stdout)
    assert rapport["ticker"] == "MSFT"
    assert rapport["kilde"] == "fil"
    assert rapport["fakta_antal"] == len(rapport["fakta"]) > 0
    assert "mapped_felter" in rapport
    assert rapport["fakta"][0]["ticker"] == "MSFT"
    assert rapport["mapped_felter"]["revenue"] == pytest.approx(331839.0)
    assert rapport["mapped_felter"]["cogs"] == pytest.approx(106374.0)

    ud = tmp_path / "nvda_mapped.json"
    r2 = _koer_cli([
        "--input", str(FIXTURES / "NVDA_companyfacts_real.json"),
        "--ticker", "NVDA", "--slut-dato", "2026-01-25", "--varighed", "FY",
        "--form", "10-K", "--json", str(ud),
    ])
    assert r2.returncode == 0, r2.stderr
    assert r2.stdout == ""
    data = json.loads(ud.read_text(encoding="utf-8"))
    assert data["ticker"] == "NVDA" and data["kilde"] == "fil"
    assert data["fakta_antal"] > 0
    assert data["mapped_felter"]["revenue"] == pytest.approx(215938.0)


@pytest.mark.parametrize("fejl", [
    sec_client.SecNetworkError("netværksfejl i test"),
    sec_client.SecHTTPError("HTTP-fejl i test"),
])
def test_cli_cik_sec_fejl_giver_fejl_og_returkode_1(fejl, monkeypatch, capsys):
    def kast(url, **kwargs):
        raise fejl

    monkeypatch.setattr(sec_client, "hent_svar", kast)
    assert xf.main(["--cik", "789019"]) == 1
    fanget = capsys.readouterr()
    assert fanget.out == ""
    assert "Fejl:" in fanget.err and str(fejl) in fanget.err
    assert "Traceback" not in fanget.err


def test_cli_help_og_fejl_er_offline(tmp_path):
    r = _koer_cli(["--help"])
    assert r.returncode == 0
    for flag in ("--input", "--cik", "--ticker", "--json"):
        assert flag in r.stdout

    r2 = _koer_cli(["--input", str(tmp_path / "findes_ikke.json")])
    assert r2.returncode == 1
    assert "Fejl:" in r2.stderr

    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    r3 = _koer_cli(["--input", str(bad)])
    assert r3.returncode == 1
    assert "Ugyldig JSON" in r3.stderr
