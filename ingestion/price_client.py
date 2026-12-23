"""Simpel kursklient: henter seneste lukkekurs og skriver ``kurs_<TIC>.json``.

Bruger Yahoo Finance's uofficielle chart-JSON-endpoint via ``requests`` (ingen API-nøgle
eller ekstra pakker). Kaldes kun manuelt fra CLI; aldrig i tests.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

import requests

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = "EquityValuationEngine/1.0 (personal research tool)"
KILDE_NAVN = "Yahoo Finance chart API"


class PriceError(Exception):
    """Fejl ved hentning eller tolkning af kursdata."""


def _parse_chart_json(payload: dict[str, Any], ticker: str) -> dict[str, Any]:
    """Udtrækker seneste gyldige lukkekurs og handelsdato fra Yahoo chart-JSON."""
    chart = payload.get("chart") if isinstance(payload, dict) else None
    results = chart.get("result") if isinstance(chart, dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        fejl = (chart or {}).get("error") if isinstance(chart, dict) else None
        raise PriceError(f"Intet kursresultat for '{ticker}': {fejl or 'tomt svar'}.")

    res = results[0]
    meta = res.get("meta") if isinstance(res.get("meta"), dict) else {}
    timestamps = res.get("timestamp") if isinstance(res.get("timestamp"), list) else []
    quote_list = ((res.get("indicators") or {}).get("quote") or [])
    closes = quote_list[0].get("close") if quote_list and isinstance(quote_list[0], dict) else []

    kurs = None
    dato = None
    for ts, close in zip(reversed(timestamps), reversed(closes)):
        if isinstance(close, bool) or not isinstance(close, (int, float)):
            continue
        val = float(close)
        if not math.isfinite(val) or val <= 0:
            continue
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            continue
        kurs = round(val, 4)
        dato = dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date().isoformat()
        break

    if kurs is None or dato is None:
        raise PriceError(f"Ingen gyldig lukkekurs fundet for '{ticker}'.")

    kvit: dict[str, Any] = {
        "ticker": ticker,
        "kurs": kurs,
        "dato": dato,
        "kilde": KILDE_NAVN,
        "hentet": dt.datetime.now(tz=dt.timezone.utc).isoformat(timespec="seconds"),
    }
    valuta = meta.get("currency")
    if isinstance(valuta, str) and valuta.strip():
        kvit["valuta"] = valuta.strip().upper()
    return kvit


def hent_seneste_kurs(
    ticker: str,
    *,
    timeout: float = 10.0,
    session: Any = None,
) -> dict[str, Any]:
    """Henter seneste lukkekurs for ``ticker`` og returnerer et kurskvitterings-dict."""
    ren = str(ticker or "").strip().upper()
    if not ren:
        raise PriceError("Ticker må ikke være tom.")
    klient = session or requests
    url = CHART_URL.format(symbol=ren)
    try:
        svar = klient.get(
            url,
            params={"range": "5d", "interval": "1d"},
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise PriceError(f"Kunne ikke kontakte kurskilde for '{ren}': {exc}") from exc

    if svar.status_code != 200:
        raise PriceError(f"Uventet HTTP-status {svar.status_code} for '{ren}'.")

    try:
        payload = svar.json()
    except ValueError as exc:
        raise PriceError(f"Ugyldigt JSON-svar for '{ren}'.") from exc

    return _parse_chart_json(payload, ren)


def skriv_kurs_kvittering(
    ticker: str,
    mappe: str | Path,
    *,
    timeout: float = 10.0,
    session: Any = None,
) -> Path:
    """Henter seneste kurs og skriver ``kurs_<TIC>.json`` i ``mappe``."""
    kvit = hent_seneste_kurs(ticker, timeout=timeout, session=session)
    maal_mappe = Path(mappe)
    maal_mappe.mkdir(parents=True, exist_ok=True)
    sti = maal_mappe / f"kurs_{kvit['ticker']}.json"
    sti.write_text(json.dumps(kvit, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return sti


def main(argv: list[str] | None = None) -> int:
    """CLI: hent seneste kurs som JSON eller skriv ``kurs_<TIC>.json``."""
    parser = argparse.ArgumentParser(description="Hent seneste lukkekurs til kurs_<TIC>.json.")
    parser.add_argument("ticker", help="Aktieticker, fx MSFT eller NVDA")
    parser.add_argument("--mappe", default=None, help="Mappe hvor kurs_<TIC>.json gemmes")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP-timeout i sekunder")
    args = parser.parse_args(argv)

    try:
        if args.mappe:
            sti = skriv_kurs_kvittering(args.ticker, args.mappe, timeout=args.timeout)
            print(f"Skrev kurskvittering: {sti}")
        else:
            print(json.dumps(hent_seneste_kurs(args.ticker, timeout=args.timeout), indent=2, ensure_ascii=False))
    except PriceError as exc:
        print(f"Fejl: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
