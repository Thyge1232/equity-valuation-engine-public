"""Plausibilitetslaget: kvartal mod TTM og flerårig historik som separat topnøgle.
Input er model og resultat; output er et diagnose-dict uden beslutningsmagt."""
from __future__ import annotations

import json
import os

from engine.config import MODEL_STI_NOEGLE, num
from engine.history import _dyk


PLAUSIBILITET_REGEL = "F2.6/B2"


PLAUSIBILITET_SKALAER = (1.0, 0.001)


PLAUSIBILITET_BASE_UNDER_GRAENSE = 0.10


PLAUSIBILITET_FELTER = {"kvartal"}


def _plaus_degrade(ud: dict, grund: str) -> dict:
    ud["niveau"] = "degraderet"
    ud["grund"] = grund
    ud["svar"] = "Kan ikke vurderes: " + grund + "."
    return ud


def _plaus_kvartal(kv, ccy: str):
    if not isinstance(kv, dict):
        return None, "kvartalsfeltet mangler i modellens rod", True
    raa, skala, vaerdi = kv.get("raa"), kv.get("skala"), kv.get("vaerdi")
    if not (num(raa) and num(skala) and num(vaerdi)):
        return None, "kvartalsfeltet mangler raa, skala eller vaerdi som tal", False
    if skala not in PLAUSIBILITET_SKALAER:
        return None, "skalaen " + repr(skala) + " er ikke en kendt skala (1.0 eller 0.001)", False
    if abs(raa * skala - vaerdi) > max(1e-6, abs(vaerdi) * 1e-9):
        return None, ("enhedskaeden er i stykker: raa " + repr(raa) + " x skala " + repr(skala)
                      + " giver ikke vaerdi " + repr(vaerdi)), False
    if not str(kv.get("enhed") or "").strip():
        return None, "feltet mangler en enhed", False
    if ccy and str(kv.get("enhed")).strip().upper() != ccy + " MIO.":
        return None, ("enheden " + repr(kv.get("enhed")) + " matcher ikke modellens "
                      "regnskabsvaluta (" + ccy + " mio.)"), False
    if not str(kv.get("kilde") or "").strip():
        return None, "feltet mangler en kilde", False
    return vaerdi, None, False


def _plaus_historik(model: dict, model_sti, ticker: str):
    if not model_sti:
        return None, None, "modellens filsti er ikke oplyst, saa historikken kan ikke findes"
    mappe = os.path.dirname(os.path.abspath(model_sti))
    tic = str(ticker or "").strip().upper()
    sti = os.path.join(mappe, "regnskabshistorik_%s.json" % tic) if tic else None
    if not (sti and os.path.exists(sti)):
        try:
            kandidater = sorted(f for f in os.listdir(mappe)
                                if f.startswith("regnskabshistorik_") and f.endswith(".json"))
        except OSError as ex:
            return None, None, "historikmappen kunne ikke laeses (" + type(ex).__name__ + ")"
        if len(kandidater) == 1:
            sti = os.path.join(mappe, kandidater[0])
        else:
            return None, None, ("der er ingen regnskabshistorik_%s.json, og mappen har %d "
                                "kandidater (%s)" % (tic or "?", len(kandidater),
                                                     ", ".join(kandidater) or "ingen"))
    fil = os.path.basename(sti)
    try:
        with open(sti, "rb") as f:
            d = json.loads(f.read().decode("utf-8"))
    except (OSError, ValueError) as ex:
        return None, None, fil + " kan ikke laeses (" + type(ex).__name__ + ")"
    raa = {label: (((blok or {}).get("vaerdier") or {}).get("driftsresultat"))
           for label, blok in (d.get("aar") or {}).items()}
    raa = {label: v for label, v in raa.items() if num(v)}
    if not raa:
        return None, None, (fil + " har 0 aar med driftsresultat - den fleraarige ramme kan "
                            "ikke dannes")
    skala = 1e-6
    fy_label = str((model.get("fy") or {}).get("label") or "").strip()
    fy_ebit = (model.get("fy") or {}).get("ebit")
    efterproevet = bool(fy_label and fy_label in raa and num(fy_ebit) and fy_ebit != 0)
    if efterproevet:
        implied = fy_ebit / raa[fy_label]
        if abs(implied - skala) > skala * 0.01:
            return None, None, ("historikkens skala kunne ikke bekræftes: modellens " + fy_label
                                + " EBIT " + repr(fy_ebit) + " mod historikkens raa "
                                + repr(raa[fy_label]))
    vaerdier = {label: v * skala for label, v in raa.items()}
    seneste = sorted(vaerdier)[-1]
    meta = {"fil": fil, "aar": len(vaerdier), "skala": skala,
            "skala_efterproevet_mod_fy": efterproevet,
            "min": min(vaerdier.values()), "max": max(vaerdier.values()),
            "seneste_aar": seneste, "seneste": vaerdier[seneste]}
    return vaerdier, meta, None


def plausibilitet(model: dict, res: dict) -> dict:
    """Vurderer om kvartals- og base_case-EBIT er plausibelt mod TTM og flerårig historik.
    Returnerer niveau, svar, grund og mærkater; fejl degraderer i stedet for at kaste."""
    ud = {"regel": PLAUSIBILITET_REGEL, "niveau": None, "svar": None, "grund": None,
          "maerkater": [], "kilder": {}, "forhold": {}}
    try:
        # base_case er mekanisk sat, saa forholdet mod TTM kan ikke maales som et skoen.
        if res.get("eps_kilde") == "konsensus":
            return _plaus_degrade(ud, "eps_kilde er konsensus: base_case er mekanisk sat")
        M = res.get("metrics") or {}
        G = res.get("gate") or {}
        tic = (model.get("ticker") or "").strip().upper()
        ccy = (model.get("reporting_currency") or model.get("currency") or "").strip().upper()
        vaerdi, fejl, mangler = _plaus_kvartal(model.get("kvartal"), ccy)
        if fejl:
            return _plaus_degrade(
                ud, fejl if mangler else "kvartalsfeltet kan ikke bruges: " + fejl
            )
        ttm = _dyk(M, "ttm.ebit")
        if not num(ttm):
            if G.get("entity_stop"):
                return _plaus_degrade(ud, ("entity-porten stoppede beregningen, saa der findes "
                                           "ingen TTM - forholdet kan ikke vurderes, foer sporet "
                                           "findes"))
            return _plaus_degrade(ud, "metrics.ttm.ebit mangler i motorens resultat")
        hist, hmeta, hfejl = _plaus_historik(model, model.get(MODEL_STI_NOEGLE), tic)
        if hfejl:
            return _plaus_degrade(ud, "fleraarig historik kan ikke bruges: " + hfejl)
        base = _dyk(model, "base_case.ebit")
        if not num(base):
            return _plaus_degrade(ud, "base_case.ebit mangler i modellen - der er intet at maale "
                                      "forholdet imod")
        ud["kilder"] = {
            "kvartal": {k: (model.get("kvartal") or {}).get(k)
                        for k in ("raa", "enhed_raa", "skala", "vaerdi", "enhed", "periode",
                                  "linje", "kilde")},
            "ttm_ebit": ttm, "ttm_kilde": "metrics.ttm.ebit",
            "base_ebit": base, "base_aar": _dyk(model, "base_case.years"),
            "historik": hmeta,
        }
        forhold = {}
        if num(base) and ttm > 0:
            forhold["base_vs_ttm"] = round(base / ttm - 1, 4)
        if num(vaerdi) and ttm > 0 and vaerdi > 0:
            forhold["kvartal_aars_vs_ttm"] = round(vaerdi * 4 / ttm - 1, 4)
        if num(base) and hist:
            forhold["base_i_historik"] = ("over" if base > max(hist.values())
                                          else "under" if base < min(hist.values())
                                          else "indenfor")
        ud["forhold"] = forhold
        if num(ttm) and ttm < 0 and num(base) and base > 0:
            ud["maerkater"].append(
                "[Plausibilitet: vending] Det rullende aar er negativt (%.1f), mens base-casen "
                "er positiv (%.1f): casen forudsætter et vendepunkt. Kvartalet er %.1f - det "
                "seneste tal %s" % (ttm, base, vaerdi if num(vaerdi) else 0.0,
                                    "understoetter vendingen." if num(vaerdi) and vaerdi > 0
                                    else "understoetter den IKKE."))
        if num(ttm) and ttm > 0 and num(base) and base < ttm * (1 - PLAUSIBILITET_BASE_UNDER_GRAENSE):
            ud["maerkater"].append(
                "[Plausibilitet: base under rullende år] Base-case EBIT %.0f ligger %.1f%% under "
                "det rullende aar %.0f. Casen antager en tilbagegang - maerket staar, uanset hvad der skrives, "
                "og ingen kontrol laeser en forklaring. Forklar tilbagegangen i analysen, "
                "eller ret base_case." % (base, (1 - base / ttm) * 100.0, ttm))
        dele = ["Kvartal %.1f (%s)" % (vaerdi, (model.get("kvartal") or {}).get("periode")
                                       or "periode ikke oplyst"),
                "rullende aar %.1f" % ttm]
        if hist:
            dele.append("historik %d aar (min %.1f, max %.1f)" % (hmeta["aar"], hmeta["min"],
                                                                  hmeta["max"]))
        else:
            dele.append("historik kan ikke laeses")
        dele.append("base om %s aar %.1f" % (ud["kilder"]["base_aar"] or "?", base))
        if ttm > 0:
            rel = base / ttm - 1
            dele.append("base ligger %+.1f%% %s det rullende aar"
                        % (rel * 100.0, "over" if rel >= 0 else "under"))
        elif ttm < 0 and base > 0:
            dele.append("base er positiv, mens det rullende aar er negativt")
        if "kvartal_aars_vs_ttm" in forhold:
            dele.append("kvartalet annualiseret er %+.1f%% mod det rullende aars niveau"
                        % (forhold["kvartal_aars_vs_ttm"] * 100.0))
        if forhold.get("base_i_historik"):
            dele.append("base ligger " + forhold["base_i_historik"] + " den fleraarige ramme")
        ud["svar"] = "; ".join(dele) + "."
        ud["niveau"] = "advarsel" if ud["maerkater"] else "note"
        return ud
    except Exception as ex:                                   # noqa: BLE001
        return _plaus_degrade(ud, "plausibilitetslaget kunne ikke koere: " + type(ex).__name__)
