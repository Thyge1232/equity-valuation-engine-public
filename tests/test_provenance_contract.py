from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from engine.config import SEMANTIK_PENGEHOEMME

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"


def _rod(node):
    while isinstance(node, ast.Subscript):
        node = node.value
    return getattr(node, "id", None)


def _scen_maalinger() -> list:
    """Samme tælleregel som den fjernede scanner: mål og .get()-kald på scen[...]."""
    resultat = []
    for sti in sorted(ENGINE.rglob("*.py")):
        kilde = sti.read_text(encoding="utf-8")
        trae = ast.parse(kilde, filename=str(sti))
        for node in ast.walk(trae):
            maal = []
            if isinstance(node, ast.Assign):
                maal = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                maal = [node.target]
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                maal = [node.func.value]
            if any(isinstance(m, ast.Subscript) and _rod(m) == "scen" for m in maal):
                resultat.append((
                    sti.relative_to(ENGINE).as_posix(),
                    ast.get_source_segment(kilde, node) or "",
                ))
    return resultat


def test_ast_taelling_af_skrivninger_til_scen_er_25():
    from engine import provenance

    maalinger = _scen_maalinger()
    assert len(maalinger) == 25
    assert provenance._RETNING_SKRIVNINGER_TIL_SCEN == 25


def test_alle_25_scen_maalinger_indeholder_ingen_pengestroemsfelter():
    maalinger = _scen_maalinger()
    assert len(maalinger) == 25
    for fil, segment in maalinger:
        fundet = [navn for navn in SEMANTIK_PENGEHOEMME if navn in segment]
        assert fundet == [], f"{fil}: {fundet} i {segment!r}"


def test_provenance_har_ikke_runtime_kildescanning():
    from engine import provenance

    assert provenance._RETNING_SKRIVNINGER_TIL_SCEN == 25
    assert provenance._RETNING_PENGEFELTER_LAEST == frozenset()
    for navn in ("_PROD_KILDETEKST", "_HER", "_RETNING_CACHE", "_retning_laesesteder"):
        assert not hasattr(provenance, navn), navn


def test_reelle_scen_tildelinger_er_9_i_scenarier_og_laeser_ingen_pengestroemsfelter():
    tildelinger = []
    for sti in sorted(ENGINE.rglob("*.py")):
        kilde = sti.read_text(encoding="utf-8")
        trae = ast.parse(kilde, filename=str(sti))
        for node in ast.walk(trae):
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            else:
                continue
            for maal in targets:
                if (isinstance(maal, ast.Subscript) and isinstance(maal.ctx, ast.Store)
                        and _rod(maal) == "scen"):
                    segment = ast.get_source_segment(kilde, node) or ""
                    tildelinger.append((sti.relative_to(ENGINE).as_posix(), segment))

    assert len(tildelinger) == 9
    assert {fil for fil, _ in tildelinger} == {"spor1/scenarier.py"}
    for _, segment in tildelinger:
        fundet = [navn for navn in SEMANTIK_PENGEHOEMME if navn in segment]
        assert fundet == [], segment


IMPORT_SCRIPT = r'''
import json
import os
import sys
from pathlib import Path

root = Path.cwd().resolve()
engine_dir = (root / "engine").resolve()
aabnede = []

def _hook(event, args):
    if event != "open":
        return
    sti = args[0]
    if not isinstance(sti, (str, bytes, os.PathLike)):
        return
    try:
        p = Path(os.fsdecode(sti)).resolve()
    except Exception:
        return
    if p.suffix == ".py" and (p == engine_dir or engine_dir in p.parents):
        aabnede.append(str(p))

sys.addaudithook(_hook)
import engine.provenance  # noqa: F401

indlaeste = set()
for modul in list(sys.modules.values()):
    fil = getattr(modul, "__file__", None)
    if not fil:
        continue
    try:
        p = Path(fil).resolve()
    except Exception:
        continue
    if p.suffix == ".py" and (p == engine_dir or engine_dir in p.parents):
        indlaeste.add(str(p))

ekstra = sorted(set(aabnede) - indlaeste)
print(json.dumps({"aabnede": sorted(set(aabnede)), "indlaeste": sorted(indlaeste), "ekstra": ekstra}))
'''


def test_import_af_provenance_aabner_ikke_kildekoden_i_engine(tmp_path):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONPYCACHEPREFIX"] = str(tmp_path / "pycache")
    r = subprocess.run(
        [sys.executable, "-B", "-c", IMPORT_SCRIPT],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout.strip().splitlines()[-1])
    assert data["aabnede"], "audit-hook fangede ingen kildeaabninger"
    assert data["ekstra"] == []


@pytest.mark.parametrize("example, model", [
    ("MICROSOFT", "model_MSFT.json"),
    ("NVIDIA", "model_NVDA.json"),
])
def test_semantik_retning_maal_statisk_laast(example, model):
    from engine.pipeline import evaluate_model_file

    res = evaluate_model_file(str(ROOT / "examples" / example / model))
    assert res["semantik"]["retning"]["maal"]["statisk"] == {
        "pengestroemsfelter_laest": [],
        "skrivninger_til_scen": 25,
    }
