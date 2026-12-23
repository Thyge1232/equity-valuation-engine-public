"""Adapter: matcher modellens felter mod et struktureret fakta-dokument.

Adapteren bruges af ``audit.source_audit`` som det eneste evidenslag mod en
gyldig XBRL-faktafil. Den læser kun ren JSON/stdlib og importerer ikke ``ingestion``;
modulet kan derfor bruges uafhængigt af indtagspakken.

Records har samme statusvokabular som ``res["fields"]`` (``bekraeftet``,
``forkert_vaerdi``, ``mangler``, ``svagt`` samt ``nul_uden_post`` kun for felter
med eksplicit ``valgfri_nul``). Adapteren er fail-closed: manglende, tavse eller
tvetydige fakta bekræfter aldrig et felt. ``valgfri_nul`` giver kun
``nul_uden_post`` når modelværdien er præcis 0 og der slet ikke findes en fact for
perioden; en ikke-nul modelværdi forbliver ``mangler``. Findes en fact, bruges
normal matchning (bekræftet/forkert), også for valgfri_nul-felter.

Enhed og fortegn følger dokumentets ``field_map``: rå værdier i forventet enhed
(fx USD eller shares) divideres med 1e6 til modellens ``mio.`` og ganges med den
eksplicitte ``sign`` (+1/-1). Betalingsfelter (capex, buybacks, dividends,
acquisitions, interest_paid) er positive i både XBRL og modellen, så deres sign
er +1 og de vendes ikke til negative.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from . import udtraek_status_kontrakt as KONTRAKT

SCHEMA_VERSION = 1
STATUSER = (KONTRAKT.OK, KONTRAKT.INVALID, KONTRAKT.LEGACY)
DOKUMENT_NOEGLER = (
    "schema_version", "ticker", "sources", "status", "status_koder", "field_map", "facts",
)
TOLERANS_REL = 1e-9
TOLERANS_ABS_MIO = 0.01
TOLERANS_ABS_RAW = TOLERANS_ABS_MIO * 1_000_000.0
VARIGHED_INTERVALLER = {
    "3M": (75, 105),
    "6M": (160, 200),
    "9M": (250, 290),
    "FY": (330, 400),
}
STATUS_BEKRAEFTET = "bekraeftet"
STATUS_FORKERT_VAERDI = "forkert_vaerdi"
STATUS_MANGLER = "mangler"
STATUS_SVAGT = "svagt"
STATUS_NUL_UDEN_POST = "nul_uden_post"
_REF_NOEGLER = frozenset({
    "type", "total", "parts", "allow_total_only", "taxonomy", "concept",
    "unit", "sign", "period_type", "role", "valgfri_nul",
})
_KONCEPT_NOEGLER = frozenset({"taxonomy", "concept"})


def _er_tal(vaerdi: Any) -> bool:
    if isinstance(vaerdi, bool) or not isinstance(vaerdi, (int, float)):
        return False
    try:
        return math.isfinite(float(vaerdi))
    except OverflowError:
        return False


def _kanonisk_dato(vaerdi: Any) -> dt.date | None:
    if not isinstance(vaerdi, str):
        return None
    try:
        dato = dt.date.fromisoformat(vaerdi)
    except ValueError:
        return None
    return dato if dato.isoformat() == vaerdi else None


def _valider_iso_dato(vaerdi: Any, *, navn: str) -> str:
    if _kanonisk_dato(vaerdi) is None:
        raise ValueError(
            f"{navn} skal være en kanonisk ISO-dato (YYYY-MM-DD), fik {vaerdi!r}."
        )
    return vaerdi


def _duration_dage(faktum: dict) -> int | None:
    start = _kanonisk_dato(faktum.get("period_start"))
    slut = _kanonisk_dato(faktum.get("period_end"))
    if start is None or slut is None:
        return None
    return (slut - start).days


def _form_familie(form: Any) -> str | None:
    if not isinstance(form, str) or not form.strip():
        return None
    return form.split("/", 1)[0].strip().upper()


def _form_passer(faktum_form: Any, onsket_form: Any) -> bool:
    if onsket_form is None:
        return True
    if not isinstance(faktum_form, str):
        return False
    if faktum_form.strip().upper() == str(onsket_form).strip().upper():
        return True
    return _form_familie(faktum_form) == _form_familie(onsket_form)


def _fy_passer(faktum_fy: Any, onsket_fy: Any) -> bool:
    if onsket_fy is None:
        return True
    return faktum_fy is not None and str(faktum_fy) == str(onsket_fy)


def _fp_passer(faktum_fp: Any, onsket_fp: Any) -> bool:
    if onsket_fp is None:
        return True
    return (
        faktum_fp is not None
        and str(faktum_fp).strip().upper() == str(onsket_fp).strip().upper()
    )


def _filtrer_periode(
    fakta: list[dict],
    ref: dict,
    *,
    start: str | None,
    end: str | None,
    end_before: str | None,
    form: str | None,
    fy: Any,
    fp: Any,
    varighed: str | None,
) -> tuple[str, list[dict]]:
    """Filtrerer på periode/varighed/form/fy/fp og vælger målperioden.

    Duration-felter kræver eksakt ``period_end == end``, når ``end`` er angivet, og
    ``period_end < end_before``, når ``end_before`` er angivet; begge gælder samtidig,
    hvis de er sat. Uden ``end`` vælges seneste ``period_end`` efter filtreringen.
    Instant-felter kræver ligeledes eksakt balancedato for ``end``; ``end_before``
    filtrerer til balancer før datoen, også når ``end`` ikke er sat.
    ``role="prior"`` vælger nærmeste tidligere dato relativt til den valgte
    (eksakte eller seneste) balancedato.
    """
    periode_type = ref.get("period_type") or "duration"
    rolle = ref.get("role") or "latest"
    kompatible: list[dict] = []
    for f in fakta:
        if f.get("period_type") != periode_type:
            continue
        locator = f.get("locator") if isinstance(f.get("locator"), dict) else {}
        if not _form_passer(locator.get("form"), form):
            continue
        if not _fy_passer(f.get("fy"), fy):
            continue
        if not _fp_passer(f.get("fp"), fp):
            continue
        if periode_type == "duration":
            if start is not None and f.get("period_start") != start:
                continue
            if end is not None and f.get("period_end") != end:
                continue
            if end_before is not None:
                slut = f.get("period_end")
                if not isinstance(slut, str) or not slut < end_before:
                    continue
            if varighed is not None:
                dage = _duration_dage(f)
                lav, hoej = VARIGHED_INTERVALLER[varighed]
                if not isinstance(dage, int) or not (lav <= dage <= hoej):
                    continue
        else:
            if start is not None:
                continue
            if end is not None and f.get("period_end") != end:
                continue
            if end_before is not None:
                slut = f.get("period_end")
                if not isinstance(slut, str) or not slut < end_before:
                    continue
        kompatible.append(f)
    if not kompatible:
        return "ingen", []

    if periode_type == "duration":
        if end is None:
            seneste_slut = max(f.get("period_end") or "" for f in kompatible)
            kompatible = [f for f in kompatible if f.get("period_end") == seneste_slut]
        if start is None:
            starter = {f.get("period_start") for f in kompatible}
            if len(starter) > 1:
                return "tvetydig", []
        return "fundet", kompatible

    if end is not None:
        effektiv_slut = end
    else:
        effektiv_slut = max(f.get("period_end") or "" for f in kompatible)
        kompatible = [f for f in kompatible if f.get("period_end") == effektiv_slut]
    if rolle == "prior":
        tidligere = [
            f for f in fakta
            if f.get("period_type") == periode_type
            and _form_passer(
                (f.get("locator") if isinstance(f.get("locator"), dict) else {}).get("form"),
                form,
            )
            and _fy_passer(f.get("fy"), fy)
            and _fp_passer(f.get("fp"), fp)
            and isinstance(f.get("period_end"), str)
            and f["period_end"] < effektiv_slut
        ]
        if not tidligere:
            return "ingen", []
        forrige_slut = max(f["period_end"] for f in tidligere)
        kompatible = [f for f in tidligere if f.get("period_end") == forrige_slut]
    return "fundet", kompatible


def _enhed_og_valuta_passer(faktum: dict, forventet_enhed: str) -> bool:
    if faktum.get("unit") != forventet_enhed:
        return False
    currency = faktum.get("currency")
    if currency is None:
        return True
    forventet_er_valuta = (
        len(forventet_enhed) == 3 and forventet_enhed.isalpha() and forventet_enhed.isupper()
    )
    if forventet_er_valuta:
        return currency == forventet_enhed
    return True


def _kilde_for_dokument(document: dict) -> str:
    """Returnerer dokumentets første kildeangivelse (til nul_uden_post uden fact)."""
    sources = document.get("sources")
    if isinstance(sources, list):
        for kilde in sources:
            if not isinstance(kilde, dict):
                continue
            for noegle in ("fil", "url", "kilde", "sha256"):
                vaerdi = kilde.get(noegle)
                if isinstance(vaerdi, str) and vaerdi:
                    return vaerdi
    return "xbrl"


def _kilde_for(document: dict, faktum: dict) -> str:
    locator = faktum.get("locator") if isinstance(faktum.get("locator"), dict) else {}
    for noegle in ("fil", "url", "kilde"):
        vaerdi = locator.get(noegle)
        if isinstance(vaerdi, str) and vaerdi:
            return vaerdi
    sources = document.get("sources")
    if isinstance(sources, list):
        for kilde in sources:
            if not isinstance(kilde, dict):
                continue
            for noegle in ("fil", "url", "kilde", "sha256"):
                vaerdi = kilde.get(noegle)
                if isinstance(vaerdi, str) and vaerdi:
                    return vaerdi
    return str(faktum.get("source") or "ukendt")


def _proveniens(document: dict, faktum: dict, enhed: str, fortegn: int) -> dict:
    locator = faktum.get("locator") if isinstance(faktum.get("locator"), dict) else {}
    rec: dict[str, Any] = {
        "kilde": _kilde_for(document, faktum),
        "concept": faktum.get("concept", ""),
        "taxonomy": faktum.get("taxonomy", ""),
        "enhed": enhed,
        "skala": "mio.",
        "fortegn": fortegn,
        "periode": {
            "start": faktum.get("period_start"),
            "end": faktum.get("period_end"),
            "type": faktum.get("period_type"),
        },
        "accn": locator.get("accn"),
        "filed": locator.get("filed"),
        "form": locator.get("form"),
        "kolonne_bevist": True,
    }
    if faktum.get("fy") is not None:
        rec["fy"] = faktum.get("fy")
    if faktum.get("fp") is not None:
        rec["fp"] = faktum.get("fp")
    return rec


def _del_proveniens(faktum: dict) -> dict:
    """Bevarer ét del-fakts egen proveniens i et sammensat regnskab."""
    locator = faktum.get("locator") if isinstance(faktum.get("locator"), dict) else {}
    rec: dict[str, Any] = {
        "concept": faktum.get("concept", ""),
        "taxonomy": faktum.get("taxonomy", ""),
        "accn": locator.get("accn"),
        "filed": locator.get("filed"),
        "form": locator.get("form"),
        "value": faktum.get("value"),
        "unit": faktum.get("unit"),
        "currency": faktum.get("currency"),
        "period_start": faktum.get("period_start"),
        "period_end": faktum.get("period_end"),
        "period_type": faktum.get("period_type"),
    }
    if faktum.get("fy") is not None:
        rec["fy"] = faktum.get("fy")
    if faktum.get("fp") is not None:
        rec["fp"] = faktum.get("fp")
    if locator.get("frame") is not None:
        rec["frame"] = locator.get("frame")
    return rec


def _proveniens_sum(document: dict, dele: list[dict], enhed: str, fortegn: int) -> dict:
    """Topproveniens for en sum, med hver dels fulde proveniens i ``dele``."""
    foerste = dele[0]
    locator = foerste.get("locator") if isinstance(foerste.get("locator"), dict) else {}
    rec: dict[str, Any] = {
        "kilde": _kilde_for(document, foerste),
        "concept": " + ".join(str(d.get("concept") or "") for d in dele),
        "taxonomy": "sammensat",
        "enhed": enhed,
        "skala": "mio.",
        "fortegn": fortegn,
        "periode": {
            "start": foerste.get("period_start"),
            "end": foerste.get("period_end"),
            "type": foerste.get("period_type"),
        },
        "accn": locator.get("accn"),
        "filed": locator.get("filed"),
        "form": locator.get("form"),
        "kolonne_bevist": True,
        "regel": "total_first_sum",
        "valgt": "sum",
        "dele": [_del_proveniens(d) for d in dele],
    }
    if foerste.get("fy") is not None:
        rec["fy"] = foerste.get("fy")
    if foerste.get("fp") is not None:
        rec["fp"] = foerste.get("fp")
    return rec


def _vaerdi_matcher(model_value: float, forventet_mio: float) -> bool:
    """Sammenligner i mio. med stram XBRL-tolerance og eksplicit fortegnskrav.

    Tolerancen er relativ 1e-9 og absolut 0,01 mio. (10.000 i rå USD/antal), ikke
    tabelmatchernes brede afrundingsslæk. Nul kræver præcis lighed.
    """
    if model_value == 0 or forventet_mio == 0:
        return model_value == 0 and forventet_mio == 0
    if (model_value < 0) != (forventet_mio < 0):
        return False
    return math.isclose(model_value, forventet_mio, rel_tol=TOLERANS_REL, abs_tol=TOLERANS_ABS_MIO)


def total_stemmer_med_dele(total_raa: float, dele_raa: list[float]) -> bool:
    """Konsistenskontrol: et total-tag og summen af dets dele skal stemme overens.

    Bruger samme stramme tolerance i rå enheder som modelmatcheren (0,01 mio.).
    Nul kræver præcis lighed, og fortegn må ikke være forskellige.
    """
    try:
        sum_dele = sum(float(v) for v in dele_raa)
        total = float(total_raa)
    except (OverflowError, TypeError, ValueError):
        return False
    if not (math.isfinite(total) and math.isfinite(sum_dele)):
        return False
    if total == 0 or sum_dele == 0:
        return total == 0 and sum_dele == 0
    if (total < 0) != (sum_dele < 0):
        return False
    return math.isclose(total, sum_dele, rel_tol=TOLERANS_REL, abs_tol=TOLERANS_ABS_RAW)


def _koncept_item_fejl(item: Any) -> str | None:
    if not isinstance(item, dict):
        return "konceptreferencen skal være et objekt."
    ukendte = sorted(set(item) - _KONCEPT_NOEGLER)
    if ukendte:
        return f"konceptreferencen har ukendte felter: {', '.join(ukendte)}."
    for noegle in ("taxonomy", "concept"):
        vaerdi = item.get(noegle)
        if not isinstance(vaerdi, str) or not vaerdi.strip():
            return f"konceptreferencen mangler en ikke-tom '{noegle}'."
    return None


def _ref_egenskaber_fejl(ref: dict, kontekst: str) -> str | None:
    if "unit" in ref and (not isinstance(ref["unit"], str) or not ref["unit"].strip()):
        return f"{kontekst}: 'unit' skal være en ikke-tom tekst."
    if "sign" in ref:
        fortegn = ref["sign"]
        if isinstance(fortegn, bool) or not isinstance(fortegn, int) or fortegn not in (1, -1):
            return f"{kontekst}: 'sign' skal være heltallet 1 eller -1."
    if "period_type" in ref and ref["period_type"] not in ("duration", "instant"):
        return f"{kontekst}: 'period_type' skal være 'duration' eller 'instant'."
    if "role" in ref and ref["role"] not in ("latest", "prior"):
        return f"{kontekst}: 'role' skal være 'latest' eller 'prior'."
    if "allow_total_only" in ref and not isinstance(ref["allow_total_only"], bool):
        return f"{kontekst}: 'allow_total_only' skal være true eller false."
    if "valgfri_nul" in ref and not isinstance(ref["valgfri_nul"], bool):
        return f"{kontekst}: 'valgfri_nul' skal være true eller false."
    return None


def felt_ref_fejl(ref: Any, kontekst: str = "field_map-ref") -> str | None:
    """Fælles kontraktvalidering for én field_map-ref (simpel eller sumregel).

    Bruges både af ``dokument_fejl`` og af ``ingestion.facts.valider_dokument``, så
    begge validatorer accepterer og afviser præcis de samme referencer. Simple refs
    kræver ``taxonomy`` + ``concept``; en ``total_first_sum``-ref kræver ikke-sikre
    ``total``/``parts`` uden gentagne eller overlappende koncepter og valgfrie fælles
    ``unit``/``sign``/``period_type``/``role``/``allow_total_only``.
    """
    if not isinstance(ref, dict):
        return f"{kontekst} skal være et objekt."
    ukendte = sorted(set(ref) - _REF_NOEGLER)
    if ukendte:
        return f"{kontekst}: ukendte felter/metadata {', '.join(ukendte)}."
    typ = ref.get("type")
    if typ is not None:
        if typ != "total_first_sum":
            return f"{kontekst}: ukendt regeltype {typ!r}; kun 'total_first_sum' understøttes."
        total = ref.get("total")
        dele = ref.get("parts")
        if not isinstance(total, list) or not total:
            return f"{kontekst}: 'total' skal være en ikke-tom liste af konceptreferencer."
        for item in total:
            fejl = _koncept_item_fejl(item)
            if fejl:
                return f"{kontekst}.total: {fejl}"
        if not isinstance(dele, list) or not dele:
            return f"{kontekst}: 'parts' skal være en ikke-tom liste af del-lister."
        for j, gruppe in enumerate(dele):
            if not isinstance(gruppe, list) or not gruppe:
                return f"{kontekst}.parts[{j}] skal være en ikke-tom liste af konceptreferencer."
            for item in gruppe:
                fejl = _koncept_item_fejl(item)
                if fejl:
                    return f"{kontekst}.parts[{j}]: {fejl}"

        set_koncepter: dict[tuple[str, str], str] = {}
        for item in total:
            noegle = (item["taxonomy"], item["concept"])
            if noegle in set_koncepter:
                return (
                    f"{kontekst}: konceptet {noegle[0]}:{noegle[1]} er gentaget/overlapper "
                    "i sumreglen."
                )
            set_koncepter[noegle] = "total"
        for j, gruppe in enumerate(dele):
            for item in gruppe:
                noegle = (item["taxonomy"], item["concept"])
                if noegle in set_koncepter:
                    return (
                        f"{kontekst}: konceptet {noegle[0]}:{noegle[1]} er gentaget/overlapper "
                        f"i sumreglen (allerede i {set_koncepter[noegle]}, nu i parts[{j}])."
                    )
                set_koncepter[noegle] = f"parts[{j}]"
    else:
        if any(n in ref for n in ("total", "parts", "allow_total_only")):
            return f"{kontekst}: 'total'/'parts'/'allow_total_only' kræver type 'total_first_sum'."
        # En valgfri_nul-ref uden koncept er gyldig (fx pension_deficit uden falsk tag);
        # alle andre simple refs kræver taxonomy + concept.
        if not (
            ref.get("valgfri_nul") is True
            and "taxonomy" not in ref
            and "concept" not in ref
        ):
            for noegle in ("taxonomy", "concept"):
                vaerdi = ref.get(noegle)
                if not isinstance(vaerdi, str) or not vaerdi.strip():
                    return f"{kontekst} mangler en ikke-tom '{noegle}'."
    return _ref_egenskaber_fejl(ref, kontekst)


def _ref_fejl(ref: Any, felt: str, indeks: int) -> str | None:
    return felt_ref_fejl(ref, f"field_map['{felt}'][{indeks}]")


def dokument_fejl(document: Any) -> str | None:
    """Minimal, uafhængig validering af fakta-dokumentets kontrakt (uden ingestion)."""
    if not isinstance(document, dict):
        return "fakta-dokumentet skal være et JSON-objekt."
    mangler = [n for n in DOKUMENT_NOEGLER if n not in document]
    if mangler:
        return f"fakta-dokumentet mangler påkrævede felter: {', '.join(mangler)}."
    version = document["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
        return f"ugyldig schema_version {version!r}; forventer heltallet {SCHEMA_VERSION}."
    if not isinstance(document["ticker"], str):
        return "dokumentets 'ticker' skal være en tekst."
    if not isinstance(document["sources"], list) or not all(
        isinstance(kilde, dict) for kilde in document["sources"]
    ):
        return "dokumentets 'sources' skal være en liste af objekter."
    status = document["status"]
    if status not in STATUSER:
        return f"ukendt dokumentstatus {status!r}; brug en af {STATUSER}."
    koder = document["status_koder"]
    if not isinstance(koder, list) or not all(isinstance(k, str) for k in koder):
        return "dokumentets 'status_koder' skal være en liste af tekster."
    ukendte = [k for k in koder if k not in KONTRAKT.KODE_KONSEKVENS]
    if ukendte:
        return f"ukendt statuskode {', '.join(repr(k) for k in ukendte)}."
    konsekvens, _ = KONTRAKT.konsekvens_af_koder(koder)
    if status == KONTRAKT.OK and konsekvens != KONTRAKT.OK:
        return f"status OK kan ikke bære statuskoder med konsekvens {konsekvens}."
    if status == KONTRAKT.LEGACY and koder:
        return "status LEGACY kan ikke bære statuskoder."
    field_map = document["field_map"]
    if not isinstance(field_map, dict):
        return "dokumentets 'field_map' skal være et objekt."
    if not isinstance(document["facts"], list):
        return "dokumentets 'facts' skal være en liste."
    for felt, refs in field_map.items():
        if not isinstance(felt, str) or not felt.strip():
            return "dokumentets 'field_map' skal have ikke-tomme nøgler."
        if not isinstance(refs, list):
            return f"field_map['{felt}'] skal være en liste."
        for i, ref in enumerate(refs):
            fejl = _ref_fejl(ref, felt, i)
            if fejl:
                return fejl
    if status != KONTRAKT.OK:
        return f"dokumentstatus {status!r} er ikke OK; fakta kan ikke bære bevis."
    return None


# Bagudkompatibelt alias til det tidligere private navn.
_dokument_fejl = dokument_fejl


def _noegle_for_recency(faktum: dict) -> tuple[str, str]:
    locator = faktum.get("locator") if isinstance(faktum.get("locator"), dict) else {}
    return str(locator.get("filed") or ""), str(locator.get("accn") or "")


def _ref_indstillinger(ref: dict, field: str) -> tuple[str | None, int | None, str | None]:
    enhed = ref.get("unit", "USD")
    if not isinstance(enhed, str) or not enhed.strip():
        return None, None, f"field_map for '{field}' har en ugyldig enhed."
    fortegn = ref.get("sign", 1)
    if isinstance(fortegn, bool) or not isinstance(fortegn, int) or fortegn not in (1, -1):
        return None, None, f"field_map for '{field}' har et ugyldigt fortegn {fortegn!r}."
    return enhed, fortegn, None


def _effektiv_ref(ref: dict, period_type: str | None, rolle: str | None) -> dict:
    effektiv = dict(ref)
    if period_type is not None:
        effektiv["period_type"] = period_type
    if rolle is not None:
        effektiv["role"] = rolle
    return effektiv


def _vaelg_koncept_fakta(
    facts: list,
    field: str,
    ref: dict,
    taxonomy: Any,
    concept: Any,
    *,
    start: str | None,
    end: str | None,
    end_before: str | None,
    form: str | None,
    fy: Any,
    fp: Any,
    varighed: str | None,
) -> tuple[str, Any]:
    """Filtrerer og vælger ét koncepts fact; returnerer (status, fact/grund)."""
    if not isinstance(taxonomy, str) or not isinstance(concept, str):
        return "ingen", None
    koncept_fakta = [
        f for f in facts
        if isinstance(f, dict)
        and f.get("taxonomy") == taxonomy
        and f.get("concept") == concept
    ]
    if not koncept_fakta:
        return "ingen", None
    periode_status, periode_fakta = _filtrer_periode(
        koncept_fakta, ref, start=start, end=end, end_before=end_before,
        form=form, fy=fy, fp=fp, varighed=varighed,
    )
    if periode_status == "ingen":
        return "ingen", None
    if periode_status == "tvetydig":
        return "svagt", (
            f"tvetydig periode for '{field}': flere startdatoer for samme slutdato; "
            "angiv start eller varighed."
        )
    enhed = ref.get("unit", "USD")
    enheds_fakta = [f for f in periode_fakta if _enhed_og_valuta_passer(f, enhed)]
    if not enheds_fakta:
        fundet = sorted({str(f.get("unit")) for f in periode_fakta})
        return "mangler", (
            f"enhedsmismatch for '{field}': forventet {enhed!r}, "
            f"fundet {', '.join(fundet) or 'ingen'}."
        )
    seneste = max(_noegle_for_recency(f) for f in enheds_fakta)
    top = [f for f in enheds_fakta if _noegle_for_recency(f) == seneste]
    vaerdier: list[float] = []
    for f in top:
        raa = f.get("value")
        if not _er_tal(raa):
            return "mangler", f"faktum for '{field}' har en ugyldig numerisk værdi."
        if not any(float(raa) == v for v in vaerdier):
            vaerdier.append(float(raa))
    if len(vaerdier) > 1:
        return "svagt", (
            f"tvetydige fakta for '{field}' med samme filed/accn: "
            f"{', '.join(f'{v:g}' for v in sorted(vaerdier))}."
        )
    top.sort(key=lambda f: (
        str((f.get("locator") if isinstance(f.get("locator"), dict) else {}).get("frame") or ""),
        str((f.get("locator") if isinstance(f.get("locator"), dict) else {}).get("form") or ""),
        str(f.get("period_start") or ""),
        str(f.get("period_end") or ""),
    ))
    return "fundet", top[0]


def _resultat_for_valgt(document: dict, valgt: dict, model_value: float, enhed: str, fortegn: int) -> dict:
    prov = _proveniens(document, valgt, enhed, fortegn)
    forventet_mio = float(valgt["value"]) * fortegn / 1_000_000.0
    if _vaerdi_matcher(model_value, forventet_mio):
        return {"status": STATUS_BEKRAEFTET, **prov}
    return {"status": STATUS_FORKERT_VAERDI, "burde_vaere": forventet_mio, **prov}


def _match_simple_ref(
    document: dict,
    field: str,
    model_value: float,
    ref: dict,
    *,
    period_type: str | None,
    rolle: str | None,
    start: str | None,
    end: str | None,
    end_before: str | None,
    form: str | None,
    fy: Any,
    fp: Any,
    varighed: str | None,
) -> tuple[str, Any]:
    enhed, fortegn, fejl = _ref_indstillinger(ref, field)
    if fejl:
        return "mangler", fejl
    effektiv = _effektiv_ref(ref, period_type, rolle)
    status, payload = _vaelg_koncept_fakta(
        document["facts"], field, effektiv, ref.get("taxonomy"), ref.get("concept"),
        start=start, end=end, end_before=end_before, form=form, fy=fy, fp=fp,
        varighed=varighed,
    )
    if status != "fundet":
        return status, payload
    return "ok", _resultat_for_valgt(document, payload, model_value, enhed, fortegn)


def _del_navne(bucket: list) -> str:
    return ", ".join(
        f"{item.get('taxonomy')}:{item.get('concept')}"
        for item in bucket if isinstance(item, dict)
    )


def _sum_dele_fejl(field: str, dele: list[dict], enhed: str) -> tuple[str, str] | None:
    """Kontrollerer at alle dele har samme periode, enhed/valuta og filed/accn."""
    foerste = dele[0]
    if not _enhed_og_valuta_passer(foerste, enhed):
        return "mangler", (
            f"enhedsmismatch for '{field}': forventet {enhed!r}, "
            f"fundet {foerste.get('unit')!r}."
        )
    for del_faktum in dele[1:]:
        if (
            del_faktum.get("period_type") != foerste.get("period_type")
            or del_faktum.get("period_end") != foerste.get("period_end")
            or (
                foerste.get("period_type") == "duration"
                and del_faktum.get("period_start") != foerste.get("period_start")
            )
        ):
            return "svagt", (
                f"delene for '{field}' kan ikke forenes om samme periode "
                f"({foerste.get('period_start')}..{foerste.get('period_end')} vs "
                f"{del_faktum.get('period_start')}..{del_faktum.get('period_end')})."
            )
        if del_faktum.get("unit") != foerste.get("unit"):
            return "mangler", (
                f"enhedsmismatch for '{field}': delene har {foerste.get('unit')!r} og "
                f"{del_faktum.get('unit')!r}."
            )
        c1, c2 = foerste.get("currency"), del_faktum.get("currency")
        if c1 is not None and c2 is not None and c1 != c2:
            return "mangler", (
                f"enhedsmismatch for '{field}': delene har valutaerne {c1!r} og {c2!r}."
            )
        if _noegle_for_recency(del_faktum) != _noegle_for_recency(foerste):
            return "svagt", (
                f"uforenelige filed/accn for dele af '{field}': "
                f"{_noegle_for_recency(foerste)} vs {_noegle_for_recency(del_faktum)}."
            )
        if not _enhed_og_valuta_passer(del_faktum, enhed):
            return "mangler", (
                f"enhedsmismatch for '{field}': forventet {enhed!r}, "
                f"fundet {del_faktum.get('unit')!r}."
            )
    return None


def _sum_dele_vaerdier(field: str, dele: list[dict]) -> tuple[float | None, str | None]:
    """Summérer rå delværdier; returnerer (sum, None) eller (None, grund)."""
    vaerdier: list[float] = []
    for del_faktum in dele:
        raa = del_faktum.get("value")
        if not _er_tal(raa):
            return None, f"faktum for '{field}' har en ugyldig numerisk værdi."
        vaerdier.append(float(raa))
    try:
        sum_raa = sum(vaerdier)
    except OverflowError:
        return None, f"faktum for '{field}' har en for stor værdi."
    if not math.isfinite(sum_raa):
        return None, f"faktum for '{field}' har en ikke-endelig værdi."
    return sum_raa, None


def _match_sum_ref(
    document: dict,
    field: str,
    model_value: float,
    ref: dict,
    *,
    period_type: str | None,
    rolle: str | None,
    start: str | None,
    end: str | None,
    end_before: str | None,
    form: str | None,
    fy: Any,
    fp: Any,
    varighed: str | None,
) -> tuple[str, Any]:
    """Matcher en ``total_first_sum``-regel med total-tag først og ellers rene dele.

    Returnerer ``(status, payload)`` hvor status er ``ok`` (record), ``ingen`` (ingen
    af regelens koncepter har perioden), ``mangler_del`` (kan falde tilbage til et
    senere ref i field_map), ``mangler`` eller ``svagt`` (hård fejl). Findes både et
    total-tag og alle dele for samme periode, skal total stemme med delsummen; ellers
    afvises feltet fail-closed. Et total-tag uden komplette dele bruges kun, når
    reglen eksplicit har ``allow_total_only: true``.
    """
    enhed, fortegn, fejl = _ref_indstillinger(ref, field)
    if fejl:
        return "mangler", fejl
    effektiv = _effektiv_ref(ref, period_type, rolle)
    facts = document["facts"]
    total_refs = ref.get("total")
    parts_refs = ref.get("parts")
    if not isinstance(total_refs, list) or not isinstance(parts_refs, list):
        return "mangler", f"field_map for '{field}' har en ugyldig sumregel."

    faelles = dict(start=start, end=end, end_before=end_before, form=form, fy=fy, fp=fp,
                  varighed=varighed)
    total_fundet: list[dict] = []
    for item in total_refs:
        if not isinstance(item, dict):
            continue
        status, payload = _vaelg_koncept_fakta(
            facts, field, effektiv, item.get("taxonomy"), item.get("concept"), **faelles,
        )
        if status == "fundet":
            total_fundet.append(payload)
        elif status in ("svagt", "mangler"):
            return status, payload

    dele_kandidater: list[list[tuple[int, dict]]] = []
    for bucket in parts_refs:
        if not isinstance(bucket, list):
            continue
        fundet_i_gruppe: list[tuple[int, dict]] = []
        for i, item in enumerate(bucket):
            if not isinstance(item, dict):
                continue
            status, payload = _vaelg_koncept_fakta(
                facts, field, effektiv, item.get("taxonomy"), item.get("concept"), **faelles,
            )
            if status == "fundet":
                fundet_i_gruppe.append((i, payload))
            elif status in ("svagt", "mangler"):
                return status, payload
        dele_kandidater.append(fundet_i_gruppe)

    alle_fundne = total_fundet + [v for gruppe in dele_kandidater for _i, v in gruppe]
    if not alle_fundne:
        return "ingen", None
    maal_slut = max(str(v.get("period_end") or "") for v in alle_fundne)
    allow_total_only = ref.get("allow_total_only") is True

    def _total_record(valgt: dict) -> dict:
        prov = _proveniens(document, valgt, enhed, fortegn)
        prov["regel"] = "total_first_sum"
        prov["valgt"] = "total"
        prov["dele"] = [_del_proveniens(valgt)]
        forventet_mio = float(valgt["value"]) * fortegn / 1_000_000.0
        if _vaerdi_matcher(model_value, forventet_mio):
            return {"status": STATUS_BEKRAEFTET, **prov}
        return {"status": STATUS_FORKERT_VAERDI, "burde_vaere": forventet_mio, **prov}

    dele: list[dict] = []
    manglende: list[str] = []
    for gruppe, kandidater in zip(parts_refs, dele_kandidater):
        paa_maalet = [
            (i, v) for i, v in kandidater
            if str(v.get("period_end") or "") == maal_slut
        ]
        if not paa_maalet:
            manglende.append(_del_navne(gruppe) if isinstance(gruppe, list) else "ukendt del")
            continue
        paa_maalet.sort(key=lambda par: par[0])
        dele.append(paa_maalet[0][1])

    total_paa_maal = [
        v for v in total_fundet if str(v.get("period_end") or "") == maal_slut
    ]
    if total_paa_maal:
        valgt = total_paa_maal[0]
        if manglende:
            if not allow_total_only:
                return "mangler_del", (
                    f"manglende del for '{field}': total-tagget '{valgt.get('concept')}' "
                    f"kan ikke bruges uden dokumenteret ækvivalens, og delene mangler: "
                    f"{', '.join(manglende)}."
                )
        else:
            fejl = _sum_dele_fejl(field, dele, enhed)
            if fejl:
                return fejl
            sum_raa, fejl_grund = _sum_dele_vaerdier(field, dele)
            if fejl_grund is not None:
                return "mangler", fejl_grund
            total_raa = valgt.get("value")
            if not _er_tal(total_raa):
                return "mangler", f"faktum for '{field}' har en ugyldig numerisk værdi."
            if not total_stemmer_med_dele(float(total_raa), [sum_raa]):
                dele_sum = sum(float(d["value"]) for d in dele)
                return "svagt", (
                    f"total-tag og dele for '{field}' stemmer ikke overens: "
                    f"{valgt.get('concept')}={float(total_raa):g} mod sum(dele)={dele_sum:g}."
                )
        return "ok", _total_record(valgt)

    if manglende:
        return "mangler_del", (
            f"manglende del for '{field}': ingen fakta for perioden der slutter "
            f"{maal_slut} ({', '.join(manglende)})."
        )

    fejl = _sum_dele_fejl(field, dele, enhed)
    if fejl:
        return fejl
    sum_raa, fejl_grund = _sum_dele_vaerdier(field, dele)
    if fejl_grund is not None:
        return "mangler", fejl_grund

    prov = _proveniens_sum(document, dele, enhed, fortegn)
    forventet_mio = sum_raa * fortegn / 1_000_000.0
    if _vaerdi_matcher(model_value, forventet_mio):
        return "ok", {"status": STATUS_BEKRAEFTET, **prov}
    return "ok", {"status": STATUS_FORKERT_VAERDI, "burde_vaere": forventet_mio, **prov}


def match_felt(
    document: dict,
    field: str,
    model_value: float | int,
    *,
    block: str | None = None,
    period_type: str | None = None,
    start: str | None = None,
    end: str | None = None,
    end_before: str | None = None,
    form: str | None = None,
    fy: int | str | None = None,
    fp: str | None = None,
    varighed: str | None = None,
    rolle: str | None = None,
) -> dict:
    """Matcher ét modelfelt mod et strukturerede fakta-dokument.

    ``block`` (``fy``/``ytd_current``/``ytd_prior``/``balance``) eller ``period_type``
    vælger periodevokabularen; ``start``/``end``/``end_before``/``form``/``fy``/``fp``/
    ``varighed`` filtrerer eksplicit. ``end`` kræver en eksakt periode-/balancedato;
    ``end_before`` filtrerer til perioder/balancer, der slutter før datoen, og vælger
    ellers seneste periode før den. Instant-felter kræver en eksakt balancedato, når
    ``end`` er angivet; ``role="prior"`` vælger nærmeste tidligere dato relativt til
    den valgte balancedato. For samme koncept/periode/enhed vinder seneste ``filed``
    med ``accn`` som deterministisk tie-break; modstridende værdier med samme nøgle
    afvises. Sammensatte ``total_first_sum``-felter bruger total-tag først og ellers
    en proveniensbevarende sum af gensidigt udelukkende dele med samme periode, enhed
    og ``filed``/``accn``; manglende dele er aldrig nul. Dokumentet valideres
    selvstændigt (schema_version 1 samt status/koder jf. ``udtraek_status_kontrakt``)
    uden import af ``ingestion``.
    """
    if not _er_tal(model_value):
        raise ValueError(f"model_value for '{field}' skal være et endeligt tal.")
    model_value = float(model_value)
    if block is not None:
        if block in ("fy", "ytd_current", "ytd_prior"):
            if period_type is None:
                period_type = "duration"
        elif block == "balance":
            if period_type is None:
                period_type = "instant"
        else:
            raise ValueError(f"Ukendt block {block!r}; brug fy, ytd_current, ytd_prior eller balance.")
    if period_type is not None and period_type not in ("duration", "instant"):
        raise ValueError(f"Ukendt period_type {period_type!r}; brug 'duration' eller 'instant'.")
    if start is not None:
        _valider_iso_dato(start, navn="start")
    if end is not None:
        _valider_iso_dato(end, navn="end")
    if end_before is not None:
        _valider_iso_dato(end_before, navn="end_before")
    if varighed is not None:
        varighed = str(varighed).strip().upper()
        if varighed not in VARIGHED_INTERVALLER:
            raise ValueError(
                f"Ukendt varighed {varighed!r}; brug en af {sorted(VARIGHED_INTERVALLER)}."
            )
    if rolle is not None and rolle not in ("latest", "prior"):
        raise ValueError(f"Ukendt rolle {rolle!r}; brug 'latest' eller 'prior'.")

    fejl = dokument_fejl(document)
    if fejl:
        return {"status": STATUS_MANGLER, "grund": fejl}
    field_map = document["field_map"]
    refs = field_map.get(field)
    if not isinstance(refs, list) or not refs:
        return {
            "status": STATUS_MANGLER,
            "grund": f"feltet '{field}' er ikke mappet i dokumentets field_map.",
        }
    valgfri_nul = any(
        isinstance(ref, dict) and ref.get("valgfri_nul") is True for ref in refs
    )

    sidste_manglende_del: str | None = None
    # Uden eksakt ``end`` (typisk ytd_prior med ``end_before``) maa et aeldre tag ikke slaa
    # et nyere tag med samme varighed; vi samler ``ok``-kandidater og vaelger nyeste slutdato.
    vaelg_nyeste_periode = end is None and end_before is not None
    bedste_payload: dict | None = None
    bedste_slut: str = ""

    def _slutdato(item: dict) -> str:
        periode = item.get("periode")
        if isinstance(periode, dict) and isinstance(periode.get("end"), str):
            return periode["end"]
        faktum = item.get("faktum")
        if isinstance(faktum, dict) and isinstance(faktum.get("period_end"), str):
            return faktum["period_end"]
        if isinstance(item.get("period_end"), str):
            return item["period_end"]
        komponenter = item.get("komponenter") or item.get("dele") or []
        datoer = [k["period_end"] for k in komponenter if isinstance(k, dict) and isinstance(k.get("period_end"), str)]
        return max(datoer) if datoer else ""

    for ref in refs:
        if not isinstance(ref, dict):
            continue
        typ = ref.get("type")
        faelles = dict(
            period_type=period_type, rolle=rolle, start=start, end=end,
            end_before=end_before, form=form, fy=fy, fp=fp, varighed=varighed,
        )
        if typ == "total_first_sum":
            status, payload = _match_sum_ref(document, field, model_value, ref, **faelles)
        elif typ is None:
            status, payload = _match_simple_ref(document, field, model_value, ref, **faelles)
        else:
            return {
                "status": STATUS_MANGLER,
                "grund": f"field_map for '{field}' har en ukendt regeltype {typ!r}.",
            }
        if status == "ok":
            if not vaelg_nyeste_periode:
                return payload
            slut = _slutdato(payload)
            if bedste_payload is None or slut > bedste_slut:
                bedste_payload = payload
                bedste_slut = slut
            continue
        if status == "ingen":
            continue
        if status == "mangler_del":
            sidste_manglende_del = payload
            continue
        if status == "svagt":
            if vaelg_nyeste_periode and bedste_payload is not None:
                continue
            return {"status": STATUS_SVAGT, "grund": payload}
        if status == "mangler":
            if vaelg_nyeste_periode and bedste_payload is not None:
                continue
            return {"status": STATUS_MANGLER, "grund": payload}
    if bedste_payload is not None:
        return bedste_payload
    if sidste_manglende_del:
        return {"status": STATUS_MANGLER, "grund": sidste_manglende_del}
    if valgfri_nul:
        if model_value == 0:
            return {
                "status": STATUS_NUL_UDEN_POST,
                "grund": (
                    f"modellen har 0 for '{field}', og kilden har ingen post for perioden "
                    "(valgfri_nul)."
                ),
                "valgfri_nul": True,
                "kilde": _kilde_for_dokument(document),
            }
        return {
            "status": STATUS_MANGLER,
            "grund": (
                f"ingen XBRL-fakta for feltet '{field}' med de valgte periodefiltre; "
                f"valgfri_nul gælder kun modelværdi 0, men modellen har {model_value:g}."
            ),
            "valgfri_nul": True,
            "ingen_fakta": True,
        }
    return {
        "status": STATUS_MANGLER,
        "grund": f"ingen fakta matcher feltet '{field}' med de valgte periodefiltre.",
        "ingen_fakta": True,
    }


def match_felter(
    document: dict,
    vaerdier: dict[str, float | int],
    **filtre: Any,
) -> dict[str, dict]:
    """Matcher flere felter med samme filtre; returnerer ``{noegle: record}``.

    Filtrene (inkl. ``end_before``) sendes uændret til :func:`match_felt`. Når
    ``block`` er angivet, er nøglerne blokpræfixede (fx ``fy.revenue``), så
    resultatet kan lægges direkte i ``res["fields"]`` til ``receipt.kvittering``/
    ``klasse_bevis``; ellers bruges feltnavnet som nøgle.
    """
    block = filtre.get("block")
    praefiks = f"{block}." if isinstance(block, str) and block else ""
    return {
        f"{praefiks}{felt}": match_felt(document, felt, vaerdi, **filtre)
        for felt, vaerdi in vaerdier.items()
    }
