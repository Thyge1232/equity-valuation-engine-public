"""Let, kanonisk JSON-kontrakt for udtræk af rå kildfakta (ren stdlib).

Kontrakten beskriver kildens fakta som rå værdi + enhed og holder model-mappingen
(``field_map``) adskilt fra fakta. Der gemmes hverken skala eller afledte modeltal:
konvertering til modellens ``mio.`` sker først i mappingen/adapteren.

Status er en eksplicit enum (``OK``/``INVALID``/``LEGACY``) med statuskoder, der
valideres mod ``audit.udtraek_status_kontrakt.KODE_KONSEKVENS``. En ukendt kode
afvises altid; ``OK`` må ikke bære koder med konsekvensen ``INVALID``, og
``LEGACY`` må ikke bære koder. ``INVALID`` med tomme ``status_koder`` er den
dokumenterede konvention for et tomt udtræk uden genkendte fakta.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from typing import Any

from audit import udtraek_status_kontrakt as KONTRAKT
from audit.facts_matcher import felt_ref_fejl

SCHEMA_VERSION = 1
KILDER = ("xbrl",)
PERIODE_TYPER = ("duration", "instant")
STATUSER = (KONTRAKT.OK, KONTRAKT.INVALID, KONTRAKT.LEGACY)
ROLLER = ("latest", "prior")
FORTEGN = (1, -1)

FACT_NOEGLER = (
    "id", "source", "label", "concept", "taxonomy", "period_start", "period_end",
    "period_type", "fy", "fp", "unit", "currency", "value", "locator", "dimensions",
)
DOKUMENT_NOEGLER = (
    "schema_version", "ticker", "sources", "status", "status_koder", "field_map", "facts",
)


def _kraev_tekst(data: dict, noegle: str, *, kontekst: str, ikke_tom: bool = True) -> str:
    if noegle not in data:
        raise ValueError(f"{kontekst} mangler påkrævet felt '{noegle}'.")
    vaerdi = data[noegle]
    if not isinstance(vaerdi, str) or (ikke_tom and not vaerdi.strip()):
        raise ValueError(f"{kontekst}: '{noegle}' skal være en {'ikke-tom ' if ikke_tom else ''}tekst.")
    return vaerdi


def _kanonisk_dato(vaerdi: Any) -> dt.date | None:
    if not isinstance(vaerdi, str):
        return None
    try:
        dato = dt.date.fromisoformat(vaerdi)
    except ValueError:
        return None
    return dato if dato.isoformat() == vaerdi else None


def _er_endeligt_tal(vaerdi: Any) -> bool:
    if isinstance(vaerdi, bool) or not isinstance(vaerdi, (int, float)):
        return False
    try:
        return math.isfinite(float(vaerdi))
    except OverflowError:
        return False


def _valider_iso_dato(vaerdi: Any, *, felt: str) -> str:
    if _kanonisk_dato(vaerdi) is None:
        raise ValueError(
            f"{felt} skal være en kanonisk ISO-dato (YYYY-MM-DD), fik {vaerdi!r}."
        )
    return vaerdi


@dataclass(frozen=True)
class Fact:
    """Én rå kildfakta: værdi i kildens enhed plus periode og proveniens."""

    id: str
    source: str
    label: str
    concept: str
    taxonomy: str
    period_start: str | None
    period_end: str
    period_type: str
    fy: int | None
    fp: str | None
    unit: str
    currency: str | None
    value: int | float
    locator: dict[str, Any]
    dimensions: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Returnerer fakta som et rent JSON-kompatibelt dict med fast nøgleflade."""
        return {
            "id": self.id,
            "source": self.source,
            "label": self.label,
            "concept": self.concept,
            "taxonomy": self.taxonomy,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "period_type": self.period_type,
            "fy": self.fy,
            "fp": self.fp,
            "unit": self.unit,
            "currency": self.currency,
            "value": self.value,
            "locator": dict(self.locator),
            "dimensions": dict(self.dimensions),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Fact":
        """Validerer og bygger en ``Fact`` fra et JSON-dict."""
        return valider_fact(data)


def valider_fact(data: Any) -> Fact:
    """Validerer ét fakta-dict og returnerer en ``Fact``; rejser ``ValueError`` ved fejl."""
    if isinstance(data, Fact):
        data = data.to_dict()
    if not isinstance(data, dict):
        raise ValueError("Fact skal være et JSON-objekt.")
    mangler = [n for n in FACT_NOEGLER if n not in data]
    if mangler:
        raise ValueError(f"Fact mangler påkrævede felter: {', '.join(mangler)}.")

    ident = _kraev_tekst(data, "id", kontekst="Fact")
    source = _kraev_tekst(data, "source", kontekst="Fact")
    if source not in KILDER:
        raise ValueError(f"Fact '{ident}': ukendt source {source!r}; brug en af {KILDER}.")
    if not isinstance(data["label"], str):
        raise ValueError(f"Fact '{ident}': 'label' skal være en tekst.")
    if not isinstance(data["concept"], str):
        raise ValueError(f"Fact '{ident}': 'concept' skal være en tekst.")
    if not isinstance(data["taxonomy"], str):
        raise ValueError(f"Fact '{ident}': 'taxonomy' skal være en tekst.")
    if source == "xbrl" and (not data["concept"].strip() or not data["taxonomy"].strip()):
        raise ValueError(f"Fact '{ident}': XBRL-fakta kræver concept og taxonomy.")

    period_type = data["period_type"]
    if period_type not in PERIODE_TYPER:
        raise ValueError(
            f"Fact '{ident}': ukendt period_type {period_type!r}; brug en af {PERIODE_TYPER}."
        )
    slut = _valider_iso_dato(data["period_end"], felt=f"Fact '{ident}': period_end")
    start = data["period_start"]
    if period_type == "duration":
        if start is None:
            raise ValueError(f"Fact '{ident}': duration-fakta kræver period_start.")
        _valider_iso_dato(start, felt=f"Fact '{ident}': period_start")
        if start > slut:
            raise ValueError(f"Fact '{ident}': period_start {start} ligger efter period_end {slut}.")
    elif start is not None:
        raise ValueError(f"Fact '{ident}': instant-fakta må ikke have period_start.")

    fy = data["fy"]
    if fy is not None and (isinstance(fy, bool) or not isinstance(fy, int)):
        raise ValueError(f"Fact '{ident}': 'fy' skal være et heltal eller null.")
    fp = data["fp"]
    if fp is not None and not isinstance(fp, str):
        raise ValueError(f"Fact '{ident}': 'fp' skal være en tekst eller null.")

    unit = _kraev_tekst(data, "unit", kontekst=f"Fact '{ident}'")
    currency = data["currency"]
    if currency is not None and (not isinstance(currency, str) or not currency.strip()):
        raise ValueError(f"Fact '{ident}': 'currency' skal være en ikke-tom tekst eller null.")

    vaerdi = data["value"]
    if not _er_endeligt_tal(vaerdi):
        raise ValueError(f"Fact '{ident}': 'value' skal være et endeligt tal.")

    locator = data["locator"]
    if not isinstance(locator, dict):
        raise ValueError(f"Fact '{ident}': 'locator' skal være et objekt.")
    dimensions = data["dimensions"]
    if not isinstance(dimensions, dict):
        raise ValueError(f"Fact '{ident}': 'dimensions' skal være et objekt.")

    return Fact(
        id=ident,
        source=source,
        label=data["label"],
        concept=data["concept"],
        taxonomy=data["taxonomy"],
        period_start=start,
        period_end=slut,
        period_type=period_type,
        fy=fy,
        fp=fp,
        unit=unit,
        currency=currency,
        value=vaerdi,
        locator=dict(locator),
        dimensions=dict(dimensions),
    )


@dataclass(frozen=True)
class ExtractionDocument:
    """Et versioneret udtræksdokument: kilder, status, model-mapping og rå fakta."""

    schema_version: int
    ticker: str
    sources: list[dict[str, Any]]
    status: str
    status_koder: list[str]
    field_map: dict[str, list[dict[str, Any]]]
    facts: list[Fact]

    def to_dict(self) -> dict[str, Any]:
        """Returnerer dokumentet som et rent JSON-kompatibelt dict."""
        return {
            "schema_version": self.schema_version,
            "ticker": self.ticker,
            "sources": [dict(s) for s in self.sources],
            "status": self.status,
            "status_koder": list(self.status_koder),
            "field_map": {
                felt: [dict(ref) for ref in refs] for felt, refs in self.field_map.items()
            },
            "facts": [f.to_dict() if isinstance(f, Fact) else dict(f) for f in self.facts],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExtractionDocument":
        """Validerer og bygger et ``ExtractionDocument`` fra et JSON-dict."""
        return valider_dokument(data)


def _valider_sources(sources: Any) -> list[dict[str, Any]]:
    if not isinstance(sources, list):
        raise ValueError("Dokumentets 'sources' skal være en liste.")
    ud: list[dict[str, Any]] = []
    for i, kilde in enumerate(sources):
        if not isinstance(kilde, dict) or not kilde:
            raise ValueError(f"Dokumentets 'sources[{i}]' skal være et ikke-tomt objekt.")
        if "source" in kilde and kilde["source"] not in KILDER:
            raise ValueError(f"Dokumentets 'sources[{i}].source' er ukendt: {kilde['source']!r}.")
        for noegle in ("url", "accession", "sha256", "fil"):
            if noegle in kilde and kilde[noegle] is not None and not isinstance(kilde[noegle], str):
                raise ValueError(f"Dokumentets 'sources[{i}].{noegle}' skal være en tekst.")
        ud.append(dict(kilde))
    return ud


def _valider_status(status: Any, status_koder: Any) -> tuple[str, list[str]]:
    if status not in STATUSER:
        raise ValueError(f"Ukendt status {status!r}; brug en af {STATUSER}.")
    if not isinstance(status_koder, list) or not all(isinstance(k, str) for k in status_koder):
        raise ValueError("Dokumentets 'status_koder' skal være en liste af tekster.")
    ukendte = [k for k in status_koder if k not in KONTRAKT.KODE_KONSEKVENS]
    if ukendte:
        raise ValueError(
            f"Ukendt statuskode {', '.join(repr(k) for k in ukendte)}; kendte koder er "
            f"{', '.join(sorted(KONTRAKT.KODE_KONSEKVENS))}."
        )
    konsekvens, _ = KONTRAKT.konsekvens_af_koder(status_koder)
    if status == KONTRAKT.OK and konsekvens != KONTRAKT.OK:
        raise ValueError(f"Status OK kan ikke bære statuskoder med konsekvens {konsekvens}.")
    if status == KONTRAKT.LEGACY and status_koder:
        raise ValueError("Status LEGACY kan ikke bære statuskoder.")
    return status, list(status_koder)


def _valider_field_map(field_map: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(field_map, dict):
        raise ValueError("Dokumentets 'field_map' skal være et objekt.")
    ud: dict[str, list[dict[str, Any]]] = {}
    for felt, refs in field_map.items():
        if not isinstance(felt, str) or not felt.strip():
            raise ValueError("Dokumentets 'field_map' skal have ikke-tomme tekstnøgler.")
        if not isinstance(refs, list):
            raise ValueError(f"field_map['{felt}'] skal være en liste af konceptreferencer.")
        rene: list[dict[str, Any]] = []
        for i, ref in enumerate(refs):
            fejl = felt_ref_fejl(ref, f"field_map['{felt}'][{i}]")
            if fejl:
                raise ValueError(fejl)
            rene.append(dict(ref))
        ud[felt] = rene
    return ud


def valider_dokument(data: Any) -> ExtractionDocument:
    """Validerer et dokument-dict og returnerer en ``ExtractionDocument``."""
    if isinstance(data, ExtractionDocument):
        data = data.to_dict()
    if not isinstance(data, dict):
        raise ValueError("Udtræksdokumentet skal være et JSON-objekt.")
    mangler = [n for n in DOKUMENT_NOEGLER if n not in data]
    if mangler:
        raise ValueError(f"Udtræksdokumentet mangler påkrævede felter: {', '.join(mangler)}.")

    version = data["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        raise ValueError(
            f"Ugyldig schema_version {version!r}; denne læser forventer heltallet {SCHEMA_VERSION}."
        )
    ticker = data["ticker"]
    if not isinstance(ticker, str):
        raise ValueError("Dokumentets 'ticker' skal være en tekst.")
    sources = _valider_sources(data["sources"])
    status, status_koder = _valider_status(data["status"], data["status_koder"])
    field_map = _valider_field_map(data["field_map"])

    facts_raw = data["facts"]
    if not isinstance(facts_raw, list):
        raise ValueError("Dokumentets 'facts' skal være en liste.")
    facts: list[Fact] = []
    set_ids: set[str] = set()
    for i, raa in enumerate(facts_raw):
        try:
            fact = valider_fact(raa)
        except ValueError as exc:
            raise ValueError(f"facts[{i}]: {exc}") from exc
        if fact.id in set_ids:
            raise ValueError(f"facts[{i}]: dubleret fact-id '{fact.id}'.")
        set_ids.add(fact.id)
        facts.append(fact)

    return ExtractionDocument(
        schema_version=version,
        ticker=ticker,
        sources=sources,
        status=status,
        status_koder=status_koder,
        field_map=field_map,
        facts=facts,
    )


def til_json(dokument: ExtractionDocument | dict[str, Any]) -> str:
    """Serialiserer et dokument til kanonisk JSON (sorterede nøgler, UTF-8, slutnewline)."""
    doc = valider_dokument(dokument)
    return json.dumps(doc.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def fra_json(tekst: str) -> ExtractionDocument:
    """Parser og validerer et dokument fra JSON-tekst."""
    if not isinstance(tekst, str):
        raise ValueError("JSON-input skal være en tekst.")
    try:
        data = json.loads(tekst)
    except ValueError as exc:
        raise ValueError(f"Ugyldig JSON i udtræksdokumentet: {exc}") from exc
    return valider_dokument(data)
