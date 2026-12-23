"""Git-identitet, snapshots, modulstatusser, semantik og beta-følsomhed (efter dommen).
Input er resultatet, model og kvittering; output er metadata og diagnostik uden beslutningsmagt."""
from __future__ import annotations

import copy
import hashlib
import os

from engine.config import (
    KILDEKRAV_FOR_KOEB, KVITTERING_SKEMA_KRAEVET, NEGATIV_REGEL_BASE, NEGATIV_REGEL_BASE_LABEL,
    SEMANTIK_DEFINITIONER, SEMANTIK_RAEKKEFOELGE, num, safe_div
)
from engine.gates import _mindst_rel, officiel_dom
from engine.validation import _valuta_kode


# Kontraktkonstanter for retningsmålingen; kildescanningen ligger i tests/test_provenance_contract.py.
_RETNING_SKRIVNINGER_TIL_SCEN = 25
_RETNING_PENGEFELTER_LAEST = frozenset()


GIT_SHA_LAENGDE = 7


HEX_TEGN = "0123456789abcdef"


def _er_fuld_sha(tekst) -> bool:
    return (isinstance(tekst, str) and len(tekst) in (40, 64)
            and all(t in HEX_TEGN for t in tekst.lower()))


def _git_mappe(start: str, stop_ved: str | None = None):
    mappe = os.path.abspath(start)
    stop = os.path.abspath(stop_ved) if stop_ved else None
    while True:
        if stop is not None and os.path.normcase(mappe) == os.path.normcase(stop):
            return None
        kandidat = os.path.join(mappe, ".git")
        if os.path.isdir(kandidat):
            return kandidat
        if os.path.isfile(kandidat):
            try:
                with open(kandidat, "r", encoding="utf-8", errors="replace") as fh:
                    linje = fh.readline().strip()
            except OSError:
                return None
            if not linje.lower().startswith("gitdir:"):
                return None
            sti = linje.split(":", 1)[1].strip()
            return os.path.normpath(sti if os.path.isabs(sti) else os.path.join(mappe, sti))
        over = os.path.dirname(mappe)
        if over == mappe:
            return None
        mappe = over


def _faelles_gitmappe(gitdir: str) -> str:
    sti = os.path.join(gitdir, "commondir")
    try:
        with open(sti, "r", encoding="utf-8") as fh:
            relativ = fh.read().strip()
    except OSError:
        return gitdir
    return os.path.normpath(os.path.join(gitdir, relativ)) if relativ else gitdir


def _ref_sha(gitdir: str, faelles: str, refnavn: str):
    dele = refnavn.split("/")
    for mappe in (gitdir, faelles):
        try:
            with open(os.path.join(mappe, *dele), "r", encoding="utf-8") as fh:
                vaerdi = fh.read().strip()
        except OSError:
            continue
        if _er_fuld_sha(vaerdi):
            return vaerdi
    try:
        with open(os.path.join(faelles, "packed-refs"), "r", encoding="utf-8") as fh:
            for linje in fh:
                linje = linje.strip()
                if not linje or linje.startswith("#") or linje.startswith("^"):
                    continue
                dele = linje.split(" ", 1)
                if len(dele) == 2 and dele[1].strip() == refnavn and _er_fuld_sha(dele[0]):
                    return dele[0]
    except OSError:
        pass
    return None


def git_head(start: str | None = None, stop_ved: str | None = None) -> dict:
    """Læser git HEAD og returnerer sha, gitdir og eventuel årsag; fejl giver sha=None."""
    start = os.path.abspath(start or os.path.dirname(os.path.abspath(__file__)))
    gitdir = _git_mappe(start, stop_ved)
    if gitdir is None:
        return {"sha": None, "gitdir": None, "aarsag": "intet git-repo fundet over %s" % start}
    try:
        with open(os.path.join(gitdir, "HEAD"), "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read().strip()
    except OSError:
        return {"sha": None, "gitdir": gitdir,
                "aarsag": "HEAD kunne ikke laeses i %s" % gitdir}
    if head.startswith("ref:"):
        refnavn = head.split(":", 1)[1].strip()
        fuld = _ref_sha(gitdir, _faelles_gitmappe(gitdir), refnavn)
        if fuld is None:
            return {"sha": None, "gitdir": gitdir,
                    "aarsag": "refen %s (fra HEAD) er ikke skrevet endnu" % refnavn}
    elif _er_fuld_sha(head):
        fuld = head.lower()
    else:
        return {"sha": None, "gitdir": gitdir,
                "aarsag": "HEAD har en ukendt form: %.40r" % head}
    return {"sha": fuld[:GIT_SHA_LAENGDE], "gitdir": gitdir, "aarsag": None}


SNAPSHOT_SKEMA = 1


def _lf_sha256(sti: str) -> str:
    import hashlib
    with open(sti, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def kilde_identitet(model_sti: str, kvit, model: dict) -> dict:
    """Bygger kildeidentitet med model- og regnskabsfiler samt kvitteringsstatus."""
    tic = os.path.basename(model_sti)[len("model_"):-len(".json")]
    regnskab = []
    if isinstance(kvit, dict):
        for navn, h in sorted((kvit.get("kildefiler_sha256") or {}).items()):
            regnskab.append({"artifact_id": navn, "sha256": h})
    binding = (kvit or {}).get("_binding") or ("ingen_kvittering" if not kvit else "bekraeftet")
    return {
        "model": {"artifact_id": os.path.basename(model_sti), "sha256": _lf_sha256(model_sti)},
        "regnskabsfiler": regnskab,
        "kvittering": {"artifact_id": f"kilde_{tic}.json",
                       "schema_version": (kvit or {}).get("schema_version"),
                       "efterproevet": (kvit or {}).get("efterproevet"),
                       "binding": binding,
                       "filer_aendret": list((kvit or {}).get("_filer_aendret") or [])},
    }


def markedsdata(model: dict, kvit) -> dict:
    """Udtrækker markedsdata og valutaoprindelse fra model og kvittering."""
    kurs = (kvit or {}).get("kurs") or {}
    return {
        "klasse": "markedsdata",
        "spot_price": model.get("spot_price"),
        "spot_price_date": model.get("spot_price_date"),
        "pris_valuta": _valuta_kode(model.get("currency")),
        "regnskabsvaluta": (_valuta_kode(model.get("reporting_currency"))
                            or _valuta_kode(model.get("currency"))),
        # Kilden til regnskabsvalutaen, så et ERKLÆRET felt kan skelnes fra et UDLEDT.
        **valuta_kilde(model),
        "kvittering": {k: kurs.get(k) for k in ("status", "kvit_kurs", "kvit_dato",
                                                "kvit_kilde", "afvigelse", "hverdage", "grund")},
    }


def valuta_kilde(model: dict) -> dict:
    """Returnerer om regnskabsvalutaen er erklæret eller udledt af kursens valuta."""
    rap = _valuta_kode(model.get("reporting_currency"))
    ccy = _valuta_kode(model.get("currency"))
    if rap:
        return {"currency_source": "declared", "inferred_grund": None}
    return {"currency_source": "inferred",
            "inferred_grund": (f"'reporting_currency' mangler i modellen; regnskabsvalutaen er "
                               f"sat lig kursens valuta {ccy or '(mangler)'!r} ('currency').")}


def berig_koersel(res: dict, run_id: str | None = None, nu=None, model_sti: str | None = None,
                  koersel_id: str | None = None) -> dict:
    """Tilføjer kørselsmetadata (run_id, tid, snapshot-skema) til resultatet og returnerer det."""
    from datetime import datetime, timezone
    nu = nu or datetime.now(timezone.utc)
    sha = (res.get("metrics") or {}).get("git_commit") or "nongit"
    rid = run_id or f"{nu:%Y%m%dT%H%M%SZ}-{sha}"
    model_sha256 = None
    if model_sti:
        with open(model_sti, "rb") as _f:
            model_sha256 = hashlib.sha256(_f.read()).hexdigest()
    res["run"] = {"run_id": rid,
                  "genereret": nu.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "snapshot_skema": SNAPSHOT_SKEMA,
                  "model_sha256": model_sha256, "koersel_id": koersel_id}
    return res


COMPUTATION_STATUS_VALUES = ("CALCULATED", "BLOCKED")


BASIS_STATUS_VALUES = ("DECLARED", "FALLBACK", "NOT_APPLICABLE")


EVIDENCE_STATUS_VALUES = ("PROVENANCE_BOUND", "PROVENANCE_PARTIAL", "PROVENANCE_UNBOUND",
                          "NO_RECEIPT", "NO_COMPUTATION")


DECISION_STATUS_VALUES = ("USABLE", "NOT_USABLE", "NO_ENGINE_POLICY")


MODULSTATUS_FELTER = ("COMPUTATION_STATUS", "BASIS_STATUS", "EVIDENCE_STATUS", "DECISION_STATUS")


MODULSTATUS_DIAGNOSTIK = ("fcff_g_direction", "currency_source", "naer_graense", "beta_foelsomhed",
                          "model_forklaringsgab", "valuation_kind", "valuation_status",
                          "skoen_erstatninger", "skoen_anker_efter_erstatning",
                          "kerne_finansposter")


def evidens_status(kvittering) -> str:
    """Klassificerer kvitteringens evidens som PROVENANCE_BOUND/PARTIAL/UNBOUND eller uden kvittering."""
    if not isinstance(kvittering, dict):
        return "NO_RECEIPT"
    if kvittering.get("_binding") in ("aendret", "uden_aftryk"):
        return "PROVENANCE_UNBOUND"
    _skema = kvittering.get("schema_version")
    if not (isinstance(_skema, int) and _skema >= KVITTERING_SKEMA_KRAEVET):
        return "PROVENANCE_UNBOUND"
    if kvittering.get("_filer_aendret"):
        return "PROVENANCE_UNBOUND"
    if kvittering.get("hard_stops"):
        return "PROVENANCE_UNBOUND"
    if not (kvittering.get("kernefelter") or 0):
        return "PROVENANCE_UNBOUND"
    if (kvittering.get("kritiske_ubeviste") or kvittering.get("ser_opdigtet_ud")):
        return "PROVENANCE_PARTIAL"
    # Et MANGLENDE svar er ikke et ja: en kvittering uden 'andel_bevist' kan ikke melde
    # fuld dækning.
    _andel = kvittering.get("andel_bevist")
    if not num(_andel) or _andel < KILDEKRAV_FOR_KOEB:
        return "PROVENANCE_PARTIAL"
    return "PROVENANCE_BOUND"


def fire_modulstatusser(res: dict, kvittering) -> dict:
    """Sætter de fire modulstatusser på resultatet og returnerer det."""
    _m = res.get("metrics") or {}
    res["COMPUTATION_STATUS"] = ("CALCULATED" if res.get("calculation_status") == "CALCULATED"
                                 else "BLOCKED")
    # 'addback_applied' er den ERKLAEREDE vej; 'reported_fallback' sætter FCFF lig
    # rapporteret FCF. Mangler 'reverse_dcf', er svaret NOT_APPLICABLE.
    _basis = (_m.get("reverse_dcf") or {}).get("fcff_basis")
    res["BASIS_STATUS"] = {"addback_applied": "DECLARED",
                           "reported_fallback": "FALLBACK"}.get(_basis, "NOT_APPLICABLE")
    # Vægten er valgt FØR første udfald, så den ikke kan vælges efter resultatet.
    res["KALIBRERINGSVAEGT"] = {
        "reverse_dcf": 1.0 if res["BASIS_STATUS"] == "DECLARED" else 0.0,
        "reverse_dcf_foelsomhed": 1.0,
        "grund": res["BASIS_STATUS"],
    }
    # Rækkefølgen er reglen: en stoppet beregning har intet grundlag, så en kvittering kan
    # ikke bære en evidensdom om den (NO_COMPUTATION).
    res["EVIDENCE_STATUS"] = ("NO_COMPUTATION" if res["COMPUTATION_STATUS"] == "BLOCKED"
                              else evidens_status(kvittering))
    # DECISION_STATUS læser dommen og beslutningen, ikke loftet; ellers kunne en
    # politik-tærskel flytte et statusfelt.
    _g = res.get("gate") or {}
    if _g.get("verdict") == "HARD STOP":
        res["DECISION_STATUS"] = "NOT_USABLE"
    elif "engine_decision" not in _m:
        res["DECISION_STATUS"] = "NOT_USABLE"
    elif _m.get("engine_decision") is None:
        res["DECISION_STATUS"] = "NO_ENGINE_POLICY"
    elif _m.get("engine_decision") in ("BUY", "HOLD", "SELL"):
        res["DECISION_STATUS"] = "USABLE"
    else:
        res["DECISION_STATUS"] = "NOT_USABLE"
    return res


def modulstatus_brud(status: dict) -> list:
    """Returnerer en liste af ulovlige kombinationer mellem modulstatusser."""
    brud = []
    if (status.get("COMPUTATION_STATUS") == "BLOCKED"
            and status.get("DECISION_STATUS") == "USABLE"):
        brud.append("BLOCKED+USABLE")
    if (status.get("COMPUTATION_STATUS") == "BLOCKED"
            and status.get("EVIDENCE_STATUS") != "NO_COMPUTATION"):
        brud.append("TOM_T_BUNDET")
    return brud


def _base_er_fremfoert(res: dict) -> dict:
    m = res["metrics"]
    mk = m["market"] if "market" in m else {}
    sc = m["scenarios"] if "scenarios" in m else {}
    basis_navn = mk["eps_basis_used"] if "eps_basis_used" in mk else None
    ttm_basis = m["ttm_basis"] if "ttm_basis" in m else None
    t_years = sc["horizon_years"] if "horizon_years" in sc else None
    grundlag = mk["eps_core"] if "eps_core" in mk else None
    cagr = {}
    for navn in ("bull", "base", "bear"):
        s = sc[navn] if navn in sc else {}
        vaerdi = s["implied_eps_cagr"] if "implied_eps_cagr" in s else None
        eps = s["eps"] if "eps" in s else None
        forventet = None
        if (num(vaerdi) and num(eps) and num(grundlag) and grundlag > 0
                and num(t_years) and t_years > 0):
            forventet = (eps / grundlag) ** (1 / t_years) - 1
        cagr[navn] = (vaerdi, forventet)
    if basis_navn is None or t_years is None or not num(grundlag):
        verdict = (f"NOT_MEASURABLE: grundlaget findes ikke i dette svar "
                   f"(eps_basis_used={basis_navn!r}, eps_core={grundlag!r}, "
                   f"horizon_years={t_years!r})")
    elif not all(num(v) and num(f) and abs(v - f) <= 1e-9 for v, f in cagr.values()):
        verdict = "AFVIGER: vaeksten kan ikke genskabes som forward-formlen paa kernens grundlag"
    else:
        verdict = "FORWARD"
    return {"verdict": verdict, "grundlag": basis_navn, "periode_aar": t_years,
            "eps_basis": grundlag, "ttm_basis": ttm_basis,
            "cagr": {k: {"rapporteret": v, "forventet": f}
                     for k, (v, f) in sorted(cagr.items())},
            "lokalitet": "metrics.market.eps_basis_used + metrics.market.eps_core "
                         "+ metrics.scenarios.{base,bull,bear}.implied_eps_cagr"}


def _vaerdipapirer_rolle(res: dict) -> dict:
    m = res["metrics"]
    bal = m["balance"] if "balance" in m else {}
    felter = res["model_felter"] if "model_felter" in res else {}
    cash = felter["balance.cash_and_st_investments"] if "balance.cash_and_st_investments" in felter else None
    lti = felter["balance.long_term_investments"] if "balance.long_term_investments" in felter else None
    flag = (felter["balance.long_term_investments_is_surplus_cash"]
            if "balance.long_term_investments_is_surplus_cash" in felter else None)
    noteret = (felter["balance.marketable_equity_securities"]
               if "balance.marketable_equity_securities" in felter else None)
    nms = (felter["balance.non_marketable_securities"]
           if "balance.non_marketable_securities" in felter else None)
    t_shield = m["t_shield"] if "t_shield" in m else None
    buffer = bal["operating_cash_buffer"] if "operating_cash_buffer" in bal else None
    rapporteret = bal["surplus_cash"] if "surplus_cash" in bal else None
    if not (num(rapporteret) and num(buffer) and num(cash)):
        return {"verdict": (f"NOT_MEASURABLE: surplus_cash kan ikke efterproeves her "
                            f"(surplus_cash={rapporteret!r}, buffer={buffer!r}, cash={cash!r})"),
                "flag": flag, "post": lti, "noteret": noteret, "unoteret": nms, "medregnet": [],
                "surplus_forventet": None,
                "uenige": [], "lokalitet": "model.balance.cash_and_st_investments "
                                           "+ metrics.balance.surplus_cash"}
    effektiv = lti if (flag is True and num(lti) and lti > 0) else 0.0
    noteret_eff = noteret if (num(noteret) and noteret > 0) else 0.0
    nms_eff = nms * (1.0 - t_shield) if (num(nms) and nms > 0 and num(t_shield)) else 0.0
    forventet = max(0.0, cash + effektiv + noteret_eff + nms_eff - buffer)
    uenige = ([] if abs(rapporteret - forventet) <= 0.005 else
              [{"flag": flag, "post": lti, "noteret": noteret, "unoteret": nms,
                "rapporteret": rapporteret, "forventet": forventet}])
    medregnet = ([{"post": lti, "andel_af_surplus_cash": safe_div(lti, rapporteret)}]
                 if (flag is True and num(lti) and lti > 0) else [])
    if noteret_eff:
        medregnet = medregnet + [{"post": noteret,
                                  "andel_af_surplus_cash": safe_div(noteret, rapporteret)}]
    if nms_eff:
        medregnet = medregnet + [{"post": nms_eff, "brutto": nms,
                                  "andel_af_surplus_cash": safe_div(nms_eff, rapporteret)}]
    if flag not in (True, False, None):
        verdict = f"UKENDT_FLAG: {flag!r} er hverken true, false eller fravaerende"
    elif uenige:
        verdict = "AFVIGER: surplus_cash kan ikke genskabes med flaget og den noterede/unoterede post"
    elif noteret_eff:
        verdict = ("NOTERET_MEDREGNET: den noterede aktiepost (niveau 1) taeller uden flag - den "
                   "er likvid pr. definition, og afkastet er fjernet fra kerne-EPS")
    elif nms_eff:
        verdict = ("UNOTERET_MEDREGNET: unoterede vaerdipapirer taeller netto efter latent skat "
                   "(1 - t_shield)")
    elif flag is False:
        verdict = ("MEDREGNET_INGEN: flaget staar false — posten taeller ikke, og formlen holder. "
                   "At reglen kan sige nej er maalt i dens mutation, ikke i dette svar")
    elif flag is None:
        # Flaget styrer kun, når det ER sat; et fraværende flag betyder 'posten tæller ikke'.
        verdict = ("MEDREGNET_INGEN: modellen erklaerer intet flag for posten — den taeller ikke, "
                   "og det er ikke det samme som at flaget styrede den")
    else:
        verdict = "FLAG_STYRER"
    return {"verdict": verdict, "flag": flag, "post": lti, "noteret": noteret, "unoteret": nms,
            "medregnet": medregnet,
            "surplus_forventet": forventet, "rapporteret": rapporteret, "uenige": uenige,
            "lokalitet": "model.balance.long_term_investments_is_surplus_cash "
                         "+ model.balance.marketable_equity_securities "
                         "+ model.balance.non_marketable_securities "
                         "+ model.balance.cash_and_st_investments "
                         "+ metrics.balance.{surplus_cash,operating_cash_buffer}"}


def _pengestroemsbase(res: dict) -> dict:
    m = res["metrics"]
    svar = m["dcf_start_flow"] if "dcf_start_flow" in m else None
    ttm = m["ttm"] if "ttm" in m else {}
    faktisk = ttm["fcff_after_sbc"] if "fcff_after_sbc" in ttm else None
    navn = m["dcf_cash_flow_basis"] if "dcf_cash_flow_basis" in m else None
    if not (num(svar) and num(faktisk)):
        verdict = (f"NOT_MEASURABLE: basen kan ikke laeses i dette svar "
                   f"(dcf_start_flow={svar!r}, ttm.fcff_after_sbc={faktisk!r})")
    elif abs(svar - faktisk) > 1e-9:
        verdict = ("AFVIGER: reglens startpengestroem og 'ttm.fcff_after_sbc' er ikke samme tal")
    elif navn is None:
        verdict = "NAVN_MANGLER: basen kan ikke laeses ud af svaret"
    elif navn != NEGATIV_REGEL_BASE_LABEL:
        verdict = f"AFVIGER: svarets navn {navn!r} hoerer ikke til basen {NEGATIV_REGEL_BASE!r}"
    else:
        verdict = "EFTER_SBC"
    return {"verdict": verdict, "base": NEGATIV_REGEL_BASE, "navn_i_svar": navn,
            "dcf_start_flow": svar, "ttm_fcff_after_sbc": faktisk,
            "lokalitet": "metrics.dcf_start_flow (== NEGATIV_REGEL_BASE) "
                         "+ metrics.ttm.fcff_after_sbc + metrics.dcf_cash_flow_basis"}


def _retning_er_envejs(eps_gren: set, penge_gren: set, penge: set) -> dict:
    if penge:
        verdict = (f"LAESER_PENGESTROEM: skrivningen til scenariet laeser {sorted(penge)} "
                   "— retningen er ikke envejs")
    elif not eps_gren and not penge_gren:
        verdict = ("IKKE_MAALBAR_I_SVARET: hverken scenariegrenen eller pengestroemsgrenen findes "
                   "her (DCF'en er ikke regnet for denne model), saa retningen er maalt i KILDEN")
    else:
        verdict = "ENVEJS"
    return {"verdict": verdict,
            "statisk": {"pengestroemsfelter_laest": sorted(penge)},
            "eps_gren": sorted(eps_gren), "pengestroems_gren": sorted(penge_gren),
            "lokalitet": "kilden: skrivninger til 'scen' + metrics.scenarios "
                         "+ metrics.dcf + metrics.dcf_start_flow"}


def _retning_fra_svar(res: dict) -> dict:
    penge = _RETNING_PENGEFELTER_LAEST
    m = res["metrics"]
    sc = m["scenarios"] if "scenarios" in m else {}
    dcf = m["dcf"] if "dcf" in m else {}
    eps_gren, penge_gren = set(), set()
    for navn, s in sc.items():
        if isinstance(s, dict):
            eps_gren |= {f"scenarios.{navn}.{k}" for k in s}
    for navn in ("pv_per_share", "pv_per_share_maintenance_capex"):
        if navn in dcf and num(dcf[navn]):
            penge_gren.add(f"dcf.{navn}")
    if "dcf_start_flow" in m and num(m["dcf_start_flow"]):
        penge_gren.add("dcf_start_flow")
    ud = _retning_er_envejs(eps_gren, penge_gren, penge)
    ud["statisk"]["skrivninger_til_scen"] = _RETNING_SKRIVNINGER_TIL_SCEN
    return ud


SEMANTIK_MAALERE = {
    "base_periode": _base_er_fremfoert,
    "retning": _retning_fra_svar,
    "vaerdipapirer": _vaerdipapirer_rolle,
    "pengestroemsbase": _pengestroemsbase,
}


def semantik(res: dict) -> dict:
    """Evaluerer de fire semantikdefinitioner; kaster KeyError hvis en definition mangler en måler."""
    ukendte = [n for n in SEMANTIK_DEFINITIONER if n not in SEMANTIK_MAALERE]
    if ukendte:
        raise KeyError(f"definition uden maaler: {ukendte} — hver definition kraever en dommer")
    ud = {}
    for navn in SEMANTIK_RAEKKEFOELGE:
        maalt = SEMANTIK_MAALERE[navn](res)
        ud[navn] = {"definition": SEMANTIK_DEFINITIONER[navn],
                    "verdict": maalt["verdict"], "maal": maalt}
    return ud


NAER_GRAENSE_AFSTAND = 0.15


def naer_graense_markoer(mos, krav, pris=None, central=None, taerskel=None, koebskurs=None) -> dict:
    """Markerer om kursen er nær salgsgrænsen og købskravet; returnerer afstande og booleans."""
    t = NAER_GRAENSE_AFSTAND if taerskel is None else taerskel
    salg = (1 + krav) * central if (num(krav) and num(central)) else None
    afs_salg = abs(pris - salg) / salg if (num(pris) and salg and salg > 0) else None
    # Med en koebskurs maales den relative afstand til kursen; uden er den gamle
    # 5-argument-form (MoS mod kravet) uændret.
    afs_koeb = ((abs(pris - koebskurs) / koebskurs)
                if (num(pris) and num(koebskurs) and koebskurs > 0)
                else (abs(mos - krav) if (num(mos) and num(krav)) else None))
    return {
        "bindende_margin": mos,
        "afstand_salgsgraense": afs_salg,
        "naer_salgsgraense": bool(afs_salg is not None and afs_salg <= t),
        "afstand_koebskrav": afs_koeb,
        "naer_koebskrav": bool(afs_koeb is not None and afs_koeb <= t),
    }


BETA_FOELSOMHED_BEGRUNDELSE = ("regressionsbetaen i stedet for bottom-up "
                               "- ingen beslutning, kun en foelsomhedsmaaling")


def beta_foelsomhed_beregn(model: dict, res: dict, kvit) -> dict:
    """Kører dommen med opregnet/regressionsbeta og rapporterer om noget flytter sig; fejl giver status i stedet for at kaste."""
    ud = {"status": None, "beslutningsmagt": False, "dom_afhaenger_af_beta": False,
          "hvad_flytter": [], "beta_bottom_up": None, "beta_regression": None,
          "bottom_up": None, "regression": None}
    M = res.get("metrics") or {}
    b = M.get("beta") if isinstance(M.get("beta"), dict) else {}
    if str(M.get("track") or "").strip().upper() != "I" or not b:
        ud["status"] = "ikke beregnet: ikke Spor I (ingen beta i beregningen)"
        return ud
    reg = b.get("regression")
    ud["beta_regression"] = reg
    if not num(reg):
        ud["status"] = "ikke beregnet: modellen har ingen regressionsbeta ('beta')"
        return ud
    if not num(b.get("unlevered")):
        ud["status"] = ("ikke beregnet: bottom-up bruges ikke (modellen bruger allerede en "
                        "regressionsbeta eller sin egen relevering)")
        ud["beta_bottom_up"] = None
        return ud
    ud["beta_bottom_up"] = b.get("brugt")

    def _side(r):
        met, g = r.get("metrics") or {}, r.get("gate") or {}
        mos, krav = met.get("margin_of_safety"), met.get("required_mos_applied")
        beta = met.get("beta") if isinstance(met.get("beta"), dict) else {}
        kurs = (met.get("market") or {}).get("spot_price")
        central = met.get("vaerdi_central")
        return {"beta": beta.get("brugt"), "ke": met.get("ke"), "wacc": met.get("wacc"),
                "fair": met.get("fair_pv_effective"), "mos": mos, "krav": krav,
                "dom": met.get("engine_decision"), "loft": g.get("max_rating"),
                "verdict": g.get("verdict"),
                "koebskrav_naaet": (mos >= krav) if (num(mos) and num(krav)) else None,
                "under_salgsgraense": (_mindst_rel((1 + krav) * central, kurs)
                                       if (num(krav) and num(central) and num(kurs)) else None)}

    try:
        kopi = copy.deepcopy(model)
        kopi["beta_begrundelse"] = BETA_FOELSOMHED_BEGRUNDELSE
        # Samme officielle vej som dommen, saa klemningen ogsaa gaelder beta-proeven.
        r2, _ = officiel_dom(kopi, copy.deepcopy(kvit))
    except Exception as e:  # en diagnose maa aldrig vaelte dommen
        ud["status"] = f"ikke beregnet: fejl i diagnosekoerslen ({type(e).__name__}: {e})"
        return ud
    ny = _side(r2)
    if ny["beta"] != reg:
        ud["status"] = "ikke beregnet: diagnosekoerslen brugte ikke regressionsbetaen"
        return ud
    ud["bottom_up"], ud["regression"] = _side(res), ny
    for felt, navn in (("dom", "dom"), ("loft", "loft"), ("koebskrav_naaet", "side af koebskravet"),
                       ("under_salgsgraense", "side af salgsgraensen")):
        if ud["bottom_up"][felt] != ny[felt]:
            ud["hvad_flytter"].append(navn)
    ud["dom_afhaenger_af_beta"] = bool(ud["hvad_flytter"])
    ud["status"] = "beregnet"
    return ud


def model_forklaringsgab_beregn(res: dict) -> dict:
    """Måler kurs over Bull-PV og metodespænd; returnerer et diagnose-dict uden beslutningsmagt."""
    M = res.get("metrics") or {}
    market = M.get("market") if isinstance(M.get("market"), dict) else {}
    scen = M.get("scenarios") if isinstance(M.get("scenarios"), dict) else {}
    bull = scen.get("bull") if isinstance(scen.get("bull"), dict) else {}
    kurs, bull_pv = market.get("spot_price"), bull.get("pv")
    opt, fors = M.get("vaerdi_optimistisk"), M.get("vaerdi_forsigtig")
    # Metodespaendet findes uafhaengigt af Bull-scenariet og er en note, ikke et loft.
    sp = opt / fors if (num(opt) and num(fors) and opt > 0 and fors > 0) else None
    ud = {"kurs": kurs, "bull_pv": bull_pv, "forhold": None, "kurs_over_bull": False,
          "metodespaend": sp, "metoder_uenige": bool(num(sp) and sp > 3.0)}
    if not (num(kurs) and num(bull_pv)) or bull_pv <= 0:
        return ud
    ud["forhold"] = kurs / bull_pv
    ud["kurs_over_bull"] = bool(ud["forhold"] > 1.0)
    return ud


def vaerdiansaettelsens_art(res: dict) -> dict:
    """Klassificerer værdiansættelsens art og status (DCF_I eller INGEN, AVAILABLE eller NOT_APPLICABLE)."""
    # AVAILABLE betyder KUN 'en værdi er regnet', ikke 'brugbar' - det ejer DECISION_STATUS.
    M = res.get("metrics") or {}
    track = str(M.get("track") or "").strip().upper()
    if track == "I" and isinstance(M.get("reverse_dcf"), dict):
        kind, har_vaerdi = "DCF_I", True
        grund = "'track' = I, og 'metrics.reverse_dcf' findes"
    else:
        kind, har_vaerdi = "INGEN", False
        grund = (f"ingen metodefelter for track {track or 'mangler'!r} "
                 "(beregningen kan vaere stoppet)")
    return {"kind": kind, "grund": grund,
            "status": "AVAILABLE" if har_vaerdi else "NOT_APPLICABLE"}


def _uden_konsensus_base(model, anker):
    # Basen, der ville vaere brugt uden konsensus: ankeret, hvis erstatning fandt sted,
    # ellers modellens eget base-EPS.
    zb = (anker or {}).get("scenarie_eps_base") or {}
    if zb.get("erstattet") is True and num(zb.get("anker")):
        return zb["anker"]
    V = model.get("valuation") if isinstance(model.get("valuation"), dict) else {}
    sc = V.get("scenarios") if isinstance(V.get("scenarios"), dict) else {}
    return (sc.get("base") or {}).get("eps") if isinstance(sc.get("base"), dict) else None


def kerne_finansposter_beregn(res: dict) -> dict:
    """Returnerer andre finansposter netto og eventuelt skattejusteret fradrag."""
    M = res.get("metrics") or {}
    f, t = (M.get("ttm") or {}).get("other_financial_net"), M.get("t_eff")
    if num(f):
        return {"status": "felt", "ttm": f,
                "fradrag_efter_skat": f * (1 - t) if num(t) else None}
    return {"status": "mangler", "ttm": None, "fradrag_efter_skat": 0.0}
