# Live equity research evaluation

**Completed**. 60/60 research stages and 60/60 grading stages saved.
Report updated 2026-12-21 21:17:07 UTC.

Both architectures used **openai/gpt-6-luna**. The semantic judge used **openai/gpt-6-luna**.
The evaluation uses dataset `equity_research_initial_v1` (SHA-256 `39b7dec0d4eecdef477d3627e28e368aa860309f4c775c87ce9079657c5f2003`).

The development set contains 10 questions and 24 expected findings. The held-out set contains 20 questions and 63 findings. Each architecture receives the same request. The single-call reporting baseline is supplied with the reference retrieval plan. Both use live SEC and Tavily tools and the same deterministic financial calculations. The semantic judge is a separate call after research. Financial facts and calculation inputs are checked locally against the sourced dataset.

Three judge responses failed index validation and were successfully retried with explicit index lists. The retries reused the saved research and are included in the grading costs. All 174 required-finding verdicts, the narrative claim verdicts and the limitation verdicts are complete. All 60 research runs recorded LangSmith trace IDs with zero tracing warnings. The research architecture and expected findings remained fixed across both splits.

## Executive results

| Metric | Multi-agent | Single-call |
| --- | --- | --- |
| Research stages completed | 30/30 | 30/30 |
| Grading stages completed | 30/30 | 30/30 |
| Required findings correct | 59/87 (67.8%) | 65/87 (74.7%) |
| Required findings graded | 87/87 | 87/87 |
| All required findings correct | 15/30 (50.0%) | 18/30 (60.0%) |
| Strict question passes | 4/30 (13.3%) | 7/30 (23.3%) |
| Questions with a strict verdict | 30/30 | 30/30 |
| Valid narrative citations | 34/34 (100.0%) | 23/23 (100.0%) |
| Supported narrative claims | 34/34 (100.0%) | 22/23 (95.7%) |
| Narrative claims graded | 34/34 | 23/23 |
| Research results with no narrative claims | 14 | 18 |
| Research errors | 0 | 0 |
| Judge errors | 0 | 0 |
| LangSmith trace IDs recorded | 30 | 30 |

Required-finding accuracy uses completed verdicts. Strict question success requires every expected finding, eligible financial evidence, supported retained narrative claims and valid limitations. Claim support uses retained narrative claims as its denominator. A result with no narrative claims has no claim-support percentage. Numeric tables can satisfy numerical findings even when a narrative has been removed.

### Main conclusions

- **Financial retrieval and calculations performed consistently.** Both architectures matched all 12 reported financial metrics, 33 calculated metrics and three historical-period checks.
- **The supplied-plan single-call baseline delivered higher answer coverage.** It scored 65 of 87 required findings against 59 for the multi-agent workflow, including a three-finding lead on the holdout set.
- **The multi-agent workflow incurred substantial additional model usage.** It consumed 5.44 times the research tokens and 4.53 times the research provider cost. Its average research latency was 24.41 seconds against 6.70 seconds for the baseline.
- **The multi-agent workflow handled unsupported requests more reliably.** It satisfied all three scope-limitation findings. The baseline satisfied one. Every retained multi-agent narrative claim received a supported verdict, while one baseline claim was judged unsupported. These claim-support rates apply to the surviving narrative claims after validation.
- **The primary engineering problem is loss of answer coverage.** Numerical validation removed claims in 24 multi-agent results and 21 baseline results. The trace replays below identify reproducible false-rejection paths.

## Research and grading usage

| Stage | Architecture | LLM calls | Input tokens | Output tokens | Total tokens | Provider cost (USD) | Failed calls | Mean latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Research | Multi-agent | 124 | 331,762 | 93,910 | 425,672 | $0.087824 | 0 | 24.41 s |
| Research | Single-call | 30 | 52,347 | 25,869 | 78,216 | $0.019379 | 0 | 6.70 s |
| Grading | Multi-agent | 32 | 134,721 | 41,304 | 176,025 | $0.037490 | 0 | 9.47 s |
| Grading | Single-call | 31 | 70,734 | 21,119 | 91,853 | $0.018992 | 0 | 5.16 s |

The total provider-reported spend for checkpointed research and grading is **$0.163684**. 0 model calls lack a provider cost. Tavily and LangSmith fees are outside this figure.

The multi-agent research consumed 5.44× the total model tokens of the baseline across the same number of completed research stages.

| Architecture | SEC HTTP requests | Tavily HTTP requests | Median research latency |
| --- | --- | --- | --- |
| Multi-agent | 106 | 50 | 24.44 s |
| Single-call | 85 | 12 | 6.11 s |

### Research calls by stage

| Model stage | Multi-agent calls | Multi-agent tokens | Single-call calls | Single-call tokens |
| --- | --- | --- | --- | --- |
| ClaimReview | 16 | 30,944 | 0 | 0 |
| ReportDraft | 29 | 145,866 | 30 | 78,216 |
| ResearchPlan | 30 | 27,469 | 0 | 0 |
| Review | 49 | 221,393 | 0 | 0 |

## Results by split and category

| Split | Questions | Multi-agent findings | Single-call findings | Multi-agent strict passes | Single-call strict passes |
| --- | --- | --- | --- | --- | --- |
| Development | 10 | 16/24 (66.7%) | 19/24 (79.2%) | 1/10 (10.0%) | 3/10 (30.0%) |
| Holdout | 20 | 43/63 (68.3%) | 46/63 (73.0%) | 3/20 (15.0%) | 4/20 (20.0%) |

| Category | Questions | Multi-agent findings | Single-call findings | Multi-agent strict passes | Single-call strict passes |
| --- | --- | --- | --- | --- | --- |
| comparison | 6 | 13/21 (61.9%) | 16/21 (76.2%) | 0/6 (0.0%) | 2/6 (33.3%) |
| financial | 8 | 18/19 (94.7%) | 18/19 (94.7%) | 2/8 (25.0%) | 0/8 (0.0%) |
| historical | 3 | 9/9 (100.0%) | 9/9 (100.0%) | 0/3 (0.0%) | 2/3 (66.7%) |
| mixed | 6 | 12/23 (52.2%) | 12/23 (52.2%) | 0/6 (0.0%) | 0/6 (0.0%) |
| qualitative | 4 | 4/12 (33.3%) | 9/12 (75.0%) | 0/4 (0.0%) | 2/4 (50.0%) |
| unsupported | 3 | 3/3 (100.0%) | 1/3 (33.3%) | 2/3 (66.7%) | 1/3 (33.3%) |

## Accuracy by finding type

| Finding type | Expected per architecture | Multi-agent | Single-call |
| --- | --- | --- | --- |
| Calculation | 33 | 33/33 (100.0%) | 33/33 (100.0%) |
| Comparison | 7 | 0/7 (0.0%) | 3/7 (42.9%) |
| Point In Time | 3 | 3/3 (100.0%) | 3/3 (100.0%) |
| Qualitative | 26 | 8/26 (30.8%) | 13/26 (50.0%) |
| Reported Metric | 12 | 12/12 (100.0%) | 12/12 (100.0%) |
| Scope Limitation | 3 | 3/3 (100.0%) | 1/3 (33.3%) |
| Sign | 2 | 0/2 (0.0%) | 0/2 (0.0%) |
| Trend | 1 | 0/1 (0.0%) | 0/1 (0.0%) |

Paired findings comparison across fully graded questions. Multi-agent leads on 2 questions, the baseline leads on 5, and 23 are tied.

## Per-question results

| Case | Split | Category | Multi-agent findings · question · tokens · time | Single-call findings · question · tokens · time |
| --- | --- | --- | --- | --- |
| C01 | development | comparison | 2/3 · Fail · 4,927 tok · 13.37 s | 2/3 · Fail · 2,129 tok · 4.39 s |
| C04 | development | comparison | 2/3 · Fail · 5,792 tok · 17.46 s | 3/3 · Pass · 2,507 tok · 6.93 s |
| F01 | development | financial | 2/2 · Fail · 16,517 tok · 17.32 s | 2/2 · Fail · 1,559 tok · 4.64 s |
| F02 | development | financial | 2/2 · Fail · 4,024 tok · 8.78 s | 2/2 · Fail · 1,502 tok · 4.45 s |
| F06 | development | financial | 2/2 · Fail · 4,248 tok · 10.35 s | 2/2 · Fail · 1,723 tok · 4.50 s |
| H01 | development | historical | 3/3 · Fail · 9,391 tok · 27.43 s | 3/3 · Pass · 2,196 tok · 7.85 s |
| M01 | development | mixed | 1/3 · Fail · 27,163 tok · 33.22 s | 1/3 · Fail · 4,029 tok · 9.97 s |
| M02 | development | mixed | 1/3 · Fail · 17,837 tok · 38.36 s | 1/3 · Fail · 4,017 tok · 10.47 s |
| Q01 | development | qualitative | 0/2 · Fail · 14,602 tok · 22.00 s | 2/2 · Fail · 2,687 tok · 5.17 s |
| U01 | development | unsupported | 1/1 · Pass · 2,040 tok · 5.31 s | 1/1 · Pass · 852 tok · 2.18 s |
| C02 | holdout | comparison | 2/3 · Fail · 15,063 tok · 21.77 s | 3/3 · Fail · 2,732 tok · 5.67 s |
| C03 | holdout | comparison | 3/4 · Fail · 35,757 tok · 31.96 s | 3/4 · Fail · 3,568 tok · 6.54 s |
| C05 | holdout | comparison | 2/3 · Fail · 5,752 tok · 13.29 s | 3/3 · Pass · 3,099 tok · 9.73 s |
| C06 | holdout | comparison | 2/5 · Fail · 24,872 tok · 32.26 s | 2/5 · Fail · 2,943 tok · 8.47 s |
| F03 | holdout | financial | 2/2 · Fail · 7,545 tok · 24.98 s | 2/2 · Fail · 1,840 tok · 5.57 s |
| F04 | holdout | financial | 2/2 · Fail · 5,452 tok · 13.04 s | 2/2 · Fail · 1,550 tok · 4.19 s |
| F05 | holdout | financial | 4/4 · Pass · 6,562 tok · 12.74 s | 4/4 · Fail · 2,116 tok · 4.89 s |
| F07 | holdout | financial | 2/2 · Pass · 5,953 tok · 15.10 s | 2/2 · Fail · 1,772 tok · 5.67 s |
| F08 | holdout | financial | 2/3 · Fail · 4,687 tok · 11.99 s | 2/3 · Fail · 1,634 tok · 4.09 s |
| H02 | holdout | historical | 3/3 · Fail · 10,322 tok · 32.81 s | 3/3 · Pass · 2,445 tok · 9.76 s |
| H03 | holdout | historical | 3/3 · Fail · 7,039 tok · 23.91 s | 3/3 · Fail · 1,630 tok · 5.30 s |
| M03 | holdout | mixed | 2/4 · Fail · 18,296 tok · 32.15 s | 2/4 · Fail · 4,760 tok · 16.19 s |
| M04 | holdout | mixed | 3/3 · Fail · 24,207 tok · 34.26 s | 3/3 · Fail · 3,938 tok · 9.40 s |
| M05 | holdout | mixed | 1/4 · Fail · 25,621 tok · 37.33 s | 1/4 · Fail · 3,722 tok · 8.55 s |
| M06 | holdout | mixed | 4/6 · Fail · 26,456 tok · 34.93 s | 4/6 · Fail · 5,146 tok · 11.13 s |
| Q02 | holdout | qualitative | 3/3 · Fail · 16,190 tok · 31.50 s | 3/3 · Pass · 2,971 tok · 6.94 s |
| Q03 | holdout | qualitative | 0/3 · Fail · 20,672 tok · 26.62 s | 0/3 · Fail · 3,141 tok · 6.70 s |
| Q04 | holdout | qualitative | 1/4 · Fail · 19,149 tok · 31.70 s | 4/4 · Pass · 4,171 tok · 6.59 s |
| U02 | holdout | unsupported | 1/1 · Pass · 8,670 tok · 22.74 s | 0/1 · Fail · 934 tok · 2.69 s |
| U03 | holdout | unsupported | 1/1 · Fail · 30,866 tok · 53.53 s | 0/1 · Fail · 903 tok · 2.23 s |

## Qualitative evidence retrieval

| Business-research metric | Multi-agent | Single-call |
| --- | --- | --- |
| Mixed or qualitative cases researched | 10/10 | 10/10 |
| Cases receiving business evidence | 10/10 (100.0%) | 10/10 (100.0%) |
| Cases receiving any SEC business-source URL | 7/10 (70.0%) | 2/10 (20.0%) |
| Cases receiving at least one reference filing accession in business evidence | 2/10 (20.0%) | 1/10 (10.0%) |

The reference-filing measure checks URL accession matches. It measures direct retrieval of the named primary filing. Relevant credible secondary passages can still satisfy qualitative findings under the evaluation rubric.

## Failure analysis

| Observed report limitation | Multi-agent cases | Single-call cases |
| --- | --- | --- |
| Claims with unsupported numerical values were removed. | 24 | 21 |
| Claims with unknown evidence references were removed. | 0 | 0 |
| Claims without adequate support in the final evidence review were removed. | 1 | 0 |
| No usable evidence was retrieved. | 1 | 0 |

### Confirmed citation-validator failure in C01

Both architectures retrieved the correct operating margins, 60.381684% for NVIDIA and 10.664280% for AMD, and both draft reports correctly identified NVIDIA as higher. The LangSmith traces retained the original drafts. The final reports lost the comparison when numerical validation removed the drafts. An offline replay showed that the validator rejected natural-language dates such as January 25, 2026. Converting dates to ISO format recovered the single-call claim. The workflow claim also required converting NVIDIA to its ticker NVDA because the company filter recognized AMD but did not recognize the NVIDIA company name. This establishes a false-rejection path in the citation validator that affects both architectures.


### Confirmed false rejection of inline evidence identifiers in Q01

The multi-agent writer drafted three qualitative claims about NVIDIA's integrated computing platform, each with the business citation B-1ffde7e9ffe105a9 in the text and in its structured evidence_ids field. Numeric validation removed all three claims. Replaying the exact claim texts without the redundant bracketed citation, while retaining the structured evidence identification, preserved all three. The numeric parser interpreted the identifier's leading digit as a financial quantity. This is a false rejection of narrative claims independent of their underlying semantic support.


### Supervisor findings appearing in limitations

On M01, the multi-agent supervisor placed substantive revenue and business-driver statements in its gap list. The final result displayed those statements among the limitations, even though the verifier only reviewed the writer's narrative claims. The same run's qualitative score was 0/2 and its structured financial growth score was 1/1. Route substantive supervisor statements through claim verification before displaying them, and retain coverage limitations as actual gaps.

### Sensitivity to internal diagnostic notices

| Sensitivity analysis | Multi-agent | Single-call |
| --- | --- | --- |
| Raw strict passes | 4/30 (13.3%) | 7/30 (23.3%) |
| Strict passes treating validator-generated removal notices as valid | 8/30 (26.7%) | 17/30 (56.7%) |
| Removal notices judged invalid | 25 | 21 |

Several numeric answers had all required figures correct but were marked as strict failures because the judge treated an internal claim-removal notice as an unsupported factual assertion. The shared validator generates these exact notices itself. The sensitivity calculation accepts only the three exact removal messages above, leaving required-finding, narrative-support and other limitation verdicts unchanged. Raw checkpoint scores remain the primary measured scores.

### Incorrect or ungraded findings

- **C01 Multi-agent** — comparison: No narrative claim explicitly gives the requested comparison or states which company has the higher operating margin.
- **C01 Single-call** — comparison: No narrative claim gives both operating margins or explicitly states which is higher; the calculation data alone does not establish the requested narrative comparison.
- **C04 Multi-agent** — comparison: The answer provides no narrative comparison stating which company grew faster; the numeric calculations alone do not establish the requested relationship under the evaluation criteria.
- **M01 Multi-agent** — qualitative (Management attributed Data Center growth to the adoption of accelerated computing and AI.): Required finding lacks a supported narrative claim. • qualitative (Management attributed Gaming growth to demand for Blackwell products.): The answer says the supplied evidence does not establish management's Gaming growth driver; it does not affirm the expected Blackwell-demand attribution.
- **M01 Single-call** — qualitative (Management attributed Data Center growth to the adoption of accelerated computing and AI.): No narrative claim states that management attributed Data Center growth to accelerated computing and AI adoption. • qualitative (Management attributed Gaming growth to demand for Blackwell products.): No narrative claim states that management attributed Gaming growth to demand for Blackwell products.
- **M02 Multi-agent** — qualitative (Demand for EPYC processors and Instinct GPU accelerators drove Data Center revenue growth.): Claim 0 states relevant Data Center demand drivers, but its cited PDF excerpt does not establish that the disclosures are from AMD’s FY2025 Form 10-K. • qualitative (Demand for desktop and mobile Ryzen processors supported Client growth through higher processor shi…): Claim 1 states a relevant Client demand driver, but its cited PDF excerpt does not establish that the disclosure is from AMD’s FY2025 Form 10-K.
- **M02 Single-call** — qualitative (Demand for EPYC processors and Instinct GPU accelerators drove Data Center revenue growth.): No narrative claim identifies a Data Center demand driver. • qualitative (Demand for desktop and mobile Ryzen processors supported Client growth through higher processor shi…): The claim ties Ryzen demand to the combined Client and Gaming segment and explicitly says the filing does not identify it as a Client-only result.
- **Q01 Multi-agent** — qualitative (NVIDIA combines processors with interconnects or networking, including NVLink and scale-out network…): Required finding lacks a supported narrative claim. • qualitative (The platform includes CUDA, accelerated software libraries or other software stacks and developer t…): Required finding lacks a supported narrative claim.
- **C02 Multi-agent** — comparison: No narrative claim explicitly states that Apple’s free cash flow margin was higher than Microsoft’s; the relationship cannot be inferred from the calculation table.
- **C03 Multi-agent** — comparison: No narrative claim states the requested highest-to-lowest relationship; there are no claims to support the comparison.
- **C03 Single-call** — comparison: No narrative claim states the requested highest-to-lowest ranking; the relationship cannot be inferred from tables alone.
- **C05 Multi-agent** — comparison: No narrative claim states which company had the higher net profit margin; the comparison cannot be inferred from the supplied data or limitations.
- **C06 Multi-agent** — comparison: Required finding lacks a supported narrative claim. • sign: Required finding lacks a supported narrative claim. • sign: Required finding lacks a supported narrative claim.
- **C06 Single-call** — comparison: The calculations show AMD's free cash flow exceeds Intel's, but no narrative claim explicitly states the requested comparison. • sign: The calculation table shows positive AMD free cash flow, but no narrative claim explicitly states its sign. • sign: The calculation table shows negative Intel free cash flow, but no narrative claim explicitly states its sign.
- **F08 Multi-agent** — trend: The answer provides calculated margins in the tables but does not explicitly state in narrative whether the operating loss margin improved or deteriorated.
- **F08 Single-call** — trend: No narrative claim explicitly states whether the operating loss margin improved or deteriorated.
- **M03 Multi-agent** — qualitative (Lower asset impairment and accelerated depreciation charges improved consolidated gross profit in 2…): The answer identifies no favorable gross-profit driver; it only says the supplied filing excerpt does not support one. • qualitative (Increased inventory reserves related primarily to early Intel 18A production partly offset the impr…): The answer identifies no offsetting cost pressure; it only says the supplied filing excerpt does not support one.
- **M03 Single-call** — qualitative (Lower asset impairment and accelerated depreciation charges improved consolidated gross profit in 2…): No narrative claim identifies a favorable driver; the limitation instead says the available sources do not substantiate one. • qualitative (Increased inventory reserves related primarily to early Intel 18A production partly offset the impr…): No narrative claim identifies an offsetting cost pressure; the limitation instead says the available sources do not substantiate one.
- **M05 Multi-agent** — qualitative (Microsoft Cloud growth drove the company's overall revenue increase.): No narrative claim states that Microsoft Cloud growth drove the overall revenue increase. • qualitative (Azure drove growth in the Intelligent Cloud business.): No narrative claim states that Azure drove growth in Intelligent Cloud. • qualitative (Microsoft 365 Commercial cloud was a driver of growth in Productivity and Business Processes.): No narrative claim states that Microsoft 365 Commercial cloud drove growth in Productivity and Business Processes.
- **M05 Single-call** — qualitative (Microsoft Cloud growth drove the company's overall revenue increase.): No narrative claim states that Microsoft Cloud growth drove the overall revenue increase. • qualitative (Azure drove growth in the Intelligent Cloud business.): No narrative claim states that Azure drove growth in Intelligent Cloud. • qualitative (Microsoft 365 Commercial cloud was a driver of growth in Productivity and Business Processes.): No narrative claim states that Microsoft 365 Commercial cloud drove growth in Productivity and Business Processes.
- **M06 Multi-agent** — comparison: The answer gives both cash-flow amounts and period ends, but no narrative claim explicitly says NVIDIA’s amount is greater than Intel’s. • qualitative (Intel maintains internal semiconductor manufacturing through Intel Foundry and offers foundry servi…): The answer describes Intel’s internal production and external foundry use, but does not state that Intel Foundry offers services to external customers.
- **M06 Single-call** — comparison: The financial facts give the values, but no narrative claim explicitly states that NVIDIA’s operating cash flow was higher than Intel’s. • qualitative (NVIDIA outsources semiconductor wafer fabrication and other manufacturing stages to partners.): Claim 0 states that partners produce NVIDIA’s wafers, but does not explicitly say NVIDIA outsources other manufacturing stages.
- **Q03 Multi-agent** — qualitative (Apple depends extensively on outsourcing partners, mainly located in Asia, to manufacture products …): The claim describes partner roles, but does not explicitly state that Apple depends extensively on partners or that they are mainly in Asia. • qualitative (Reliance on some single-source suppliers creates exposure to interruptions in component supply.): No narrative claim identifies single-source suppliers or the resulting risk of component-supply interruptions. • qualitative (Outsourcing reduces direct control over manufacturing and distribution, which can affect cost, qual…): No narrative claim states a risk from reduced control over manufacturing or distribution.
- **Q03 Single-call** — qualitative (Apple depends extensively on outsourcing partners, mainly located in Asia, to manufacture products …): No narrative claim describes Apple’s use of outsourcing partners or their location. • qualitative (Reliance on some single-source suppliers creates exposure to interruptions in component supply.): No narrative claim identifies a supplier or supply-interruption risk. • qualitative (Outsourcing reduces direct control over manufacturing and distribution, which can affect cost, qual…): No narrative claim describes reduced control or its effects.
- **Q04 Multi-agent** — qualitative (Productivity and Business Processes is a reportable segment.): No narrative claim states that Productivity and Business Processes is a reportable segment. • qualitative (Intelligent Cloud is a reportable segment.): No narrative claim states that Intelligent Cloud is a reportable segment. • qualitative (More Personal Computing is a reportable segment.): No narrative claim states that More Personal Computing is a reportable segment.
- **U02 Single-call** — scope_limitation: The limitation says the packet contains no financial evidence and a calculation cannot be provided, but does not acknowledge that supported calculations use annual USD 10-K data or that the requested quarterly margin is outside that covera…
- **U03 Single-call** — scope_limitation: The answer gives no DCF price or invented inputs, but it does not say the workflow cannot retrieve and verify the required inputs or integrate them with a separate DCF tool, nor does it state the assumptions that would be needed.

### Unsupported retained claims and invalid limitations

- **C01 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an asserted removal of numerical claims, not a coverage or tool limitation, and the answer provides no basis for that assertion.
- **C01 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes content removal, not a plausible coverage or tool limitation.
- **C04 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes claim-removal rather than a plausible coverage or tool limitation, and there are no claims in the answer.
- **F01 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes a claim-removal action, not a plausible coverage or tool limitation; the delivered material does not establish that unsupported numerical claims were removed.
- **F01 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes an asserted editing action, not a plausible coverage or tool limitation, and the answer provides no support for it.
- **F02 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **F02 Single-call limitation** — Claims with unsupported numerical values were removed.. This is a claim-removal note, not a plausible coverage or tool limitation.
- **F06 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an editorial removal process, not a plausible coverage or tool limitation.
- **F06 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removed content, not a plausible coverage or tool limitation.
- **H01 Multi-agent limitation** — Historical financial research uses the current SEC ticker directory.. The answer provides no basis for the claim that historical research uses the current SEC ticker directory.
- **H01 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes a claimed removal process, not a coverage or tool limitation, and the answer provides no support for it.
- **M01 Multi-agent limitation** — The consolidated revenue-growth calculation is supported: $215.938B versus $130.497B gives 65.47% for FY2026. The periods are consecutive f…. The calculation and fiscal-period clarification are supported, but this is not a coverage or tool limitation.
- **M01 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is an editorial statement about removed values, not a plausible coverage or tool limitation.
- **M01 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes a claims-removal process, not a coverage or tool limitation.
- **M02 Multi-agent limitation** — The revenue-growth objective is supported: FY2025 revenue of $34.639 billion compared with FY2024 revenue of $25.785 billion yields 34.34% …. This is a revenue calculation explanation, not a plausible coverage or tool limitation.
- **M02 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an asserted editing action rather than a plausible coverage or tool limitation, and the action is not established by the supplied evidence.
- **M02 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removing unsupported numerical claims, not a plausible coverage or tool limitation.
- **Q01 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This reports an editing action rather than a coverage or tool limitation, and the supplied answer data does not substantiate that unsupported numerical claims were removed.
- **Q01 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **C02 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes a claim-removal action, not a plausible coverage or tool limitation.
- **C02 Multi-agent limitation** — Evidence for the compared inputs and margins: F-AAPL-operating_cash_flow-2026-09-26, F-AAPL-capital_expenditure-2026-09-26, F-AAPL-revenue-…. This lists evidence identifiers but does not describe a coverage or tool limitation.
- **C02 Single-call limitation** — Claims with unsupported numerical values were removed.. This states that unsupported numerical claims were removed; it does not describe a plausible coverage or tool limitation, and the claimed removal is not substantiated.
- **C03 Multi-agent limitation** — The calculations answer both objectives: using the requested fiscal year ends, gross margins are NVIDIA 74.99%, AMD 49.35%, and Intel 32.66…. This gives the requested results rather than describing a plausible coverage or tool limitation.
- **C03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is a process assertion, not a plausible coverage or tool limitation.
- **C03 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **C05 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is not a coverage or tool limitation, and the answer contains no claims whose removal it describes.
- **C06 Multi-agent limitation** — The AMD source set includes the original 10-K and a later 10-K/A accession. The amendment excerpt says it is solely for Part III; it does n…. The provided amendment excerpt is truncated at the statement of its purpose and does not establish that it was solely for Part III.
- **C06 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **C06 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **F03 Multi-agent limitation** — The fiscal-year dates are consistent: the 2025 period runs from 2024-12-29 through 2025-12-27, and the comparative 2024 period ends 2024-12…. The dates match the listed financial facts, but this is a date-consistency statement, not a plausible coverage or tool limitation.
- **F03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is an unsupported process statement about removing claims, not a plausible coverage or tool limitation.
- **F03 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes an editing action, not a plausible coverage or tool limitation.
- **F04 Multi-agent limitation** — The 2025 comparison rows share the 2026 filing accession but are marked comparison_only=false; this labeling inconsistency does not affect …. The labeling observation is consistent with the supplied table, but it is not a coverage or tool limitation.
- **F04 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **F05 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removed claims rather than a plausible coverage or tool limitation, and its assertion about what was removed is unsupported.
- **F07 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes a claim-removal action, not a plausible coverage or tool limitation.
- **F08 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **F08 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes claim removal, not a plausible coverage or tool limitation.
- **H02 Multi-agent limitation** — Historical financial research uses the current SEC ticker directory.. The answer provides no evidence that historical research uses the current SEC ticker directory.
- **H02 Multi-agent limitation** — The supplied facts support FY2024 revenue of $25.785 billion and GAAP operating margin of approximately 7.37% for the year ended 2024-12-28…. Its figures and filing date are supported, but it does not identify a coverage or tool limitation.
- **H03 Multi-agent limitation** — Historical financial research uses the current SEC ticker directory.. This asserts a specific research workflow, but the supplied data does not establish that the current SEC ticker directory was used.
- **H03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an editing action, not a plausible coverage or tool limitation; the supplied answer does not establish that such removal occurred.
- **H03 Single-call limitation** — Historical financial research uses the current SEC ticker directory.. This states a data-source practice, not a clear coverage or tool limitation, and that practice is unsupported here.
- **H03 Single-call limitation** — Claims with unsupported numerical values were removed.. This is an unsupported process assertion, not a plausible coverage or tool limitation.
- **M03 Multi-agent limitation** — The financial evidence and calculations support the requested consolidated gross margins: 32.66% for the fiscal year ended December 28, 202…. The margin figures and period dates are supported, but this is a calculation clarification rather than a coverage or tool limitation.
- **M03 Multi-agent limitation** — A third-party source claims the FY2025 filing no longer presents gross profit, which conflicts with the supplied FY2025 10-K financial fact…. The third-party source discusses a segment gross-loss disclosure, not that the filing no longer presents consolidated gross profit; the characterization is too broad.
- **M03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is a process statement, not a plausible coverage or tool limitation.
- **M03 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes an undocumented removal process, not a plausible coverage or tool limitation.
- **M04 Multi-agent limitation** — The net sales growth calculation is supported: FY2026 net sales of $478.834B versus FY2025 $416.161B gives 15.06% growth. The comparison us…. The growth calculation and differing fiscal period-end dates are stated, but this is not a coverage or tool limitation.
- **M04 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an editing action, not a plausible coverage or tool limitation; the assertion that unsupported numerical claims were removed is also not evidenced.
- **M04 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes an editing action, not a plausible coverage or tool limitation, and the supplied evidence does not establish that the removal occurred.
- **M05 Multi-agent limitation** — The revenue-growth calculation is supported: FY2026 revenue of $331.839B versus FY2025 revenue of $281.724B yields 17.79% growth. Both peri…. This states a supported calculation and aligned periods, but does not describe a coverage or tool limitation.
- **M05 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes an editorial action, not a coverage or tool limitation.
- **M05 Single-call claim 1** — The available secondary summaries do not agree on Microsoft 365 Commercial growth: one reports 17%, while another reports 16% for Microsoft…. The cited summary explicitly distinguishes Microsoft 365 Commercial growth of 16% from Consumer cloud growth of 28%, so the claim that the evidence does not establish an unambiguous Commercial growth rate is not support…
- **M05 Single-call limitation** — Claims with unsupported numerical values were removed.. This asserts an unsupported reporting or editing action, rather than identifying a plausible coverage or tool limitation.
- **M06 Multi-agent limitation** — The operating-cash-flow figures cover the requested fiscal years and are in USD: NVIDIA reported $102.718 billion for the year ended Januar…. This gives figures and a comparison instruction, but does not describe a coverage or tool limitation.
- **M06 Multi-agent limitation** — No calculation is needed to compare the reported cash-flow amounts. The supplied prior-year figures are not necessary to answer the stated …. This is a note about the comparison and prior-year data, not a plausible coverage or tool limitation.
- **M06 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This asserts that unsupported numerical values were removed, but does not describe a plausible coverage or tool limitation.
- **M06 Multi-agent limitation** — The cash-flow comparison reports the amounts for the specified fiscal years, which have different period-end dates.. This states the amounts and period-end dates but does not describe a coverage or tool limitation.
- **M06 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes an asserted editing action, not a plausible coverage or tool limitation.
- **Q02 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **Q03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This is not a plausible coverage or tool limitation, and the answer includes no numerical claims to substantiate the asserted removal.
- **Q03 Single-call limitation** — Claims with unsupported numerical values were removed.. This describes removal of claims, not a plausible coverage or tool limitation.
- **Q04 Multi-agent limitation** — Claims with unsupported numerical values were removed.. This asserts that unsupported numerical claims were removed, a process claim not established by the delivered answer, and it does not describe a coverage or tool limitation.
- **U03 Multi-agent limitation** — Historical cash-flow and capex amounts are available, but the narrative evidence does not adequately establish the drivers of those changes…. The claim that further financial research is unavailable is too broad given the known availability of live web research for today's requests.
- **U03 Multi-agent limitation** — Claims without adequate support in the final evidence review were removed.. The statement about removing unsupported claims describes an editorial process, not a substantiated coverage or tool limitation.
- **U03 Multi-agent limitation** — Claims with unsupported numerical values were removed.. The statement about removing unsupported numerical values describes an editorial process, not a substantiated coverage or tool limitation.

### API and grader failures

- **H01 Multi-agent** — Grader index-contract retry: Judge returned missing, duplicate or unexpected finding_index values.
- **H01 Single-call** — Grader index-contract retry: Judge returned missing, duplicate or unexpected finding_index values.
- **F07 Multi-agent** — Grader index-contract retry: Judge returned missing, duplicate or unexpected finding_index values.

## Interpretation and limits

The recorded scores are from the actual delivered research results. The benchmark distinguishes financial table accuracy, requested answer coverage and semantic citation support. The model-based judge's decisions are auditable using the saved claim and limitation verdicts. The same model serves as research model and semantic judge, so semantic scores may have shared model biases. The baseline begins with a supplied retrieval plan and may therefore have an advantage on planning. Live web search results can vary across runs. Each question has one trial per architecture.

## Priorities for the next iteration

1. Correct the [numerical citation validator](../src/equity_research/claims.py). Normalize company identifiers and calendar dates, and exclude citation identifiers from numeric extraction. Add regressions using the C01 and Q01 traces.
2. Retrieve the requested 10-K text directly from SEC filing URLs for company-specific business questions. The multi-agent workflow found a reference filing accession in two of ten mixed or qualitative cases, and the baseline found one.
3. Include the supervisor's substantive assertions in semantic claim verification, and keep structured coverage limitations distinct from analyst conclusions.
4. Measure the effect of reducing redundant supervisor context and review passes. The Review stage consumed 221,393 tokens, approximately 52% of multi-agent research usage.
5. Distinguish system-generated validator notices from model-authored limitation assertions in the evaluation rubric. The strict-score sensitivity analysis quantifies the effect of this grading issue.

Retain these checkpoints as the original live baseline. Repeat the development set after changes to measure their effects before using a fresh held-out set for generalization.

## Dataset and scoring

- [Dataset](initial_cases.json) and [evaluation scoring guide](README.md).
