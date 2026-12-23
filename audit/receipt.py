"""Kvittering, kildeklasser, arkiv og skrivning af kilde_<TIC>.json.
Læser auditresultat og modelfil; returnerer kvitteringsdata og skriver filer."""

from __future__ import annotations

import glob
import json
import os


# Felterne vaerdiansaettelsen hviler paa; et ubevist cfo/capex flytter hele DCF'en.
# Renten er bevidst uden for andelskravet og kraeves i stedet via RENTEBETYDNING_GRAENSE i motoren.
KERNEFELTER = {"revenue", "ebit", "ebt", "tax", "net_income", "cfo", "capex", "sbc", "da",
               "weighted_average_diluted_shares", "diluted_shares"}
KERNE_BALANCE = {"cash_and_st_investments", "total_debt", "equity", "net_ppe_current",
                 "net_ppe_prior", "shares_outstanding_current",
                 # EV-broen: fejl her flytter enterprise value direkte.
                 "operating_leases", "pension_deficit", "preferred_stock",
                 "supplier_finance_programs", "noncontrolling_interests"}
# Felter hvor et forkert tal gaar direkte i vaerdien pr. aktie, og ingen anden kontrol fanger det.
KRITISKE_DRIFT = {"cfo", "capex", "sbc", "weighted_average_diluted_shares", "diluted_shares"}
KRITISKE_BALANCE = {"cash_and_st_investments", "total_debt", "equity"}
KERNE_BANK = {"tangible_book_value", "net_income_to_common_ttm", "diluted_shares"}
KRITISKE_BANK = KERNE_BANK
# Kvitteringens skemaversion: haeves naar kontrakten udvides med noget motoren SKAL kunne stole
# paa; en aeldre kvittering siger "det ved jeg ikke noget om", ikke "alt er bevist".
KVITTERING_SKEMA = 5

KILDEKONTROL_FORMAT = "kildekontrol/1"
KILDEKONTROL_SKEMA = 1

# Bevisklasser: A skal vaere bevist; B vaegtes efter vaesentlighed; C (vaekst, sandsynlighed,
# RONIC, multipler) kraever metode og begrundelse og kan ikke bevises mod en filing.
# Dommen pr. felt er uaendret.
KILDEKLASSE_A = {
    "weighted_average_diluted_shares", "diluted_shares", "shares_outstanding_current",
    "cash_and_st_investments", "total_debt", "operating_leases", "pension_deficit",
    "preferred_stock", "supplier_finance_programs", "noncontrolling_interests",
    "ebit", "ebt", "net_income", "tax",
    "cfo", "capex", "sbc",
}


KERNE_ROD = ("diluted_shares", "spot_price")

KILDEKLASSE_B = {
    # 1,00 - direkte i vaerdien
    "revenue": 1.00, "cogs": 1.00, "da": 1.00, "equity": 1.00,
    "accounts_receivable": 1.00, "inventory": 1.00, "accounts_payable": 1.00,
    # 0,50 - ind i et afledt regnestykke
    "interest_paid": 0.50, "interest_income": 0.50, "buybacks": 0.50, "dividends": 0.50,
    "acquisitions": 0.50, "goodwill": 0.50, "net_ppe_current": 0.50, "net_ppe_prior": 0.50,
    "ppa_amortization": 0.50,
    # 0,10 - praesenteres, flytter ikke vaerdien
    "other_income_net": 0.10, "nci_distributions": 0.10, "share_tax_withholding": 0.10,
    "capitalized_software": 0.10, "intangibles": 0.10, "long_term_investments": 0.10,
}
KILDEKLASSE_NAVN = {"A": "A - skal vaere bevist", "B": "B - vaegtes efter vaesentlighed",
                    "C": "C - kraever metode og begrundelse"}
KILDEKLASSE_C_STIER = (
    "valuation.scenarios.*.exit_multiple",
    "valuation.scenarios.*.probability",
    "dcf.prognose_vaekst",
    "dcf.ronic_terminal",
)
KILDEKLASSE_C_AAPNE = ("dcf.ronic_terminal",)


def kildeklasse(key: str):
    """Returnerer 'A' eller 'B' for et feltnøgle, eller None hvis feltet ikke klassificeres."""
    _blok, _, felt = key.partition(".")
    if felt in KILDEKLASSE_A:
        return "A"
    if felt in KILDEKLASSE_B:
        return "B"
    return None


def filaftryk(sti: str) -> str:
    """SHA-256-aftryk af en fil med normaliseret linjeslutning."""
    import hashlib
    # Linjeslutningen normaliseres, saa samme fil giver samme aftryk paa begge pc'er (autocrlf).
    with open(sti, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def raw_aftryk(sti: str) -> str:
    """SHA-256-aftryk af en rå arkivfil med normaliseret linjeslutning."""
    import hashlib
    with open(sti, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def modelaftryk(model_sti: str) -> str:
    """SHA-256-aftryk af en modelfil med normaliseret linjeslutning."""
    import hashlib
    with open(model_sti, "rb") as fh:
        raa = fh.read()
    return hashlib.sha256(raa.replace(b"\r\n", b"\n")).hexdigest()


def kvittering(res: dict) -> dict:
    """Hvor stor en del af vaerdiansaettelsen er bevist mod regnskabet?"""
    bevist = ubeviste = 0
    mistaenkelige, kritiske_ubeviste, svage = [], [], []
    kritiske_i_alt = 0
    for key, f in res["fields"].items():
        blok, _, felt = key.partition(".")
        kerne = (blok in ("fy", "ytd_current", "ytd_prior") and felt in KERNEFELTER) or \
                (blok == "balance" and felt in KERNE_BALANCE) or \
                (blok == "bank" and felt in KERNE_BANK) or \
                (blok == "rod" and felt in KERNE_ROD)
        kritisk = (blok in ("fy", "ytd_current", "ytd_prior") and felt in KRITISKE_DRIFT) or \
                  (blok == "balance" and felt in KRITISKE_BALANCE) or \
                  (blok == "bank" and felt in KRITISKE_BANK) or \
                  (blok == "rod" and felt == "diluted_shares")
        if kritisk:
            kritiske_i_alt += 1
            # En gaettet kolonne kan ikke baere et kritisk tal, uanset at raekken matcher.
            if (f.get("status") != "bekraeftet" and f.get("status") != "nul_uden_post") or (f.get("status") == "bekraeftet" and f.get("kolonne_bevist") is False):
                kritiske_ubeviste.append(key)
        if f.get("status") == "svagt":
            svage.append(key)
        if not kerne:
            continue
        if f.get("status") == "nul_uden_post" or (
                f.get("status") == "bekraeftet" and f.get("kolonne_bevist") is not False):
            bevist += 1
        else:
            ubeviste += 1
            if f.get("ser_opdigtet_ud"):
                mistaenkelige.append(key)
    i_alt = bevist + ubeviste
    ud = {"model": res["model"], "schema_version": KVITTERING_SKEMA,
            "kernefelter": i_alt, "bevist": bevist,
            "andel_bevist": round(bevist / i_alt, 4) if i_alt else None,
            "uden_kolonnebevis": res.get("unproven_column", 0),
            "ser_opdigtet_ud": sorted(mistaenkelige),
            "svage_felter": sorted(svage),
            "kritiske_felter": kritiske_i_alt,
            "kritiske_ubeviste": sorted(kritiske_ubeviste),
            "hard_stops": len(res["errors"])}
    if res.get("ads_forhold_benyttet"):
        ud["bevist_via_erklaret_ads_forhold"] = res["ads_forhold_benyttet"]
    if isinstance(res.get("kurs"), dict):
        _k = res["kurs"]
        ud["kurs"] = {"status": _k.get("status"), "kilde": _k.get("kilde"),
                      "dato": _k.get("dato"), "tolerance": _k.get("tolerance"),
                      "model_kurs": _k.get("model_kurs"), "kvit_kurs": _k.get("kvit_kurs"),
                      "kvit_dato": _k.get("kvit_dato"), "kvit_kilde": _k.get("kvit_kilde"),
                      "hverdage": _k.get("hverdage"),
                      "afvigelse": round(_k["afvigelse"], 6) if _k.get("afvigelse") is not None else None,
                      "grund": _k.get("grund")}
    _legacy = sorted((res.get("udtraek") or {}).get("legacy") or [])
    if _legacy:
        ud["udtraek_uden_status"] = _legacy
    return ud


def _kildekontrol_digest(k: dict) -> str:
    """Aftryk af kvitteringens egne konklusionsfelter; binder den til koerslen."""
    import hashlib
    indhold = {n: v for n, v in k.items() if n != "kildekontrol"}
    raa = json.dumps(indhold, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(raa.encode("utf-8")).hexdigest()


def kildekontrol(k: dict) -> dict:
    """Koersels-identitet for en kvittering: format, skema, digest."""
    return {"format": KILDEKONTROL_FORMAT, "skema": KILDEKONTROL_SKEMA,
            "koersel": _kildekontrol_digest(k)}


def _c_felter(model: dict) -> list:
    ud = []
    _s = (((model or {}).get("valuation") or {}).get("scenarios")) or {}
    for _navn in sorted(_s):
        _sc = _s[_navn] if isinstance(_s[_navn], dict) else {}
        if "exit_multiple" in _sc:
            ud.append(f"valuation.scenarios.{_navn}.exit_multiple = {_sc['exit_multiple']}")
        if "probability" in _sc:
            ud.append(f"valuation.scenarios.{_navn}.probability = {_sc['probability']}")
    for _sti in KILDEKLASSE_C_STIER:
        if _sti.startswith("valuation."):
            continue
        _d = (model or {}).get("dcf") or {}
        _n = _sti.split(".", 1)[1]
        if _n == "ronic_terminal":
            _ron = _d.get("ronic_terminal", _d.get("terminal_ronic"))
            if _ron is None:
                ud.append(_sti)
            else:
                ud.append(f"{_sti} = {_ron}")
        elif _n in _d:
            ud.append(f"{_sti} = {_d[_n]}")
        elif _sti in KILDEKLASSE_C_AAPNE:
            ud.append(_sti)
    return ud


def klasse_bevis(res: dict, model: dict = None) -> dict:
    """Regner kildeklasserne A, B og C op ud fra res['fields'] uden at ændre res."""
    # Returnerer et rent regnestykke over res['fields'] og skriver INTET i res.
    talt = {}
    mangler = []
    uden_post = []
    for key, f in res["fields"].items():
        k = kildeklasse(key)
        if k is None:
            continue
        status = f.get("status")
        bevist = (status == "bekraeftet" and f.get("kolonne_bevist") is not False) \
            or status == "nul_uden_post"
        if status == "nul_uden_post" and k == "A":
            uden_post.append(key)
        v = 1.0 if k == "A" else KILDEKLASSE_B[key.partition(".")[2]]
        r = talt.setdefault(k, [0, 0, 0.0, 0.0])
        r[1] += 1
        r[3] += v
        if bevist:
            r[0] += 1
            r[2] += v
        elif k == "A":
            grund = {"svagt": "kun svagt belaeg", "ingen_kilde": "ingen kilde",
                     "mangler": "findes ikke i filen", "nul_men_raekke_findes":
                     "modellen skriver 0, men regnskabet har posten",
                     "forkert_vaerdi": "staar ikke paa postens raekke",
                     "forkert_kolonne": "staar i en anden periodes kolonne"}.get(
                         status, f"status {status!r}")
            if status == "bekraeftet" and f.get("kolonne_bevist") is False:
                grund = "kolonnen er gaettet (tabellen navngiver ikke perioden)"
            mangler.append({"felt": key, "status": status, "grund": grund,
                            "blok": key.partition(".")[0]})
    ud = {"klasser": {}, "a_ubeviste": mangler, "a_uden_post": sorted(uden_post)}
    if isinstance(res.get("kurs"), dict):
        ud["kurs"] = res["kurs"]
    for k in ("A", "B"):
        beviste, i_alt, v_bevist, v_i_alt = talt.get(k, [0, 0, 0.0, 0.0])
        ud["klasser"][k] = {
            "navn": KILDEKLASSE_NAVN[k], "felter": i_alt, "beviste": beviste,
            "andel": round(beviste / i_alt, 4) if i_alt else None,
            "vaegt_i_alt": round(v_i_alt, 2),
            "vaegtet_bevist": round(v_bevist / v_i_alt, 4) if v_i_alt else None,
            "ubeviste": sorted(m["felt"] for m in mangler) if k == "A" else None,
        }
    _c = _c_felter(model)
    _c_laest = [x for x in _c if " = " in x]
    ud["klasser"]["C"] = {"navn": KILDEKLASSE_NAVN["C"], "felter": len(_c_laest),
                          "beviste": None, "andel": None, "vaegt_i_alt": 0.0,
                          "vaegtet_bevist": None, "ubeviste": None, "felter_i_modellen": _c,
                          "felter_laest": _c_laest,
                          "aabne_stier": [x for x in _c if " = " not in x],
                          "grund": "klassen kan ikke bevises mod en filing - den kraever "
                                   "metode og begrundelse. Felterne taelles i "
                                   "modellen, ikke i kontrollens res['fields'], og de gaar "
                                   "derfor hverken ind i A's krav eller i B's vaegtede andel"}
    return ud


# Raa arkivfiler tages kun med, naar manifestets rolle begynder 'MAALT' og posten har sha256.
ARKIV_RAA = ("arkiv", "hentninger")
RAA_ROLLE = "MAALT"


def _arbejdsrod() -> str:
    """Projektets rod (mappen der indeholder audit/ og examples/)."""
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def _rel_rod(sti: str, rod: str) -> str:
    try:
        return os.path.relpath(sti, rod).replace("\\", "/")
    except ValueError:
        return sti.replace("\\", "/")


def _raa_sti(man_sti: str, e: dict, rod: str):
    """Find den raa fil et manifest peger paa."""
    base = os.path.dirname(man_sti)
    kandidater = []
    if e.get("arkiv"):
        kandidater.append(e["arkiv"] if os.path.isabs(e["arkiv"]) else os.path.join(rod, e["arkiv"]))
    if e.get("sti"):
        kandidater.append(os.path.join(base, e["sti"]))
        if e["sti"].startswith("raa/"):
            kandidater.append(os.path.join(base, e["sti"][len("raa/"):]))
    if e.get("filnavn"):
        kandidater.append(os.path.join(base, e["filnavn"]))
        kandidater += glob.glob(os.path.join(base, "**", e["filnavn"]), recursive=True)
    for k in kandidater:
        if os.path.isfile(k):
            return k
    if e.get("arkiv"):
        return e["arkiv"] if os.path.isabs(e["arkiv"]) else os.path.join(rod, e["arkiv"])
    sti = str(e.get("sti") or "")
    if sti.startswith("raa/"):
        rest = sti[len("raa/"):]
        return os.path.join(base, rest) if rest else None
    if sti:
        return sti if os.path.isabs(sti) else os.path.join(rod, sti)
    filnavn = str(e.get("filnavn") or "")
    return os.path.join(base, filnavn) if filnavn else None


def raa_kilder(model_sti: str, rod: str = None):
    """(poster, grund) for raa arkivfiler med en MAALT-rolle; tom liste faar altid en navngivet grund."""
    tic = os.path.basename(model_sti)[len("model_"):-len(".json")].strip().upper()
    rod = rod or _arbejdsrod()
    arkiv = os.path.join(rod, *ARKIV_RAA)
    poster, set_, ticker_i_manifest = [], set(), False
    for man_sti in sorted(glob.glob(os.path.join(arkiv, "**", "*.json"), recursive=True)):
        try:
            with open(man_sti, encoding="utf-8") as fh:
                d = json.load(fh)
        except (ValueError, OSError):
            continue
        filer = d.get("filer") if isinstance(d, dict) else None
        if not isinstance(filer, list):
            continue
        for e in filer:
            if not isinstance(e, dict):
                continue
            if str(e.get("ticker") or "").strip().upper() == tic:
                ticker_i_manifest = True
            rolle = str(e.get("rolle") or "")
            sha = str(e.get("sha256") or "").strip()
            form = str(e.get("form") or "").strip()
            periode = str(e.get("periode") or "").strip()
            if not (rolle.strip().upper().startswith(RAA_ROLLE) and sha and form and periode):
                continue
            if str(e.get("ticker") or "").strip().upper() != tic:
                continue
            sti = _raa_sti(man_sti, e, rod)
            noegle = (sha, sti or "")
            if noegle in set_:
                continue
            set_.add(noegle)
            fundet = bool(sti and os.path.isfile(sti))
            poster.append({"sti": _rel_rod(sti, rod) if sti else None,
                           "sha256": sha, "form": form, "periode": periode,
                           "filnavn": str(e.get("filnavn") or ""),
                           "rolle": rolle.strip(),
                           "findes": fundet,
                           "sha_stemmer": (raw_aftryk(sti) == sha) if fundet else None,
                           "manifest": _rel_rod(man_sti, rod)})
    poster.sort(key=lambda p: (p["sti"] or "", p["sha256"]))
    if poster:
        return poster, None
    if ticker_i_manifest:
        return [], ("arkivmanifest for denne ticker har ingen KVALIFICERET MAALT-post "
                    "(rolle MAALT + sha256 + form + periode kraeves)")
    return [], "ingen arkivmanifest for denne ticker"


def skriv_kvittering(model_sti: str, res: dict) -> str:
    """Skriver/opdaterer kilde_<TIC>.json ved modellen og returnerer stien.
    Filen genbruges uændret, hvis intet andet end tidspunkt og kontrolaftryk er ændret."""
    tic = os.path.basename(model_sti)[len("model_"):-len(".json")]
    sti = os.path.join(os.path.dirname(os.path.abspath(model_sti)), f"kilde_{tic}.json")
    from datetime import datetime, timezone
    k = kvittering(res)
    k["model_sha256"] = modelaftryk(model_sti)
    k["efterproevet"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    k["kildefiler"] = list(res.get("filings") or [])
    mappe = os.path.dirname(os.path.abspath(model_sti))
    k["kildefiler_sha256"] = {}
    for navn in k["kildefiler"]:
        f = os.path.join(mappe, navn)
        if os.path.exists(f):
            k["kildefiler_sha256"][navn] = filaftryk(f)
    _raa, _grund = raa_kilder(model_sti)
    k["raa_kilder"] = _raa
    if _grund:
        k["raa_kilder_grund"] = _grund
    k["kildekontrol"] = kildekontrol(k)

    # Skriv kun kvitteringen, naar noget ud over 'efterproevet'/'kildekontrol' er aendret (undgaa git-churn).
    if os.path.exists(sti):
        try:
            gammel = json.load(open(sti, encoding="utf-8"))
        except (ValueError, OSError):
            gammel = None
        if isinstance(gammel, dict):
            _egne = {"efterproevet", "kildekontrol"}
            uaendret = all(k.get(felt) == gammel.get(felt) for felt in k if felt not in _egne) \
                and set(k) == set(gammel)
            if uaendret:
                return sti

    with open(sti, "w", encoding="utf-8") as f:
        json.dump(k, f, ensure_ascii=False, indent=2)
    return sti
