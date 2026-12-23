# XBRL `companyfacts`-fixtures (SEC og syntetiske testfixtures)

Mappen indeholder to slags offline `companyfacts`-dokumenter i samme JSON-skema som SEC's
`https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json`: `cik`, `entityName`, `facts`,
taksonomier (`us-gaap`, `dei`), konceptnoder med `label` og `units` samt fact-rækker med
`start`/`end`/`val`/`accn`/`fy`/`fp`/`form`/`filed` (og enkelte `frame`). Ingen test henter
data fra nettet; filerne læses lokalt.

## Rigtige, trimmede SEC-fixtures (`*_real.json`)

`MSFT_companyfacts_real.json`, `NVDA_companyfacts_real.json`,
`WMT_companyfacts_real.json` og `CAT_companyfacts_real.json` er trimmede uddrag af SEC's
rigtige `companyfacts` for Microsoft Corp, NVIDIA Corp, Walmart Inc. og Caterpillar Inc.
Værdierne er **uændrede SEC-tal** fra de indberettede XBRL-fakta; de er ikke afledt af
eller tilpasset demo-modellerne.

| Fil | Kilde-URL | CIK | Entity | Hentet |
|---|---|---|---|---|
| `MSFT_companyfacts_real.json` | `https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json` | `0000789019` (789019) | MICROSOFT CORP | 2026-12-23 |
| `NVDA_companyfacts_real.json` | `https://data.sec.gov/api/xbrl/companyfacts/CIK0001045810.json` | `0001045810` (1045810) | NVIDIA CORP | 2026-12-23 |
| `WMT_companyfacts_real.json` | `https://data.sec.gov/api/xbrl/companyfacts/CIK0000104169.json` | `0000104169` (104169) | Walmart Inc. | 2026-12-23 |
| `CAT_companyfacts_real.json` | `https://data.sec.gov/api/xbrl/companyfacts/CIK0000018230.json` | `0000018230` (18230) | CATERPILLAR INC | 2026-12-23 |

Trim-regel (anvendt på SEC's originaldokument):

- kun taksonomierne `us-gaap` og `dei`
- kun koncepter i `ingestion.xbrl_facts.FELT_MAPPING` (inkl. sumreglernes total- og
  delkoncepter) plus `PaymentsToAcquireProductiveAssets`, `Depreciation` og
  `AmortizationOfIntangibleAssets`
- kun fact-rækker med `end >= 2024-01-01`
- `description` fjernet, `label` beholdt (konceptnavnet hvis SEC selv mangler label)

SHA-256:

| Fil | Original (før trim) | Trimmet (rå bytes) | Trimmet, LF-normaliseret |
|---|---|---|---|
| `MSFT_companyfacts_real.json` | `8c1903c041f5c27e86ed15f37debb1f41882b7904bba129ef9edc76478b1e8ea` | `94941f533071ba409a2e53e5b57ed39f1d65f5487e663eb56ec1187884b118a6` | `1b58af986ba42c426dbe72a2f6769507581e054edcd1d86c0c4aef0594ab8a69` |
| `NVDA_companyfacts_real.json` | `7988499a02062e73c52c5e49154dcd9c69f82a1d0809af3b5432f087e701de66` | `495a9f50c9920dd9203f92be09492e9f10b7c09cbcb2fc7d8580baf342b8e5ca` | `e624290d38e65bf87330f55abd57d4496580bf79ec4fc8c6dc4dade7f03b8bb5` |
| `WMT_companyfacts_real.json` | `05aff527f9a1343daa31292b3747885b9dc4dade59223c65e2e142698f9fe93b` | `742bcd01ca1f9acb8293c63f6694ea86d3342d2911a0d2fb119c602c3a13c438` | `fea75bd5fd452d84f78148c3d8bca81a2b6e6e1a55c9c8a0ba4b7f6ca1f75ca1` |
| `CAT_companyfacts_real.json` | `0fe50d57bf90ee91f2997ca309353b4b86c2adc192ba9c469623ea7c2f52cfb7` | `413a8c758c1b87a244e4e86d7d5b8a00882af1701663a98b3ec59fedf70b397d` | `a94e2336e55edbd31de98a073940137a4c8b77813e2eff2942bb1fef6cae2851` |

Den trimmede rå-fil har CRLF i det hentede uddrag; `.gitattributes` normaliserer til LF i git,
så både rå- og LF-hashen er dokumenteret. `tests/test_xbrl_real.py` efterprøver begge mod de
faktiske filer.

## Syntetiske testfixtures (`*_synthetic.json`)

`MSFT_companyfacts_synthetic.json` og `NVDA_companyfacts_synthetic.json` er **minimerede,
syntetisk genererede** dokumenter, afledt af demo-tallene i `examples/MICROSOFT/model_MSFT.json`
og `examples/NVIDIA/model_NVDA.json` (rå USD/antal = mio. × 1.000.000). De er ikke hentet fra
SEC og må **ikke** bruges som kildebevis eller regnskabskilde uden for offline tests.

De indeholder bevidste varianter til unit- og edge-case-tests: 3M-, 9M/YTD- og FY-varigheder,
sammenligningsår, flere `filed`/`accn` (bl.a. en 10-Q/A-restatement), `dei`-aktietal, en `EUR`-enhed
ud over `USD`, ukendte/ikke-mappede koncepter og en extension-taksonomi uden for `us-gaap`/`dei`.

SHA-256 (eksakt filindhold, LF-linjeslutning):

- `MSFT_companyfacts_synthetic.json`:
  `5c104043e7c4d5c738c40462e244e39ca5d0abd23599bceeb31574351a3d97f4`
- `NVDA_companyfacts_synthetic.json`:
  `ed0145371badae03e6f1b4e59f59461eedc62995e20fd1016935695b88bd4d8f`
