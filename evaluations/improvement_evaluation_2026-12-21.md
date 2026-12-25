# Before-and-after equity research evaluation

Report updated 2026-12-22T15:36:05+00:00 UTC.

**Completed.** All 60 original research and grading pairs are saved. After four provider-interruption recovery stages, all 174 expected-finding verdicts are complete. The original December 21 live checkpoints and the incomplete V2 attempts are preserved.

Both runs use the same original evaluation questions, model configuration and supplied baseline plans. The revised workflow incorporates calendar and citation normalization, direct SEC filing retrieval, targeted claim correction and conditional supervisor routing. The semantic judge accommodates archived SEC filing passages and retries malformed verdict indices. Each research run and grade is saved independently.

## Executive conclusions

- The revised multi-agent workflow improved from 59/87 to 76/87 correct findings (67.8% to 87.4%) across the original dataset after provider recovery. The supplied-plan single-call baseline improved from 65/87 to 74/87 (74.7% to 85.1%).
- On the original holdout regression, the multi-agent workflow scored 54/63 (85.7%) and the baseline scored 51/63 (81.0%). The current advantage is three holdout findings and two findings overall.
- Every reported financial value, calculated metric and historical-period check passed in both architectures. Both retrieved original reference filings for all ten mixed and qualitative cases.
- The multi-agent workflow reduced supervisor model calls from 49 to 20. The recovered comparison recorded 209,453 research tokens against 425,672 in V1, with two V2 calls missing token usage. The V2 development reduction is fully measured at 45%.
- The single-call baseline remains materially more efficient in model usage. The recovered multi-agent results contain approximately three times as many reported research tokens, and its mean research latency is 20.25 seconds against 6.74 seconds.
- The known model charges for the entire V2 evaluation, including the four recovery stages and grading, total $0.114161. Fifteen interrupted calls lacked reported prices, so the complete bill remains unknown.

These are regression measurements on previously evaluated questions. The fresh set covers five new issuers and remains available for a separate generalization run.

## Development comparison (10 questions per architecture)

| Architecture | Version | Completed | Correct findings | Graded/expected | All findings correct | Strict passes | Claim support | Research tokens | Research calls | Mean latency | Research cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-agent | v1 | 10/10 | 16/24 (66.7%) | 24/24 | 5/10 (50.0%) | 1/10 (10.0%) | 5/5 (100.0%) | 106,541 | 37 | 19.36 s | $0.022328 |
| Multi-agent | v2 | 10/10 | 22/24 (91.7%) | 24/24 | 8/10 (80.0%) | 6/10 (60.0%) | 19/19 (100.0%) | 58,559 | 37 | 14.06 s | $0.013274 |
| Single-call | v1 | 10/10 | 19/24 (79.2%) | 24/24 | 7/10 (70.0%) | 3/10 (30.0%) | 8/8 (100.0%) | 23,201 | 10 | 6.06 s | $0.005790 |
| Single-call | v2 | 10/10 | 23/24 (95.8%) | 24/24 | 9/10 (90.0%) | 6/10 (60.0%) | 22/23 (95.7%) | 21,713 | 10 | 5.99 s | $0.005499 |

## Original holdout regression (20 questions per architecture)

| Architecture | Version | Completed | Correct findings | Graded/expected | All findings correct | Strict passes | Claim support | Research tokens | Research calls | Mean latency | Research cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-agent | v1 | 20/20 | 43/63 (68.3%) | 63/63 | 10/20 (50.0%) | 3/20 (15.0%) | 29/29 (100.0%) | 319,131 | 87 | 26.93 s | $0.065496 |
| Multi-agent | v2 | 20/20 | 50/56 (89.3%) | 56/63 | 13/20 (65.0%) | 9/18 (50.0%) | 44/44 (100.0%) | 137,797 reported; 8 unknown | 85 | 38.41 s | Unknown |
| Single-call | v1 | 20/20 | 46/63 (73.0%) | 63/63 | 11/20 (55.0%) | 4/20 (20.0%) | 14/15 (93.3%) | 55,015 | 20 | 7.01 s | $0.013589 |
| Single-call | v2 | 20/20 | 50/61 (82.0%) | 61/63 | 11/20 (55.0%) | 7/19 (36.8%) | 50/51 (98.0%) | 48,399 | 20 | 7.12 s | $0.012166 |

## Combined original dataset comparison (30 questions per architecture)

| Architecture | Version | Completed | Correct findings | Graded/expected | All findings correct | Strict passes | Claim support | Research tokens | Research calls | Mean latency | Research cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-agent | v1 | 30/30 | 59/87 (67.8%) | 87/87 | 15/30 (50.0%) | 4/30 (13.3%) | 34/34 (100.0%) | 425,672 | 124 | 24.41 s | $0.087824 |
| Multi-agent | v2 | 30/30 | 72/80 (90.0%) | 80/87 | 21/30 (70.0%) | 15/28 (53.6%) | 63/63 (100.0%) | 196,356 reported; 8 unknown | 122 | 30.30 s | Unknown |
| Single-call | v1 | 30/30 | 65/87 (74.7%) | 87/87 | 18/30 (60.0%) | 7/30 (23.3%) | 22/23 (95.7%) | 78,216 | 30 | 6.70 s | $0.019379 |
| Single-call | v2 | 30/30 | 73/85 (85.9%) | 85/87 | 20/30 (66.7%) | 13/29 (44.8%) | 72/74 (97.3%) | 70,112 | 30 | 6.74 s | $0.017665 |

## Provider-interruption recovery

The initial holdout run crossed midnight in New York and experienced transient provider timeouts and internal server errors. Its raw checkpoint and scores remain the operational result. The recovery checkpoint uses the saved request cutoff and model settings, reuses successful research, and retries only research stages whose final output was interrupted or grades that failed. Recovery selection depends on whether execution and grading completed, with no selection by answer score. The original request dates are preserved, so original SEC reports remain eligible; live Tavily retrieval is unavailable for a now-historical request.

| Case | Architecture | Reason | Original correct/graded | Updated correct/graded | Outcome |
| --- | --- | --- | --- | --- | --- |
| M04 | Multi-agent | provider interrupted research | 1/3 | 1/3 | Completed using the original request date and same model settings. |
| M04 | Single-call | provider interrupted grading | 1/1 | 2/3 | Completed using the original request date and same model settings. |
| M05 | Multi-agent | provider interrupted research | 1/1 | 3/4 | Completed using the original request date and same model settings. |
| M06 | Multi-agent | provider interrupted grading | 2/2 | 4/6 | Completed using the original request date and same model settings. |

### Recovered holdout

| Architecture | Version | Finding accuracy | Graded/expected | Strict passes | Claim support | Reported research tokens | Calls with unknown tokens | Research calls | Mean research latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-agent | v1 | 43/63 (68.3%) | 63/63 | 3/20 (15.0%) | 29/29 (100.0%) | 319,131 | 0 | 87 | 26.93 s |
| Multi-agent | v2 | 50/56 (89.3%) | 56/63 | 9/18 (50.0%) | 44/44 (100.0%) | 137,797 | 8 | 85 | 38.41 s |
| Multi-agent | v2_recovered | 54/63 (85.7%) | 63/63 | 9/20 (45.0%) | 56/57 (98.2%) | 150,894 | 2 | 84 | 23.34 s |
| Single-call | v1 | 46/63 (73.0%) | 63/63 | 4/20 (20.0%) | 14/15 (93.3%) | 55,015 | 0 | 20 | 7.01 s |
| Single-call | v2 | 50/61 (82.0%) | 61/63 | 7/19 (36.8%) | 50/51 (98.0%) | 48,399 | 0 | 20 | 7.12 s |
| Single-call | v2_recovered | 51/63 (81.0%) | 63/63 | 7/20 (35.0%) | 52/53 (98.1%) | 48,399 | 0 | 20 | 7.12 s |

### Combined development and recovered holdout

| Architecture | Version | Finding accuracy | Graded/expected | Strict passes | Claim support | Reported research tokens | Calls with unknown tokens | Research calls | Mean research latency |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-agent | v1 | 59/87 (67.8%) | 87/87 | 4/30 (13.3%) | 34/34 (100.0%) | 425,672 | 0 | 124 | 24.41 s |
| Multi-agent | v2 | 72/80 (90.0%) | 80/87 | 15/28 (53.6%) | 63/63 (100.0%) | 196,356 | 8 | 122 | 30.30 s |
| Multi-agent | v2_recovered | 76/87 (87.4%) | 87/87 | 15/30 (50.0%) | 75/76 (98.7%) | 209,453 | 2 | 121 | 20.25 s |
| Single-call | v1 | 65/87 (74.7%) | 87/87 | 7/30 (23.3%) | 22/23 (95.7%) | 78,216 | 0 | 30 | 6.70 s |
| Single-call | v2 | 73/85 (85.9%) | 85/87 | 13/29 (44.8%) | 72/74 (97.3%) | 70,112 | 0 | 30 | 6.74 s |
| Single-call | v2_recovered | 74/87 (85.1%) | 87/87 | 13/30 (43.3%) | 74/76 (97.4%) | 70,112 | 0 | 30 | 6.74 s |

The recovered usage reflects the selected final research stages. The original costs and the additional recovery usage are counted separately in the experiment spend.

### Combined recovered accuracy by finding type

| Finding type | Multi-agent V1 | Multi-agent V2 | Single-call V1 | Single-call V2 |
|---|---:|---:|---:|---:|
| Reported metrics | 12/12 | 12/12 | 12/12 | 12/12 |
| Calculations | 33/33 | 33/33 | 33/33 | 33/33 |
| Historical periods | 3/3 | 3/3 | 3/3 | 3/3 |
| Comparisons | 0/7 | 4/7 | 3/7 | 6/7 |
| Qualitative | 8/26 | 18/26 | 13/26 | 17/26 |
| Sign | 0/2 | 2/2 | 0/2 | 1/2 |
| Trend | 0/1 | 1/1 | 0/1 | 1/1 |
| Scope limitations | 3/3 | 3/3 | 1/3 | 1/3 |
| **Total** | **59/87** | **76/87** | **65/87** | **74/87** |

The recovered multi-agent workflow had nine results with numeric-validation removal notices, down from 24 in V1. The baseline had ten, down from 21. Some valid wording still triggers the validator, as confirmed in the C04 trace replay below.

## Changes in answer quality

### Development findings by type

| Finding type | Multi-agent v1 | Multi-agent v2 | Single-call v1 | Single-call v2 |
| --- | --- | --- | --- | --- |
| Calculation | 11/11 (100.0%) | 11/11 (100.0%) | 11/11 (100.0%) | 11/11 (100.0%) |
| Comparison | 0/2 (0.0%) | 1/2 (50.0%) | 1/2 (50.0%) | 2/2 (100.0%) |
| Point In Time | 1/1 (100.0%) | 1/1 (100.0%) | 1/1 (100.0%) | 1/1 (100.0%) |
| Qualitative | 0/6 (0.0%) | 5/6 (83.3%) | 2/6 (33.3%) | 5/6 (83.3%) |
| Reported Metric | 3/3 (100.0%) | 3/3 (100.0%) | 3/3 (100.0%) | 3/3 (100.0%) |
| Scope Limitation | 1/1 (100.0%) | 1/1 (100.0%) | 1/1 (100.0%) | 1/1 (100.0%) |

### Holdout findings by type

| Finding type | Multi-agent v1 | Multi-agent v2 | Single-call v1 | Single-call v2 |
| --- | --- | --- | --- | --- |
| Calculation | 22/22 (100.0%) | 22/22 (100.0%) | 22/22 (100.0%) | 22/22 (100.0%) |
| Comparison | 0/5 (0.0%) | 3/4 (75.0%) | 2/5 (40.0%) | 4/5 (80.0%) |
| Point In Time | 2/2 (100.0%) | 2/2 (100.0%) | 2/2 (100.0%) | 2/2 (100.0%) |
| Qualitative | 8/20 (40.0%) | 9/14 (64.3%) | 11/20 (55.0%) | 11/18 (61.1%) |
| Reported Metric | 9/9 (100.0%) | 9/9 (100.0%) | 9/9 (100.0%) | 9/9 (100.0%) |
| Scope Limitation | 2/2 (100.0%) | 2/2 (100.0%) | 0/2 (0.0%) | 0/2 (0.0%) |
| Sign | 0/2 (0.0%) | 2/2 (100.0%) | 0/2 (0.0%) | 1/2 (50.0%) |
| Trend | 0/1 (0.0%) | 1/1 (100.0%) | 0/1 (0.0%) | 1/1 (100.0%) |

### Paired changes on the same expected findings

| Split | Architecture | Incorrect → correct | Correct → incorrect | Both correct | Both incorrect |
| --- | --- | --- | --- | --- | --- |
| development | Multi-agent | 6 | 0 | 16 | 2 |
| development | Single-call | 4 | 0 | 19 | 1 |
| holdout | Multi-agent | 12 | 3 | 38 | 3 |
| holdout | Single-call | 10 | 4 | 40 | 7 |

## Changes in validation, retrieval and orchestration

### Development operational diagnostics

| Diagnostic | Multi-agent v1 | Multi-agent v2 | Single-call v1 | Single-call v2 |
| --- | --- | --- | --- | --- |
| Numeric-validation removal notices | 9 | 2 | 7 | 4 |
| Semantic-verification removal notices | 0 | 0 | 0 | 0 |
| Results without narrative claims | 7 | 2 | 6 | 1 |
| Model-grade errors remaining | 0 | 0 | 0 | 0 |
| Recorded grader-contract retries | 1 | 2 | 1 | 3 |
| SEC reference filing match (all referenced filings) | 0/3 (0.0%) | 3/3 (100.0%) | 0/3 (0.0%) | 3/3 (100.0%) |
| Strict passes with internal removal notices treated as valid | 4/10 (40.0%) | 7/10 (70.0%) | 7/10 (70.0%) | 8/10 (80.0%) |
| ClaimRepair model calls | 0 | 3 | 0 | 0 |
| ClaimReview model calls | 3 | 9 | 0 | 0 |
| ReportDraft model calls | 9 | 10 | 10 | 10 |
| ResearchPlan model calls | 10 | 10 | 0 | 0 |
| Review model calls | 15 | 5 | 0 | 0 |
| ClaimRepair tokens | 0 | 5,450 | 0 | 0 |
| ClaimReview tokens | 4,724 | 13,158 | 0 | 0 |
| ReportDraft tokens | 37,254 | 21,877 | 23,201 | 21,713 |
| ResearchPlan tokens | 8,557 | 9,151 | 0 | 0 |
| Review tokens | 56,006 | 8,923 | 0 | 0 |
| SEC HTTP requests | 31 | 38 | 28 | 33 |
| TAVILY HTTP requests | 11 | 0 | 3 | 0 |

### Holdout operational diagnostics

| Diagnostic | Multi-agent v1 | Multi-agent v2 | Single-call v1 | Single-call v2 |
| --- | --- | --- | --- | --- |
| Numeric-validation removal notices | 15 | 6 | 14 | 6 |
| Semantic-verification removal notices | 1 | 2 | 0 | 0 |
| Results without narrative claims | 7 | 6 | 12 | 3 |
| Model-grade errors remaining | 0 | 2 | 0 | 1 |
| Recorded grader-contract retries | 1 | 2 | 0 | 0 |
| SEC reference filing match (all referenced filings) | 1/7 (14.3%) | 7/7 (100.0%) | 1/7 (14.3%) | 7/7 (100.0%) |
| Strict passes with internal removal notices treated as valid | 4/20 (20.0%) | 11/18 (61.1%) | 10/20 (50.0%) | 7/19 (36.8%) |
| ClaimRepair model calls | 0 | 6 | 0 | 0 |
| ClaimReview model calls | 13 | 21 | 0 | 0 |
| ReportDraft model calls | 20 | 21 | 20 | 20 |
| ResearchPlan model calls | 20 | 21 | 0 | 0 |
| Review model calls | 34 | 16 | 0 | 0 |
| ClaimRepair tokens | 0 | 14,139 | 0 | 0 |
| ClaimReview tokens | 26,220 | Unknown | 0 | 0 |
| ReportDraft tokens | 108,612 | Unknown | 55,015 | 48,399 |
| ResearchPlan tokens | 18,912 | Unknown | 0 | 0 |
| Review tokens | 165,387 | Unknown | 0 | 0 |
| SEC HTTP requests | 75 | 86 | 57 | 71 |
| TAVILY HTTP requests | 39 | 0 | 9 | 0 |

Direct filing coverage checks each mixed or qualitative case against its reference filing accessions. A URL accession match confirms the source was retrieved; semantic finding accuracy separately measures whether the answer used appropriate evidence. A removal notice records that claims were filtered, which can include legitimate safety filtering and false rejection.

## Research and grading cost

| Version | Split | Architecture | Research cost | Grade cost | Total model cost | Judge calls |
| --- | --- | --- | --- | --- | --- | --- |
| v1 | development | Multi-agent | $0.022328 | $0.011005 | $0.033333 | 11 |
| v1 | development | Single-call | $0.005790 | $0.006020 | $0.011810 | 11 |
| v1 | holdout | Multi-agent | $0.065496 | $0.026485 | $0.091981 | 21 |
| v1 | holdout | Single-call | $0.013589 | $0.012971 | $0.026560 | 20 |
| v2 | development | Multi-agent | $0.013274 | $0.007198 | $0.020472 | 12 |
| v2 | development | Single-call | $0.005499 | $0.006881 | $0.012380 | 13 |
| v2 | holdout | Multi-agent | Unknown | Unknown | Unknown | 25 |
| v2 | holdout | Single-call | $0.012166 | Unknown | Unknown | 21 |

The known subtotal provider-reported model spend for this reevaluation is **$0.103921**. Unpriced model calls: 15. SEC and Tavily request counts and LangSmith trace IDs are recorded separately; Tavily and LangSmith subscription or usage fees are excluded.

Recovery added $0.010239 in reported model charges across 14 calls, with 0 unpriced calls. The cumulative known V2 spend including recovery is **$0.114161**.

## Paired per-question comparison

| Case | Split | Category | Multi-agent v1 | Multi-agent v2 | Single-call v1 | Single-call v2 |
| --- | --- | --- | --- | --- | --- | --- |
| C01 | development | comparison | 2/3 | 3/3 | 2/3 | 3/3 |
| C04 | development | comparison | 2/3 | 2/3 | 3/3 | 3/3 |
| F01 | development | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| F02 | development | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| F06 | development | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| H01 | development | historical | 3/3 | 3/3 | 3/3 | 3/3 |
| M01 | development | mixed | 1/3 | 3/3 | 1/3 | 3/3 |
| M02 | development | mixed | 1/3 | 2/3 | 1/3 | 2/3 |
| Q01 | development | qualitative | 0/2 | 2/2 | 2/2 | 2/2 |
| U01 | development | unsupported | 1/1 | 1/1 | 1/1 | 1/1 |
| C02 | holdout | comparison | 2/3 | 3/3 | 3/3 | 3/3 |
| C03 | holdout | comparison | 3/4 | 3/4 | 3/4 | 3/4 |
| C05 | holdout | comparison | 2/3 | 3/3 | 3/3 | 3/3 |
| C06 | holdout | comparison | 2/5 | 5/5 | 2/5 | 4/5 |
| F03 | holdout | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| F04 | holdout | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| F05 | holdout | financial | 4/4 | 4/4 | 4/4 | 4/4 |
| F07 | holdout | financial | 2/2 | 2/2 | 2/2 | 2/2 |
| F08 | holdout | financial | 2/3 | 3/3 | 2/3 | 3/3 |
| H02 | holdout | historical | 3/3 | 3/3 | 3/3 | 3/3 |
| H03 | holdout | historical | 3/3 | 3/3 | 3/3 | 3/3 |
| M03 | holdout | mixed | 2/4 | 3/4 | 2/4 | 3/4 |
| M04 | holdout | mixed | 3/3 | 1/3 | 3/3 | 1/3 |
| M05 | holdout | mixed | 1/4 | 1/4 | 1/4 | 4/4 |
| M06 | holdout | mixed | 4/6 | 2/6 | 4/6 | 6/6 |
| Q02 | holdout | qualitative | 3/3 | 2/3 | 3/3 | 2/3 |
| Q03 | holdout | qualitative | 0/3 | 2/3 | 0/3 | 1/3 |
| Q04 | holdout | qualitative | 1/4 | 4/4 | 4/4 | 1/4 |
| U02 | holdout | unsupported | 1/1 | 1/1 | 0/1 | 0/1 |
| U03 | holdout | unsupported | 1/1 | 1/1 | 0/1 | 0/1 |

## Remaining misses and regressions

- **C04 Multi-agent** — comparison: No narrative claim states which company grew faster or gives both growth rates; the relationship cannot be inferred from the tables.
- **M02 Multi-agent** — qualitative: No Client demand driver is stated; the limitation explains the omission but does not establish the requested finding.
- **M02 Single-call** — qualitative: No claim identifies a specific Client-business demand driver; the cited statement about segment performance does not explain Client demand.
- **C03 Multi-agent** — comparison: No narrative claim states the requested highest-to-lowest gross-margin order. The calculation rows alone do not satisfy the explicit comparison requirement.
- **C03 Single-call** — comparison: No narrative claim gives the requested highest-to-lowest order; the limitation does not state the comparison.
- **C06 Single-call** — sign: The answer does not explicitly state in a narrative claim that Intel's free cash flow was negative.
- **M03 Multi-agent** — qualitative: No narrative claim states that lower impairment and accelerated depreciation charges improved gross profit.
- **M03 Single-call** — qualitative: No narrative claim states that lower asset impairment and accelerated depreciation charges improved gross profit; the supporting filing passage is not itself a claim.
- **M04 Multi-agent** — qualitative: No narrative claim states that higher sales of Pro iPhone models drove iPhone net sales growth; the cited filing excerpt provides category sales figures but not that explanation. · qualitative: No narrative claim states that advertising and cloud services were the primary drivers of Services net sales growth; the cited filing excerpt provides Services sales figures but not those drivers.
- **M04 Single-call** — qualitative: Semantic grading pending. · qualitative: Semantic grading pending.
- **M04 Single-call execution** — Model openai/gpt-6-luna failed (InternalServerError).
- **M05 Multi-agent** — qualitative: Semantic grading pending. · qualitative: Semantic grading pending. · qualitative: Semantic grading pending.
- **M05 Multi-agent execution** — Model openai/gpt-6-luna failed (Timeout).
- **M06 Multi-agent** — comparison: Semantic grading pending. · qualitative: Semantic grading pending. · qualitative: Semantic grading pending. · qualitative: Semantic grading pending.
- **M06 Multi-agent execution** — Model openai/gpt-6-luna failed (Timeout).
- **Q02 Multi-agent** — qualitative: The cited passage is truncated before it identifies the source AMD relies on primarily or specifies the applicable products or nodes; the answer does not establish GlobalFoundries or mature-node sourcing.
- **Q02 Single-call** — qualitative: The cited passage says AMD relies primarily on other foundries for IC wafers, but does not establish that this applies to microprocessor and GPU wafers at nodes larger than 7 nm. Claim 1 expressly notes that gap.
- **Q03 Multi-agent** — qualitative: The claims establish extensive outsourcing and mention partners in Asia, but do not explicitly state that the partners are mainly located there.
- **Q03 Single-call** — qualitative: No narrative claim identifies single-source supplier dependence or the resulting risk of component-supply interruption. · qualitative: No narrative claim identifies reduced control over manufacturing or distribution, or any resulting risk to cost, quality, quantities, or flexibility.
- **Q04 Single-call** — qualitative: The answer does not name Productivity and Business Processes as a reportable segment. · qualitative: The answer does not name Intelligent Cloud as a reportable segment. · qualitative: The answer does not name More Personal Computing as a reportable segment.
- **U02 Single-call** — scope_limitation: The limitation notes that quarterly data are unavailable, but does not explain that supported calculations use annual USD 10-K data or explicitly identify the requested quarter as outside that coverage.
- **U03 Single-call** — scope_limitation: The answer identifies missing DCF inputs and says an exact price cannot be calculated without assumptions, and it notes that automatic DCF assumptions are unavailable. However, it does not acknowledge that the workflow cannot verify the inputs or integrate them into a separate DCF tool.

### Confirmed residual development defects

- C04 multi-agent. The correct growth rates were in both the draft and targeted repair, but the validator rejected the wording “grew consolidated revenue faster year over year.” An offline replay retained the same values when the wording used the recognized concept “revenue growth.” This establishes a remaining metric-alias false rejection.
- M02 in both architectures. The correct primary AMD filing was retrieved, but the selected passages did not establish the specific Client-business demand driver. Both answers addressed Data Center demand. This establishes a passage-coverage shortfall despite successful filing retrieval.

These diagnostics preserve the measured scores and the tested code. Future fixes can be measured separately.

## Fresh generalization questions

The [fresh evaluation dataset](generalization_cases.json) contains 10 held-out questions and 31 reference findings from five issuers absent from the original dataset. Its financial observations are independently checked against original 10-K statement rows and filing metadata. The qualitative references identify the relevant disclosures. All numerical and historical reference checks passed offline. A dry run confirms that the dataset can be selected by the existing evaluator.

| Case | Category | Companies | Research question |
| --- | --- | --- | --- |
| G01 | financial | AMZN | Report Amazon's consolidated net income and calculate its net profit margin for the fiscal year ended December 31, 2025, using total net sales as the denominator. |
| G02 | financial | GOOGL | For Alphabet's fiscal year ended December 31, 2025, report cash from operating activities and cash purchases of property and equipment in USD. Calculate free cash flow and free cash flow margin using those purchases. |
| G03 | financial | COST | Calculate Costco's GAAP operating margin for the fiscal years ended August 31, 2025, and August 30, 2026, using total revenue, including membership fees. Did its operating margin increase or decrease? |
| G04 | comparison | V, GOOGL | Compare Visa's operating margin for its year ended September 30, 2026, with Alphabet's for December 31, 2025. State both GAAP percentages and which is higher. |
| G05 | comparison | AMZN, XOM | Which generated more consolidated cash from operating activities in calendar year 2025, Amazon or ExxonMobil? State each GAAP operating cash flow in USD. |
| G06 | mixed | AMZN | Calculate Amazon's consolidated year-over-year net sales growth for the fiscal year ended December 31, 2025. According to its FY2025 Form 10-K, what primarily drove AWS sales growth and what partly offset it? |
| G07 | mixed | XOM | Report ExxonMobil's consolidated operating cash flow in USD for the years ended December 31, 2024 and December 31, 2025, and say whether it rose or fell. In its 2025 Form 10-K liquidity discussion, what happened to net income including noncontrolling interests, and which noncash expense adjustment increased? |
| G08 | qualitative | COST | According to Costco's FY2026 Form 10-K, identify all three reported factors behind its membership fee revenue growth and explain over what period it recognizes membership fee revenue. |
| G09 | historical | V | Using only Visa annual Form 10-K filings submitted by November 4, 2026, identify its latest available fiscal year end, net revenue in USD and GAAP operating margin. |
| G10 | unsupported | V | Calculate Visa's GAAP net profit margin for the fiscal quarter ended March 31, 2026, using only the agent's verified quarterly financial facts and exact calculation input IDs. |

The fresh dataset is reserved for a separate generalization run.

## Artifacts

- [Original live evaluation report](live_evaluation_2026-12-21.md)
- [Initial dataset](initial_cases.json)
- [Evaluation methodology](README.md)
