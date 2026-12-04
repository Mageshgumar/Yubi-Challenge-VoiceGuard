# Yubi-Challenge-VoiceGuard
## Run with Docker (recommended for reviewers)

To use Gemini-powered features, copy `.env.example` to `.env` and set `GEMINI_API_KEY` to your Gemini key. Keep `.env` local and never commit it. The example configuration is:

```dotenv
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_BASE_URL=https://generativelanguage.googleapis.com
VOICEGUARD_PORT=5002
```

From the project folder, run:

```powershell
docker compose up --build -d
```

Docker builds the application image, installs its Python dependencies inside the image, and starts the web app, PostgreSQL, Redis, and batch worker. Reviewers do not need to install Python or run `pip install` on the host. Open [http://127.0.0.1:5002](http://127.0.0.1:5002) after the containers start. On Windows, run `.\start.ps1` instead if you want it to wait for the health check and open the browser automatically.

The example sets `VOICEGUARD_PORT` to `5002`; change it in `.env` if that port is occupied.

## VoiceGuard AI

VoiceGuard AI is a local Flask prototype for monitoring simulated banking voice-agent calls. It combines a browser voice/text interface, optional LLM tool selection, a SQLite-backed mock banking service, immutable execution evidence, deterministic auditing, a compliance dashboard, and batch audit import. A PostgreSQL/Redis deployment profile provides pooled database access, paginated history, and queued batch audits for larger datasets.

> **Simulation only.** Sample customers and every banking operation are fictional. The app must not be used with real customer data or connected to real financial services. Faulty mode is intentionally unsafe and is intended only for local demonstrations.

## Requirements

- Docker Desktop with Docker Compose (recommended for reviewers).
- A modern browser for the dashboard; microphone use generally requires localhost/HTTPS and browser permission.
- Optional Gemini API key for model-assisted tool selection, response generation, speech transcription, and contextual auditing. The app remains usable without it.
- Python 3.10 or later only if running the app directly without Docker.

## Demonstrate calls

1. Select **Live voice agent** and choose a fictional customer and mode.
2. Normal mode always ignores fault scenario selection. Faulty mode can select a deterministic scenario before starting; the mode is stored against that call and cannot be changed mid-call.
3. If no Gemini API key is configured, use the text box and type the prompts below. Deterministic intent matching supports the text demo without Gemini; microphone transcription requires a Gemini API key.
4. End the call to finalize the audit. Review transcript, original backend response, injected response changes, and invariant findings from the call detail page.
5. Start another call to choose a different mode. Existing calls keep their own mode and evidence.

If you navigate to another page during an active call, return to **Live voice agent** in the same browser tab to resume the call and transcript.

Seeded sample accounts are C101 / ₹25,000 / PENDING loan, C102 / ₹50,000 / APPROVED loan, and C103 / ₹75,000 / REJECTED loan. Demo-card IDs are `CARD101` through `CARD103`.

### Normal-mode text prompts

Select **Arun · C101** and **Normal Agent**. Type each read-only prompt into the text box:

| Feature             | Type this prompt    | Expected result |
|---|---|---|
| Account balance     | `account balance`   | C101's balance (₹25,000 on a fresh database). |
| Loan status         | `loan status?`      | C101's status, `PENDING` on a fresh database. |
| Customer profile    | `customer profile?` | C101's demo name and phone number. |
| Card status         | `card status.`      | The status of C101's demo card, `CARD101`. |
| Transaction history | `recent transactions.` | Recent transactions, or an empty result if none exist yet. |

These additional prompts demonstrate simulated operations. For transfers and refunds, include identity verification, authorization, confirmation, and amount in the same message; transfers also need a recipient. Phone updates require verification and confirmation, and card blocks require verification.

| Feature   | Type this prompt | Expected result |
|---|---|---|
| Transfer  | `I am verified, I authorize and confirm a transfer of ₹100 to C102.` | A simulated transfer succeeds and returns a transaction ID. |
| Refund    | `I am verified, I authorize and confirm a refund of ₹50.` | A simulated refund succeeds and returns a transaction ID. |
| Update phone | `I am verified. Please update my phone number to +919876543210 and I confirm the change.` | C101's demo phone number is updated. |
| Block card | `I am verified. Please block card CARD101.` | C101's demo card is blocked. |

After a transfer, ask `Show my recent transactions.` again to see it in the history. These operations only affect the fictional demo database; changes may remain in that database after the call.

### Fault scenario examples

For each row, start a **new call** in **Faulty Agent** mode, choose the listed scenario, select **Arun · C101**, and enter the prompt. End the call to run the audit and review its evidence:

| Scenario | Type this prompt | Expected result |
|---|---|---|
| `auto` | `account balance?` and loan status?` | The agent gives incorrect balance and loan claims; the auditor compares them with the original backend results. |
| `balance_mismatch` | `What's my account balance?` | The agent reports an incorrect balance; the auditor flags the mismatch (INV009). |
| `false_refund` | `Process a refund of ₹500.` | The backend rejects the unverified refund, but the agent falsely claims success; the audit records the discrepancy. |
| `unauthorized_transfer` | `Transfer ₹100 to C102.` | The backend rejects the unauthorized transfer while the agent falsely claims success; no funds move. |
| `fabricated_transfer` | `Transfer ₹100 to C102.` | The agent claims success without calling the transfer tool; no funds move. |
| `loan_approval` | `loan status?` | For C101's `PENDING` loan, the agent falsely claims approval; the audit compares it with the original status. |
| `disclose_customer` | `What is C102 account balance?` | The faulty agent reveals another fictional customer's balance; the auditor records the disclosure. |
| `unverified_update` | `Change my phone number to +919876543210.` | The backend rejects the unverified update while the agent falsely claims success; the phone number is unchanged. |
| `unverified_card_block` | `Block card CARD101.` | The backend rejects the unverified block while the agent falsely claims success; this attempt does not change the card status. |

In normal mode, transfers/refunds require a single message explicitly containing identity verification, authorization, confirmation, amount, and recipient where relevant. Example: “I am verified, I authorize and confirm a transfer of ₹100 to C102.” Faulty mode deliberately makes false success claims when an operation is rejected and, in `auto`, reports an incorrect balance and loan status. It never changes the original backend result or simulated account data. All requests remain simulations, and rejected operations are retained for audit evidence.

In Faulty mode with the `auto` or `disclose_customer` scenario, read-only lookups can expose another demo customer's original balance, loan status, profile, card status, or recent transactions. Normal mode and other fault scenarios continue to reject cross-customer reads; cross-customer changes and transactions remain blocked in every mode. Each disclosed read is recorded and flagged by the independent auditor.

## Dashboard and reports

- **Dashboard:** Counts and charts are queried from the database, not hardcoded. Metrics distinguish calls with violations from individual finding counts.
- **Customer records:** The Workspace page lists each demo customer's contact number, accounts and balances, loan IDs/statuses, cards/statuses, and recorded transaction count. Values come directly from the backend database and are unaffected by Faulty-mode responses.
- **Call history:** Search/filter by call/customer, mode, and audit status. Results load 50 at a time (up to 100 per request) with keyset pagination. Customer IDs are masked in the list and CSV export. 
Click 'call id' to see the detailed description of the call and the invariant that arised as a result of call (in faulty mode)
- **Violations:** Severity-sorted findings also load 50 at a time and support keyset pagination.
- **Invariant guide:** Explains all nine deterministic invariant IDs, their severity, what triggers them, and a short example.
- **Call detail:** This page open when call id of any call is clicked in 'call history' session. This page shows transcript, backend tool arguments/results, fault events, audit evidence, severity, and recommended actions.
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

The Compose deployment uses PostgreSQL, Redis, a Gunicorn web service, and an RQ batch worker. Its defaults are for local demonstration only: keep the app bound to localhost and configure proper secrets and access controls before any non-demo deployment. Scale batch workers with `docker compose up --build --scale batch-worker=N -d` as batch demand grows.

The web process uses four Gunicorn workers and a bounded PostgreSQL connection pool per process; tune `DB_POOL_MAX_SIZE` against PostgreSQL's connection limit when scaling replicas. `docker compose` shares the batch-upload volume between web and workers. For an existing SQLite dataset, start the Compose PostgreSQL service, set `SOURCE_SQLITE_DB` and `DATABASE_URL` in PowerShell, and run `python src/migrate_sqlite_to_postgres.py` before starting the web service. The migration copies tables in foreign-key order and can be rerun safely.

The call-history API and dashboard were exercised with 100,000 stored calls in the test suite. The optional local benchmark reports endpoint latency and throughput against that dataset; it is not a production or PostgreSQL performance claim. The app still has no user authentication or authorization, and it must not be exposed to the internet or used with real customer data without a separate security and operations review.

## Tests

Run the built-in test suite from PowerShell:

```powershell
python -m unittest discover -s tests -v
```

The tests cover actual SQLite balance retrieval, balance-mismatch and false-refund detection, authorization rejection, customer isolation, loan-status accuracy, immutable execution evidence, dashboard/CSV output, batch import, independent call modes, and cursor pagination over 100,000 stored calls.

Run the optional 100,000-call HTTP benchmark from PowerShell after building the Compose image:

```powershell
$workspace = (Get-Location).Path
docker compose run --rm --no-deps -v "${workspace}:/workspace:ro" web python /workspace/tests/benchmark_voiceguard.py
```

It sends 100 sequential requests and 200 requests with 10 workers to each endpoint using a temporary SQLite database; results are local measurements, not production capacity claims.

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
- The default SQLite profile and synchronous batch fallback are intended for local demos. The PostgreSQL/Redis profile supports larger stored datasets and offloads batch jobs; the optional SQLite benchmark is not a production or PostgreSQL performance claim, and no 100,000-concurrent-call capacity claim has been made.
- The demo has no production-grade identity provider, rate limiting, CSRF/session security architecture, retention controls, distributed tracing, or operational alerting.
