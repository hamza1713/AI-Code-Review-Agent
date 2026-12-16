"""Conservative advisory output boundary; candidates remain in the audit response."""

import re

from code_review_agent.config import verifier_enabled
from code_review_agent.diff_parser import DiffParser
from code_review_agent.models import InlineComment, ReviewAPIResponse


def _extract_inline_suggestion_code(fix_recommendation: str) -> str | None:
    """Extract optional 1-click code suggestion from markdown fences or code spans."""
    text = (fix_recommendation or "").strip()
    if not text:
        return None
    fenced = re.search(
        r"```(?:suggestion|[a-zA-Z0-9_+-]+)?\r?\n(.*?)\r?\n```",
        text,
        re.DOTALL,
    )
    if fenced:
        code = fenced.group(1).strip()
        return code or None
    for span in reversed(re.findall(r"`([^`\n]{3,})`", text)):
        cand = span.strip()
        if any(tok in cand for tok in ("(", "=", ".", "::", "->")):
            return cand
    return None


# A posted comment must describe something that goes wrong, not a preference.
# Hard signals always count: they name an attack or a concrete runtime failure.
_HARD_FAILURE = re.compile(
    r"attacker|inject|exploit|vulnerab|bypass|unauthori[sz]|\bleak|exfiltrat|overwrit"
    r"|\bcrash|exception|\braises?\b|\w+error\b|undefined|corrupt|data\s+loss"
    r"|deadlock|\brace\s+condition|\bhangs?\b|infinite\s+loop|denial\s+of"
    r"|none\s*type|\bnull\b|off-by-one|overflow",
    re.I,
)
# Soft signals ("error", "fails", "incorrect") count only without maintainability framing.
_SOFT_FAILURE = re.compile(
    r"errors?\b|incorrect|\bwrong\b|time[sd]?\s*out\b|\bfails?\b|failure|\bbroken\b|regression",
    re.I,
)
# Hedged, preference-style wording seen in model nitpicks on clean real PRs.
_NIT_FRAMING = re.compile(
    r"maintainab|readab|clarity|clarif|error[-\s]prone|prone\s+to|fragile|document"
    r"|simplif|best\s+practice|hard\s+to\s+(?:test|read|follow)|future\s+maintainers",
    re.I,
)
_LOW_SEVERITIES = {"MEDIUM", "LOW", "INFO"}


def is_llm_nitpick(finding) -> bool:
    """A model-only, non-security, low-severity remark that names no concrete failure.

    Real-PR testing showed these (documentation, naming, "clarity for future
    maintainers") made up most model comments on clean PRs. They stay in the
    report for humans but are not posted as PR comments. Findings corroborated
    by a deterministic scanner, security findings and HIGH/CRITICAL findings are
    never filtered here.
    """
    if (finding.analyzer_source or "") != "llm-crew":
        return False
    if finding.category == "SECURITY" or finding.cwe:
        return False
    if (finding.severity or "").upper() not in _LOW_SEVERITIES:
        return False
    text = " ".join(
        filter(None, [finding.name, finding.description, finding.fix_recommendation])
    )
    if _HARD_FAILURE.search(text):
        return False
    return bool(_NIT_FRAMING.search(text)) or not _SOFT_FAILURE.search(text)


def apply_finding_policy(
    response: ReviewAPIResponse,
    suppressed_fingerprints: set[str] | None = None,
    probation_rules: set[str] | None = None,
) -> ReviewAPIResponse:
    """Retain all candidates, expose rejection reasons, and build grounded comments."""
    parsed = DiffParser.parse_diff(response.reviewed_diff or "")
    changed = {
        (file.target_file, line): content
        for file in parsed.files
        for line, content in DiffParser.extract_added_lines_with_numbers(file)
    }
    seen = set()
    existing_comments_by_fp: dict[str, InlineComment] = {}
    existing_comments_by_loc: dict[tuple[str, int], InlineComment] = {}
    for ic in response.inline_comments or []:
        if ic.fingerprint:
            existing_comments_by_fp.setdefault(ic.fingerprint, ic)
        existing_comments_by_loc.setdefault((ic.path, ic.line), ic)
    comments = []
    for finding in response.findings:
        reasons = []
        location = (finding.file_path, finding.line_number)
        code = changed.get(location, "").strip()
        if location not in changed:
            reasons.append("NOT_CHANGED_LINE")
        if not finding.fingerprint or not re.fullmatch(
            r"[a-f0-9]{16}", finding.fingerprint
        ):
            reasons.append("INVALID_IDENTITY")
        if finding.fingerprint in seen:
            reasons.append("DUPLICATE_IDENTITY")
        seen.add(finding.fingerprint)
        snippet = finding.snippet.strip()
        if not snippet or not code or code not in snippet:
            reasons.append("UNGROUNDED_EVIDENCE")
        if (
            len(finding.description.strip()) < 20
            or len(finding.fix_recommendation.strip()) < 20
        ):
            reasons.append("NOT_ACTIONABLE")
        if finding.fix_recommendation.strip().lower() in {
            "fix this issue",
            "review this code",
            "improve code quality",
            "review and remediate the flagged code.",
        }:
            reasons.append("NOT_ACTIONABLE")
        if finding.evidence_provenance.get("anchor") == "UNANCHORED":
            reasons.append("UNANCHORED_LOCATION")
        if is_llm_nitpick(finding):
            reasons.append("LLM_ADVISORY_ONLY")
        if (finding.analyzer_source or "") == "llm-crew":
            # A model-only claim is posted only after the verifier agreed with it.
            consensus = finding.evidence_provenance.get("consensus")
            if consensus == "ADVERSARIAL_DIVERGENCE":
                reasons.append("REFUTED_BY_VERIFIER")
            elif consensus != "CONSENSUS_AGREED" or not verifier_enabled():
                reasons.append("UNVERIFIED_MODEL_FINDING")
        if not response.analysis_complete:
            reasons.append("INCOMPLETE_ANALYSIS")
        if suppressed_fingerprints and finding.fingerprint in suppressed_fingerprints:
            reasons.append("USER_SUPPRESSED")
        if probation_rules:
            rule_key = getattr(finding, "rule_id", "") or ""
            cat_key = f"category:{finding.category}"
            if (
                rule_key in probation_rules
                or finding.category in probation_rules
                or cat_key in probation_rules
            ):
                reasons.append("PROBATION_SUPPRESSED")
        if finding.evidence_grade == "REPRODUCED":
            evidence = finding.evidence_provenance
            if not (
                evidence.get("finding_fingerprint") == finding.fingerprint
                and response.analyzed_commit
                and evidence.get("commit_sha") == response.analyzed_commit
                and evidence.get("executed") is True
                and evidence.get("test_id")
                and evidence.get("status") == "REPRODUCED"
            ):
                reasons.append("UNVERIFIED_REPRODUCTION")
        finding.publication_reasons = sorted(set(reasons))
        if reasons:
            if finding.publication_status != "PUBLISHED":
                finding.publication_status = "WITHHELD"
            continue
        if finding.publication_status != "PUBLISHED":
            finding.publication_status = "ELIGIBLE"
        existing = (
            existing_comments_by_fp.get(finding.fingerprint)
            if finding.fingerprint
            else None
        ) or existing_comments_by_loc.get((finding.file_path, finding.line_number))
        why = (
            existing.why
            if existing and existing.why
            else finding.evidence_provenance.get("why")
        )
        suggestion_code = (
            existing.suggestion_code
            if existing and existing.suggestion_code
            else finding.evidence_provenance.get("suggestion_code")
            or _extract_inline_suggestion_code(finding.fix_recommendation)
        )
        if suggestion_code:
            from code_review_agent.review_sanitizer import normalize_suggestion

            # A suggestion that cannot compile is dropped; the comment still posts.
            suggestion_code = normalize_suggestion(suggestion_code, finding.file_path)
        comments.append(
            InlineComment(
                path=finding.file_path,
                line=finding.line_number,
                fingerprint=finding.fingerprint,
                comment_body=f"[{finding.severity}] {finding.description}\n\n"
                f"Evidence ({finding.evidence_grade}): `{snippet}`\n\n"
                f"Suggested action: {finding.fix_recommendation}\n\n`{finding.fingerprint}`",
                why=why,
                suggestion_code=suggestion_code,
            )
        )
    response.inline_comments = comments
    response.analyzer_status["finding_policy"] = "COMPLETED"
    return response


def advisory_summary(response: ReviewAPIResponse, fingerprints: set[str]) -> str:
    """Never copy unfiltered model narrative into a provider review."""
    lines = [
        "## Advisory code review",
        "",
        f"Analyzed commit: `{response.analyzed_commit}`",
        f"Analysis: {'complete' if response.analysis_complete else 'incomplete; manual review required'}.",
        "Human reviewers retain merge authority.",
        "",
    ]
    for finding in response.findings:
        if finding.fingerprint in fingerprints and not finding.publication_reasons:
            lines.append(
                f"- `{finding.fingerprint}` [{finding.severity}] "
                f"{finding.file_path}:{finding.line_number}: {finding.description}\n"
                f"  Evidence ({finding.evidence_grade}): `{finding.snippet}`\n"
                f"  Action: {finding.fix_recommendation}"
            )
    lines.append(
        f"\n{len(fingerprints)} eligible finding(s); other candidates are retained in the analysis audit."
    )
    return "\n".join(lines)
