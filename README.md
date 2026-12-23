# Equity Valuation Engine

Deterministisk Python-motor til fundamental aktieanalyse og kildeverificeret værdiansættelse
oven på SEC XBRL (`companyfacts`) — med fail-closed kildeaudit og kontroller
(`GODKENDT` / `HARD STOP`).

> Python 3.12 · Track I 8-trins pipeline · XBRL-only kildeaudit · kvittering schema 5 ·
> offline pytest (314 tests) · eksempler: `MSFT` og `NVDA` (begge grønne).

## Hurtig start

```bash
pip install -e ".[ui,dev]"

# Kør motoren på de to eksempler
python -m engine.cli --model examples/MICROSOFT/model_MSFT.json --ingen-historik
python -m engine.cli --model examples/NVIDIA/model_NVDA.json --ingen-historik

# Kør kildeauditten (auto-detekterer fakta_<TIC>.json i modelmappen)
python -m audit.source_audit examples/MICROSOFT/model_MSFT.json --no-write
python -m audit.source_audit examples/NVIDIA/model_NVDA.json --kraev-xbrl --no-write

# Streamlit-UI: XBRL + Valuation (eksempler offline; SEC-hentning kun på knaptryk)
streamlit run app.py

# Offline test, lint og bytecode-tjek
python -m pytest -v
python -B -m ruff check .
python -B -m compileall -q engine audit ingestion app.py tests
```

## Hvad det gør

- **Én datakilde:** `ingestion/` henter SEC `companyfacts` (US-GAAP/dei) og udtrækker en
  kanonisk `fakta_<TIC>.json` (schema 1). Der er ingen HTML-, PDF- eller Markdown-udtræksvej.
- **Fail-closed kildeaudit:** `audit/source_audit.py` matcher hvert modeltal mod faktafilen via
  `audit/facts_matcher.py` og udsteder `kilde_<TIC>.json` (schema 5). Uden en gyldig faktafil
  bekræftes intet; manglende eller svag dokumentation sænker rating-loftet eller giver `HARD STOP`.
- **Deterministisk motor:** `engine/` validerer modellen og kører den otte-trins Track I-pipeline
  (skat/TTM → kapitalomkostninger og EV-bro → scenarier → 3-fase DCF → vendingsgate → vækstloft
  og Reverse DCF → dual valuation → tre værdier og beslutning). Ingen LLM indgår i regnestykket.
- **Let at revidere:** ren Python + stdlib/JSON; kun `requests` bruges til SEC-klienten
  (og `streamlit` til UI'et).

## Arkitektur

```mermaid
flowchart LR
    SEC["SEC EDGAR companyfacts"] --> XBRL["ingestion/xbrl_facts.py"]
    XBRL --> Fakta["fakta_<TIC>.json"]
    Fakta --> Audit["audit/facts_matcher.py + source_audit.py"]
    Model["model_<TIC>.json"] --> Audit
    Model --> Engine["engine.cli → engine/pipeline.py"]
    Audit --> Receipt["kilde_<TIC>.json (schema 5)"]
    Receipt --> Gate["engine/gates.py"]
    Engine --> Gate
    Gate --> Out["GODKENDT / HARD STOP · BUY / HOLD / SELL / BLOCKED"]
```

Læs kaldskæden og de otte trins resultattyper i [`docs/architecture.md`](docs/architecture.md);
den fulde XBRL-matrix og undtagelser ligger i [`docs/xbrl_coverage.md`](docs/xbrl_coverage.md).

### Udvalgte moduler

| Område | Filer |
|---|---|
| Motor | `engine/pipeline.py`, `gates.py`, `validation.py`, `spor1/` (8 trin), `data/` |
| Audit | `audit/source_audit.py`, `facts_matcher.py`, `evidence.py`, `receipt.py`, `udtraek_status_kontrakt.py` |
| Indtag | `ingestion/sec_client.py`, `sec_cache.py`, `xbrl_facts.py`, `facts.py`, `price_client.py` |
| Øvrigt | `app.py` (Streamlit), `examples/`, `tests/`, `docs/` |

## Eksempler

Begge eksempler kører offline på ægte trimmede SEC-fixtures. `fakta_<TIC>.json` er genereret
kanonisk fra real-fixtures; kvitteringerne indeholder kun `fakta_<TIC>.json` i `kildefiler`.

| Eksempel | Motor | Central værdi | Audit (bekræftet/svag/nul/uden kilde/fejl) | Kvittering |
|---|---|---:|---|---|
| `MICROSOFT` (`MSFT`) | `GODKENDT` / `BUY` / `HOLD` | `409.7748320032173` | 47 / 0 / 3 / 2 / 0 | 37/41 = 0.9024 |
| `NVIDIA` (`NVDA`) | `GODKENDT` / `BUY` / `HOLD` | `139.58702127925542` | 57 / 0 / 2 / 5 / 0 | 40/42 = 0.9524 |

- Fuld maskinoutput: [`examples/MICROSOFT/analyse_MSFT.md`](examples/MICROSOFT/analyse_MSFT.md)
  og [`examples/NVIDIA/analyse_NVDA.md`](examples/NVIDIA/analyse_NVDA.md) (byte-identisk med
  `engine.cli`-stdout).
- `kritiske_ubeviste = []`, `hard_stops = 0`, og `--kraev-xbrl` giver rc 0 for begge.
- Dokumenterede XBRL-huller (fx MSFT `da`/`acquisitions`, NVDA `fy.interest_paid`/
  `shares_outstanding_current`) ligger som data i `model_<TIC>.json` under `xbrl_exceptions`
  med `reason` + `period_end`; de udløber automatisk og tæller aldrig som bevist.
- Den bevidste fail-closed-demo ligger i [`tests/test_fail_closed_demo.py`](tests/test_fail_closed_demo.py):
  en muteret kopi i `tmp_path` giver `forkert_vaerdi` → `HARD STOP`/`BLOCKED`. `examples/**`
  muteres aldrig.

## XBRL-kontrakt og afgrænsning

- **36 mappede felter** i `ingestion/xbrl_facts.py`: 32 enkelt-tags (inkl. `diluted_shares`),
  3 `total_first_sum`-regler (`cash_and_st_investments`, `total_debt`, `intangibles`) og det
  tagløse `pension_deficit`. Sumreglerne ligger i `audit/facts_matcher.py` og bevarer
  del-faktaenes proveniens; total og delsum skal stemme, og en manglende del er ikke `0`.
- **`valgfri_nul`** gælder kun de tre sekundære balanceposter (`pension_deficit`,
  `preferred_stock`, `supplier_finance_programs`): modelværdi 0 uden fact → `nul_uden_post`;
  findes et fact ≠ 0 → `forkert_vaerdi`.
- **`IKKE_DAEKKET_V1`** (6 felter) gættes aldrig; umappede felter forbliver `ingen_kilde`.
- **`--fakta FIL`** er en eksplicit override, men filen skal ligge i modelmappen, så kvitteringen
  kan hashe den (`kildefiler_sha256`). `--all` og `--fakta` kan ikke kombineres.
- **Afgrænsning:** kun `us-gaap`/`dei`, USD og `shares`; 6-K, PDF/ESEF og 8-K er ikke i scope.
  I `tests/fixtures/xbrl/` er `*_real.json` trimmede rigtige SEC-data; syntetiske fixtures bruges
  kun til edge-case-tests og er aldrig kildebevis. Se [`docs/xbrl_coverage.md`](docs/xbrl_coverage.md).

## Test og verifikation

- **314 tests i 20 testfiler**, helt offline (`tests/conftest.py` blokerer sockets). Tests bruger
  `tmp_path`, `--no-write`, `--ingen-historik` og lokale fixtures og efterlader repoet rent.
- CI kører `python -m pytest -v`, `ruff check .` og
  `python -m compileall -q engine audit ingestion app.py`.
- Golden- og kontrakttests låser motorresultater, auditstatus, kvitteringsschema 5 og
  hash-selvkonsistens; fail-closed, `valgfri_nul` og `xbrl_exceptions` er dækket af negative tests.
- Den gamle HTML/Markdown-udtræksvej er fjernet: 3.321 linjer i slettede legacy-moduler og
  -tests plus 594 linjer trimmet i `source_audit.py` (1.180 → 765), `evidence.py` (355 → 328) og
  `sec_client.py` (408 → 256) — i alt 3.915 linjer.
- `pyrightconfig.json` dækker `engine`, `audit`, `ingestion`, `tests` og `app.py`.

## Designprincipper

- **Fail-closed:** manglende eller inkonsistente input giver `HARD STOP` frem for stiltiende
  antagelser; uden en gyldig XBRL-faktafil bekræftes intet modeltal.
- **Reproducerbarhed:** frossen policy (`2026.11.11`), deterministiske beregninger og kanonisk JSON.
- **Sporbarhed:** hvert modeltal kan føres tilbage til et XBRL-fact eller en dokumenteret,
  data-drevet undtagelse via `kilde_<TIC>.json`.

<sub>Interne modul- og feltnavne samt domværdier (`GODKENDT` / `HARD STOP`) er på dansk.</sub>
