"""Bevis for kurs, ADS-forhold og svage felter i kildekontrollen.
Læser modelfelter og kvitteringer; returnerer status- og advarselsdata."""

from __future__ import annotations

import json
import os

KURS_FELT = "rod.spot_price"


def svagt_advarsel(res: dict):
    """Samler en advarsel, hvis andelen af svagt belagte XBRL-felter overstiger 25 %; ellers None."""
    efterproevelige = res["checked"] - res["zero_no_line"]
    if not (efterproevelige and res["weak"] > efterproevelige * 0.25):
        return None
    svage = sorted(k for k, v in res["fields"].items()
                   if v.get("status") == "svagt")
    navne = ", ".join(svage[:4]) + (" m.fl." if len(svage) > 4 else "")
    return (
        f"{res['weak']} af {res['checked']} tal hviler på svagt XBRL-belæg"
        + (f" ({navne})" if navne else "")
        + ": fakta er tvetydige eller mangelfulde og kan ikke bekræfte tallet."
    )


def rod_aktieantal_kilde(m: dict):
    """Hvilken periodeblok bestemmer modellens rod-divisor? Motorens raekkefoelge: ytd_current, fy, ttm."""
    for blok in ("ytd_current", "fy", "ttm"):
        v = (m.get(blok) or {}).get("weighted_average_diluted_shares")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return blok
    return None


# Et ADS-selskab opgoer aktier i en anden enhed end filen; kun et ERKLAERET forhold maa ganges
# paa, og et manglende felt betyder 1:1.
ADS_FORHOLD_FELT = "ads_ratio"


# 'modelenhed' siger hvad modellens tal staar i, 'kursnotering' hvad kursen er noteret i.
ADS_NOTERING_FELT = "kursnotering"
ADS_ENHED_FELT = "modelenhed"
ADS_KURS_PR_ADS_FELT = "kurs_pr_ads"
ADS_KILDE_FELT = "ads_ratio_kilde"
ADS_ENHEDER = ("ordinaer", "ADS")


def ads_raa_forhold(m: dict):
    """Returnerer det rå ADS-forhold som float, eller None hvis det mangler eller er ugyldigt."""
    v = m.get(ADS_FORHOLD_FELT)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None
    return float(v)


def ads_forhold(m: dict):
    """Returnerer prisækvivalerende ADS-forhold, eller None ved ordinaer enhed, ugyldigt eller 1:1."""
    if m.get(ADS_ENHED_FELT) == "ordinaer":
        return None
    v = m.get(ADS_FORHOLD_FELT)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return None
    return None if v == 1.0 else float(v)


def kurs_felt_record(status: str) -> dict:
    """Omsætter kursstatus til et feltrecord; kun 'bekraeftet' tæller som bevist."""
    # "bekraeftet" her = kontrolleret i alle tre trin; enhver anden status giver "ingen_kilde".
    if status in ("bekraeftet",):
        return {"status": "bekraeftet", "kolonne_bevist": True}
    return {"status": "ingen_kilde"}


ADS_KURS_STATUSER = ("ads_kurs_afviger", "ads_felter_ugyldige")


def kurs_i_audit(res: dict, m: dict, model_path: str) -> dict:
    """Kontrollerer kursen og skriver resultatet på res; skal kaldes før klasse_bevis()."""
    # Skal kaldes FOER klasse_bevis(): kursen indgår i kildeklasserne og skal tælles med.
    tic = os.path.basename(model_path)[len("model_"):-len(".json")]
    kb = kurs_bevis(m, os.path.dirname(os.path.abspath(model_path)), tic)
    res["kurs"] = kb
    res["fields"][KURS_FELT] = kurs_felt_record(kb["status"])
    return kb


def _kurs_dato(vaerdi):
    if not isinstance(vaerdi, str) or len(vaerdi.strip()) < 10:
        return None
    try:
        from datetime import date as _d
        return _d.fromisoformat(vaerdi.strip()[:10])
    except ValueError:
        return None


def _er_weekend(vaerdi) -> bool:
    d = _kurs_dato(vaerdi)
    return d is not None and d.weekday() >= 5


def _hverdage_mellem(a, b):
    fa, fb = _kurs_dato(a), _kurs_dato(b)
    if fa is None or fb is None:
        return None
    if fa == fb:
        return 0
    retning = 1 if fb > fa else -1
    d, slut, n = fa, fb, 0
    while d != slut:
        d = d.fromordinal(d.toordinal() + retning)
        if d.weekday() < 5:
            n += 1
    return n


def kurs_bevis(model: dict, mappe: str, ticker: str = None) -> dict:
    """Kontrollerer modelkursen mod kurskvitteringen i tre trin: kilde, dato og tolerance.
    Manglende eller ugyldig kvittering giver en status og grund i stedet for at fejle."""
    # Kursen kontrolleres i TRE trin - kilde, dato, tolerance - og tolerancen maales foerst, naar de
    # to foerste holder; ellers ville et manglende datocheck laeses som "afvigelsen er 0 %".
    tic = ticker or str(model.get("ticker") or "")
    kvit_sti = os.path.join(mappe, f"kurs_{tic}.json")
    ud = {"ticker": tic, "kvittering": kvit_sti, "findes": os.path.exists(kvit_sti),
          "kilde": False, "dato": False, "tolerance": False,
          "model_kurs": model.get("spot_price"), "model_dato": model.get("spot_price_date")}
    if ads_kursnotering_bevis(model, ud):
        return ud
    if not ud["findes"]:
        ud["status"] = "ingen_kvittering"
        ud["grund"] = ("ingen kurskvittering (kurs_%s.json i modelmappen) - kursen kan ikke "
                       "foeres tilbage til et opslag" % tic)
        return ud
    try:
        with open(kvit_sti, encoding="utf-8") as fh:
            kvit = json.load(fh)
    except (ValueError, OSError) as e:
        ud["status"] = "ubrugelig_kvittering"
        ud["grund"] = f"kvitteringen kan ikke laeses ({e.__class__.__name__})"
        return ud
    mangler = [k for k in ("ticker", "kurs", "dato", "kilde") if not kvit.get(k)]
    if mangler:
        ud["status"] = "ingen_kilde"
        ud["grund"] = "kvitteringen mangler " + ", ".join(mangler)
        return ud
    ud["kilde"] = True
    ud["kvit_kurs"] = kvit["kurs"]
    ud["kvit_dato"] = kvit["dato"]
    ud["kvit_kilde"] = kvit["kilde"]
    if not isinstance(kvit["kurs"], (int, float)) or isinstance(kvit["kurs"], bool):
        ud["status"] = "ubrugelig_kvittering"
        ud["grund"] = f"kvitteringens kurs er ikke et tal ({kvit['kurs']!r})"
        return ud
    if ud.get("ads_gaelder") and "kurs_raa" in kvit:
        _raa = kvit["kurs_raa"]
        if isinstance(_raa, bool) or not isinstance(_raa, (int, float)) or _raa <= 0:
            ud["status"] = "ubrugelig_kvittering"
            ud["grund"] = f"kvitteringens kurs_raa er ikke et tal over 0 ({_raa!r})"
            return ud
        ud["kvit_kurs_raa"] = _raa
        ud["kvit_kurs"] = _raa * ud["ads_ratio"]
    if not isinstance(ud["model_kurs"], (int, float)) or isinstance(ud["model_kurs"], bool):
        ud["status"] = "mangler"
        ud["grund"] = "modellen har ingen spot_price at kontrollere"
        return ud
    if _kurs_dato(ud["kvit_dato"]) is None:
        ud["status"] = "dato_ukendt"
        ud["grund"] = f"kvitteringens dato ({ud['kvit_dato']!r}) kan ikke laeses som dato"
        return ud
    if _er_weekend(ud["kvit_dato"]):
        ud["status"] = "dato_ikke_handelsdag"
        ud["grund"] = f"kvitteringens dato {ud['kvit_dato']} er en weekenddag"
        return ud
    if _kurs_dato(ud["model_dato"]) is None:
        ud["status"] = "dato_ukendt"
        ud["grund"] = f"modellens spot_price_date ({ud['model_dato']!r}) kan ikke laeses som dato"
        return ud
    dage = _hverdage_mellem(ud["kvit_dato"], ud["model_dato"])
    ud["hverdage"] = dage
    if dage > 3:
        ud["status"] = "dato_for_gammel"
        ud["grund"] = (f"kvitteringen er {dage} handelsdage fra modellens dato "
                       f"({ud['kvit_dato']} mod {ud['model_dato']}) - grænsen er 3")
        return ud
    ud["dato"] = True
    if not ud["model_kurs"]:
        ud["status"] = "mangler"
        ud["grund"] = "modellens spot_price er 0 eller tom - et forhold kan ikke regnes"
        return ud
    afv = (ud["model_kurs"] - ud["kvit_kurs"]) / ud["kvit_kurs"]
    ud["afvigelse"] = afv
    if abs(afv) > 0.02:
        ud["status"] = "kurs_afviger"
        ud["grund"] = (f"modellen staar paa {ud['model_kurs']} mod kvitteringens "
                       f"{ud['kvit_kurs']} ({afv:+.2%}) - grænsen er ±2 %")
        return ud
    ud["tolerance"] = True
    ud["status"] = "bekraeftet"
    ud["grund"] = (f"samme kurs som kvitteringen ({ud['kvit_kurs']} {ud['kvit_dato']}, "
                   f"{afv:+.2%}, {dage} handelsdage fra modellens dato)")
    return ud


def _halv_sidste_decimal(tal) -> float:
    from decimal import Decimal
    e = Decimal(str(tal)).as_tuple().exponent
    return 0.5 * 10 ** (e if isinstance(e, int) and e < 0 else 0)


def ads_kursnotering_bevis(model: dict, ud: dict) -> bool:
    """Kontrollerer kursnotering/modelenhed/ads_ratio; saetter ud['status'] og ud['grund'].
    Returnerer True naar noget er galt."""
    kn, me = model.get(ADS_NOTERING_FELT), model.get(ADS_ENHED_FELT)
    if kn is None and me is None:
        return False

    def tal(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0

    def ugyldig(grund):
        ud["status"] = "ads_felter_ugyldige"
        ud["grund"] = grund
        return True

    for navn, v in ((ADS_NOTERING_FELT, kn), (ADS_ENHED_FELT, me)):
        if v is not None and v not in ADS_ENHEDER:
            return ugyldig(f"'{navn}' skal vaere \"ordinaer\" eller \"ADS\" ({v!r})")
    if kn == "ordinaer" and me == "ADS":
        return ugyldig("kursen er noteret pr. ordinaer aktie, men modellen staar i ADS - de to kan ikke "
                       "sammenholdes uden et forhold, der ikke er erklaeret her")
    if kn != "ADS":
        return False
    ratio = ads_raa_forhold(model)
    if ratio is None:
        return ugyldig("kursnotering er ADS, men 'ads_ratio' er ikke et tal over 0")
    kilde = model.get(ADS_KILDE_FELT)
    if not isinstance(kilde, str) or not all(o in kilde.lower() for o in ("ads", "share")):
        return ugyldig("kursnotering er ADS, men 'ads_ratio_kilde' mangler eller nævner ikke baade \"ADS\" og "
                       "\"share\" - forholdet skal kunne foeres til en linje i 20-F'en")
    if me is None:
        return ugyldig("kursnotering er ADS, men 'modelenhed' mangler")
    spot = model.get("spot_price")
    pr_ads = model.get(ADS_KURS_PR_ADS_FELT)
    if me == "ordinaer":
        if not tal(pr_ads):
            return ugyldig("modelenhed er ordinaer og kursnotering ADS, men 'kurs_pr_ads' er ikke et tal over 0")
        forventet = pr_ads * ratio
    else:
        if pr_ads is None:
            return False
        if not tal(pr_ads):
            return ugyldig("'kurs_pr_ads' er ikke et tal over 0")
        forventet = pr_ads
    if not tal(spot):
        return False
    ud["ads"] = {"kursnotering": kn, "modelenhed": me, "ads_ratio": ratio, "kurs_pr_ads": pr_ads,
                 "forventet_spot": forventet}
    if me == "ordinaer":
        ud["ads_gaelder"] = True
        ud["ads_ratio"] = ratio
    tol = max(0.005 * abs(spot), _halv_sidste_decimal(spot))
    if abs(spot - forventet) > tol:
        ud["status"] = "ads_kurs_afviger"
        ud["grund"] = (f"spot_price {spot} er ikke kurs_pr_ads {pr_ads} x ads_ratio {ratio:g} = "
                       f"{forventet:g} (tolerance {tol:g}) - modellens kurs og ADS-kursen staar paa hvert sit grundlag"
                       if me == "ordinaer" else
                       f"spot_price {spot} er ikke kurs_pr_ads {pr_ads} (tolerance {tol:g}) - modellen staar "
                       "i ADS, saa de to skal vaere ens")
        return True
    return False


def kursnotering_advarsel(model: dict) -> str:
    """Advarer hvis modellen har reelle ADS-felter men mangler kursnotering; ellers tom streng."""
    if model.get(ADS_NOTERING_FELT) is not None:
        return ""
    enhed = str(model.get(ADS_ENHED_FELT) or "").strip()
    forhold = ads_raa_forhold(model)
    reelle_ads = (
        enhed.upper() == "ADS"
        or (forhold is not None and forhold != 1.0)
        or model.get(ADS_KURS_PR_ADS_FELT) is not None
    )
    if not reelle_ads:
        return ""
    return ("kursnotering_mangler: modellen har ADS-felter, men mangler 'kursnotering' - "
            "det er ikke kontrolleret, om spot_price er en ADS-kurs eller aktiens egen kurs "
            "(felter: kursnotering, modelenhed, ads_ratio, ads_ratio_kilde, kurs_pr_ads).")


def kurs_advarsel(model: dict, kb: dict) -> str:
    """Advarer hvis en modelkurs ikke er bekræftet; tom streng når kursen mangler eller er godkendt."""
    if not kb.get("model_kurs"):
        return ""
    if kb["status"] == "bekraeftet":
        return ""
    tic = kb["ticker"] or "modellen"
    return (f"Kursen ({tic}): spot_price {kb['model_kurs']} er IKKE kontrolleret - {kb['grund']}. "
            "Kursen gaar direkte ind i sikkerhedsmarginen, saa et ubevist kursfelt flytter dommen "
            "mere end noget andet enkelt tal.")


def klasse_bevis_advarsel(res: dict, kb: dict, model: dict = None) -> list:
    """Returnerer advarselstekster for ubeviste klasse A-felter; tom liste hvis alt er dækket."""
    m = kb["a_ubeviste"]
    uden_post = kb["a_uden_post"]
    if not m and not uden_post:
        return []
    a = kb["klasser"]["A"]
    navn = f"{res.get('model')}: " if res.get("model") else ""
    ud = []
    if m:
        ud.append(f"{navn}Kildeklasse A: {a['beviste']} af {a['felter']} felter, som vaerdien SKAL "
                  f"kunne bevise, staar ubevist - " +
                  "; ".join(f"'{x['felt']}' ({x['grund']})" for x in m) +
                  ". Klassen kraever en filing-raekke; et ubevist aktietal eller en ubevist "
                  "nettogaeld flytter hver vaerdi pr. aktie.")
    if uden_post:
        ud.append(f"{navn}Kildeklasse A, tilstanden 'ingen post': {len(uden_post)} A-felter er "
                  "besvaret med 0, fordi regnskabet ikke har posten - " +
                  ", ".join(f"'{x}'" for x in uden_post) +
                  ". De taelles som besvaret, ikke som bevist, og de skal derfor ikke laeses "
                  "som et flueben.")
    ud.append(f"{navn}Kildeklasse A er en ADVARSEL, ikke en bindende regel: et ubevist A-felt "
              "flytter hverken dom, loft eller vaerdi. Den bliver foerst bindende, naar kvitteringen "
              "har et felt at binde den til.")
    return ud
