"""Spor I: vendingssti, anker-monotoni, EPS-grundlag og salgsgulve.
Input er model og mellemresultater; output er vendingstal og opdateret ratingloft."""

from typing import NamedTuple

from engine.config import (
    ERP_BAND_METADATA, MULTIPEL_AFVIGELSE_GRAENSE, POLICY, erp_marked, num, safe_div, strengeste,
    taksonomi
)
from engine.helpers import vendingssti_fejl



class VendingGatePortResultat(NamedTuple):
    acc: object
    acq: object
    bal: object
    base_mult: object
    buybacks: object
    capital_use: object
    dividends: object
    gross_additions: object
    liquidity_gap: object
    max_rating: object
    salgsgulv: object
    struc: object
    turnaround_pv_share: object
    turnaround_tv_share: object


def _rt1_vending_gate_port(B, D, T, _erp_h, _fx, _fx_rec, anker_anvendt, bear_flat_pv, beta, capex, ccy, da, dcf_base, dcf_label, dcf_ok, eps_basis, eps_basis_navn, eps_core, eps_ttm, erp, errors, fcf_sbc_reported, is_buy, m, max_rating, mos, multipel_benchmark, net_debt, notes, pe_core, pe_ttm, rating, red_pa, roic, scen, shares, spot_mult, t_years, turnaround_pv_share, turnaround_tv_share, wacc, warnings, rd_adjusted=None):
    sti = m.get("turnaround_path")
    sti_fejl, pv_aar, _term_flow = None, None, None
    if sti is not None and D and dcf_ok:
        sti_fejl = vendingssti_fejl(sti, dcf_base, D.get("terminal_g"))
        if sti_fejl:
            for grund in sti_fejl:
                errors.append(f"[Vendingssti] {grund}")
        elif num(D.get("terminal_g")) and D["terminal_g"] < wacc:
            pv_aar = sum(x / (1 + wacc) ** i for i, x in enumerate(sti, start=1))
            # Sidste aar skal haenge oekonomisk sammen med terminalaaret; ellers antager terminalvaerdien gratis vaekst.
            _r_ny = m.get("incremental_roic")
            if not num(_r_ny):
                _r_ny = (rd_adjusted or {}).get("roic_rd_adjusted")
            _r_ny = _r_ny if num(_r_ny) else roic
            _term_flow = sti[-1] * (1 + D["terminal_g"])
            if not (num(_r_ny) and _r_ny > D["terminal_g"]):
                errors.append(
                    f"[Vendingssti] Det målte afkast på kapitalen er "
                    f"{f'{_r_ny:.1%}' if num(_r_ny) else 'ukendt'}, som ikke overstiger "
                    f"terminalvæksten på {D['terminal_g']:.1%}. Væksten efter stiens sidste år "
                    f"kan derfor ikke finansieres, og terminalværdien er ikke en værdi, men en "
                    f"antagelse om gratis vækst. Sænk terminalvæksten.")
                _term_flow = None
            else:
                _term_flow *= (1 - D["terminal_g"] / _r_ny)
        elif not sti_fejl:
            # Stien holder kravene, men terminalvaeksten er ikke under WACC: der er ingen evighedsmodel at glide over i.
            errors.append(
                f"[Vendingssti] Stien opfylder kravene, men terminalvæksten "
                f"({D.get('terminal_g')}) er ikke sat under kapitalomkostningen ({wacc:.2%}), "
                f"så der er ingen terminalværdi at glide over i. Stien er IKKE regnet.")
        if sti is not None and D and dcf_ok and not sti_fejl and _term_flow is not None:
            pv_terminal = (_term_flow / (wacc - D["terminal_g"])) / (1 + wacc) ** len(sti)
            turnaround_pv_share = (pv_aar + pv_terminal - net_debt) / shares
            if _fx_rec:
                turnaround_pv_share = turnaround_pv_share * _fx
            turnaround_tv_share = safe_div(pv_terminal, pv_aar + pv_terminal)
            warnings.append(
                f"[Vendingssti] Den modellerede vending ({len(sti)} år, fra {sti[0]:,.1f} til "
                f"{sti[-1]:,.1f}) er værd {turnaround_pv_share:.2f} pr. aktie, heraf "
                f"{turnaround_tv_share:.0%} terminalværdi. Stien opfylder kravene og kan efterprøves, "
                f"men rating-loftet HOLD / SPECULATIVE er en institutionel regel og står uændret.")
            # Terminalvaerdien maa ikke baere hele vendingen; over 75 % beskriver stien reelt aaret efter.
            if num(turnaround_tv_share) and turnaround_tv_share > 0.75:
                warnings.append(
                    f"{POLICY} [Vendingssti] {turnaround_tv_share:.0%} af værdien ligger i terminalen "
                    f"efter år {len(sti)}. De modellerede år bærer så kun {1-turnaround_tv_share:.0%} - "
                    f"stien beskriver reelt året efter, den slutter. Forlæng den, eller sænk "
                    f"terminalvæksten.")
    elif D and dcf_ok and dcf_base is None:
        warnings.append(f"[DCF] DCF-blok er angivet, men {dcf_label} kan ikke beregnes (CFO mangler) - dual-valuation er ikke testet.")
    elif D is None:
        taksonomi("information",
                  "[DCF] Ingen 3-fase DCF angivet ('dcf'-blokken) - dual-valuation er ikke testet.",
                  errors, warnings, notes)

    # En sti, der ikke blev regnet, maa ikke ligne INGEN sti; 'turnaround_path' uden 'dcf'-blok ignoreres
    # ellers tavst. Fejl, ikke advarsel.
    if sti is not None and turnaround_pv_share is None and not sti_fejl:
        _hvorfor = ("modellen har ingen 'dcf'-blok" if D is None else
                    "DCF'en er slaaet fra af en tidligere kontrol" if not dcf_ok else
                    f"{dcf_label} kan ikke beregnes" if dcf_base is None else
                    "terminalvaeksten baerer den ikke")
        errors.append(
            f"[Vendingssti] 'turnaround_path' er udfyldt med {len(sti) if isinstance(sti, list) else '?'} "
            f"år, men blev IKKE regnet: {_hvorfor}. Feltet staar derfor uefterprøvet, og "
            f"'dual_valuation_state' siger 'ikke_testet' - det samme, den ville sige, hvis feltet "
            f"slet ikke var udfyldt. Tilføj det, der mangler, eller fjern stien.")

    ppe_cur, ppe_prior = B.get("net_ppe_current"), B.get("net_ppe_prior")
    gross_additions = None
    _da_mat = T.get("da_materiel") if num(T.get("da_materiel")) else da
    if num(ppe_cur) and num(ppe_prior) and num(_da_mat):
        gross_additions = (ppe_cur - ppe_prior) + _da_mat
        if capex and gross_additions > capex * 1.25:
            warnings.append(f"[Anlægstilgang] Brutto-anlægstilgang {gross_additions:.1f} > kontant-capex {capex:.1f} (+25 %): forklar som leasing/leverandørfinansieret anlæg.")
    buybacks, dividends, acq = T.get("buybacks") or 0, T.get("dividends") or 0, T.get("acquisitions") or 0
    # Udlodninger til minoritetsinteresser er kontanter, der forlader koncernen foran aktionaeren, som et
    # udbytte. Feltet 'nci_distributions' er valgfrit.
    nci_dist = T.get("nci_distributions") or 0
    # Kontanter til medarbejdernes skat paa tildelte aktier (net share settlement) forlader koncernen som
    # et tilbagekoeb. 'share_tax_withholding' er valgfrit.
    share_tax = T.get("share_tax_withholding") or 0
    capital_use = buybacks + dividends + acq + nci_dist + share_tax
    liquidity_gap = (fcf_sbc_reported - capital_use) if fcf_sbc_reported is not None else None
    if liquidity_gap is not None and liquidity_gap < 0:
        warnings.append(f"[Kapitalanvendelse] Kapitalanvendelse {capital_use:.1f} > SBC-justeret rapporteret FCF {fcf_sbc_reported:.1f}: kassefald/gæld skal forklares.")

    if beta < 0.5 or beta > 2.5:
        warnings.append(f"[Antagelse] Beta {beta:.2f} er usædvanlig - kilde og dato skal angives.")
    # Beta gaar direkte i Ke og dermed i hver nutidsvaerdi; et tal uden kilde kan ikke efterproeves, og
    # "normaliseret sektorbeta" er ikke en kilde.
    if not str(m.get("beta_source") or "").strip():
        _beta_angivet = (f"{m['beta']:.2f}" if num(m.get("beta")) else "(intet 'beta')")
        msg = (f"[Beta-kilde] Beta {_beta_angivet} er angivet uden 'beta_source' (brugt beta: "
               f"{beta:.2f}). Anfør navngiven kilde og dato "
               f"(fx 'Bloomberg 5Y ugentlig, 12-09-2026'); hvert 0,10 i beta flytter Ke med {erp*0.10:.2%}.")
        errors.append(msg)
    if erp < 0.03 or erp > 0.07:
        warnings.append(f"[Antagelse] ERP {erp:.2%} ligger uden for 3–7 %.")
    _erp_marked = erp_marked(ccy, m.get("erp_market"))
    _erp_baand = ERP_BAND_METADATA[_erp_marked]
    _erp_kilde = ("erklæret via 'erp_market'"
                  if str(m.get("erp_market") or "").strip().upper() in ERP_BAND_METADATA
                  else f"udledt af valutaen '{ccy}'")
    if erp < _erp_baand["lav"] - 1e-9 or erp > _erp_baand["hoej"] + 1e-9:
        warnings.append(f"{POLICY} [ERP-marked] ERP {erp:.2%} ligger uden for {_erp_marked}s laaste interval "
                        f"{_erp_baand['lav']:.2%}-{_erp_baand['hoej']:.2%} (macro_benchmarks.md §2, marked "
                        f"{_erp_kilde}). Begrund afvigelsen - motoren retter ikke tallet.")

    # Afviger ERP fra husets standard, skal den begrundes med kilde og dato; ellers regnes paa standarden.
    if ((_erp_h or {}).get("afviger") and num((_erp_h or {}).get("models_erp"))):
        _mod_erp = float(_erp_h["models_erp"])
        if (_erp_h or {}).get("begrundelse"):
            if not any("afviger fra husets" in x for x in notes):
                notes.append(f"{POLICY} [ERP] Modellens ERP {_mod_erp:.2%} afviger fra husets "
                             f"standard {_erp_h['standard']:.2%} for {_erp_marked} og bruges efter "
                             f"'erp_begrundelse': {_erp_h['begrundelse']}.")
        else:
            warnings.append(f"{POLICY} [ERP] Modellens ERP {_mod_erp:.2%} afviger fra husets standard "
                            f"{_erp_h['standard']:.2%} for {_erp_marked} (macro_benchmarks.md §2, "
                            f"{_erp_kilde}), og afvigelsen er ikke begrundet med kilde og dato i "
                            f"'erp_begrundelse'. Motoren regner derfor paa husets tal - begrund "
                            f"afvigelsen i modellen, eller ret 'erp' til husets.")
    if D and num(D.get("terminal_g")) and D["terminal_g"] > 0.03:
        warnings.append(f"[Antagelse] Terminalvækst {D['terminal_g']:.2%} > 3 %: begrund mod nominel BNP-vækst.")
    if scen["base"]["probability"] < 0.4:
        warnings.append(f"[Antagelse] Base-case-sandsynlighed {scen['base']['probability']:.0%} < 40 %: Fair PV drives af halerne.")

    R = m.get("risk_scores", {})
    acc, bal, struc = R.get("accounting"), R.get("balance"), R.get("structural")
    base_mult, bull_mult, bear_mult = (scen[n]["exit_multiple"] for n in ("base", "bull", "bear"))

    if anker_anvendt:
        if num(bull_mult) and bull_mult < base_mult - 1e-6:
            errors.append(f"[Anker-monotoni] Bull-multipel {bull_mult:.2f}x (efter ankerskalering) < Basis {base_mult:.2f}x.")
    # Et spot-tal paa et andet EPS-grundlag flytter Fair PV i det skjulte; derfor afstemmes det mod
    # BEGGE grundlag, og tjekket fanger et TREDJE, udokumenteret grundlag.
    _grundlag = [(n, pe, e) for n, pe, e in (("kerne-EPS", pe_core, eps_core),
                                             ("TTM-nettoresultat", pe_ttm, eps_ttm))
                 if num(pe) and pe > 0]
    if num(spot_mult) and _grundlag:
        _lav = min(g[1] for g in _grundlag)
        _hoej = max(g[1] for g in _grundlag)
        _kant, _navn, _eps = ((_lav,) + next((n, e) for n, pe, e in _grundlag if pe == _lav)
                              if spot_mult < _lav else
                              (_hoej,) + next((n, e) for n, pe, e in _grundlag if pe == _hoej))
        dev = 0.0 if _lav <= spot_mult <= _hoej else spot_mult / _kant - 1
        _spaend = (f"{_lav:.2f}x-{_hoej:.2f}x" if len(_grundlag) > 1 else f"{_lav:.2f}x")
        _hvilke = ", ".join(f"{n} {pe:.2f}x" for n, pe, _e in _grundlag)
        if abs(dev) > 0.01:
            note = str(m.get("eps_basis_note") or (m.get("valuation") or {}).get("eps_basis_note") or "").strip()
            msg = (f"[EPS-grundlag] Angivet spot-multipel {spot_mult:.2f}x ligger {dev:+.1%} uden for båndet "
                   f"{_spaend}, som modellens egne indtjeningsgrundlag spænder ud ({_hvilke}; nærmeste kant "
                   f"er {_navn} med EPS {_eps:,.2f} og {shares:,.1f} aktier). "
                   f"Multiplen er Base-casens udgangspunkt, så et grundlag uden for båndet flytter Fair PV.")
            # OVER baandet haeves Base-casen; UNDER saenkes den, og strenghed maa ikke spaerres.
            if dev > 0:
                msg += (" Multiplen ligger OVER båndet, så Base-casen hviler på en højere multipel, end nogen af "
                        "modellens egne indtjeningsgrundlag bærer.")
            else:
                msg += (" Multiplen ligger UNDER båndet, så Base-casen hviler på en lavere multipel, end "
                        "modellens egne tal kræver. Det er den konservative retning, men grundlaget "
                        "skal stadig kunne læses.")
            if dev > 0.02 and not note:
                max_rating = taksonomi(
                    "økonomi",
                    msg + " Angiv 'eps_basis_note' med hvilket EPS-grundlag multiplen hviler på, og hvorfor.",
                    errors, warnings, notes, max_rating, loft="HOLD")
            elif note:
                warnings.append(msg + f" Oplyst grundlag: '{note}'.")
            else:
                warnings.append(msg)
    if num(bear_mult) and num(base_mult) and bear_mult > base_mult + 1e-6:
        errors.append(f"[Monotoni] Bear-multipel {bear_mult:.2f}x > Base {base_mult:.2f}x.")
    # Indtjeningen skal ogsaa vaere monoton: Bear-EPS over Base er to byttede tal, ikke et pessimistisk
    # scenarie. En lav exit-multipel kan skjule det i den fremtidige kurs.
    eps_b, eps_ba, eps_bu = (scen[n].get("eps") for n in ("bear", "base", "bull"))
    if num(eps_b) and num(eps_ba) and eps_b > eps_ba + 1e-9:
        errors.append(f"[Monotoni] Bear-EPS {eps_b:,.2f} > Base-EPS {eps_ba:,.2f}. Et pessimistisk scenarie kan "
                      "ikke tjene flere penge end det centrale - kontrollér, om de to tal er byttet om.")
    if num(eps_ba) and num(eps_bu) and eps_ba > eps_bu + 1e-9:
        errors.append(f"[Monotoni] Base-EPS {eps_ba:,.2f} > Bull-EPS {eps_bu:,.2f}. Kontrollér rækkefølgen.")
    salgsgulv = []
    bear_g, bear_eps_g = scen["bear"].get("implied_earnings_cagr"), scen["bear"].get("implied_eps_cagr")
    # Bear-vaekst over 15 % p.a. er klemt i scenariet, ikke et rating-loft.
    if num(bear_g) and bear_g > 0:
        ref = (f" Med fladt nettoresultat og samme exit-multipel ville Bear-PV være {bear_flat_pv:,.2f} mod "
               f"{scen['bear']['pv']:,.2f}." if num(bear_flat_pv) else "")
        msg = (f"[Bear-realisme] Bear-EPS {scen['bear']['eps']:,.2f} mod TTM {eps_basis_navn or 'EPS'} {eps_basis:,.2f} er {bear_eps_g:+.2%} p.a. over "
               f"{t_years:g} år - og {bear_g:+.2%} p.a. i selve nettoindtjeningen, når det antagne fald i aktieantallet "
               f"({red_pa:.2%} p.a.) er trukket ud. Et scenarie med voksende overskud er ikke et stress-scenarie.{ref}")
        if bear_g > 0.03:
            _klemt = scen["bear"].get("klemt_15pct")
            if isinstance(_klemt, dict):
                _loft_txt = (f" Bear-væksten er klemt fra {_klemt['fra_cagr']:+.2%} til 15.00 % p.a.; "
                             f"derfor intet rating-loft.")
            elif bear_g > 0.15:
                _loft_txt = (" Bear-væksten kunne ikke klemmes (Bear mangler future_price/exit_multiple); "
                             "derfor intet rating-loft.")
            else:
                _loft_txt = f" Intet rating-loft: Bear-væksten {bear_g:+.2%} p.a. er højst 15.00 %."
            warnings.append(msg + _loft_txt)
        else:
            warnings.append(msg)
    # Salgsgulvene kan flytte engine_decision SELL -> HOLD.
    # Salgsgulvet beskytter kun mod salg, naar der er et egentligt Bull-scenarie (bull_eps > bear_eps).
    _bull_g = scen["bull"].get("implied_earnings_cagr")
    if (num(_bull_g) and _bull_g < -0.03
            and num(eps_bu) and num(eps_b) and eps_bu > eps_b + 1e-9):
        salgsgulv.append(f"Bull-vækst {_bull_g:+.2%} p.a. - et Bull med faldende overskud")
    # Uden positiv kerneindtjening er blokken ovenfor tavs; tavshed er ikke, at Bear er i orden.
    if num(eps_core) and eps_core <= 0 and num(scen["bear"].get("eps")) and scen["bear"]["eps"] > 0:
        _msg = (f"[Bear-realisme] Kerne-EPS er {eps_core:,.2f}, saa der findes ikke et positivt grundlag "
                f"at maale Bear imod - og Bear antager alligevel et overskud paa "
                f"{scen['bear']['eps']:,.2f} pr. aktie. Om vendingen er rimelig, kan motoren ikke afgoere; "
                f"den kan kun sige, at nedsidens margin- og afkastkrav staar uafproevet.")
        warnings.append(_msg + " Rating-loftet er HOLD / SPECULATIVE, indtil Bear kan regnes mod et "
                               "positivt grundlag.")
        max_rating = strengeste(max_rating, "HOLD / SPECULATIVE")
    if num(bull_mult) and num(spot_mult) and bull_mult > spot_mult * 1.25:
        warnings.append(f"[Bull-ekspansion] Bull-multipel {bull_mult:.2f}x er > 25 % over spot {spot_mult:.2f}x.")
    peer = m.get("peer_median_multiple")
    if num(peer) and num(base_mult) and base_mult > peer * 1.15:
        warnings.append(f"{POLICY} [Peer-korridor] Base-multipel {base_mult:.2f}x > peer-median {peer:.2f}x + 15 %.")
    # Multipel-afvigelse: uafklaret VAESENTLIG afvigelse = advarsel, som proeves med klemt multipel;
    # 'multipel_begrundelse' er SUPPLEMENT, ikke bevis.
    _mb_afv = (multipel_benchmark or {}).get("afvigelse")
    if num(_mb_afv) and abs(_mb_afv) > MULTIPEL_AFVIGELSE_GRAENSE:
        _mult_begr = str(m.get("multipel_begrundelse") or "").strip()
        _mb_retning = "over den højeste" if _mb_afv > 0 else "under den laveste"
        _mb_msg = (f"[Multipel] Analytikerens base-multipel "
                   f"{multipel_benchmark['analytiker']:.2f}x ligger {abs(_mb_afv):.1%} "
                   f"{_mb_retning} af benchmark-båndet "
                   f"[{multipel_benchmark['benchmark_laveste']:.2f}x; "
                   f"{multipel_benchmark['benchmark_hoejeste']:.2f}x] "
                   f"(egen 5-års median og branche-P/E forward), altså mere end "
                   f"{MULTIPEL_AFVIGELSE_GRAENSE:.0%}.")
        if _mb_afv > 0:
            if _mult_begr:
                warnings.append(
                    f"{POLICY} " + _mb_msg + " Forklaringen i 'multipel_begrundelse' er registreret "
                    "som SUPPLEMENT - ikke som bevis: uden en maskinel "
                    "resolutionstest kan forklaringen ikke bære dommen. Dommen prøves med multiplen "
                    "klemt ind i båndet.")
            else:
                warnings.append(
                    f"{POLICY} " + _mb_msg + " Forklar afvigelsen i 'multipel_begrundelse' - eller flyt "
                    "multiplen ind i båndet. Dommen prøves med multiplen klemt ind i båndet; "
                    "det er ikke et stop, for tallet er analytikerens eget og regnestykket kan læses.")
        else:
            if _mult_begr:
                warnings.append(
                    f"{POLICY} " + _mb_msg + " Forklaringen i 'multipel_begrundelse' er registreret "
                    "som SUPPLEMENT - ikke som bevis: afvigelsen under båndet er "
                    "den konservative retning (intet HOLD-loft), men grundlaget skal stadig forklares i 'multipel_begrundelse'.")
            else:
                warnings.append(
                    f"{POLICY} " + _mb_msg + " Forklar afvigelsen i 'multipel_begrundelse' - eller flyt "
                    "multiplen ind i båndet. Afvigelsen under båndet er den konservative retning "
                    "(intet HOLD-loft), men grundlaget skal stadig forklares i 'multipel_begrundelse'.")
    return VendingGatePortResultat(
        acc=acc,
        acq=acq,
        bal=bal,
        base_mult=base_mult,
        buybacks=buybacks,
        capital_use=capital_use,
        dividends=dividends,
        gross_additions=gross_additions,
        liquidity_gap=liquidity_gap,
        max_rating=max_rating,
        salgsgulv=salgsgulv,
        struc=struc,
        turnaround_pv_share=turnaround_pv_share,
        turnaround_tv_share=turnaround_tv_share,
    )
