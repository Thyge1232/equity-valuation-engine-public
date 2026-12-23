"""Spor I: vækstloft, marginloft, risiko og arbejdskapital.
Input er model og mellemresultater; output er vækst-/risikomål og opdateret ratingloft."""

from typing import NamedTuple

from engine.config import POLICY, RISIKO_LOFT, SOFTWARE_BRANCHER, num, safe_div, strengeste, taksonomi
from engine.helpers import NWC_BALANCE_FELTER, kraevet_vaekst, nwc_kredsloeb


class VaekstLoftResultat(NamedTuple):
    nwc: object
    base_rf: object
    cc: object
    g5: object
    g5_cyklus: object
    g_cyklus: object
    max_rating: object
    penalty: object
    total_rf: object


def _rt1_vaekst_loft(B, T, _fx, _fx_rec, acc, bal, base_mult, dcf_growth_capex, ebit_core, equity, errors, ev, fcf, fcff, fcff_sbc, g_fcff, g_fcff_sbc, goodwill, goodwill_pct, goodwill_samlet, is_buy, m, max_rating, moat_spread, nopat, notes, rdcf, red_pa, rev, rf, roic, ronic_t, salgsgulv, scen, shares, struc, t_eff, wacc, warnings, rd_adjusted=None, eps_kilde="model"):
    g_cyklus = rdcf(fcff_sbc + dcf_growth_capex) if (num(fcff_sbc) and num(dcf_growth_capex)
                                                     and dcf_growth_capex > 0) else None
    # Hvad kraever kursen af de naeste fem aar med laast terminalvaekst? Samme terminalform og
    # RONIC_T-kilde som DCF'en; uden positivt NOPAT staar den gamle form.
    _nopat_t = nopat if (num(nopat) and nopat > 0) else None
    g5 = kraevet_vaekst(ev, wacc, fcff_sbc, terminal_g=min(0.025, rf),
                        nopat_start=_nopat_t, ronic_terminal=ronic_t)
    _r_ny_rev = m.get("incremental_roic")
    if not num(_r_ny_rev):
        _r_ny_rev = (rd_adjusted or {}).get("roic_rd_adjusted")
    _r_ny_rev = _r_ny_rev if num(_r_ny_rev) else roic
    # Ikke-positivt afkast paa ny kapital: vaeksten kan ikke betales, og spoergsmaalet har intet aerligt svar.
    g5_cyklus = (kraevet_vaekst(ev, wacc, fcff_sbc + dcf_growth_capex, terminal_g=min(0.025, rf),
                                afkast_ny_kapital=_r_ny_rev, nopat_start=nopat)
                 if (num(dcf_growth_capex) and dcf_growth_capex > 0
                     and num(_r_ny_rev) and _r_ny_rev > 0) else None)
    total_rf, cc, base_rf, penalty = None, None, None, 0.0
    if all(num(x) for x in (acc, bal, struc)):
        base_rf = acc + bal + struc
        total_rf = base_rf
        # Goodwill/egenkapital er meningsloes ved negativ egenkapital: broeken bliver negativ, og begge
        # goodwill-krav ville passere i stilhed netop dér, hvor balancen er mest anstrengt.
        if equity is not None and equity <= 0:
            taksonomi("information",
                      f"[Negativ egenkapital] Egenkapitalen er {equity:,.1f}. Goodwill/egenkapital og ROIC "
                      "mister deres betydning, og goodwill-kravene til regnskabsscoren kan ikke afprøves. "
                      "Vurdér balancen på materiel kapital og gæld i stedet, og begrund regnskabsscoren "
                      "særskilt i Trin 6.", errors, warnings, notes)
        if goodwill_pct is not None and (equity or 0) > 0:
            _navn = ("Goodwill+immaterielle/EK" if goodwill_samlet != goodwill else "Goodwill/EK")
            # Goodwill-kravet er en KVALITETSPOLITIK, ikke en regnefejl: advarsel med loft; et koeb over loftet
            # fanges af koebspaastandsreglen (afgoer_dom).
            if goodwill_pct > 0.50 and acc < 3.0:
                max_rating = strengeste(max_rating, "HOLD")
                warnings.append(f"{POLICY} [Goodwill] {_navn} {goodwill_pct:.1%} > 50 % kræver regnskabsscore ≥ 3,0 "
                                f"(angivet {acc}) - rating maks. HOLD.")
            elif goodwill_pct > 0.30 and acc < 2.5:
                max_rating = strengeste(max_rating, "HOLD")
                warnings.append(f"{POLICY} [Goodwill] {_navn} {goodwill_pct:.1%} > 30 % kræver regnskabsscore ≥ 2,5 "
                                f"(angivet {acc}) - rating maks. HOLD.")
        if B.get("had_goodwill_impairment") and acc < 3.5:
            max_rating = strengeste(max_rating, "HOLD")
            warnings.append(f"{POLICY} [Goodwill] Nedskrivning inden for 12 mdr. kræver regnskabsscore ≥ 3,5 "
                            f"(angivet {acc}) - rating maks. HOLD.")
        # Balancescore-kravet er en KVALITETSPOLITIK: advarsel og loft, ikke errors.append().
        if fcf is not None and fcf < 0 and bal < 4.0:
            max_rating = strengeste(max_rating, "HOLD")
            warnings.append(f"{POLICY} [Balance] Negativ TTM FCF ({fcf:.1f}) kræver balancescore ≥ 4,0 "
                            f"(angivet {bal}) - rating maks. HOLD.")
        Y = m.get("three_year", {})
        cc = safe_div(Y.get("cfo_sum"), Y.get("net_income_sum")) if (Y.get("net_income_sum") or 0) > 0 else None
        if cc is not None and cc < 0.85:
            penalty = 1.5
            total_rf = base_rf + penalty
            warnings.append(f"[Cash conversion] 3-årig CFO/NI = {cc:.2f} < 0,85 → +1,5 strafpoint "
                            f"(basis {base_rf:.1f}/15,0 + straf {penalty:.1f} = samlet belastning {total_rf:.1f}).")
        # Loftet er ubetinget, og advarslen skrives ALTID (ogsaa HOLD/SELL).
        if total_rf >= RISIKO_LOFT:
            max_rating = strengeste(max_rating, "HOLD / SPECULATIVE")
            warnings.append(f"{POLICY} [Red flag] Samlet risikoscore {total_rf:.1f} ≥ 11 udelukker køb "
                            "- rating maks. HOLD / SPECULATIVE.")
    else:
        warnings.append("[Risikoscorer] Risikoscorer mangler eller er ikke et tal - Trin 6 er ikke testet.")

    # Intet Moat-daemper-loft; base_mult og moat_spread bliver i signaturen, fordi pipelinen kalder med dem.
    BC = m.get("base_case", {})
    bc_ebit = BC.get("ebit")
    bc_rev = BC.get("revenue")
    bc_years = BC.get("years")
    if eps_kilde != "konsensus" and num(bc_rev) and num(bc_ebit) and bc_rev > 0:
        margin = bc_ebit / bc_rev
        _loft = margin_loft(m, BC, ebit_core, rev)
        cap, maalt_margin = _loft["effektivt"], safe_div(ebit_core, rev)
        if margin > cap + 1e-4:
            _hvorfra = ("selskabets egen rullende margin" if num(maalt_margin) and maalt_margin >= cap - 1e-9
                        else "branchens graense og modellens egen historiske top")
            max_rating = taksonomi(
                "økonomi",
                f"{POLICY} [Margin-loft] Base-case EBIT-margin {margin:.1%} > loft {cap:.1%} ({_hvorfra}; nominelt {_loft['nominelt']:.1%}: {_loft['grund']}). Rullende kernemargin er {maalt_margin:.1%}." if num(maalt_margin) else
                f"{POLICY} [Margin-loft] Base-case EBIT-margin {margin:.1%} > loft {cap:.1%} (nominelt {_loft['nominelt']:.1%}: {_loft['grund']}).",
                errors, warnings, notes, max_rating, loft="HOLD")
    if eps_kilde != "konsensus" and num(bc_ebit) and num(bc_years) and bc_years > 0:
        if ebit_core > 0 and bc_ebit > 0:
            implied = (bc_ebit / ebit_core) ** (1 / bc_years) - 1
            if implied > 0.20:
                max_rating = taksonomi(
                    "økonomi",
                    f"[Impliceret EBIT-vækst] {implied:.1%} p.a. > 20 % - Base er reelt et Bull-scenarie.",
                    errors, warnings, notes, max_rating, loft="HOLD")
        else:
            warnings.append(f"[Impliceret EBIT-vækst] Ikke beregnelig (TTM core EBIT {ebit_core:,.1f}, Base EBIT {bc_ebit:,.1f}). "
                            "En vending fra negativ til positiv drift kan ikke efterprøves som vækstrate; "
                            "rating-loftet er HOLD / SPECULATIVE, uanset tekstbegrundelse.")
            max_rating = strengeste(max_rating, "HOLD / SPECULATIVE")
    if num(bc_ebit) and num(ebit_core) and ebit_core > 0 and bc_ebit < ebit_core * (1 - 0.10):
        warnings.append(f"[Base under rullende år] Base-case EBIT {bc_ebit:,.0f} ligger {1 - bc_ebit / ebit_core:.1%} "
                        f"under det rullende års kerne-EBIT {ebit_core:,.0f}. Casen antager en tilbagegang - "
                        "advarslen står, uanset hvad der skrives - ingen kontrol læser en forklaring. "
                        "Forklar tilbagegangen i analysen, eller ret base_case.")
        if eps_kilde != "konsensus":
            if num(bc_years) and bc_years > 0 and bc_ebit <= 0:
                salgsgulv.append(f"Positiv kerne-EBIT {ebit_core:,.0f} vendt til Base-EBIT "
                                 f"{bc_ebit:,.0f} ≤ 0")
            elif bc_ebit < 0.90 * ebit_core:
                salgsgulv.append(f"Base-EBIT {bc_ebit:,.0f} under 90 % af den rullende kerne "
                                 f"{ebit_core:,.0f}")
    base_eps = scen["base"].get("eps")
    # Scenariernes EPS er omsat til kursens valuta; broen regnes i regnskabsvalutaen.
    if _fx_rec and num(base_eps):
        base_eps = base_eps / _fx
    if num(bc_ebit) and bc_ebit > 0 and num(base_eps) and base_eps > 0 and num(bc_years) and bc_years > 0:
        shares_t = shares * ((1 - red_pa) ** bc_years)
        ni_ratio = _ni_kerne_ratio(T, ebit_core, t_eff)
        if num(ni_ratio) and ni_ratio > 0:
            implied_eps = safe_div(bc_ebit * ni_ratio, shares_t)
            vejen = (f"Base-EBIT {bc_ebit:,.1f} × TTM-bundlinjeandel {ni_ratio:.1%} "
                     f"÷ {shares_t:,.1f} aktier (fald {red_pa:.2%} p.a.)")
        else:
            # Bundlinjeandelen kan ikke regnes ved nul eller negativ rullende drift; den anden vej er
            # Base-EBIT minus rente, minus skat, delt med aktierne.
            netto_rente = (T.get("interest_paid") or 0) - (T.get("interest_income") or 0)
            _f_bro = T.get("other_financial_net") if num(T.get("other_financial_net")) else 0.0
            implied_eps = safe_div((bc_ebit - netto_rente - _f_bro) * (1 - t_eff), shares_t)
            _f_tekst = f" − finansposter {_f_bro:,.1f}" if _f_bro != 0 else ""
            vejen = (f"(Base-EBIT {bc_ebit:,.1f} − nettorente {netto_rente:,.1f}{_f_tekst}) × (1 − skat {t_eff:.1%}) "
                     f"÷ {shares_t:,.1f} aktier (fald {red_pa:.2%} p.a.)")
        if num(implied_eps) and implied_eps > 0 and base_eps > implied_eps * 1.05:
            afvigelse = base_eps / implied_eps - 1
            # Analytikeren vaelger en MARGIN, ikke en EPS; broen viser modsigelsen, valget er analytikerens.
            _marg = ""
            if num(bc_rev) and bc_rev > 0 and num(bc_ebit) and num(t_eff) and t_eff < 1:
                if num(ni_ratio) and ni_ratio > 0:
                    _ebit_kraevet = base_eps * shares_t / ni_ratio
                else:
                    _netto_rente = (T.get("interest_paid") or 0) - (T.get("interest_income") or 0)
                    _ebit_kraevet = base_eps * shares_t / (1 - t_eff) + _netto_rente + _f_bro
                _marg = (f" I margin: modellens 'base_case' svarer til {bc_ebit / bc_rev:.1%} EBIT-margin "
                         f"({bc_ebit:,.0f} af {bc_rev:,.0f} i omsætning), mens Base-EPS {base_eps:,.2f} "
                         f"kræver {_ebit_kraevet / bc_rev:.1%} ({_ebit_kraevet:,.0f}). "
                         + ("Base-EPS stammer fra konsensus, ikke fra 'base_case'."
                            if eps_kilde == "konsensus"
                            else "Vælg én margin - de to felter beskriver det samme år."))
            bro = (f"[Base-EPS-bro] Base-EPS {base_eps:,.2f} er {afvigelse:+.1%} over de {implied_eps:,.2f}, "
                   f"modellens egne antagelser giver: {vejen}. Forskellen skal forklares i teksten."
                   + _marg)
            # Base vejer typisk halvdelen af Fair PV; graensen for et konsensustal er et valg, ikke matematik.
            # Broen er diagnose, naar eps_kilde er konsensus - salgsgulvet gaelder ikke der.
            if afvigelse > 1.00 and eps_kilde != "konsensus":
                max_rating = strengeste(max_rating, "HOLD")
                warnings.append(bro + f" {POLICY} Base-EPS er mere end dobbelt saa hoej som modellens egen "
                                      "udledning, saa Fair PV hviler paa et tal udefra - rating maks. HOLD.")
            else:
                warnings.append(bro)
        if (num(implied_eps) and implied_eps > 0 and (base_eps / implied_eps - 1) < -0.50
                and eps_kilde != "konsensus"):
            salgsgulv.append(f"Base-EPS {base_eps:,.2f} ligger "
                             f"{(1 - base_eps / implied_eps):.1%} under modellens egen udledning "
                             f"{implied_eps:,.2f}")
    # Driftsmargin over 100 % er en indtastningsfejl; over 60 % er sjaeldent og en advarsel.
    if rev and rev > 0 and num(ebit_core):
        ebit_margin = ebit_core / rev
        if ebit_margin > 1.0:
            errors.append(f"[Driftsmargin] TTM EBIT {ebit_core:,.1f} er større end omsætningen {rev:,.1f} "
                          f"({ebit_margin:.0%}). Det kan ikke være rigtigt - kontrollér, om felterne er byttet om "
                          "eller står i forskellige enheder.")
        elif ebit_margin > 0.60:
            warnings.append(f"[Driftsmargin] TTM EBIT-margin {ebit_margin:.1%} er over 60 %. Det findes, men er "
                            "sjældent - bekræft mod regnskabets egen resultatopgørelse.")
    hist_med = m.get("historical_median_ebit_margin")
    if num(hist_med) and rev and ebit_core / rev > hist_med * 1.2:
        warnings.append(f"{POLICY} [Peak-margin] TTM EBIT-margin {ebit_core/rev:.1%} > 1,2× historisk median {hist_med:.1%}: Base skal antage normalisering.")
    dnwc = m.get("delta_nwc")
    if num(dnwc) and fcf and abs(dnwc) / abs(fcf) > 0.25:
        warnings.append(f"[ΔNWC] Arbejdskapitalændring {dnwc:.1f} udgør {abs(dnwc)/abs(fcf):.0%} af FCF (> 25 %): rens FCF."
                        " Feltet kan ikke efterprøves af kildekontrollen.")
    # Kredsloebet regnes paa regnskabets egne raekker; en DSO-trend er bevidst ikke med.
    _nwc_data = any(num(B.get(f)) for f in NWC_BALANCE_FELTER) or num(T.get("cogs"))
    _nwc = nwc_kredsloeb(B, rev, T.get("cogs"))
    if _nwc_data:
        _dele = [f"{navn} {_nwc[n]:.0f} dage" for navn, n in (("DSO", "dso"), ("DIO", "dio"), ("DPO", "dpo"))
                 if num(_nwc[n])]
        if num(_nwc["ccc"]):
            _dele.append(f"CCC {_nwc['ccc']:.0f} dage")
        _note = "[Arbejdskapital] " + (", ".join(_dele) if _dele else "intet forholdstal kan regnes")
        if _nwc["mangler"]:
            _note += f". Mangler i modellen: {', '.join(_nwc['mangler'])}"
        if not num(T.get("cogs")) and (num(B.get("inventory")) or num(B.get("accounts_payable"))):
            _note += ". DIO og DPO kræver 'cogs' i perioden, og den er ikke oplyst"
        notes.append(_note + ".")
        # Normaliseret FCF er DIAGNOSTISK og gaar ikke ind i DCF'en. 'delta_nwc' foelger pengestroemmens
        # fortegn (negativ = penge brugt), saa tilbageloeg er fcf - dnwc.
        if num(dnwc) and num(fcf):
            notes.append(f"[Arbejdskapital] Normaliseret FCF (rapporteret FCF − ΔNWC; ΔNWC i "
                         f"pengestrømsfortegn lagt tilbage) "
                         f"{fcf - dnwc:,.0f} mod rapporteret {fcf:,.0f}. Diagnostisk tal - indgår "
                         f"ikke i DCF'en.")
        _maal = m.get("ccc_target")
        if num(_nwc["ccc"]) and num(_maal) and num(rev) and rev > 0:
            _drag = (rev / 365) * (_nwc["ccc"] - _maal)
            notes.append(f"[Arbejdskapital] Mod den oplyste mål-CCC på {_maal:.0f} dage binder "
                         f"kredsløbet {_drag:,.0f} (omsætning {rev:,.0f} delt på 365 dage gange "
                         f"{_nwc['ccc'] - _maal:+.0f} dage).")
            # Kun en POSITIV _drag binder kapital; er kredsloebet kortere end maal-CCC'en, frigøres kapital, og
            # "binder ... mere" er falsk.
            if num(fcf) and fcf and _drag > 0 and abs(_drag) / abs(fcf) > 0.25:
                warnings.append(
                    f"[ΔNWC] Arbejdskapitalen binder {_drag:,.0f} mere, end mål-CCC'en på "
                    f"{_maal:.0f} dage kræver - {abs(_drag)/abs(fcf):.0%} af FCF (> 25 %): rens FCF, "
                    f"eller begrund hvorfor kredsløbet skal være længere end modellens eget mål.")
    return VaekstLoftResultat(
        nwc=_nwc,
        base_rf=base_rf,
        cc=cc,
        g5=g5,
        g5_cyklus=g5_cyklus,
        g_cyklus=g_cyklus,
        max_rating=max_rating,
        penalty=penalty,
        total_rf=total_rf,
    )


def margin_loft(m, BC, ebit_core, rev):
    """Nominelt loft 0,45 for Damodaran's tre Software-brancher (beta_branche), ellers 0,40.
    Loftet er min med modellens historiske top + 0,03, loeftet til selskabets maalte margin."""
    _bb = str(m.get("beta_branche") or "").strip()
    nominelt = 0.45 if _bb in SOFTWARE_BRANCHER else 0.40
    grund = f"beta_branche '{_bb}'" if _bb in SOFTWARE_BRANCHER else (
        f"beta_branche '{_bb}' er ikke Software" if _bb else "beta_branche mangler")
    cap = nominelt
    if num(BC.get("historical_max_ebit_margin")):
        cap = min(cap, BC["historical_max_ebit_margin"] + 0.03)
    maalt = safe_div(ebit_core, rev)
    if num(maalt) and maalt > cap:
        cap = maalt
    return {"nominelt": nominelt, "effektivt": cap, "grund": grund}


def _ni_kerne_ratio(T, ebit_core, t_eff):
    """Kerne-bundlinje mod Core EBIT til [Base-EPS-bro]."""
    if not (num(ebit_core) and ebit_core > 0 and num(T.get("net_income"))):
        return None
    ppa = T.get("ppa_amortization") or 0.0
    cap_sw = T.get("capitalized_software") or 0.0
    oi = T.get("other_income_net") or 0.0
    ni_k = (T["net_income"] + (ppa - cap_sw - oi) * (1 - t_eff)
            if num(t_eff) else T["net_income"] - oi)
    return safe_div(ni_k, ebit_core)
