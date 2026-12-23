"""Spor I: tre værdier, margin- og fortegnskontroller og købsgrænse.
Input er model og beregnede metoder; output er krav, marginer, værdier og verdict."""

from typing import NamedTuple

from engine.config import DUAL_GAB_GRAENSE, POLICY, mindste_mos, num, safe_div
from engine.helpers import tre_vaerdier



class TreVaerdierResultat(NamedTuple):
    krav: object
    krav_kilde: object
    max_rating: object
    metode_marginer: object
    mos_central: object
    mos_forsigtig: object
    vaerdi_central: object
    vaerdi_forsigtig: object
    vaerdi_grundlag: object
    vaerdi_optimistisk: object
    vaerdi_semantik: object
    verdict: object


def _rt1_tre_vaerdier_kontroller(T, V, _dcf_metodegrundlag, _dcf_metodevaerdi, _dcf_status, _dcf_statusgrund, _fx, _fx_foer, _fx_rec, _orig_base_mult, _scen_status, _scen_statusgrund, _scenarie_effektiv, _zone_afstand, anker_anvendt, base_mult, bear_flat_pv, buybacks, cash, dcf_pv_share, debt, df, ebit_core, eps_basis, eps_basis_navn, eps_core, eps_ttm, errors, fair_pv, fair_pv_effective, is_buy, m, max_rating, mos, notes, other_income, price, rev, sbc, sbc_treatment, scen, sensitivity_basis, shares, total_rf, ttm_fallback, tv_share, tv_share_norm, warnings, primaer_metode=None, dcf_bindende_sti="raa"):
    if num(fair_pv_effective) and fair_pv_effective > 0 and num(eps_basis) and eps_basis > 0:
        implied_pe = fair_pv_effective / eps_basis
        if implied_pe < 5.0:
            warnings.append(f"[Værdi-sanity] Bindende Fair PV {fair_pv_effective:.2f} svarer til P/E {implied_pe:.1f}x på "
                            f"TTM {eps_basis_navn} {eps_basis:,.2f}. Under 5x for et selskab med positiv indtjening peger normalt på et "
                            "forkert input (pengestrømsgrundlag, aktieantal eller vækstforudsætninger) - ikke på en "
                            "værdiansættelse, der kan handles på.")
    # Andelen maales paa den bindende sti - raa DCF eller norm (vedligeholdelses-capex).
    if dcf_bindende_sti == "norm":
        _tv_andel, _tv_sted = (tv_share_norm if num(tv_share_norm) else None), " på vedligeholdelses-capex"
    else:
        _tv_andel, _tv_sted = (tv_share if num(tv_share) else None), ""
    if _tv_andel is not None and _tv_andel > 0.70:
        warnings.append(f"[TV-dominans] Terminalværdi = {_tv_andel:.0%} af DCF{_tv_sted}"
                        + " - sensitivitetsmatrix er obligatorisk (medtaget).")

    # KUN brugbare metoder: forsigtig = laveste, central = gennemsnit, optimistisk = den højeste.
    # '_scenarie_effektiv' er scenariemetodens eget tal; DCF = vedligeholdelses-DCF (100 % pvn) ved godkendt cyklus. Bull-PV indgaar ikke.
    _metodeposter = [
        {"navn": "DCF", "status": _dcf_status, "vaerdi": _dcf_metodevaerdi,
         "vaerdigrundlag": _dcf_metodegrundlag, "statusgrundlag": _dcf_statusgrund},
        {"navn": "scenarieværdi", "status": _scen_status, "vaerdi": _scenarie_effektiv,
         "vaerdigrundlag": "sandsynlighedsvægtet scenarievaerdi", "statusgrundlag": _scen_statusgrund}]

    vaerdi_forsigtig, vaerdi_central, vaerdi_optimistisk, vaerdi_grundlag = tre_vaerdier(
        _metodeposter,
        bull_pv=(scen["bull"]["pv"] if scen.get("bull") and num(scen["bull"].get("pv")) else None))

    _brugbare_navne = [p["navn"] for p in _metodeposter
                       if p["status"] != "NOT_RELIABLE" and num(p["vaerdi"])]
    vaerdi_semantik = {
        "aggregering": {"vaerdi_forsigtig": "minimum",
                        "vaerdi_central": "gennemsnit",
                        "vaerdi_optimistisk": "maksimum"},
        "over": "de brugbare vaerdiansaettelsesmetoder",
        "brugbare_metoder": _brugbare_navne,
        "antal_brugbare": len(_brugbare_navne),
        "er_scenarieinterval": False,
        "raekkefoelge_invariant": "vaerdi_forsigtig <= vaerdi_central <= vaerdi_optimistisk",
        "raekkefoelge_er_identitet": True,
        "uden_for_de_tre": ["fair_pv_effective", "fair_pv"],
        "uden_for_de_tre_note": (
            "fair_pv_effective er den primaere metodes eget tal og den BINDENDE vaerdi. Den er ikke "
            "en fjerde sammenfatning af metoderne og kan derfor ligge over vaerdi_optimistisk - det "
            "er ikke et brud paa raekkefoelgen ovenfor, som kun gaelder de tre felter."),
        "definition": ("forsigtig = den laveste af de brugbare metoders vaerdi; central = "
                       "gennemsnittet af de samme uden vaegt; optimistisk = den højeste af "
                       "de brugbare metoders vaerdi"),
    }
    # Porten maaler kursen mod den FORSIGTIGE margin (eget felt, ikke 'margin_of_safety'); salgssiden
    # sammenligner kursen med (1 + krav) x central.
    mos_forsigtig = (safe_div(vaerdi_forsigtig - price, vaerdi_forsigtig)
                     if num(vaerdi_forsigtig) and vaerdi_forsigtig > 0 else None)
    mos_central = (safe_div(vaerdi_central - price, vaerdi_central)
                   if num(vaerdi_central) and vaerdi_central > 0 else None)

    Y = m.get("three_year", {})
    red = m.get("assumed_share_reduction_pa")
    if num(Y.get("buybacks_sum")) and num(Y.get("fcf_sum")) and num(Y.get("net_debt_change")) and num(red) and red > 0:
        if Y["buybacks_sum"] > Y["fcf_sum"] and Y["net_debt_change"] > 0:
            errors.append("[Leveraged buyback] Tilbagekøb > 3-årig FCF med stigende gæld: antaget faldende aktieantal er forbudt.")
    if num(Y.get("diluted_shares_3y_ago")) and Y["diluted_shares_3y_ago"] > 0 and num(red):
        hist = 1 - (shares / Y["diluted_shares_3y_ago"]) ** (1 / 3)
        if red > max(hist, 0) + 1e-6:
            errors.append(f"[Share-count cap] Antaget fald {red:.2%} p.a. > realiseret {hist:.2%}.")
    if sbc and rev and sbc / rev > 0.10:
        warnings.append(f"[SBC] SBC = {sbc/rev:.1%} af omsætning - betydelig udvanding.")
    _pris_rap = (price / _fx) if _fx_rec else price
    if sbc and buybacks < 0.8 * sbc and num(_pris_rap) and _pris_rap > 0:
        warnings.append(f"[Netto-udvanding] Tilbagekøb {buybacks:,.1f} dækker ikke SBC {sbc:,.1f}: ~{(sbc-buybacks)/_pris_rap:.2f} mio. "
                        f"nye aktier p.a. Valgt behandling: {sbc_treatment or 'ingen (konservativ: SBC trukket fra pengestrømmen)'}.")
    if num(other_income) and ebit_core and abs(other_income) > 0.05 * abs(ebit_core):
        _kun_fy = ("other_income_net" in (ttm_fallback or [])
                   and not m.get("allow_fy_as_ttm"))
        _hale = (" ADVARSEL: tallet er kun helårets - der er ingen YTD-værdi for 'other_income_net', "
                 "så den rullende periode kan være væsentligt større. Indtast feltet i begge "
                 "YTD-blokke, ellers måler dette tjek på en anden periode end resten af modellen."
                 if _kun_fy else "")
        _ke = f"{eps_core:,.2f}" if num(eps_core) else "ikke beregnelig"
        _ge = f"{eps_ttm:,.2f}" if num(eps_ttm) else "ikke beregnelig"
        warnings.append(f"[GAAP-to-Core] Other income {other_income:.1f} > 5 % af EBIT: brug kerne-EPS, "
                        f"ikke GAAP-EPS. Motorens kerne-EPS er {_ke} mod rapporteret {_ge}.{_hale}")
    debt_3y = m.get("debt_maturing_within_36m")
    if num(debt_3y) and debt and debt_3y / debt > 0.30:
        warnings.append(f"[Gældsmur] {debt_3y/debt:.0%} af gælden forfalder inden 36 mdr.: stresstest ved ≥ 6 % USD / 4 % EUR fratrækkes Base-EPS.")
    commitments = m.get("commitments_3y")
    if num(commitments) and cash and commitments > 0.5 * cash:
        warnings.append(f"[Off-balance] Uopsigelige forpligtelser {commitments:.1f} > 50 % af likvider {cash:.1f}: skærp balancescoren.")

    # EBT minus skat skal give nettoresultatet; minoritet og ophoerte aktiviteter kan give en reel forskel, saa advarsel.
    _ebt, _tax, _ni = T.get("ebt"), T.get("tax"), T.get("net_income")
    if all(num(x) for x in (_ebt, _tax, _ni)):
        _udledt = _ebt - _tax
        _afvig = _ni - _udledt
        if abs(_afvig) > max(0.02 * abs(_ni), 1.0):
            warnings.append(
                f"[Regnskabsbro] Nettoresultat {_ni:,.1f} afviger {_afvig:,.1f} fra EBT {_ebt:,.1f} minus "
                f"skat {_tax:,.1f} = {_udledt:,.1f}. Forskellen kan vaere minoritetsinteresser, ophoerte "
                f"aktiviteter eller resultat fra associerede selskaber - men den skal forklares, for "
                f"nettoresultatet baerer EPS, P/E og alle scenarier.")

    # Broen pr. periode peger paa cellen: gab = 2 x skatten (fortegnsskift) er en afskrivningsfejl og et
    # stop; et andet uforklaret hul kan vaere reelt og bliver en advarsel.
    for _p in ("fy", "ytd_current", "ytd_prior"):
        _b = m.get(_p)
        if not isinstance(_b, dict):
            continue
        _pe, _pt, _pn = _b.get("ebt"), _b.get("tax"), _b.get("net_income")
        if not all(num(x) for x in (_pe, _pt, _pn)):
            continue
        _tol = max(0.02 * abs(_pn), 1.0)
        _hul = _pn - (_pe - _pt)
        if abs(_hul) <= _tol:
            continue
        _navn = _b.get("label") or _p
        if abs(_pn - (_pe + _pt)) <= _tol:
            errors.append(
                f"[Fortegn] '{_p}.tax' = {_pt:,.1f} ({_navn}): EBT {_pe:,.1f} minus skat giver "
                f"{_pe - _pt:,.1f}, men nettoresultatet er {_pn:,.1f}. Med det modsatte fortegn "
                f"({-_pt:,.1f}) lukker broen praecist. Posten er skrevet af med regnskabets minus "
                f"i behold - skatteomkostningen indtastes som et positivt beloeb.")
        else:
            warnings.append(
                f"[Regnskabsbro {_navn}] EBT {_pe:,.1f} minus skat {_pt:,.1f} = {_pe - _pt:,.1f} mod "
                f"nettoresultat {_pn:,.1f}: {_hul:,.1f} kan vaere minoritetsinteresser, ophoerte "
                f"aktiviteter eller resultat fra associerede selskaber - men den skal forklares, for "
                f"nettoresultatet baerer EPS, P/E og alle scenarier.")

    # Posterne indtastes altid positive; afskrevet med minus fra pengestroemsopgoerelsen bliver
    # kapitalanvendelsen negativ og renteomregningen forkert.
    for _f in ("buybacks", "dividends", "interest_paid", "interest_income", "da", "nci_distributions", "share_tax_withholding", "ppa_amortization"):
        _v = T.get(_f)
        if num(_v) and _v < 0:
            errors.append(f"[Fortegn] '{_f}' = {_v:,.1f} er negativ. Posten indtastes som et positivt "
                          f"beloeb - regnskabet viser den med minus, fordi det er en udbetaling.")

    for _n in ("bull", "base", "bear"):
        _s = (V.get("scenarios") or {}).get(_n) or {}
        _fp, _e, _mu = _s.get("future_price"), _s.get("eps"), _s.get("exit_multiple")
        if all(num(x) for x in (_fp, _e, _mu)):
            _impl = _e * _mu
            if abs(_fp - _impl) > max(0.01 * abs(_impl), 0.01):
                warnings.append(
                    f"[Scenarie-bro] '{_n}': angivet fremtidig kurs {_fp:,.2f} er ikke {_e:,.2f} x "
                    f"{_mu:,.2f} = {_impl:,.2f}. Motoren bruger den angivne kurs, saa indtjeningen og "
                    f"multiplen i samme scenarie beskriver noget andet end den vaerdi, der regnes paa.")

    # En koebsgraense over den effektive vaerdi er en staaende ordre om at koebe til overkurs, uanset ratingen.
    _bl = V.get("buy_limit")
    if num(_bl) and num(fair_pv_effective) and fair_pv_effective > 0 and _bl >= fair_pv_effective:
        _hvor = (f"{_bl / fair_pv_effective - 1:+.0%} OVER" if _bl > fair_pv_effective
                 else "praecis PAA")
        errors.append(f"{POLICY} [Koebsgraense] Buy limit {_bl:.2f} ligger {_hvor} den effektive fair vaerdi "
                      f"{fair_pv_effective:.2f}, altsaa en sikkerhedsmargin paa "
                      f"{(fair_pv_effective - _bl) / fair_pv_effective:+.1%}. Graensen udloeser et koeb af sig "
                      f"selv, naar kursen rammer den, og ville altsaa koebe uden rabat mod modellens egen "
                      f"beregning. Saet den under {fair_pv_effective:.2f}, eller ret den vaerdi, den maales mod.")
    _bg = (scen.get("bear") or {}).get("implied_earnings_cagr")
    if num(_bl) and num(bear_flat_pv) and num(_bg) and _bg > 0 and num(fair_pv_effective) and fair_pv_effective > 0:
        _dele = [(scen[_n].get("probability"), bear_flat_pv if _n == "bear" else scen[_n].get("pv"))
                 for _n in ("bull", "base", "bear")]
        if all(num(_p) and num(_v) for _p, _v in _dele):
            _rettet = sum(_p * _v for _p, _v in _dele)
            if num(fair_pv) and fair_pv > fair_pv_effective:
                _rettet = min(_rettet, fair_pv_effective)
            if 0 < _rettet < fair_pv_effective - 1e-9:
                _tekst = (f"{POLICY} [Koebsgraense mod fladt Bear] Buy limit {_bl:.2f} maales mod fair vaerdi "
                          f"{fair_pv_effective:.2f}, som Bear-scenariet loefter med {_bg:+.1%} indtjeningsvaekst "
                          f"p.a. Regnes Bear fladt, falder vaerdien til {_rettet:.2f}, og graensens margin gaar "
                          f"fra {(fair_pv_effective - _bl) / fair_pv_effective:+.1%} til "
                          f"{(_rettet - _bl) / _rettet:+.1%}.")
                if _bl >= _rettet:
                    errors.append(_tekst + " Graensen udloeser et koeb af sig selv, naar kursen rammer den, og "
                                           "ville altsaa koebe uden rabat, saa snart nedsiden regnes som en "
                                           "nedside. Saet den ned, eller ret Bear-scenariet.")
                else:
                    warnings.append(_tekst + " Marginen i handlingsplanen hviler paa Bear-scenariet - skriv det "
                                             "i teksten, eller ret Bear.")

    # Husets sikkerhedsmargin foelger KUN risikoprofilen; et 'required_mos' i modellen giver HARD STOP i
    # validate_common(), saa det ikke staar tavst som et ignoreret felt.
    _hus_krav = mindste_mos(total_rf)
    _krav = _hus_krav
    _krav_kilde = f"husets trappe ved risikoprofil {total_rf if num(total_rf) else 'ukendt'}"

    # Koebstesten maales paa den CENTRALE vaerdi og kraever, at kursen ikke er over den forsigtige;
    # 'margin_of_safety' er UENDRET.
    if is_buy and num(mos_central) and mos_central < _krav:
        warnings.append(
            f"[Sikkerhedsmargin] Ved kursen {price:.2f} er den centrale sikkerhedsmargin "
            f"{mos_central:+.1%} (mod den forsigtige {mos_forsigtig:+.1%}) og dermed under kravet på {_krav:.0%} "
            f"({_krav_kilde}). Købsanbefalingen forudsætter derfor et fald til højst "
            f"{vaerdi_central * (1 - _krav):.2f} på den centrale værdi {vaerdi_central:.2f}. Det "
            f"spærrer ikke - købsgrænsen skal bære kravet - men handlingsplanen må ikke læse som et "
            f"køb i dag.")
    elif num(mos_forsigtig) and 0 < mos_forsigtig < _krav:
        warnings.append(
            f"[Sikkerhedsmargin] Sikkerhedsmarginen er {mos_forsigtig:+.1%} på den forsigtige værdi "
            f"{vaerdi_forsigtig:.2f} og "
            f"{('%+.1f %%' % (mos_central * 100)) if num(mos_central) else 'uoplyst'} på den centrale "
            f"værdi {vaerdi_central:.2f} - mod husets krav på {_krav:.0%} ({_krav_kilde}). Ved den "
            f"nuværende rating spærrer det ikke, men en opgradering til køb ville kræve en kurs på "
            f"højst {vaerdi_central * (1 - _krav):.2f}.")
    if num(_bl) and num(_krav) and num(fair_pv_effective) and fair_pv_effective > 0 and _bl < fair_pv_effective:
        _faktisk = (fair_pv_effective - _bl) / fair_pv_effective
        if _faktisk < _krav:
            _msg = (f"{POLICY} [Koebsgraense] Buy limit {_bl:.2f} giver en sikkerhedsmargin paa "
                    f"{_faktisk:+.1%} mod kravet paa {_krav:+.1%} ({_krav_kilde}). "
                    f"Graensen skal ned paa hoejst {fair_pv_effective * (1 - _krav):.2f}.")
            warnings.append(_msg)

    # Spaerringen af et koeb over loftet ligger i loft_haandhaevelse(), som afgoer_dom() kalder.
    verdict = "HARD STOP" if errors else "GODKENDT"

    # Over DUAL_GAB_GRAENSE viser maskinblokken marginen paa BEGGE metoder (_zone_afstand).
    metode_marginer = None
    # Samme gate som fair_pv_effective: vedligeholdelses-DCF (100 % pvn) baerer kun, naar den er primaer.
    _dcf_margin = _dcf_metodevaerdi if (primaer_metode == "vedligeholdelses_dcf" or dcf_bindende_sti == "norm") else dcf_pv_share
    if _zone_afstand is not None and num(price) and num(_dcf_margin) and num(fair_pv):
        metode_marginer = {
            "afstand": _zone_afstand, "graense": DUAL_GAB_GRAENSE, "naevner": "neutral (V1+V2)/2",
            "dcf": {"vaerdi": _dcf_margin,
                    "mos": safe_div(_dcf_margin - price, _dcf_margin) if _dcf_margin > 0 else None},
            "scenarie": {"vaerdi": fair_pv,
                         "mos": safe_div(fair_pv - price, fair_pv) if fair_pv > 0 else None},
        }
    return TreVaerdierResultat(
        krav=_krav,
        krav_kilde=_krav_kilde,
        max_rating=max_rating,
        metode_marginer=metode_marginer,
        mos_central=mos_central,
        mos_forsigtig=mos_forsigtig,
        vaerdi_central=vaerdi_central,
        vaerdi_forsigtig=vaerdi_forsigtig,
        vaerdi_grundlag=vaerdi_grundlag,
        vaerdi_optimistisk=vaerdi_optimistisk,
        vaerdi_semantik=vaerdi_semantik,
        verdict=verdict,
    )
