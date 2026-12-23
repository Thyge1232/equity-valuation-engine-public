from __future__ import annotations

import email.utils
import json

import pytest

from ingestion import sec_client


class FakeResponse:
    def __init__(self, status_code=200, content=b"", headers=None, json_data=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self._json_data = json_data

    @property
    def text(self):
        return self.content.decode("utf-8")

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)


class FakeClock:
    def __init__(self, nu=1000.0):
        self.nu = nu
        self.soevn = []

    def __call__(self):
        return self.nu

    def sleep(self, sek):
        self.soevn.append(sek)
        self.nu += sek


class FakeHTTP:
    def __init__(self, *svar):
        self._svar = list(svar)
        self.kald = []

    def __call__(self, url, headers=None, timeout=None):
        self.kald.append({"url": url, "headers": dict(headers or {}), "timeout": timeout})
        if not self._svar:
            raise AssertionError(f"uventet HTTP-kald: {url}")
        naeste = self._svar.pop(0)
        if isinstance(naeste, BaseException):
            raise naeste
        return naeste


@pytest.fixture(autouse=True)
def _ren_klient(tmp_path, monkeypatch):
    monkeypatch.setenv("EVE_SEC_CACHE_DIR", str(tmp_path / "cache"))
    sec_client.nulstil_throttle()
    yield
    sec_client.nulstil_throttle()


def _rad(form, report_date, accession, doc, **extra):
    return {"form": form, "reportDate": report_date, "accessionNumber": accession,
            "primaryDocument": doc, **extra}


def _submissions(rows):
    recent = {k: [] for k in ("form", "accessionNumber", "primaryDocument",
                              "reportDate", "filingDate", "isXBRL")}
    for rad in rows:
        recent["form"].append(rad["form"])
        recent["accessionNumber"].append(rad["accessionNumber"])
        recent["primaryDocument"].append(rad["primaryDocument"])
        recent["reportDate"].append(rad["reportDate"])
        recent["filingDate"].append(rad.get("filingDate", rad["reportDate"]))
        recent["isXBRL"].append(rad.get("isXBRL", 0))
    return {"filings": {"recent": recent}}


def test_filings_url_bygges_fra_cik_og_filing():
    filing = {"accessionNumber": "000032019325000010", "primaryDocument": "aapl-20250927.htm"}
    assert sec_client.filings_url("0000320193", filing) == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019325000010/aapl-20250927.htm"
    )


def test_hent_raa_og_cache_hit_uden_netvaerk(tmp_path):
    url = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000010/aapl.htm"
    indhold = b"<html>Microsoft</html>"
    svar = FakeResponse(200, indhold, {"Content-Type": "text/html", "User-Agent": "Fake/1.0"})
    clock = FakeClock()
    http = FakeHTTP(svar)
    status, raa = sec_client.hent_raa(url, http_get=http, clock=clock, sleep=clock.sleep)
    assert (status, raa) == (200, indhold)
    assert len(http.kald) == 1
    assert http.kald[0]["url"] == url
    assert http.kald[0]["timeout"] == sec_client.TIMEOUT_SEKUNDER

    tom_http = FakeHTTP()
    status2, raa2 = sec_client.hent_raa(url, http_get=tom_http, clock=clock, sleep=clock.sleep)
    assert (status2, raa2) == (200, indhold)
    assert tom_http.kald == []


def test_cache_hit_har_samme_response_interface(tmp_path):
    url = "https://data.sec.gov/submissions/CIK0000320193.json"
    data = {"filings": {"recent": {"form": ["10-K"]}}}
    indhold = json.dumps(data).encode("utf-8")
    svar = FakeResponse(200, indhold, {
        "Content-Type": "application/json",
        "ETag": '"e1"',
        "User-Agent": "Fake/1.0",
        "Set-Cookie": "a=b",
    })
    clock = FakeClock()
    http = FakeHTTP(svar)
    første = sec_client.hent_svar(url, http_get=http, clock=clock, sleep=clock.sleep)
    assert første.status_code == 200
    assert første.json() == data

    tom_http = FakeHTTP()
    andet = sec_client.hent_svar(url, http_get=tom_http, clock=clock, sleep=clock.sleep)
    assert tom_http.kald == []
    assert andet.status_code == 200
    assert andet.content == indhold
    assert andet.text == indhold.decode("utf-8")
    assert andet.headers == {"content-type": "application/json", "etag": '"e1"'}
    assert andet.json() == data


def test_cache_kan_slaas_fra_og_omdirigeres(tmp_path):
    url = "https://www.sec.gov/files/company_tickers.json"
    clock = FakeClock()
    http1 = FakeHTTP(FakeResponse(200, b"a"))
    første = sec_client.hent_svar(url, http_get=http1, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert første.status_code == 200
    assert not (tmp_path / "cache").exists()

    http2 = FakeHTTP(FakeResponse(200, b"b"))
    andet = sec_client.hent_svar(url, http_get=http2, clock=clock, sleep=clock.sleep)
    assert len(http2.kald) == 1
    assert andet.content == b"b"
    assert (tmp_path / "cache").exists()

    tom_http = FakeHTTP()
    tredje = sec_client.hent_svar(url, http_get=tom_http, clock=clock, sleep=clock.sleep)
    assert tredje.content == b"b"
    assert tom_http.kald == []


def test_retry_paa_429_respekterer_retry_after(tmp_path):
    clock = FakeClock(nu=1000.0)
    http = FakeHTTP(
        FakeResponse(429, b"slow", {"Retry-After": "2"}),
        FakeResponse(200, b"ok"),
    )
    svar = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert svar.status_code == 200
    assert svar.content == b"ok"
    assert len(http.kald) == 2
    assert clock.soevn == [2.0]


def test_retry_after_har_loft_og_bruger_backoff(tmp_path):
    clock = FakeClock()
    http = FakeHTTP(
        FakeResponse(429, b"", {"Retry-After": "9999"}),
        FakeResponse(200, b"ok"),
    )
    svar = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert svar.status_code == 200
    assert clock.soevn == [sec_client.RETRY_AFTER_LOFT_SEKUNDER]

    clock2 = FakeClock()
    http2 = FakeHTTP(
        FakeResponse(503, b""),
        FakeResponse(200, b"ok"),
    )
    svar2 = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                 http_get=http2, clock=clock2, sleep=clock2.sleep, brug_cache=False)
    assert svar2.status_code == 200
    assert clock2.soevn == [sec_client.RETRY_BACKOFF_SEKUNDER]


@pytest.mark.parametrize("retry_after", ["nan", "inf", "-inf", "NaN"])
def test_ikke_endelig_retry_after_falder_til_backoff(retry_after):
    clock = FakeClock()
    http = FakeHTTP(
        FakeResponse(429, b"", {"Retry-After": retry_after}),
        FakeResponse(200, b"ok"),
    )
    svar = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert svar.status_code == 200
    assert clock.soevn == [sec_client.RETRY_BACKOFF_SEKUNDER]


def test_retry_after_http_dato(tmp_path):
    clock = FakeClock(nu=1_700_000_000.0)
    dato = email.utils.formatdate(clock.nu + 5, usegmt=True)
    http = FakeHTTP(
        FakeResponse(429, b"", {"Retry-After": dato}),
        FakeResponse(200, b"ok"),
    )
    svar = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert svar.status_code == 200
    assert len(clock.soevn) == 1
    assert clock.soevn[0] == pytest.approx(5.0, abs=1.0)


def test_5xx_forsoeg_udtoemt_returnerer_sidste_svar_og_caches_ikke(tmp_path):
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(500), FakeResponse(503), FakeResponse(502))
    svar = sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                                http_get=http, clock=clock, sleep=clock.sleep)
    assert svar.status_code == 502
    assert len(http.kald) == 3
    assert clock.soevn == [0.5, 1.0]
    assert not (tmp_path / "cache").exists()


def test_netvaerksfejl_kaster_sec_network_error_efter_forsoeg(tmp_path):
    clock = FakeClock()
    http = FakeHTTP(OSError("forbindelse afbrudt"), ConnectionError("igen"), OSError("sidste fejl"))
    url = "https://www.sec.gov/files/company_tickers.json"
    with pytest.raises(sec_client.SecNetworkError) as exc:
        sec_client.hent_svar(url, http_get=http, clock=clock, sleep=clock.sleep)
    assert issubclass(sec_client.SecNetworkError, Exception)
    assert url in str(exc.value)
    assert "sidste fejl" in str(exc.value)
    assert len(http.kald) == 3
    assert not (tmp_path / "cache").exists()


def test_netvaerksfejl_kan_retryes_til_succes_og_caches(tmp_path):
    clock = FakeClock()
    url = "https://www.sec.gov/files/company_tickers.json"
    http = FakeHTTP(OSError("blip"), FakeResponse(200, b"ok"))
    svar = sec_client.hent_svar(url, http_get=http, clock=clock, sleep=clock.sleep)
    assert svar.status_code == 200
    assert svar.content == b"ok"
    assert len(http.kald) == 2
    tom_http = FakeHTTP()
    assert sec_client.hent_svar(url, http_get=tom_http, clock=clock, sleep=clock.sleep).content == b"ok"
    assert tom_http.kald == []


@pytest.mark.parametrize("status", [400, 403, 404])
def test_non_200_returneres_uoendret_og_caches_ikke(tmp_path, status):
    clock = FakeClock()
    url = f"https://data.sec.gov/submissions/CIK0000320193.json?status={status}"
    http = FakeHTTP(FakeResponse(status, b"nej"))
    svar = sec_client.hent_svar(url, http_get=http, clock=clock, sleep=clock.sleep)
    assert svar.status_code == status
    assert svar.content == b"nej"
    assert len(http.kald) == 1
    assert clock.soevn == []
    assert not (tmp_path / "cache").exists()


def test_hent_raa_non_200_giver_none_og_caches_ikke(tmp_path):
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(404, b"nej"))
    assert sec_client.hent_raa("https://www.sec.gov/Archives/edgar/data/320193/x.htm",
                               http_get=http, clock=clock, sleep=clock.sleep) == (404, None)
    assert not (tmp_path / "cache").exists()


def test_throttle_holder_min_afstand_mellem_live_kald():
    clock = FakeClock(1000.0)
    http = FakeHTTP(FakeResponse(200, b"a"), FakeResponse(200, b"b"))
    for _ in range(2):
        sec_client.hent_svar("https://www.sec.gov/files/company_tickers.json",
                             http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert len(http.kald) == 2
    assert clock.soevn == [pytest.approx(sec_client.MIN_MELLEMRUM_SEKUNDER)]
    assert sec_client.MIN_MELLEMRUM_SEKUNDER == pytest.approx(0.11)


def test_pause_bruger_injiceret_sleep():
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(200, b"ok"))
    sec_client.hent_raa("https://www.sec.gov/files/company_tickers.json", pause=0.5,
                        http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert clock.soevn[0] == 0.5


def test_sec_user_agent_laeses_ved_hvert_kald(monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    clock = FakeClock()
    url = "https://www.sec.gov/files/company_tickers.json"
    http = FakeHTTP(FakeResponse(200, b"a"))
    sec_client.hent_svar(url, http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert http.kald[0]["headers"]["User-Agent"] == sec_client.DEFAULT_USER_AGENT
    assert sec_client.DEFAULT_USER_AGENT == "EquityValuationEngine/1.0 (showcase; contact@example.com)"
    assert sec_client.SEC_HEADERS["User-Agent"] == sec_client.DEFAULT_USER_AGENT
    assert sec_client.HEADERS is sec_client.SEC_HEADERS

    monkeypatch.setenv("SEC_USER_AGENT", "TestAgent/2.0 (test@example.dk)")
    http2 = FakeHTTP(FakeResponse(200, b"b"))
    sec_client.hent_svar(url, http_get=http2, clock=clock, sleep=clock.sleep, brug_cache=False)
    assert http2.kald[0]["headers"]["User-Agent"] == "TestAgent/2.0 (test@example.dk)"
    assert sec_client.SEC_HEADERS["User-Agent"] == sec_client.DEFAULT_USER_AGENT


TICKERS = {
    "0": {"cik_str": 320193, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    "1": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
}


def test_get_company_cik_happy_og_ukendt_ticker():
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(200, json_data=TICKERS))
    assert sec_client.get_company_cik(" msft ", verbose=False, http_get=http,
                                      clock=clock, sleep=clock.sleep, brug_cache=False) == (
        "0000320193", "MICROSOFT CORP"
    )
    assert http.kald[0]["url"] == "https://www.sec.gov/files/company_tickers.json"

    http2 = FakeHTTP(FakeResponse(200, json_data=TICKERS))
    with pytest.raises(sec_client.SecLookupError) as exc:
        sec_client.get_company_cik("UKENDT", verbose=False, http_get=http2,
                                   clock=clock, sleep=clock.sleep, brug_cache=False)
    assert str(exc.value) == "Tickeren 'UKENDT' blev ikke fundet hos SEC."
    assert isinstance(exc.value, Exception)


def test_get_company_cik_http_fejl_giver_typed_exception():
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(403))
    with pytest.raises(sec_client.SecHTTPError) as exc:
        sec_client.get_company_cik("MSFT", verbose=False, http_get=http,
                                   clock=clock, sleep=clock.sleep, brug_cache=False)
    assert str(exc.value) == "Kunne ikke hente SEC-listen (Status: 403)"
    assert len(http.kald) == 1


def test_get_latest_filings_10k_og_10q():
    payload = _submissions([
        _rad("10-Q", "2026-03-31", "0000320193-26-000010", "q10.htm"),
        _rad("10-K", "2025-06-30", "0000320193-25-000100", "k10.htm"),
    ])
    http = FakeHTTP(FakeResponse(200, json_data=payload))
    clock = FakeClock()
    latest_10k, latest_10q = sec_client.get_latest_filings(
        "0000320193", verbose=False, http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False
    )
    assert latest_10k == {"form": "10K", "accessionNumber": "000032019325000100",
                          "primaryDocument": "k10.htm", "period": "FY2025"}
    assert latest_10q == {"form": "10Q", "accessionNumber": "000032019326000010",
                          "primaryDocument": "q10.htm", "period": "Q1_2026"}
    assert http.kald[0]["url"] == "https://data.sec.gov/submissions/CIK0000320193.json"


@pytest.mark.parametrize("form, kode", [("20-F", "20F"), ("40-F", "40F")])
def test_get_latest_filings_20f_og_40f(form, kode):
    payload = _submissions([
        _rad(form, "2025-12-31", "0009999999-26-000001", "ars.htm"),
    ])
    http = FakeHTTP(FakeResponse(200, json_data=payload))
    clock = FakeClock()
    latest_10k, latest_10q = sec_client.get_latest_filings(
        "0009999999", verbose=False, http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False
    )
    assert latest_10k == {"form": kode, "accessionNumber": "000999999926000001",
                          "primaryDocument": "ars.htm", "period": "FY2025"}
    assert latest_10q is None


def test_get_latest_filings_http_fejl_giver_typed_exception():
    clock = FakeClock()
    http = FakeHTTP(FakeResponse(404))
    with pytest.raises(sec_client.SecHTTPError) as exc:
        sec_client.get_latest_filings("0000320193", verbose=False, http_get=http,
                                      clock=clock, sleep=clock.sleep, brug_cache=False)
    assert str(exc.value) == "Fejl ved indlæsning af submissions (Status: 404)"
    assert len(http.kald) == 1


def test_get_latest_filings_ignorerer_6k_og_giver_ikke_10q():
    payload = _submissions([
        _rad("10-K", "2025-06-30", "0000320193-25-000100", "k10.htm"),
        _rad("6-K", "2026-03-31", "0000320193-26-000020", "fs_q1.htm",
             filingDate="2026-04-02", isXBRL=1),
    ])
    http = FakeHTTP(FakeResponse(200, json_data=payload))
    clock = FakeClock()
    latest_10k, latest_10q = sec_client.get_latest_filings(
        "0000320193", verbose=False, http_get=http, clock=clock, sleep=clock.sleep, brug_cache=False
    )
    assert latest_10k == {"form": "10K", "accessionNumber": "000032019325000100",
                          "primaryDocument": "k10.htm", "period": "FY2025"}
    assert latest_10q is None
    for navn in ("find_interim_6k_exhibit", "_periode_fra_6k_dato", "_periode_fra_balancen"):
        assert not hasattr(sec_client, navn), navn
