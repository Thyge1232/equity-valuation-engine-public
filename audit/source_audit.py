#!/usr/bin/env python3
"""Kildekontrol: staar modellens tal paa den rigtige XBRL-fakta i den rigtige periode?
Belæg: bekræftet (XBRL-fact i perioden), svagt (tvetydig/afvigende), fejl (fact afviger).
Brug: python -m audit.source_audit <model_*.json> [--json ud.json] | --all <rod>"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re

from audit import evidence, facts_matcher, receipt  # noqa: F401
from audit.evidence import (
    ADS_KURS_STATUSER,
    ads_forhold,
    klasse_bevis_advarsel,
    kurs_advarsel,
    kurs_i_audit,
    kursnotering_advarsel,
    rod_aktieantal_kilde,
    svagt_advarsel,
)
# Kvittering, skrivning og arkiv re-eksporteres fra source_audit.
from audit.receipt import (  # noqa: F401
    KERNE_BANK,
    KILDEKLASSE_NAVN,
    filaftryk,
    kildeklasse,
    kildekontrol,
    klasse_bevis,
    kvittering,
    modelaftryk,
    raa_kilder,
    raw_aftryk,
    skriv_kvittering,
)

SOURCE_BLOCKS = ("fy", "ytd_current", "ytd_prior", "balance")
JUDGEMENT = {"period_end", "label", "had_goodwill_impairment", "fixed_costs_30_days"}

# Kendte XBRL-mappbare modelfelter. Saettet er statisk, saa audit ikke importerer ingestion;
# tests/test_fakta_integration.py sikrer, at det matcher ingestion.xbrl_facts.FELT_MAPPING.
KENDTE_XBRL_FELTER = frozenset({
    "accounts_payable", "accounts_receivable", "acquisitions", "buybacks", "capex",
    "cash_and_st_investments", "cfo", "cogs", "da", "diluted_shares", "dividends", "ebit",
    "ebt", "equity", "goodwill", "intangibles", "interest_income", "interest_paid",
    "inventory", "marketable_equity_securities", "nci_distributions", "net_income",
    "net_ppe_current", "net_ppe_prior", "noncontrolling_interests", "operating_leases",
    "pension_deficit", "preferred_stock", "revenue", "sbc", "share_tax_withholding",
    "shares_outstanding_current", "supplier_finance_programs", "tax", "total_debt",
    "weighted_average_diluted_shares",
})

# Eksplicit whitelist: kun sekundære balanceposter uden entydigt XBRL-tag må være
# valgfri_nul (model 0 + ingen post i kilden -> nul_uden_post; aldrig generel "manglende = 0").
VALGFRI_NUL_FELTER = frozenset({
    "pension_deficit", "preferred_stock", "supplier_finance_programs",
})


_YTD_VARIGHED = {
    "Q1": "3M", "Q2": "6M", "Q3": "9M", "Q4": "FY",
    "H1": "6M", "3M": "3M", "6M": "6M", "9M": "9M", "FY": "FY",
}


def ser_opdigtet_ud(v) -> bool:
    """True hvis tallet er et rundt tal (mindst 50 og deleligt med 50)."""
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    a = abs(v)
    return a >= 50 and a % 50 == 0


def _iso_dato(tekst):
    """Returnerer kanonisk ISO-dato (YYYY-MM-DD) eller None."""
    if not isinstance(tekst, str):
        return None
    try:
        import datetime
        dato = datetime.date.fromisoformat(tekst)
    except ValueError:
        return None
    return tekst if dato.isoformat() == tekst else None


def _varighed_fra_label(label):
    """Udleder 3M/6M/9M/FY fra en bloklabel, fx 'Q1 FY2027' eller '9M FY2026'."""
    if not isinstance(label, str):
        return None
    tekst = label.upper()
    m = re.search(r"(?<![A-Za-z0-9])(Q[1-4]|H1|3M|6M|9M)(?![A-Za-z0-9])", tekst)
    if m:
        return _YTD_VARIGHED[m.group(1)]
    if re.search(r"(?<![A-Za-z0-9])FY(?:\d{4})?(?![A-Za-z0-9])", tekst):
        return "FY"
    return None


def _label_slutdato(label):
    """Datoen i en label efter 'ended YYYY-MM-DD', eller None."""
    if not isinstance(label, str):
        return None
    m = re.search(r"ended\s+(\d{4}-\d{2}-\d{2})", label, re.IGNORECASE)
    return _iso_dato(m.group(1)) if m else None


def _fakta_periodefiltre(m: dict, block: str):
    """Periodefiltre til fakta-adapteren for én modelblok; None hvis de ikke kan udledes."""
    if block == "fy":
        b = m.get("fy")
        slut = _iso_dato(b.get("period_end")) if isinstance(b, dict) else None
        if slut is None:
            return None
        return {"block": "fy", "end": slut, "varighed": "FY"}
    if block == "balance":
        b = m.get("balance")
        slut = _iso_dato(b.get("period_end")) if isinstance(b, dict) else None
        if slut is None:
            return None
        return {"block": "balance", "end": slut}
    if block == "ytd_current":
        b = m.get("ytd_current")
        if not isinstance(b, dict):
            return None
        label = b.get("label")
        varighed = _varighed_fra_label(label)
        if varighed is None:
            return None
        slut = _label_slutdato(label)
        if slut is None:
            bal = m.get("balance")
            slut = _iso_dato(bal.get("period_end")) if isinstance(bal, dict) else None
        if slut is None:
            return None
        return {"block": "ytd_current", "end": slut, "varighed": varighed}
    if block == "ytd_prior":
        b = m.get("ytd_prior")
        if not isinstance(b, dict):
            return None
        label = b.get("label")
        varighed = _varighed_fra_label(label)
        if varighed is None:
            return None
        slut = _label_slutdato(label)
        if slut is not None:
            return {"block": "ytd_prior", "end": slut, "varighed": varighed}
        cur = _fakta_periodefiltre(m, "ytd_current")
        if not cur or "end" not in cur:
            return None
        return {"block": "ytd_prior", "end_before": cur["end"], "varighed": varighed}
    return None


def _fakta_sti(model_path: str, folder: str):
    """Auto-detekterer fakta_<TIC>.json ud fra model_<TIC>.json, hvis filen findes."""
    navn = os.path.basename(model_path)
    if navn.startswith("model_") and navn.endswith(".json"):
        tic = navn[len("model_"):-len(".json")]
        if tic:
            kandidat = os.path.join(folder, f"fakta_{tic}.json")
            if os.path.isfile(kandidat):
                return kandidat
    return None


def _laes_xbrl_exceptions(m: dict, res: dict) -> dict[tuple[str, str], tuple[str, str]]:
    """Læser og validerer model-JSON'ens data-drevne ``xbrl_exceptions`` fail-closed.

    Kun ``{"<blok>.<felt>": {"reason": <ikke-tom tekst>, "period_end": <ISO-dato>}}``
    med blok i ``SOURCE_BLOCKS`` accepteres. Ugyldige entries ignoreres med en note,
    så de aldrig kan undertrykke et ``[XBRL-krav]``.
    """
    raw = m.get("xbrl_exceptions")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        res["notes"].append("xbrl_exceptions: skal være et objekt - ignoreret.")
        return {}
    ud: dict[tuple[str, str], tuple[str, str]] = {}
    for noegle, vaerdi in raw.items():
        if not isinstance(noegle, str) or "." not in noegle:
            res["notes"].append(
                f"xbrl_exceptions: ugyldig nøgle {noegle!r} - ignoreret.")
            continue
        blok, felt = noegle.split(".", 1)
        if blok not in SOURCE_BLOCKS or not felt.strip():
            res["notes"].append(
                f"xbrl_exceptions: ukendt blok/felt i nøglen {noegle!r} - ignoreret.")
            continue
        if felt not in KENDTE_XBRL_FELTER:
            res["notes"].append(
                f"xbrl_exceptions: '{felt}' er ikke et kendt XBRL-mappet felt "
                f"({noegle!r}) - ignoreret.")
            continue
        if not isinstance(vaerdi, dict):
            res["notes"].append(
                f"xbrl_exceptions['{noegle}']: skal være et objekt - ignoreret.")
            continue
        ukendte = sorted(set(vaerdi) - {"reason", "period_end"})
        if ukendte:
            res["notes"].append(
                f"xbrl_exceptions['{noegle}']: ukendte felter {', '.join(ukendte)} - ignoreret.")
            continue
        reason = vaerdi.get("reason")
        period_end = vaerdi.get("period_end")
        if not isinstance(reason, str) or not reason.strip():
            res["notes"].append(
                f"xbrl_exceptions['{noegle}']: 'reason' skal være en ikke-tom tekst - ignoreret.")
            continue
        if not isinstance(period_end, str) or _iso_dato(period_end) is None:
            res["notes"].append(
                f"xbrl_exceptions['{noegle}']: 'period_end' skal være en gyldig ISO-dato - ignoreret.")
            continue
        ud[(blok, felt)] = (reason.strip(), period_end)
    return ud


def _laes_fakta(model_path: str, folder: str, res: dict, fakta_fil: str | None):
    """Indlæser og validerer fakta-JSON; returnerer (dokument, filnavn) eller None.

    En eksplicit faktafil skal ligge i modelmappen, så ``skriv_kvittering`` kan
    hashe den under samme navn som ``res["filings"]`` peger på.
    """
    if fakta_fil is None:
        sti = _fakta_sti(model_path, folder)
        if sti is None:
            return None
    else:
        sti = fakta_fil
        if not os.path.isfile(sti):
            res["errors"].append(
                f"[Fakta] Faktafilen '{fakta_fil}' findes ikke - ingen tal kan bekræftes.")
            return None
        if os.path.normcase(os.path.dirname(os.path.abspath(sti))) != \
                os.path.normcase(os.path.abspath(folder)):
            res["errors"].append(
                f"[Fakta] Faktafilen '{fakta_fil}' ligger uden for modelmappen - læg den i "
                "modelmappen (fx fakta_<TIC>.json), så kvitteringen kan hashe den.")
            return None
    navn = os.path.basename(sti)
    try:
        with open(sti, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError) as exc:
        res["errors"].append(
            f"[Fakta] Kan ikke læse faktafilen '{navn}': {exc} - ingen tal kan bekræftes.")
        return None
    fejl = facts_matcher.dokument_fejl(doc)
    if fejl:
        res["errors"].append(
            f"[Fakta] Ugyldigt fakta-dokument '{navn}': {fejl} - ingen tal kan bekræftes.")
        return None
    return doc, navn


def audit(model_path: str, fakta_fil: str | None = None, kraev_xbrl: bool = False) -> dict:
    """Efterprøver modellens tal mod en gyldig XBRL-faktafil i modelmappen.

    Auto-detekterer ``fakta_<TIC>.json`` ud fra ``model_<TIC>.json``; en eksplicit
    ``fakta_fil`` skal ligge i modelmappen, så kvitteringen kan hashe den. En
    gyldig faktafil bruges som eneste kilde pr. felt. Uden en gyldig faktafil
    bekræftes intet: audit returnerer fail-closed med en advarsel (og
    ``[Fakta]``/``[XBRL-krav]``-fejl hvor det er relevant) uden at læse felter.
    Med ``kraev_xbrl=True`` kræves en gyldig faktafil, og kendte XBRL-mappede
    felter uden XBRL-bevis giver en synlig ``[XBRL-krav]``-fejl.
    """
    folder = os.path.dirname(os.path.abspath(model_path))
    with open(model_path, encoding="utf-8") as fh:
        m = json.load(fh)
    res = {"model": os.path.basename(model_path), "filings": [], "checked": 0, "confirmed": 0, "weak": 0,
           "found": 0, "unproven_column": 0, "no_source": 0, "zero_no_line": 0, "round_suspects": 0,
           "errors": [], "warnings": [], "notes": [],
           "scales": {}, "fields": {}}
    _xbrl_exceptions = _laes_xbrl_exceptions(m, res)

    # Valider faktafilen tidligt, så fejl i en eksplicit --fakta altid rapporteres.
    fakta_laesning = _laes_fakta(model_path, folder, res, fakta_fil)
    fakta_dok, fakta_navn = fakta_laesning if fakta_laesning else (None, None)
    if not fakta_dok:
        if kraev_xbrl:
            res["errors"].append(
                "[XBRL-krav] --kraev-xbrl kræver en gyldig faktafil, men der blev ikke "
                "fundet nogen; kendte XBRL-mappede felter kan ikke godkendes uden XBRL-fakta.")
        res["warnings"].append(
            "Ingen gyldig XBRL-faktafil i mappen - modellens tal kan ikke efterprøves mod en kilde.")
        kurs_i_audit(res, m, model_path)
        return res

    res["filings"].append(fakta_navn)
    res["fakta"] = {
        "fil": fakta_navn,
        "schema_version": fakta_dok.get("schema_version"),
        "facts": len(fakta_dok.get("facts") or []),
        "daekning": {
            "mappede": [], "fallback": [], "svage": [], "mangler": [],
            "valgfri_nul": [], "undtagelser": [], "grunde": {},
        },
    }
    _daekning = res["fakta"]["daekning"]

    def _noter_daekning(block, k, gruppe, grund=None):
        """Noterer i res['fakta']['daekning'] hvordan et blokfelt blev daekket."""
        if block not in SOURCE_BLOCKS:
            return
        noegle = f"{block}.{k}"
        if noegle not in _daekning[gruppe]:
            _daekning[gruppe].append(noegle)
        if grund:
            _daekning["grunde"][noegle] = grund

    # Spor II (bank) har ingen SOURCE_BLOCKS - felterne staar fladt i roden. Pseudo-blokken 'bank'
    # laaner de tre PENGE-felter ind i samme form, saa resten af maskineriet kan genbruges uaendret.
    bloklist = list(SOURCE_BLOCKS) + (["bank"] if m.get("track") == "II" else [])
    # Motorens divisor 'diluted_shares' i RODEN gaelder alle spor; Spor II daekkes som
    # 'bank.diluted_shares', saa kun Spor I maa laane roden ind her (ellers dobbelttaelles den).
    if m.get("track") == "II":
        _rod_blok = None
    else:
        _rod_blok = rod_aktieantal_kilde(m)
        _rod_vaerdi = m.get("diluted_shares")
        if _rod_blok is None and isinstance(_rod_vaerdi, (int, float)) \
                and not isinstance(_rod_vaerdi, bool):
            for _kandidat in ("ytd_current", "fy"):
                if not isinstance(m.get(_kandidat), dict):
                    continue
                _filtre = _fakta_periodefiltre(m, _kandidat)
                if not _filtre:
                    continue
                try:
                    _proeve = facts_matcher.match_felt(
                        fakta_dok, "diluted_shares", float(_rod_vaerdi), **_filtre)
                except (TypeError, ValueError):
                    _proeve = None
                if isinstance(_proeve, dict) and _proeve.get("status") == "bekraeftet" \
                        and _proeve.get("kolonne_bevist") is not False:
                    _rod_blok = _kandidat
                    break
    for block in bloklist:
        if block == "bank":
            b = {k: m[k] for k in KERNE_BANK
                 if isinstance(m.get(k), (int, float)) and not isinstance(m.get(k), bool)}
        else:
            b = m.get(block)
        if not isinstance(b, dict):
            continue
        if block == _rod_blok and isinstance(m.get("diluted_shares"), (int, float)) \
                and not isinstance(m.get("diluted_shares"), bool):
            b = dict(b)
            b["diluted_shares"] = m["diluted_shares"] / (ads_forhold(m) or 1.0)
        fakta_filtre = _fakta_periodefiltre(m, block) if block in SOURCE_BLOCKS else None
        fakta_field_map = (fakta_dok.get("field_map") if isinstance(fakta_dok, dict) else None) or {}
        if not fakta_filtre:
            if block == "bank":
                _besk = "XBRL-fakta dækker ikke Spor II-blokken 'bank'."
            else:
                _besk = "der kan ikke udledes gyldige XBRL-periodefiltre for blokken."
            res["warnings"].append(
                f"Blokken '{block}' kan ikke efterprøves: {_besk} "
                f"{len(b) - len([k for k in b if k in JUDGEMENT])} tal i blokken står uden kilde.")
            for k, v in b.items():
                if k in JUDGEMENT or not isinstance(v, (int, float)) or isinstance(v, bool):
                    continue
                res["checked"] += 1
                _rec = {"status": "ingen_kilde"}
                _mappet = block in SOURCE_BLOCKS and (
                    k in KENDTE_XBRL_FELTER
                    or (isinstance(fakta_field_map.get(k), list) and bool(fakta_field_map.get(k)))
                )
                if kraev_xbrl and _mappet:
                    _grund = "XBRL-fakta kunne ikke periodefiltreres for blokken."
                    _rec = {
                        "status": facts_matcher.STATUS_MANGLER,
                        "grund": _grund,
                        "xbrl_krav": (
                            f"[XBRL-krav] '{block}.{k}' = {float(v):,.2f}: feltet er kendt "
                            f"XBRL-mappet, men XBRL gav 'mangler' ({_grund}) - der findes "
                            "ingen anden kilde."),
                    }
                    res["errors"].append(_rec["xbrl_krav"])
                else:
                    res["no_source"] += 1
                res["fields"][f"{block}.{k}"] = _rec
                if _rec.get("xbrl_krav"):
                    _noter_daekning(
                        block, k, "mangler",
                        f"XBRL-fakta er 'mangler' ({_grund}); ingen anden kilde.")
                else:
                    _noter_daekning(block, k, "mangler", _rec.get("grund") or "ingen kilde")
            continue
        for k, v in b.items():
            if k in JUDGEMENT or not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            _r_fakta = None
            if fakta_filtre:
                _fakta_k = fakta_filtre
                if k == "net_ppe_prior" and isinstance(m.get("fy"), dict):
                    _fy_slut = _iso_dato(m["fy"].get("period_end"))
                    if _fy_slut:
                        _fakta_k = {**fakta_filtre, "end": _fy_slut}
                _rolle_kw = {"rolle": "latest"} if _fakta_k is not fakta_filtre else {}
                try:
                    _r_fakta = facts_matcher.match_felt(fakta_dok, k, float(v), **_fakta_k, **_rolle_kw)
                except (TypeError, ValueError):
                    _r_fakta = None
                if (_r_fakta and k == "weighted_average_diluted_shares"
                        and _r_fakta.get("status") != facts_matcher.STATUS_BEKRAEFTET
                        and ads_forhold(m)):
                    try:
                        _r_ads_fakta = facts_matcher.match_felt(
                            fakta_dok, k, float(v) / ads_forhold(m), **_fakta_k, **_rolle_kw)
                    except (TypeError, ValueError):
                        _r_ads_fakta = None
                    if _r_ads_fakta and _r_ads_fakta.get("status") in (
                            facts_matcher.STATUS_BEKRAEFTET, facts_matcher.STATUS_FORKERT_VAERDI):
                        _r_ads_fakta["ads_forhold"] = ads_forhold(m)
                        _r_fakta = _r_ads_fakta
            _mappet = block in SOURCE_BLOCKS and (
                k in KENDTE_XBRL_FELTER
                or (isinstance(fakta_field_map.get(k), list) and bool(fakta_field_map.get(k)))
            )
            _er_valgfri_nul = block == "balance" and k in VALGFRI_NUL_FELTER
            _undtagelse = None
            _undtagelse_post = _xbrl_exceptions.get((block, k))
            if _undtagelse_post is not None:
                _blok_slut = ((fakta_filtre or {}).get("end")
                              if isinstance(fakta_filtre, dict) else None)
                if isinstance(_blok_slut, str) and _undtagelse_post[1] == _blok_slut:
                    _undtagelse = _undtagelse_post[0]
                elif fakta_filtre is not None:
                    res["notes"].append(
                        f"'{block}.{k}': xbrl_exceptions er forældet (period_end "
                        f"{_undtagelse_post[1]} != {_blok_slut or 'ukendt'}) - ignoreret.")
            # Statiske sæt har veto: en muteret faktafil kan ikke gøre andre felter valgfri-nul
            # eller gøre en ukendt mangel til en dokumenteret undtagelse.
            if (isinstance(_r_fakta, dict)
                    and _r_fakta.get("status") == facts_matcher.STATUS_NUL_UDEN_POST
                    and not _er_valgfri_nul):
                _r_fakta = {
                    "status": facts_matcher.STATUS_MANGLER,
                    "grund": (
                        f"uautoriseret nul_uden_post for '{k}': feltet er ikke et "
                        "valgfri_nul-felt i den statiske mapping."
                    ),
                }
            _nul_uden_post = (
                isinstance(_r_fakta, dict)
                and _r_fakta.get("status") == facts_matcher.STATUS_NUL_UDEN_POST
                and _er_valgfri_nul
            )
            _dok_undtagelse = (
                isinstance(_r_fakta, dict)
                and _r_fakta.get("status") == facts_matcher.STATUS_MANGLER
                and bool(_r_fakta.get("ingen_fakta"))
                and _undtagelse is not None
            )
            _decisive = bool(_r_fakta) and _r_fakta.get("status") in (
                facts_matcher.STATUS_BEKRAEFTET, facts_matcher.STATUS_FORKERT_VAERDI)
            raa = None
            if _decisive:
                raa = _r_fakta
                _noter_daekning(block, k, "mappede")
            elif _nul_uden_post:
                raa = _r_fakta
                _noter_daekning(
                    block, k, "valgfri_nul",
                    _r_fakta.get("grund")
                    or "modellen har 0, og kilden har ingen post (valgfri_nul).")
            elif _dok_undtagelse:
                # Aktiv, data-drevet undtagelse: feltet forbliver ubevist og uden anden kilde.
                _rec = dict(_r_fakta)
                _rec["status"] = facts_matcher.STATUS_MANGLER
                _rec["dokumenteret_undtagelse"] = True
                _rec["undtagelse"] = _undtagelse
                _rec["grund"] = (
                    f"dokumenteret undtagelse for '{k}' uden XBRL-fakta for perioden: "
                    f"{_undtagelse}"
                )
                raa = _rec
                _noter_daekning(
                    block, k, "undtagelser",
                    f"dokumenteret undtagelse ({_undtagelse}); "
                    "XBRL-fakta er 'mangler'; ingen anden kilde.")
            elif kraev_xbrl and _mappet:
                if isinstance(_r_fakta, dict):
                    _grund = (_r_fakta.get("grund")
                              or "ingen XBRL-fakta for feltet med de valgte periodefiltre.")
                    _status = _r_fakta.get("status") or facts_matcher.STATUS_MANGLER
                else:
                    _status = facts_matcher.STATUS_MANGLER
                    _grund = "ingen XBRL-fakta for feltet med de valgte periodefiltre."
                _rec = dict(_r_fakta) if isinstance(_r_fakta, dict) else {"status": facts_matcher.STATUS_MANGLER}
                _rec["status"] = _status
                _rec["grund"] = _grund
                _rec["xbrl_krav"] = (
                    f"[XBRL-krav] '{block}.{k}' = {float(v):,.2f}: feltet er kendt XBRL-mappet, "
                    f"men XBRL gav '{_status}' ({_grund}) - der findes ingen anden kilde.")
                raa = _rec
                _gruppe = "svage" if _status == facts_matcher.STATUS_SVAGT else "mangler"
                _noter_daekning(
                    block, k, _gruppe,
                    f"XBRL-fakta er '{_status}' ({_grund}); ingen anden kilde.")
            elif _mappet:
                _rec = dict(_r_fakta) if isinstance(_r_fakta, dict) else {
                    "status": facts_matcher.STATUS_MANGLER,
                    "grund": "ingen XBRL-fakta for feltet med de valgte periodefiltre.",
                }
                raa = _rec
                _status = _rec.get("status") or facts_matcher.STATUS_MANGLER
                _grund = _rec.get("grund") or "ingen XBRL-fakta for feltet."
                _gruppe = "svage" if _status == facts_matcher.STATUS_SVAGT else "mangler"
                _noter_daekning(
                    block, k, _gruppe,
                    f"XBRL-fakta er '{_status}' ({_grund}); ingen anden kilde.")
            else:
                raa = {"status": "ingen_kilde"}
                _noter_daekning(
                    block, k, "mangler",
                    "ikke mappet i faktafilen og ingen XBRL-fakta.")
            res["checked"] += 1
            r = raa
            res["fields"][f"{block}.{k}"] = r
            st = r["status"]
            if st == "ingen_kilde":
                res["no_source"] += 1
                continue
            if st == "bekraeftet":
                res["confirmed"] += 1
                res["found"] += 1
                if r.get("kolonne_bevist") is False:
                    res["unproven_column"] += 1
                if r.get("skala") and r["skala"] != "nul":
                    res["scales"][r["skala"]] = res["scales"].get(r["skala"], 0) + 1
            elif st == "nul_uden_post":
                res["zero_no_line"] = res.get("zero_no_line", 0) + 1
            elif st == "svagt":
                res["weak"] += 1
                res["found"] += 1
                if ser_opdigtet_ud(v):
                    r["ser_opdigtet_ud"] = True
                    res["round_suspects"] = res.get("round_suspects", 0) + 1
                if r.get("xbrl_krav"):
                    res["errors"].append(r["xbrl_krav"])
            else:
                if st == "mangler" and ser_opdigtet_ud(v):
                    r["ser_opdigtet_ud"] = True
                    res["round_suspects"] = res.get("round_suspects", 0) + 1
                if r.get("xbrl_krav"):
                    res["errors"].append(r["xbrl_krav"])
                    continue
                if st == "mangler" and r.get("dokumenteret_undtagelse"):
                    res["notes"].append(
                        f"'{block}.{k}': dokumenteret undtagelse uden XBRL-fakta "
                        f"({r.get('undtagelse')}) - tælles ikke som ukendt mangel.")
                    continue
                er_faktum = bool(r.get("taxonomy") or r.get("concept"))
                where = (f" ('{r.get('concept')}' i {r.get('taxonomy')})"
                         if er_faktum and r.get("concept") else "")
                hint = ""
                if er_faktum and r.get("burde_vaere") is not None:
                    hint = (f" Faktum siger {r['burde_vaere']:,.1f} "
                            "i den periode, blokken dækker.")
                if st == "forkert_vaerdi":
                    if er_faktum:
                        res["errors"].append(
                            f"'{block}.{k}' = {v:,.2f} matcher ikke kildens faktum{where}.{hint}")
                    else:
                        res["errors"].append(
                            f"'{block}.{k}' = {v:,.2f} kunne ikke bekræftes af XBRL-fakta ({st}).")
                elif st == "mangler":
                    res["errors"].append(
                        f"'{block}.{k}' = {v:,.2f} kunne ikke bekræftes af XBRL-fakta ({st})"
                        + (f": {r['grund']}" if r.get("grund") else "."))
                else:
                    res["errors"].append(
                        f"'{block}.{k}' = {v:,.2f} kunne ikke bekræftes af XBRL-fakta ({st}).")

    if m.get("track") != "II" and "rod.diluted_shares" not in res["fields"]:
        _forhold = ads_forhold(m)
        _ds_ads = m.get("diluted_shares")
        if _forhold and _rod_blok is None \
                and isinstance(_ds_ads, (int, float)) and not isinstance(_ds_ads, bool):
            _ord = float(_ds_ads) / _forhold
            for _blok_navn in ("ytd_current", "fy"):
                _filtre = _fakta_periodefiltre(m, _blok_navn)
                if not _filtre:
                    continue
                try:
                    _raa = facts_matcher.match_felt(
                        fakta_dok, "diluted_shares", _ord, **_filtre)
                except (TypeError, ValueError):
                    _raa = None
                if not (isinstance(_raa, dict) and _raa.get("status") == "bekraeftet"
                        and _raa.get("kolonne_bevist") is not False):
                    continue
                res["checked"] += 1
                res["confirmed"] += 1
                res["found"] += 1
                if _raa.get("skala") and _raa["skala"] != "nul":
                    res["scales"][_raa["skala"]] = res["scales"].get(_raa["skala"], 0) + 1
                _rec = dict(_raa)
                _rec["ads_forhold"] = _forhold
                _rec["ordinaere_aktier"] = round(_ord, 6)
                _rec["bevist_via_erklaret_ads_forhold"] = (
                    f"Roden {_ds_ads:,.4f} mio. ADS er bevist som filingens ORDINAERE raekke "
                    f"{_ord:,.4f} mio. gange det erklaerede ADS-forhold {_forhold:g} "
                    f"(1 ordinaer aktie = {_forhold:g} ADS).")
                res["fields"]["rod.diluted_shares"] = _rec
                res["ads_forhold_benyttet"] = {
                    "felt": "rod.diluted_shares", "forhold": _forhold,
                    "ordinaere_aktier_i_filingen": round(_ord, 6), "blok": _blok_navn,
                    "kilde": _raa.get("kilde"), "koncept": _raa.get("concept"),
                    "skala": _raa.get("skala"), "accn": _raa.get("accn"),
                    "periode": _raa.get("periode"),
                }
                res["notes"].append(
                    f"'diluted_shares' i modellens rod ({_ds_ads:,.4f}) er bevist via det "
                    f"ERKLAEREDE ADS-forhold {_forhold:g}: XBRL-faktaet "
                    f"'{_raa.get('concept')}' ({_raa.get('kilde')}) opgoer {_ord:,.4f} mio. "
                    f"ordinaere aktier, og {_ord:,.4f} x {_forhold:g} = {_ds_ads:,.4f}.")
                break

    if m.get("track") != "II" and "rod.diluted_shares" not in res["fields"]:
        _ds = m.get("diluted_shares")
        if isinstance(_ds, (int, float)) and not isinstance(_ds, bool) and _rod_blok in (None, "ttm"):
            res["checked"] += 1
            res["no_source"] += 1
            if _rod_blok is None:
                _grund = ("ingen af blokkene 'ytd_current', 'fy' eller 'ttm' har et vejet "
                          "gennemsnit af udvandede aktier at spore roden til")
            else:
                _grund = ("kilden er 'ttm' - en beregnet blok (summeret over flere filinger), "
                          "ikke en enkelt XBRL-fact")
            res["fields"]["rod.diluted_shares"] = {"status": "ingen_kilde"}
            res["warnings"].append(
                f"'diluted_shares' i modellens rod ({_ds:,.1f}) - motorens divisor for hver "
                f"vaerdi pr. aktie - kan ikke efterproeves mod en XBRL-fakta: {_grund}.")

    # En kontrol, der intet har kontrolleret, maa aldrig se ud som en godkendelse.
    if not res["checked"]:
        res["warnings"].append("Ingen tal blev efterprøvet: modellen har ingen af blokkene "
                               f"{', '.join(SOURCE_BLOCKS)}. Bank- og REIT-modeller (Spor II/III) bruger "
                               "andre felter, og de skal afstemmes mod regnskabet i hånden.")
    if res["round_suspects"] >= 3:
        res["warnings"].append(
            f"{res['round_suspects']} af de tal, der ikke kunne bekræftes, er delelige med 50 "
            f"(fx 3.100, 250, 3.600). Rigtige regnskabstal rammer sjældent et helt halvhundrede - "
            "de er sandsynligvis sat i hånden og ikke skrevet af fra regnskabet.")
    efterproevelige = res["checked"] - res["zero_no_line"]
    _svagt_adv = svagt_advarsel(res)
    if _svagt_adv:
        res["warnings"].append(_svagt_adv)
    if res["unproven_column"] > res["checked"] * 0.25 if res["checked"] else False:
        res["warnings"].append(
            f"{res['unproven_column']} af {res['confirmed']} bekræftede tal står på den rigtige linje, men "
            "tabellen har ingen periodeoverskrift, så det er ikke bevist, at kolonnen er den rigtige periode. "
            "Et tal fra sidste år ville se rigtigt ud her.")
    if efterproevelige and res["confirmed"] / efterproevelige < 0.5:
        res["warnings"].append(f"Kun {res['confirmed']} af {efterproevelige} tal kunne bekræftes på den rigtige "
                               "linje. Enten er kilden et uddrag, eller også er modellen skrevet af "
                               "på noget andet end regnskabet.")
    for _gruppe in (
        "mappede", "fallback", "svage", "mangler", "valgfri_nul", "undtagelser",
    ):
        _daekning[_gruppe].sort()
    _daekning["grunde"] = dict(sorted(_daekning["grunde"].items()))
    if fakta_navn and fakta_navn not in res["filings"]:
        res["filings"].append(fakta_navn)
    kurs_i_audit(res, m, model_path)
    return res


def main(argv=None) -> int:
    """CLI: kører kildekontrollen for én eller flere modeller og skriver kvitteringer."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model", nargs="?")
    ap.add_argument("--all", metavar="ROD")
    ap.add_argument("--json")
    ap.add_argument("--no-write", "--tjek", dest="no_write", action="store_true",
                    help="koer kontrollen uden at skrive/overskrive kilde_*.json")
    ap.add_argument("--fakta", metavar="FIL",
                    help="eksplicit fakta-JSON i modelmappen; ellers ledes der efter fakta_<TIC>.json i modelmappen")
    ap.add_argument("--kraev-xbrl", action="store_true",
                    help="kraev en gyldig faktafil; kendte XBRL-mappede felter uden XBRL-bevis er en fejl")
    a = ap.parse_args(argv)
    if a.all and a.fakta:
        ap.error("--all og --fakta kan ikke kombineres; læg fakta_<TIC>.json i modelmapperne i stedet.")
    files = ([f for f in sorted(glob.glob(os.path.join(a.all, "examples", "*", "model_*.json")))]
             if a.all else ([a.model] if a.model else []))
    if not files:
        ap.error("angiv en modelfil eller --all <rod>")
    out, bad = [], 0
    klasse_i_alt = {"A": [0, 0], "B": [0, 0]}
    klasse_c_i_alt = 0
    klasse_advarsler = 0
    _kurs_tal = {}
    for f in files:
        r = audit(f, fakta_fil=a.fakta, kraev_xbrl=a.kraev_xbrl)
        out.append(r)
        with open(f, encoding="utf-8") as fh:
            _m = json.load(fh)
        _kn_adv = kursnotering_advarsel(_m)
        if _kn_adv:
            r["errors"].append(_kn_adv)
        r["kildeklasser"] = klasse_bevis(r, _m)
        _a_felter = 0
        for _adv in klasse_bevis_advarsel(r, r["kildeklasser"]):
            r["warnings"].append(_adv)
            _a_felter += 1
        if _a_felter:
            klasse_advarsler += 1
        _kurs = r.get("kurs") or {}
        _kadv = kurs_advarsel(_m, _kurs)
        if _kadv:
            r["warnings"].append(_kadv)
        _kurs_tal[_kurs.get("status", "ukendt")] = _kurs_tal.get(_kurs.get("status", "ukendt"), 0) + 1
        for _k in ("A", "B"):
            _kk = r["kildeklasser"]["klasser"][_k]
            klasse_i_alt[_k][0] += _kk["beviste"]
            klasse_i_alt[_k][1] += _kk["felter"]
        klasse_c_i_alt += r["kildeklasser"]["klasser"]["C"]["felter"]
        if not a.no_write:
            skriv_kvittering(f, r)
        bad += bool(r["errors"])
        mark = "FEJL" if r["errors"] else ("adv." if r["warnings"] else "OK  ")
        print(f"[{mark}] {r['model'][:26]:26s} {r['confirmed']:3d} bekræftet / {r['weak']:3d} svagt / "
              f"{r.get('no_source', 0):3d} uden kilde / {r['checked']:3d} i alt "
              f"({r.get('unproven_column', 0)} heraf uden kolonnebevis)   "
              f"{'; '.join(r['filings'])[:30]}")
        for e in r["errors"]:
            print(f"        ⛔ {e}")
        for w in r["warnings"]:
            print(f"        ⚠️  {w}")
    print(f"\n-> {len(files) - bad} af {len(files)} modeller stemmer med deres XBRL-fakta")
    for _k in ("A", "B"):
        _b, _i = klasse_i_alt[_k]
        _p = f"{_b / _i:.1%}" if _i else "-"
        print(f"   Klasse {_k} ({KILDEKLASSE_NAVN[_k].split(' - ')[1]}): "
              f"{_b} af {_i} bevist ({_p})")
    print(f"   Klasse C (kraever metode og begrundelse, ikke bevis): "
          f"{klasse_c_i_alt} felter i alt i de {len(files)} modeller - de taelles ikke som "
          f"beviste eller ubeviste")
    print("   A-felter uden bevis: " + (f"{klasse_advarsler} af {len(files)} modeller"
                                         if klasse_advarsler else "ingen"))
    _k_bek = _kurs_tal.get("bekraeftet", 0)
    _k_kvit = len(files) - _kurs_tal.get("ingen_kvittering", 0)
    print(f"   Kursen (klasse A, kontrolleret i tre trin - kilde, dato, tolerance): "
          f"{_k_bek} af {len(files)} bekraeftet, {_k_kvit} med en kvittering")
    for _s in ("ingen_kvittering", "ubrugelig_kvittering", "ingen_kilde", "mangler",
               "dato_ikke_handelsdag", "dato_ukendt", "dato_for_gammel", "kurs_afviger") + ADS_KURS_STATUSER:
        if _kurs_tal.get(_s):
            print(f"      - {_s}: {_kurs_tal[_s]}")
    if a.json:
        # Medtag et aftryk af hver modelfil i JSON-revisionen.
        for r, f in zip(out, files):
            r["model_sha256"] = modelaftryk(f)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
