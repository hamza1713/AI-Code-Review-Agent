# AI Code Review Agent: Project Report

> Historical snapshot. The original PDF and dated claims describe an earlier build. Use the [current evidence register](../docs/RELEASE_EVIDENCE.md) for verification defaults, storage and release decisions.

| | |
| :--- | :--- |
| **Report date** | 2026-12-01 |
| **Repository** | `hamza1713/AI-Code-Review-Agent` (public on GitHub) |
| **Version** | 3.0.0 (`pyproject.toml`) |
| **Commit reviewed** | `6c69d0d` on `feat/model-fallback`, the same tree as `origin/main` merge `ac4f4ac` (PR #4) |
| **Owner** | Hamza Ali |
| **Method** | I read the code, git history (52 commits, 2026-08-25 to 2026-12-01), configs, CI runs and docs, then ran the test suite, linters, type checker and frontend build on this machine. Anything I could not verify is marked `[ASSUMPTION]`. |

> **Update, 2026-12-03 (`main` `56d4b42`).** The report below is the 2026-12-01 snapshot. PRs #6–#9 have since closed several gaps it lists:
> - **GA default model:** `gemini/gemini-3.8-flash`, now consistent across code and docs (risk #7).
> - **Enforced eval gates in CI:** a prediction-drift gate now, and an owner-threshold quality gate once labels exist (CI/CD row; roadmap item 1, tooling side).
> - **CD:** a tag-triggered, signed, digest-pinned GHCR release with a release record bound to the registry digest and no auto-deploy (roadmap item 10).
> - **Monitoring and backups:** a Prometheus endpoint, alert rules with CI tests, an optional monitoring compose stack, and an encrypted off-host backup script (Monitoring and Backups rows).
>
> Still open:
> - measured quality (labels have not been collected);
> - a real deployment and pilot;
> - a first real release run;
> - identity and tenancy, legal documents, and go-to-market.
>
> `AGENTS.md` / `reports/HANDOFF_CONTEXT.md` hold the current state and next tasks.

---

## 1. Executive Summary

AI Code Review Agent is a self-hosted service that reviews pull requests and diffs. It runs deterministic static analysis first (regex SAST, a Python AST taint scanner, Bandit, Ruff, Semgrep, a supply-chain scanner, Trojan Source detection, custom governance rules). Then it runs a bounded LLM "crew" (Gemini by default; OpenAI, Anthropic, Groq and Ollama also work) and reconciles everything into findings tied to a file, line, rule/CWE and fix. You can use it through a React web workbench, a CLI, a GitHub Action that uploads SARIF, GitHub/GitLab/Bitbucket webhooks with PR slash commands, and an MCP server. The engineering is mature for a 3-month solo project: about 33.7k lines of Python, 822 test functions (803 passed and 5 skipped locally, and CI on main is green across Python 3.10–3.13), a hardened Docker/Caddy deployment, and release-gate tooling. It is **not yet a commercial product**. Nobody has measured its real-world review quality, it runs on a single node with a shared operator token, and it has no signup, billing, GitHub App installation flow or legal documents.

---

## 2. Problem & Solution

**Problem.** AI coding assistants write code that looks clean and passes linters but can still contain security defects. Examples include SQL injection, plaintext password checks, hallucinated ("slopsquatted") dependencies, unawaited async auth checks and invisible Unicode (Trojan Source) tricks. Generic LLM reviewers tend to be noisy and unverifiable: they produce prose opinions without a stable link to evidence, so teams stop trusting them. (Source: `README.md` Overview. The framing is the author's.)

**Who has it.** `[ASSUMPTION]` The likely users are:
- Engineering teams that use AI coding assistants heavily and want a security-focused second reviewer on every PR.
- AppSec and platform teams that need auditable, SARIF-compatible output and control over where code is sent, for example by self-hosting and choosing the model provider.
- Regulated or security-conscious organisations that cannot send code to a SaaS reviewer.

**How it solves it** (verified in code):
1. **Evidence before opinion.** Deterministic scanners run first. Their results are given to the LLM as grounded context, and a deterministic reconciler (`src/code_review_agent/synthesis/reconciler.py`) deduplicates and scores the findings, so the verdict does not depend on free-form LLM text.
2. **Publication policy.** `src/code_review_agent/review_policy.py` withholds findings that are ungrounded, duplicated, not actionable, suppressed, on probation or from incomplete analysis. If analysis fails, the result can never be `APPROVE`.
3. **Advisory by default.** The service only posts `COMMENT` reviews. Posting, auto-remediation and sandboxed test execution are all off by default.
4. **A trust loop.** Developer feedback (`/fp`, `/confirm`, reactions), human audit sampling, a circuit breaker that puts noisy rules on probation, and a blind labeling workbench (two reviewers plus an adjudicator) are meant to measure and improve precision over time.

---

## 3. What Has Been Built

Legend: ✅ Complete (implemented and tested) · 🟡 Partial (works, with stated gaps, or experimental/off by default) · ❌ Not started

### Analysis engines

| Feature | Status | Evidence / notes |
| :--- | :--- | :--- |
| Regex SAST patterns (SQLi, secrets, plaintext passwords, …) | ✅ | `src/code_review_agent/tools/sast_scanner.py`, `tests/test_pattern_scanner.py`. Heuristic by design. |
| Python AST security scanner (constant folding, variable indirection, taint) | ✅ | `src/code_review_agent/tools/ast_security_scanner.py` (1,770 lines), `tests/test_ast_constant_folding.py` |
| Bandit / Ruff / Semgrep runners | ✅ | `tools/bandit_runner.py`, `tools/ruff_tool.py`, `tools/semgrep_runner.py`. Semgrep is optional and needs the binary. |
| AI-era defect detectors (unawaited coroutine, blocking I/O in async, hollow stubs, contract drift) | ✅ | `tools/ai_code_detectors.py` |
| Supply-chain scanner (slopsquatting / typosquatting) | ✅ | `tools/supply_chain_scanner.py`, `tests/test_supply_chain_scanner.py` |
| Trojan Source stripping + canary tags against prompt injection | ✅ | `security/trojan_source.py`, `tests/test_trojan_source_and_canary.py` |
| Governance rules from `.code-review.yaml` | ✅ | `governance/rules_engine.py`, `tests/test_rules_engine.py` |
| Tree-Sitter code graph (impacted callers, taint paths) for Python, TS/JS, Go, Java, Rust | ✅ | `context_engine/code_graph.py`, `tests/test_code_graph.py` |
| Semantic RAG context (hashing / Gemini / sentence-transformers embedders) | 🟡 | `context_engine/semantic/`. Off by default (`RAG_ENABLED=false`) and disabled for remote embeddings in production by the data policy. |
| Deep analysis for non-Python languages | 🟡 | Only regex SAST, governance rules and the graph apply. AST, Bandit, Ruff and test generation are Python-only (README "Known Limitations"). |

### Reasoning and synthesis

| Feature | Status | Evidence / notes |
| :--- | :--- | :--- |
| Multi-agent review "crew" with a bounded tool loop | ✅ | `crews/code_review_crew/crew.py` plus `config/agents.yaml` and `config/tasks.yaml`. This is a native implementation; CrewAI/LiteLLM are no longer dependencies (0 hits in `uv.lock`). |
| Native LLM providers (Gemini, OpenAI, Anthropic, Groq, Ollama) over raw HTTP | ✅ | `llm_factory.py`, `tests/test_native_providers.py` |
| Same-provider model fallback on 429/5xx (`LLM_FALLBACK_MODEL`) | ✅ | Latest work (PR #4). `llm_factory.py:424-531`, `tests/test_model_fallback.py` |
| Deterministic synthesis reconciler | ✅ | `synthesis/reconciler.py`, `tests/test_synthesis_reconciler.py` |
| Adversarial verifier (second-model critic) | 🟡 | `crews/code_review_crew/adversarial_verifier.py`. Opt-in (`REVIEW_ENABLE_ADVERSARIAL_VERIFIER=false`). |
| Ticket compliance (acceptance criteria vs diff) | 🟡 | `compliance/`. Opt-in (`REVIEW_ENABLE_TICKET_COMPLIANCE=false`). |
| Generated unit tests + sandboxed execution + self-healer | 🟡 | `tools/test_generator.py`, `sandbox/`. Experimental; forced off in production. CI runs the sandbox isolation tests (4 passed). |
| Auto-remediation (`/review apply`, commits a patch) | 🟡 | `remediator.py`. Hardened after audit items K1–K15, but `REVIEW_ENABLE_REMEDIATION=false` is hard-set in `Dockerfile` and `docker-compose.yml`, and it needs its own release gate. |

### Interfaces

| Feature | Status | Evidence / notes |
| :--- | :--- | :--- |
| FastAPI gateway: review, SSE stream, jobs, SARIF, suppressions, health, metrics | ✅ | `webhook_server.py` (40+ routes), `tests/test_api_review.py`, `tests/test_sarif_and_stream.py` |
| React 19 web workbench (input, pipeline progress, annotated code, threat radar, call graph, report) | ✅ | `frontend/src/`. Playwright: 28 passed / 14 skipped in CI (desktop + mobile). |
| Light/dark themes, URL hash views, Calibration and Labeling screens | ✅ | `frontend/src/hooks/useTheme.ts`, `useHashView.ts`, `components/CalibrationView.tsx`, `components/LabelingWorkbench.tsx` |
| CLI (`code-review-agent --file / --pr / --sarif / --doctor / --server`) | ✅ | `main.py:cli_main`, `run.py` |
| GitHub Action (composite) with SARIF upload; the repo dogfoods it | ✅ | `action.yml`, `.github/workflows/ai-code-review.yml` (green on PR #4) |
| GitHub / GitLab / Bitbucket webhooks with signature/token checks | ✅ | `webhook_server.py:771,922,1031`, `platform/*_adapter.py`, `tests/test_platform_adapters.py` |
| PR bot slash commands (`/review`, `/fp`, `/describe`, `/improve`, `/ask`, `/audit`, `/learn`, …) | ✅ | `bot/command_router.py` (2,092 lines), `tests/test_bot_commands.py` |
| MCP server (8 tools over stdio) | ✅ | `mcp_server.py`. The `repo_root` traversal guard was added after audit item K17. |
| SARIF 2.1.0 export | ✅ | `sarif_exporter.py` |
| GitHub App installation flow (multi-org install, installation tokens) | ❌ | Only a PAT or `GITHUB_TOKEN` is used. No `installation_id` or JWT handling exists in `src/`. |

### Operations, trust and evaluation

| Feature | Status | Evidence / notes |
| :--- | :--- | :--- |
| Durable SQLite job queue (leases, heartbeats, cancel, reconcile, outbox for provider writes) | ✅ | `webhook_queue.py` (1,214 lines), `tests/test_webhook_queue.py`. CI recovery drill runs 100 queued jobs and 2 crash recoveries. |
| Operator bearer-token auth, HMAC webhooks, repo/host allowlist | ✅ | `gateway_security.py`, `access_policy.py`, `tests/test_gateway_security.py` |
| Credential-bound multi-tenancy | 🟡 | `tenancy.py`. Only the job queue and its routes are tenant-scoped. Calibration, suppressions, pilot and telemetry stores are shared (`docs/SCALING.md`). |
| Per-tenant secrets vault | 🟡 | `vault.py` is environment-backed with no encryption or rotation, and its own docstring says "It is not yet called by production code paths". |
| Calibration loop, audit sampling, rule circuit breaker | ✅ | `calibration/`, `tests/test_calibration_*.py`, `tests/test_phase2_tricorder_circuit_breaker.py` |
| Shadow mode / pilot controls (PAUSED / ADVISORY) | ✅ | `pilot.py`, `docs/PILOT_RUNBOOK.md` |
| Data-transfer policy that blocks model calls without operator approval in production | ✅ | `data_policy.py`, `docs/DATA_TRANSFER_POLICY.md` |
| Telemetry, latency and pilot-weekly metrics, OpenTelemetry/Langfuse tracing | ✅ / 🟡 | `observability/`. Langfuse export is disabled in production by policy. |
| Release gates and signed evidence record | ✅ | `release.py`, `scripts/record_gate.py`, `scripts/release_record.py`, `docs/RELEASE_GATES.md` |
| Synthetic scanner benchmark (14 cases, 100% P/R) | ✅ | `BENCHMARK_REPORT.md`. These are regression fixtures, **not** a quality study. |
| Public PR corpus v2 (20 dev + 100 held-out Flask PRs) and labeling/adjudication tooling | ✅ tooling / ❌ labels | `samples/evaluation/public-pr-v2/`, `eval/adjudication.py`. Human labels are still `UNREVIEWED`. |
| Measured real-world precision/recall | ❌ | README roadmap, Phase 3 (unchecked) |
| Distributed queue / horizontal scale | ❌ | `docs/SCALING.md` ("planned, not implemented") |
| Signup, billing, usage metering, landing page | ❌ | No code found (`grep` for stripe/billing/signup/oauth in `src`). |
| Privacy policy, Terms of Service, DPA | ❌ | No such documents in the repo. |

---

## 4. Technical Overview

### Tech stack

| Layer | Technology |
| :--- | :--- |
| Backend | Python 3.10–3.13 (dev pinned 3.12.5), FastAPI, Uvicorn, Pydantic v2, httpx, PyYAML, unidiff |
| Analysis | Ruff, Bandit, optional Semgrep, `tree-sitter` + `tree-sitter-language-pack` (<1.24) |
| LLM | Native HTTP clients for Gemini (default `gemini/gemini-3.1-flash-lite-preview`), OpenAI, Anthropic, Groq and Ollama; `google-genai` only for embeddings |
| Protocols | MCP (`mcp>=1.30,<2`), SARIF 2.1.0, Server-Sent Events |
| Storage | SQLite in WAL mode: one file for the queue, calibration, suppressions, pilot and telemetry |
| Frontend | React 19, TypeScript ~6.0, Vite 8, Tailwind 4, lucide-react, prismjs, react-markdown; oxlint; Playwright |
| Packaging | `uv` 0.11.32 with `uv.lock`; npm with `package-lock.json`; hatchling |
| Deploy | Multi-stage Dockerfile (node:22-alpine → python:3.12-slim, digest-pinned), Docker Compose plus Caddy (automatic TLS, security headers) |
| CI | GitHub Actions: Python matrix, static checks (ruff, mypy, pip-audit), gitleaks, sandbox + image + recovery drill, Windows/Linux path security, frontend build/lint/audit/e2e, release record |

### Architecture and data flow

```
Clients: Web UI · CLI · GitHub Action · Webhooks (GH/GL/BB) · MCP (stdio)
          │                     │                  │
          ▼                     │                  ▼
 FastAPI gateway (webhook_server.py)                (CLI/MCP call the engine directly)
   GatewaySecurityMiddleware: bearer token / tenant token, body-size and timeout limits
   Webhook HMAC/token verification, repo + host allowlist (access_policy.py)
          ▼
 SQLite job queue (webhook_queue.py): lease, heartbeat, outbox
          ▼
 Worker → isolated subprocess per review (review_worker.py, review_executor.py)
          ▼
 PRCodeReviewFlow (main.py) / review_service.py
   1. Ingestion: diff parsing, Trojan Source strip, canary wrapping
   2. Deterministic scans: SAST, AST, AI detectors, supply chain, governance, Bandit/Ruff/Semgrep
   3. Context: Tree-Sitter code graph (+ optional RAG)
   4. LLM crew (quality, security, synthesis) via LLMFactory, with an optional fallback model
   5. Optional: adversarial verifier, ticket compliance, sandboxed tests
   6. Synthesis reconciler → review_policy → publication (outbox)
          ▼
 Outputs: ReviewAPIResponse JSON · SARIF · advisory PR comments (opt-in) · telemetry/calibration rows
```

The UI receives progress events over SSE (`/api/review/stream`) through the stages `INGESTION → AST_PRESCAN → SECURITY_SCAN → LLM_REASONING → TEST_SANDBOX → SYNTHESIS`. If streaming fails, it falls back to polling `/jobs/{id}`.

### External services

| Service | Use | Required? |
| :--- | :--- | :--- |
| Google Gemini API | Default LLM and optional embeddings | Yes, for LLM reasoning (unless another provider is configured) |
| OpenAI / Anthropic / Groq / Ollama | Alternative LLM providers | Optional |
| GitHub / GitLab / Bitbucket APIs | Fetch PRs, post comments, receive webhooks | For PR workflows |
| Serper | Optional AppSec web search | Optional |
| Langfuse / OpenTelemetry | Tracing | Optional; Langfuse is disabled in production |

### Size

| Area | Size |
| :--- | :--- |
| `src/` | 112 Python files, ~33.7k lines |
| `tests/` | 80 files, ~16.9k lines, 822 test functions |
| `frontend/src/` | ~6.8k lines TS/TSX |
| `docs/` | 11 public docs plus 10 internal build/audit logs |

---

## 5. Development History

Reconstructed from `git log` (author dates). "Agent host session" commits are automatic checkpoints from AI coding tools, not functional milestones.

| Date | Milestone |
| :--- | :--- |
| 2026-08-25 | Initial commit, "AI Code Review Agent (Enterprise Edition)": multi-agent PR review, SAST fixes, performance work (LLM timeouts, AST caching, SQLite connection reuse) |
| 2026-08-30 – 08-31 | v2.0: animated inline annotations, live webhook hub, grounding rubric, LLM factory, benchmarks; 12-skill agent system and architecture docs |
| 2026-09-01 | AI evaluation framework (DeepEval, Langfuse, 12-case benchmark) |
| 2026-09-04 – 09-06 | Architecture remediation Phases 1–4; fast/slow test split (PR #1); launcher scripts; Render deployment (later retired) |
| 2026-09-08 – 09-09 | RAG, PR bot, team memory, ticket compliance, GitLab/Bitbucket support, benchmark engine; deterministic synthesis reconciler; AST constant folding; 100% recall on synthetic benchmark |
| 2026-09-13 | Benchmark claims aligned with checked-in evidence; scope clarified |
| 2026-09-23 | "Phase 0–5" enterprise platform; Phase 5 trust & safety (assertion integrity, worker heartbeat lease renewal, idempotent side effects) |
| 2026-10-01 | v2.5.0: production architecture, calibration engine, evaluation protocol v2 |
| 2026-10-05 | Internal security audit (`docs/internal/AUDIT_REPORT.md`) found K1–K17, mostly in remediation |
| 2026-10-24 | v3.0 "Zero-Trust AI-Era Code Review Agent" |
| 2026-10-30 | Phase 3: queue multi-tenancy, workspace quarantine ("ZDR"), dependency pruning (CrewAI/LiteLLM removed), public PR corpus v2; README screenshots |
| 2026-11-15 | M14–M16: all K1–K17 audit items closed; Tree-Sitter language-pack migration; docs sync |
| 2026-11-22 | CI hardening: pip-audit advisories fixed, LF corpus manifest hash enforced |
| 2026-11-27 | **PR #2**, "production gaps day 1": tenants bound to credentials (not `X-Tenant-ID`), read-only rule/latency/pilot metrics, human labeling + adjudication + Wilson intervals, light/dark UI with Calibration and Labeling views |
| 2026-11-28 – 11-29 | **PR #3**: patched high-severity Vite and source-map-js advisories; lockfile regenerated for npm 10 |
| 2026-11-30 – 12-01 | **PR #4**: explicit same-provider model fallback (`LLM_FALLBACK_MODEL`). Merged to `main` as `ac4f4ac`. CI green. |

---

## 6. Code Quality Assessment

### Test and check results (run on 2026-12-01)

| Check | Local result (Windows, Python 3.12.5, Node 24.12) | CI on `main` `ac4f4ac` |
| :--- | :--- | :--- |
| `pytest -o addopts='' tests/` (full suite incl. slow) | **803 passed, 5 skipped, 0 failed** (7m29s) | 804 passed, 4 skipped on 3.10, 3.11, 3.12 and 3.13 |
| Sandbox isolation tests (Docker) | not run locally | 4 passed |
| `ruff check src tests scripts` | All checks passed | pass |
| `mypy --ignore-missing-imports src/code_review_agent` | No issues in 112 files | pass |
| `pip-audit --strict` | not run locally | pass |
| Gitleaks | not run locally | pass |
| Frontend `tsc -b` / `oxlint --deny-warnings` | pass / pass | pass |
| Frontend `vite build` (into a scratch dir) | pass. Output hashes match the committed `frontend/dist`. One warning: the main chunk is 570 kB (169 kB gzip). | pass |
| Playwright e2e (desktop + mobile) | not run locally | 28 passed, 14 skipped |
| Recovery drill + image smoke test | not run locally | PASS |

### Assessment

- **Test coverage: strong.** The test-to-code ratio is about 1:2 by lines, and the tests cover security edge cases (path traversal, symlinks, tenant isolation, chaos/crash recovery, prompt injection). There is no line-coverage measurement (`pytest-cov` is not configured), so the exact percentage is unknown. Five or so tests are skipped because they depend on the platform or Docker.
- **Error handling: good and deliberately fail-closed.** If analysis is incomplete, the verdict cannot be `APPROVE` and comments are withheld. Production startup refuses to run with a weak operator token or a fallback model from a different provider. The outbox and reconciliation flow avoids posting the same comment twice.
- **Security: above average for the stage.** Operator tokens are compared in constant time (`hmac.compare_digest`), webhooks are HMAC-verified, repositories and hosts are allowlisted, request bodies are size- and time-limited, Trojan Source characters are stripped, the container is read-only and non-root with all capabilities dropped, images are pinned by digest, gitleaks and pip-audit/npm audit run in CI, and `.env` is gitignored and untracked. Weaknesses:
  - Access control is one shared operator token with no per-user identity, roles or SSO.
  - In-process rate limiting (`review_service.py:59`) resets on restart and is not shared between replicas.
  - Tenancy covers only the queue.
  - `vault.py` is not a real secrets manager.
  - `quarantine.py` "cryptographic shredding" overwrites files before deletion, which does not guarantee erasure on SSD or copy-on-write filesystems. Finding snippets containing source code are also stored in SQLite, so "zero code retention" covers temporary workspaces, not the database.
- **Performance:** Each review is an isolated subprocess with a 900 s deadline. The default concurrency is 2 and the queue capacity is 100. `docs/SCALING.md` estimates about 120 reviews per hour at a 60 s median, but this is an estimate, not a measurement. A deterministic dev-split run averaged 3.72 s per PR (`README.md`). Real LLM latency has not been measured at load.
- **Technical debt:**
  - Several very large modules: `bot/command_router.py` (2,092 lines), `ast_security_scanner.py` (1,770), `main.py` (1,637), `webhook_server.py` (1,460), `webhook_queue.py` (1,214).
  - The HTTP layer queries the queue's SQLite connection directly (`docs/SCALING.md`, step 1).
  - mypy does not check untyped function bodies.
  - The frontend main bundle is over 500 kB.
  - `frontend/dist` is committed and must be rebuilt by hand.
  - The git history contains AI-agent checkpoint commits.
  - The documentation is extensive and partly overlapping (README is 47 kB, plus 10 internal logs).
  - Naming suggests more than the code delivers ("Enterprise Edition", "Zero-Trust", "crew" with no CrewAI). The 2026-09-13 commit and the K16 audit item already toned this down; some remains.
- **Known bugs:** none open that I could reproduce. The internal audit's K1–K17 are all marked resolved with regression tests. There are minor warnings: a Starlette deprecation warning (`httpx` with `TestClient`) and the Vite chunk-size warning.

---

## 7. Production Readiness

### Estimate: **~55% overall**

- **~75% ready** for its intended first deployment: one team, self-hosted, advisory comments only, on an allowlisted set of repositories. The deployment, release gates, backups and runbooks exist. What is missing is a real deployment, monitoring wiring and measured quality.
- **~30–35% ready** as a commercial multi-customer SaaS. That would need identity, billing, tenancy across all stores, horizontal scale, legal documents and a GitHub App.

The score is high on engineering hygiene and low on what has been demonstrated in production. There is no evidence of a live production deployment, no measured precision, and no customer-facing layer.

### Checklist

| Area | Status | What exists | Gap | Effort |
| :--- | :--- | :--- | :--- | :--- |
| Hosting / deployment | 🟡 | Hardened `Dockerfile`, `docker-compose.yml` with Caddy TLS, fail-fast required env vars | No evidence of a live deployment; no image registry publish step; no IaC (Terraform etc.) | M (2–4 days) |
| CI/CD | 🟡 | Comprehensive CI with gate evidence and a release record that awaits operator approval | No CD: nothing builds and pushes the image to a registry or deploys it; local `main` is stale | S–M (1–3 days) |
| Monitoring & logging | 🟡 | Structured logs, `/health/*`, `/metrics`, alert codes, OTel hooks; alert thresholds written in `docs/OPERATIONS.md` | No alerting stack wired up (Prometheus/Grafana/uptime/pager); no error tracking (e.g. Sentry) | M (2–3 days) |
| Backups | 🟡 | `review-db backup/restore` using SQLite's online backup with integrity checks; restore drill in CI | Off-host, encrypted, scheduled backups are left to the operator; no cron or automation shipped | S (1 day) |
| Scalability | ❌ / 🟡 | Single node, bounded concurrency, back-pressure (503 when full) | Postgres queue, shared rate limiting, separate workers (`docs/SCALING.md` steps 1–5) | L (2–3 weeks) |
| Security hardening | 🟡 | See section 6. Strong container, webhook and allowlist controls; audit closed | Per-user auth/RBAC/SSO, tenancy across all stores, real secrets manager, external pentest | L (2–4 weeks) |
| Legal: privacy policy, ToS, DPA, subprocessors | ❌ | `docs/DATA_TRANSFER_POLICY.md` (an operator approval mechanism, not a legal document) | Privacy policy, ToS, DPA, subprocessor list (LLM providers), retention schedule, automated retention deletion | M (3–5 days plus legal review) |
| Data compliance (GDPR, SOC 2) | ❌ | Data policy gate, audit trails | Automated retention/deletion, data-subject requests, SOC 2 controls (roadmap Phase 4) | L (months for SOC 2) |
| Documentation | ✅ | README, operations, secure operation, pilot runbook, release gates, scaling, labeling guide | Customer-facing docs site and API reference (FastAPI `/docs` exists but needs operator auth) | S–M |
| Quality evidence | ❌ | Labeling and adjudication tooling, corpus of 20 dev + 100 held-out PRs | Labels not done; no precision/recall/false-alarm numbers | M (about 2 reviewer-days for 20 PRs, then held-out) |

---

## 8. Go-to-Market Readiness

| Item | Status | Notes |
| :--- | :--- | :--- |
| Onboarding | 🟡 | Developer-grade: README, `--doctor`, operator token form in the UI, GitHub Action snippet. No guided signup, "Install on GitHub" button or repo picker. |
| GitHub App / Marketplace listing | ❌ | PAT-based only. A GitHub App is the standard install path for PR reviewers. |
| Payments / billing | ❌ | No Stripe or billing code, plans, metering or usage limits per customer. Telemetry has token and cost fields (`REVIEW_MODEL_PRICING_JSON`) that could feed metering. |
| Landing page | ❌ | The README is the only marketing surface. Screenshots exist in `docs/images/`. |
| Pricing model | ❌ | Not defined. `[ASSUMPTION]` Comparable tools charge per developer seat per month; a self-hosted or enterprise licence fits this product's strengths better. |
| Support | ❌ | No support channel, SLA, issue templates or status page. |
| Product analytics | ❌ | Operational telemetry exists (latency, acceptance and false-positive rates per rule), but no product analytics (activation, retention, funnel). |
| Proof of quality / case study | ❌ | The most important sales asset is missing: measured precision and false-alarm rate on real PRs. |
| Licence | ✅ | Apache-2.0. This allows an open-core model but also lets anyone self-host for free, which needs to be considered in pricing. |

---

## 9. Market Positioning

### Likely competitors and alternatives `[ASSUMPTION: market knowledge, not verified in this repo; the market changes quickly]`

| Category | Examples |
| :--- | :--- |
| AI PR reviewers (SaaS) | CodeRabbit, GitHub Copilot code review, Qodo Merge / PR-Agent (open source), Greptile, Graphite Diamond, Ellipsis, Sourcery, Bito |
| SAST / code quality platforms | Semgrep, Snyk Code, SonarQube / SonarCloud, GitHub CodeQL, DeepSource, Codacy |
| Supply-chain security | Socket.dev, Snyk Open Source, Dependabot |

### Unique value proposition

Points based on the code:
- **Deterministic evidence first, LLM second.** Every published finding is grounded, deduplicated and policy-filtered. A failed analysis is never approved.
- **Defects typical of AI-written code** in one tool: slopsquatting/typosquatting, unawaited async auth checks, hollow security stubs, Trojan Source, and cross-file contract drift.
- **Self-hosted, provider-agnostic, data-policy-gated.** It can run against a local Ollama model, and production refuses to send code to a model the operator has not approved.
- **A built-in measurement loop.** False-positive tracking per rule, a circuit breaker, blind dual labeling with kappa and Wilson intervals. Few competitors expose this.
- **Many integration surfaces:** web UI, CLI, Action with SARIF, three git platforms, and MCP for agentic IDEs.

### Where it is weaker

- **Real-world quality is unproven** (code-based: labels are `UNREVIEWED`). `[ASSUMPTION]` Established competitors publish customer adoption and have large review datasets.
- **Deep analysis is Python-first** (code-based). Competitors cover many languages deeply.
- **No GitHub App, SaaS onboarding or billing** (code-based). Competitors install in a couple of clicks.
- **Single-node scale and one shared operator token** (code-based).
- **Solo maintainer with no support organisation.** `[ASSUMPTION]` This is a buyer risk for enterprises.
- **Feature overlap.** The slash commands (`/describe`, `/improve`, `/ask`) are similar to open-source PR-Agent `[ASSUMPTION]`, so differentiation has to come from the deterministic and trust layers.

---

## 10. Gaps & Risks (ranked by severity)

| # | Severity | Type | Gap / risk | Impact on launch |
| :--- | :--- | :--- | :--- | :--- |
| 1 | Critical | Product | **No measured real-world precision or recall.** The 20 dev PRs are unlabeled, and the synthetic 100% scores are regression checks only. | The core claim ("fewer, trustworthy findings") is unproven, so it cannot be sold credibly. It also blocks the planned CI quality gate. |
| 2 | Critical | Business | **No customer-facing layer:** signup, GitHub App install, billing, landing page, pricing. | It cannot be sold as SaaS. A self-hosted pilot is still possible. |
| 3 | High | Technical/Security | **Identity and tenancy.** One shared operator token, no RBAC or SSO, tenant isolation only on the queue; `vault.py` is unused. | Multiple customers cannot safely share one deployment, so each customer needs a separate deployment. |
| 4 | High | Legal | **No privacy policy, ToS, DPA or subprocessor disclosure.** Customer source code is sent to third-party LLM providers. | It cannot be offered to companies, and data protection law exposes the owner to legal risk. |
| 5 | High | Ops | **Never deployed to production (no evidence); no alerting, CD or off-host backup automation.** | Operational problems would only show up in front of a customer. |
| 6 | Medium | Technical | **Single-node SQLite;** in-memory rate limiter. | Caps the service at about one team or org per deployment; no high availability. |
| 7 | Medium | Technical | **Default model is a preview model ID** (`gemini-3.1-flash-lite-preview`); review quality depends on provider changes. | Behaviour may drift or break when the preview is retired. Pin a GA model for production. |
| 8 | Medium | Product | **Deep analysis is Python-only.** | Limits the addressable market to Python-heavy teams at launch. |
| 9 | Low | Technical | Large modules, committed `frontend/dist`, 570 kB bundle, some overclaiming in naming and docs. | Slows maintenance and can confuse buyers and new contributors. |
| 10 | Low | Business | Apache-2.0 licence on all code, maintained by one person. | Anyone can self-host it for free, and buyers may see it as fragile. Decide on open core versus a proprietary component. |

---

## 11. Recommended Roadmap

### Must-have before launch
1. **Label the 20 development PRs** with two reviewers plus an adjudicator (`docs/LABELING_GUIDE.md`). Publish precision, recall and clean-PR false-alarm rate with intervals, then gate CI on them. *(M, about 2–4 days of reviewer time)*
2. **Do a real pilot deployment** with the existing compose stack on one host: push the image to a registry pinned by digest, wire alerting for `/health/ready` and `/metrics`, and schedule off-host encrypted backups. Run shadow mode for 2 weeks on 1–3 real repos. *(M, about 1 week)*
3. **Pin a GA model** for production and record it in the data policy approval. *(S)*
4. **Write the legal basics:** privacy policy, ToS, DPA template, list of LLM subprocessors, retention schedule. *(M plus legal review)*
5. **Decide the go-to-market shape:** self-hosted licence (fits the current architecture, ship sooner) or SaaS (needs items 6–8 first). *(Owner decision)*

### Should-have soon after
6. **GitHub App** with installation tokens, a webhook per installation and a repo picker, replacing the PAT. *(L, 1–2 weeks)*
7. **Per-user identity:** OIDC/SSO login, roles (operator, reviewer, viewer), per-tenant API keys; tenant-scope the calibration, suppression, pilot and telemetry stores. *(L, 2–3 weeks)*
8. **Billing and metering:** Stripe subscriptions, seat or usage metering from existing telemetry token counts, per-tenant quotas. *(M–L)*
9. **Landing page, docs site, support channel and status page.** *(M)*
10. **CD pipeline:** build, push and sign the image, then deploy after operator approval of the release record. *(S–M)*

### Nice-to-have
11. Postgres queue backend and separate worker processes (`docs/SCALING.md` steps 1–5). *(L)*
12. Deep analysis for TypeScript/JavaScript and Go (AST rules comparable to the Python scanner). *(L)*
13. Enable remediation and sandboxed tests in production after their own release gates. *(M each)*
14. Refactor the largest modules (`command_router.py`, `main.py`, `webhook_server.py`) and code-split the frontend bundle. *(M)*
15. SOC 2 readiness and automated retention deletion (roadmap Phase 4). *(L)*
