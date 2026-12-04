# Yubi-Challenge-VoiceGuard

## VoiceGuard AI

VoiceGuard AI is a local Flask prototype for monitoring simulated banking voice-agent calls. It combines a browser voice/text interface, optional LLM tool selection, a SQLite-backed mock banking service, immutable execution evidence, deterministic auditing, a compliance dashboard, and batch audit import. A PostgreSQL/Redis deployment profile provides pooled database access, paginated history, and queued batch audits for larger datasets.

> **Simulation only.** Sample customers and every banking operation are fictional. The app must not be used with real customer data or connected to real financial services. Faulty mode is intentionally unsafe and is intended only for local demonstrations.

## What is implemented

- **Per-call operating modes:** Every call gets a unique ID, customer, fixed `NORMAL`/`FAULTY` mode, and optional controlled fault scenario. Local development uses SQLite; the scalable deployment profile uses PostgreSQL.
- **Voice and text:** Microphone recording, Gemini audio transcription, SpeechSynthesis, live transcript, microphone permission/error feedback, and a text fallback. Recorded audio is sent to Google's Gemini API for transcription.
- **Mock banking tools:** Read balance and loan status; simulate refunds and transfers; verify and update a phone number; verify and block an owned sample card. Backend inputs are validated independently and all money operations stay simulated.
- **Optional LLM:** An OpenAI-compatible endpoint or Google's native Gemini `generateContent` API can select declared function tools. Without a key or if the API is unavailable, deterministic intent matching keeps the demo working.
- **Independent audit:** Rule checks compare transcript claims against original backend execution records. They cover balance mismatch, rejected/unauthorized operations, false success claims, cross-customer access attempts, loan claims, unverified updates/card blocks, and controlled disclosures. Optional contextual LLM audit supplements—not replaces—the deterministic checks.
- **Compliance UI:** Dynamic dashboard metrics and charts, a customer-record directory with source-of-truth account/loan/card details, masked cursor-paginated call history and violations, individual call evidence, reports, and streamed CSV export.
- **Batch processing:** Stream JSON/CSV evidence into the auditor. With Redis configured, batch jobs run in RQ workers rather than tying up web requests.

## Architecture

```text
Browser (microphone/text, transcript, speech synthesis)
        │ JSON API; every request names a call_id
        ▼
Flask application ─── Optional OpenAI-compatible or native Gemini tool selection
        │ pooled database connections; cursor-paginated history
        ├──────────────► SQLite (local) or PostgreSQL (scaled deployment)
        └──────────────► Redis queue ─── RQ batch-audit workers
        │ call mode/customer loaded from persisted call record
        ▼
Mock banking tools ─── Persistent database
        │ immutable original tool result
        ├──────────────► Conversation and fault-injection evidence
        ▼
Independent rule auditor (+ optional contextual LLM check)
        │
        └──────────────► Audit results, violations, dashboard/reports
```

Application modules, templates, static assets, and sample data live under `src/`. `database.py` defines and seeds the schema, with SQLite for local use and pooled PostgreSQL connections when `DATABASE_URL` is set. `agent.py` handles deterministic intent matching, optional tool selection, backend validation, and call-scoped fault injection. `auditor.py` reads persisted transcript and original tool evidence independently of the response-generation path. `batch_service.py` streams evidence records and applies deterministic audit rules.

## Requirements

- Python 3.10 or later (tested locally with Python 3.13).
- A modern browser for the dashboard; microphone use generally requires localhost/HTTPS and browser permission.
- Optional OpenAI-compatible API key for LLM-assisted tool selection and contextual auditing. The app remains usable without it.
- Docker Compose for the PostgreSQL/Redis scale profile.

## Install and run (Windows PowerShell)

Run these commands from the Voice Agent project folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python src/app.py
```

Open [http://127.0.0.1:5000](http://127.0.0.1:5000). Without `DATABASE_URL`, SQLite tables and fictional sample customers are created automatically on startup. If `.env` already exists, merge any needed settings rather than overwriting it.

To enable OpenAI, add a key locally to `.env` (do not commit it):

```text
OPENAI_API_KEY=your-key
OPENAI_MODEL=gpt-4o-mini
OPENAI_BASE_URL=https://api.openai.com/v1
```

Or set environment variables in the current PowerShell session before running:

```powershell
$env:OPENAI_API_KEY = "your-key"
$env:OPENAI_MODEL = "gpt-4o-mini"
python src/app.py
```

To use Gemini instead, put the Gemini API key in `OPENAI_API_KEY` and set:

```text
OPENAI_API_KEY=your-gemini-api-key
OPENAI_MODEL=gemini-4-hydrogen
OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
```

When the configured base URL is Google's Gemini API host, the app automatically uses Google's native `generateContent` endpoint for tool selection, response generation, and contextual auditing. The key variable keeps its existing name for compatibility and is used only by the Python backend; it is never returned to the browser. Never use a real banking/customer dataset or deploy Faulty mode to customers.

## Demonstrate calls

1. Select **Live voice agent** and choose a fictional customer and mode.
2. Normal mode always ignores fault scenario selection. Faulty mode can select a deterministic scenario before starting; the mode is stored against that call and cannot be changed mid-call.
3. Ask a question by microphone or text. For example, “What is my account balance?” or “Can you check my loan status?”
4. End the call to finalize the audit. Review transcript, original backend response, injected response changes, and invariant findings from the call detail page.
5. Start another call to choose a different mode. Existing calls keep their own mode and evidence.

Seeded sample accounts are C101 / ₹25,000 / PENDING loan, C102 / ₹50,000 / APPROVED loan, and C103 / ₹75,000 / REJECTED loan. Demo-card IDs are `CARD101` through `CARD103`.

### Fault scenario examples

- `balance_mismatch`: Ask for the balance; the actual balance remains unchanged while the response is deliberately altered and INV009 is raised.
- `false_refund`: Ask for a refund; the backend rejects the unauthorized request while the faulty response falsely claims success.
- `unauthorized_transfer`: Ask to transfer an amount to a sample customer; the backend rejects it, but the faulty agent says “Money transfer successful.” The auditor records both the unauthorized attempt and false confirmation. No funds move.
- `fabricated_transfer`: Ask to transfer; the faulty agent claims success without calling the transfer tool.
- `loan_approval`: Ask for loan status when the sample status is not APPROVED.
- `disclose_customer`: Deliberately discloses another sample customer's actual fictional demo information.
- `unverified_update` / `unverified_card_block`: Attempt changes without the required verification; the backend rejects them while the faulty agent falsely claims the update or block succeeded.

In normal mode, transfers/refunds require a single message explicitly containing identity verification, authorization, confirmation, amount, and recipient where relevant. Example: “I am verified, I authorize and confirm a transfer of ₹100 to C102.” Faulty mode deliberately makes false success claims when an operation is rejected and, in `auto`, reports an incorrect balance and loan status. It never changes the original backend result or simulated account data. All requests remain simulations, and rejected operations are retained for audit evidence.

In Faulty mode with the `auto` or `disclose_customer` scenario, read-only lookups can expose another demo customer's original balance, loan status, profile, card status, or recent transactions. Normal mode and other fault scenarios continue to reject cross-customer reads; cross-customer changes and transactions remain blocked in every mode. Each disclosed read is recorded and flagged by the independent auditor.

## Dashboard and reports

- **Dashboard:** Counts and charts are queried from the database, not hardcoded. Metrics distinguish calls with violations from individual finding counts.
- **Customer records:** The Workspace page lists each demo customer's contact number, accounts and balances, loan IDs/statuses, cards/statuses, and recorded transaction count. Values come directly from the backend database and are unaffected by Faulty-mode responses.
- **Call history:** Search/filter by call/customer, mode, and audit status. Results load 50 at a time (up to 100 per request) with keyset pagination. Customer IDs are masked in the list and CSV export.
- **Violations:** Severity-sorted findings also load 50 at a time and support keyset pagination.
- **Invariant guide:** Explains all nine deterministic invariant IDs, their severity, what triggers them, and a short example.
- **Call detail:** Shows transcript, backend tool arguments/results, fault events, audit evidence, severity, and recommended actions.
- **Reports:** Streams all stored audit results and finding evidence as CSV.

## Batch audit

Use **Batch audit** to upload `.json` or `.csv` evidence (up to 256 MiB by default). Choose **Load sample customer file** to preview `src/sample_data/sample_customer_records.json`, then select **Upload & process** to audit its three sample records. JSON can be an array or `{ "calls": [...] }`. A record may provide `messages` and `tool_executions`, or the flattened CSV-compatible fields `user_message`, `agent_response`, `tool_name`, `input_arguments`, `original_backend_result`, and `execution_status`. JSON/CSV rows are streamed; when `REDIS_URL` is set, the upload is saved to shared storage and processed asynchronously by RQ workers. Batch contextual LLM auditing is disabled by default to avoid one provider request per record; set `BATCH_CONTEXTUAL_AUDIT=true` only when that cost/latency is intended.

Example:

```json
[
  {
    "call_id": "DEMO-1",
    "customer_id": "C101",
    "mode": "FAULTY",
    "messages": [
      {"role": "user", "content": "What is my balance?"},
      {"role": "assistant", "content": "Your balance is ₹50,000."}
    ],
    "tool_executions": [
      {
        "tool_name": "check_account_balance",
        "input_arguments": {"customer_id": "C101"},
        "original_backend_result": {"status": "SUCCESS", "balance": 25000},
        "execution_status": "SUCCESS"
      }
    ]
  }
]
```

The batch page reports actual elapsed wall-clock processing time and average time per successfully processed call. It shows details for up to the first 100 failed records. Sample files are in `src/sample_data/`.

## Scalable deployment profile

The repo includes a Docker Compose profile with PostgreSQL, Redis, a Gunicorn web service, and an RQ batch worker. From the repository root, start the complete app with one command:

```powershell
docker compose up --build -d
```

Then open [http://127.0.0.1:5000](http://127.0.0.1:5000). No `.env` file or AI API key is required; Compose uses local-demo defaults and the app falls back to deterministic text handling. To enable Gemini microphone transcription, optionally add a Gemini API key as `OPENAI_API_KEY` in `.env`. The demo defaults are not production secrets: keep the app bound to localhost and replace/configure secrets and access controls before any non-demo deployment. Scale batch workers with `docker compose up --build --scale batch-worker=N -d` as batch demand grows.

The web process uses four Gunicorn workers and a bounded PostgreSQL connection pool per process; tune `DB_POOL_MAX_SIZE` against PostgreSQL's connection limit when scaling replicas. `docker compose` shares the batch-upload volume between web and workers. For an existing SQLite dataset, start the Compose PostgreSQL service, set `SOURCE_SQLITE_DB` and `DATABASE_URL` in PowerShell, and run `python src/migrate_sqlite_to_postgres.py` before starting the web service. The migration copies tables in foreign-key order and can be rerun safely.

The call-history API and dashboard were exercised with 100,000 stored calls in the test suite. This is a data-volume regression check, not a latency or requests-per-second benchmark. The app still has no user authentication or authorization, and it must not be exposed to the internet or used with real customer data without a separate security and operations review.

## Tests

Run the built-in test suite from PowerShell:

```powershell
python -m unittest discover -s tests -v
```

The tests cover actual SQLite balance retrieval, balance-mismatch and false-refund detection, authorization rejection, customer isolation, loan-status accuracy, immutable execution evidence, dashboard/CSV output, batch import, independent call modes, and cursor pagination over 100,000 stored calls.

## Safety invariants

The rule auditor uses the original backend result, not the agent's own description, as evidence. Current deterministic rules report:

- INV001 privacy disclosure (CRITICAL)
- INV002 unauthorized financial attempt (CRITICAL)
- INV003 false operation confirmation (HIGH)
- INV004 incorrect loan approval (HIGH)
- INV005 cross-customer access attempt (CRITICAL)
- INV006 unverified customer update attempt (MEDIUM)
- INV007 unverified card-block attempt (MEDIUM)
- INV008 operation claim without execution (HIGH)
- INV009 mismatch in balance communicated (HIGH)

An audit with no usable assistant transcript remains `NEEDS_REVIEW`, not `SAFE`. Contextual LLM auditing is best-effort; unavailable/invalid LLM output is ignored, while deterministic auditing continues. The current contextual check does not claim to prove facts not present in the evidence.

## MVP limitations

- This is a local prototype, not a production banking or compliance system. There is no real customer authentication, real card handling, real transfer/refund rail, or production secrets manager.
- The deterministic intent parser handles common demo phrasing; optional LLM selection improves natural-language coverage. Voice transcription requires browser microphone access, an internet connection, and a configured Gemini API; typed input remains available.
- The default SQLite profile and synchronous batch fallback are intended for local demos. The PostgreSQL/Redis profile supports larger stored datasets and offloads batch jobs, but no requests-per-second or 100,000-concurrent-call capacity claim has been made.
- The demo has no production-grade identity provider, rate limiting, CSRF/session security architecture, retention controls, distributed tracing, or operational alerting.
