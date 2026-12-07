# Brazil Resources Intelligence portfolio video: narration script

Video: `brazil-resources-intelligence-portfolio.mp4` (1920x1080, 30 fps, H.264 High + AAC,
`+faststart`; duration in `brazil-resources-intelligence-portfolio.render.json`). Narration:
ElevenLabs voice "Stephany's clone" (`eleven_multilingual_v2`, speed 1.12), one continuous take
per scene; subtitles placed with the take's character timestamps. Subtitles:
`brazil-resources-intelligence-portfolio.en.srt` and `.en.vtt` (also burned in). Thumbnail:
`brazil-resources-intelligence-portfolio-thumbnail.png`. Source of truth for the spoken text:
`source/narration.json` (one scene = one take, one cue = one subtitle). Render instructions:
`source/README.md`.

Angle: data storytelling. A business question (where the value of Brazil's extractive sectors
comes from, and how concentrated it is), the public data and the method, then the published
Tableau Public dashboards, read one indicator at a time.

**Data.** Everything is public open data. Mining: ANM (Agência Nacional de Mineração), AMB
beneficiated sales by state and substance 2010-2025 and CFEM royalties 2004-2026 (2.43 M rows).
Oil and gas: ANP (Agência Nacional do Petróleo, Gás Natural e Biocombustíveis), monthly
production by state and location 1997-2026 (Sep 2026 is the last month; 2026 is provisional).
Snapshot 2026-11-18. Values are nominal R$ (no inflation adjustment). CFEM is a royalty, not
revenue; companies are legal entities (CNPJ root), not economic groups. Nothing is synthetic.
Every screen carries a "Public data · ANM / ANP" chip, and the end card states that the findings
describe the data and do not establish causes.

**Dashboard images.** The four dashboard pages on screen are the server-rendered static images of
the published Tableau Public views (workbooks `Brazilian_Mining_Performance` and
`Brazilian_Oil_Gas_Production`, profile `stephany.alves`), requested in en-US so numbers use US
separators. The renderer draws the filter boxes as bare text, so that one row of the header is
painted over in the header colour; nothing else in the images is changed.

## Script

| # | Scene | Narration | On screen |
|---|---|---|---|
| 01 | Question | Brazil publishes open data on mining, oil and gas. | Mineral sales by year 2010-2025 (bars) and national oil output 2000-2026 (line), drawn from the Tableau extracts, appear as each sector is named |
| 02 | Question | Where does the value come from, and how concentrated is it? | "Where does the value come from, and how concentrated is it?" |
| 03 | Data & method | Public records only: ANM mineral sales and royalties, and ANP monthly production. | Source rows tagged Public (AMB, CFEM 2.43 M rows, ANP) and Nominal; card: public open data with coverage years and SHA-256 manifests |
| 04 | Data & method | SQL, Python and automated tests feed two Tableau Public dashboards. | Cards: DuckDB staging and marts (HHI, CR4, Pareto), pandas pipeline; 117 + 90 tests pass, 4 + 5 Tableau pages |
| 05 | Mining | Mineral sales rose from sixty-one to two hundred eighty-two billion reais between 2010 and 2025, in nominal terms. | Executive Overview page; 2010 and 2025 bars and the R$ 281.7 bn card highlighted. Left: R$ 281.7 bn, from R$ 61.4 bn (peak R$ 322.2 bn in 2021), "Value 4.6x in fifteen years, in nominal reais" |
| 06 | Mining | Iron ore's share fell to fifty-seven percent. | Share-of-value card (56.7%) and the iron ore bar highlighted; down from 75.8% in 2021 |
| 07 | Concentration | Royalties show who pays, and where. | Market Structure page |
| 08 | Concentration | Vale pays seventy-one percent of iron ore royalties, and two municipalities in Pará collect thirty percent of the total. | Company Pareto (VALE S.A. 70.6%, iron ore HHI 5,104), then municipal concentration (Canaã dos Carajás 15.8% and Parauapebas 13.9%, together 29.7% of 2,851 municipalities); "CFEM is a royalty, not revenue." |
| 09 | Data quality | Duplicate records in February 2024 would have pushed that year's royalty growth from eight to thirteen percent. | Monthly CFEM 2023-2024 drawn from the extract, with the R$ 296.3 M of duplicates stacked on February 2024; +12.8% with them |
| 10 | Data quality | The pipeline removes them. | Duplicates hatched "removed by rule T13"; corrected growth +8.4% |
| 11 | Oil & gas | Oil output hit a provisional record in September 2026, about four point seven million barrels a day. | Production Overview page; 4,710,975 bbl/d card and the end of the daily-average line highlighted. Left: 4.71 M bbl/d (748,985 m³/d; 1 m³ = 6.28981 bbl) |
| 12 | Oil & gas | More than half of the gas is now reinjected, up from nineteen percent in 2010. | Natural Gas Utilization page; note "Reinjection took 54.4 % of gas in 2025 (19.1 % in 2010)" highlighted. Left: 54.4% (2025), from 19.1% (2010) |
| 13 | Close | Brazil Resources Intelligence. Signal and Structure. | End card with the SA monogram |
| 14 | Close | Every number comes from an executed query or test. | Repository link, Tableau Public profile and the data statement |

160 words.

## Evidence for each figure

`check_narration` in `source/build_video.py` recomputes these values from the committed files and
stops the build if a spoken or on-screen figure no longer matches (13 checks). `M` =
`mining-intelligence/tableau/data/`, `O` = `oil-gas-intelligence/tableau/data/`.

| Figure | Value in the data | Source |
|---|---|---|
| Two Tableau Public dashboards | two published workbooks linked | `README.md`; Tableau Public profile `stephany.alves` |
| 117 + 90 tests (on screen) | 117/117 and 90/90 passing | `README.md`, `*/tests/results/` |
| 2.43 M CFEM rows (on screen) | 2.43 M rows, 2004-2026 | `README.md` |
| Sixty-one billion reais in 2010 | R$ 61.40 bn | `M/amb_national_year.csv`; `mining-intelligence/docs/ANALYSIS_FINDINGS.md` F1 |
| Two hundred eighty-two billion in 2025 | R$ 281.69 bn (peak R$ 322.2 bn in 2021; 4.6x 2010) | same |
| Iron ore's share fell to fifty-seven percent | 56.68% in 2025; 75.80% in 2021 (series peak) | `M/amb_substance_year.csv`; F3 |
| Vale pays seventy-one percent of iron ore royalties | VALE S.A. CR1 70.61% of iron ore CFEM, 2025; HHI 5,104; 98 payers | `M/concentration.csv` (business, CNPJ root); F7 |
| Two municipalities in Pará collect thirty percent | Canaã dos Carajás 15.78% + Parauapebas 13.94% = 29.72% of 2025 CFEM; 2,851 municipalities | `M/cfem_municipality_year.csv`; F9 |
| Growth from eight to thirteen percent | 2024 CFEM +8.44% after rule T13; +12.76% with the R$ 296.3 M of duplicates added back | `M/cfem_monthly.csv`; `mining-intelligence/docs/DATA_QUALITY_REPORT.md` M-07; DQ1 |
| Provisional record in September 2026 | Sep 2026 is the highest national oil month, `is_provisional` true | `O/production_monthly.csv`; `oil-gas-intelligence/docs/ANALYSIS_FINDINGS.md` F1 |
| About four point seven million barrels a day | 748,985 m³/d = 4,710,975 bbl/d (labelled conversion 6.28981 bbl/m³) | same |
| More than half of the gas is now reinjected | 54.40% in 2025; 57.18% in 2026 to date | `O/gas_utilization_monthly.csv` (national); F6 |
| Up from nineteen percent in 2010 | 19.05% | same |
| Every number comes from an executed query or test | project principle | `README.md` ("Nothing invented: every number in the docs comes from an executed query or test") |

## What the video does not claim

- No real (inflation-adjusted) growth: values are nominal R$.
- No group-level ownership: Vale's 70.6% is the legal entity VALE S.A.; the docs note that
  group-level concentration can only be equal or higher.
- No causes: the data has no price, FX or operations log, so the video describes movements
  without explaining them.
- 2026 oil and gas figures are provisional ANP values.
