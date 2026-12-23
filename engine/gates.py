"""Porte og beslutning: kildekrav, kvitteringskontrol, rating-loft, købs-/salgsbeslutning og veto.
Input er model, kvittering og metrics; output er dom, beslutning og advarsler."""
from __future__ import annotations

import json
import os
import re
from datetime import date

from engine.config import (
    BUY_RATINGS, ENGINE_RETNING, ENGINE_SPAERRET, KILDEKONSISTENS_TOLERANCE, KILDEKONTROL_FORMAT,
    KILDEKONTROL_SKEMA, KILDEKRAV_FOR_KOEB, KVITTERING_SKEMA_KRAEVET, LOFT_RANG, POLICY,
    RENTEBETYDNING_GRAENSE, _INGEN_KVITTERING, mindste_mos, normaliser_rating, num, taksonomi
)
from engine.estimates import SKOEN_GRUPPER


KATEGORI_MAERKER = (("politik_risiko", "[Politik]"), ("politik_risiko", "[MoS]"),
                    ("politik_risiko", "[Købspåstand]"), ("data_kilde", "[Kildedækning]"))


FEJLKLASSER = {
    "VALIDITY": {"spaerrende": True, "kan_dispenseres": False,
                 "regel": "model eller data er ugyldig - SKAL kunne spaerre beslutningen; en "
                          "salgsdom paa et ugyldigt grundlag er ogsaa ubaerbar"},
    "BUY_CLAIM": {"spaerrende": False, "kan_dispenseres": True,
                  "regel": "findes kun, fordi nogen har erklaeret et koeb - MAAL IKKE spaerre "
                           "– ellers bestemmer analytikerens ord motorens svar"},
    "POLICY": {"spaerrende": True, "kan_dispenseres": True,
               "regel": "husets politik - spaerrer, men IC kan dispensere"},
    "ECONOMIC": {"spaerrende": True, "kan_dispenseres": False,
                 "regel": "oekonomien selv - spaerrer; det er husets salgsside"},
    "IKKE_PORT": {"spaerrende": False, "kan_dispenseres": False,
                  "regel": "hjælpeklasse uden for porten; listen når ikke porten"},
}


_VETO_RANG = {"BUY": 2, "HOLD": 1, "SELL": 0}


_VETO_MAKS_DAGE = 90


_VETO_MIN_TEKST = 20


def officiel_dom(model: dict, kvittering=_INGEN_KVITTERING):
    """Den officielle vej fra model til dom: anker og kildeport.
    Returnerer (dommen, None)."""
    from engine.inputlag import run_med_anker

    def _vej(m):
        r = run_med_anker(m)
        return afgoer_dom(r if kvittering is _INGEN_KVITTERING
                          else anvend_kildekrav(r, kvittering, m), m)

    # Alternativet koeres ikke laengere, saa hverken dommen eller diagnostikkens koebskurs
    # kan flyttes af skoen_alternativ.
    r = _vej(model)
    return r, None


def afgoer_dom(res: dict, model: dict | None = None) -> dict:
    """Dommen udledes ÉT sted: er der fejl, er det et stop, ellers godkendt. Enhver funktion,
    der rører porten, skal slutte med at kalde denne; købsbeslutningen regnes SIDST."""
    port = res.setdefault("gate", {})
    # Idempotent: reglens egen [Købspåstand] fra et tidligere kald må ikke spærre motoren.
    port["errors"] = [e for e in port.get("errors") or [] if not e.startswith("[Købspåstand] Analysen siger køb")]
    loft_haandhaevelse(res)
    port["verdict"] = "HARD STOP" if port.get("errors") else "GODKENDT"
    kategoriser_port(port)
    metrics = res.get("metrics")
    # En stoppet entity-model er ALDRIG regnet og må ikke bære husets købsbeslutning.
    if isinstance(metrics, dict) and not port.get("entity_stop"):
        # Kildedaekningen når beslutningen via res['kildedaekning']; uden nøglen er der ingen
        # kvittering, og et BUY/SELL er ikke dokumenteret.
        beslutning = motorens_koebsbeslutning(metrics, port, metrics.get("track"),
                                              res.get("kildedaekning"), model)
        if beslutning is not None:
            metrics["engine_decision"] = beslutning["beslutning"]
            metrics["koebstest"] = beslutning
            _a_ret = rating_retning(metrics.get("formal_rating"))  # Retningen slås op i tabellen; et ord uden rad giver 0 med vilje
            _e_ret = ENGINE_RETNING.get(beslutning["beslutning"], 0)
            metrics["rating_uenighed"] = {
                "analyst": metrics.get("formal_rating"),
                "engine": beslutning["beslutning"],
                "analyst_retning": _a_ret, "engine_retning": _e_ret,
                # Ukendt analytikersyn giver forskellen None, ikke 0: et nul læses som 'de er enige'.
                "retning": (_e_ret - _a_ret) if _a_ret is not None else None,
            }
        else:
            # Spor II/III: None betyder 'ingen aktiv engine decision', ikke 'feltet findes ikke'.
            metrics["engine_decision"] = None
            metrics["engine_decision_grund"] = (
                f"ingen aktiv engine decision i dette spor (Spor {metrics.get('track') or '?'}: "
                f"husets koebspolitik er ikke bygget her)")
        anvend_analytiker_veto(model, metrics, port)
    elif isinstance(metrics, dict) and port.get("entity_stop") and isinstance(model, dict) and model.get("analytiker_veto") is not None:
        anvend_analytiker_veto(model, metrics, port)
    # Analytikerlaget er én regel: en BUY-rating mod et motorsvar, der ikke er BUY, er HARD STOP.
    _ed = metrics.get("engine_decision") if isinstance(metrics, dict) else None
    _svar = _ed if _ed is not None else port.get("max_rating")
    if (isinstance(metrics, dict)
            and normaliser_rating(metrics.get("formal_rating")) in BUY_RATINGS
            and (_ed != "BUY" if _ed is not None else LOFT_RANG.get(_svar, 0) > 0)):
        port.setdefault("errors", []).append(
            f"[Købspåstand] Analysen siger køb, {'motoren' if _ed is not None else 'loftet'} siger {_svar}.")
        port["verdict"] = "HARD STOP"
        kategoriser_port(port)
    return res


def anvend_kildekrav(res: dict, kvittering: dict | None, model: dict | None = None) -> dict:
    """Anvender kildeloft og dokumentationskrav på resultatet; returnerer resultatet."""
    g = res.get("gate") or {}

    # Kvitteringens dokumentation skrives i res (uden for metrics/gate), så
    # motorens_koebsbeslutning() kan kræve den for et BUY og et SELL.
    res["kildedaekning"] = ({"andel_bevist": kvittering.get("andel_bevist"),
                             "kritiske_ubeviste": (list(kvittering["kritiske_ubeviste"])
                                                   if isinstance(kvittering.get("kritiske_ubeviste"), list)
                                                   else None)}
                            if isinstance(kvittering, dict) else None)

    def kilde_loft(klasse, besked):
        g["max_rating"] = taksonomi(klasse, besked, g.setdefault("errors", []),
                                    g.setdefault("warnings", []), g.setdefault("notes", []),
                                    g.get("max_rating"), loft="HOLD")

    def uden_dokumentation(aarsag: str, koeb_besked: str | None = None, altid_fejl: bool = False):
        res["kildedaekning"] = None
        kilde_loft("politik", f"[Kildedækning] {aarsag} Rating-loft HOLD.")
        # 'altid_fejl' er et MODBEVIS og spærrer også HOLD; købspåstanden afgøres af den ene
        # regel sidst i afgoer_dom().
        if altid_fejl:
            g.setdefault("errors", []).append(koeb_besked or
                "[Kildedækning] Modellen er angivet som køb uden en gyldig kildekvittering. "
                "Et køb kræver, at tallene er bevist mod regnskabet - kør source_audit.py.")
        return res

    if kvittering is None:
        return uden_dokumentation(
            "Modellen er ikke holdt op mod regnskabet. Uden den kontrol kan et forkert input ikke "
            "skelnes fra et rigtigt.")
    binding = kvittering.get("_binding")
    if binding == "aendret":
        res["kildedaekning"] = None
        kilde_loft("politik",
                   "[Kildedækning] Modellen er ændret, efter den blev efterprøvet: kvitteringens fingeraftryk "
                   "passer ikke på modelfilen. Kvitteringen gælder et andet sæt tal og kan ikke bruges som "
                   "dokumentation. Kør source_audit.py igen.")
        return res
    if binding == "uden_aftryk":
        return uden_dokumentation(
            "Kvitteringen er skrevet af en ældre kildekontrol uden fingeraftryk, så det kan ikke "
            "afgøres, om modellen er ændret siden. Kør source_audit.py igen.")
    # Motoren skal læse kildekontrollens hard_stops; en ældre kvittering kender ikke nyere
    # krav, og et manglende svar er ikke et ja.
    _skema = kvittering.get("schema_version")
    if not (isinstance(_skema, int) and _skema >= KVITTERING_SKEMA_KRAEVET):
        return uden_dokumentation(
            f"Kvitteringen er skrevet efter skemaversion {_skema if _skema is not None else 'uden nummer'}, "
            f"og motoren kraever version {KVITTERING_SKEMA_KRAEVET}. De krav, der er kommet til siden, "
            f"er ikke efterproevet paa denne model, og en kvittering, der tier om et krav, er ikke "
            f"dokumentation for, at det er opfyldt. Koer source_audit.py igen.")
    _filer = kvittering.get("_filer_aendret")
    if _filer:
        _liste = ", ".join(_filer[:4]) + (" m.fl." if len(_filer) > 4 else "")
        return uden_dokumentation(
            f"{len(_filer)} af de regnskabsfiler, tallene blev proevet mod, er aendret siden: "
            f"{_liste}. Filnavne genbruges ved hver hentning, saa en ny udgave af samme fil ser ud "
            f"som den gamle - men kvitteringen gaelder de tal, der stod i den foerste. "
            f"Koer source_audit.py igen.")
    # Renten skal være bevist, når den betyder noget (Intel 127 %, Veeva 0,0 %).
    _rente_andel = (res.get("metrics") or {}).get("rentejustering_andel_af_fcff")
    _svage_renter = [k for k in (kvittering.get("svage_felter") or [])
                     if k.endswith((".interest_paid", ".interest_income"))]
    if num(_rente_andel) and abs(_rente_andel) > RENTEBETYDNING_GRAENSE and _svage_renter:
        _liste = ", ".join(_svage_renter[:4]) + (" m.fl." if len(_svage_renter) > 4 else "")
        kilde_loft("økonomi",
                   f"[Kildedækning] Rentejusteringen er {abs(_rente_andel):.0%} af pengestrømmen, og "
                   f"{len(_svage_renter)} af rentetallene har kun svagt belæg: {_liste}. Motoren lægger "
                   f"renten tilbage i pengestrømmen, så et forkert tal dér flytter værdien tilsvarende. "
                   f"Rating-loft HOLD.")
    # TTM-broen blander en bevist helårsrente med et ubevist delårstal; en ADVARSEL, ikke et loft.
    if model:
        _ytd_svage = [k for k in ("ytd_current.interest_paid", "ytd_prior.interest_paid")
                      if k in _svage_renter]
        _har_fy = isinstance((model.get("fy") or {}).get("interest_paid"), (int, float))
        if (_har_fy and not model.get("ttm") and "fy.interest_paid" not in _svage_renter
                and _ytd_svage):
            g.setdefault("warnings", []).append(
                f"[Rente] TTM-broen blander et BEVIST rentetal med et UBEVIST: helaarets "
                f"'fy.interest_paid' staar bekraeftet i regnskabet, mens {', '.join(_ytd_svage)} "
                f"kun har svagt belæg. Er delaarstallet resultatopgørelsens PERIODISEREDE "
                f"renteudgift - det naerliggende, naar raekken findes med et andet ord - traekker "
                f"broen 'helaar + i aar til dato - sidste aar til dato' to forskellige SLAGS tal "
                f"fra hinanden, og resultatet er hverken det ene eller det andet. Aflæs 'Cash paid "
                f"for interest' for alle tre led.")
    _brud = kvittering.get("hard_stops") or 0
    if _brud:
        # Et brud er en MODSIGELSE, ikke en manglende efterprøvning: kun dette kald sætter altid_fejl.
        return uden_dokumentation(
            f"Kildekontrollen fandt selv {_brud} brud i modellens tal - de står i kvitteringen og er "
            "ikke rettet. Et tal, kontrollen har afvist, er ikke dokumentation.",
            f"[Kildedækning] Kildekontrollen afviste {_brud} af modellens tal, og de står uændret i "
            "modellen. Ret dem, eller kør source_audit.py igen: en værdiansættelse kan ikke hvile på "
            "et tal, kontrollen selv har afvist.",
            altid_fejl=True)
    _kritiske = kvittering.get("kritiske_ubeviste")
    if _kritiske:
        _liste = ", ".join(_kritiske[:6]) + (" m.fl." if len(_kritiske) > 6 else "")
        kilde_loft("politik",
                   f"[Kildedækning] {len(_kritiske)} af {kvittering.get('kritiske_felter') or '?'} kritiske "
                   f"tal er ikke bevist mod regnskabet: {_liste}. Det er de felter, der går direkte ind i "
                   f"værdien pr. aktie, og et forkert tal dér opdages ikke af nogen anden kontrol. "
                   f"Andelskravet på 90 % kan bestås med netop disse ubeviste. Rating-loft HOLD.")
    elif kvittering.get("kritiske_felter") is None:
        return uden_dokumentation(
            "Kvitteringen oplyser den rigtige skemaversion, men indeholder ikke tallene for de "
            "kritiske felter. Enten er den skrevet i haanden, eller ogsaa er den afbrudt. "
            "Kør source_audit.py igen.")

    _kk_fejl = kvittering_kildekontrol(kvittering)
    if _kk_fejl:
        return uden_dokumentation(
            "Kvitteringens kørsels-identitet kan ikke bekræftes: " + _kk_fejl + ".",
            "[Kildedækning] Modellen er angivet som køb, men revisionskvitteringen kan ikke "
            "knyttes til den kørsel, der lavede den: " + _kk_fejl + ". En attest uden identitet "
            "er ikke dokumentation - kør source_audit.py igen; ret ikke kvitteringen i hånden.",
            altid_fejl=True)

    _inkonsistens = kvittering_inkonsistens(kvittering)
    if _inkonsistens:
        # Beskeden bærer '[Kildedækning]', så loft_haandhævelse()s _dækket-regel undertrykker
        # sin egen linje: fejlen står præcis én gang.
        return uden_dokumentation(
            "Kvitteringen er internt inkonsistent: " + "; ".join(_inkonsistens) + ".",
            "[Kildedækning] Modellen er angivet som køb, men revisionskvitteringen modsiger sig "
            "selv: " + "; ".join(_inkonsistens) + ". Et køb kan ikke hvile på en kvittering, hvis "
            "egne tal ikke stemmer - kør source_audit.py igen; ret ikke kvitteringen i hånden.",
            altid_fejl=True)

    i_alt = kvittering.get("kernefelter") or 0
    if not i_alt:
        return uden_dokumentation(
            "Ingen af modellens felter kunne efterprøves automatisk (Spor II/III bruger andre felter). "
            "Afstemningen mod regnskabet skal ske i hånden, og den kan motoren ikke se.")
    andel = kvittering.get("andel_bevist") or 0.0
    mistaenkte = kvittering.get("ser_opdigtet_ud") or []
    if andel < KILDEKRAV_FOR_KOEB:
        besked = (f"[Kildedækning] Kun {andel:.0%} af de {i_alt} tal, værdiansættelsen hviler på, er bevist "
                  f"mod regnskabet. Et køb eller salg kræver mindst {KILDEKRAV_FOR_KOEB:.0%}; "
                  "motoren holder dommen på HOLD, til grundlaget er bevist.")
        if mistaenkte:
            besked += (f" {len(mistaenkte)} af de ubeviste tal er delelige med 50 og ser sat i hånden ud: "
                       + ", ".join(mistaenkte[:4]) + ("..." if len(mistaenkte) > 4 else "") + ".")
        g.setdefault("warnings", []).append(besked)
    elif mistaenkte:
        g.setdefault("warnings", []).append(
            f"[Kildedækning] {andel:.0%} af grundlaget er bevist, men {len(mistaenkte)} ubeviste tal er "
            "delelige med 50 og ser sat i hånden ud: " + ", ".join(mistaenkte[:4]) + ".")
    return res


def motorens_koebsbeslutning(metrics: dict, gate: dict, track, kildedaekning: dict | None = None,
                             model: dict | None = None) -> dict | None:
    """Husets købspolitik, målt uafhængigt af formal_rating. Købsgrænse = min((1 - krav) x central,
    forsigtig); ukendt = HOLD; kildekrav begge veje; Spor II/III giver None."""
    if track != "I":
        return None

    def _kendt(x):
        return x if num(x) else None

    pris = _kendt((metrics.get("market") or {}).get("spot_price"))
    graense_analytiker = _kendt(metrics.get("buy_limit"))
    krav = _kendt(metrics.get("required_mos_applied"))
    central = _kendt(metrics.get("vaerdi_central"))
    forsigtig = _kendt(metrics.get("vaerdi_forsigtig"))
    risiko = _kendt((metrics.get("risk") or {}).get("total"))

    # Købsprøven åbnes af den laveste af (1 - krav) x central og forsigtig, ikke af
    # analytikerens 'buy_limit' (den står i svaret som 'analytiker_koebsgraense').
    graense = _koebsgraelse(metrics)

    # Trappen bruges kun, når den samlede risikoscore er kendt; et ukendt krav er ikke 10 %.
    krav_hus = mindste_mos(risiko) if risiko is not None else None

    # Salgssiden spejler købet: HOLD bliver SELL over (1 + krav) x central; ukendt krav eller
    # central giver ingen salgsgrænse, og en spærrende portfejl vinder.
    _spaerrende_tidligt = list(gate.get("errors") or [])

    # Et salg kræver også, at kursen ligger på eller over den højeste metodes værdi.
    _vopt = _kendt(metrics.get("vaerdi_optimistisk"))
    _mos_opt = ((_vopt - pris) / _vopt
                if (_vopt is not None and pris is not None and _vopt > 0) else None)

    def _oekonomisk_salg(svar):
        if (svar.get("beslutning") == "HOLD"
                and krav is not None
                and central is not None
                and pris is not None
                and _mindst_rel((1 + krav) * central, pris)
                and not _spaerrende_tidligt):
            # Spejlet skrives i begge udfald; er det ukendt eller positivt, bliver svaret HOLD.
            svar["salgsspejl"] = {"vaerdi_optimistisk": _vopt, "mos_optimistisk": _mos_opt}
            if _mos_opt is None or _mos_opt > 0:
                svar["grund"] = "salg_under_hoejeste_metode"
            else:
                # Et SELL holdes tilbage, når et af salgsgulvene er sandt (samme realismekrav som købet).
                _gulv = metrics.get("salgsgulv") or []
                if _gulv:
                    svar["salgsgulv"] = list(_gulv)
                    svar["grund"] = "salg_paa_urealistisk_pessimisme"
                else:
                    svar["beslutning"] = "SELL"
                    svar["grund"] = "oekonomisk_salg_mosgraense"
        return svar

    # BUY/SELL kræver andel_bevist >= KILDEKRAV_FOR_KOEB og ingen kritiske_ubeviste,
    # ellers HOLD/'ikke_dokumenteret'. Manglende kvittering er ikke et ja; BLOCKED røres ikke.
    _kd = kildedaekning if isinstance(kildedaekning, dict) else None
    _kd_andel = _kd.get("andel_bevist") if _kd is not None else None
    _kd_krit = _kd.get("kritiske_ubeviste") if _kd is not None else None
    _kd_mangler = []
    if _kd is None:
        _kd_mangler.append("kvittering")
    else:
        if not (num(_kd_andel) and _kd_andel >= KILDEKRAV_FOR_KOEB):
            _kd_mangler.append("andel_bevist")
        if not (isinstance(_kd_krit, list) and not _kd_krit):
            _kd_mangler.append("kritiske_ubeviste")
    _kildekrav = {"krav": KILDEKRAV_FOR_KOEB, "kvittering_findes": _kd is not None,
                  "andel_bevist": _kd_andel if num(_kd_andel) else None,
                  "kritiske_ubeviste": list(_kd_krit) if isinstance(_kd_krit, list) else None,
                  "daekket": not _kd_mangler, "mangler": list(_kd_mangler)}

    def _afslut(svar):
        svar = _oekonomisk_salg(svar)
        if svar.get("beslutning") in ("BUY", "SELL"):
            svar["kildekrav"] = _kildekrav
            if _kd_mangler:
                svar["oprindelig_beslutning"] = svar["beslutning"]
                svar["oprindelig_grund"] = svar["grund"]
                svar["beslutning"] = "HOLD"
                svar["grund"] = "ikke_dokumenteret"
        # Et loft under BUY binder købet; et salg bindes ikke - loftet er et tag, ikke et gulv.
        _loft = gate.get("max_rating")
        if svar.get("beslutning") == "BUY" and LOFT_RANG.get(_loft, 0) > 0:
            svar["oprindelig_beslutning"] = svar["beslutning"]
            svar["oprindelig_grund"] = svar["grund"]
            svar["loft"] = _loft
            svar["beslutning"] = "HOLD"
            svar["grund"] = "rating_loft"
        # Ankerspærringen: et skøn i zone 'uden_for' eller en multiplum i 'ydre' uden gyldig
        # begrundelse spærrer, kun i den retning der gør dommen gunstigere.
        _sa = metrics.get("skoen_anker") or {}
        _sbst = metrics.get("skoen_begrundelse_status") or {}
        _b = svar.get("beslutning")
        _mb_afv = (metrics.get("multipel_benchmark") or {}).get("afvigelse")
        _mp_sparrer = ((_b == "BUY" and (not num(_mb_afv) or _mb_afv > 0))
                       or (_b == "SELL" and (not num(_mb_afv) or _mb_afv < 0)))
        _udenfor = []
        for g in SKOEN_GRUPPER:
            if (isinstance(_sa.get(g), dict) and _sa[g].get("zone") == "uden_for"
                    and _sa[g].get("erstattet") is not True):
                if g == "multipel":
                    if _mp_sparrer:
                        _udenfor.append(g)
                elif g in ("fase1_vaekst", "terminal_vaekst", "fase2_vaekst"):
                    _zm, _za = _sa[g].get("model"), _sa[g].get("anker")
                    _sparrer = ((_b == "BUY" and (not num(_zm) or not num(_za) or _zm > _za))
                                or (_b == "SELL" and (not num(_zm) or not num(_za) or _zm < _za)))
                    if _sparrer:
                        _udenfor.append(g)
                else:
                    _udenfor.append(g)
        # Scenarie-EPS-ankeret spærrer som de øvrige grupper, men kun 'scenarie_eps_base'; Bear og
        # Bull har ingen magt, kun i gunstig retning, og ikke når ankeret er sat ind.
        _eb = _sa.get("scenarie_eps_base")
        if (isinstance(_eb, dict) and _eb.get("zone") == "uden_for"
                and _eb.get("erstattet") is not True):
            _eb_sparrer = True
            if _eb.get("erstattet") is False and num(_eb.get("model")) and num(_eb.get("anker")):
                if _b == "BUY":
                    _eb_sparrer = (_eb["model"] > _eb["anker"])
                elif _b == "SELL":
                    _eb_sparrer = (_eb["model"] < _eb["anker"])
                else:
                    _eb_sparrer = False
            if _eb_sparrer:
                _udenfor.append("scenarie_eps_base")
        _mp = _sa.get("multipel")
        _mp_ydre = (isinstance(_mp, dict) and _mp.get("zone") == "ydre"
                    and _mp.get("erstattet") is not True
                    and _sbst.get("multipel") != "gyldig"
                    and _mp_sparrer)
        # Den spaerrende dom gemmes, saa officiel_dom kan prove den med klemte multipler.
        _mp_spaerret = (svar.get("beslutning")
                        if (svar.get("beslutning") in ("BUY", "SELL")
                            and ("multipel" in _udenfor or _mp_ydre)) else None)
        if _udenfor and svar.get("beslutning") in ("BUY", "SELL"):
            svar["skoen_spaerring"] = list(_udenfor)
            svar["beslutning"] = "HOLD"
            svar["grund"] = "skoen_uden_for_baand"
        if _mp_ydre and svar.get("beslutning") in ("BUY", "SELL"):
            svar.setdefault("skoen_spaerring", []).append("multipel")
            svar["beslutning"] = "HOLD"
            svar["grund"] = "skoen_uden_for_baand"
        if _mp_spaerret:
            svar["multipel_spaerret"] = _mp_spaerret
        # En 'skoen_stabilitet' med en gammel 'alternativ'-dom har ingen magt over
        # beslutningen (ustabilt_skoen er fjernet).
        svar["analytiker_koebsgraense"] = graense_analytiker
        return svar

    # En spærret port vinder over købszonen: svaret er BLOCKED uanset kurs, og salgssiden
    # giver aldrig SELL ved spærring.
    if _spaerrende_tidligt and (pris is None or graense is None or pris > graense):
        return {"beslutning": ENGINE_SPAERRET, "i_koebszonen": False, "grund": "porten_spaerret",
                "betingelser": {}, "mangler": [], "analytiker_koebsgraense": graense_analytiker}
    if pris is None or graense is None:
        return _afslut(
            {"beslutning": "HOLD", "i_koebszonen": False,
             "grund": "ukendt_koebsgraelse" if graense is None else "ukendt_kurs",
             "betingelser": {},
             "mangler": ([n for n, v in (("vaerdi_central", central), ("vaerdi_forsigtig", forsigtig),
                                         ("required_mos_applied", krav))
                          if v is None] if graense is None else [])})
    i_zonen = _mindst_rel(pris, graense)
    if not i_zonen:
        return _afslut(
            {"beslutning": "HOLD", "i_koebszonen": False, "grund": "kurs_over_koebsgraelse",
             "betingelser": {}, "mangler": []})

    _spaerrende = list(gate.get("errors") or [])
    betingelser = {"ingen_spaerring": not _spaerrende}
    if betingelser["ingen_spaerring"]:
        beslutning, grund = "BUY", "alle_betingelser_opfyldt"
    else:
        beslutning, grund = ENGINE_SPAERRET, "porten_spaerret"

    return _afslut(
        {"beslutning": beslutning, "i_koebszonen": True, "grund": grund,
         "kurs": pris, "koebsgraelse": graense,
         "krav": krav, "krav_hus": krav_hus, "risiko_total": risiko,
         "betingelser": betingelser, "mangler": []})


def laes_kvittering(model_sti: str):
    """Læser kilde_<TIC>.json for modellen og markerer binding; None hvis filen mangler eller er ugyldig."""
    import hashlib
    tic = os.path.basename(model_sti)[len("model_"):-len(".json")]
    sti = os.path.join(os.path.dirname(os.path.abspath(model_sti)), f"kilde_{tic}.json")
    if not os.path.exists(sti):
        return None
    try:
        with open(sti, encoding="utf-8") as f:
            k = json.load(f)
        with open(model_sti, "rb") as f:
            # Samme LF-normalisering som source_audit.modelaftryk().
            nu = hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()
    except (ValueError, OSError):
        return None
    gemt = k.get("model_sha256")
    if gemt is None:
        k["_binding"] = "uden_aftryk"
    elif gemt != nu:
        k["_binding"] = "aendret"
    # Regnskabsfilernes navne genbruges, så en ny udgave af samme fil ser ud som den gamle.
    k["_filer_aendret"] = regnskabsfiler_aendret(k, model_sti)
    return k


def anvend_analytiker_veto(model, metrics: dict, port: dict) -> None:
    """Kontrolleret nedgraderings-veto (kun BUY->HOLD/SELL eller HOLD->SELL, <=90 dage)."""
    port["warnings"] = [w for w in port.get("warnings") or []
                        if not str(w).startswith("[Analytiker-veto]")]
    if not isinstance(model, dict) or model.get("analytiker_veto") is None:
        if "engine_decision" not in metrics:
            return
        metrics["final_decision"] = metrics.get("engine_decision")
        metrics["analytiker_veto"] = None
        return
    v = model.get("analytiker_veto")
    _ed = metrics.get("engine_decision")
    ref_dato = (_parse_iso_dato(model.get("spot_price_date"))
                or _parse_iso_dato(model.get("analysis_date")))
    grund = _valider_veto(v, _ed, ref_dato)
    dato_s = v.get("dato") if isinstance(v, dict) else None
    if grund:
        if not port.get("entity_stop") and "engine_decision" in metrics:
            metrics["final_decision"] = _ed
            metrics["analytiker_veto"] = {
                "aktiv": False,
                "afvist_grund": grund,
                "dato": str(dato_s) if dato_s is not None else None,
            }
        port.setdefault("warnings", []).append(
            f"[Analytiker-veto] Veto afvist ({grund}); motorens dom {_ed or 'n/a'} gælder uændret.")
        return
    metrics["final_decision"] = v["beslutning"]
    metrics["analytiker_veto"] = {
        "aktiv": True,
        "fra": _ed,
        "til": v["beslutning"],
        "dato": str(dato_s),
        "tese": v["tese"].strip(),
        "falsifikation": v["falsifikation"].strip(),
    }


def kategoriser_port(port: dict) -> dict:
    """Fordeler fejl og politiske advarsler i kategorier og opdaterer porten; returnerer porten."""
    fejl = port.get("errors") or []
    kat = {"matematik": [], "data_kilde": [], "politik_risiko": []}
    for e in fejl:
        for navn, maerke in KATEGORI_MAERKER:
            if maerke in e:
                kat[navn].append(e)
                break
        else:
            kat["matematik"].append(e)
    advarsler = port.get("warnings") or []
    for navn in ("matematik", "data_kilde", "politik_risiko"):
        port[navn] = {"errors": kat[navn], "status": "FAIL" if kat[navn] else "PASS"}
    port["politik_risiko"]["warnings"] = [w for w in advarsler if "[Politik]" in w]
    # 'errors' står uændret og i sin oprindelige rækkefølge: to_markdown() skriver listen
    # råt, så rækkefølgen ER output.
    return port


def loft_haandhaevelse(res: dict) -> dict:
    """Sikrer at portens warnings findes; returnerer resultatet uændret."""
    # Ingen levende gren: motoren sætter aldrig max_rating til 'SELL'.
    port = res.get("gate") or {}
    port.setdefault("warnings", [])
    return res


def rating_retning(x) -> int:
    """Omsætter en rating til retning (BUY=1, HOLD=0, SELL=-1); ukendt giver None."""
    r = normaliser_rating(x)
    if r in BUY_RATINGS:
        return 1
    if r in ("HOLD", "HOLD / SPECULATIVE"):
        return 0
    if r in ("SELL", "AVOID"):
        return -1
    return None


def _koebsgraelse(metrics: dict):
    krav = metrics.get("required_mos_applied")
    central = metrics.get("vaerdi_central")
    forsigtig = metrics.get("vaerdi_forsigtig")
    if not (num(krav) and num(central) and num(forsigtig)):
        return None
    return min((1 - krav) * central, forsigtig)


def _mindst_rel(a, b) -> bool:
    return a <= b + abs(b) * 1e-9


def dcf_bindende_vaerdi(dcf_pv_share, dcf_pv_share_norm):
    """Returnerer vedligeholdelses-DCF'ens værdi hvis positiv, ellers den rå DCF's værdi."""
    # Godkendt vedligeholdelses-DCF har førsteprioritet uanset rå DCF <= 0.
    if num(dcf_pv_share_norm) and dcf_pv_share_norm > 0:
        return dcf_pv_share_norm
    if num(dcf_pv_share) and dcf_pv_share > 0:
        return dcf_pv_share
    return None


def _regeltag(besked: str) -> str:
    """Regeltagget er det foerste [...], der ikke er [Politik]; ellers beskedens start."""
    for _t in re.findall(r"\[[^\]]+\]", besked):
        if _t != POLICY:
            return _t
    return besked[:60]


def kvittering_inkonsistens(kvittering: dict) -> list[str]:
    """Kontrollerer at kvitteringens tællere stemmer; returnerer en liste af afvigelser."""
    grunde = []
    bevist = kvittering.get("bevist")
    kernefelter = kvittering.get("kernefelter")
    andel = kvittering.get("andel_bevist")
    # bool er en int i Python; et flag må ikke tælles som et antal felter.
    def _tal(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool)
    if not (_tal(bevist) and _tal(kernefelter) and _tal(andel)):
        return grunde
    if bevist < 0 or kernefelter < 0 or bevist > kernefelter:
        grunde.append(f"'bevist' ({bevist:g}) ligger uden for 'kernefelter' ({kernefelter:g}) - "
                      f"et antal beviste felter kan ikke overstige det samlede antal")
    elif kernefelter == 0:
        grunde.append(f"'kernefelter' er 0, men 'bevist' er {bevist:g}; en andel af ingenting "
                      f"kan ikke beregnes, og kvitteringen oplyser alligevel en")
    else:
        rigtig = bevist / kernefelter
        if abs(andel - rigtig) > KILDEKONSISTENS_TOLERANCE:
            grunde.append(f"'andel_bevist' er {andel:g}, men 'bevist' / 'kernefelter' er "
                          f"{bevist:g} / {kernefelter:g} = {rigtig:.6f} "
                          f"(afvigelse {abs(andel - rigtig):.2e}, tolerance "
                          f"{KILDEKONSISTENS_TOLERANCE:.0e})")
    kritiske = kvittering.get("kritiske_ubeviste")
    kritiske_i_alt = kvittering.get("kritiske_felter")
    if isinstance(kritiske, list) and _tal(kritiske_i_alt):
        if len(kritiske) > kritiske_i_alt:
            grunde.append(f"'kritiske_ubeviste' har {len(kritiske)} poster, men 'kritiske_felter' "
                          f"er {kritiske_i_alt:g}; listen er en delmaengde af de optalte "
                          f"forekomster og kan ikke vaere stoerre")
        if len(set(kritiske)) != len(kritiske):
            grunde.append(f"'kritiske_ubeviste' indeholder den samme noegle to gange "
                          f"({len(kritiske)} poster, {len(set(kritiske))} unikke)")
    return grunde


def kvittering_kildekontrol(kvittering: dict) -> str | None:
    """Kontrollerer kvitteringens kørsels-aftryk; returnerer en fejltekst eller None."""
    import hashlib
    _krav = 6
    skema = kvittering.get("schema_version")
    kk = kvittering.get("kildekontrol")
    if kk is None:
        if isinstance(skema, int) and skema >= _krav:
            return (f"kvitteringen erklærer skemaversion {skema}, hvor en kørsels-identitet er "
                    f"påkrævet, men bærer ingen 'kildekontrol'")
        kvittering["_kildekontrol"] = "legacy_skema_%s" % (skema if skema is not None else "?")
        return None
    if not isinstance(kk, dict):
        return "'kildekontrol' er ikke et objekt"
    if kk.get("format") != KILDEKONTROL_FORMAT:
        return (f"'kildekontrol.format' er {kk.get('format')!r}, ikke {KILDEKONTROL_FORMAT!r} - "
                f"en identitet i et ukendt format kan ikke efterregnes")
    if kk.get("skema") != KILDEKONTROL_SKEMA:
        return (f"'kildekontrol.skema' er {kk.get('skema')!r}, ikke {KILDEKONTROL_SKEMA}")
    indhold = {n: v for n, v in kvittering.items()
               if n != "kildekontrol" and not n.startswith("_")}
    raa = json.dumps(indhold, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    rigtig = "sha256:" + hashlib.sha256(raa.encode("utf-8")).hexdigest()
    if kk.get("koersel") != rigtig:
        return (f"kørsels-aftrykket stemmer ikke med kvitteringens indhold: den bærer "
                f"{str(kk.get('koersel'))[:24]}…, men indholdet giver {rigtig[:24]}… - mindst ét "
                f"felt er rettet, efter kvitteringen blev skrevet")
    kvittering["_kildekontrol"] = "bekraeftet"
    return None


def regnskabsfiler_aendret(kvittering: dict, model_sti: str) -> list[str]:
    """Sammenligner regnskabsfilernes hash med kvitteringen; returnerer ændrede/manglende filer."""
    import hashlib
    aftryk = kvittering.get("kildefiler_sha256")
    if not isinstance(aftryk, dict):
        return []
    mappe = os.path.dirname(os.path.abspath(model_sti))
    aendret = []
    for navn, forventet in sorted(aftryk.items()):
        sti = os.path.join(mappe, navn)
        if not os.path.exists(sti):
            aendret.append(f"{navn} (findes ikke laengere)")
            continue
        with open(sti, "rb") as fh:
            # Samme LF-normalisering som source_audit.filaftryk(), ellers afhænger svaret af pc'en.
            if hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest() != forventet:
                aendret.append(navn)
    return aendret


def _parse_iso_dato(tekst):
    if not isinstance(tekst, str) or len(tekst.strip()) < 10:
        return None
    try:
        return date.fromisoformat(tekst.strip()[:10])
    except ValueError:
        return None


def _valider_veto(v, _ed, ref_dato):
    if _ed not in ("BUY", "HOLD"):
        return "ingen_nedgraderbar_motordom"
    if not isinstance(v, dict):
        return "ugyldig_veto_form"
    til = v.get("beslutning")
    if til in _VETO_RANG and _VETO_RANG[til] >= _VETO_RANG[_ed]:
        return "opgradering_eller_uaendret_forbudt"
    if til not in ("HOLD", "SELL"):
        return "ugyldig_veto_form"
    veto_dato = _parse_iso_dato(v.get("dato"))
    if veto_dato is None or ref_dato is None:
        return "ugyldig_dato"
    alder = (ref_dato - veto_dato).days
    if alder < 0:
        return "fremtidig_dato"
    if alder > _VETO_MAKS_DAGE:
        return "udloebet_over_90_dage"
    tese, fals = v.get("tese"), v.get("falsifikation")
    if (not isinstance(tese, str) or not isinstance(fals, str)
            or len(tese.strip()) < _VETO_MIN_TEKST or len(fals.strip()) < _VETO_MIN_TEKST):
        return "manglende_tese_eller_falsifikation"
    return None
