"""Tynd Streamlit-UI: XBRL + Valuation.

Vælger et af de medfølgende modeleksempler og viser kildeaudit og motor
uden netværk. Fanen "Hent XBRL fra SEC" kontakter kun SEC efter knaptryk.
"""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from audit.source_audit import audit, skriv_kvittering
from engine.pipeline import evaluate_model_file
from ingestion.facts import til_json
from ingestion.price_client import hent_seneste_kurs
from ingestion.sec_client import get_company_cik
from ingestion.xbrl_facts import hent_companyfacts, til_dokument

ROD = Path(__file__).resolve().parent
DAEKNINGS_KATEGORIER = ("mappede", "fallback", "svage", "valgfri_nul", "undtagelser", "mangler")


def _formater_tal(vaerdi) -> str:
    """Viser tal med tusindtal; ikke-numeriske værdier giver ``n/a``."""
    return f"{vaerdi:,.2f}" if isinstance(vaerdi, (int, float)) else "n/a"


def _vis_poster(overskrift: str, poster, vis) -> None:
    """Viser en liste af fejl eller advarsler, hvis den ikke er tom."""
    poster = list(poster or [])
    if poster:
        vis(f"**{overskrift}**\n\n" + "\n".join(f"- {p}" for p in poster))


def _modelmappe_for_ticker(ticker: str) -> Path:
    """Finder eksisterende eksempelmappe for ``ticker``; ellers ``examples/<TIC>``."""
    for model_sti in sorted((ROD / "examples").glob(f"*/model_{ticker}.json")):
        return model_sti.parent
    return ROD / "examples" / ticker


def _vis_motorresultat(motor_res: dict) -> None:
    """Viser beslutningskort, nøgletal og fejl/advarsler fra en motorkørsel."""
    gate = motor_res.get("gate") or {}
    metrics = motor_res.get("metrics") or {}
    kolonner = st.columns(4)
    kolonner[0].metric("Dom", gate.get("verdict", "n/a"))
    kolonner[1].metric("Rating-loft", gate.get("max_rating", "n/a"))
    kolonner[2].metric("Motorens beslutning", metrics.get("engine_decision", "n/a"))
    kolonner[3].metric("Central værdi", _formater_tal(metrics.get("vaerdi_central")))
    _vis_poster("Fejl fra motoren", gate.get("errors"), st.error)
    _vis_poster("Advarsler fra motoren", gate.get("warnings"), st.warning)
    noter = list(gate.get("notes") or [])
    if noter:
        with st.expander(f"Noter fra motoren ({len(noter)})"):
            st.markdown("\n".join(f"- {n}" for n in noter))


def _vis_eksempel(sti: Path) -> None:
    """Kører kildeaudit og motor på en model og viser dom, nøgletal og dækning."""
    ticker = sti.stem.removeprefix("model_")
    st.header(f"{ticker} — XBRL-audit og værdiansættelse")
    audit_res = motor_res = None
    try:
        audit_res = audit(str(sti))
    except Exception as exc:
        st.error(f"Kildeaudit fejlede: {exc}")
    try:
        motor_res = evaluate_model_file(str(sti))
    except Exception as exc:
        st.error(f"Motorkørsel fejlede: {exc}")

    if motor_res:
        _vis_motorresultat(motor_res)

    if audit_res:
        st.divider()
        st.subheader("Kildeaudit")
        st.caption(
            f"Model: {audit_res.get('model')} | {audit_res.get('confirmed', 0)} bekræftet / "
            f"{audit_res.get('weak', 0)} svag / {audit_res.get('checked', 0)} kontrolleret"
        )
        _vis_poster("Fejl fra kildeauditten", audit_res.get("errors"), st.error)
        _vis_poster("Advarsler fra kildeauditten", audit_res.get("warnings"), st.warning)

        fakta = audit_res.get("fakta") or {}
        daekning = fakta.get("daekning") or {}
        if daekning:
            st.subheader("XBRL-dækning")
            st.caption(
                f"Faktafil: {fakta.get('fil')} | {fakta.get('facts', 0)} fakta | "
                f"schema {fakta.get('schema_version')}"
            )
            for start in range(0, len(DAEKNINGS_KATEGORIER), 3):
                række = st.columns(3)
                for kolonne, kategori in zip(række, DAEKNINGS_KATEGORIER[start:start + 3]):
                    poster = daekning.get(kategori) or []
                    kolonne.metric(kategori, len(poster))
            with st.expander("Vis dækning pr. kategori"):
                for kategori in DAEKNINGS_KATEGORIER:
                    poster = list(daekning.get(kategori) or [])
                    st.markdown(f"**{kategori} ({len(poster)})**")
                    if poster:
                        st.markdown("\n".join(f"- `{x}`" for x in poster))
            grunde = daekning.get("grunde") or {}
            if grunde:
                with st.expander(f"Grunde ({len(grunde)})"):
                    for noegle, grund in grunde.items():
                        st.markdown(f"- `{noegle}`: {grund}")


def _vis_sec_hentning() -> None:
    """Henter XBRL/kurs direkte til repoet og giver knapper til audit og motor."""
    st.subheader("Hent XBRL fra SEC EDGAR eller seneste kurs")
    st.write(
        "Filerne gemmes direkte i selskabets mappe under `examples/` og overskriver eventuelle "
        "gamle filer. Netværk bruges kun, når du trykker på hente-knapperne."
    )
    ticker = st.text_input("Ticker", key="xbrl_ticker", help="Fx MSFT eller NVDA").strip().upper()
    col_xbrl, col_kurs = st.columns(2)
    hent_xbrl_klik = col_xbrl.button("Hent companyfacts", key="xbrl_hent")
    hent_kurs_klik = col_kurs.button("Hent seneste kurs", key="kurs_hent")

    if hent_xbrl_klik:
        if not ticker:
            st.warning("Indtast en ticker.")
        else:
            try:
                with st.spinner(f"Henter XBRL for {ticker} fra SEC ..."):
                    cik, selskab = get_company_cik(ticker, verbose=False)
                    raw = hent_companyfacts(cik)
                    dokument = til_dokument(raw, ticker=ticker)
                    fakta_tekst = til_json(dokument)
                    mappe = _modelmappe_for_ticker(ticker)
                    mappe.mkdir(parents=True, exist_ok=True)
                    gemt_sti = mappe / f"fakta_{ticker}.json"
                    gemt_sti.write_text(fakta_tekst, encoding="utf-8")
            except Exception as exc:
                st.error(f"XBRL-hentning fejlede for {ticker}: {exc}")
            else:
                rel_sti = gemt_sti.relative_to(ROD)
                st.session_state["xbrl_resultat"] = {
                    "ticker": ticker,
                    "selskab": selskab,
                    "cik": cik,
                    "sti": str(rel_sti),
                    "fakta": len(dokument.get("facts") or []),
                    "mappede_felter": len(dokument.get("field_map") or {}),
                }
                st.success(f"Gemte {rel_sti} ({selskab}, CIK {cik}).")

    if hent_kurs_klik:
        if not ticker:
            st.warning("Indtast en ticker.")
        else:
            try:
                with st.spinner(f"Henter seneste kurs for {ticker} ..."):
                    kurs_data = hent_seneste_kurs(ticker)
                    kurs_tekst = json.dumps(kurs_data, indent=2, ensure_ascii=False) + "\n"
                    mappe = _modelmappe_for_ticker(ticker)
                    mappe.mkdir(parents=True, exist_ok=True)
                    gemt_sti = mappe / f"kurs_{ticker}.json"
                    gemt_sti.write_text(kurs_tekst, encoding="utf-8")
            except Exception as exc:
                st.error(f"Kurshentning fejlede for {ticker}: {exc}")
            else:
                rel_sti = gemt_sti.relative_to(ROD)
                st.session_state["kurs_resultat"] = {
                    **kurs_data,
                    "sti": str(rel_sti),
                }
                st.success(f"Gemte {rel_sti}: {kurs_data['kurs']:,.2f} ({kurs_data['dato']}).")

    st.divider()
    st.subheader("Kør kildeaudit og motor")
    col_audit, col_motor = st.columns(2)
    koer_audit_klik = col_audit.button("Kør kildeaudit (skriv kvittering)", key="koer_audit")
    koer_motor_klik = col_motor.button("Kør motor", key="koer_motor")

    if koer_audit_klik:
        if not ticker:
            st.warning("Indtast en ticker.")
        else:
            model_sti = _modelmappe_for_ticker(ticker) / f"model_{ticker}.json"
            if not model_sti.exists():
                st.error(f"Fandt ikke {model_sti.relative_to(ROD)} — kan ikke køre kildeaudit uden en modelfil.")
            else:
                try:
                    audit_res = audit(str(model_sti))
                    skriv_kvittering(str(model_sti), audit_res)
                except Exception as exc:
                    st.error(f"Kildeaudit fejlede: {exc}")
                else:
                    st.session_state["live_audit"] = audit_res
                    st.success(
                        f"Kildeaudit færdig for {ticker}: {audit_res.get('confirmed', 0)} bekræftet / "
                        f"{audit_res.get('weak', 0)} svag / {len(audit_res.get('errors') or [])} fejl. "
                        f"Kvittering skrevet til kilde_{ticker}.json."
                    )

    if koer_motor_klik:
        if not ticker:
            st.warning("Indtast en ticker.")
        else:
            model_sti = _modelmappe_for_ticker(ticker) / f"model_{ticker}.json"
            if not model_sti.exists():
                st.error(f"Fandt ikke {model_sti.relative_to(ROD)} — kan ikke køre motoren uden en modelfil.")
            else:
                try:
                    motor_res = evaluate_model_file(str(model_sti))
                except Exception as exc:
                    st.error(f"Motorkørsel fejlede: {exc}")
                else:
                    st.session_state["live_motor"] = motor_res

    live_motor = st.session_state.get("live_motor")
    if live_motor:
        _vis_motorresultat(live_motor)

    live_audit = st.session_state.get("live_audit")
    if live_audit:
        _vis_poster("Fejl fra kildeauditten", live_audit.get("errors"), st.error)
        _vis_poster("Advarsler fra kildeauditten", live_audit.get("warnings"), st.warning)

    resultat = st.session_state.get("xbrl_resultat")
    if resultat:
        st.divider()
        st.caption(f"Senest gemt XBRL: {resultat['sti']} ({resultat['selskab']}, CIK {resultat['cik']})")
        kolonner = st.columns(2)
        kolonner[0].metric("Fakta", resultat["fakta"])
        kolonner[1].metric("Mappede felter", resultat["mappede_felter"])

    kurs_resultat = st.session_state.get("kurs_resultat")
    if kurs_resultat:
        st.divider()
        st.caption(f"Senest gemt kurs: {kurs_resultat['sti']} ({kurs_resultat['kilde']})")
        kolonner = st.columns(3)
        kolonner[0].metric("Lukkekurs", _formater_tal(kurs_resultat.get("kurs")))
        kolonner[1].metric("Handelsdato", kurs_resultat.get("dato", "n/a"))
        kolonner[2].metric("Valuta", kurs_resultat.get("valuta", "n/a"))


def main() -> None:
    """Bygger sidens sidebar og de to faner."""
    st.set_page_config(page_title="XBRL + Valuation", page_icon="📈", layout="wide")
    st.title("📈 XBRL + Valuation")
    st.caption(
        "Deterministisk kildeaudit og værdiansættelse på SEC XBRL-companyfacts. "
        "De medfølgende eksempler kører helt offline."
    )
    modeller = sorted((ROD / "examples").glob("*/model_*.json"))
    valgmuligheder = {f"{p.parent.name} ({p.stem.removeprefix('model_')})": p for p in modeller}
    if not valgmuligheder:
        st.error("Ingen modeleksempler fundet under examples/.")
        return
    valg = st.sidebar.selectbox("Medfølgende eksempel", list(valgmuligheder))
    st.sidebar.caption("Valget kører audit og motor uden netværk.")
    fane_eksempel, fane_sec = st.tabs(["📊 Eksempel: XBRL + Valuation", "🌐 Hent XBRL fra SEC"])
    with fane_eksempel:
        _vis_eksempel(valgmuligheder[valg])
    with fane_sec:
        _vis_sec_hentning()


if __name__ == "__main__":
    main()
