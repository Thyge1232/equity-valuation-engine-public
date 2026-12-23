"""Anvender skønankre på en model i to gennemløb (Pass 1/Pass 2).
Input er model og ankerstatus; output er den justerede model og listen af erstatninger."""
from __future__ import annotations

import copy
import statistics

from engine.config import MODEL_STI_NOEGLE, SKOEN_EPS_KILDE_NOEGLE, num
from engine.estimates import _konsensus_scenarie_eps
from engine.helpers import vedligeholdelses_sti_maal
from engine.pipeline import run
from engine.provenance import _uden_konsensus_base


_4C_CAGR_GRAENSE = 0.35


_4C_BEAR_CAP = 0.80


_4C_BULL_BASIS = 1.15


_4C_BULL_TILLAEG = 0.20


def _moden_multipel_4c(met2, nye, p50_ni=None):
    """Modner mekanisk exit_multiple kontinuerligt mod fpe ved hypervækst (> 35 %)
    og lavvækst (< basisrate-median p50_ni)."""
    bc = ((met2.get("scenarios") or {}).get("base") or {}).get("implied_eps_cagr")
    fpe = (met2.get("multipel_benchmark") or {}).get("fundamental_flertrins_pe")
    bm0 = nye.get("base")
    if not (num(bc) and num(fpe) and fpe > 0 and num(bm0) and bm0 > fpe):
        return None
    if bc > _4C_CAGR_GRAENSE:
        w = _4C_CAGR_GRAENSE / bc
        _bull_k = _4C_BULL_BASIS + _4C_BULL_TILLAEG * w
        _type = "hyper"
    elif num(p50_ni) and p50_ni > 0 and bc < p50_ni:
        w = max(0.0, bc / p50_ni)
        _bull_k = 1.20 + 0.15 * w
        _type = "lavvaekst"
    else:
        return None
    bm_ny = fpe + (bm0 - fpe) * w
    nye["base"] = bm_ny
    nye["bear"] = min(nye["bear"], _4C_BEAR_CAP * bm_ny)
    nye["bull"] = min(nye["bull"], _bull_k * bm_ny)
    return f"[4c] modnet ({_type}) ved base-CAGR {bc:.1%} (w={w:.2f}, fpe={fpe:.1f}x)"


def anvend_skoen_anker(model, anker, status, M1=None):
    """Anvender skønankre og mekaniske regler på en kopi af modellen.
    Returnerer (ny model, liste af erstatninger); original modellen ændres ikke."""
    kopi = copy.deepcopy(model)
    ud = []

    def _u(navn):
        return status.get(navn) if isinstance(status, dict) else None

    def _post(navn):
        p = anker.get(navn) if isinstance(anker, dict) else None
        return p if isinstance(p, dict) else {}

    def _mekanisk_risiko():
        """Mekaniske risikoscorer paa moat_org = max(roic, roic_tangible) - wacc.
        Reglen tier, naar et led ikke kan maales, saa [Risikoscorer] staar som foer."""
        if not isinstance(M1, dict):
            return
        M = M1
        T, R, B = M.get("ttm") or {}, M.get("returns") or {}, M.get("balance") or {}
        _bal_m = kopi.get("balance") or {}
        gw = B.get("goodwill_pct_of_equity")
        if not num(gw) and num(_bal_m.get("goodwill")) and num(_bal_m.get("equity")) and _bal_m["equity"] > 0:
            gw = _bal_m["goodwill"] / _bal_m["equity"]
        sbc_pct = (T["sbc"] / T["revenue"]
                   if num(T.get("sbc")) and num(T.get("revenue")) and T["revenue"] else None)
        acc = 1.5
        if num(gw):
            if gw > 0.50:
                acc = max(acc, 3.0)
            elif gw > 0.30:
                acc = max(acc, 2.5)
            elif gw > 0.15:
                acc = max(acc, 2.0)
        if _bal_m.get("had_goodwill_impairment"):
            acc = max(acc, 3.5)
        if num(sbc_pct) and sbc_pct > 0.10:
            acc += 0.5
        acc = min(5.0, acc)
        fcf, nd, nopat = T.get("fcf_reported"), B.get("net_debt"), T.get("nopat")
        if num(fcf) and fcf < 0:
            bal = 4.0
        elif num(nd) and nd <= 0:
            bal = 1.5
        elif num(nd) and num(nopat) and nopat > 0:
            bal = min(4.0, round((1.5 + min(2.5, 0.5 * nd / nopat)) * 2) / 2)
        else:
            bal = None
        rt = R.get("roic_tangible")
        r_roic = R.get("roic")
        if num(r_roic) and num(rt):
            mo = max(r_roic, rt)
        elif num(rt):
            mo = rt
        elif num(r_roic):
            mo = r_roic
        else:
            mo = None
        moat = (mo - M["wacc"]) if (num(mo) and num(M.get("wacc"))) else None
        if num(moat):
            st = 2.0 if moat >= 0.15 else 2.5 if moat >= 0.05 else 3.0 if moat >= 0 else 4.0
            std = ((kopi.get("peer_set") or {}).get("spredning_beta") or {}).get("std_ebit_10aar_pct")
            if (kopi.get("cyclical") or {}).get("er_cyklisk") or (num(std) and std >= 35):
                st += 0.5
            st = min(5.0, st)
        else:
            st = None
        if all(num(x) for x in (acc, bal, st)):
            kopi["risk_scores"] = {"accounting": acc, "balance": bal, "structural": st}

    _mekanisk_risiko()
    # En brugbar konsensus erstatter EPS, fase 1 og fase 2 direkte i alle zoner;
    # grenen nedenfor gaelder kun, naar konsensus ikke kan bruges.
    _k = _post("anker_konsensus")
    _kons = bool(_k.get("brugbar"))
    # Det mekaniske base_case gates paa omsaetningsbenets rev_ok + friskhed, ikke EPS.
    _bc_forslag = _k.get("base_case")
    if (isinstance(_bc_forslag, dict) and _k.get("rev_ok") is True
            and (_k.get("friskhed") or {}).get("ok") is True):
        _bc = kopi.get("base_case")
        if not isinstance(_bc, dict):
            _bc = kopi["base_case"] = {}
        for _felt in ("revenue", "ebit", "years"):
            _gammel = _bc.get(_felt)
            _bc[_felt] = _bc_forslag[_felt]
            ud.append({"gruppe": "base_case", "felt": "base_case.%s" % _felt,
                       "model": _gammel, "anker": _bc_forslag[_felt], "zone": "alle",
                       "kilde": "konsensus",
                       "grund": "mekanisk fra Yahoos omsaetningskonsensus"})
    V = kopi.get("valuation") if isinstance(kopi.get("valuation"), dict) else None
    if _kons:
        _eps = _konsensus_scenarie_eps(_k)
        if _eps and V and _u("scenarie_eps_base") != "gyldig":
            _sc = V.setdefault("scenarios", {})
            for _navn in ("bear", "base", "bull"):
                _sc.setdefault(_navn, {})["eps"] = _eps[_navn]
            ud.append({"gruppe": "scenarie_eps_base", "kilde": "konsensus",
                       "felt": "valuation.scenarios.bear/base/bull.eps",
                       "model": _post("scenarie_eps_base").get("model"),
                       "anker": _eps["base"], "zone": "alle",
                       "grund": "brugbar konsensus uden gyldig begrundelse"})
    else:
        # Base-EPS erstattes i ydre/uden_for, når posten siger 'erstattet' og begrundelse
        # mangler; Bear og Bull røres aldrig, og grenen står før DCF-værnet.
        zb = _post("scenarie_eps_base")
        if (_u("scenarie_eps_base") != "gyldig" and zb.get("zone") in ("ydre", "uden_for")
                and zb.get("erstattet") is True and num(zb.get("anker")) and V):
            _sc = V.setdefault("scenarios", {}).setdefault("base", {})
            _sc["eps"] = zb["anker"]
            ud.append({"gruppe": "scenarie_eps_base", "felt": "valuation.scenarios.base.eps",
                       "model": zb.get("model"), "anker": zb["anker"], "zone": zb["zone"],
                       "erstattet": True,
                       "grund": "%s, ankeret naermest midten, uden gyldig begrundelse"
                                % zb["zone"]})
    D = kopi.get("dcf") if isinstance(kopi.get("dcf"), dict) else None

    def _mekanisk_multipel():
        """Median af de tre ankre, bear/bull klemt, 25/50/25.
        Kaldes efter DCF-erstatningen (og for modeller uden DCF), saa fpe_org er regnet paa de
        vaekstrater, dommen bruger; reglen er obligatorisk, naar ankrene findes."""
        if not V:
            return
        _met2 = (run(copy.deepcopy(kopi)).get("metrics") or {})
        _mb2 = _met2.get("multipel_benchmark") or {}
        _baand2 = _mb2.get("_bench_baand")
        _cands = [x for x in _baand2 if num(x) and x > 0] if isinstance(_baand2, list) else []
        if not _cands:
            return
        _sc = V.setdefault("scenarios", {})
        _base = statistics.median(_cands)
        # Intet 0,65x-gulv paa Bear (maa aldrig loefte Bear over laveste anker);
        # 1,35x-loft paa Bull bevares mod naevner-eksplosion ved historisk EPS naer nul (P/E -> +inf).
        _nye = {"bear": min(min(_cands), 0.80 * _base), "base": _base,
                "bull": min(max(max(_cands), 1.20 * _base), 1.35 * _base)}
        _p50_ni = (_post("scenarie_eps_base") or {}).get("p50")
        _grund_4c = _moden_multipel_4c(_met2, _nye, p50_ni=_p50_ni)
        _grund = ("median af de tre ankre, bear <= 0,80x base (ned til laveste anker), "
                  "bull i [1,20; 1,35]x base"
                  + (f"; {_grund_4c}" if _grund_4c else ""))
        for _navn in ("bear", "base", "bull"):
            _s = _sc.get(_navn) if isinstance(_sc.get(_navn), dict) else _sc.setdefault(_navn, {})
            _gammel = _s.get("exit_multiple")
            _s["exit_multiple"] = _nye[_navn]
            ud.append({"gruppe": "multipel",
                       "felt": "valuation.scenarios.%s.exit_multiple" % _navn,
                       "model": _gammel, "anker": _nye[_navn],
                       "zone": _post("multipel").get("zone"),
                       "erstattet": True, "kilde": "mekanisk_3anker",
                       "grund": _grund})
        for _navn, _p in (("bear", 0.25), ("base", 0.50), ("bull", 0.25)):
            _s = _sc.get(_navn) if isinstance(_sc.get(_navn), dict) else _sc.setdefault(_navn, {})
            _gammel = _s.get("probability")
            _s["probability"] = _p
            ud.append({"gruppe": "sandsynligheder",
                       "felt": "valuation.scenarios.%s.probability" % _navn,
                       "model": _gammel, "anker": _p,
                       "zone": _post("sandsynligheder").get("zone"),
                       "erstattet": True, "kilde": "mekanisk_25_50_25",
                       "grund": "faste vaegte 25/50/25"})

    if not D:
        _mekanisk_multipel()
        return kopi, ud

    # Fase 1: ankeret erstatter kun, når det ligger naermere P50 end modellens eget skoen
    # (retningskontrol som scenarie_eps_base).
    z1 = _post("fase1_vaekst")
    brugt1 = (D.get("phase1") or {}).get("growth")
    if z1.get("kilde") == "konsensus":
        if num(_k.get("fase1_growth")) and _u("fase1_vaekst") != "gyldig":
            D.setdefault("phase1", {})["growth"] = _k["fase1_growth"]
            brugt1 = _k["fase1_growth"]
            ud.append({"gruppe": "fase1_vaekst", "felt": "dcf.phase1.growth",
                       "model": z1.get("model"), "anker": _k["fase1_growth"],
                       "zone": z1.get("zone"), "kilde": "konsensus",
                       "grund": "konsensusbenet i alle zoner"})
    elif (_u("fase1_vaekst") != "gyldig" and z1.get("zone") in ("ydre", "uden_for")
            and num(z1.get("anker"))
            and z1.get("p50") is not None and num(z1.get("model"))
            and abs(z1["anker"] - z1["p50"]) < abs(z1["model"] - z1["p50"])):
        D.setdefault("phase1", {})["growth"] = z1["anker"]
        brugt1 = z1["anker"]
        ud.append({"gruppe": "fase1_vaekst", "felt": "dcf.phase1.growth",
                   "model": z1.get("model"), "anker": z1["anker"], "zone": z1["zone"],
                   "grund": "%s uden gyldig begrundelse" % z1["zone"]})
    st_t = _post("terminal_vaekst")
    brugt_t = D.get("terminal_g")
    # Terminalvaeksten erstattes foerst, saa fase 2 bygges paa den faktiske vaerdi.
    if (_u("terminal_vaekst") != "gyldig" and st_t.get("zone") in ("ydre", "uden_for")
            and num(st_t.get("anker")) and num(st_t.get("model"))
            and st_t["anker"] < st_t["model"]):
        D["terminal_g"] = st_t["anker"]
        brugt_t = st_t["anker"]
        ud.append({"gruppe": "terminal_vaekst", "felt": "dcf.terminal_g",
                   "model": st_t.get("model"), "anker": st_t["anker"], "zone": st_t["zone"],
                   "grund": "%s uden gyldig begrundelse" % st_t["zone"]})
    z2 = _post("fase2_vaekst")
    g2 = (D.get("phase2") or {}).get("growth")
    # Midtpunktet gaar paa det ben, fase 1 faktisk brugte (kilde), ikke paa EPS.
    if z1.get("kilde") == "konsensus":
        if num(brugt1) and num(brugt_t) and _u("fase2_vaekst") != "gyldig":
            nyt = (brugt1 + brugt_t) / 2.0
            D.setdefault("phase2", {})["growth"] = nyt
            ud.append({"gruppe": "fase2_vaekst", "felt": "dcf.phase2.growth", "model": g2,
                       "anker": nyt, "zone": (z2.get("zone") or "ukendt"),
                       "kilde": "konsensus",
                       "grund": "midtpunkt i begge retninger"})
    # Fase 2 erstattes kun nedad: et skoen under intervallet er den forsigtige side.
    elif (_u("fase2_vaekst") != "gyldig" and num(g2) and num(brugt1) and num(brugt_t)
            and g2 > max(brugt1, brugt_t) + 1e-12):
        nyt = (brugt1 + brugt_t) / 2.0
        D.setdefault("phase2", {})["growth"] = nyt
        ud.append({"gruppe": "fase2_vaekst", "felt": "dcf.phase2.growth", "model": g2,
                   "anker": nyt, "zone": (z2.get("zone") or "ukendt"),
                   "grund": "uden for [min(g1,gT); max(g1,gT)] uden gyldig begrundelse"})
    # Baandet laeses efter alle DCF-erstatninger, saa fpe_org er regnet paa de vaekstrater,
    # dommen bruger. En ekstra run() paa kopien er den enkleste rigtige vej til de tre ankre.
    _mekanisk_multipel()
    return kopi, ud


def run_med_anker(model):
    """Kører modellen i to gennemløb med skønankre og returnerer det endelige resultat.
    Ugyldige eller ikke-Spor-I modeller returnerer første gennemløb uændret."""
    # Fjern numerisk incremental_roic foer r1, saa tidlig retur heller ikke laekker feltet.
    _har_ir = num(model.get("incremental_roic"))
    _m1 = copy.deepcopy(model) if _har_ir else model
    _raa_ir = _m1.pop("incremental_roic") if _har_ir else None
    r1 = run(_m1)
    M1 = r1.get("metrics") or {}
    anker = M1.get("skoen_anker")
    if M1.get("track") != "I" or not anker:
        return run(model) if _har_ir else r1
    kopi, erst = anvend_skoen_anker(_m1, anker, M1.get("skoen_begrundelse_status") or {}, M1)
    # Et erklæret afkast på ny kapital har ingen kilde; målt ROIC styrer stien.
    if _har_ir:
        _rd = ((M1.get("returns") or {}).get("rd_adjusted") or {}).get("roic_rd_adjusted")
        _rn = _rd if num(_rd) else (M1.get("returns") or {}).get("roic")
        erst.append({"gruppe": "incremental_roic", "felt": "incremental_roic",
                     "model": _raa_ir, "anker": _rn, "zone": "alle",
                     "kilde": "maalt_afkast",
                     "grund": "erklaeret afkast paa ny kapital uden kilde; det maalte bruges"})
    # Diagnose: hvilken EPS-kilde der blev brugt, og basen uden konsensus.
    r1["eps_kilde"] = "model"
    r1["eps_uden_konsensus"] = _uden_konsensus_base(model, anker)
    # Den erklaerede incremental_roic-post alene maa ikke udloese Pass 2, saa feltet er uden magt over outputtet.
    if not any(e.get("gruppe") != "incremental_roic" for e in erst):
        M1["skoen_erstatninger"] = erst
        return r1
    # Salgsgulvet gaelder ikke, naar base-EPS kommer fra konsensus; flaget baeres paa
    # modellens kopi, saa kun denne koersel (og dens alternativaeng) ser det.
    if any(e.get("gruppe") == "scenarie_eps_base" and e.get("kilde") == "konsensus"
           for e in erst):
        kopi[SKOEN_EPS_KILDE_NOEGLE] = "konsensus"
    # En MAALT investeringscyklus saetter vedligeholdelses-capex foer DCF'en;
    # 0,95 x capex værner mod PPA-amortisering, naar PPA goer T["da"] >= capex.
    _cyk806 = vedligeholdelses_sti_maal(model.get(MODEL_STI_NOEGLE),
                                        ttm_omsaetning=(M1.get("ttm") or {}).get("revenue"),
                                        ttm_capex=(M1.get("ttm") or {}).get("capex"),
                                        ticker=M1.get("ticker"))
    if _cyk806[0]:
        _ttm806 = M1.get("ttm") or {}
        _da806 = _ttm806.get("da_materiel") if num(_ttm806.get("da_materiel")) else _ttm806.get("da")
        _capex806 = _ttm806.get("capex")
        if num(_da806) and _da806 > 0 and num(_capex806) and abs(_capex806) > 0:
            kopi["maintenance_capex"] = min(_da806, 0.95 * abs(_capex806))
    r2 = run(kopi)
    _rens_pass2_noter(r2, erst)
    _4c_grunde = [e.get("grund") or "" for e in erst
                  if e.get("gruppe") == "multipel" and "[4c]" in (e.get("grund") or "")]
    if _4c_grunde:
        if "(lavvaekst)" in _4c_grunde[0]:
            r2.setdefault("gate", {}).setdefault("notes", []).append(
                "[4c] Multipelmodning aktiv paa lavvaekst (< basisrate-median): anker daempet mod fundamental P/E.")
        else:
            r2.setdefault("gate", {}).setdefault("notes", []).append(
                "[4c] Multipelmodning aktiv paa hyper-vaekst (> 35 % CAGR): anker daempet mod fundamental P/E.")
    r2["eps_kilde"] = "konsensus" if kopi.get(SKOEN_EPS_KILDE_NOEGLE) else "model"
    r2["eps_uden_konsensus"] = r1["eps_uden_konsensus"]
    M2 = r2.setdefault("metrics", {})
    M2["skoen_anker_efter_erstatning"] = M2.get("skoen_anker")
    M2["skoen_anker"] = anker
    # Erstatningen markeres i selve posten, fordi købsbeslutningen ikke må læse
    # skoen_erstatninger; et erstattet skøn spærrer ikke.
    for _e in erst:
        if isinstance(anker.get(_e.get("gruppe")), dict):
            anker[_e["gruppe"]]["erstattet"] = True
    M2["skoen_begrundelse_status"] = M1.get("skoen_begrundelse_status")
    M2["skoen_erstatninger"] = erst
    return r2


_MULTIPEL_PASS2_NOTE = (
    "[Multipel-benchmark] ℹ️ Scenariernes exit-multipler er sat mekanisk fra "
    "3-anker-medianen; benchmarks står i metrics.multipel_benchmark.")


def _rens_pass2_noter(r2, erst):
    """Fjerner foraeldede Pass-1-noter i Pass 2, naar ankeret har erstattet gruppen."""
    notes = (r2.get("gate") or {}).get("notes")
    if not isinstance(notes, list):
        return
    if any(e.get("gruppe") == "multipel" and e.get("erstattet") for e in erst):
        notes[:] = [
            _MULTIPEL_PASS2_NOTE if "[Multipel-benchmark]" in n and "Analytikerens base-multipel" in n else n
            for n in notes]
