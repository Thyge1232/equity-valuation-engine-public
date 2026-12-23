# Makro-benchmarks: risikofri rente, ERP og vækst

## 1. Fastlåst risikofri rente (Rf) pr. regnskabsvaluta

Rf er låst af brugeren og ligger som `BENCHMARK_RF_METADATA` i `engine/data/makro.json` og indlæses i `engine/config.py`. Den må
ikke sænkes i en analyse for at få en højere nutidsværdi - hvis markedet har flyttet sig, opdaterer brugeren
tabellen ét sted, og alle analyser følger med. Brug `rf_override` i modelfilen kun med eksplicit begrundelse
i Trin 1; scriptet advarer automatisk.

| Valuta | Benchmark | Fastlåst Rf | Fastsat |
| :--- | :--- | ---: | :--- |
| USD | 10Y US Treasury | **5,00 %** | september 2026 |
| EUR | 10Y German Bund | **2,50 %** | september 2026 |
| DKK | 10-årig dansk statsobligation | **2,65 %** | september 2026 |
| GBP | 10Y Gilt | 4,50 % | september 2026 (vejledende) |
| SEK | 10-årig svensk statsobligation | 2,50 % | september 2026 (vejledende) |
| CHF | 10Y Eidgenosse | 1,00 % | september 2026 (vejledende) |
| JPY | 10Y JGB | 1,25 % | september 2026 (vejledende) |

**Markedsmåling 24. september 2026 (FRED):** US 10Y **4,96 %** (22-09-2026, `DGS10`;
4,94-5,01 % 17.-22. september). Tysk 10Y **3,18 %** (august 2026, månedsgennemsnit, `IRLTLT01DEM156N`). Dansk 10Y
**3,01 %** (august 2026, `IRLTLT01DKM156N`). USD-tallet svarer til den låste værdi. EUR og DKK ligger 0,68 og 0,36
procentpoint **under** markedet, så de gør værdierne højere, ikke lavere. De låste værdier er ikke ændret.

Rf skal matche **regnskabsvalutaen**, ikke børsens land: et dansk selskab med USD-regnskab bruger USD-renten.
At bruge US-renten på et EUR- eller DKK-selskab blander to inflations- og valutaregimer og er en metodefejl.

## 2. Equity Risk Premium (ERP)

ERP er husets regel: **én ERP pr. marked**, i samme mønster som Rf er låst pr. valuta (§1).
Tabellen ligger som `ERP_BAND_METADATA` (intervallerne) og `ERP_HUS_STANDARD` (det ene tal)
i `engine/config.py`, dateret, og en test kræver, at koden og tabellen nedenfor bliver ved med at
være enige.

Markedet **afledes af regnskabsvalutaen**, ikke af børsens land: USD → USA; EUR/DKK/SEK/CHF/GBP →
udviklet Europa; alle andre valutaer - herunder NTD/TWD, men også enhver valuta uden fastlåst
"udviklet" status - → emerging markets, konservativt, indtil modellen selv angiver markedet
eksplicit i det valgfrie felt `erp_market` ("USA", "EUROPA" eller "EM").

| Marked | ERP-interval | Standard | Fastsat |
| :--- | ---: | ---: | :--- |
| USA | 4,50-5,00 % | 4,75 % | september 2026 |
| Udviklede europæiske markeder (DAX, C25, OMX) | 5,00-5,50 % | 5,25 % | september 2026 |
| Emerging markets (inkl. Taiwan/TSMC) | 5,50-6,50 % inkl. landerisikotillæg | 6,00 % | september 2026 |

**Standardkolonnen er husets tal, og det er det tal, motoren regner med.** Modellens eget `erp`
bruges **kun**, hvis modellen begrunder afvigelsen i `erp_begrundelse` med **både en kilde og en
dato** (fx "Damodaran ctryprem.html januar 2026: USAs langsigtede ERP målt på 10-års historik").
Mangler en af de to, regner motoren på husets tal, og afvigelsen meldes højt i porten
(`[ERP] Modellens ERP 5,00 % afviger fra husets standard 4,75 % for USA ...`). Feltet er nyt og
følger samme mønster som `beta_begrundelse` (B23 punkt 1): herkomsten står for sig selv, og
argumentet står i begrundelsen - et kildefelt alene (`beta_source`-mønsteret) er ikke et argument
og derfor ikke nok. `erp_kilde` og `erp_dato` er valgfrie herkomstfelter, der skrives med i
noten, når de findes.

**Hvorfor ét tal og ikke et interval.** Målinger viste, at 0,25 procentpoint ERP ikke er kosmetik:
det flytter fair værdi med 0,35-5,07 %, fordi betaen former virkningen. Lå intervallet alene fast,
kunne to modeller i samme marked og samme år regne med 5,00 % og 5,25 % uden at nogen kunne se
hvorfor. Intervallet står stadig som den brede, markedsspecifikke advarsel `[ERP-marked]` - den
måler nu **det anvendte** tal, altså det Ke faktisk blev regnet på.

**Opdateringen sker årligt i januar:** tallene læses én gang om året fra Damodarans nye tabeller
(`ctryprem.html`, `Betas.html`), ikke kvartalsvis - de er **årsdata**, og en kvartalsvis genkørsel
ville flytte alle domme på grund af et tal, der ikke har ændret sig. Motoren stempler `metrics.erp` med `kilde` og `dato`
(`ERP_HUS_KILDE`, `ERP_HUS_DATO`), så en gammel dom kan genskabes med det tal **og** den tabel,
den blev regnet på. Opdateringen er en bevidst handling: ret tallene og datoen i
`ERP_HUS_STANDARD`/`ERP_BAND_METADATA` **og** i tabellen her, og kør testene - de fejler,
indtil kode og dokument er enige.

Det generelle 3-7 %-bånd, motoren altid har tjekket, står stadig som et bredere sikkerhedsnet mod
grove indtastningsfejl; markedslåsen og husreglen er skarpere kontroller oveni, ikke erstatninger.

Ke = Rf + β · ERP. Beta fra en navngiven kilde (Saxo, Bloomberg, Yahoo) med dato; for banker justeres typisk op.
Kilden skrives i modelfeltet `beta_source`; uden den stopper motoren ved enhver rating. Beta er ikke en detalje:
ved ERP 5,00 % flytter hvert 0,10 i beta Ke med 0,50 %-point, og over en 2-årig horisont ændrer det hver eneste
nutidsværdi med ca. 0,9 %. Et sektorskøn er en antagelse og skal skrives som en antagelse, ikke som en måling.

## 3. Vækst: g ≤ Rf (institutionel politik)

Matematisk kræver Gordon-modellen kun g < WACC. Kravet g ≤ Rf er en *politik*, ikke en nødvendighed:
et selskab kan ikke i evighed vokse hurtigere end den økonomi, det lever i, og Rf er en rimelig proxy for nominel
langsigtet vækst. Konservativ buy-side-standard er 1,5-2,5 %. I Spor I sætter motoren ikke længere et loft ved
g > Rf: en terminalvækst over Rf erstattes af ankeret (`anvend_skoen_anker`) og spærrer et BUY/SELL
(`motorens_koebsbeslutning`). Terminalvækst ≥ WACC er derimod matematisk ugyldig og stopper beregningen.

## 4. No-re-rating (udgået politik)

Reglen er fjernet 21-10-2026: motoren måler ikke længere Base-multiplen mod spot-multiplen, og der
er intet loft og intet HARD STOP. Følgende er en rettesnor for analytikeren: Base Case bør ikke antage højere
multipel end i dag; ekspansion hører til i Bull Case. Regn afkastet ved uændret
multipel: kan selskabet ikke levere hurdle rate (10-12 % p.a.) på indtjening, FCF og udlodning alene, er tesen for
skrøbelig. Base-multiplen skal desuden ligge inden for peer-median +15 %, og en kontraktion på over 20 % mod
nuværende multipel kræver en konkret regnskabsmæssig begrundelse.

*Målt 29-09-2026 mod koden, opdateret 21-10-2026:* peer-median +15 % er en `[Peer-korridor]`-advarsel, og
Base-multiplen måles nu mod benchmarkbåndet alene. Kravet om en begrundelse ved
en kontraktion over 20 % mod nuværende multipel har ingen kontrol i koden (0 træf); den nærmeste er `[Multipel]` (25 % under
båndets laveste). Hurdle-raten 10-12 % er ligeledes ikke kodet.

## 5. Diskontering ved årets udgang (institutionel politik)

Alle nutidsværdier - scenarielinjen, den flerfasede DCF og terminalværdien - diskonteres med `(1+Ke)^t`, dvs.
som om hele periodens pengestrøm falder på årets **sidste** dag, ikke løbende hen over året eller midt i året.
Det er det **forsigtige** valg, ikke en tilnærmelse uden retning: målt på alle 28 modeller (22. september 2026)
ville midt-i-året-konventionen `(1+Ke)^(t-0,5)` løfte fair value med præcis `√(1+Ke) − 1` - fra +3,06 % (NOVO_B,
Ke 6,21 %) til +5,96 % (NFLX, Ke 12,27 %), median omkring +5 %, uafhængigt af horisonten. 0 af 27 domme flytter
sig, men **ét ratingloft gør**: Deckers går fra HOLD til BUY, fordi sikkerhedsmarginen går fra −12,5 % til −8,3 %.
En konvention, der ikke stod skrevet noget sted, afgjorde altså, om Deckers måtte købes - det er grunden til, at
valget står her nu og ikke kun som en kommentar i koden. Samme konvention bruges i alle tre dele af motoren;
skiftes den, skal alle tre skiftes samtidig, ellers diskonteres to dele af samme model på hver sin måde.
