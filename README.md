# Equity Research Agent

A Streamlit and LangGraph application for researching US public companies. It retrieves SEC filings, calculates annual financial metrics and links each finding to its evidence. A router selects a single model call for straightforward financial questions and a multi-agent workflow for more complex research.

**[Run the offline demo](#local-streamlit-workspace)** · [Evaluation results](evaluations/improvement_evaluation_2026-12-21.md) · [Scoring methodology](evaluations/README.md)

**Web backend:** [Docker, FastAPI and sign-in setup](docs/web-api.md). The API supports
authenticated background research, per-user history and per-run provider keys. The
browser frontend and live OAuth deployment are the next integration step.

On 30 regression questions, the multi-agent workflow answered 76 of 87 required findings correctly (87.4%). The single-call baseline, which received a fixed retrieval plan, answered 74 correctly (85.1%). The hybrid router awaits live evaluation.

## Architecture

```mermaid
flowchart TD
    Q[Research question] --> R0{Rule-based router}
    R0 -->|Explicit annual financial request| D[Deterministic financial plan]
    R0 -->|Complex, ambiguous or Excel request| P[Planner]
    D --> F
    P --> F[Financial researcher]
    P --> B[Business researcher]
    F --> A[Quantitative analyst]
    A --> E{Fast path and complete evidence?}
    B --> E
    E -->|Fast path: incomplete or ambiguous| P
    E -->|Fast path: complete| FW[Single model call for evidence selection]
    FW --> T{Selected evidence and citations valid?}
    T -->|Yes| G[Final research result]
    T -->|No| W[Writer]
    E -->|Full workflow| C{Review needed?}
    C -->|Coverage gap or qualitative research| S[Supervisor]
    C -->|Complete coverage or supplemental pass finished| W[Writer]
    S -->|One supplemental research pass| F
    S -->|One supplemental research pass| B
    S -->|Finish| W[Writer]
    W --> V[Numeric and semantic claim validation]
    V -->|Rejected claims with available evidence| H[Targeted claim correction and revalidation]
    V -->|Verified findings| G[Final research result]
    H --> G
    G -->|Excel requested| X[Excel MCP exporter]
    G -->|Standard report| R[Report, evidence and trace]
    X --> R
```

- **Router** identifies explicit supported annual financial requests using rules, and creates a financial plan without a model call. Qualitative, ambiguous, historical-cutoff, unsupported and Excel requests go to the model planner. After retrieving facts and calculations, the fast path checks that the requested concepts, companies and periods are covered and that the request can be answered unambiguously. An unsuccessful check sends the request to the planner with the evidence collected so far.
- **Planner** selects research objectives, financial metrics, formulas and search queries using structured model output.
- **Financial researcher** retrieves SEC EDGAR Company Facts and filing-calendar metadata, caches responses, and preserves filing accession, taxonomy tag, reporting period, filing date and retrieval timestamp.
- **Business researcher** resolves original SEC annual reports from submission metadata for filing-specific questions. It selects relevant passages from the filed HTML and uses the filing date as evidence provenance. Successful filing-specific searches reuse official passages; Tavily supplies general live research and fallback results. Search snippets are identified when full-page extraction is unavailable.
- **Quantitative analyst** executes predefined financial formulas on compatible reported facts and records the evidence IDs of each operand.
- **Supervisor** reviews compact evidence coverage for ambiguous, qualitative or incomplete requests. A covered financial question bypasses this model call. The supervisor can request one supplemental research pass, after which the writer receives the updated evidence without a second supervisor call.
- **Writer** generates cited claims. Numeric tables are generated directly from the facts and calculations.
- **Fast writer** selects financial evidence IDs and comparison groups in one structured model call. Python verifies the selections and generates the numerical claims, rankings and trends from the retrieved values. Invalid selections or citation failures escalate to the full writer and claim verifier under the same run budget.
- **Claim verifier** normalizes prose calendar dates and SEC company names and excludes citation identifiers from numeric parsing. It rejects ineligible citations or unsupported values, then assesses semantic support with a separate model call. Rejected claims may receive one targeted correction using the retrieved evidence. Only corrected claims that pass both checks are added to the already verified findings.
- **Excel MCP exporter** runs only for Excel requests. It creates an editable workbook with native charts, financial data, calculations, source records and the verified findings, using the local Excel MCP server.

Financial coverage is annual US-GAAP data in USD from 10-K filings. The ticker directory is resolved dynamically from the SEC. Historical requests use financial facts and original SEC filing passages available by the requested date, using current ticker associations. Historical live web search remains disabled.

## Getting started

Python 3.11 or newer is required.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
test -f .env || cp .env.example .env
```

Edit `.env` with your model provider credentials and an application name and contact email for `RESEARCH_SEC_USER_AGENT`. The SEC data service does not require an API key. Tavily is optional for financial-only and original-filing research.

```bash
equity-research research "Compare revenue growth and operating margins" \
  --ticker NVDA --ticker AMD --annual-periods 3 \
  --output reports/comparison.json
```

The terminal displays a Markdown report. The JSON file preserves the structured plan, evidence, calculations, limitations, step latencies and provider token usage and cost where available.

The research command uses hybrid routing by default. Preview the initial route and any deterministic plan without API calls.

```bash
equity-research research "Calculate NVIDIA's annual operating margin" --ticker NVDA --dry-run
```

Use `--architecture workflow` to select the full multi-agent graph explicitly. The completed report, JSON result and trace record the initial and final routes, the routing reason and any escalation reason. A successfully completed fast route normally uses one research model call, with bounded retries if needed.

Each run has a configurable model-token allowance and time budget. Set `RESEARCH_MAX_RUN_TOKENS` (default 100000) and `RESEARCH_MAX_RUN_SECONDS` (default 180). The deadline caps new requests and their timeouts. Model token counts are estimated before requests and reconciled against usage when returned by the provider. Recoverable provider failures and malformed model outputs receive one retry within the remaining budget. Failed stages preserve completed evidence and calculations where possible.

## Local Streamlit workspace

From the project root, install the interface and optional workbook dependencies and start the app.

```bash
.venv/bin/python -m pip install -e '.[ui,excel]'
.venv/bin/streamlit run app.py
```

Open [the local workspace](http://127.0.0.1:8501). Preview mode shows the initial route for a question without model calls. If `reports/evaluation-v2-development.json` is present, the sidebar also offers saved examples. Type up to three tickers directly or select **Load SEC company names** to search the public directory.

Select **Run offline demo** to watch the graph work through a synthetic financial and business question. The demo uses scripted model and HTTP responses, simulated usage and local tracing. For live research, switch on **Enable live research** and click **Run research**. Advanced settings control the cutoff date, annual periods, model and Excel export.

- **Live execution** refreshes during a run. Switch between **Run path** and **Full graph**. Select an activity to inspect inputs, outputs, state changes, evidence, attempts and errors. The timeline shows elapsed time and parallel work. Reported totals can be incomplete when providers omit usage or costs.
- **Architecture** explains each stage, the tools it uses and the state it reads and writes.
- **Trace history** searches previous app runs by ticker or question and filters by route, status, date and mode. Reopen a report or download the trace JSON without triggering research. The sidebar shows the ten most recent reports.
- **Evaluations** compares saved checkpoints in `reports/`. Select a version, split or category to compare finding accuracy, claim support, strict passes, research tokens, latency and reported costs. The question explorer shows saved answers, reference findings and grading reasons. Opening this page makes no research or grading calls.

### Spending and recovery

Live research starts disabled. Streamlit estimates model spending before every attempt, including retries. The defaults are **$0.02 per question** and **$0.10 per local calendar day** across users of this database. Set `RESEARCH_MAX_RUN_USD` and `RESEARCH_DAILY_USD` in `.env` and restart the app to change them. Zero disables live model submissions. The sidebar shows the current total, including reservations.

The app reserves the estimated prompt cost plus the maximum output cost at the installed LiteLLM base rates. A positive reported cost replaces the estimate. Pending, failed and unpriced attempts retain their estimates. Unknown models and custom endpoints require explicit input and output rates in USD per million tokens. Set `RESEARCH_MODEL_RATES` to a JSON object keyed by the exact model ID. See [the example configuration](.env.example).

These controls estimate Streamlit research model spending. Provider bills can differ due to token counts, rate changes and pricing tiers. CLI runs, evaluations, Tavily, LangSmith and Codex plan usage have separate accounting. Keep the SQLite file to preserve daily usage.

The app stores questions, model messages, tool summaries, state changes and reports in `reports/research.sqlite3`. Set `RESEARCH_HISTORY_DB` to choose a different local path. The app masks configured credentials before storage. Each workspace can run one job at a time. Refreshing reconnects to the active job, and closing a tab leaves the worker running. After an interruption, open **Live execution** and choose **Review and retry** to reload the request. Review the settings and click **Run research** to make a new submission. Previously saved reports and traces remain available.

### Access

By default the server binds to `127.0.0.1` and local tabs share one personal workspace. For a shared server, install the `auth` extra, configure one Streamlit OpenID Connect provider in `.streamlit/secrets.toml`, and set `RESEARCH_ALLOWED_SUBJECTS` to a JSON array of approved provider subject IDs. Serve it over HTTPS with the matching redirect URI. Configure sign-in before exposing a reverse proxy. Remote access requires authentication and an approved subject. Signed-in users have separate run histories and share the configured model, daily budget, saved examples and evaluation datasets. Earlier local runs stay in the local workspace.

## Excel workbooks and charts

Install the optional Excel integration in the same virtual environment.

```bash
python -m pip install -e '.[excel]'
```

Request an Excel workbook with native line, column or bar charts. The planner selects chart metrics from the supported reported facts and calculations. The exporter creates the workbook after the claim verifier using the local [Excel MCP Server](https://github.com/haris-musa/excel-mcp-server) over stdio.

```bash
equity-research research "Compare NVDA and AMD revenue growth and operating margins. Create line charts in Excel." \
  --ticker NVDA --ticker AMD --annual-periods 3 \
  --excel-output reports/comparison.xlsx \
  --output reports/comparison.json
```

An explicit natural-language Excel request also creates a uniquely named workbook under `reports/` when no path is specified. `--output reports/comparison.xlsx` is an alternative to `--excel-output`. A normal research request skips the exporter. The workbook contains numerical source data, editable charts, fiscal period dates, financial evidence IDs and source URLs. For Excel-only data tables, ask for the workbook without charts.

Excel MCP runs locally in a temporary directory and requires no additional API key or desktop Excel installation. The exporter uses deterministic financial values, verifies the charts and their source data, and publishes the completed workbook without overwriting an existing file. It adds no separate model call. If the selected data cannot support a chart, the result includes a limitation.

## Switch model providers

The model layer uses the LiteLLM chat interface. OpenAI is the default, and Pydantic validates model responses locally so the agent interface is independent of the provider's structured-output implementation.

| Provider | Example `RESEARCH_MODEL` | Credentials |
|---|---|---|
| OpenAI (default) | `openai/gpt-6-luna` | `OPENAI_API_KEY` |
| Anthropic | `anthropic/claude-sonnet-4-5` | `ANTHROPIC_API_KEY` |
| Google Gemini | `gemini/gemini-2.5-flash` | `GEMINI_API_KEY` |
| Ollama | `ollama/llama3.2` | Local running Ollama server |

Choose a model ID available to your account. Set `RESEARCH_API_BASE` for a custom endpoint, if required. Other LiteLLM-supported chat providers use their corresponding model identifiers and credentials. Custom integrations can implement the `ModelProvider` protocol in `providers.py`.

```bash
equity-research research "Analyze AMD revenue growth" --ticker AMD \
  --model anthropic/claude-sonnet-4-5
```

Any chosen model must return JSON conforming to the agent's Pydantic schema. Malformed outputs receive a bounded retry before a provider error is recorded. Model capabilities and access vary by provider.

## Financial tools

`calculations.py` currently supports annual revenue growth, gross margin, operating margin, net margin, free cash flow and free cash flow margin. Same-period ratios require compatible reporting periods, currency and filing basis. The researcher uses a common filing when available that confirms the selected values, and flags incompatible inputs and conflicting observations. Revenue growth requires contiguous annual periods and retrieves an extra comparison year where available.

`valuation.py` implements a Gordon growth discounted cash flow model using NumPy Financial. Its inputs are explicit assumptions about annual unlevered free cash flows, WACC, terminal growth, net debt and shares outstanding. Cash flows and net debt must share a currency and scale, with share count in the corresponding scale.

```bash
equity-research dcf --cash-flows 100 120 140 \
  --discount-rate 0.10 --terminal-growth 0.03 --net-debt 20 --shares 50
```

This example uses hypothetical assumptions. The DCF tool runs independently of the research workflow until forecast and market-data inputs are added.

## Development

```bash
pytest -q
ruff check src tests
```

The tests use fixture financial statements and simulated model and search responses. They exercise provider switching, point-in-time financial selection, growth coverage, conflicting observations, filing compatibility, concurrent research, bounded supervisor routing, citation and claim checks, error recovery, caching and DCF valuation without requiring API credentials.

## Detailed traces with LangSmith

The existing local JSON trace records step timings, model token usage and errors. Optional LangSmith tracing adds a nested view of each research run, including model prompts and responses, state updates, individual SEC and Tavily requests, retries, cache hits and Excel MCP calls. Large SEC and web responses are summarized in tool spans. The research nodes record the selected financial facts and web passages.

Create an API key and agent in LangSmith, then add these settings to the local `.env` file.

```dotenv
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your-key
LANGSMITH_AGENT_ID=your-agent-id
LANGSMITH_AGENT_ENVIRONMENT=local
```

For an existing project-based tracing destination, set `LANGSMITH_PROJECT` instead of the agent and environment identifiers. The default project name is `equity-research`. If the account uses a non-default region or multiple workspaces, configure `LANGSMITH_ENDPOINT` or `LANGSMITH_WORKSPACE_ID` according to the [LangSmith setup documentation](https://docs.langchain.com/langsmith/trace-with-langchain).

Run the usual research command. The CLI prints the LangSmith trace ID, and the structured JSON result includes the same ID and any tracing warnings. One parent trace contains all its research steps. Tracing adds no model calls, and research continues if the tracing service is unavailable.

Tracing transmits research inputs and outputs to LangSmith. The instrumentation omits credential headers and masks configured secret values before uploading trace information. Set `LANGSMITH_TRACING=false` to disable hosted traces. To sample research runs, set `LANGSMITH_TRACING_SAMPLING_RATE` between 0 and 1. The trace ID identifies the attempted trace even when sampling excludes the upload.

The Developer plan includes 5,000 base traces per month. Set the workspace's total trace usage limit to 5,000 in [LangSmith usage settings](https://support.langchain.com/articles/1066772484-how-do-i-set-trace-limits-in-my-langsmith-workspace) to avoid trace overage charges. The usage limit is managed by LangSmith and must be configured in the account.

## Research benchmark

Run the full workflow and a one-call reporting baseline on four synthetic cases covering annual growth, cash flow, company comparisons and business strategy.

```bash
equity-research benchmark --mock
equity-research benchmark --model openai/gpt-6-luna --output reports/benchmark.json
```

The scripted mode verifies that the benchmark harness works without API credentials. Running without `--mock` measures the chosen model on the synthetic fixtures. The baseline receives the case's fixed retrieval plan and the same financial and business tools. Each result records expected-finding coverage, claims, latency, model calls, tokens and cost when the provider supplies it. The fixtures provide known answers for objective scoring.

The [real-world evaluation dataset](evaluations/initial_cases.json) contains 30 questions with financial and qualitative reference answers sourced from nine SEC filings. The evaluation runner compares the same two architectures by default using live research tools, independent financial reference checks and a separate semantic judge. Hybrid routing can also be evaluated using the original question and tickers to construct its own plan.

```bash
equity-research evaluate --split all --dry-run
equity-research evaluate --case C01 --output reports/evaluation-pilot.json
equity-research evaluate --split development --output reports/evaluation-dev.json
equity-research evaluate --split holdout --output reports/evaluation-holdout.json
equity-research evaluate --dataset evaluations/generalization_cases.json --split holdout --architecture hybrid --dry-run
```

The dry run makes no API calls and previews initial hybrid routing when selected. Repeat `--architecture` with `workflow`, `single_agent` and `hybrid` to compare all three. Other evaluation commands make live research and judge calls, with a separate usage breakdown for grading and research. See the [evaluation guide](evaluations/README.md) for scoring, resume instructions and controlling run size.

## Current milestone and next phases

The current milestone includes parallel research, deterministic calculation and numerical claim checks, model-based final claim review, bounded supplemental research, a provider adapter, trace output, a CLI, a synthetic benchmark and a sourced evaluation runner.

Planned additions include quarterly and segment financial data, market-data valuation inputs, durable Redis checkpoints and a FastAPI service with streaming progress.
