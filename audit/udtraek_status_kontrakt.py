"""Kontrakt for udtrækkets statusmærke (`KODE_KONSEKVENS`): skriver og læser deler samme tabel.
Ukendt kode fejler lukket (`INVALID`); udtræk uden `## STATUS`-mærke er `LEGACY`."""

from __future__ import annotations

import fnmatch
import glob
import os
import re

INVALID = "INVALID"    # må ikke bære bevis
LEGACY = "LEGACY"      # uden mærke - bruges transitionelt, men skal meldes
OK = "OK"

# kode -> konsekvens. En ny fejltype tilføjes her; intet andet sted skal kende koden.
KODE_KONSEKVENS = {
    "TVETYDIGT_TABELVALG": INVALID,
    "USKREVEN_OPGOERELSE": INVALID,
}

# Formatet på statuslinjen, som skriver og læser deler det (altid udtrækkets første linje).
STATUS_RE = re.compile(r"^## STATUS: (OK|INVALID)(?:\s*\(([^)]*)\))?\s*$", re.M)

# Udtræks-lignende filnavne. Grundlaget for status-oversigten nedenfor og for de 135
# udtræk målt 26. september 2026.
UDTRAEK_MOENSTRE = ("10K_*.md", "10Q_*.md", "20F_*.md", "40F_*.md", "6K_*.md", "8K_*.md",
                    "STATEMENTS_*.md", "*_Docling_Cleaned.md")


def udtraek_status(tekst: str):
    """(mærke, koder) for et udtræks statuslinje. 'MANGLER' når mærket ikke findes."""
    m = STATUS_RE.search(tekst)
    if m is None:
        return "MANGLER", []
    return m.group(1), [k.strip() for k in (m.group(2) or "").split(",") if k.strip()]


def konsekvens_af_koder(koder):
    """(konsekvens, ukendte) for koder fra skriveren. En ukendt kode -> INVALID (lukket)."""
    ukendte = sorted({k for k in koder if k not in KODE_KONSEKVENS})
    if ukendte:
        return INVALID, ukendte
    if any(KODE_KONSEKVENS[k] == INVALID for k in koder):
        return INVALID, []
    return OK, []


def konsekvens_af_linje(maerke, koder):
    """Returnerer `(konsekvens, ukendte)` for en læst statuslinje (intet mærke -> `LEGACY`, ukendt -> `INVALID`)."""
    if maerke in (None, "MANGLER"):
        return LEGACY, []
    if maerke == INVALID:
        return INVALID, []
    if maerke != OK:
        return INVALID, [str(maerke)]
    return konsekvens_af_koder(koder)


def status_oversigt(rod: str) -> dict:
    """Tæller udtræk efter status (`OK`/`INVALID`/`LEGACY`) baseret på `UDTRAEK_MOENSTRE`."""
    ud = {"laest": 0, "OK": 0, "INVALID": 0, "LEGACY": 0, "legacy_filer": [], "pr_omraade": {}}
    for navn in sorted(os.listdir(rod)):
        mappe = os.path.join(rod, navn)
        if navn.startswith(".") or not os.path.isdir(mappe):
            continue
        t = {"laest": 0, "OK": 0, "INVALID": 0, "LEGACY": 0}
        for sti in sorted(glob.glob(os.path.join(mappe, "**", "*.md"), recursive=True)):
            if not any(fnmatch.fnmatch(os.path.basename(sti), moenster)
                       for moenster in UDTRAEK_MOENSTRE):
                continue
            with open(sti, encoding="utf-8", errors="replace") as fh:
                maerke, koder = udtraek_status(fh.read())
            konsekvens, _ = konsekvens_af_linje(maerke, koder)
            t["laest"] += 1
            t[konsekvens] += 1
            if konsekvens == LEGACY:
                ud["legacy_filer"].append(os.path.relpath(sti, rod))
        ud["pr_omraade"][navn] = t
        for k in ("laest", "OK", "INVALID", "LEGACY"):
            ud[k] += t[k]
    return ud
