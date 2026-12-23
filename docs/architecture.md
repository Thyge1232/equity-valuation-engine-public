# Arkitektur og læseguide

Kort vej gennem koden i den rækkefølge, en kørsel følger. Brug fil- og
funktionsnavne – linjenumre ændrer sig.

## Fra model til dom

1. **`engine/cli.py` → `main()`** læser `--model` og kalder
   `evaluate_model_file()`.
2. **`engine/pipeline.py` → `evaluate_model_file()`** indlæser JSON-filen til
   dict'en `model` og kalder `officiel_dom(model, kvittering)`.
3. **`engine/gates.py` → `officiel_dom()`** sender modellen gennem
   `engine/inputlag.py` (`run_med_anker`), som internt kalder `run(model)`.
4. **`engine/pipeline.py` → `run(model)`** tjekker `entity_gate` (kun
   `corporate`), slår sporet op i `TRACKS` og kalder `run_track_1(model)`.
   Resultatet får motor-/policy-metadata og `case_profil`.
5. **`engine/pipeline.py` → `run_track_1(model)`** validerer med
   `validate_track_1()` (fælles felter via `validate_common()`), tjekker
   regnskabsvalutaens Rf-benchmark og kører de otte trin i rækkefølge.
   `errors` → `HARD STOP`, `warnings` → advarsler/loft, `notes` → information.

## De otte trin (`engine/spor1/`)

| Trin | Fil | Indgangsfunktion | Resultat-type |
|---|---|---|---|
| 1 | `indgang_skat.py` | `_rt1_indgang_skat` | `IndgangSkatResultat` |
| 2 | `balance_kapital.py` | `_rt1_balance_kapital` | `BalanceKapitalResultat` |
| 3 | `scenarier.py` | `_rt1_scenarier` | `ScenarierResultat` |
| 4 | `dcf_3fase.py` | `_rt1_dcf_3fase` | `Dcf3FaseResultat` |
| 5 | `vending_gate_port.py` | `_rt1_vending_gate_port` | `VendingGatePortResultat` |
| 6 | `vaekst_loft.py` | `_rt1_vaekst_loft` | `VaekstLoftResultat` |
| 7 | `dual_valuation.py` | `_rt1_dual_valuation` | `DualValuationResultat` |
| 8 | `tre_vaerdier_kontroller.py` | `_rt1_tre_vaerdier_kontroller` | `TreVaerdierResultat` |

Hvert trin returnerer et `NamedTuple` med navngivne felter. Rækkefølgen af
felterne er den samme som den gamle tuple-retur (så eksisterende unpacking
virker), og hver klasse står øverst i sin fil sammen med trinets primære
funktion; hjælpefunktioner står nedenunder. Kontrakten er dækket af
`tests/test_result_contracts.py`.

## Øvrige lag

- **`engine/validation.py`**: fælles validering (`validate_common`) og
  spor-specifik validering (`validate_track_1`), samt `entity_gate`.
- **`engine/gates.py`**: dommen efter beregningen (`afgoer_dom`,
  `anvend_kildekrav`, `motorens_koebsbeslutning`, `anvend_analytiker_veto`).
- **`engine/config.py`**: validerer `engine/data/*.json` ved indlæsning
  (`indlaes_data`/`laes` med tydelige fejl om fil, nøgle og forventet type) og
  bevarer modulkonstanterne. Frosne tabeller og hjælpere som `taksonomi` og `num`.
- **`engine/helpers.py`**: beregningshjælpere (fx `ttm`, `wacc_vaegtet`).
- **`audit/source_audit.py`**: uafhængig XBRL-kildeaudit → `kilde_<TIC>.json`;
  kvitteringsschema 5 er uændret. Begge offentlige eksempler bærer en gyldig
  faktafil (`fakta_<TIC>.json` i modelmappen), som auto-detekteres, og XBRL er
  eneste kilde for modellens felter. `--fakta FIL` er en eksplicit override, men
  filen skal ligge i modelmappen, så kvitteringen kan hashe den.
- **`ingestion/`**: SEC-klient/cache, XBRL `companyfacts`-udtræk og den kanoniske
  fakta-JSON-kontrakt.

## Datakilder og datalag

- **SEC-klient og cache:** `ingestion/sec_client.py` (`hent_svar`, `hent_raa`,
  `get_company_cik`, `get_latest_filings`, `filings_url`) har timeout,
  retry/backoff, enkel rate-limit og typede fejl; `SEC_USER_AGENT` læses ved
  hvert kald. `get_latest_filings` finder seneste 10-K/20-F/40-F og 10-Q; 6-K
  ignoreres. `ingestion/sec_cache.py` (`skriv_cache`, `laes_cache`, `cache_mappe`,
  `ttl_for_url`) cacher kun GET-svar med status 200 under nøglen `sha256(url)`,
  verificerer indholdets sha256 ved hit og skriver atomisk. Mutable JSON-endpoints
  har kort TTL; arkivfiler under `/Archives/edgar/data/` har ingen udløb.
  Placering: `EVE_SEC_CACHE_DIR` eller `.cache/sec`.
- **XBRL → fakta-JSON:** `ingestion/xbrl_facts.py` (`udtraek_fakta`,
  `vaelg_faktum`, `map_felter`, `til_dokument` og CLI) læser US-GAAP/dei
  `companyfacts` og skriver den kanoniske kontrakt i `ingestion/facts.py`
  (`ExtractionDocument`, `Fact`, `valider_dokument`, `til_json`/`fra_json`).
  Kontrakten accepterer kun kilden `xbrl` (`KILDER = ("xbrl",)`). Fakta indeholder
  rå værdi + enhed og periode/proveniens; model-mapping og skalering sker først i
  mappingen. For `capex` prøves `PaymentsToAcquirePropertyPlantAndEquipment` før
  `PaymentsToAcquireProductiveAssets`. Statuskoder valideres mod
  `audit/udtraek_status_kontrakt.KODE_KONSEKVENS`.
- **Fakta-adapter i kildeauditten:** `audit/facts_matcher.py` (`match_felt`,
  `match_felter`, `dokument_fejl`) matcher modelfelter numerisk mod et
  fakta-dokument og bruger samme statusvokabular som `res["fields"]`; den er
  fail-closed og importerer ikke `ingestion`. `rolle` (`latest`/`prior`) styrer
  instant-balancer sammen med eksakt `end`. `audit/source_audit.py` (`audit`)
  auto-detekterer `fakta_<TIC>.json` i modelmappen ud fra `model_<TIC>.json`, og
  CLI'ets `--fakta FIL` er en eksplicit override (filen skal ligge i modelmappen,
  så kvitteringen kan hashe den; `--all` og `--fakta` kan ikke kombineres). En gyldig
  faktafil tilføjes til `res["filings"]` og dermed kvitteringens
  `kildefiler`/`kildefiler_sha256`, og `res["fakta"]` får metadata og
  dækningsoversigt (`mappede`, `fallback`, `svage`, `mangler`, `valgfri_nul`,
  `undtagelser`, `grunde`; `fallback` er tom, da XBRL er eneste kilde).
  Periodefiltre udledes for `fy`, `ytd_current`, `ytd_prior` (bl.a. via
  `end_before`, hvor `facts_matcher.match_felt()` vælger nyeste `periode.end`) og
  `balance`; `balance.net_ppe_prior` matches på `fy.period_end`
  med `rolle="latest"`. Data-drevne undtagelser (`xbrl_exceptions` i
  `model_<TIC>.json` med `reason` + `period_end`) gælder kun mens perioden matcher,
  giver `mangler`/`dokumenteret_undtagelse` og tæller aldrig som bevist. `nul_uden_post`
  er forbeholdt de tre sekundære `valgfri_nul`-balanceposter (`pension_deficit`,
  `preferred_stock`, `supplier_finance_programs`) ved modelværdi 0 uden fact for
  perioden; et fact ≠ 0 giver `forkert_vaerdi`. Uden en gyldig faktafil bekræftes
  intet: manglende auto-detekteret faktafil giver advarsel og tidlig retur med 0
  kontrollerede felter; eksplicit manglende/ugyldig faktafil giver `[Fakta]`-fejl;
  `--kraev-xbrl` kræver en gyldig faktafil og giver `[XBRL-krav]`-fejl for kendte
  mappede felter uden XBRL-bevis. Begge eksempler giver MSFT 47 bekræftet / 0 svage /
  3 `nul_uden_post` / 2 uden kilde / 0 fejl (kvittering 37/41, `andel_bevist` 0.9024)
  og NVDA 57 / 0 / 2 / 5 / 0 (kvittering 40/42, `andel_bevist` 0.9524), med
  `kritiske_ubeviste = []`, `hard_stops = 0` og `GODKENDT`/`BUY`/`HOLD`
  (`max_rating = BUY`). Kvitteringsschema 5 og `audit/udtraek_status_kontrakt.py`
  er uændrede. `audit/evidence.py` bevarer kurs- og ADS-bevis (`kurs_i_audit`,
  `ads_forhold`, `svagt_advarsel`); valgfri manuel hentning af `kurs_<TIC>.json`
  ligger i `ingestion/price_client.py`. Dækningsmatrixen ligger i
  [`xbrl_coverage.md`](xbrl_coverage.md).
- **Pakkeretning:** `ingestion` må importere `audit.udtraek_status_kontrakt`;
  `audit` og `engine` må ikke importere `ingestion`. `facts_matcher` læser kun
  ren JSON/stdlib, validerer dokumentkontrakten selvstændigt og bruger en stram
  XBRL-tolerance.

## Konventioner

- Modulfiler: docstring → imports → konstanter → primær funktion → hjælpere →
  evt. `main()` nederst.
- Listerne `errors`, `warnings` og `notes` oprettes i `run_track_1` og muteres
  på plads gennem hele sporet.
- Adfærd og tal må ikke ændre sig ved ren oprydning: kør
  `python -m pytest -q` og sammenlign MSFT/NVDA-eksemplerne.
- Kontrakterne dækkes af `tests/test_result_contracts.py`, `tests/test_data_files.py`,
  `tests/test_model_contract.py`, XBRL-integrationen `tests/test_fakta_integration.py`
  og golden/paritetstesten `tests/test_golden_examples.py`. Den bevidste
  fail-closed-demo er `tests/test_fail_closed_demo.py` (muteret kopi i `tmp_path`).
  Alle tests er offline. XBRL-fixtures i `tests/fixtures/xbrl/` består af trimmede
  SEC-`companyfacts` (`*_real.json`) og syntetiske edge-case-fixtures
  (`*_synthetic.json`); se `tests/fixtures/xbrl/README.md` for kilde, trim-regel og
  sha256.
- Suiten har 314 tests i 20 testfiler. Den gamle udtræksvej er fjernet: 3.321 linjer i
  slettede legacy-moduler og -tests samt 594 linjer trimmet i `audit/source_audit.py`
  (1.180 → 765), `audit/evidence.py` (355 → 328) og `ingestion/sec_client.py`
  (408 → 256) (i alt 3.915 linjer).
