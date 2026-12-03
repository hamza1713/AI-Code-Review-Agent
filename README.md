# AI Code Review Agent

[![CI](https://github.com/hamza1713/AI-Code-Review-Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/hamza1713/AI-Code-Review-Agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Version](https://img.shields.io/badge/version-3.0.0-informational)](pyproject.toml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![SARIF](https://img.shields.io/badge/output-SARIF%202.1.0-4A90E2)](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html)

A self-hosted, **advisory** reviewer for pull requests and diffs. Deterministic static analysis runs first; an LLM crew then reasons over that evidence; an adversarial verifier challenges every claim the model makes on its own; a deterministic reconciler and publication policy decide what is posted. Every finding points to a file, a line, a rule or CWE, a reason and a concrete fix.

<p align="center">
  <img src="docs/images/05_live_annotated_code.png" alt="Annotated source view with flagged lines, rationale and a suggested fix" width="900" />
</p>

> [!NOTE]
> **Project status: ready for a single-team, self-hosted pilot.** The engine, gates, release pipeline and operations tooling are built and tested. On an informal [benchmark of 20 real public PRs](#real-pr-benchmark), the deterministic layer catches 8 of 10 seeded vulnerabilities with no findings on 11 clean PRs. A formal, human-labelled precision and recall study is still pending. Treat findings as advisory.

## Contents

- [Why](#why)
- [Features](#features)
- [Quick start](#quick-start)
- [Usage](#usage): Web UI · CLI · REST API · GitHub Action · PR bot · MCP
- [How it works](#how-it-works) · [What gets posted](#what-gets-posted)
- [Detection coverage](#detection-coverage)
- [Configuration](#configuration)
- [Deployment and operations](#deployment-and-operations)
- [Security model](#security-model)
- [Evaluation](#evaluation)
- [Development](#development)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing) · [License](#license)

## Why

AI coding assistants produce code that looks clean and passes linters, yet still ships SQL injection, plaintext password checks, hallucinated dependencies, unawaited async auth checks and invisible Unicode tricks. LLM-only reviewers are noisy and hard to verify, so teams stop trusting them.

This project follows one rule: **prefer deterministic evidence over model opinion.** Scanners produce grounded findings, the LLM adds reasoning on top of them, and the verdict comes from a deterministic reconciler rather than free-form model text. It never blocks merges: it posts `COMMENT` reviews only, and posting is off by default.

## Features

**Analysis**
- Regex security patterns ([`sast_scanner.py`](src/code_review_agent/tools/sast_scanner.py)) and a Python AST scanner with constant folding and taint tracking ([`ast_security_scanner.py`](src/code_review_agent/tools/ast_security_scanner.py)), including web sinks found on real PRs: client file names joined into paths, unescaped HTML responses and SQL clause fragments built from runtime values.
- Bandit and Ruff on full source, with project-neutral rules (Ruff runs bugs-only rules, not a style guide; Bandit's `assert` check is skipped in tests). Semgrep is optional.
- AI-era defect detectors: unawaited coroutines, blocking I/O in `async def`, hollow security stubs, cross-file contract drift ([`ai_code_detectors.py`](src/code_review_agent/tools/ai_code_detectors.py)).
- Supply-chain checks for hallucinated ("slopsquatted") and typosquatted packages, offline against a bundled list of popular packages ([`supply_chain_scanner.py`](src/code_review_agent/tools/supply_chain_scanner.py)).
- Trojan Source defence: bidirectional and zero-width Unicode is stripped before any model sees the diff ([`trojan_source.py`](src/code_review_agent/security/trojan_source.py)).
- Repository governance rules from `.code-review.yaml`, evaluated without an LLM.
- Tree-Sitter code graph for impacted callers and taint paths; optional semantic retrieval (RAG).

**Reasoning**
- Native HTTP clients for Gemini (default), OpenAI, Anthropic, Groq and Ollama. No CrewAI or LiteLLM dependency.
- A multi-agent review crew with a bounded tool loop. It sees the full source of every changed function, not just the diff hunks, inside an untrusted-input envelope.
- An **adversarial verifier** (on by default) that tries to disprove every model-only finding against the real code. Only findings it agrees with are posted.
- Optional stronger model for the security stage (`SECURITY_REVIEW_MODEL`).
- Provider resilience: retries with backoff, a same-provider fallback model, and a cooldown that skips an exhausted primary.
- Model output is repaired or dropped **per item**: a mis-indented suggestion or a line that's off by two no longer voids the whole review.

**Interfaces**
- React workbench with live progress (SSE), an annotated code view, a call graph, calibration and labeling views.
- CLI, REST API, a GitHub Action with SARIF upload, GitHub / GitLab / Bitbucket webhooks with slash commands, and an MCP server.

**Trust and operations**
- Fail-closed analysis: incomplete analysis can never produce `APPROVE`. If only the AI layer is down, deterministic findings are still posted, clearly marked.
- Model nitpicks (style, "clarity for maintainers") stay in the report but are not posted as PR comments.
- Calibration loop: developer feedback, human audit sampling and a circuit breaker that puts noisy rules on probation.
- Durable SQLite job queue with leases, heartbeats and an outbox for provider writes.
- Signed, digest-pinned container releases; Prometheus metrics and alert rules; encrypted off-host backups.

<details>
<summary><strong>Screenshots</strong></summary>

| | |
| :---: | :---: |
| <img src="docs/images/01_workspace_landing.png" alt="Review input" width="440" /><br/>Review input (diff, PR URL, file or ZIP) | <img src="docs/images/02_verification_pipeline.png" alt="Pipeline progress" width="440" /><br/>Live pipeline progress |
| <img src="docs/images/03_threat_radar.png" alt="Threat radar" width="440" /><br/>Supply chain, Trojan Source and AI-defect summary | <img src="docs/images/04_ast_call_graph.png" alt="Call graph" width="440" /><br/>Cross-file impact call graph |
| <img src="docs/images/07_calibration.png" alt="Calibration" width="440" /><br/>Calibration (sample data) | <img src="docs/images/08_labeling.png" alt="Labeling" width="440" /><br/>Blind two-reviewer labeling |

Regenerate with `CAPTURE_SCREENSHOTS=1 npx playwright test e2e/screenshots.spec.ts --project=desktop` from `frontend/`.

</details>

## Quick start

**Prerequisites:** Python 3.10–3.13, [uv](https://docs.astral.sh/uv/), Node.js 22 (only to rebuild the UI), and an LLM API key (Gemini by default, from [Google AI Studio](https://aistudio.google.com/)).

```bash
git clone https://github.com/hamza1713/AI-Code-Review-Agent.git
cd AI-Code-Review-Agent

uv sync --dev
cp .env.example .env            # set GEMINI_API_KEY; keep APP_ENV=development and REVIEW_REQUIRE_AUTH=false locally

uv run code-review-agent --doctor                                      # check the environment
uv run code-review-agent --file samples/benchmarks/sql_injection.diff  # first review from the CLI
uv run review-server                                                   # API + web UI on http://localhost:8000
```

The built UI in `frontend/dist/` is committed, so the server works without Node. To work on the UI with hot reload, run `scripts/dev-backend.sh` and `scripts/dev-frontend.sh` (`.bat` on Windows) in two terminals.

> [!IMPORTANT]
> `APP_ENV` defaults to **production** when unset. In production the API requires `REVIEW_API_TOKEN` (at least 32 characters) and the startup checks fail closed. For local work, set `APP_ENV=development` and `REVIEW_REQUIRE_AUTH=false` in `.env`.

## Usage

### Web UI

Open `http://localhost:8000`, enter the operator token if auth is on, pick a preset (for example **SQLi & Auth PR**) or paste a diff, and press **Review code** (`Ctrl/⌘ + Enter`). **Annotated Code** shows each flagged line with the rule, the reason and a suggested fix. Other views live in the URL hash: `#/jobs`, `#/calibration` and `#/labeling` (labeling needs a source checkout).

### CLI

```bash
code-review-agent --file change.diff --repo-root .         # review a local diff against your checkout
code-review-agent --pr owner/repo/pull/42                  # review a GitHub PR (needs GITHUB_TOKEN)
code-review-agent --file change.diff --sarif results.sarif # export SARIF 2.1.0
code-review-agent file_a.py file_b.py                      # review files (pre-commit style)
code-review-agent --doctor                                 # environment diagnostics
```

A bare diff has no full source, so the Python analyzers cannot run and the review is marked incomplete (`ESCALATE`, never `APPROVE`). Pass `--repo-root` to use your working tree as the source (every diff line is verified against it), or review a PR with `--pr`.

Other entry points: `review-server`, `review-db` (backup, restore, migrate), `review-pilot` (rollout controls), `eval-benchmarks`, `code-review-mcp`.

### REST API

```bash
curl -X POST http://localhost:8000/api/review \
  -H "Authorization: Bearer $REVIEW_API_TOKEN" \
  -F "raw_diff=<samples/benchmarks/sql_injection.diff"
```

`/api/review` accepts `raw_diff`, `pr_url`, `file` or `zip_file`. Send `Prefer: respond-async` to queue the job and poll `/jobs/{id}`.

| Endpoint | Purpose |
| :--- | :--- |
| `POST /api/review` · `POST /api/review/stream` · `POST /api/review/sarif` | Review (sync or SSE), SARIF conversion |
| `GET /jobs`, `GET /jobs/{id}[/result\|/sarif]`, `POST /jobs/{id}/cancel\|reconcile` | Job queue |
| `/api/suppressions`, `/api/calibration/*`, `/api/pilot*`, `/api/eval/*` | Suppressions, calibration, pilot controls, labeling |
| `POST /webhook/{github,gitlab,bitbucket}` | Platform webhooks (signature-verified) |
| `GET /health/live`, `/health/ready`, `/metrics`, `/api/metrics/prometheus` | Health, JSON metrics, Prometheus metrics |

Everything under `/api/` and `/jobs`, plus `/metrics` and the OpenAPI docs, requires the operator token. Tenant tokens can only reach their own review and job routes.

### GitHub Action

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened]

jobs:
  review:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
      security-events: write
    steps:
      - uses: actions/checkout@v4
      - uses: hamza1713/AI-Code-Review-Agent@<release-tag-or-commit-sha>  # pin; avoid @main
        with:
          github_token: ${{ secrets.GITHUB_TOKEN }}
          gemini_api_key: ${{ secrets.GEMINI_API_KEY }}
          sarif_output: code-review-results.sarif
```

Inputs: `gemini_api_key`, `github_token`, `llm_model` (default `gemini/gemini-3.8-flash`), `sarif_output`, `sarif_category`. Findings appear in GitHub code scanning. This repository reviews its own PRs with [`ai-code-review.yml`](.github/workflows/ai-code-review.yml).

### PR bot commands

| Command | Purpose |
| :--- | :--- |
| `/review` · `/review rerun` | Review the current head |
| `/review explain <fp>` | Root cause, CWE and fix for a finding |
| `/review suppress <fp> [reason]` · `/review unsuppress <fp>` | Manage suppressions |
| `/fp <fp> [reason]` · `/confirm <fp>` | Calibration feedback |
| `/audit [n]` · `/audit-confirm` · `/audit-reject` | Human audit sampling |
| `/describe` · `/improve` · `/ask <question>` | PR summary, improvements, grounded Q&A |
| `/compliance` · `/ticket #42` · `/learn <rule>` · `/memory` · `/calibration` · `/help` | Governance, tickets, team conventions, stats |

`/review apply <fp>` exists but is disabled: remediation is off in production builds. Commands are authorized by `BOT_ALLOWED_ASSOCIATIONS` / `BOT_ALLOWED_USERS`.

### MCP server

```json
{ "mcpServers": { "ai-code-reviewer": { "command": "code-review-mcp" } } }
```

Tools: `review_diff`, `scan_sast_patterns`, `check_governance_rules`, `find_impacted_callers`, `query_semantic_context`, `generate_unit_tests`, `get_team_memory`, `verify_ticket_compliance`.

## How it works

```mermaid
flowchart LR
    C["Web UI · CLI · Action · Webhooks · MCP"] --> G["FastAPI gateway<br/>auth, HMAC, allowlist, limits"]
    G --> Q["SQLite job queue<br/>leases, heartbeats, outbox"]
    Q --> W["Isolated worker subprocess"]
    W --> I["Ingestion<br/>diff parse, Trojan Source strip, canaries"]
    I --> S["Deterministic scanners<br/>SAST, AST, Bandit, Ruff, Semgrep,<br/>AI defects, supply chain, governance"]
    S --> X["Context<br/>changed functions, Tree-Sitter graph, optional RAG"]
    X --> L["LLM crew<br/>quality + security + synthesis"]
    L --> V["Adversarial verifier<br/>model-only findings"]
    V --> R["Reconciler + publication policy"]
    R --> O["JSON · SARIF · advisory comments · telemetry"]
```

1. The gateway ([`gateway_security.py`](src/code_review_agent/gateway_security.py)) authenticates the request, bounds its size and checks the repository allowlist.
2. The review is queued ([`webhook_queue.py`](src/code_review_agent/webhook_queue.py)) and runs in an isolated subprocess with a deadline.
3. [`PRCodeReviewFlow`](src/code_review_agent/main.py) runs the stages `INGESTION → AST_PRESCAN → SECURITY_SCAN → LLM_REASONING → TEST_SANDBOX → SYNTHESIS`, streamed to the UI over SSE.
4. Model output is checked item by item ([`review_sanitizer.py`](src/code_review_agent/review_sanitizer.py)). The [adversarial verifier](src/code_review_agent/crews/code_review_crew/adversarial_verifier.py) then challenges every finding no scanner corroborates.
5. [`reconciler.py`](src/code_review_agent/synthesis/reconciler.py) deduplicates and scores findings; [`review_policy.py`](src/code_review_agent/review_policy.py) decides what may be posted (see below).

Every finding has a stable fingerprint, so it can be explained, suppressed, confirmed or marked as a false positive and tracked across commits (`NEW`, `RESOLVED`, `REGRESSED`, `SUPPRESSED`). More detail: [`docs/ARCHITECTURE_AND_STRUCTURE.md`](docs/ARCHITECTURE_AND_STRUCTURE.md).

## What gets posted

Every candidate finding stays in the JSON response and the UI, with the reasons it was or was not posted. Only findings that pass every rule below become PR comments. The review event is always `COMMENT`, never a merge-blocking status.

| Rule | Withheld with reason |
| :--- | :--- |
| Must sit on a changed line, with evidence quoting that line | `NOT_CHANGED_LINE`, `UNGROUNDED_EVIDENCE`, `UNANCHORED_LOCATION` |
| Must be specific and actionable | `NOT_ACTIONABLE` |
| A model-only claim must be confirmed by the verifier | `REFUTED_BY_VERIFIER`, `UNVERIFIED_MODEL_FINDING` |
| A model-only, low-severity style remark is not posted | `LLM_ADVISORY_ONLY` |
| Suppressed or noisy (probation) rules are not posted | `USER_SUPPRESSED`, `PROBATION_SUPPRESSED` |
| The analysis must be complete | `INCOMPLETE_ANALYSIS` |

**Incomplete analysis.** If any required stage fails, the verdict is `ESCALATE` (never `APPROVE`) and nothing is posted. The one exception: when **only the AI layer** failed (for example a provider outage) and every deterministic scanner completed on full source, scanner findings are still posted, marked "AI review unavailable". Model-only findings stay withheld in that case. Set `REVIEW_POST_DETERMINISTIC_WHEN_MODEL_UNAVAILABLE=false` for the strict rule.

Scanner findings are never put to a model vote, and suggestions that don't compile are removed while their comment is kept.

## Detection coverage

| Defect | Rule | CWE | Engine |
| :--- | :--- | :--- | :--- |
| SQL built with f-strings / concatenation | `SEC-SQLI-001` / `SEC-SQLI-002` | CWE-89 | SAST pattern |
| Plaintext password comparison | `SEC-AUTH-001` | CWE-256 | SAST pattern |
| Hardcoded secrets | `SEC-SECRET-*` | CWE-798 | SAST pattern |
| Command injection, path traversal, unsafe deserialization, disabled TLS, permissive file modes | `SEC-CMD-001`, `SEC-PATH-001`, `SEC-DESER-001`, `SEC-TLS-001`, `SEC-PERM-001` | CWE-78/22/502/295/732 | AST scanner |
| Client- or file-supplied name joined into a path (`tmp_dir / upload.filename`) | `SEC-PATH-002` | CWE-22 | AST scanner |
| Unescaped value rendered as HTML (`HTMLResponse(f"<p>{msg}</p>")`, `Markup`, `mark_safe`, …) | `SEC-XSS-001` | CWE-79 | AST scanner |
| SQL clause fragment built from a runtime value (`conditions += " and " + args.get(...)`) | `SEC-SQLI-003` | CWE-89 | AST scanner |
| Hallucinated / typosquatted package | `SEC-SLOPSQUAT-001` / `SEC-TYPOSQUAT-002` | CWE-1357 | Supply chain |
| Bidirectional or zero-width Unicode | `SEC-TROJAN-001` | CWE-1076 | Trojan Source |
| Unawaited coroutine in a condition / blocking I/O in `async def` | `AI-ASYNC-001` / `AI-ASYNC-002` | — | AI defects |
| Hollow security stub | `AI-STUB-001` | — | AI defects |
| Cross-file arity or contract drift | `AI-CONTRACT-001` | CWE-628 | Code graph |

Bandit's `assert_used` (B101) and the signature-change rule (`ARCH-SIG-001`) skip test modules, because pytest uses `assert` and injects test parameters by design. `pyproject.toml` entries count as packages only inside dependency tables. Regex findings are marked `HEURISTIC` evidence.

| Capability | Languages |
| :--- | :--- |
| Regex SAST, governance rules | Any (diff text) |
| AST scanner, Bandit, Ruff, generated tests | Python |
| Tree-Sitter code graph | Python, TypeScript/TSX, JavaScript/JSX, Go, Java, Rust |
| Supply-chain manifests | `requirements.txt`, `pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml` |

**Governance rules** live in `.code-review.yaml` and cost nothing to run:

```yaml
version: "1.0"
rules:
  - id: "gov-no-raw-sql"
    name: "Forbid raw SQL string interpolation"
    severity: "BLOCKING"          # BLOCKING | WARNING | INFO
    pattern: "db\\.(?:query|execute)\\s*\\(\\s*f[\"']"
    description: "Raw SQL queries using f-string interpolation are prohibited."
    suggested_fix: "db.query('SELECT * FROM users WHERE id = %s', (user_id,))"
```

## Configuration

All settings are environment variables, read at call time. [`.env.example`](.env.example) is the complete, annotated reference; the most important ones are below.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `APP_ENV` | `production` | Set `development` for local work; production enables fail-closed checks |
| `GEMINI_API_KEY` | — | Default provider key. Alternatives: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `OLLAMA_BASE_URL` |
| `LLM_MODEL` | `gemini/gemini-3.8-flash` | Provider-prefixed GA model ID. Cheaper GA option: `gemini/gemini-3.1-flash-lite`. Avoid `*-preview` in production |
| `LLM_FALLBACK_MODEL` | off (`.env.example` suggests `gemini/gemini-3.1-flash-lite`) | Same-provider model used only when the primary still returns HTTP 429/5xx after retries, or is unreachable. Part of the reviewer profile. Recommended |
| `LLM_FALLBACK_COOLDOWN_SECONDS` | `120` | After a failover, send calls straight to the fallback for this long (0 disables) |
| `LLM_MAX_RETRIES` | `2` | Retries on HTTP 429/5xx with exponential backoff (1 s, 2 s, …; `Retry-After` honoured), bounded by the request timeout |
| `MAX_TOKENS` / `LLM_REQUEST_TIMEOUT` | `4096` / `60` (compose) | Response size and per-request timeout |
| `REVIEW_API_TOKEN` · `REVIEW_REQUIRE_AUTH` | — · `true` | Operator token (≥ 32 characters) for the UI and API. Auth is skipped only when `APP_ENV=development` **and** `REVIEW_REQUIRE_AUTH=false` |
| `REVIEW_ALLOWED_REPOSITORIES` | — | `provider:host/owner/repo` allowlist (required in production) |
| `REVIEW_DATA_POLICY` | — | Operator-approved models and repositories; model calls are refused without it in production |
| `GITHUB_TOKEN` · `GITHUB_WEBHOOK_SECRET` · `BOT_GITHUB_LOGIN` | — | Fetch PRs, verify webhooks, identify the bot. GitLab and Bitbucket equivalents exist |
| `REVIEW_ENABLE_POSTING` | `false` | Allow advisory PR comments |
| `REVIEW_POST_DETERMINISTIC_WHEN_MODEL_UNAVAILABLE` | `true` | If only the AI layer failed, still post deterministic scanner findings (marked; never an approval). `false` restores the strict rule |
| `REVIEW_ENABLE_REMEDIATION` · `REVIEW_ENABLE_EXPERIMENTAL_TESTS` | `false` | Disabled by design in production |
| `REVIEW_ENABLE_ADVERSARIAL_VERIFIER` | `true` | Challenge model-only findings; only ones the verifier agrees with are posted. Scanner findings are never put to a model vote |
| `SECONDARY_REVIEW_MODEL` · `SECURITY_REVIEW_MODEL` | — | Optional critic model for the verifier, and an optional stronger model for the security stage (backed up by `LLM_MODEL` on the same provider). Both need data-policy approval in production |
| `REVIEW_ENABLE_TICKET_COMPLIANCE` | `false` | Optional ticket acceptance-criteria stage |
| `REVIEW_MULTI_TENANT` · `REVIEW_TENANT_TOKENS` | `false` · — | Credential-bound tenants for the job queue (`tenant:sha256(token)`) |
| `SHADOW_MODE` | `false` | Run full reviews without posting |
| `QUEUE_DB_PATH` · `MAX_CONCURRENT_REVIEWS` · `MAX_QUEUE_CAPACITY` | — · `2` · `100` | Queue location and back-pressure |
| `REVIEW_QUEUE_SLA_SECONDS` | `300` | Queue-age threshold for alerts |
| `RAG_ENABLED` · `RAG_EMBEDDER` | `false` · `hashing` | Optional semantic context |

Monitoring and backup variables (`REVIEW_BACKUP_MARKER_FILE`, `REVIEW_METRICS_TOKEN_FILE`, `REVIEW_ALERTMANAGER_CONFIG`, `BACKUP_AGE_RECIPIENT`, `BACKUP_OFFHOST_COMMAND`) are described in [Deployment and operations](#deployment-and-operations).

## Deployment and operations

### Production with Docker Compose

[`docker-compose.yml`](docker-compose.yml) runs a hardened `web` container behind a Caddy reverse proxy with automatic TLS. It refuses to start until the release is pinned and the security settings are present:

```bash
export REVIEW_DOMAIN=review.example.com
export REVIEW_IMAGE=ghcr.io/hamza1713/ai-code-review-agent@sha256:<digest>
export REVIEW_IMAGE_DIGEST=sha256:<digest>
export REVIEW_DEPLOYED_COMMIT=<git-sha>
export REVIEW_API_TOKEN=<random, at least 32 characters>
export REVIEW_ALLOWED_REPOSITORIES=github:github.com/owner/repo
export GITHUB_TOKEN=... GITHUB_WEBHOOK_SECRET=... BOT_GITHUB_LOGIN=...
export LLM_MODEL=gemini/gemini-3.8-flash
export REVIEW_DATA_POLICY_FILE=/etc/review/data-policy.json

docker compose up -d
```

The container is read-only, runs as a non-root user with all capabilities dropped and `no-new-privileges`, has CPU, memory and PID limits, and keeps its SQLite database on the `/data` volume. Run one Uvicorn worker; the queue and rate limiter are per process. See [`docs/SCALING.md`](docs/SCALING.md) for the limits of a single node.

### Releases

Pushing a `v*` tag runs [`release.yml`](.github/workflows/release.yml):
1. Every CI gate runs.
2. The exact smoke-tested image is pushed to GHCR. It is not rebuilt.
3. The image is signed with cosign (keyless) and gets SPDX SBOM and build-provenance attestations.
4. A GitHub Release is created with a release record bound to the registry digest.

The record stays `AWAITING_OPERATOR_APPROVAL`; nothing deploys automatically. Verify before deploying:

```bash
cosign verify ghcr.io/hamza1713/ai-code-review-agent@sha256:<digest> \
  --certificate-identity-regexp '^https://github.com/hamza1713/AI-Code-Review-Agent/\.github/workflows/release\.yml@refs/tags/v' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The full procedure, including bundle verification and approval, is in [`docs/RELEASE_GATES.md`](docs/RELEASE_GATES.md).

### Monitoring

`GET /api/metrics/prometheus` (operator token) exports queue depth and age, worker and database health, uncertain publications, reaction-poll lag, active alert codes and the last off-host backup time. The optional stack adds Prometheus and Alertmanager on the internal network:

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

Set `REVIEW_METRICS_TOKEN_FILE` to a file holding the operator token. Point `REVIEW_ALERTMANAGER_CONFIG` at a copy of [`deploy/monitoring/alertmanager.yml`](deploy/monitoring/alertmanager.yml) with your real webhook. [`alerts.yml`](deploy/monitoring/alerts.yml) covers the thresholds in [`docs/OPERATIONS.md`](docs/OPERATIONS.md), and CI unit-tests the rules with `promtool`. Disk and OOM alerts need a host exporter.

### Backups

[`scripts/backup_offhost.sh`](scripts/backup_offhost.sh) runs on the Docker host (for example, daily from cron):
1. Takes an online SQLite backup.
2. Encrypts it with [age](https://age-encryption.org) to `BACKUP_AGE_RECIPIENT` and deletes the plaintext.
3. Uploads it with `BACKUP_OFFHOST_COMMAND`, for example `rclone copyto {file} offsite:review/{name}`.
4. Only then writes the marker that clears the backup alert.

Restore with `review-db restore`. Use `--dry-run` to print the steps first. Keep the age private key off the host.

Runbooks: [`docs/OPERATIONS.md`](docs/OPERATIONS.md) (backup, restore, rollback, incidents), [`docs/PILOT_RUNBOOK.md`](docs/PILOT_RUNBOOK.md) (shadow and advisory rollout), [`docs/SECURE_OPERATION.md`](docs/SECURE_OPERATION.md).

## Security model

| Control | Where | Default |
| :--- | :--- | :--- |
| Operator bearer token, constant-time compare | `REVIEW_API_TOKEN` | Required in production |
| Credential-bound tenants (not header-selected) | `REVIEW_TENANT_TOKENS` | Off |
| Webhook HMAC or token verification | `*_WEBHOOK_SECRET` | Required for webhooks |
| Repository and host allowlist | `REVIEW_ALLOWED_REPOSITORIES`, `REVIEW_ALLOWED_HOSTS` | Required in production |
| Model and data-transfer approval | `REVIEW_DATA_POLICY`, [`DATA_TRANSFER_POLICY.md`](docs/DATA_TRANSFER_POLICY.md) | Required in production |
| Prompt-injection hardening | Trojan Source stripping, canary-tagged untrusted input (diff and function context) | On |
| Model claims verified before posting | Adversarial verifier; scanner evidence never put to a model vote | On |
| Request size and time limits | Gateway middleware | On |
| Advisory only | `COMMENT` reviews; no merge-blocking statuses | Always |
| Posting, remediation, sandbox execution | `REVIEW_ENABLE_*` | Off |
| Supply chain | Locked dependencies, `pip-audit --strict`, `npm audit`, gitleaks, digest-pinned images, signed releases | CI |

Please do not report security vulnerabilities in public issues. Contact the maintainer privately through their GitHub profile.

## Evaluation

| Suite | Location | Purpose |
| :--- | :--- | :--- |
| Synthetic regression | [`samples/benchmarks/`](samples/benchmarks/), [`BENCHMARK_REPORT.md`](BENCHMARK_REPORT.md) | 14 seeded-defect diffs; checks the scanners still catch known patterns |
| Public PR corpus v2 | [`samples/evaluation/public-pr-v2/`](samples/evaluation/public-pr-v2/) | 120 frozen, licensed PRs (40 each from Flask, HTTPX and Requests); 20 development, 100 held out |
| Deterministic evaluators | [`eval/deterministic_evaluators.py`](src/code_review_agent/eval/deterministic_evaluators.py) | Line validity, suggestion compilation, grounding |
| LLM-as-judge | [`eval/custom_metrics.py`](src/code_review_agent/eval/custom_metrics.py), `tests/eval/` | Optional (`eval` extra) |

CI enforces two gates on the 20 development PRs ([`run_public_pr_eval_v2.py --strict`](scripts/run_public_pr_eval_v2.py)):

- **Prediction drift.** The deterministic findings must match the committed baseline in [`evaluation-runs/`](evaluation-runs/). When a change alters them on purpose, rerun with `--update-baseline` and commit the new capture in the same PR.
- **Quality.** Once the corpus is adjudicated by two independent reviewers plus an adjudicator, precision and the false-alarm rate on clean PRs must meet the owner-set limits in [`quality-thresholds.json`](evaluation-runs/quality-thresholds.json). Until then the gate reports `AWAITING_LABELS`.

> [!WARNING]
> The synthetic suite's 100% scores are regression checks, not a quality claim. See [`docs/EVALUATION_PROTOCOL_V2.md`](docs/EVALUATION_PROTOCOL_V2.md) and [`docs/LABELING_GUIDE.md`](docs/LABELING_GUIDE.md) for the formal method.

### Real-PR benchmark

An informal benchmark guided the recent quality work. It ran through the real review service, with verified full-source snapshots:
- **9 real security fixes** from public Python projects, reversed so the diff reintroduces the original bug (10 defects: YAML deserialization, command injection, a hardcoded password, path traversal, XSS, SQL injection);
- **11 recent merged PRs** from Rich, Click, Starlette, pytest, Black and Werkzeug.

| | First run | Current |
| :--- | :--- | :--- |
| Seeded vulnerabilities caught by the deterministic layer | 4 / 10 | **8 / 10** |
| Clean PRs with any deterministic finding | 4 / 11 | **0 / 11** |
| AI crew results kept (not discarded by guardrails) | 0 / 20 | completes when the provider is healthy |
| Clean PRs with a posted AI comment (completed runs) | 3 / 11 | **0 / 7** |
| Posted AI-run findings that were correct (completed runs) | — | **4 / 4** |

The two remaining misses are a subtle SQLAlchemy `text()` bind-parameter injection and an unvalidated file extension. Caveats: 20 PRs is small, one reviewer judged the results, and reversed fixes stand in for real vulnerable PRs. The AI-layer numbers depend on provider capacity: several runs hit Gemini 429 and 503 errors on the test key.

## Development

```bash
uv run pytest                                  # fast tier (excludes `slow`)
uv run pytest -q -o addopts='' tests/          # full suite, as CI runs it
uv run ruff check src tests scripts
uv run mypy --ignore-missing-imports src/code_review_agent
uv run python scripts/run_public_pr_eval_v2.py --split development --strict

npm --prefix frontend ci
npm --prefix frontend run lint                 # oxlint --deny-warnings
npm --prefix frontend run build                # tsc + vite build into frontend/dist
npm --prefix frontend run test:e2e             # Playwright, desktop and mobile
```

Set `PYTHON_DOTENV_DISABLED=1` if your local `.env` interferes with tests. Pytest markers: `slow`, `sandbox_integration`, `eval`, `deterministic_eval`.

**CI** ([`ci.yml`](.github/workflows/ci.yml)) runs on every push and pull request:

| Job | Checks |
| :--- | :--- |
| `python` | Full suite on Python 3.10–3.13; eval drift and quality gates (3.12) |
| `static` | Ruff, mypy, `pip-audit --strict`, `promtool` alert-rule tests |
| `secrets` | Gitleaks over the full history |
| `image-and-recovery` | Sandbox isolation tests, recovery drill, production image build and authenticated smoke test |
| `path-security` | Path validation on Linux and Windows |
| `frontend` | Build, lint, `npm audit`, Playwright |
| `release-record` | Hashed evidence bundle awaiting operator approval |

**Things to know before changing code**
- `frontend/dist/` is committed and served by the backend. Rebuild and commit it after any `frontend/src` change.
- Every behaviour change ships with a test; every new environment variable goes into `.env.example`, this README and, if it applies in production, `docker-compose.yml`.
- Keep `samples/evaluation/**` and `*.sh` files in LF line endings (enforced by `.gitattributes`). On Windows, a CRLF checkout of the corpus fails its hash check.
- Treat auth, data policy, the queue, publication and release gates as sensitive areas. [`AGENTS.md`](AGENTS.md) lists what not to touch and why.

## Project layout

```text
src/code_review_agent/
  webhook_server.py        FastAPI app, routes, webhooks, UI hosting
  gateway_security.py      auth, tenant routes, request limits
  main.py                  PRCodeReviewFlow orchestrator and CLI
  review_service.py        review execution and response building
  llm_factory.py           provider clients and same-provider fallback
  webhook_queue.py         durable SQLite queue and outbox
  tools/                   SAST, AST, Bandit, Ruff, Semgrep, supply chain, AI defects
  crews/code_review_crew/  agents, tasks, guardrails, tool registry, verifier
  review_policy.py         what may be posted, and why not
  review_sanitizer.py      per-item repair of model output
  context_engine/          code graph, changed-function context, optional RAG
  synthesis/               deterministic reconciler
  calibration/ eval/ governance/ observability/ platform/ security/ ...
frontend/                  React workbench (src/) and committed build (dist/)
tests/                     pytest suite; tests/eval/ for model evaluations
samples/                   benchmark diffs and frozen evaluation corpora
evaluation-runs/           drift baseline, benchmark report, quality thresholds
deploy/                    Caddyfile and monitoring configs
scripts/                   dev launchers, release and gate tooling, backup, evaluation
docs/                      architecture, operations, security and evaluation docs
```

## Documentation

| Document | Topic |
| :--- | :--- |
| [`AGENTS.md`](AGENTS.md) | Handoff context: current state, conventions, decisions, next tasks |
| [`docs/ARCHITECTURE_AND_STRUCTURE.md`](docs/ARCHITECTURE_AND_STRUCTURE.md) · [`docs/PRODUCTION_ARCHITECTURE.md`](docs/PRODUCTION_ARCHITECTURE.md) | Architecture and production topology |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) · [`docs/PILOT_RUNBOOK.md`](docs/PILOT_RUNBOOK.md) | Running the service and rolling out a pilot |
| [`docs/SECURE_OPERATION.md`](docs/SECURE_OPERATION.md) · [`docs/DATA_TRANSFER_POLICY.md`](docs/DATA_TRANSFER_POLICY.md) | Security and data handling |
| [`docs/RELEASE_GATES.md`](docs/RELEASE_GATES.md) | Release evidence, approval and signed releases |
| [`docs/EVALUATION_PROTOCOL_V2.md`](docs/EVALUATION_PROTOCOL_V2.md) · [`docs/LABELING_GUIDE.md`](docs/LABELING_GUIDE.md) | Evaluation method and human labeling |
| [`docs/SCALING.md`](docs/SCALING.md) | Single-node limits and the multi-node plan |
| [`reports/`](reports/) | Project report and handoff context (Markdown and PDF) |

## Limitations

- **No formal quality study yet.** The [real-PR benchmark](#real-pr-benchmark) is informal; the labeling and scoring tooling for a human-labelled study is ready, but the labels are not.
- **Python-first.** Deep analysis (AST, Bandit, Ruff, test generation) is Python only. Other languages, including TypeScript, get regex SAST, governance rules and the code graph.
- **The AI layer depends on provider capacity.** Rate limits or overloads leave model findings unverified, so they aren't posted. A small verifier model can also refute real but subtle bugs, so set `SECONDARY_REVIEW_MODEL` to a stronger model.
- **Regex findings are heuristic** and can be false positives.
- **Single node.** SQLite queue, one worker process. Tenant isolation covers the job queue only; calibration, suppression, pilot and telemetry data are shared, so run separate deployments for mutually untrusted teams.
- **One shared operator token.** There are no per-user accounts, roles or SSO yet. GitHub access uses a token, not a GitHub App.
- **LLM output varies** between runs and providers. The deterministic layer limits this variance but does not remove it.
- **Sandboxed test execution and auto-remediation** exist but are disabled until they pass their own release gates.

## Roadmap

- [x] Fail-closed analysis, publication policy, auth, allowlists and secret scanning
- [x] Grounded analysis: bounded tool loop, Tree-Sitter graph, AI-era detectors
- [x] Trust and operations: shadow mode, calibration loop, circuit breaker, telemetry
- [x] Security audit closure (K1–K17), credential-bound tenancy, labeling workbench
- [x] Pilot readiness: GA default model, CI drift and quality gates, signed GHCR releases, Prometheus alerts, encrypted off-host backups
- [x] Real-PR quality work: AI output no longer discarded wholesale, per-item repair, accurate anchoring, nitpick filter, adversarial verification, new web-sink rules, whole-function context, posting during AI outages
- [ ] Deep analysis for TypeScript/JavaScript
- [ ] Larger benchmark (200+ PRs), CI gate on its numbers, comparison with other review tools
- [ ] Measured quality: label the development PRs, publish precision and false-alarm rate with intervals, set CI thresholds
- [ ] Shadow pilot on 1–3 real repositories
- [ ] Multi-customer readiness: GitHub App, per-user auth and roles, tenant-scoped stores, Postgres queue

## Contributing

1. Create a feature branch from `main`.
2. Run `uv sync --dev` and `npm --prefix frontend ci`.
3. Make the change with tests. Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat(scope): ...`, `fix: ...`, `docs: ...`).
4. Run the checks from [Development](#development).
5. Open a pull request. CI and this project's own reviewer will check it.

## License

Apache License 2.0. See [`LICENSE`](LICENSE).
