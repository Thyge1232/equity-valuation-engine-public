"""Kommandolinje-interface: kør en model, skriv JSON og markdown.
Input er kommandolinjeargumenter; output er filer/stdout og en exitkode."""
from __future__ import annotations

import argparse
import json
import sys

from engine.config import TEMPLATES
from engine.formatting import to_markdown
from engine.history import forrige_koersel, gem_historik, hvad_aendrede_sig
from engine.pipeline import evaluate_model_file
from engine.provenance import berig_koersel


def main(argv=None) -> int:
    """Kører kommandolinjen: læser model, skriver JSON/markdown og returnerer exitkode.
    Returnerer 2 ved manglende --model og 1 ved HARD STOP."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", help="JSON-modelfil")
    ap.add_argument("--json", help="Skriv nøgletal + port som JSON hertil")
    ap.add_argument("--template", choices=["I"], help="Udskriv tom modelskabelon for sporet")
    ap.add_argument("--ingen-historik", action="store_true",
                    help="spring den daterede kopi over (bruges af massekørsler)")
    ap.add_argument("--koersel-id", default=None,
                    help="koereplanens id for hele koerslen; skrives i run.koersel_id (21A.3)")
    a = ap.parse_args(argv)
    if a.template:
        print(json.dumps(TEMPLATES[a.template], ensure_ascii=False, indent=2))
        return 0
    if not a.model:
        ap.print_help()
        return 2
    res = evaluate_model_file(a.model)
    # Kørsels-identiteten sættes FØR skrivningen, så hovedfilen og snapshottet bærer samme run_id.
    res = berig_koersel(res, model_sti=a.model, koersel_id=a.koersel_id)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        if not a.ingen_historik:
            from datetime import date
            tidligere = forrige_koersel(a.json, ikke_dato=date.today().isoformat())
            sti = gem_historik(a.json, res, run_id=res["run"]["run_id"])
            print(f"[historik] gemt: {sti}")
            if tidligere:
                foer, navn = tidligere
                aendringer = hvad_aendrede_sig(foer, res)
                if aendringer:
                    print(f"[historik] ændret siden {navn}:")
                    for linje in aendringer:
                        print(f"             {linje}")
                else:
                    print(f"[historik] intet nøgletal har flyttet sig siden {navn}")
    print(to_markdown(res))
    return 1 if res["gate"]["verdict"] == "HARD STOP" else 0


if __name__ == "__main__":
    sys.exit(main())
