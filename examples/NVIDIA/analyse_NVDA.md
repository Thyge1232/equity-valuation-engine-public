## INTEGRITETSPORT (maskinoutput fra motoren – Spor I)

| | |
|---|---|
| **Anbefaling** | **HOLD** (dom: ✅ GODKENDT, rating-loft: BUY) |
| **Kurs nu** | 123.28 |
| **Central værdi** | 139.59 (sikkerhedsmargin +11.68 %) |
| **Værdispænd** | 92.31 (forsigtig) – 186.86 (optimistisk) |
| **Købsgrænse** | 92.31 *(kursen er over købsgrænsen)* |

**Dom:** ✅ GODKENDT | **Rating-loft:** BUY
**Case-profil:** NORMAL | **Grundlag:** pengestrømmen til DCF 139,681.31 og kerne-EBIT 239,090.00 er positive, risikoscoren 5.50 er under 11, og egenkapitalen er positiv
**Motorens beslutning:** HOLD | **Endelig beslutning:** HOLD

| Nøgletal | Værdi |
|---|---:|
| Rf (USD) / Ke / WACC | 5.00 % / 11.97 % / 11.97 % (bruttovægtet 11.86 %, gulvet ved Ke pga. nettokasse) |
| Skat: t_eff (NOPAT) / t_shield (WACC) | 16.46 % / 21.00 % |
| TTM-grundlag / SBC-behandling | computed_partial / cashflow |
| TTM omsætning / Core EBIT / NOPAT | 361,808.00 / 239,090.00 / 199,744.43 |
| TTM CFO / Capex / FCF (rapporteret) | 158,863.00 / 10,140.00 / 148,723.00 |
| FCFF / FCFF efter SBC | 147,356.31 / 139,681.31 |
| Capex-intensitet | 2.80 % |
| Driftsbuffer / overskudskasse / nettogæld | 7,236.16 / 142,261.96 / -104,113.96 |
| Markedsværdi (diluted) / EV | 2,994,101.36 / 2,889,987.40 |
| EPS TTM / P/E (rapporteret) | 9.32 / 13.23x |
| EPS TTM / P/E (kerne: Core EBIT − nettorente, beskattet) | 8.29 / 14.86x |
| P/E-illusion (rapporteret mod kerne, positiv = driften er dyrere) | 12.31 % |
| Grundlag for scenariernes vækst | kerne-EPS |
| Investeret kapital / ROIC / Tangible ROIC | 162,552.04 / 122.88 % / 146.76 % |
| Moat spread (ROIC − WACC) | 110.91 % |
| Goodwill+immaterielle/EK | 11.4 % |
| FCFF-yield på EV (før / efter SBC) | 5.10 % / 4.83 % |
| Owner Earnings (CFO − vedligeholdelses-capex [skøn] − SBC) | 148,345.00 (yield på børsværdi 4.95 %; mod rapporteret FCF efter SBC 141,048.00) |
| Krævet vækst i 5 år (terminal låst) | 16.64 % / renset for vækst-capex 19.60 % |
| Reverse DCF g (FCFF / efter SBC) vs Rf | 6.53 % / 6.80 % vs 5.00 % |
| Reverse DCF g renset for vækst-capex | 6.55 % (vækst-capex 7,297.00) |
| Diskonteringsfaktor (1+Ke)^t, ved årets udgang | 1.2537 (t = 2) |

| Scenarie | Sandsynlighed | EPS | EPS-vækst p.a. | Indtjeningsvækst p.a. | Exit-multipel | Fremtidig kurs | PV i dag | Vægtet PV |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Bull | 25 % | 9.07 | 4.56 % | 4.56 % | 36.4x | 329.94 | 263.19 | 65.80 |
| Base | 50 % | 9.07 | 4.56 % | 4.56 % | 28.0x | 253.82 | 202.47 | 101.23 |
| Bear | 25 % | 9.07 | 4.56 % | 4.56 % | 11.0x | 99.44 | 79.32 | 19.83 |
| **Fair PV (Scenarier)** | 100 % | | | | | | | **186.86** |

Referencepunkt: med *flad* nettoindtjening og samme Bear-multipel ville Bear-PV være **72.55** mod 79.32 i modellen.

**Margin of Safety** = (bindende værdi 92.31 − kurs) / bindende værdi 92.31 = **-33.54 %** (bindende værdi: 92.31) (Base-case: 39.11 %) | Risk/Reward 1.80
**Sikkerhedsmargin på begge metoder** — uenigheden mellem dem er 67.73 % af den neutrale nævner (V1+V2)/2, altså over 25 %: DCF-metoden 92.31 ⇒ MoS -33.54 % | scenarieværdien 186.86 ⇒ MoS 34.03 %. Den bindende værdi er 92.31 (MoS -33.54 %); købsdommen læser den centrale og den forsigtige værdi, salgsprøven den centrale og den optimistiske; begge tal står her, fordi et metodevalg ikke må skjule, hvor langt den anden metode ligger derfra.
**Tre værdier:** forsigtig 92,31 (MoS -33,54 %) | central 139,59 (MoS 11,68 %) | optimistisk 186,86. Metodestatus: DCF VALID (FCF/NOPAT 0.699 i startaaret) | scenarieværdi VALID. Primær metode: dcf 92.31.

**Værdiansættelsesmetoder & DCF-antagelser:**
| Metode | Værdi pr. aktie | Status / Rolle | Centrale antagelser |
|---|---:|---|---|
| 3-fase DCF | 92.31 | Primær metode (VALID, den primaere metodes tal er 92.31) | Start-FCFF efter SBC 139,681.31, NOPAT 199,744.43 · Fase 1: 4.00% (10 år) · Fase 2: 3.25% (5 år) · terminal_g 2.50%, TV-andel 26% |
| Vedligeholdelses-DCF | 77.59 | Beregnet, ikke valgt: capex-intensiteten kan ikke måles (der er ingen regnskabshistorik_NVDA.json, og mappen har 0 kandidater (ingen)) | Vækst-capex 7,297.00 · terminal_g 2.50%, TV-andel 31% |
| Scenariemodel | 186.86 | VALID (scenarieværdien er krydstjek) | Horisont 2 år, Ke 11.97% · Base EPS 9.07 (4.56% p.a.) × 28.0x (25/50/25) |

**Samme forhold set fra kursen:** kursen skal falde **25.12 %** for at naa den bindende værdi 92.31 (kurs/værdi 1.34×). Marginen ovenfor divideres med værdien og har ingen bund nedad; dette tal divideres med kursen og kan aldrig komme under −100 %.
**3-fase DCF (FCFF efter SBC, diskonteret med WACC):** 92.31 pr. aktie, terminalværdi 26 % af værdien.

**Sensitivitet — pengestrøm: faktisk capex:**
| WACC \ g | −1 %-pt | basis | +1 %-pt |
|---|---:|---:|---:|
| 10.97 % | 101.85 | 102.13 | 102.40 |
| 11.97 % | 92.10 | 92.31 | 92.53 |
| 12.97 % | 83.96 | 84.13 | 84.31 |

**Rentefølsomhed — fair value ved Rf ±1 %-pt (Ke og WACC regnet om gennem de samme vægte):**
| Rf | Ke | WACC | Fair value |
|---|---:|---:|---:|
| 4.00 % | 10.97 % | 10.97 % | 102.13 |
| 5.00 % | 11.97 % | 11.97 % | 92.31 |
| 6.00 % | 12.97 % | 12.97 % | 84.13 |
**Risikoprofil:** regnskab 1.5 + balance 1.5 + struktur 2.5 = basis 5.5 / 15,0 ⇒ **samlet belastning 5.5** (loft 11,0)

**Aktive domsflyttende / loft-sættende regler:** [Sikkerhedsmargin]

**Kontrolpunkter** (❌ = HARD STOP, ⚠️ = skal adresseres i teksten, [Politik] = institutionel regel, ikke matematik):
- ⚠️ [Politik] [WACC] Nettokasse (-104,114.0): driften er ikke gældsfinansieret, så WACC sættes = Ke (11.97%) i stedet for den bruttovægtede 11.86%. Bruttovægtene ville regne kapitalomkostningen på en større kapitalbase end den EV, pengestrømmen diskonteres mod.
- ⚠️ [Anlægstilgang] Brutto-anlægstilgang 13034.0 > kontant-capex 10140.0 (+25 %): forklar som leasing/leverandørfinansieret anlæg.
- ⚠️ [EPS-grundlag] Angivet spot-multipel 17.92x ligger +20.6% uden for båndet 13.23x-14.86x, som modellens egne indtjeningsgrundlag spænder ud (kerne-EPS 14.86x, TTM-nettoresultat 13.23x; nærmeste kant er kerne-EPS med EPS 8.29 og 24,287.0 aktier). Multiplen er Base-casens udgangspunkt, så et grundlag uden for båndet flytter Fair PV. Multiplen ligger OVER båndet, så Base-casen hviler på en højere multipel, end nogen af modellens egne indtjeningsgrundlag bærer. Oplyst grundlag: 'Spot multiple 30.84x matcher normaliseret kerne-EPS på $6,88.'.
- ⚠️ [Bear-realisme] Bear-EPS 9.07 mod TTM kerne-EPS 8.29 er +4.56% p.a. over 2 år - og +4.56% p.a. i selve nettoindtjeningen, når det antagne fald i aktieantallet (0.00% p.a.) er trukket ud. Et scenarie med voksende overskud er ikke et stress-scenarie. Med fladt nettoresultat og samme exit-multipel ville Bear-PV være 72.55 mod 79.32. Intet rating-loft: Bear-væksten +4.56% p.a. er højst 15.00 %.
- ⚠️ [Bull-ekspansion] Bull-multipel 36.39x er > 25 % over spot 17.92x.
- ⚠️ [Driftsmargin] TTM EBIT-margin 66.1% er over 60 %. Det findes, men er sjældent - bekræft mod regnskabets egen resultatopgørelse.
- ⚠️ [Politik] [DCF-sti] Vedligeholdelses-DCF'en giver 77.59 pr. aktie mod den almindelige DCF's 92.31 - altsaa en LAVERE vaerdi. En sti, der fratrakker MINDRE investering, maa ikke give en lavere vaerdi; her baerer stiens reinvesteringsafgift (dNOPAT/RONIC) tallet og ikke capex. Stien vaelges ikke, fordi capex-intensiteten kan ikke måles (der er ingen regnskabshistorik_NVDA.json, og mappen har 0 kandidater (ingen)); at den er lavere, er ikke grunden.
- ⚠️ [GAAP-to-Core] Other income 29694.0 > 5 % af EBIT: brug kerne-EPS, ikke GAAP-EPS. Motorens kerne-EPS er 8.29 mod rapporteret 9.32.
- ℹ️ TTM: kerneposterne er rullende, men interest_paid, interest_income, capitalized_software er taget direkte fra helåret (ingen YTD-tal).
- ℹ️ [Noterede aktieinvesteringer] 44,219.0 tælles som overskudskasse: posten er noteret (niveau 1) og afkastet er fjernet fra kerne-EPS.
- ℹ️ [Unoterede værdipapirer] 65,528.0 medregnes netto efter latent skat (21.0%) som 51,767.1 i overskudskassen.
- ℹ️ [Politik] [Beta] Bottom-up: Damodarans ugearede branche-beta for 'Semiconductor' = 1.500 (kolonnen "Unlevered beta corrected for cash" i engine/data/beta.json), regearet med markedsværdi-D/E = 0.000 (nettogæld 0.0 / markedsværdi 2,994,101.4): branchebeta = 1.500. Vasicek-vaegtet 2/3 branche (1.500) + 1/3 regression (1.400) = 1.467.
- ℹ️ [Politik] [ERP] Husets standard for markedet: 4.75% (macro_benchmarks.md §2, Damodaran årsdata, 2026-01). Modellen bruger samme tal.
- ℹ️ [Multipel-benchmark] Scenariernes exit-multipler er sat mekanisk fra 3-anker-medianen; benchmarks står i metrics.multipel_benchmark.
- ℹ️ [DCF-fase1] Fase 1 sat til 10 år efter bred konkurrencefordel (moat_spread +110.91% ≥ 10%), mod modellens egne 5 år.
- ℹ️ [Arbejdskapital] DSO 82 dage, DIO 160 dage, DPO 85 dage, CCC 157 dage.
- ℹ️ [Dual-valuation] Multipel-PV (scenarieværdi) 186.86 mod motorens gældende DCF 92.31: uenigheden er 67.7% af den neutrale nævner (V1+V2)/2 = 139.59, altsaa over 25%. der er ingen 'dual_bro' i modellen. Rekalibrér, eller giv en 'dual_bro' hvis poster rammer forskellen. Moat-spændet (ROIC−WACC) er +110.91%; det er kontekst og indgaar ikke i afgørelsen.
- ℹ️ [4c] Multipelmodning aktiv paa lavvaekst (< basisrate-median): anker daempet mod fundamental P/E.
