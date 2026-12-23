from __future__ import annotations

import pytest


@pytest.fixture
def metrics():
    return {
        "market": {"spot_price": 70.0},
        "vaerdi_central": 100.0,
        "vaerdi_forsigtig": 90.0,
        "vaerdi_optimistisk": 110.0,
        "required_mos_applied": 0.2,
        "risk": {"total": 2.0},
        "buy_limit": 70.0,
    }


@pytest.fixture
def kildedaekning():
    return {"andel_bevist": 0.95, "kritiske_ubeviste": []}


def test_buy_naar_alle_betingelser_er_opfyldt(decision_fn, metrics, kildedaekning):
    svar = decision_fn(dict(metrics), {"max_rating": "BUY", "errors": []}, "I", kildedaekning)
    assert svar["beslutning"] == "BUY"
    assert svar["grund"] == "alle_betingelser_opfyldt"
    assert svar["kildekrav"]["daekket"] is True


def test_manglende_kvittering_blokerer_koeb_til_hold(decision_fn, metrics):
    svar = decision_fn(dict(metrics), {"max_rating": "BUY", "errors": []}, "I", None)
    assert svar["beslutning"] == "HOLD"
    assert svar["grund"] == "ikke_dokumenteret"


def test_for_lav_andel_bevist_blokerer_koeb(decision_fn, metrics):
    svar = decision_fn(dict(metrics), {"max_rating": "BUY", "errors": []}, "I",
                       {"andel_bevist": 0.80, "kritiske_ubeviste": []})
    assert svar["beslutning"] == "HOLD"
    assert svar["grund"] == "ikke_dokumenteret"


def test_kritiske_ubeviste_blokerer_koeb(decision_fn, metrics):
    svar = decision_fn(dict(metrics), {"max_rating": "BUY", "errors": []}, "I",
                       {"andel_bevist": 0.95, "kritiske_ubeviste": ["fy.revenue"]})
    assert svar["beslutning"] == "HOLD"
    assert svar["grund"] == "ikke_dokumenteret"


def test_rating_loft_under_buy_binder_koeb(decision_fn, metrics, kildedaekning):
    svar = decision_fn(dict(metrics), {"max_rating": "HOLD", "errors": []}, "I", kildedaekning)
    assert svar["beslutning"] == "HOLD"
    assert svar["grund"] == "rating_loft"
    assert svar["loft"] == "HOLD"


def test_spaerret_gate_giver_blocked(decision_fn, metrics, kildedaekning):
    svar = decision_fn(dict(metrics), {"max_rating": "BUY", "errors": ["kildeproblem"]}, "I", kildedaekning)
    assert svar["beslutning"] == "BLOCKED"
    assert svar["grund"] == "porten_spaerret"


def test_sejl_over_hoeeste_metode_og_mosgraense(decision_fn, metrics, kildedaekning):
    m = dict(metrics)
    m["market"] = {"spot_price": 130.0}
    svar = decision_fn(m, {"max_rating": "BUY", "errors": []}, "I", kildedaekning)
    assert svar["beslutning"] == "SELL"
    assert svar["grund"] == "oekonomisk_salg_mosgraense"


def test_uden_for_koebszonen_giver_hold(decision_fn, metrics, kildedaekning):
    m = dict(metrics)
    m["market"] = {"spot_price": 85.0}
    svar = decision_fn(m, {"max_rating": "BUY", "errors": []}, "I", kildedaekning)
    assert svar["beslutning"] == "HOLD"
    assert svar["grund"] == "kurs_over_koebsgraelse"
