# AGENTS.md — arbejdsregler for dette repo

Gælder for orkestratoren og alle agenter/subagenter, der arbejder i
`equity-valuation-engine-public`. Ved tvivl gælder koden, testene og den målte adfærd frem for
ældre noter eller agentbeskeder.

## Projektet i korte træk

Deterministisk dansk aktievurderingsmotor med fail-closed kontrol (`GODKENDT` / `HARD STOP`):

- **`engine/`** — Track I: validering, skønankre, gates, pipeline og otte trin i `engine/spor1/`
  (hvert trin returnerer et `NamedTuple`). Konfiguration og runtime-data i `engine/config.py` og
  `engine/data/`.
- **`audit/`** — uafhængig XBRL-kildekontrol (`source_audit.py`), numerisk adapter mod
  fakta-JSON (`facts_matcher.py`), bevis for kurs/ADS/svage felter (`evidence.py`) og
  kvitteringer (`kilde_<TIC>.json`, schema 5). `audit/source_audit.py` auto-detekterer en
  gyldig `fakta_<TIC>.json` i modelmappen (eller `--fakta FIL` med en sti i modelmappen) og
  bruger XBRL som eneste kilde; uden en gyldig faktafil bekræftes intet. Data-drevne
  `xbrl_exceptions` i `model_<TIC>.json` og `valgfri_nul` for de tre sekundære balanceposter
  er de eneste undtagelser. `audit/udtraek_status_kontrakt.py` er en fælles kontrakt og skal
  bevares.
- **`ingestion/`** — SEC-klient med timeout/retry og cache (`sec_client.py`, `sec_cache.py`),
  XBRL `companyfacts`-udtræk (`xbrl_facts.py`) og kanonisk fakta-JSON (`facts.py`, kun kilden
  `xbrl`). `ingestion` må gerne importere `audit.udtraek_status_kontrakt`; `audit` og `engine`
  må ikke importere `ingestion`.
- **`app.py`** — tynd Streamlit-UI til XBRL + Valuation (medfølgende eksempler offline og
  SEC-hentning kun ved knaptryk).
- **`examples/`** — offentlige eksempler: `MICROSOFT` og `NVIDIA`, begge grønne med ægte
  `fakta_<TIC>.json` genereret fra rigtige SEC-fixtures, så XBRL er primær kilde. Den bevidste
  fail-closed-demo ligger i `tests/test_fail_closed_demo.py` på en muteret kopi i `tmp_path`.
- **`tests/`** — offline `pytest`-suite med golden-/paritetstest og XBRL-fixtures i
  `tests/fixtures/xbrl/`: trimmede SEC-`companyfacts` (`*_real.json`) og syntetiske
  edge-case-fixtures (`*_synthetic.json`, aldrig kildebevis). Se mappens `README.md`.
- **`docs/`** — `architecture.md`, `macro_benchmarks.md` og `xbrl_coverage.md`.

## Kommandoer

Brug Python 3.12 og undgå bar `pytest` (den kan pege på en anden installation):

```bash
python -m pytest -v
python -m engine.cli --model examples/MICROSOFT/model_MSFT.json --ingen-historik
python -m engine.cli --model examples/NVIDIA/model_NVDA.json --ingen-historik
python -m audit.source_audit examples/MICROSOFT/model_MSFT.json --no-write
python -m audit.source_audit examples/MICROSOFT/model_MSFT.json --fakta <sti\fakta_MSFT.json> --no-write
python -m audit.source_audit examples/NVIDIA/model_NVDA.json --kraev-xbrl --no-write
python -m ingestion.xbrl_facts --input tests/fixtures/xbrl/MSFT_companyfacts_real.json --ticker MSFT --format dokument
python -m ingestion.xbrl_facts --help
python -B -m ruff check .
python -m compileall -q engine audit ingestion app.py tests
```

Tests skal være helt offline, bruge `tmp_path`, `--no-write` og `--ingen-historik` og efterlade
`git status` ren.

## Faste invariants

- **MSFT:** `GODKENDT` / `BUY` / `HOLD`, `gate.max_rating = BUY`, central værdi
  `409.7748320032173`, 47 bekræftet / 0 svage / 3 `nul_uden_post` / 2 uden kilde / 0
  audit-errors med `fakta_MSFT.json` (uden gyldig faktafil bekræftes intet); kvittering 37/41
  bevist (`andel_bevist` 0.9024, `kritiske_ubeviste = []`, `hard_stops = 0`).
- **NVDA:** `GODKENDT` / `BUY` / `HOLD`, `gate.max_rating = BUY`, central værdi
  `139.58702127925542`, 57 bekræftet / 0 svage / 2 `nul_uden_post` / 5 uden kilde / 0
  audit-errors med `fakta_NVDA.json`; kvittering 40/42 bevist (`andel_bevist` 0.9524,
  `kritiske_ubeviste = []`, `hard_stops = 0`). Den bevidste fail-closed-demo ligger i
  `tests/test_fail_closed_demo.py`.
- Undtagelser fra XBRL er data i `model_<TIC>.json` under `xbrl_exceptions` (`reason` +
  `period_end`), ikke selskabsnavne i `audit/`; de tæller aldrig som bevist. `--kraev-xbrl`
  er grøn (rc 0) for begge eksempler, og kvitteringerne binder kun `fakta_<TIC>.json` i
  `kildefiler`/`kildefiler_sha256`.
- Domme, nøgletal, receipt-schema 5 og `gate.max_rating` må ikke ændre sig uden en eksplicit
  aftalt ændring og opdaterede tests.
- `examples/*/model_*.json`, `examples/*/fakta_*.json` og `examples/*/kilde_*.json` redigeres
  ikke i hånden for at få en test grøn; brug de rigtige kommandoer/audit-flowet (faktafiler fra
  rigtige SEC-fixtures via `ingestion.xbrl_facts`/`ingestion.facts`, kvitteringer via
  `audit.source_audit`).

## Arbejdsmåde

- **Mål før du antager.** Læs koden og kør kommandoen; et tal eller en påstand uden kilde er ikke
  bevis. Behandl også agenters og revieweres konklusioner som påstande, der skal efterprøves.
- **Mindst muligt indgreb.** Bevar eksisterende API, output og forretningsregler. Vælg enkle,
  additive løsninger og eksisterende mønstre frem for nye frameworks eller store omskrivninger.
  Del gerne større arbejde i små faser med egne gates.
- **Test at testen bider.** Nye/ændrede tests skal fejle uden rettelsen og være grønne med den.
  Sænk aldrig et krav eller slet en assertion for at få noget grønt.
- **Dansk kodekultur.** Korte, hjælpsomme docstrings og kommentarer; ingen interne ticket-,
  personlige eller private referencer i tracked filer.
- **Én sandhed pr. kendskab.** Tal og regler har ét sted; andre steder henviser. Hold
  `README.md` og `docs/architecture.md` ajour, når struktur/kommandoer ændres.
- **Ingen hemmeligheder eller netværk i tests.** Ingen personlige stier eller tokens i repoet.

## Agenter og orkestrering

- Orkestratoren ejer planen, git, commits, push og den samlede verifikation.
  Implementeringsagenter committer og pusher ikke.
- Brug OpenCode-subagenter (model `opencode-go/deepseek-v4.1-flash#high`, eller hvad brugeren
  aktuelt har bedt om). Agenter kører i baggrunden og giver automatisk besked — poll ikke.
- Fordel disjunkte filer mellem samtidige implementeringsagenter; én skriver pr. fil/funktion.
  Briefet indeholder mål, ejede filer, invarianter og acceptkommando.
- Efter implementering: læs diffen, kør tests/paritet, send til koldt review og ret fund (gerne
  i samme agentsession) før commit.
- Lokale skills og rollefiler ligger i gitignored mapper (`.agents/`, `.claude/`, `.opencode/`).
  De må ikke committes eller pushes.

## Git

- Stage kun eksplicit valgte stier (`git add -- <stier>`), aldrig `git add -A` eller `git add .`.
- Små, klare commits med en kort besked. Ingen force-push uden brugerens ønske.
- Rør ikke andres ucommittede ændringer, og bland ikke urelateret oprydning ind i en commit.

## Det gør vi ikke

1. Redigerer regnskabstal, `model_*.json` eller `kilde_*.json` i hånden for at opnå et ønsket
   resultat.
2. Sænker krav eller fjerner tests for at få en rettelse grøn.
3. Henter data fra nettet eller åbner sockets i tests.
4. Committer lokale skills, hemmeligheder eller personlige/interne referencer.
5. Kalder noget "verificeret", uden at kommandoen og det målte resultat fremgår.
6. Laver store omskrivninger eller nye tunge afhængigheder for en lille forbedring.
