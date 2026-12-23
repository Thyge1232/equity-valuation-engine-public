## INTEGRITETSPORT (maskinoutput fra motoren – Spor I)

| | |
|---|---|
| **Anbefaling** | **HOLD** (dom: ✅ GODKENDT, rating-loft: BUY) |
| **Kurs nu** | 422.29 |
| **Central værdi** | 409.77 (sikkerhedsmargin −3.05 %) |
| **Værdispænd** | 281.77 (forsigtig) – 537.78 (optimistisk) |
| **Købsgrænse** | 281.77 *(kursen er over købsgrænsen)* |

**Dom:** ✅ GODKENDT | **Rating-loft:** BUY
**Case-profil:** NORMAL | **Grundlag:** pengestrømmen til DCF 48,586.00 og kerne-EBIT 163,191.00 er positive, risikoscoren 6.00 er under 11, og egenkapitalen er positiv
**Motorens beslutning:** HOLD | **Endelig beslutning:** HOLD

| Nøgletal | Værdi |
|---|---:|
| Rf (USD) / Ke / WACC | 5.00 % / 10.62 % / 10.62 % (bruttovægtet 10.49 %, gulvet ved Ke pga. nettokasse) |
| Skat: t_eff (NOPAT) / t_shield (WACC) | 19.68 % / 21.00 % |
| TTM-grundlag / SBC-behandling | computed_partial / cashflow |
| TTM omsætning / Core EBIT / NOPAT | 346,445.00 / 163,191.00 / 131,069.43 |
| TTM CFO / Capex / FCF (rapporteret) | 195,878.00 / 135,921.00 / 59,957.00 |
| FCFF / FCFF efter SBC | 61,142.00 / 48,586.00 |
| Capex-intensitet | 39.23 % |
| Driftsbuffer / overskudskasse / nettogæld | 6,928.90 / 57,580.10 / -380.10 |
| Markedsværdi (diluted) / EV | 3,144,371.34 / 3,143,991.24 |
| EPS TTM / P/E (rapporteret) | 19.16 / 22.05x |
| EPS TTM / P/E (kerne: Core EBIT − nettorente, beskattet) | 17.44 / 24.21x |
| P/E-illusion (rapporteret mod kerne, positiv = driften er dyrere) | 9.83 % |
| Grundlag for scenariernes vækst | kerne-EPS |
| Investeret kapital / ROIC / Tangible ROIC | 470,128.90 / 27.88 % / 37.40 % |
| Moat spread (ROIC − WACC) | 17.26 % |
| Goodwill+immaterielle/EK | 29.2 % |
| FCFF-yield på EV (før / efter SBC) | 1.94 % / 1.55 % |
| Owner Earnings (CFO − vedligeholdelses-capex [skøn] − SBC) | 144,788.00 (yield på børsværdi 4.60 %; mod rapporteret FCF efter SBC 47,401.00) |
| Krævet vækst i 5 år (terminal låst) | 29.19 % / renset for vækst-capex 21.61 % |
| Reverse DCF g (FCFF / efter SBC) vs Rf | 8.51 % / 8.94 % vs 5.00 % |
| Reverse DCF g renset for vækst-capex | 5.71 % (vækst-capex 97,387.00) |
| Diskonteringsfaktor (1+Ke)^t, ved årets udgang | 1.2237 (t = 2) |

| Scenarie | Sandsynlighed | EPS | EPS-vækst p.a. | Indtjeningsvækst p.a. | Exit-multipel | Fremtidig kurs | PV i dag | Vægtet PV |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Bull | 25 % | 20.99 | 9.69 % | 9.69 % | 41.0x | 859.50 | 702.38 | 175.60 |
| Base | 50 % | 20.99 | 9.69 % | 9.69 % | 34.1x | 716.25 | 585.32 | 292.66 |
| Bear | 25 % | 20.99 | 9.69 % | 9.69 % | 16.2x | 340.29 | 278.08 | 69.52 |
| **Fair PV (Scenarier)** | 100 % | | | | | | | **537.78** |

Referencepunkt: med *flad* nettoindtjening og samme Bear-multipel ville Bear-PV være **231.11** mod 278.08 i modellen.

**Margin of Safety** = (Fair PV − kurs) / Fair PV = **21.47 %** (Base-case: 27.85 %) | Risk/Reward 1.13
**Sikkerhedsmargin på begge metoder** — uenigheden mellem dem er 62.47 % af den neutrale nævner (V1+V2)/2, altså over 25 %: DCF-metoden 281.77 ⇒ MoS -49.87 % | scenarieværdien 537.78 ⇒ MoS 21.47 %. Den bindende værdi er 537.78 (MoS 21.47 %); købsdommen læser den centrale og den forsigtige værdi, salgsprøven den centrale og den optimistiske; begge tal står her, fordi et metodevalg ikke må skjule, hvor langt den anden metode ligger derfra.
**Tre værdier:** forsigtig 281,77 (MoS -49,87 %) | central 409,77 (MoS -3,05 %) | optimistisk 537,78. Metodestatus: DCF VALID_WITH_WARNING (FCF/NOPAT 0.371 i startaaret ligger under 0.5: svag kontantkonvertering) | scenarieværdi VALID. Primær metode: scenarievaerdi 537.78.

**Værdiansættelsesmetoder & DCF-antagelser:**
| Metode | Værdi pr. aktie | Status / Rolle | Centrale antagelser |
|---|---:|---|---|
| 3-fase DCF | 281.77 | VALID_WITH_WARNING (krydstjek) | Start-FCFF efter SBC 48,586.00, NOPAT 131,069.43 · Fase 1: 9.41% (10 år) · Fase 2: 5.96% (5 år) · terminal_g 2.50%, TV-andel 44% |
| Vedligeholdelses-DCF | 336.15 | Beregnet, ikke valgt: capex-intensiteten kan ikke måles (der er ingen regnskabshistorik_MSFT.json, og mappen har 0 kandidater (ingen)) | Vækst-capex 97,387.00 · terminal_g 2.50%, TV-andel 37% |
| Scenariemodel | 537.78 | Primær metode (VALID, den primaere metodes tal er 537.78) | Horisont 2 år, Ke 10.62% · Base EPS 20.99 (9.69% p.a.) × 34.1x (25/50/25) |

**Samme forhold set fra kursen:** kursen skal stige **27.35 %** for at naa den bindende værdi 537.78 (kurs/værdi 0.79×). Marginen ovenfor divideres med værdien og har ingen bund nedad; dette tal divideres med kursen og kan aldrig komme under −100 %.
**3-fase DCF (FCFF efter SBC, diskonteret med WACC):** 281.77 pr. aktie, terminalværdi 44 % af værdien.

**Sensitivitet — pengestrøm: faktisk capex:**
| WACC \ g | −1 %-pt | basis | +1 %-pt |
|---|---:|---:|---:|
| 9.62 % | 325.30 | 326.81 | 328.32 |
| 10.62 % | 280.58 | 281.77 | 282.97 |
| 11.62 % | 244.80 | 245.76 | 246.72 |

**Rentefølsomhed — fair value ved Rf ±1 %-pt (Ke og WACC regnet om gennem de samme vægte):**
| Rf | Ke | WACC | Fair value |
|---|---:|---:|---:|
| 4.00 % | 9.62 % | 9.62 % | 326.81 |
| 5.00 % | 10.62 % | 10.62 % | 281.77 |
| 6.00 % | 11.62 % | 11.62 % | 245.76 |
**Risikoprofil:** regnskab 2.0 + balance 1.5 + struktur 2.5 = basis 6.0 / 15,0 ⇒ **samlet belastning 6.0** (loft 11,0)

**Aktive domsflyttende / loft-sættende regler:** [Sikkerhedsmargin]

**Kontrolpunkter** (❌ = HARD STOP, ⚠️ = skal adresseres i teksten, [Politik] = institutionel regel, ikke matematik):
- ⚠️ [Politik] [WACC] Nettokasse (-380.1): driften er ikke gældsfinansieret, så WACC sættes = Ke (10.62%) i stedet for den bruttovægtede 10.49%. Bruttovægtene ville regne kapitalomkostningen på en større kapitalbase end den EV, pengestrømmen diskonteres mod.
- ⚠️ [Kapitalanvendelse] Kapitalanvendelse 49007.0 > SBC-justeret rapporteret FCF 47401.0: kassefald/gæld skal forklares.
- ⚠️ [Bear-realisme] Bear-EPS 20.99 mod TTM kerne-EPS 17.44 er +9.69% p.a. over 2 år - og +9.69% p.a. i selve nettoindtjeningen, når det antagne fald i aktieantallet (0.00% p.a.) er trukket ud. Et scenarie med voksende overskud er ikke et stress-scenarie. Med fladt nettoresultat og samme exit-multipel ville Bear-PV være 231.11 mod 278.08. Intet rating-loft: Bear-væksten +9.69% p.a. er højst 15.00 %.
- ⚠️ [Bull-ekspansion] Bull-multipel 40.96x er > 25 % over spot 24.36x.
- ⚠️ [Base-EPS-bro] Base-EPS 20.99 er +5.3% over de 19.94, modellens egne antagelser giver: Base-EBIT 169,849.0 × TTM-bundlinjeandel 87.4% ÷ 7,446.0 aktier (fald 0.00% p.a.). Forskellen skal forklares i teksten. I margin: modellens 'base_case' svarer til 46.8% EBIT-margin (169,849 af 363,073 i omsætning), mens Base-EPS 20.99 kræver 49.2% (178,787). Vælg én margin - de to felter beskriver det samme år.
- ⚠️ [GAAP-to-Core] Other income 10697.0 > 5 % af EBIT: brug kerne-EPS, ikke GAAP-EPS. Motorens kerne-EPS er 17.44 mod rapporteret 19.16.
- ℹ️ TTM: kerneposterne er rullende, men interest_paid, dividends, other_income_net, capitalized_software er taget direkte fra helåret (ingen YTD-tal).
- ℹ️ [Politik] [Beta] Bottom-up: Damodarans ugearede branche-beta for 'Software (System & Application)' = 1.250 (kolonnen "Unlevered beta corrected for cash" i engine/data/beta.json), regearet med markedsværdi-D/E = 0.000 (nettogæld 0.0 / markedsværdi 3,144,371.3): branchebeta = 1.250. Vasicek-vaegtet 2/3 branche (1.250) + 1/3 regression (1.050) = 1.183.
- ℹ️ [Politik] [ERP] Husets standard for markedet: 4.75% (macro_benchmarks.md §2, Damodaran årsdata, 2026-01). Modellen bruger samme tal.
- ℹ️ [Multipel-benchmark] Scenariernes exit-multipler er sat mekanisk fra 3-anker-medianen; benchmarks står i metrics.multipel_benchmark.
- ℹ️ [DCF-fase1] Fase 1 sat til 10 år efter bred konkurrencefordel (moat_spread +17.26% ≥ 10%), mod modellens egne 5 år.
- ℹ️ [Arbejdskapital] DSO 65 dage, DIO 6 dage, DPO 139 dage, CCC -67 dage.
- ℹ️ [Dual-valuation] Multipel-PV (scenarieværdi) 537.78 mod motorens gældende DCF 281.77: uenigheden er 62.5% af den neutrale nævner (V1+V2)/2 = 409.77, altsaa over 25%. der er ingen 'dual_bro' i modellen. Rekalibrér, eller giv en 'dual_bro' hvis poster rammer forskellen. Moat-spændet (ROIC−WACC) er +17.26%; det er kontekst og indgaar ikke i afgørelsen.
