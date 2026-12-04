# SUBMISSION

**Submission Header:** 4. AI Voice Agent Safety & Invariant Verification
**Candidate Name:** Magesh Gumar M.
**Institution & Roll Identifier:** College of Engineering Guindy, Anna University | 2023103612
**GitHub Repository Link:** https://github.com/Mageshgumar/Yubi-Challenge-VoiceGuard.git
**Target Commit Hash:** 8b4c25274e36446686a793de01ce7ba0633d74a9

## 1. Problem Definition

Banking voice agents can disclose customer data, invent account facts, or claim operations succeeded without evidence. VoiceGuard simulates these failures with fictional data and audits conversations against recorded backend results. It is not a banking or identity-verification system.

## 2. Solution Approach with Use Case

1. Select a demo customer and NORMAL or FAULTY mode; ask by text or microphone.
2. Intent matching or an optional LLM selects a tool; the backend records read results or simulated operations.
3. End the call to audit it, then review the transcript, evidence, findings, dashboard, or export.
4. Preview and upload sample JSON or a CSV/JSON batch to review processing results.

Backend evidence and deterministic rules are authoritative; LLMs assist language handling only. Faulty mode injects demo failures. PostgreSQL/Redis support scaling; SQLite keeps local setup simple. Run the Docker deployment with `docker compose up --build -d`; test with `python -m unittest discover -s tests -v`.

## 3. User Interface Design

The browser UI provides a dashboard, voice agent, customer records, call history, violations, invariant guide, batch preview/audit, and reports. Data is fictional.

## 4. System Architecture & Technical Approach

Flask exposes pages and APIs. `agent.py` selects tools; `database.py` provides SQLite or pooled PostgreSQL; `auditor.py` checks persisted messages and original results; `batch_service.py` streams CSV/JSON. Redis/RQ can queue batch work.

Balance claims are checked against successful backend results (tolerance ₹0.009); loan claims against stored status. Normal-mode financial operations require verification, authorization, and confirmation. History uses keyset cursors; batch parsing streams rows. Demo balances use floating point, unsuitable for real accounting.

## 5. Invariants, Concurrency & Edge Conditions

INV001–INV009 cover disclosure, unauthorized financial attempts, false transaction confirmation, loan mismatch, cross-customer access, unverified updates/card blocks, unsupported operation claims/IDs, and balance mismatch. Tool-execution evidence is immutable; missing assistant evidence yields NEEDS_REVIEW, not SAFE.

The 40-test suite covers isolation, rejected/duplicate operations, false claims, invalid cursors, provider errors, batch input, and 100,000-call traversal. Faulty cross-customer reads are deliberate and audited. No production latency or concurrent-operation guarantee is claimed.

## 6. Empirical Benchmarks & Performance Metrics

The 100,000-call test verifies cursor traversal, non-overlapping pages, final-page size, and dashboard totals; page sizes default/max to 50/100. All 40 tests passed. Sample batch: 3 SAFE, 0 violations/reviews/failures.

An optional HTTP benchmark used 100,000 temporary SQLite rows, 100 sequential requests and 200 requests with 10 workers per endpoint. In the pinned Docker image on WSL2 x86_64 (Linux 6.6.87.2), Python 3.13.18, SQLite 3.46.1, and 12 visible logical CPUs, call history measured 67.38 RPS sequential (p50 11.45 ms, p95 26.05 ms) and 22.78 RPS concurrent (p50 455.88 ms, p95 722.84 ms). Dashboard measured 3.80 RPS sequential (p50 236.69 ms, p95 360.55 ms) and 19.51 RPS concurrent (p50 490.07 ms, p95 695.86 ms). This is one local loopback Werkzeug/SQLite run, not a production or PostgreSQL capacity result; no confidence intervals or 100,000-concurrent-call capacity are claimed. PostgreSQL/Redis integration performance was not measured.

## 7. Trade-Off Analysis & Scalability Limits

Keyset pagination avoids deep offsets; streaming bounds batch memory but records are audited individually. Contextual batch LLM checks default off to limit cost/latency. At 10× data (~1M calls), dashboard aggregates, database I/O/pool capacity, and audit work are likely bottlenecks (projection only). Next: query-plan/load tests, cached aggregates, justified retention/partitioning, and measured pool/worker tuning.

## 8. AI Assistance Audit Log (Mandatory)

Development used GitHub Copilot in VS Code; runtime optionally uses Gemini for language/tool handling and speech transcription. Deterministic audits do not rely on an LLM for financial facts.

During testing, Faulty mode sometimes gave incorrect information when asked about another demo customer's account. For example, it said C103 had ₹100,000 balance instead of ₹75,000 and gave the wrong loan status. I traced the problem to the faulty-response logic, updated it to use the requested customer's real account details, and added tests for C102 and C103. Faulty mode still deliberately gives incorrect information about the caller's own account in the relevant demo scenarios.
