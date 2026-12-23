from __future__ import annotations

import hashlib
import json

import pytest

from ingestion import sec_cache


@pytest.fixture
def cache_mappe(tmp_path, monkeypatch):
    """Omdirigerer cachen til tmp_path via miljøvariablen."""
    mappe = tmp_path / "sec_cache"
    monkeypatch.setenv("EVE_SEC_CACHE_DIR", str(mappe))
    return mappe


def test_hit_og_miss_med_sikre_headers(cache_mappe):
    url = "https://www.sec.gov/files/company_tickers.json"
    indhold = b'{"0": {"ticker": "MSFT", "cik_str": 320193}}'
    headers = {
        "Content-Type": "application/json",
        "ETag": '"etag-1"',
        "Last-Modified": "Mon, 01 Jan 2026 00:00:00 GMT",
        "User-Agent": "HemmeligAgent/1.0",
        "Set-Cookie": "session=xyz",
    }
    assert sec_cache.laes_cache(url, nu=1000.0) is None
    assert sec_cache.skriv_cache(url, indhold, headers=headers, nu=1000.0) is True

    hit = sec_cache.laes_cache(url, nu=1000.0)
    assert hit is not None
    indhold_fra_cache, meta = hit
    assert indhold_fra_cache == indhold
    assert meta["url"] == url
    assert meta["status"] == 200
    assert meta["fetched_at"] == 1000.0
    assert meta["content_sha256"] == hashlib.sha256(indhold).hexdigest()
    assert meta["headers"] == {
        "content-type": "application/json",
        "etag": '"etag-1"',
        "last-modified": "Mon, 01 Jan 2026 00:00:00 GMT",
    }

    noegle = hashlib.sha256(url.encode("utf-8")).hexdigest()
    assert (cache_mappe / f"{noegle}.bin").read_bytes() == indhold
    meta_tekst = (cache_mappe / f"{noegle}.json").read_text(encoding="utf-8")
    assert "HemmeligAgent" not in meta_tekst
    assert "User-Agent" not in meta_tekst
    assert "Set-Cookie" not in meta_tekst
    assert "session=xyz" not in meta_tekst


def test_ttl_for_mutable_json_og_arkiv_med_fake_clock(cache_mappe):
    json_url = "https://data.sec.gov/submissions/CIK0000320193.json"
    arkiv_url = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000010/aapl.htm"
    assert sec_cache.ttl_for_url(json_url) == sec_cache.MUTABLE_TTL_SEKUNDER
    assert sec_cache.ttl_for_url(arkiv_url) is None

    sec_cache.skriv_cache(json_url, b"{}", nu=1000.0)
    assert sec_cache.laes_cache(json_url, nu=1000.0 + sec_cache.MUTABLE_TTL_SEKUNDER) is not None
    assert sec_cache.laes_cache(json_url, nu=1000.0 + sec_cache.MUTABLE_TTL_SEKUNDER + 0.001) is None

    sec_cache.skriv_cache(arkiv_url, b"<html></html>", nu=1000.0)
    assert sec_cache.laes_cache(arkiv_url, nu=1000.0 + 100 * 365 * 86400) is not None


@pytest.mark.parametrize("url", [
    "https://www.sec.gov/files/company_tickers.json",
    "https://data.sec.gov/submissions/CIK0000320193.json",
    "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
    "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Revenues.json",
])
def test_mutable_endpoints_har_ttl(url):
    assert sec_cache.ttl_for_url(url) == sec_cache.MUTABLE_TTL_SEKUNDER


def test_korrupt_eller_afvigende_cache_giver_miss(cache_mappe):
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"oprindeligt", headers={"Content-Type": "application/json"}, nu=1000.0)
    noegle = sec_cache.cache_noegle(url)
    bin_sti = cache_mappe / f"{noegle}.bin"
    meta_sti = cache_mappe / f"{noegle}.json"

    # Ændrede bytes uden matchende sha256.
    bin_sti.write_bytes(b"manipuleret")
    assert sec_cache.laes_cache(url, nu=1000.0) is None

    # Gendan indhold, men ødelæg metadata-JSON.
    assert sec_cache.skriv_cache(url, b"oprindeligt", nu=1000.0)
    meta_sti.write_text("{ikke json", encoding="utf-8")
    assert sec_cache.laes_cache(url, nu=1000.0) is None

    # Forældet/afvigende url.
    assert sec_cache.skriv_cache(url, b"oprindeligt", nu=1000.0)
    meta = json.loads(meta_sti.read_text(encoding="utf-8"))
    meta["url"] = "https://www.sec.gov/andet.json"
    meta_sti.write_text(json.dumps(meta), encoding="utf-8")
    assert sec_cache.laes_cache(url, nu=1000.0) is None

    # Usikker header i metadata afvises også ved læsning.
    assert sec_cache.skriv_cache(url, b"oprindeligt", nu=1000.0)
    meta = json.loads(meta_sti.read_text(encoding="utf-8"))
    meta["headers"]["user-agent"] = "Hemmelig/1.0"
    meta_sti.write_text(json.dumps(meta), encoding="utf-8")
    assert sec_cache.laes_cache(url, nu=1000.0) is None


@pytest.mark.parametrize("ugyldig", [float("nan"), float("inf"), float("-inf")])
def test_ikke_endelig_fetched_at_giver_miss(cache_mappe, ugyldig):
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"indhold", nu=1000.0) is True
    meta_sti = cache_mappe / f"{sec_cache.cache_noegle(url)}.json"
    meta = json.loads(meta_sti.read_text(encoding="utf-8"))
    meta["fetched_at"] = ugyldig
    meta_sti.write_text(json.dumps(meta), encoding="utf-8")
    assert sec_cache.laes_cache(url, nu=1000.0 + 10 * sec_cache.MUTABLE_TTL_SEKUNDER) is None


def test_ikke_endelig_nu_afvises(cache_mappe):
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"indhold", nu=float("nan")) is False
    assert sec_cache.laes_cache(url, nu=float("nan")) is None


@pytest.mark.parametrize("status", [204, 301, 400, 403, 404, 429, 500, 503])
def test_kun_get_200_skrives_til_cache(cache_mappe, status):
    url = f"https://data.sec.gov/submissions/CIK0000320193.json?status={status}"
    assert sec_cache.skriv_cache(url, b"fejl", nu=1000.0, status=status) is False
    assert sec_cache.laes_cache(url, nu=1000.0) is None
    if cache_mappe.exists():
        assert list(cache_mappe.iterdir()) == []


def test_standard_cache_mappe_er_dot_cache_sec_under_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("EVE_SEC_CACHE_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"{}", nu=1000.0) is True
    assert (tmp_path / ".cache" / "sec" / f"{sec_cache.cache_noegle(url)}.bin").exists()
    assert sec_cache.laes_cache(url, nu=1000.0)[0] == b"{}"


def test_atomisk_skrivning_efterlader_ingen_tempfiler(cache_mappe):
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"forste", nu=1000.0) is True
    assert sec_cache.skriv_cache(url, b"andet", nu=1001.0) is True
    filer = sorted(p.name for p in cache_mappe.iterdir())
    assert filer == sorted([f"{sec_cache.cache_noegle(url)}.bin", f"{sec_cache.cache_noegle(url)}.json"])
    assert sec_cache.laes_cache(url, nu=1002.0)[0] == b"andet"


def test_atomisk_skrivning_bevarer_gammel_cache_ved_os_replace_fejl(cache_mappe, monkeypatch):
    url = "https://www.sec.gov/files/company_tickers.json"
    assert sec_cache.skriv_cache(url, b"gammel", nu=1000.0) is True

    def _fejl(*args, **kwargs):
        raise OSError("kan ikke erstatte")

    monkeypatch.setattr(sec_cache.os, "replace", _fejl)
    assert sec_cache.skriv_cache(url, b"ny", nu=1001.0) is False
    assert sec_cache.laes_cache(url, nu=1002.0)[0] == b"gammel"
    assert not [p for p in cache_mappe.iterdir() if p.name.endswith(".tmp")]
