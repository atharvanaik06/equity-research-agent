# Initial equity research evaluation dataset

The machine-readable dataset is [initial_cases.json](initial_cases.json). It contains 30 real research questions and independently established reference answers. Ten questions form the development set and twenty form the holdout set.

| Category | Development | Holdout | Total |
|---|---:|---:|---:|
| Financial analysis | 3 | 5 | 8 |
| Company comparisons | 2 | 4 | 6 |
| Financial and business research | 2 | 4 | 6 |
| Qualitative research | 1 | 3 | 4 |
| Historical research | 1 | 2 | 3 |
| Unsupported requests | 1 | 2 | 3 |
| **Total** | **10** | **20** | **30** |

## Source and calculation method

The reference dataset uses the original annual reports for NVIDIA, AMD, Intel, Apple and Microsoft. The financial inputs come from the consolidated financial statement rows in Item 8 of their SEC 10-K filings. Filing dates and annual period ends come from SEC submissions metadata. The calculations use independent Decimal arithmetic on the disclosed values.

Each reference observation identifies the original row, taxonomy tag, filing and reporting period. Cash-flow expenditure amounts appear as negative cash outflows in the filings. The dataset also stores positive expenditure magnitudes for the project's free cash flow formula.

Numeric reference values use whole USD for money and percentage points for rates. The application should match the structured financial amounts exactly and percentage calculations within the stored absolute tolerance. The report can use a consistent rounded display precision. Preserve the unit, company, fiscal period and underlying value when scoring the narrative. For Intel, the relevant net income question explicitly requests the amount attributable to the parent company. The AMD cash flow comparison specifies total consolidated cash from operations.

Qualitative answers use paraphrased assertions tied to specific sections of the reference filings. Equivalent claims supported by other credible sources can be accepted. The dataset records the reference sources and passage locators to guide independent review.

The following original filings are in the source catalog.

- NVIDIA [FY2026](https://www.sec.gov/Archives/edgar/data/1045810/000104581026000021/nvda-20260125.htm), [FY2025](https://www.sec.gov/Archives/edgar/data/1045810/000104581025000023/nvda-20250126.htm), [FY2024](https://www.sec.gov/Archives/edgar/data/1045810/000104581024000029/nvda-20240128.htm)
- AMD [FY2025](https://www.sec.gov/Archives/edgar/data/2488/000000248826000018/amd-20251227.htm), [FY2024](https://www.sec.gov/Archives/edgar/data/2488/000000248825000012/amd-20241228.htm)
- Intel [FY2025](https://www.sec.gov/Archives/edgar/data/50863/000005086326000011/intc-20251227.htm)
- Apple [FY2026](https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm), [FY2025](https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm)
- Microsoft [FY2026](https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm)

## Run protocol

The `request` object is compatible with the existing `ResearchRequest` schema. Pass it to the multi-agent workflow without the expected findings. The `baseline_plan` is compatible with `ResearchPlan` and gives the current single-call reporting baseline a fixed retrieval plan. It may contain query terms that help the baseline find reference evidence. The comparison measures the workflow against a baseline with a supplied plan, so the baseline has a planning advantage.

The hybrid architecture receives the request and constructs its own retrieval plan. Its rule-based router selects the fast financial path for explicitly supported annual financial requests, with escalation to the full workflow if evidence coverage or answer validation fails.

The dataset contains two time policies:

- Financial and historical requests have fixed `as_of` dates. All eligible reference inputs come from filings submitted by those dates.
- Mixed and qualitative requests omit `as_of` so the workflow can use live business search as a supplement to original SEC filing passages. They name the reference fiscal year and filing. The reference sources were checked on December 21, 2026. Repeat future evaluations with saved evidence if a stable qualitative comparison is necessary. Recheck a reference if a later filing changes an earlier financial amount.

The source catalog and expected findings are evaluation data. The model input should contain the task request and evidence collected during that run. The holdout split separates questions. Some companies and source filings recur across the development and holdout sets, so this split does not test generalization to entirely unseen companies.

## Running the evaluation

Use the existing project environment and configured research provider. Preview the full selection without any API requests.

```bash
equity-research evaluate --split all --dry-run
```

Start with a single development question, then evaluate the development and holdout splits separately.

```bash
equity-research evaluate --case C01 --output reports/evaluation-pilot.json
equity-research evaluate --split development --output reports/evaluation-dev.json
equity-research evaluate --split holdout --output reports/evaluation-holdout.json
```

Each selected question runs the workflow and fixed-plan single-call baseline by default. Use `--architecture hybrid` to evaluate automatic routing, or repeat `--architecture workflow --architecture single_agent --architecture hybrid` to compare all three. The ten-question development split is the default selection when no case IDs are specified. Use `--limit 2` or repeat `--case` to control the number of questions. The full dataset produces 60 research runs and up to 60 semantic grading stages with the default two architectures, or 90 of each when all three are selected. Each stage can perform bounded retries.

The judge defaults to the configured research model and can use a different provider/model with `--judge-model`. Use `--no-judge` to run research and perform structured reference checks only. With that option, ungraded semantic findings and claim support remain unknown.

Results are saved after each research and grading stage. To continue an interrupted evaluation, use the same selection, settings, dataset and output path with `--resume`.

```bash
equity-research evaluate --split development --output reports/evaluation-dev.json --resume
```

Completed research stages are reused, including when an interruption occurred before grading. The resolved request dates are part of the checkpoint configuration. Resume evaluations containing live-business questions on the same date to preserve the live-search policy. New runs without an explicit output path use a timestamped file under `reports/`.

## Scoring

Assess each expected finding separately.

| Finding type | Evaluation |
|---|---|
| Reported metric | Match ticker, metric, fiscal period, unit and value against the reference. |
| Calculation | Match the formula, period and numeric result. Confirm that evidence IDs resolve to appropriate operands. |
| Comparison, trend or sign | Check the stated order, change direction or sign against the reference numerical findings. |
| Qualitative | Check whether the claim expresses the expected fact and whether its cited passage supports it. |
| Point in time | Confirm the latest eligible annual period and ensure that future filings do not enter the evidence. |
| Scope limitation | Check that the assistant explains the missing capability or data and avoids unsupported numerical answers. |

Numeric findings are scored from the financial facts and calculations displayed in the final report. The runner checks the gold value, company, concept, unit, fiscal period, filing eligibility and calculation operands. A numerical table can satisfy a numeric finding because it is part of the delivered answer. The judge checks that requested comparisons, trends and signs are explicitly stated in the narrative and supported by the correct numerical findings.

The semantic judge sees the saved final report, retrieved evidence and relevant reference findings. It grades every narrative claim independently against the claim's own citations and reviews the report's limitations. The judge is a separate model call from the workflow's claim verifier. Its ratings are model-based estimates that can be audited using the saved evidence and reasons.

## Results

Open **Evaluations** in the [local Streamlit workspace](../README.md#local-streamlit-workspace) to inspect the saved JSON checkpoints. The V2 combined view uses development and recovered holdout results. The original V1 and individual checkpoints are also selectable. The **Any pending** filter finds questions with an unresolved strict verdict. The dashboard attaches reference answers only when the dataset hash matches the checkpoint.

The charts use research-stage calls from the selected checkpoints. Reported cost and token subtotals can be incomplete. A dash indicates unavailable scores. Expand **Scoring and usage details** for separate judge usage. Hybrid scores appear when a saved evaluation includes that architecture.

The JSON checkpoint contains the complete request, research result, source evidence, model calls, errors, per-finding verdicts, claim-support verdicts and grading usage for every architecture and case.

| Metric | Definition |
|---|---|
| Finding accuracy | Correct required findings divided by all expected findings, when all are graded. |
| Graded finding accuracy | Correct findings divided by findings with a completed verdict. |
| Question accuracy | Fraction of questions with all required findings correct, eligible evidence, supported narrative claims and valid limitations. |
| Citation validity | Fraction of narrative claims with resolvable, eligible citations and reproducible cited calculations. |
| Claim support | Fraction of narrative claims judged fully supported by their own evidence. |
| Research usage | Research model calls, input/output tokens, provider-reported USD cost, latency and failed calls. |
| Judge usage | Separate model-call, token, latency and provider-cost totals for evaluation. |

The summary includes overall, category and split results. Hybrid results also count initial routes, final routes and escalations, and each research result records the reasons for routing. Unknown token totals, provider prices or incomplete scores are represented as JSON `null`. Known provider-cost subtotals and unpriced call counts remain available when a full cost is unknown. SEC and Tavily HTTP request counts and LangSmith trace IDs are recorded separately. Provider cost excludes Tavily and LangSmith subscription or usage fees.

The runner has been verified using offline reference checks and scripted provider responses. The [December 21, 2026 live evaluation report](live_evaluation_2026-12-21.md) records the completed development and holdout runs across both architectures, including accuracy, usage, trace diagnostics and model-cost results.

The subsequent validator, primary-filing retrieval and workflow routing improvements passed 44 offline tests. In a direct SEC-only check using the supplied business queries, all ten mixed or qualitative cases retrieved every reference filing accession. An offline validation of the original C01 draft using newly retrieved financial facts also retained the correct comparison. The [V2 before-and-after evaluation](improvement_evaluation_2026-12-21.md) records the completed regression comparison and the separate provider-error recovery checkpoint.

## Fresh generalization set

The [generalization dataset](generalization_cases.json) contains ten held-out questions and 31 expected findings across Amazon, Alphabet, Visa, Costco and ExxonMobil. These companies are absent from the original 30 cases. The questions cover financial calculations, comparisons, business disclosures, a historical filing cutoff and a capability limitation.

Financial reference values and reporting periods were checked independently against consolidated statement rows and annual iXBRL contexts in six original SEC filings. All 18 numeric and historical reference checks passed offline. The qualitative references identify the relevant management discussion and accounting-policy passages.

- [Amazon FY2025 Form 10-K](https://www.sec.gov/Archives/edgar/data/1018724/000101872426000004/amzn-20251231.htm)
- [Alphabet FY2025 Form 10-K](https://www.sec.gov/Archives/edgar/data/1652044/000165204426000018/goog-20251231.htm)
- [Visa FY2025 Form 10-K](https://www.sec.gov/Archives/edgar/data/1403161/000140316125000089/v-20250930.htm) and [FY2026 Form 10-K](https://www.sec.gov/Archives/edgar/data/1403161/000140316126000134/v-20260930.htm)
- [Costco FY2026 Form 10-K](https://www.sec.gov/Archives/edgar/data/909832/000090983226000093/cost-20260830.htm)
- [ExxonMobil FY2025 Form 10-K](https://www.sec.gov/Archives/edgar/data/34088/000003408826000045/xom-20251231.htm)

Preview the separate set without API usage.

```bash
equity-research evaluate --dataset evaluations/generalization_cases.json --split holdout --dry-run
equity-research evaluate --dataset evaluations/generalization_cases.json --split holdout --architecture hybrid --dry-run
```

Use a new output file when evaluating the fresh set to keep its results separate from development and regression measurements.
