# XBRL-dækning (Track I og kildeaudit)

Mappingen ligger i `ingestion/xbrl_facts.py` (`FELT_MAPPING` med **36 modelfelter** og
`IKKE_DAEKKET_V1` med 6 bevidste huller). `audit/facts_matcher.py` læser den kanoniske
fakta-JSON (schema 1) og er fail-closed: manglende eller tvetydige fakta bekræfter aldrig et
felt. `audit/source_audit.py` bruger XBRL-fakta som eneste kilde for modellens felter.

Eksemplerne bærer ægte `fakta_MSFT.json` og `fakta_NVDA.json`, genereret kanonisk fra de
trimmede SEC-fixtures i `tests/fixtures/xbrl/` med SEC-URL, entity og proveniens pr. faktum.
Målte tal i eksemplerne (XBRL-only):

- **MSFT:** 47 bekræftet / 0 svage / 3 `nul_uden_post` / 2 uden kilde / 0 fejl; kvittering 37/41
  bevist (`andel_bevist` 0.9024), `kritiske_ubeviste = []`, `hard_stops = 0`.
- **NVDA:** 57 bekræftet / 0 svage / 2 `nul_uden_post` / 5 uden kilde / 0 fejl; kvittering 40/42
  bevist (`andel_bevist` 0.9524), `kritiske_ubeviste = []`, `hard_stops = 0`.
- Begge kører fortsat `GODKENDT`/`BUY`/`HOLD` med `gate.max_rating = BUY` og central værdi
  henholdsvis `409.7748320032173` og `139.58702127925542`.
- **Uden en gyldig faktafil** bekræftes intet: auto-manglende faktafil giver advarsel og tidlig
  retur med 0 kontrollerede felter; eksplicit manglende/ugyldig faktafil giver `[Fakta]`-fejl.

## Mappede enkelt-tags

| Modelfelt | Prioriterede koncepter (`us-gaap`/`dei`) | Periode |
|---|---|---|
| `revenue` | `RevenueFromContractWithCustomerExcludingAssessedTax`, `Revenues`, `SalesRevenueNet` | duration |
| `cogs` | `CostOfRevenue`, `CostOfGoodsAndServicesSold` | duration |
| `ebit` | `OperatingIncomeLoss` | duration |
| `ebt` | `IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest`, `IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments` | duration |
| `tax` | `IncomeTaxExpenseBenefit` | duration |
| `net_income` | `NetIncomeLoss`, `ProfitLoss` | duration |
| `cfo` | `NetCashProvidedByUsedInOperatingActivities`, `NetCashProvidedByUsedInOperatingActivitiesContinuingOperations` | duration |
| `capex` | `PaymentsToAcquirePropertyPlantAndEquipment`, `PaymentsToAcquireProductiveAssets` | duration |
| `sbc` | `ShareBasedCompensation`, `AllocatedShareBasedCompensationExpense` | duration |
| `da` | `DepreciationDepletionAndAmortization`, `DepreciationAndAmortization`, `DepreciationAmortizationAndAccretionNet` | duration |
| `interest_paid` | `InterestPaidNet`, `InterestPaid` | duration |
| `interest_income` | `InvestmentIncomeInterest` | duration |
| `buybacks` | `PaymentsForRepurchaseOfCommonStock`, `PaymentsForRepurchaseOfEquity` | duration |
| `dividends` | `PaymentsOfDividendsCommonStock`, `PaymentsOfDividends` | duration |
| `acquisitions` | `PaymentsToAcquireBusinessesNetOfCashAcquired`, `PaymentsToAcquireBusinessesGross` | duration |
| `nci_distributions` | `PaymentsOfDividendsMinorityInterest`, `PaymentsToMinorityShareholders` | duration |
| `share_tax_withholding` | `PaymentsRelatedToTaxWithholdingForShareBasedCompensation` | duration |
| `weighted_average_diluted_shares` | `WeightedAverageNumberOfDilutedSharesOutstanding` (shares) | duration |
| `diluted_shares` | `WeightedAverageNumberOfDilutedSharesOutstanding` (shares); rod-divisor/ADS i `source_audit` | duration |
| `equity` | `StockholdersEquity`, `StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest` | instant |
| `operating_leases` | `OperatingLeaseLiabilityNoncurrent` (bevidst kun langfristet del) | instant |
| `preferred_stock` | `PreferredStockValue`, `PreferredStockValueOutstanding` | instant |
| `supplier_finance_programs` | `SupplierFinanceProgramObligation` | instant |
| `noncontrolling_interests` | `MinorityInterest` | instant |
| `marketable_equity_securities` | `EquitySecuritiesFvNi` | instant |
| `net_ppe_current` | `PropertyPlantAndEquipmentNet` (seneste) | instant |
| `net_ppe_prior` | `PropertyPlantAndEquipmentNet` (forrige) | instant |
| `goodwill` | `Goodwill` | instant |
| `pension_deficit` | (ingen — tagløs `valgfri_nul`, se nedenfor) | instant |
| `shares_outstanding_current` | `dei:EntityCommonStockSharesOutstanding` (shares) | instant |
| `accounts_receivable` | `AccountsReceivableNetCurrent`, `AccountsReceivableNet` | instant |
| `inventory` | `InventoryNet` | instant |
| `accounts_payable` | `AccountsPayableCurrent` | instant |

## Sum-regler (`total_first_sum`)

Reglerne ligger i `audit/facts_matcher.py` og bevarer del-faktaenes egen proveniens.

| Modelfelt | Total-tag først | Dele (gensidigt udelukkende) |
|---|---|---|
| `cash_and_st_investments` | `CashCashEquivalentsAndShortTermInvestments` | `CashAndCashEquivalentsAtCarryingValue` + (`ShortTermInvestments` \| `MarketableSecuritiesCurrent` \| `DebtSecuritiesCurrent`) |
| `total_debt` | `DebtLongtermAndShorttermCombinedAmount`, `LongTermDebt` | `LongTermDebtNoncurrent` + `LongTermDebtCurrent` |
| `intangibles` | `IntangibleAssetsNetExcludingGoodwill` | `FiniteLivedIntangibleAssetsNet` + `IndefiniteLivedIntangibleAssetsExcludingGoodwill` |

Total-tag bruges først; findes både total og komplette dele, skal total svare til delsummen
(ellers fail-closed). Et manglende del-tag er ikke `0`; dele må kun kombineres med samme
periode, enhed og `filed`/`accn`. `diluted_shares`/`weighted_average_diluted_shares` deler
samme standardtag, og ADS-forhold håndteres i `source_audit`.

## `valgfri_nul` (kun sekundære balanceposter)

Eksplicit whitelist: `{pension_deficit, preferred_stock, supplier_finance_programs}`.
`pension_deficit` har intet entydigt enkelt US-GAAP-tag og optræder derfor uden
taxonomy/concept i `field_map`; de to andre har koncepter.

- Modelværdi præcis `0` + ingen fact for perioden → `nul_uden_post` med grund.
- Modelværdi `0` + fact ≠ `0` → `forkert_vaerdi` (hard stop), aldrig `nul_uden_post`.
- Modelværdi `0` + fact = `0` → almindelig `bekraeftet`.
- Modelværdi ≠ `0` + ingen fact → `mangler` (ikke `nul_uden_post`).
- Kontrakten valideres af både `audit/facts_matcher.py` og `ingestion/facts.py`;
  `source_audit.py` har et statisk whitelist-veto, så en muteret faktafil ikke kan gøre
  andre felter til `valgfri_nul`.

## Data-drevne undtagelser (`xbrl_exceptions`)

Undtagelser ligger som data i `model_<TIC>.json` under top-level `"xbrl_exceptions"`, ikke i
audit-koden. Hver entry er nøglet på `"<blok>.<felt>"` og har:

```json
{"reason": "kort, konkret begrundelse", "period_end": "YYYY-MM-DD"}
```

`reason` skal være ikke-tom og `period_end` en gyldig ISO-dato. Undtagelsen er kun aktiv, når
`period_end` matcher blokkens periode-end for den aktuelle kørsel; ellers ignoreres den (og
`[XBRL-krav]` gælder fortsat). Ugyldige entries ignoreres fail-closed med en note. En aktiv
undtagelse gør aldrig feltet `bekraeftet` eller bevist i `kvittering()`, og ingen anden kilde
kan opgradere feltet. Et gyldigt XBRL-fact bruges fortsat normalt; et forkert fact giver
`forkert_vaerdi`.

Aktuelle entries i eksemplerne:

| Model | Felt | period_end | Grund |
|---|---|---|---|
| `model_MSFT.json` | `fy.da`, `ytd_current.da`, `ytd_prior.da` | 2026-06-30 / 2026-09-30 / 2025-09-30 | Intet samlet D&A-tag; `Depreciation` 34.300 + `AmortizationOfIntangibleAssets` 4.700 = 39.000 mod modellens 38.534; delsummen må ikke gættes. |
| `model_MSFT.json` | `fy.acquisitions`, `ytd_current.acquisitions`, `ytd_prior.acquisitions` | 2026-06-30 / 2026-09-30 / 2025-09-30 | Intet standardtag/standardrække i det trimmede udtræk. |
| `model_NVDA.json` | `fy.interest_paid` | 2026-01-25 | `InterestPaidNet` findes kun til og med FY2025; `InterestExpenseNonoperating` må aldrig bruges. |
| `model_NVDA.json` | `balance.shares_outstanding_current` | 2026-10-25 | `dei:EntityCommonStockSharesOutstanding` er cover-page-afrundet 24.000 mio. mod modellens 24.063; ingen løs tolerance. |

## Bevidste ikke-XBRL-/modelinput-felter

`IKKE_DAEKKET_V1` (aldrig gættet, aldrig bekræftet i auditten):

| Felt | Klassifikation | Grund |
|---|---|---|
| `other_income_net` | Afledt residualpost | Mellem EBIT og EBT; kandidat-tags dækker forskellige begreber på tværs af selskaber. |
| `capitalized_software` | Ikke-XBRL modelinput | Ikke et entydigt cashflow-tag. |
| `ppa_amortization` | Ikke-XBRL modelinput | Ingen entydig standardtag for PPA-amortisering alene. |
| `long_term_investments` | Ikke-XBRL modelinput | Flere standardkoncepter med forskellig afgrænsning. |
| `non_marketable_securities` | Ikke-XBRL modelinput | Flere koncepter for unoterede værdipapirer. |
| `net_income_to_common_ttm` | Afledt/modelinput | TTM er ikke et XBRL-tag; beregnes som FY + YTD_current − YTD_prior. |

## Kendte begrænsninger

- Kun `us-gaap` og `dei` i SEC `companyfacts`; extension-tags, dimensionsmetadata, segmenter og
  ikke-XBRL-kilder (fx 6-K/8-K) ignoreres.
- Kun USD og `shares`; en anden enhed/valuta afvises frem for at blive omregnet.
- TTM er en beregnet størrelse og kræves aldrig som enkelt-tag.
- Fixtures i `tests/fixtures/xbrl/` er trimmede (`end >= 2024-01-01`, kun mappede koncepter);
  syntetiske fixtures er kun edge-case-tests og aldrig kildebevis.
- `--kraev-xbrl` kræver en gyldig faktafil og afviser kendte mappede felter uden XBRL-bevis;
  `xbrl_exceptions` og `valgfri_nul` er de eneste eksplicitte undtagelser.
- En faktafil skal ligge i modelmappen for at kunne hashes i kvitteringens `kildefiler_sha256`.
