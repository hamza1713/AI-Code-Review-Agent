# HANDOFF_CONTEXT: AI Code Review Agent

> Written for an AI coding agent that has never seen this repo. First written against `ac4f4ac` on 2026-12-01; updated against `main` `56d4b42` (PRs #5–#9 merged) on 2026-12-03. `[ASSUMPTION]` marks anything not verified in code. All paths are relative to the repo root.

## 1. Project Purpose

A self-hosted, **advisory** PR and diff reviewer. It runs deterministic static analysis first (regex SAST, Python AST taint, Bandit, Ruff, Semgrep, supply-chain checks for slopsquatting and typosquatting, Trojan Source, `.code-review.yaml` governance rules, a Tree-Sitter code graph). Then a bounded LLM "crew" (native HTTP clients for Gemini by default, plus OpenAI, Anthropic, Groq and Ollama) reasons over that evidence. A deterministic reconciler and a publication policy turn the results into findings tied to file, line, rule/CWE and fix. The surfaces are a React workbench, CLI, GitHub Action (SARIF), GitHub/GitLab/Bitbucket webhooks with slash commands, and an MCP server. Target users are engineering and AppSec teams reviewing AI-written code who want verifiable, low-noise findings and control over where code goes. Core principle: **prefer deterministic evidence over model opinion; never block merges; fail closed.**

## 2. Tech Stack & Versions

| Area | Details |
| :--- | :--- |
| Python | `>=3.10,<3.14`; dev pinned to **3.12.5** (`.python-version`); Docker uses `python:3.12-slim` |
| Package manager | **uv 0.11.32** with `uv.lock` (CI uses `uv sync --locked`) |
| Backend | FastAPI, Uvicorn, Pydantic v2, httpx, PyYAML, unidiff, python-multipart, `mcp>=1.30,<2` |
| Analysis | ruff, bandit, `tree-sitter>=0.23`, `tree-sitter-language-pack>=1.20,<1.24`; Semgrep optional (external binary) |
| LLM | Own HTTP clients in `src/code_review_agent/llm_factory.py`; `google-genai` only for embeddings. **No CrewAI or LiteLLM** (they were removed even though the folder is still named `crews/`). Optional extras: `eval` (langfuse, jsonschema), `providers` (anthropic) |
| Dev tools | pytest ≥8, mypy ≥1.15, pip-audit, types-PyYAML, types-requests |
| Frontend | Node 22 in CI/Docker (works on 24.12 locally); React 19.2, TypeScript ~6.0, Vite 8.4, Tailwind 4.3, lucide-react, prismjs, react-markdown, react-dropzone; oxlint; Playwright 1.63 |
| Storage | One SQLite file (WAL) for the queue, calibration, suppressions, pilot and telemetry |
| Deploy | Multi-stage `Dockerfile` (digest-pinned), `docker-compose.yml` with Caddy TLS proxy (`deploy/Caddyfile`); optional `docker-compose.monitoring.yml` (Prometheus v3.16.0 + Alertmanager v0.35.1, digest-pinned) |
| Release | `.github/workflows/release.yml` on `v*` tags: reuses `ci.yml`, pushes the smoke-tested image to GHCR, cosign keyless signature, SPDX SBOM + build provenance |
| Default model | `gemini/gemini-3.8-flash` (GA), defined once as `config.DEFAULT_LLM_MODEL`; `tests/test_default_model_consistency.py` keeps `.env.example`, `action.yml`, README and `models.py` in sync |

## 3. Setup & Run Instructions

```bash
# install
uv sync --dev
npm --prefix frontend ci            # or install

# configure
cp .env.example .env                 # fill in values; never commit .env
```

**Env var names** (full annotated list in `.env.example`; names only):

- LLM: `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY`, `OLLAMA_BASE_URL`, `OLLAMA_HOST`, `LLM_MODEL`, `LLM_FALLBACK_MODEL`, `LLM_MAX_RETRIES`, `LLM_FALLBACK_COOLDOWN_SECONDS`, `LLM_REQUEST_TIMEOUT`, `MAX_TOKENS`, `SECONDARY_REVIEW_MODEL`, `SECURITY_REVIEW_MODEL`, `REVIEW_MODEL`, `EVAL_LLM_MODEL`, `REVIEW_PROVIDER_MODEL_ID`, `REVIEW_OLLAMA_MODEL_DIGEST`, `REVIEW_MODEL_PRICING_JSON`
- Platforms: `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, `BOT_GITHUB_LOGIN`, `GITLAB_TOKEN`, `GITLAB_BASE_URL`, `GITLAB_WEBHOOK_SECRET`, `BITBUCKET_TOKEN`, `BITBUCKET_USERNAME`, `BITBUCKET_APP_PASSWORD`, `BITBUCKET_WEBHOOK_SECRET`, `BOT_ALLOWED_ASSOCIATIONS`, `BOT_ALLOWED_USERS`, `BOT_BOT_USERNAMES`, `BOT_CLONE_REPO`
- Auth, tenancy, policy: `APP_ENV`, `REVIEW_API_TOKEN` (≥32 chars), `REVIEW_REQUIRE_AUTH`, `REVIEW_MULTI_TENANT`, `REVIEW_TENANT_TOKENS`, `REVIEW_ALLOWED_REPOSITORIES`, `REVIEW_ALLOWED_HOSTS`, `REVIEW_PUBLIC_URL`, `REVIEW_DATA_POLICY`
- Feature flags: `REVIEW_ENABLE_POSTING`, `REVIEW_POST_DETERMINISTIC_WHEN_MODEL_UNAVAILABLE`, `REVIEW_ALLOW_API_POSTING`, `REVIEW_ENABLE_REMEDIATION`, `REVIEW_ENABLE_EXPERIMENTAL_TESTS`, `REVIEW_ENABLE_ADVERSARIAL_VERIFIER`, `REVIEW_ENABLE_TICKET_COMPLIANCE`, `REVIEW_ENABLE_TEST_EVENTS`, `SHADOW_MODE`, `RAG_ENABLED`, `RAG_EMBEDDER`, `RAG_EMBEDDING_MODEL`, `RAG_EMBEDDING_DIM`, `RAG_REPO_ROOTS`, `ZERO_CODE_LOGGING`
- Queue and runtime: `QUEUE_DB_PATH`, `WEBHOOK_QUEUE_DB`, `QUEUE_POLL_INTERVAL`, `MAX_CONCURRENT_REVIEWS`, `MAX_QUEUE_CAPACITY`, `REVIEW_JOB_TIMEOUT`, `REVIEW_WORKER_DEADLINE`, `REVIEW_QUEUE_SLA_SECONDS`, `REVIEW_STATIC_DIR`, `QUARANTINE_DIR`, `TEAM_MEMORY_CACHE_DIR`, `REVIEW_EVENTS_FILE`
- Monitoring and backup: `REVIEW_BACKUP_MARKER_FILE`, `REVIEW_METRICS_TOKEN_FILE` and `REVIEW_ALERTMANAGER_CONFIG` (monitoring compose only), `BACKUP_AGE_RECIPIENT`, `BACKUP_OFFHOST_COMMAND`, `BACKUP_STAGING_DIR` (`scripts/backup_offhost.sh`, on the host)
- Sandbox: `REVIEW_SANDBOX_IMAGE`, `REVIEW_SANDBOX_CPUS`, `REVIEW_SANDBOX_MEMORY`, `REVIEW_SANDBOX_PIDS_LIMIT`
- Release and eval: `REVIEW_SOURCE_COMMIT`, `REVIEW_DEPLOYED_COMMIT`, `REVIEW_IMAGE_DIGEST`, `REVIEW_RELEASE_EVIDENCE_DIR`, `REVIEW_EVAL_CORPUS`, `REVIEW_EVAL_PREDICTIONS`
- Observability: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `SERPER_API_KEY`
- Compose only: `REVIEW_DOMAIN`, `REVIEW_IMAGE`, `REVIEW_DATA_POLICY_FILE`, `REVIEW_RELEASE_EVIDENCE_PATH`

**For local development without auth**, set `APP_ENV=development` **and** `REVIEW_REQUIRE_AUTH=false`. If `APP_ENV` is unset, the code treats the environment as production (`src/code_review_agent/access_policy.py:7`, `src/code_review_agent/data_policy.py:13`).

```bash
# run
uv run review-server                       # API + built UI on http://localhost:8000 (serves frontend/dist)
scripts/dev-backend.sh  + scripts/dev-frontend.sh   # hot reload: API :8000, Vite :3000 (proxies /api /jobs /health /webhook)
uv run code-review-agent --doctor          # environment check
uv run code-review-agent --file samples/benchmarks/sql_injection.diff
uv run code-review-mcp                     # MCP over stdio

# test (the default addopts exclude `slow`)
uv run pytest                              # fast tier
uv run pytest -q -o addopts='' tests/      # FULL suite, as CI runs it (~7.5 min on Windows, ~1 min in CI)
uv run pytest -m deterministic_eval
uv run python scripts/run_public_pr_eval_v2.py --split development --strict   # drift + quality gates (CI, py3.12)
uv run python scripts/run_public_pr_eval_v2.py --split development --strict --update-baseline   # accept intended drift, then commit the capture
scripts/backup_offhost.sh --dry-run        # print the planned encrypted off-host backup steps
uv run ruff check src tests scripts
uv run mypy --ignore-missing-imports src/code_review_agent
npm --prefix frontend run lint             # oxlint --deny-warnings
npm --prefix frontend run test:e2e         # Playwright desktop + mobile

# build
npm --prefix frontend run build            # tsc -b && vite build -> frontend/dist (COMMITTED, see §8)
docker build --build-arg COMMIT_SHA=$(git rev-parse HEAD) -t code-review .
```

Baseline on 2026-12-03 (`main` `56d4b42`): local full suite **844 passed / 5 skipped** on Windows; CI is green on Python 3.10–3.13, including the promtool rule tests and the eval drift gate. ruff, mypy, tsc, oxlint and the Vite build are clean. Playwright: 28 passed / 14 skipped (CI).

## 4. Architecture Map

```
.
├── src/code_review_agent/
│   ├── webhook_server.py      # FastAPI app: all HTTP routes, webhooks, static UI hosting, start_server()
│   ├── gateway_security.py    # ASGI middleware: operator/tenant bearer auth, body size+timeout limits, TENANT_ROUTES
│   ├── access_policy.py       # development_access(), validate_configuration(), repo/host allowlist
│   ├── data_policy.py         # production model/repository approval from REVIEW_DATA_POLICY (fail-closed)
│   ├── tenancy.py · vault.py  # tenant contextvar + token binding; env-backed secrets lookup (unused in prod paths)
│   ├── webhook_queue.py       # durable SQLite queue: leases, heartbeats, outbox, migrations
│   ├── review_worker.py · review_executor.py · worker.py   # isolated subprocess per review, deadlines
│   ├── main.py                # PRCodeReviewFlow orchestrator (stages) + CLI (cli_main)
│   ├── review_service.py      # review execution/response building, InMemoryRateLimiter
│   ├── review_policy.py · publication.py · comment_synchronizer.py  # what may be published and how
│   ├── llm_factory.py         # ProviderLLM (HTTP per provider), FallbackProviderLLM, LLMFactory
│   ├── reviewer_profile.py    # hashed identity of model/prompt/scanner/policy config (pilot evidence)
│   ├── models.py · review_contracts.py · diff_parser.py · sarif_exporter.py · source_snapshot.py
│   ├── remediator.py          # /review apply patch commits (DISABLED in prod; audited K1–K15)
│   ├── pilot.py · pilot_migration.py · operations.py · release.py   # pilot controls, review-db CLI, release records
│   ├── quarantine.py          # ephemeral workspaces with overwrite-then-delete
│   ├── mcp_server.py          # MCP stdio server (8 tools)
│   ├── bot/                   # command_router.py (slash commands), checkout.py (safe clone)
│   ├── calibration/           # feedback, FP rates, audit sampler, circuit breaker, /api/calibration router
│   ├── compliance/            # ticket parsing + intent engine (opt-in)
│   ├── context_engine/        # code_graph.py (Tree-Sitter), semantic/ (RAG embedders + vector store)
│   ├── crews/code_review_crew/ # native "crew": crew.py, config/agents.yaml + tasks.yaml, guardrails, tool_registry, adversarial_verifier
│   ├── eval/                  # corpus, matching, deterministic evaluators, adjudication, gate.py (quality + drift gates), /api/eval router
│   ├── governance/            # rules_engine.py for .code-review.yaml
│   ├── learning/              # team memory, suggestion tracking
│   ├── observability/         # telemetry.py, tracer, alerts, prometheus.py (text exposition for /api/metrics/prometheus)
│   ├── platform/              # base.py + github/gitlab/bitbucket/local_git adapters
│   ├── sandbox/               # docker test runner + self-healer (experimental)
│   ├── security/              # trojan_source.py, canary
│   ├── synthesis/             # reconciler.py (dedup, score, verdict)
│   └── tools/                 # sast_scanner, ast_security_scanner, ai_code_detectors, supply_chain_scanner, bandit/ruff/semgrep runners, test_generator
├── frontend/                  # React workbench; src/App.tsx (shell, auth, views), api.ts (apiFetch + token),
│   │                          # hooks/useReviewRunner.ts (SSE + polling), components/*, types/review.ts (API types)
│   ├── dist/                  # COMMITTED production build served by the backend
│   └── e2e/                   # Playwright specs + fixtures/review-result.json
├── tests/                     # 79 test_*.py files + tests/eval/ (conftest.py blanks all provider credentials)
├── scripts/                   # dev launchers, record_gate.py, release_record.py, recovery_drill.py, smoke_image.py, backup_offhost.sh, corpus freeze/eval
├── samples/benchmarks/        # 14 seeded-defect diffs + manifest.json
├── samples/evaluation/        # frozen corpora: public-pr-v1 (3 Flask PRs), public-pr-v2 (120 PRs: 40 each Flask, HTTPX, Requests; 20 dev + 100 held-out). Licensed third-party snapshots; do not edit
├── evaluation-runs/           # committed dev-split deterministic capture (drift baseline), formal report, quality-thresholds.json
├── docs/                      # ARCHITECTURE, OPERATIONS, SECURE_OPERATION, DATA_TRANSFER_POLICY, RELEASE_GATES, SCALING, LABELING_GUIDE, PILOT_RUNBOOK…
├── docs/internal/             # build logs, AUDIT_REPORT (K1–K17 closed), module plans
├── .github/workflows/         # ci.yml (gates; also workflow_call), release.yml (tag → GHCR + sign), ai-code-review.yml (dogfoods ./action.yml)
├── deploy/                    # Caddyfile; monitoring/ (prometheus.yml, alerts.yml, alerts.test.yml, alertmanager.yml example)
├── action.yml · Dockerfile · docker-compose.yml · docker-compose.monitoring.yml · .code-review.yaml · .gitleaks.toml
└── reports/                   # PROJECT_REPORT + HANDOFF_CONTEXT (md + pdf)
```

**Request flow (UI/API).** Request → `GatewaySecurityMiddleware` (auth, size limits) → route in `webhook_server.py` → enqueue in `webhook_queue` (or run synchronously) → worker subprocess → `PRCodeReviewFlow` in `main.py`. The flow runs ingestion (diff parse, Trojan strip, canary), then deterministic scanners, then the code graph and optional RAG, then the LLM crew via `LLMFactory`, then the optional verifier, compliance and sandbox stages, then `synthesis/reconciler.py`, then `review_policy.py`. The result is a `ReviewAPIResponse` plus SARIF. SSE events go to the UI through `/api/review/stream`.

**Webhook flow.** `/webhook/{github,gitlab,bitbucket}` verifies the HMAC or token, checks the allowlist, and derives the tenant from the verified repo owner. Slash commands go to `bot/command_router.py` (authorized by association or user list). Reviews are queued, and comments are published through the outbox only if `REVIEW_ENABLE_POSTING=true` and the pilot mode allows it.

## 5. Key Conventions

- **Python:** ruff rule set `E4,E7,E9,F,I,UP,B,C4,PIE`, target py310. Use `X | None` and builtin generics. Pydantic v2 models for contracts (`models.py`, `review_contracts.py`). Use `config.logger` and structured logging; no `print` (the governance rule `gov-no-print-statements` flags it).
- **Config:** everything comes from environment variables read at call time with `os.getenv`, so tests can monkeypatch them. Feature flags compare the lowercased value to `"true"`. **Add every new variable to `.env.example`, the README configuration table, and `docker-compose.yml` if it applies in production.**
- **Fail closed:** missing config, incomplete analysis, an unapproved model or a disallowed repo raises or refuses. It never silently degrades to permissive behaviour. Incomplete analysis means `analysis_complete: false`, no `APPROVE`, and comments withheld (one exception: only-the-AI-layer-failed posts scanner findings; see §9). Never widen it to cover deterministic or source failures.
- **Advisory only:** post `COMMENT` reviews. Never request changes or set blocking statuses or checks.
- **Findings:** carry a stable fingerprint, rule ID or CWE, an evidence type (`HEURISTIC` for regex), file and line. Lifecycle states are `NEW`, `RESOLVED`, `REGRESSED`, `SUPPRESSED`.
- **Determinism:** gold labels never feed predictions. Benchmarks are labelled "synthetic regression, not quality study". Do not inflate claims (see commit `9ebc478` and audit item K16).
- **API:** FastAPI routes in `webhook_server.py`; sub-routers `calibration/api.py` (`/api/calibration`) and `eval/api.py` (`/api/eval`). Operator routes sit under `/api/*` and `/jobs*`. Tenant tokens may only use `TENANT_ROUTES` (`gateway_security.py:14`). Errors are JSON `{"detail": ...}`.
- **Tests:** every behaviour change ships with a pytest. Mark subprocess-heavy tests `@pytest.mark.slow` and Docker tests `sandbox_integration`. Never rely on real credentials (`tests/conftest.py` blanks them). CI runs the full suite with `-o addopts=''`.
- **Frontend:** function components and hooks. No global state library: state lives in `App.tsx` plus the hooks `useReviewRunner`, `useTheme` and `useHashView`. All HTTP goes through `api.ts:apiFetch` (adds the bearer token). Types for API responses live in `types/review.ts` and must mirror Pydantic models. Use Tailwind with theme tokens (`theme.css`, `scripts/generate-theme.mjs`). Secondary views are `lazy()` loaded. Never use `dangerouslySetInnerHTML` with unescaped code (audit item K13).
- **Commits:** Conventional Commits (`feat(scope):`, `fix(ci):`, `docs:`, `test:`, `chore:`). Use feature branches and PRs into `main`. The repo reviews its own PRs with the Action.

## 6. Current State

**Works and is verified:** everything in the test suite. That includes all scanners, the LLM factory with fallback, the queue and recovery, auth, tenancy (queue scope only), webhooks for 3 platforms, slash commands, calibration and circuit breaker, labeling and adjudication APIs, SARIF, MCP, the UI (Playwright), the Docker image smoke test and the recovery drill (CI). Added 2026-12-02/03:
- **GA default model** `gemini/gemini-3.8-flash`, consistent everywhere (PR #6).
- **Eval gates in CI** (PR #8). `--strict` fails on any deterministic prediction drift from `evaluation-runs/development-deterministic-predictions.json`. The labeled quality gate reports `AWAITING_LABELS` until the dev split is adjudicated.
- **Prometheus endpoint** `GET /api/metrics/prometheus` (operator token only; tenants get 403), alert rules with promtool tests in CI, and an optional monitoring compose override (PR #9).
- **`scripts/backup_offhost.sh`**: online backup, age encryption, upload, then a marker file for the backup alert. Tested in dry-run only (PR #9).

**Built but not yet exercised for real:**
- `release.yml` has not run, because no `v*` tag has been pushed.
- The monitoring stack and a real backup/restore have not been run on a Docker host.
- `deploy/monitoring/alertmanager.yml` has a placeholder webhook.

**Disabled by design (do not "fix" by enabling):**
- Remediation: `REVIEW_ENABLE_REMEDIATION=false`, hard-set in `Dockerfile` and `docker-compose.yml`.
- Sandbox test execution: `REVIEW_ENABLE_EXPERIMENTAL_TESTS`, forced off in production (`main.py:1007`).
- Posting: `REVIEW_ENABLE_POSTING=false` by default.

**Half-done or partial:**
- Tenancy covers only the queue and its routes. Calibration, suppression, pilot and telemetry tables have no tenant column (`tenancy.py` docstring, `docs/SCALING.md`).
- `vault.py` is not used by production code paths (its own docstring says so).
- RAG is off by default. Remote embeddings and Langfuse are blocked in production by the data policy.
- Human labels for `samples/evaluation/public-pr-v2` (20 dev cases) have **not been collected**, so no real precision or recall exists. Only the owner is available to label so far. Reviewer B and an adjudicator are still needed, and every limit in `evaluation-runs/quality-thresholds.json` is `null` until the owner chooses it.
- Multi-node scale: only planned (`docs/SCALING.md`).
- Non-Python deep analysis: not implemented.

**Broken:** nothing known. Non-blocking warnings: a Starlette `TestClient` + `httpx` deprecation warning, and the Vite main chunk at 570 kB (over the 500 kB warning limit).

## 7. In-Progress Work

- **Nothing is half-finished in code.** The self-hosted-pilot roadmap (the owner chose a self-hosted pilot first; SaaS is deferred) was implemented and merged on 2026-12-03:

  | PR | Phase | Content |
  | :--- | :--- | :--- |
  | #5 | docs | `reports/` + this file |
  | #6 | 1 | GA default model, `config.DEFAULT_LLM_MODEL`, consistency test |
  | #7 | 3 | `release.yml`, `release_record.py --manifest-digest` assembly, "Cutting a release" in `docs/RELEASE_GATES.md` |
  | #8 | 2 | `eval/gate.py`, `quality-thresholds.json`, drift baseline recaptured from the LF corpus, CI `--strict` |
  | #9 | 4 | `/api/metrics/prometheus`, `deploy/monitoring/`, `docker-compose.monitoring.yml`, `scripts/backup_offhost.sh` |

- Local feature branches are kept on purpose; the owner declined deleting them. Merges use merge commits.
- **What remains is operator work, not code.** See §10, items 1–5.

## 8. Known Issues & Gotchas

- **`frontend/dist/` is committed** and served by the Python backend (`REVIEW_STATIC_DIR` in Docker; the repo copy otherwise). After any `frontend/src` change, run `npm --prefix frontend run build` and commit the new `dist`, including the renamed hashed assets. A build from the current source reproduces the committed hashes exactly.
- **`.gitignore` ignores `*.html`** except `frontend/index.html` and the evaluation fixtures. A new HTML file will be silently untracked.
- **`APP_ENV` defaults to production** in code. Without `.env`, the server requires a `REVIEW_API_TOKEN` of at least 32 characters, or protected routes return 503.
- **pytest default excludes `slow`.** Use `-o addopts=''` to match CI. `tests/conftest.py` clears all provider keys before importing the app; keep that ordering (those are the `# noqa: E402` lines).
- CI sets `PYTHON_DOTENV_DISABLED=1`. Set it locally too if your `.env` interferes with tests.
- `vite.config.ts` reads the version from `../pyproject.toml` (or `APP_VERSION`). The Dockerfile copies `pyproject.toml` into the frontend build stage for this reason.
- **Production compose refuses to start** without `REVIEW_DOMAIN`, `REVIEW_IMAGE` (digest), `REVIEW_IMAGE_DIGEST`, `REVIEW_DEPLOYED_COMMIT`, `REVIEW_ALLOWED_REPOSITORIES`, `REVIEW_DATA_POLICY_FILE`, the GitHub secrets and `LLM_MODEL`. This is intentional.
- **The Labeling view is unavailable in Docker images.** Only `src/` is shipped. Run labeling from a source checkout.
- **The `crews/` naming is historical.** There is no CrewAI. The pytest `slow` marker text still mentions "CrewAI Agent".
- **`LLM_FALLBACK_MODEL` must use the same provider as `LLM_MODEL`.** Startup raises otherwise. It never triggers on timeouts, bad output or refusals, and explicitly named models (the adversarial verifier) never fall back. This is intentional.
- The default model is `gemini/gemini-3.8-flash`, GA since 2026-09-02. Its introductory price runs only to the end of 2026; `gemini/gemini-3.1-flash-lite` is the cheaper GA option. Changing the default changes the reviewer profile ID. Never make a `*-preview` ID the default (a test enforces this).
- **Eval drift gate.** Any change to scanners, rules, policy or reconciliation that changes deterministic findings on the 20 dev PRs fails CI. If the change is intended, run `run_public_pr_eval_v2.py --split development --strict --update-baseline` and commit `evaluation-runs/development-deterministic-predictions.json` in the same PR.
- **CRLF corpus on Windows.** If `samples/evaluation/**` was checked out before `.gitattributes` existed, it has CRLF endings, and `load_inputs` raises "Frozen corpus manifest changed". Fix it with `git rm -r -q --cached samples/evaluation; git checkout -- samples/evaluation`. Never capture a baseline from a CRLF copy. `*.sh` files are also forced to LF.
- **The repo's own AI review Action fails on credential-shaped literals**, including in tests (SEC-SECRET-001). Generate test tokens with `secrets.token_urlsafe()` instead.
- `/api/metrics/prometheus` is protected because it lives under `/api/`. A metrics path outside `/api/`, `/jobs` or the exact `/metrics` would be **unauthenticated**, so don't add one without changing `gateway_security.py` (with negative tests).
- `release.yml` pushes the exact image CI smoke-tested (`docker save` → artifact → `docker load`; the content ID is checked). Don't change it to rebuild the image. The first GHCR package is private by default.
- **Rate limiter and queue are per process.** The Dockerfile runs `--workers 1` on purpose. Do not raise the Uvicorn workers count.
- "Zero code retention" (`quarantine.py`) covers temporary workspaces. SQLite still stores finding snippets, which can contain code.
- Local untracked runtime files (`webhook_jobs.db*`, `flow_state.json`, `telemetry_metrics.json`, `backups/`, `.venv/`, caches) are gitignored. Do not commit them. A local `.env` exists and must never be read into outputs or committed.
- Git history contains "Agent host session … checkpoint" commits made by AI tools. They are noise; do not rewrite history to remove them.
- On Windows, `run.py` reconfigures stdout/stderr to UTF-8. Keep that when touching the CLI.

## 9. Decisions Log

| Decision | Why (do not undo without the owner's approval) |
| :--- | :--- |
| Advisory `COMMENT` reviews only; no merge-blocking statuses | Human keeps merge authority; avoids trust loss from false positives (audit K16, `action.yml` description) |
| Deterministic scanners and reconciler decide the verdict, not LLM prose | Reproducibility and grounding; LLM output varies between runs |
| Fail closed everywhere (incomplete analysis means no APPROVE and no comments) | Safety over convenience |
| Exception (owner decision, 2026-12-03): if only the AI layer failed and every deterministic stage completed on full source, scanner findings are posted, marked "AI review unavailable"; model-only findings stay withheld; verdict never approves; previously reported findings are not marked resolved (`REVIEW_POST_DETERMINISTIC_WHEN_MODEL_UNAVAILABLE`, default true) | A provider 429 withheld correct scanner findings on every real PR; deterministic evidence does not depend on the model |
| CrewAI/LiteLLM replaced by native HTTP providers (`4e63d4a`, dependency pruning) | Smaller supply chain, explicit control over requests, timeouts and model identity |
| Production data policy file required before any model call; no cross-model remapping | Customer code may only go to operator-approved providers and models |
| Fallback model must be the same provider and part of the reviewer profile (PR #4) | Keeps data-policy coverage and makes pilot evidence traceable to the model that answered |
| Tenants bound to credentials, not to the `X-Tenant-ID` header (`98f2d85`) | A client-supplied header must not be able to select another tenant |
| Single-node SQLite (WAL) with one Uvicorn worker | Simplicity for the single-team pilot; Postgres is the planned path (`docs/SCALING.md`) |
| Remediation and sandbox execution off in production | Each needs its own release gate (K1–K15 history shows the risk) |
| Release record cannot approve itself; images pinned by digest | Supply-chain integrity and operator accountability (`docs/RELEASE_GATES.md`) |
| Synthetic benchmarks labelled as regression only; real quality comes from blind dual labeling | Honest claims (`9ebc478`, `docs/EVALUATION_PROTOCOL_V2.md`) |
| `frontend/dist` committed | Python-only deployments can serve the UI without Node |
| Render deployment retired (M16) | Its disk was ephemeral, which is incompatible with a durable SQLite queue |
| Self-hosted single-team pilot first; SaaS work (GitHub App, RBAC, billing, tenancy across all stores) deferred (2026-12-02) | Owner decision; ship to one team before multi-customer work |
| Quality limits are chosen by the owner and fail closed: `null` limits fail once labels exist, and undefined metrics never pass (PR #8) | Prevents silently passing a gate nobody set |
| Releases publish the smoke-tested image, not a rebuild; the record stays `AWAITING_OPERATOR_APPROVAL`; no auto-deploy (PR #7) | The tested artifact is the deployed artifact; a human approves |
| Backups are encrypted on the host with age; the private key stays offline; the marker is written only after a successful upload (PR #9) | Off-host copies must be useless if leaked, and the alert must not report false success |

## 10. Next Tasks (ordered)

Done on 2026-12-03: branch sync, GA model pin, CI quality-gate scaffolding, CD and monitoring/backups (PRs #5–#9). Items 1–5 below are mostly **operator** work; an agent only supports them and fixes tooling bugs.

1. **Exercise the release workflow.** Push a pre-release tag (for example `v3.0.1-rc1`).
   *Accept when:* the GHCR image exists, `cosign verify` and `gh attestation verify` pass, and the record's `registry_manifest_digest` resolves to the smoke-tested `image_digest`. Fix any first-run issues in `release.yml`; watch gitleaks on tag events and the `crane manifest` bytes check.
2. **Bring up monitoring and backups on the pilot host.** Set a real webhook in a copy of `alertmanager.yml`, set `REVIEW_METRICS_TOKEN_FILE`, install `age` plus an upload tool, and schedule `scripts/backup_offhost.sh`.
   *Accept when:* stopping the worker fires `ReviewWorkerStopped`; one real backup is uploaded, restored with `review-db restore` into an isolated volume and verified; and `ReviewOffhostBackupMissing` clears.
3. **Human labeling of the 20 dev PRs.** The owner labels as reviewer A now; reviewer B and an adjudicator are still to be found. Follow `docs/LABELING_GUIDE.md` and merge labels with `python -m code_review_agent.eval.corpus merge-labels …`.
   *Accept when:* adjudicated labels are committed, and precision, recall and clean-PR false-alarm rate with Wilson intervals plus Cohen's kappa are published.
4. **Set the quality thresholds.** The owner fills in `evaluation-runs/quality-thresholds.json` (at least `min_precision` and `max_clean_pr_false_alarm_rate`) in a reviewed PR.
   *Accept when:* CI's `--strict` step reports `PASS` on the adjudicated dev split.
5. **Shadow pilot** per `docs/PILOT_RUNBOOK.md`: 1–3 allowlisted repos and at least 100 PRs including 25 clean ones, with posting off.
   *Accept when:* the shadow gate passes; only then consider promotion to `ADVISORY`.
6. **Tenant-scope the remaining stores** (calibration, suppressions, pilot, telemetry) with a migration, a backup-first flow and tests mirroring `tests/test_phase3_tenant_isolation.py`.
   *Accept when:* a tenant token cannot read or affect another tenant's data in any store, and migration plus restore drill pass.
7. **GitHub App authentication** (installation tokens) alongside the PAT.
   *Accept when:* reviews and posting work with App credentials, PAT mode still works, and tests cover token refresh and a 401 retry.
8. **Frontend bundle split.** Lazy-load heavy components (Prism, markdown, call graph).
   *Accept when:* the main chunk is under 500 kB, Playwright passes, and `dist` is rebuilt and committed.
9. **Refactor `bot/command_router.py`** (2,092 lines) into per-command modules with no behaviour change.
   *Accept when:* all `tests/test_bot_*` and `tests/test_calibration_bot_commands.py` pass unchanged.

## 11. Do Not Touch / Be Careful With

- **Auth and gateway:** `gateway_security.py`, `access_policy.py`, `tenancy.py`, webhook signature checks in `webhook_server.py`. Keep constant-time comparison, fail-closed defaults and `TENANT_ROUTES`. Any change needs new negative tests.
- **Data policy:** `data_policy.py`, `docs/DATA_TRANSFER_POLICY.md`. Never add a bypass, a silent model remap or a cross-provider fallback.
- **Remediation:** `remediator.py`, `/review apply` in `bot/command_router.py`. This code commits to customer repos. Keep it disabled. Read the K1–K15 history in `docs/internal/AUDIT_REPORT.md` before any change.
- **Queue and migrations:** `webhook_queue.py`, `pilot_migration.py`, `operations.py`. Schema changes need a backup-first migration, lock handling and recovery drill updates (`scripts/recovery_drill.py`). Never start an older image against a migrated schema.
- **Publication and outbox:** `publication.py`, `comment_synchronizer.py`, `review_policy.py`. Duplicate or uncertain provider writes must stay reconciled, never retried blindly.
- **Sandbox:** `sandbox/`. It must keep isolation (no network, digest-pinned image).
- **Reviewer profile:** `reviewer_profile.py`. Changing which settings feed the profile hash invalidates pilot evidence.
- **Evaluation data:** `samples/evaluation/**` (frozen, licensed, hash-checked with LF line endings via `.gitattributes`) and `evaluation-runs/`. Never edit by hand, and never let gold labels feed predictions.
- **CI and release gates:** `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `evaluation-runs/quality-thresholds.json`, `scripts/record_gate.py`, `scripts/release_record.py`, `release.py`. Do not weaken or skip gates, or remove `--locked`, `pip-audit --strict` or gitleaks.
- **Container hardening** in `Dockerfile` and `docker-compose.yml`: keep non-root, read-only, `cap_drop`, digest pins and `--workers 1`.
- **Secrets:** never read, print or commit `.env` values. `.gitleaks.toml` allowlists only the sample datasets.
- **Payments:** none exist yet. Anything added must use the provider's hosted flows and never store card data.
