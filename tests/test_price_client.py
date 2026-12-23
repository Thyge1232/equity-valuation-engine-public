from __future__ import annotations

import datetime as dt
import json

import pytest

from audit.evidence import kurs_bevis
from ingestion.price_client import KILDE_NAVN, PriceError, hent_seneste_kurs, skriv_kurs_kvittering


class _FakeResponse:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _FakeSession:
    def __init__(self, response: _FakeResponse):
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def _gyldigt_payload(kurs_liste, ts_liste, currency="USD"):
    return {
        "chart": {
            "result": [{
                "meta": {"currency": currency},
                "timestamp": ts_liste,
                "indicators": {"quote": [{"close": kurs_liste}]},
            }],
            "error": None,
        }
    }


def _ts(iso_dato: str) -> int:
    return int(dt.datetime.fromisoformat(f"{iso_dato}T21:00:00+00:00").timestamp())


def test_hent_seneste_kurs_parser_nyeste_gyldige_lukkekurs():
    payload = _gyldigt_payload([410.0, 422.29, None], [_ts("2026-12-21"), _ts("2026-12-22"), _ts("2026-12-23")])
    session = _FakeSession(_FakeResponse(200, payload))

    kvit = hent_seneste_kurs("msft", session=session)

    assert kvit["ticker"] == "MSFT"
    assert kvit["kurs"] == 422.29
    assert kvit["dato"] == "2026-12-22"
    assert kvit["kilde"] == KILDE_NAVN
    assert kvit["valuta"] == "USD"
    assert "hentet" in kvit


def test_skriv_kurs_kvittering_godkendes_af_evidence_kurs_bevis(tmp_path):
    payload = _gyldigt_payload([422.29], [_ts("2026-12-22")])
    session = _FakeSession(_FakeResponse(200, payload))

    sti = skriv_kurs_kvittering("MSFT", tmp_path, session=session)

    assert sti.name == "kurs_MSFT.json"
    data = json.loads(sti.read_text(encoding="utf-8"))
    assert data["kurs"] == 422.29

    model = {"ticker": "MSFT", "spot_price": 422.29, "spot_price_date": "2026-12-22"}
    bevis = kurs_bevis(model, str(tmp_path))
    assert bevis["status"] == "bekraeftet"
    assert bevis["kilde"] is True
    assert bevis["dato"] is True
    assert bevis["tolerance"] is True


@pytest.mark.parametrize("ticker", ["", "   "])
def test_tom_ticker_fejler(ticker):
    with pytest.raises(PriceError):
        hent_seneste_kurs(ticker)


def test_http_fejl_rejser_price_error():
    session = _FakeSession(_FakeResponse(429, {}))
    with pytest.raises(PriceError, match="429"):
        hent_seneste_kurs("MSFT", session=session)


def test_ugyldig_json_og_tomt_svar_fejler():
    with pytest.raises(PriceError, match="JSON"):
        hent_seneste_kurs("MSFT", session=_FakeSession(_FakeResponse(200, ValueError("bad json"))))
    with pytest.raises(PriceError, match="Intet kursresultat"):
        hent_seneste_kurs("MSFT", session=_FakeSession(_FakeResponse(200, {"chart": {"result": []}})))
    with pytest.raises(PriceError, match="lukkekurs"):
        hent_seneste_kurs("MSFT", session=_FakeSession(_FakeResponse(200, _gyldigt_payload([None, -1.0], [1, 2]))))
