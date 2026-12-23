"""SEC EDGAR-klient: CIK-opslag, submissions og download.
Bruger en neutral User-Agent (kan overskrives via ``SEC_USER_AGENT``).
Returnerer CIK, filing-metadata og rå svardata fra SEC (10-K/20-F/40-F og 10-Q; 6-K ignoreres)."""
from __future__ import annotations

import email.utils
import json
import math
import os
import time
from datetime import timezone

from . import sec_cache

SEC_PAUSE = 0.5
DEFAULT_USER_AGENT = "EquityValuationEngine/1.0 (showcase; contact@example.com)"
SEC_HEADERS = {"User-Agent": DEFAULT_USER_AGENT}
HEADERS = SEC_HEADERS

TIMEOUT_SEKUNDER = 20.0
MAKS_FORSOEG = 3
RETRY_BACKOFF_SEKUNDER = 0.5
RETRY_AFTER_LOFT_SEKUNDER = 30.0
MIN_MELLEMRUM_SEKUNDER = 0.11

_sidste_kald_tid = None


class SecError(Exception):
    """Grundfejl for SEC-klienten."""


class SecNetworkError(SecError):
    """Netværksfejl efter udtømte forsøg."""


class SecHTTPError(SecError):
    """Uventet HTTP-status fra SEC."""


class SecLookupError(SecError):
    """Opslag fandt ikke det ønskede element."""


class _CacheSvar:
    """Response-agtigt objekt for et cache-hit uden netværkskald."""

    def __init__(self, url, content, headers):
        self.url = url
        self.status_code = 200
        self.content = bytes(content)
        self.headers = dict(headers or {})
        self.encoding = "utf-8"

    @property
    def text(self):
        return self.content.decode(self.encoding, errors="replace")

    def json(self):
        return json.loads(self.text)


def user_agent():
    """Returnerer aktuelt User-Agent (miljøvariablen læses ved hvert kald)."""
    return os.environ.get("SEC_USER_AGENT") or DEFAULT_USER_AGENT


def _kald_headers():
    headers = dict(SEC_HEADERS)
    headers["User-Agent"] = user_agent()
    return headers


def _standard_http_get(url, headers, timeout):
    import requests

    return requests.get(url, headers=headers, timeout=timeout)


def _header_vaerdi(headers, navn):
    if not headers:
        return None
    try:
        for k, v in headers.items():
            if str(k).lower() == navn.lower():
                return v
    except Exception:
        return None
    return None


def _retry_after_sekunder(headers, clock):
    raa = _header_vaerdi(headers, "Retry-After")
    if raa is None:
        return None
    try:
        sek = float(str(raa).strip())
    except (TypeError, ValueError):
        try:
            dt = email.utils.parsedate_to_datetime(str(raa))
        except (TypeError, ValueError):
            return None
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        sek = dt.timestamp() - clock()
    if not math.isfinite(sek):
        return None
    if sek < 0:
        return 0.0
    return min(sek, RETRY_AFTER_LOFT_SEKUNDER)


def _throttle(clock, sleep):
    global _sidste_kald_tid
    nu = clock()
    if _sidste_kald_tid is not None:
        siden = nu - _sidste_kald_tid
        if 0 <= siden < MIN_MELLEMRUM_SEKUNDER:
            sleep(MIN_MELLEMRUM_SEKUNDER - siden)
            nu = clock()
    _sidste_kald_tid = nu


def nulstil_throttle():
    """Nulstiller rate-limit-tilstanden (til tests og gentagne kørsler)."""
    global _sidste_kald_tid
    _sidste_kald_tid = None


def hent_svar(url, pause=0.0, *, http_get=None, sleep=None, clock=None,
              brug_cache=True, cache_mappe=None):
    """Returnerer SEC-svaret med neutral User-Agent, cache og retry/backoff.

    ``http_get``, ``sleep`` og ``clock`` kan injiceres i tests. Cache-hit giver
    et response-agtigt objekt; fejl caches aldrig.
    """
    clock = time.time if clock is None else clock
    sleep = time.sleep if sleep is None else sleep
    http_get = _standard_http_get if http_get is None else http_get
    if brug_cache:
        hit = sec_cache.laes_cache(url, nu=clock(), mappe=cache_mappe)
        if hit is not None:
            indhold, meta = hit
            return _CacheSvar(url, indhold, meta.get("headers"))
    if pause:
        sleep(pause)
    headers = _kald_headers()
    sidste_svar = None
    sidste_fejl = None
    for forsoeg in range(MAKS_FORSOEG):
        _throttle(clock, sleep)
        try:
            svar = http_get(url, headers=headers, timeout=TIMEOUT_SEKUNDER)
        except Exception as exc:
            sidste_fejl = exc
            sidste_svar = None
            if forsoeg + 1 < MAKS_FORSOEG:
                sleep(RETRY_BACKOFF_SEKUNDER * (2 ** forsoeg))
                continue
            break
        sidste_svar = svar
        status = getattr(svar, "status_code", None)
        if status == 200:
            if brug_cache:
                sec_cache.skriv_cache(
                    url, svar.content, headers=getattr(svar, "headers", None),
                    nu=clock(), mappe=cache_mappe, status=200,
                )
            return svar
        if status == 429 or (isinstance(status, int) and 500 <= status < 600):
            if forsoeg + 1 < MAKS_FORSOEG:
                vent = _retry_after_sekunder(getattr(svar, "headers", None), clock)
                if vent is None:
                    vent = RETRY_BACKOFF_SEKUNDER * (2 ** forsoeg)
                if vent > 0:
                    sleep(vent)
                continue
            return svar
        return svar
    if sidste_svar is not None:
        return sidste_svar
    raise SecNetworkError(f"Netværksfejl ved hentning af {url}: {sidste_fejl}") from sidste_fejl


def hent_raa(url, pause=0.0, **kwargs):
    """Returnerer (statuskode, bytes|None) for et download fra SEC EDGAR."""
    res = hent_svar(url, pause=pause, **kwargs)
    return res.status_code, (res.content if res.status_code == 200 else None)


def filings_url(cik, filing):
    """Bygger arkiv-URL'en for en filing på SEC EDGAR."""
    return (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{filing['accessionNumber']}/{filing['primaryDocument']}")


def get_company_cik(ticker, verbose=True, **hent_kwargs):
    """Slår ticker op hos SEC og returnerer (10-cifret CIK, selskabsnavn); hæver SecError ved fejl."""
    if verbose:
        print(f"Finder CIK for '{ticker}' hos SEC EDGAR...")
    url = "https://www.sec.gov/files/company_tickers.json"
    res = hent_svar(url, **hent_kwargs)
    if res.status_code != 200:
        raise SecHTTPError(f"Kunne ikke hente SEC-listen (Status: {res.status_code})")

    data = res.json()
    ticker_upper = ticker.upper().strip()
    for item in data.values():
        if item["ticker"] == ticker_upper:
            cik = str(item["cik_str"]).zfill(10)
            if verbose:
                print(f"-> Fandt {item['title']} (CIK: {cik})")
            return cik, item["title"]

    raise SecLookupError(f"Tickeren '{ticker}' blev ikke fundet hos SEC.")


def get_latest_filings(cik, verbose=True, **hent_kwargs):
    """Returnerer (seneste årsrapport, seneste delårsrapport) som dicts eller None; hæver ved HTTP-fejl."""
    if verbose:
        print(f"Henter submissions for CIK {cik}...")
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    res = hent_svar(url, **hent_kwargs)
    if res.status_code != 200:
        raise SecHTTPError(f"Fejl ved indlæsning af submissions (Status: {res.status_code})")

    filings = res.json()["filings"]["recent"]
    latest_10k = None
    latest_10q = None

    for idx, form in enumerate(filings["form"]):
        if form in ("10-K", "20-F", "40-F") and not latest_10k:
            form_code = form.replace("-", "")
            yr_str = filings['reportDate'][idx][:4] if filings['reportDate'][idx] else ""
            latest_10k = {
                "form": form_code,
                "accessionNumber": filings["accessionNumber"][idx].replace("-", ""),
                "primaryDocument": filings["primaryDocument"][idx],
                "period": f"FY{yr_str}"
            }
        elif form == "10-Q" and not latest_10q:
            m = int(filings["reportDate"][idx].split("-")[1])
            q = f"Q{((m - 1) // 3) + 1}_{filings['reportDate'][idx][:4]}"
            latest_10q = {
                "form": "10Q",
                "accessionNumber": filings["accessionNumber"][idx].replace("-", ""),
                "primaryDocument": filings["primaryDocument"][idx],
                "period": q
            }
        if latest_10k and latest_10q:
            break

    return latest_10k, latest_10q

