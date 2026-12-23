# Cold-Chain Dispatch Copilot

[![tests](https://github.com/harshidb/cold-chain-dispatch-copilot/actions/workflows/test.yml/badge.svg)](https://github.com/harshidb/cold-chain-dispatch-copilot/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A dispatcher asks a question in plain English, such as "Which trucks near Los Angeles are breaking the temperature rules?" A Gemini-powered agent checks fleet telemetry, live weather and the company SOP, then replies with the affected shipments and the actions the SOP requires, with citations.

All shipment data and the SOP are synthetic. This is a demo, not food-safety guidance.

![Fleet tab with fleet metrics, a shipment table sorted by severity and a temperature chart](docs/images/fleet.png)

## Features

- **Fleet tab:** fleet-wide metrics, shipments sorted by severity, and 12 hours of temperature history for each one. Works without an API key.
- **Copilot tab:** questions in plain English, answered with a table, numbered actions and SOP citations. Every tool call is shown.
- **Audit log tab:** every prompt, tool call, answer and error, behind a password.

<details>
<summary>Copilot screenshot</summary>

![Copilot answering which shipments need action, with a table and cited actions](docs/images/copilot.png)

</details>

## Tech stack

| Part | Built with |
| --- | --- |
| Console | Streamlit, pandas |
| Agent | LangGraph, LangChain, Google Gemini |
| Data | SQLite |
| SOP search | scikit-learn (TF-IDF) |
| Weather | Open-Meteo |
| Tests and packaging | pytest, GitHub Actions, Docker |

## How it works

```mermaid
flowchart LR
    UI[Streamlit console] --> Agent[LangGraph agent]
    Agent --> Fleet[(fleet.db<br/>read-only)]
    Agent --> Metrics[Breach metrics]
    Agent --> Weather[Open-Meteo API]
    Agent --> SOP[SOP search]
    Metrics --> Fleet
    UI --> Audit[(audit.db<br/>append-only)]
    Legacy[(legacy.db<br/>raw feed)] -- clean and convert --> Fleet
```

- **Metrics are calculated in code, not by the model.** The agent calls a tested function for severity, exposure and escalation, so the same data always gives the same result.
- **The agent cannot change data.** It can write its own SQL, but SQLite opens the clean database read-only and refuses anything except a plain `SELECT`. The raw legacy data is in a separate file it cannot attach. Queries stop after 3 seconds.
- **Every step is logged.** Prompts, tool calls, results, answers and errors go to an audit table whose triggers block edits and deletes.

## Metrics

| Metric | Meaning |
| --- | --- |
| Severity | NONE, MINOR, MAJOR or CRITICAL, from time out of range and hard temperature limits |
| Minutes out of range | Total time outside the cargo's allowed range |
| Degree-minutes | Degrees out of range × minutes, so a slight drift and real heat exposure look different |
| Time in range | Share of monitored time within limits |
| Sensor gap | Longest stretch over 30 minutes with no reading, treated as unknown |
| Port diversion | Port congestion above 7.0 |
| Tier 2 escalation | A CRITICAL breach, or High Risk with delay probability above 0.65 |

## Installation

Requires Python 3.11 or later, or Docker.

```bash
git clone https://github.com/harshidb/cold-chain-dispatch-copilot.git
cd cold-chain-dispatch-copilot
cp .env.example .env
```

Add your settings to `.env`:

| Variable | Needed for | Notes |
| --- | --- | --- |
| `GEMINI_API_KEY` | Copilot tab | Create one in [Google AI Studio](https://aistudio.google.com/api-keys) |
| `GEMINI_MODEL` | Optional | Defaults to `gemini-3.8-flash` |
| `AUDIT_PASSWORD` | Audit log tab | The tab stays disabled while this is blank |

Run it with Python:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

Or with Docker:

```bash
docker build -t cold-chain-copilot .
docker run --rm --env-file .env -p 127.0.0.1:8501:8501 cold-chain-copilot
```

Open http://localhost:8501. Sample data is created on first start; run `python -m src.seed` to refresh it.

### Gemini free tier

One fleet-wide question makes about 7 requests. In December 2026 the free tier allowed `gemini-3.8-flash` 5 requests a minute and 20 a day, so such a question can fail with a rate-limit message. Setting `GEMINI_MODEL=gemini-3.5-flash-lite` worked in testing. Your own limits are listed in [AI Studio](https://aistudio.google.com/rate-limit).

Google may use free-tier prompts to improve its products, so do not send confidential data.

## Usage

Questions to try:

- Which shipments need action right now, and what does the SOP say to do?
- Is anything near Los Angeles (33.8, -118.1) out of range? Check the weather there too.
- What is the difference between a Tier 1 and a Tier 2 escalation?

## Project structure

```text
app.py             Streamlit console
src/agent.py       Prompt and LangGraph loop
src/tools.py       The four tools the agent can call
src/metrics.py     Severity, exposure, diversion and escalation rules
src/db.py          Read-only fleet access and the audit log
src/seed.py        Synthetic legacy data and its clean-up
sop/               The incident SOP the agent cites
tests/             Test suite, no API key needed
```

## Tests

```bash
python -m pytest
```

The tests cover the metrics, the SQL restrictions, the audit log, SOP search and the agent loop with a scripted model. They do not measure the quality of a real model's answers.

## Limits

- The model can still make mistakes, such as citing the wrong SOP section. Check an answer before acting on it.
- The console has no user login. Add one before putting it on the internet, and read [SECURITY.md](SECURITY.md).
- The audit triggers stop changes made through SQL, not someone who can replace the file.
- Conversations are kept in memory and are lost on restart.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE). Weather data by [Open-Meteo](https://open-meteo.com/), under CC BY 4.0.

## Credit

The scenario and overall architecture are based on [nimowhyca/cold-chain-logistics-FDE-Project](https://github.com/nimowhyca/cold-chain-logistics-FDE-Project), which uses SQL Server, Pinecone and EC2. This is a separate implementation with different metrics that runs locally.
