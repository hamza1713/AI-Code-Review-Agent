"""
Data models and state schemas for the Code Review Flow, Quick Security Pattern Scanner,
AST Code Graph, Governance Rules Engine, and Telemetry.
"""

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from code_review_agent.review_contracts import (
    FileCoverage,
    ReviewerProfile,
    ReviewInputSnapshot,
)

# --- Diff & AST Structures ---


class DiffHunk(BaseModel):
    """Represents a contiguous block of diff lines in a file."""

    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    header: str
    lines: list[str] = Field(default_factory=list)


class FileDiff(BaseModel):
    """Represents changes in a single file."""

    source_file: str
    target_file: str
    is_new_file: bool = False
    is_deleted_file: bool = False
    is_renamed_file: bool = False
    hunks: list[DiffHunk] = Field(default_factory=list)
    added_lines_count: int = 0
    deleted_lines_count: int = 0
    raw_patch: str = ""


class ParsedPR(BaseModel):
    """Structured representation of an entire PR diff."""

    files: list[FileDiff] = Field(default_factory=list)
    total_added: int = 0
    total_deleted: int = 0
    files_changed: int = 0


# --- Code Graph & Context Engine Structures ---


class SymbolInfo(BaseModel):
    """Represents an AST symbol (function, method, class) in the codebase."""

    name: str = Field(..., description="Name of the symbol")
    qualified_name: str | None = Field(
        default=None,
        description="Fully-qualified identifier (e.g. path/to/file.py:ClassName.function_name)",
    )
    kind: str = Field(..., description="'function', 'class', or 'method'")
    file_path: str = Field(..., description="File path where symbol is declared")
    line_start: int = Field(..., description="Starting line number")
    line_end: int = Field(..., description="Ending line number")
    docstring: str | None = Field(default=None, description="Docstring if available")
    parameters: list[str] = Field(
        default_factory=list, description="Function parameters"
    )
    callers: list[str] = Field(
        default_factory=list, description="Functions that call this symbol"
    )
    callees: list[str] = Field(
        default_factory=list, description="Functions called by this symbol"
    )


class CodeGraphSummary(BaseModel):
    """Summary of the indexed repository graph."""

    files_indexed: int = 0
    symbols_count: int = 0
    impacted_callers: dict[str, list[str]] = Field(
        default_factory=dict,
        description="Mapping of modified functions to their cross-file callers",
    )


def compute_finding_fingerprint(
    file_path: str = "",
    rule_id: str = "",
    snippet: str = "",
    line_number: int = 0,
    **kwargs: Any,
) -> str:
    """Compute a deterministic, location-resilient 16-character SHA-256 fingerprint for a finding."""
    fp_arg = kwargs.get("file_path", file_path)
    rule_arg = kwargs.get("rule_id", rule_id)
    # Detect inverted positional arguments
    if fp_arg and any(
        prefix in fp_arg for prefix in ("SEC-", "QUAL-", "ARCH-", "GOV-", "SAST-")
    ):
        fp_arg, rule_arg = rule_arg, fp_arg
    norm_path = Path(fp_arg).as_posix() if fp_arg else "unknown"
    norm_snippet = " ".join((snippet or "").strip().split())
    raw = f"{norm_path}:{rule_arg}:{norm_snippet}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# --- Governance & Custom Rules Structures ---


class RuleViolation(BaseModel):
    """Represents a violation of a project custom rule (.code-review.yaml)."""

    rule_id: str = Field(
        ..., description="Rule identifier (e.g., custom-no-raw-queries)"
    )
    rule_name: str = Field(..., description="Human-readable rule name")
    severity: str = Field(
        default="WARNING", description="'BLOCKING', 'WARNING', or 'INFO'"
    )
    file_path: str = Field(..., description="File where violation was found")
    line_number: int = Field(..., description="Line number of violation")
    description: str = Field(..., description="Explanation of why the rule failed")
    suggested_fix: str = Field(..., description="Actionable fix recommendation")
    snippet: str = Field(
        default="", description="Code snippet triggering the violation"
    )
    fingerprint: str | None = Field(
        default=None, description="Deterministic fingerprint"
    )

    def model_post_init(self, __context: Any) -> None:
        if not self.fingerprint:
            self.fingerprint = compute_finding_fingerprint(
                self.file_path,
                self.rule_id,
                self.snippet or self.suggested_fix,
                self.line_number,
            )


class FindingLifecycleResult(BaseModel):
    """Encapsulates categorized findings across PR revisions."""

    new: list[Any] = Field(default_factory=list)
    resolved: list[Any] = Field(default_factory=list)
    regressed: list[Any] = Field(default_factory=list)
    suppressed: list[Any] = Field(default_factory=list)
    unchanged: list[Any] = Field(default_factory=list)
    current: list[Any] = Field(default_factory=list)

    def __getitem__(self, item: str) -> list[Any]:
        return getattr(self, item)


# --- SAST & Security / Quality Findings ---


class SastFinding(BaseModel):
    """Deterministic security, quality, or architecture defect finding."""

    rule_id: str = Field(
        ..., description="Unique rule identifier (e.g., SAST-SQLI-001, QUAL-NPLUS1-001)"
    )
    cwe: str = Field(
        default="", description="Common Weakness Enumeration ID (e.g., CWE-89)"
    )
    category: str = Field(
        default="SECURITY",
        description="Finding category: 'SECURITY', 'QUALITY', 'ARCHITECTURE', 'GOVERNANCE'",
    )
    name: str = Field(default="", description="Short human-readable finding name")
    description: str = Field(..., description="Defect or vulnerability description")
    severity: str = Field(
        ..., description="Severity level: 'LOW', 'MEDIUM', 'HIGH', or 'CRITICAL'"
    )
    file_path: str = Field(..., description="Relative path of affected file")
    line_number: int = Field(..., description="Target line number in the new file")
    snippet: str = Field(
        default="", description="Code snippet containing the vulnerability"
    )
    fix_recommendation: str = Field(
        ..., description="Remediation steps or suggested replacement code"
    )
    analyzer_source: str = Field(
        default="regex",
        description="Source tool: 'semgrep', 'bandit', 'ast', 'regex', etc.",
    )
    finding_id: str | None = None
    pr_id: str | None = None
    publication_status: str = "UNPUBLISHED"
    publication_reasons: list[str] = Field(default_factory=list)
    blocking: bool = False
    evidence_grade: Literal["HEURISTIC", "REPRODUCED"] = "HEURISTIC"
    evidence_provenance: dict[str, Any] = Field(default_factory=dict)
    fingerprint: str | None = Field(
        default=None,
        description="Deterministic 16-char fingerprint for tracking across commits",
    )
    lifecycle_status: Literal["NEW", "RESOLVED", "REGRESSED", "SUPPRESSED"] = Field(
        default="NEW", description="Finding lifecycle status across PR revisions"
    )

    def model_post_init(self, __context: Any) -> None:
        if not self.fingerprint:
            self.fingerprint = compute_finding_fingerprint(
                self.file_path, self.rule_id, self.snippet, self.line_number
            )


def compute_finding_lifecycle(
    current_findings: list[Any] | None = None,
    previous_findings: list[Any] | None = None,
    *,
    prior_findings: list[Any] | None = None,
    suppressed_fingerprints: Iterable[str] | None = None,
) -> FindingLifecycleResult:
    """
    Compare findings across PR revisions by deterministic fingerprint.
    Categorizes findings into: NEW, RESOLVED, REGRESSED, and SUPPRESSED.
    """
    # Accommodate flexible positional or keyword usage
    curr = current_findings or []
    prev = prior_findings if prior_findings is not None else (previous_findings or [])
    suppressed_set = set(suppressed_fingerprints or [])

    prev_by_fp = {}
    for f in prev:
        fp = getattr(f, "fingerprint", None)
        if fp:
            prev_by_fp[fp] = f

    new_list = []
    regressed_list = []
    suppressed_list = []
    unchanged_list = []
    current_processed = []

    for item in curr:
        finding = item.model_copy() if hasattr(item, "model_copy") else item
        fp = getattr(finding, "fingerprint", None)
        if not fp and hasattr(finding, "file_path") and hasattr(finding, "rule_id"):
            fp = compute_finding_fingerprint(
                finding.file_path, finding.rule_id, getattr(finding, "snippet", "")
            )
            finding.fingerprint = fp

        if fp and fp in suppressed_set:
            finding.lifecycle_status = "SUPPRESSED"
            suppressed_list.append(finding)
        elif not fp or fp not in prev_by_fp:
            finding.lifecycle_status = "NEW"
            new_list.append(finding)
        else:
            prev_item = prev_by_fp[fp]
            prev_status = getattr(prev_item, "lifecycle_status", "NEW")
            if prev_status == "RESOLVED":
                finding.lifecycle_status = "REGRESSED"
                regressed_list.append(finding)
            else:
                unchanged_list.append(finding)

        current_processed.append(finding)

    curr_fps = {
        getattr(f, "fingerprint", None) for f in curr if getattr(f, "fingerprint", None)
    }
    resolved_list = []
    for fp, prev_finding in prev_by_fp.items():
        if fp not in curr_fps and fp not in suppressed_set:
            resolved_copy = (
                prev_finding.model_copy()
                if hasattr(prev_finding, "model_copy")
                else prev_finding
            )
            resolved_copy.lifecycle_status = "RESOLVED"
            resolved_list.append(resolved_copy)

    return FindingLifecycleResult(
        new=new_list,
        resolved=resolved_list,
        regressed=regressed_list,
        suppressed=suppressed_list,
        unchanged=unchanged_list,
        current=current_processed,
    )


# --- Inline GitHub Comments ---


class InlineComment(BaseModel):
    """Line-level review comment compatible with GitHub REST API."""

    path: str = Field(..., description="Target file path (e.g., app/user_auth.py)")
    line: int = Field(
        ..., description="Line number of the new file to attach comment to"
    )
    side: str = Field(
        default="RIGHT", description="Diff side: 'RIGHT' (new) or 'LEFT' (old)"
    )
    severity: str = Field(
        default="WARNING", description="'INFO', 'WARNING', or 'CRITICAL'"
    )
    comment_body: str = Field(..., description="Explanation of the issue or feedback")
    why: str | None = Field(
        default=None,
        description="One-sentence plain-English explanation of the causal mechanism",
    )
    suggestion_code: str | None = Field(
        default=None,
        description="Suggested replacement code (will be rendered in GitHub suggestion blocks)",
    )
    fingerprint: str | None = Field(
        default=None, description="Deterministic fingerprint hash"
    )
    lifecycle_status: Literal["NEW", "RESOLVED", "REGRESSED", "SUPPRESSED"] = Field(
        default="NEW", description="Lifecycle state of this comment"
    )

    def to_github_markdown(self) -> str:
        """Format comment into GitHub-flavored Markdown with 1-click suggestion block and fingerprint metadata."""
        badge = (
            "🚨 **CRITICAL**"
            if self.severity == "CRITICAL"
            else (
                "⚠️ **WARNING**" if self.severity == "WARNING" else "💡 **SUGGESTION**"
            )
        )
        md = f"{badge}: {self.comment_body}\n"
        if self.suggestion_code:
            md += f"\n```suggestion\n{self.suggestion_code.strip()}\n```\n"
        if self.fingerprint:
            md += f"\n<!-- ai-code-review:fingerprint:{self.fingerprint} -->\n<sub>Fingerprint: `{self.fingerprint}`</sub>"
        return md


def extract_fingerprint_from_comment(comment_body: str) -> str | None:
    """Extract embedded deterministic fingerprint from a review comment body."""
    if not comment_body:
        return None
    match = re.search(
        r"<!--\s*ai-code-review:fingerprint:([a-f0-9]{8,64})\s*-->",
        comment_body,
        re.IGNORECASE,
    )
    if match:
        return match.group(1).lower()
    match2 = re.search(
        r"Fingerprint:\s*`([a-f0-9]{8,64})`", comment_body, re.IGNORECASE
    )
    if match2:
        return match2.group(1).lower()
    return None


# --- Crew Output Schemas ---


class CodeQualityJSON(BaseModel):
    """Output schema for Senior Developer code quality analysis."""

    critical_issues: list[str] = Field(
        default_factory=list,
        description="List of severe bugs, architectural flaws, or maintainability violations",
    )
    minor_issues: list[str] = Field(
        default_factory=list,
        description="List of minor suggestions, style fixes, or cosmetic improvements",
    )
    reasoning: str = Field(
        ..., description="Detailed explanation of code quality assessments"
    )
    cross_file_risks: list[str] = Field(
        default_factory=list,
        description="Potential ripple effects and risks identified across caller files",
    )
    inline_suggestions: list[InlineComment] = Field(
        default_factory=list,
        description="Line-level code quality improvement suggestions",
    )


class SecurityVulnerability(BaseModel):
    """Detailed schema for an individual security vulnerability."""

    description: str = Field(..., description="Vulnerability description")
    risk_level: str = Field(
        ..., description="Risk severity rating: low, medium, high, critical"
    )
    evidence: str = Field(
        ..., description="Specific line or code snippet demonstrating the vulnerability"
    )
    matched_by: list[str] = Field(
        default_factory=list,
        description="Rule IDs or analyzers that contributed to this finding",
    )
    line_number: int | None = Field(
        default=None, description="Line number in the modified file"
    )
    file_path: str | None = Field(default=None, description="Path to the file")


class ReviewSecurityJSON(BaseModel):
    """Output schema for Security Engineer vulnerability assessment."""

    security_vulnerabilities: list[SecurityVulnerability] = Field(
        default_factory=list, description="List of identified security vulnerabilities"
    )
    blocking: bool = Field(
        ..., description="Whether security vulnerabilities should block PR approval"
    )
    highest_risk: str = Field(
        ...,
        description="Highest detected risk level among all vulnerabilities ('low', 'medium', 'high', 'critical', 'none')",
    )
    security_recommendations: list[str] = Field(
        default_factory=list,
        description="Actionable remediation steps to patch security flaws",
    )
    inline_security_comments: list[InlineComment] = Field(
        default_factory=list,
        description="Line-level security comments with suggested code fixes",
    )


class Fix(BaseModel):
    """Actionable fix item generated by the Tech Lead."""

    description: str = Field(
        ..., description="Summary of the defect or vulnerability to fix"
    )
    solutions: str = Field(
        ..., description="Concrete code or architectural solution proposed"
    )
    explanation: str = Field(..., description="Rationale for the chosen solution")
    file_path: str | None = Field(default=None, description="File path to fix")
    line_number: int | None = Field(default=None, description="Line number to fix")


class SummarizedFindingsJSON(BaseModel):
    """Consolidated findings schema generated by the Tech Lead."""

    verdict: Literal["APPROVE", "REQUEST CHANGES", "ESCALATE"] | None = Field(
        default=None,
        description="Explicit merge verdict: APPROVE, REQUEST CHANGES, or ESCALATE",
    )
    blocking_reasons: list[str] = Field(
        default_factory=list,
        description="Explicit blocking reasons or security/governance violations preventing approval",
    )
    confidence: int = Field(
        default=50,
        ge=0,
        le=100,
        description="Confidence score between 0 and 100 for merging the PR",
    )
    confidence_breakdown: str | None = Field(
        default=None,
        description="Arithmetic breakdown explaining how the confidence score was derived",
    )
    findings: str = Field(
        default="Code review completed.",
        description="Executive summary synthesizing code quality, security, and rule checks",
    )
    coverage_gaps: list[str] = Field(
        default_factory=list,
        description="Potential gaps or areas not covered by upstream analysis",
    )
    fix: list[Fix] = Field(
        default_factory=list,
        description="Ordered list of required and recommended fixes",
    )
    recommendations: list[str] = Field(
        default_factory=list,
        description="Additional architectural or organizational recommendations",
    )
    inline_comments: list[InlineComment] = Field(
        default_factory=list,
        description="Consolidated list of inline comments to post to GitHub PR",
    )
    suggested_unit_tests: str | None = Field(
        default=None,
        description="Automated pytest test suite covering modified functions and regression cases",
    )


# --- Empirical Test Sandbox & Evidence Badges ---


class TestExecutionResult(BaseModel):
    """Result of running generated unit tests in the isolated sandbox."""

    __test__ = False
    executed: bool = Field(default=False, description="Whether tests were executed")
    status: Literal["PASSED", "REPRODUCED_DEFECT", "ERROR", "TIMEOUT", "SKIPPED"] = (
        Field(
            default="SKIPPED",
            description="Execution status of the generated test suite",
        )
    )
    evidence_badge: Literal[
        "REPRODUCED",
        "PASSING",
        "UNVERIFIED",
        "HEURISTIC",
        "EMPIRICAL_ORIGINAL_PASSED",
        "HEALED_SYNTAX_REPAIRED",
        "HEALED_MOCK_STUBBED",
    ] = Field(
        default="HEURISTIC",
        description="Empirical evidence badge verifying findings groundedness",
    )
    trust_grade: Literal[
        "EMPIRICAL_ORIGINAL_PASSED",
        "HEALED_SYNTAX_REPAIRED",
        "HEALED_MOCK_STUBBED",
        "UNVERIFIED",
    ] = Field(default="UNVERIFIED", description="Four-tier evidence trust grading")
    original_test_suite: str | None = Field(
        default=None, description="Original unhealed synthesized unit test suite"
    )
    healed_test_suite: str | None = Field(
        default=None, description="Healed synthesized unit test suite actually executed"
    )
    mock_stub_warning: str | None = Field(
        default=None,
        description="Explicit warning if dependencies were stubbed in-memory",
    )
    tests_run: int = Field(default=0, description="Total number of tests executed")
    failures: int = Field(default=0, description="Number of failed tests")
    errors: int = Field(
        default=0, description="Number of test execution or collection errors"
    )
    duration_seconds: float = Field(
        default=0.0, description="Execution runtime in seconds"
    )
    stdout: str = Field(default="", description="Captured standard output from pytest")
    stderr: str = Field(default="", description="Captured standard error from pytest")
    summary_message: str = Field(
        default="", description="Human-readable summary of empirical test results"
    )
    self_healed: bool = Field(
        default=False, description="Whether the test suite was automatically healed"
    )
    heal_attempts: int = Field(
        default=0, description="Number of self-healing iterations performed"
    )


# --- Remediation Safety & Rollback Structures ---


class StructuredPatch(BaseModel):
    """Structured AST/JSON patch specification for deterministic automated remediations."""

    file_path: str = Field(..., description="Target repository file path to patch")
    expected_old_text: str = Field(
        ..., description="Exact original code block expected to be replaced"
    )
    replacement_text: str = Field(..., description="Verified replacement code block")
    target_line: int | None = Field(
        default=None, description="1-indexed target line number"
    )
    fingerprint: str | None = Field(
        default=None, description="Associated finding fingerprint"
    )


class RollbackManifest(BaseModel):
    """Audit record and rollback manifest for automated remediation commits."""

    remediation_id: str = Field(
        ..., description="Unique remediation operation identifier"
    )
    repo_id: str = Field(
        ..., description="Normalized repository identifier (owner/repo)"
    )
    pr_id: str | None = Field(default=None, description="Pull request number or ID")
    branch: str = Field(..., description="Branch the remediation commit was pushed to")
    file_path: str = Field(..., description="Repository file path that was modified")
    blob_sha_before: str = Field(
        ..., description="SHA-256 hash or blob SHA of the file before patch"
    )
    commit_sha_after: str = Field(
        ..., description="Commit SHA produced by the remediation"
    )
    actor: str = Field(
        ..., description="Identity of user or bot initiating remediation"
    )
    timestamp: float = Field(..., description="UTC timestamp of the remediation commit")
    expected_old_text: str = Field(
        ..., description="Original code before patch (for rollback)"
    )
    replacement_text: str = Field(..., description="Replacement code applied")
    status: str = Field(default="COMMITTED", description="'COMMITTED' or 'ROLLED_BACK'")


# --- Telemetry & Metrics ---


class TelemetryMetrics(BaseModel):
    """Telemetry, latency, and token cost tracking metrics."""

    duration_seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = None
    token_usage_source: str = "UNAVAILABLE"
    cost_source: str = "UNAVAILABLE"
    pricing_as_of: str | None = None
    model_used: str = "gemini/gemini-3.8-flash"
    # Every model that answered this review; more than the primary means the
    # configured LLM_FALLBACK_MODEL stepped in.
    models_used: list[str] = Field(default_factory=list)
    fallback_used: bool = False
    sast_findings_count: int = 0
    rule_violations_count: int = 0
    inline_comments_count: int = 0
    final_verdict: str = ""


# --- Flow State ---


class ReviewState(BaseModel):
    """State tracked across the entire CrewAI Flow lifecycle."""

    tenant_id: str = Field(default="default", description="Tenant identifier for multi-tenant isolation")
    zdr_enforced: bool = Field(default=True, description="Whether Zero Data Retention is enforced")
    analysis_mode: Literal["deterministic", "model", "combined"] = "combined"
    evaluation_mode: bool = False
    context_verified: bool = False
    input_snapshot: ReviewInputSnapshot | None = None
    reviewer_profile: ReviewerProfile | None = None
    findings: list[SastFinding] = Field(default_factory=list)
    analyzer_status: dict[str, str] = Field(default_factory=dict)
    analysis_complete: bool = True
    pr_file_path: str = Field(
        default="samples/sql_injection_pr.txt",
        description="Path to the local PR diff file (if reviewing locally)",
    )
    pr_url: str | None = Field(
        default=None,
        description="Full URL or 'owner/repo/pull/123' if reviewing a live GitHub PR",
    )
    pr_metadata: dict[str, Any] = Field(
        default_factory=dict, description="GitHub PR metadata"
    )
    pr_content: str = Field(default="", description="Raw text content of the PR diff")
    parsed_pr: ParsedPR | None = Field(
        default=None,
        description="Parsed diff structure with files, hunks, and line number mappings",
    )
    code_graph_context: dict[str, Any] = Field(
        default_factory=dict,
        description="Cross-file caller and dependency graph context",
    )
    sast_findings: list[SastFinding] = Field(
        default_factory=list, description="Quick Security Pattern Scanner results"
    )
    rule_violations: list[RuleViolation] = Field(
        default_factory=list,
        description="Violations of project custom rules (.code-review.yaml)",
    )
    errors: list[str] = Field(
        default_factory=list,
        description="List of error messages encountered during flow execution",
    )
    review_result: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured dictionary holding review results (simple or crew)",
    )
    summarized_findings: SummarizedFindingsJSON | None = Field(
        default=None, description="Typed Tech Lead synthesized review output"
    )
    quality_review: CodeQualityJSON | None = Field(
        default=None, description="Typed Senior Developer code quality review output"
    )
    security_review: ReviewSecurityJSON | None = Field(
        default=None, description="Typed Security Engineer vulnerability review output"
    )
    sast_context: str = Field(
        default="", description="Pre-computed SAST vulnerability context string"
    )
    rules_context: str = Field(
        default="", description="Pre-computed Governance rules context string"
    )
    team_memory_context: str = Field(
        default="",
        description="Pre-computed learned team conventions and best practices context",
    )
    ticket_context: str = Field(
        default="",
        description="Pre-computed ticket details and acceptance criteria context",
    )
    ticket_compliance: Any | None = Field(
        default=None,
        description="Requirement fulfillment and intent verification against linked ticket",
    )
    inline_comments: list[InlineComment] = Field(
        default_factory=list,
        description="Line-level inline review comments generated for GitHub",
    )
    generated_unit_tests: str = Field(
        default="", description="Generated pytest test suite for the modified code"
    )
    test_execution: TestExecutionResult | None = Field(
        default=None,
        description="Empirical sandbox test execution results and evidence badge",
    )
    sarif_output_path: str | None = Field(
        default=None, description="File path where SARIF report will be saved"
    )
    telemetry: TelemetryMetrics | None = Field(
        default=None,
        description="Telemetry and cost tracking metrics for the review run",
    )
    crew_needed: bool = Field(
        default=False,
        description="Flag indicating whether a full multi-agent crew was invoked",
    )
    tokens_used: dict[str, Any] = Field(
        default_factory=dict,
        description="Token consumption statistics from LLM executions",
    )
    final_answer: str = Field(
        default="", description="Final synthesized review decision and report"
    )
    github_review_submitted: bool = Field(
        default=False,
        description="Whether the review was posted to GitHub via REST API",
    )
    ai_threat_audit: dict[str, Any] | None = Field(
        default=None,
        description="Optional adversarial verifier cross-model consensus audit summary when enabled",
    )
    canary_verified: bool | None = Field(
        default=None,
        description="Whether canary prompt-injection enclosure was verified clean on LLM outputs",
    )
    repo_root: str | None = Field(
        default=None,
        description="Target root directory for AST Code Graph indexing (defaults to current dir if None)",
    )
    trusted_local_source: bool = Field(
        default=False,
        description=(
            "CLI --repo-root only: read full source from the operator's own working tree. "
            "Every diff line is still verified against those files."
        ),
    )


# --- Synchronous Review API Schemas ---


class CrossFileImpactSummary(BaseModel):
    """Cross-file impact analysis status and impacted caller map."""

    available: bool = Field(
        default=True,
        description="Whether cross-file impact analysis is available for this code",
    )
    is_python: bool = Field(
        default=True, description="Whether the analyzed diff or files are Python"
    )
    message: str = Field(
        default="",
        description="Informational message regarding AST cross-file dependency status",
    )
    impacted_callers: dict[str, list[str]] = Field(
        default_factory=dict, description="Map of modified functions to their callers"
    )


class ReviewAPIResponse(BaseModel):
    """Structured response returned by synchronous POST /api/review endpoint."""

    tenant_id: str = Field(
        default="default",
        description="Tenant identifier for multi-tenant isolation and billing",
    )
    zdr_attestation: dict[str, Any] | None = Field(
        default=None,
        description="Zero Data Retention and ephemeral quarantine attestation",
    )

    reviewer_profile: ReviewerProfile | None = None
    reviewer_profile_id: str | None = None
    input_snapshot_hash: str | None = None
    file_coverage: list[FileCoverage] = Field(default_factory=list)
    findings: list[SastFinding] = Field(default_factory=list)
    reconciled_findings: list[SastFinding] = Field(
        default_factory=list,
        description="Typed, deduplicated findings from deterministic synthesis (authoritative for UI)",
    )
    analysis_complete: bool = True
    analyzer_status: dict[str, str] = Field(default_factory=dict)
    analyzed_commit: str | None = None
    verdict: str = Field(
        ...,
        description="Executive merge verdict: 'APPROVE', 'REQUEST CHANGES', or 'ESCALATE'",
    )
    confidence_score: int = Field(..., description="Confidence score between 0 and 100")
    summary: str = Field(
        ...,
        description="Executive summary synthesizing code quality, security, and rule checks",
    )
    full_report: str | None = Field(
        default=None, description="Complete synthesized markdown PR review report"
    )
    pattern_findings_label: str = Field(
        default="Static scanner candidates (heuristic evidence; see analyzer_status)",
        description="Explicit honest capability label for pattern findings",
    )
    pattern_findings: list[SastFinding] = Field(
        default_factory=list, description="Quick Security Pattern Scanner findings"
    )
    governance_violations: list[RuleViolation] = Field(
        default_factory=list,
        description="Violations of team governance rules (.code-review.yaml)",
    )
    cross_file_impact: CrossFileImpactSummary = Field(
        default_factory=CrossFileImpactSummary,
        description="Cross-file AST impact analysis results",
    )
    ticket_compliance: Any | None = Field(
        default=None, description="Ticket compliance verification result"
    )
    generated_unit_tests: str | None = Field(
        default=None, description="Generated pytest unit test suite if available"
    )
    test_execution: TestExecutionResult | None = Field(
        default=None,
        description="Empirical sandbox test execution outcome and evidence badge",
    )
    inline_comments: list[InlineComment] = Field(
        default_factory=list,
        description="Line-level inline comments with suggested fixes",
    )
    telemetry: TelemetryMetrics | None = Field(
        default=None, description="Execution latency and token cost telemetry"
    )
    trace: dict[str, Any] | None = Field(
        default=None,
        description="Hierarchical multi-agent execution trace and decision tree",
    )
    reviewed_diff: str | None = Field(
        default=None, description="Raw diff or source file content that was reviewed"
    )
    ai_threat_audit: dict[str, Any] | None = Field(
        default=None,
        description="Optional adversarial verifier consensus telemetry when REVIEW_ENABLE_ADVERSARIAL_VERIFIER=true",
    )
    canary_verified: bool | None = Field(
        default=None,
        description="Canary prompt-injection delimiter verification status (True=clean, False=alert, None=not run)",
    )
    scope_note: str = Field(
        default=(
            "Scope Note: Review performed via heuristic regex pattern scanning, AST Code Graph indexer "
            "(Python only), and governance rules engine. Not a full dataflow SAST or formal verification engine."
        ),
        description="Permanent non-dismissible scope capability statement",
    )
