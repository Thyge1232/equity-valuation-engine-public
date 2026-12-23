from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from engine import config


DATA_DIR = Path(config.__file__).resolve().parent / "data"

KONSTANTER = (
    "BENCHMARK_RF_METADATA",
    "STATUTORY_TAX_METADATA",
    "BETA_BRANCHE_METADATA",
    "BETA_BRANCHE_METADATA_REGION",
    "SOFTWARE_BRANCHER",
    "BRB_REKKE_NI",
    "BRB_NETTO_FULD",
    "BRB_NETTO_DECIL",
    "BRB_KLASSER",
    "BRB_REKKE_SALG",
    "BRB_SALG_FULD",
    "BRB_SALG_DECIL",
    "DEFLATOR_2015",
    "KONSENSUS_EPS_5Y",
    "VALUTA_USD_METADATA",
)


@pytest.fixture
def data_kopi(tmp_path):
    mappe = tmp_path / "data"
    shutil.copytree(DATA_DIR, mappe)
    return mappe


def _rediger(mappe: Path, fil: str, fn):
    sti = mappe / fil
    data = json.loads(sti.read_text(encoding="utf-8"))
    fn(data)
    sti.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


@pytest.mark.parametrize("navn", KONSTANTER)
def test_indlaes_data_giver_samme_vaerdi_som_modulkonstant(data_kopi, navn):
    data = config.indlaes_data(str(data_kopi))
    assert data[navn] == getattr(config, navn)
    assert type(data[navn]) is type(getattr(config, navn))


def test_indlaes_data_udelader_metadata_noegler(data_kopi):
    data = config.indlaes_data(str(data_kopi))
    assert not any(noegle.startswith("_") for noegle in data)
    assert config.indlaes_data()["VALUTA_USD_METADATA"] == config.VALUTA_USD_METADATA


def test_software_brancher_er_frozenset_af_tekster():
    assert isinstance(config.SOFTWARE_BRANCHER, frozenset)
    assert config.SOFTWARE_BRANCHER
    assert all(isinstance(navn, str) for navn in config.SOFTWARE_BRANCHER)


def test_brb_konstanter_har_forventede_typer_og_raekker():
    for navn in ("BRB_REKKE_NI", "BRB_REKKE_SALG"):
        vaerdi = getattr(config, navn)
        assert isinstance(vaerdi, tuple), navn
        assert all(isinstance(x, str) for x in vaerdi), navn
    klasser = config.BRB_KLASSER
    assert isinstance(klasser, tuple) and klasser
    assert all(isinstance(raekke, tuple) for raekke in klasser)
    for navn in ("BRB_NETTO_FULD", "BRB_SALG_FULD"):
        vaerdi = getattr(config, navn)
        assert isinstance(vaerdi, list) and vaerdi, navn
        assert all(isinstance(raekke, tuple) for raekke in vaerdi), navn
    for navn in ("BRB_NETTO_DECIL", "BRB_SALG_DECIL"):
        vaerdi = getattr(config, navn)
        assert isinstance(vaerdi, dict) and vaerdi, navn
        assert all(isinstance(noegle, str) for noegle in vaerdi), navn
        assert all(isinstance(rows, list) and all(isinstance(r, tuple) for r in rows)
                   for rows in vaerdi.values()), navn


def test_valuta_metadata_oploser_alias_til_maalnoeglens_vaerdi(data_kopi):
    raw = json.loads((data_kopi / "makro.json").read_text(encoding="utf-8"))["VALUTA_USD_METADATA"]
    assert raw["NTD"] == {"alias": "TWD"}
    oploest = config.indlaes_data(str(data_kopi))["VALUTA_USD_METADATA"]
    assert oploest["NTD"] == oploest["TWD"]
    assert oploest["NTD"] == raw["TWD"]
    assert "alias" not in oploest["NTD"]


def test_manglende_datamappe_giver_valueerror(tmp_path):
    sti = tmp_path / "findes_ikke"
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(sti))
    assert str(sti) in str(fejl.value)


def test_manglende_datafil_giver_valueerror(data_kopi):
    (data_kopi / "beta.json").unlink()
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    assert "beta.json" in str(fejl.value)


def test_laes_manglende_fil_giver_valueerror(data_kopi):
    with pytest.raises(ValueError) as fejl:
        config.laes("mangler.json", mappe=str(data_kopi))
    assert "mangler.json" in str(fejl.value)


def test_ugyldig_json_giver_valueerror(data_kopi):
    (data_kopi / "basisrater.json").write_text("{ ikke gyldig json", encoding="utf-8")
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert "basisrater.json" in besked
    assert "JSON" in besked


def test_json_rod_der_ikke_er_objekt_giver_valueerror(data_kopi):
    (data_kopi / "konsensus.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert "konsensus.json" in besked
    assert "objekt" in besked


def test_manglende_paakraevet_noegle_giver_valueerror(data_kopi):
    _rediger(data_kopi, "konsensus.json", lambda d: d.pop("KONSENSUS_EPS_5Y"))
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert "konsensus.json" in besked
    assert "KONSENSUS_EPS_5Y" in besked


@pytest.mark.parametrize(
    ("fil", "noegle", "vaerdi"),
    [
        ("beta.json", "SOFTWARE_BRANCHER", "ikke en liste"),
        ("beta.json", "SOFTWARE_BRANCHER", ["Software", 123]),
        ("basisrater.json", "BRB_KLASSER", {"ikke": "lister"}),
        ("basisrater.json", "BRB_KLASSER", ["ikke en række"]),
        ("basisrater.json", "BRB_KLASSER", [["Software"], "ikke en række"]),
        ("basisrater.json", "BRB_REKKE_NI", {"ikke": "en liste"}),
        ("basisrater.json", "BRB_REKKE_SALG", "ikke en liste"),
        ("basisrater.json", "BRB_NETTO_FULD", "ikke en liste"),
        ("basisrater.json", "BRB_NETTO_FULD", ["ikke en række"]),
        ("basisrater.json", "BRB_SALG_FULD", "ikke en liste"),
        ("basisrater.json", "BRB_SALG_FULD", ["ikke en række"]),
        ("basisrater.json", "BRB_NETTO_DECIL", ["ikke", "et", "objekt"]),
        ("basisrater.json", "BRB_NETTO_DECIL", {"$0-325 Mn": "ikke en liste"}),
        ("basisrater.json", "BRB_NETTO_DECIL", {"$0-325 Mn": ["ikke en række"]}),
        ("basisrater.json", "BRB_SALG_DECIL", {"$0-325 Mn": "ikke en liste"}),
    ],
)
def test_forkert_type_for_typet_noegle_giver_valueerror(data_kopi, fil, noegle, vaerdi):
    _rediger(data_kopi, fil, lambda d: d.__setitem__(noegle, vaerdi))
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert fil in besked
    assert noegle in besked
    assert "forventede" in besked


def test_ugyldigt_alias_i_valuta_metadata_giver_valueerror(data_kopi):
    def _saet_alias(d):
        d["VALUTA_USD_METADATA"]["NTD"]["alias"] = "FINDESIKKE"

    _rediger(data_kopi, "makro.json", _saet_alias)
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert "makro.json" in besked
    assert "VALUTA_USD_METADATA" in besked
    assert "NTD" in besked
    assert "FINDESIKKE" in besked


@pytest.mark.parametrize(
    ("noegle", "vaerdi", "forventet"),
    [
        ("VALUTA_USD_METADATA", [], "objekt"),
        ("NTD", {"alias": 123}, "ugyldigt alias"),
        ("NTD", {"alias": ["TWD"]}, "ugyldigt alias"),
    ],
)
def test_ugyldig_valuta_metadata_giver_valueerror(data_kopi, noegle, vaerdi, forventet):
    def _saet(d):
        if noegle == "VALUTA_USD_METADATA":
            d["VALUTA_USD_METADATA"] = vaerdi
        else:
            d["VALUTA_USD_METADATA"][noegle] = vaerdi

    _rediger(data_kopi, "makro.json", _saet)
    with pytest.raises(ValueError) as fejl:
        config.indlaes_data(str(data_kopi))
    besked = str(fejl.value)
    assert "makro.json" in besked
    assert "VALUTA_USD_METADATA" in besked
    assert forventet in besked


def test_laes_dokumenter_manglende_sektion_giver_tom_dict(tmp_path):
    tom = tmp_path / "macro_benchmarks.md"
    tom.write_text("# tom fil\n", encoding="utf-8")
    assert config.laes_rf_dokument(str(tom)) == {}
    assert config.laes_erp_dokument(str(tom)) == {}


def test_laes_dokumenter_manglende_fil_kaster_file_not_found(tmp_path):
    mangler = str(tmp_path / "findes_ikke.md")
    with pytest.raises(FileNotFoundError):
        config.laes_rf_dokument(mangler)
    with pytest.raises(FileNotFoundError):
        config.laes_erp_dokument(mangler)


def test_laes_dokumenter_standardsti_giver_data():
    rf = config.laes_rf_dokument()
    erp = config.laes_erp_dokument()
    assert "USD" in rf
    assert {"USA", "EUROPA", "EM"} <= set(erp)
