"""Enkel stdlib read-through cache til SEC-GET-svar.

Nøglen er sha256(url). Placering styres af miljøvariablen ``EVE_SEC_CACHE_DIR``
(ellers ``.cache/sec`` under arbejdsmappen). Kun GET-svar med status 200 gemmes;
mutable JSON-endpoints har en kort TTL, arkivfiler på ``/Archives/edgar/data/``
har ingen udløb. Indhold og metadata ligger i to filer og skrives atomisk.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import time

MUTABLE_TTL_SEKUNDER = 24 * 60 * 60
ARKIV_TTL_SEKUNDER = None
SIKRE_HEADERS = ("content-type", "etag", "last-modified")


def cache_mappe(mappe=None) -> str:
    """Returnerer cache-mappen fra argument, ``EVE_SEC_CACHE_DIR`` eller cwd."""
    if mappe is not None:
        return os.fspath(mappe)
    fra_miljoe = os.environ.get("EVE_SEC_CACHE_DIR")
    if fra_miljoe:
        return fra_miljoe
    return os.path.join(os.getcwd(), ".cache", "sec")


def cache_noegle(url: str) -> str:
    """Returnerer cache-nøglen (sha256-hex) for en URL."""
    return hashlib.sha256(str(url).encode("utf-8")).hexdigest()


def ttl_for_url(url: str):
    """Returnerer TTL i sekunder for URL'en, eller None for arkivfiler uden udløb."""
    lav = str(url).lower()
    if "/archives/edgar/data/" in lav:
        return ARKIV_TTL_SEKUNDER
    return MUTABLE_TTL_SEKUNDER


def _sikre_headers(headers) -> dict:
    """Udtrækker kun de sikre header-felter med små bogstaver."""
    if not headers:
        return {}
    ud = {}
    try:
        elementer = headers.items()
    except AttributeError:
        return {}
    for navn, vaerdi in elementer:
        lav = str(navn).lower()
        if lav in SIKRE_HEADERS and isinstance(vaerdi, str):
            ud[lav] = vaerdi
    return ud


def _atomisk_skriv(sti: str, data: bytes) -> None:
    """Skriver data til en temp-fil i samme mappe og erstatter atomisk."""
    mappe = os.path.dirname(sti) or "."
    fd, tmp_sti = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=mappe)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_sti, sti)
    except BaseException:
        try:
            os.unlink(tmp_sti)
        except OSError:
            pass
        raise


def skriv_cache(url, content, headers=None, *, nu=None, mappe=None, status=200) -> bool:
    """Gemmer et 200-svar med rå bytes og sikker metadata; returnerer True ved skrivning.

    Andre statusser end 200 gemmes aldrig. Fejl ved skrivning efterlader ingen temp-filer.
    """
    if status != 200:
        return False
    data = bytes(content)
    if nu is not None and not math.isfinite(float(nu)):
        return False
    nu_vaerdi = time.time() if nu is None else float(nu)
    mappe_sti = cache_mappe(mappe)
    noegle = cache_noegle(url)
    meta = {
        "url": str(url),
        "fetched_at": nu_vaerdi,
        "status": 200,
        "content_sha256": hashlib.sha256(data).hexdigest(),
        "headers": _sikre_headers(headers),
    }
    meta_data = json.dumps(meta, sort_keys=True, ensure_ascii=False).encode("utf-8")
    try:
        os.makedirs(mappe_sti, exist_ok=True)
        _atomisk_skriv(os.path.join(mappe_sti, f"{noegle}.bin"), data)
        _atomisk_skriv(os.path.join(mappe_sti, f"{noegle}.json"), meta_data)
    except OSError:
        return False
    return True


def laes_cache(url, *, nu=None, mappe=None):
    """Returnerer ``(content, metadata)`` ved gyldigt hit, ellers None.

    Url, status, sha256 og sikre headers kontrolleres; korrupt eller afvigende
    cache behandles som miss. Mutable JSON-endpoints udløber efter TTL.
    """
    mappe_sti = cache_mappe(mappe)
    noegle = cache_noegle(url)
    meta_sti = os.path.join(mappe_sti, f"{noegle}.json")
    bin_sti = os.path.join(mappe_sti, f"{noegle}.bin")
    try:
        with open(meta_sti, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
        with open(bin_sti, "rb") as fh:
            indhold = fh.read()
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    if meta.get("url") != str(url) or meta.get("status") != 200:
        return None
    fetched_at = meta.get("fetched_at")
    if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
        return None
    if not math.isfinite(float(fetched_at)):
        return None
    sha = meta.get("content_sha256")
    if not isinstance(sha, str) or hashlib.sha256(indhold).hexdigest() != sha:
        return None
    raa_headers = meta.get("headers", {})
    if not isinstance(raa_headers, dict):
        return None
    rene_headers = {}
    for navn, vaerdi in raa_headers.items():
        lav = str(navn).lower()
        if lav not in SIKRE_HEADERS or not isinstance(vaerdi, str):
            return None
        rene_headers[lav] = vaerdi
    nu_vaerdi = time.time() if nu is None else float(nu)
    if not math.isfinite(nu_vaerdi):
        return None
    ttl = ttl_for_url(url)
    if ttl is not None and (nu_vaerdi - float(fetched_at)) > ttl:
        return None
    ren_meta = dict(meta)
    ren_meta["headers"] = rene_headers
    return indhold, ren_meta
