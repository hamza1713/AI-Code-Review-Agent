"""
Parser for converting LLM Tech Lead synthesized advisory findings into structured SastFinding objects.
Allows high-value agent-discovered issues (race conditions, infinite recursion, algorithmic traps)
to be formally promoted into the reconciled findings table with analyzer_source='llm-crew'.
"""

import re
from typing import Any

from code_review_agent.diff_parser import DiffParser
from code_review_agent.models import Fix, SastFinding, SummarizedFindingsJSON

_SEV_RE = re.compile(r"\b(CRITICAL|HIGH|MEDIUM|LOW|INFO)\b", re.IGNORECASE)

# Mapping common advisory keywords to CWE identifiers
_KEYWORD_CWE_MAP = [
    (re.compile(r"sql\s*injection|sqli", re.I), "CWE-89"),
    (
        re.compile(
            r"race\s*condition|concurrency|synchroniz|unsynchronized|thread\s*safe",
            re.I,
        ),
        "CWE-362",
    ),
    (re.compile(r"infinite\s*recursion|recursion\s*depth", re.I), "CWE-674"),
    (re.compile(r"timing\s*(?:side-channel|attack|comparison)", re.I), "CWE-208"),
    (re.compile(r"password\s*hash|md5.*password|insecure\s*hash", re.I), "CWE-916"),
    (re.compile(r"deserializ|pickle", re.I), "CWE-502"),
    (re.compile(r"command\s*injection|shell\s*=\s*true", re.I), "CWE-78"),
    (
        re.compile(
            r"path\s*traversal|directory\s*traversal|['\"]\.\.['\"]|\.\./"
            r"|escap\w*\s+(?:the\s+)?(?:\w+\s+)?director|arbitrary\s+file\s+(?:write|read|overwrite)",
            re.I,
        ),
        "CWE-22",
    ),
    (re.compile(r"\bxss\b|cross[-\s]*site\s*scripting|html[.\s]*escape|unescaped", re.I), "CWE-79"),
    (re.compile(r"\bssrf\b|server[-\s]*side\s*request\s*forgery", re.I), "CWE-918"),
    (re.compile(r"hard[-\s]*coded\s*(?:password|secret|credential|token|key)", re.I), "CWE-798"),
    (re.compile(r"open\s*redirect", re.I), "CWE-601"),
    (re.compile(r"\bxxe\b|external\s*entit", re.I), "CWE-611"),
    (re.compile(r"concatenat\w*.{0,40}\b(?:sql|query)\b|\b(?:sql|query)\b.{0,40}concatenat", re.I), "CWE-89"),
    (re.compile(r"divide-by-zero|zerodivision", re.I), "CWE-369"),
    (re.compile(r"swallow.*exception|silent.*exception", re.I), "CWE-703"),
]


# Recursion depth, divide-by-zero and swallowed exceptions: correctness, not security.
_RELIABILITY_CWES = {"CWE-674", "CWE-369", "CWE-703"}


def extract_crew_severity(text: str, default: str = "MEDIUM") -> str:
    """Extract explicit severity keyword if present in description, else fallback."""
    m = _SEV_RE.search(text or "")
    if m:
        return m.group(1).upper()
    upper_text = (text or "").upper()
    if any(
        k in upper_text
        for k in ("CRITICAL", "VULNERABILITY", "EXPLOIT", "CORRUPT", "DEADLOCK")
    ):
        return "HIGH"
    if any(
        k in upper_text for k in ("BOTTLENECK", "RACE CONDITION", "RECURSION", "LEAK")
    ):
        return "MEDIUM"
    return default


def extract_crew_cwe(text: str) -> str:
    """Extract or infer CWE identifier from advisory text."""
    m = re.search(r"CWE-(\d+)", text or "", re.IGNORECASE)
    if m:
        return f"CWE-{m.group(1)}"
    for pattern, cwe in _KEYWORD_CWE_MAP:
        if pattern.search(text or ""):
            return cwe
    return ""


def parse_crew_advisory_findings(
    summarized: Any,
    file_hint: str = "unknown",
    raw_diff: str | None = None,
) -> list[SastFinding]:
    """
    Convert the Tech Lead advisory fix items and blocking reasons into SastFinding objects.
    These findings are tagged with analyzer_source='llm-crew'.
    """
    findings: list[SastFinding] = []
    seen_keys = set()

    if not summarized:
        return findings

    changed_lines: dict[tuple[str, int], str] = {}
    changed_by_file: dict[str, list[tuple[int, str]]] = {}
    if raw_diff:
        parsed_pr = DiffParser.parse_diff(raw_diff)
        for fd in parsed_pr.files:
            added = DiffParser.extract_added_lines_with_numbers(fd)
            changed_by_file[fd.target_file] = added
            for ln, code in added:
                changed_lines[(fd.target_file, ln)] = code

    def _hydrate_evidence(
        target_file: str,
        explicit_line: int | None,
        *texts: str,
    ) -> tuple[int, str]:
        if explicit_line and (target_file, explicit_line) in changed_lines:
            return explicit_line, changed_lines[(target_file, explicit_line)].strip()
        if explicit_line:
            from code_review_agent.review_sanitizer import anchor_line

            # Models are often off by a line or two; snap to the nearest changed line.
            snapped = anchor_line(
                target_file,
                explicit_line,
                {f: [ln for ln, _ in lines] for f, lines in changed_by_file.items()},
            )
            if snapped is not None:
                return snapped, changed_lines[(target_file, snapped)].strip()
        file_lines = changed_by_file.get(target_file) or []
        if explicit_line is None and file_lines:
            combined = " ".join(t for t in texts if t)
            tokens = {
                tok
                for tok in re.findall(r"\b[A-Za-z_]\w{2,}\b", combined)
                if len(tok) >= 3
            }
            best: tuple[int, str] | None = None
            best_score = 0
            for ln, code in file_lines:
                score = sum(1 for tok in tokens if tok in code)
                if score > best_score:
                    best_score = score
                    best = (ln, code.strip())
            if best and best_score > 0:
                return best
            if len(file_lines) == 1:
                ln, code = file_lines[0]
                return ln, code.strip()
        return explicit_line or 1, changed_lines.get((target_file, explicit_line or 1), "").strip()

    fixes: list[Any] = []
    blocking_reasons: list[str] = []
    inline_meta: dict[tuple[str, int], tuple[str | None, str | None]] = {}

    if isinstance(summarized, SummarizedFindingsJSON):
        fixes = summarized.fix or []
        blocking_reasons = summarized.blocking_reasons or []
        for ic in summarized.inline_comments or []:
            inline_meta.setdefault((ic.path, ic.line), (ic.why, ic.suggestion_code))
    elif isinstance(summarized, dict):
        fixes = summarized.get("fix", []) or []
        blocking_reasons = summarized.get("blocking_reasons", []) or []
        for ic in summarized.get("inline_comments", []) or []:
            if isinstance(ic, dict) and ic.get("path") and ic.get("line"):
                inline_meta.setdefault(
                    (ic["path"], int(ic["line"])),
                    (ic.get("why"), ic.get("suggestion_code")),
                )

    for item in fixes:
        if isinstance(item, Fix):
            desc = item.description
            sol = item.solutions
            expl = item.explanation
            fp = item.file_path or file_hint
            raw_line = item.line_number
        elif isinstance(item, dict):
            desc = item.get("description", "")
            sol = item.get("solutions", "")
            expl = item.get("explanation", "")
            fp = item.get("file_path") or file_hint
            raw_line = item.get("line_number")
        else:
            continue

        if not desc:
            continue

        line, snippet = _hydrate_evidence(fp, raw_line, desc, sol, expl)
        combined_text = f"{desc} {expl}"
        sev = extract_crew_severity(combined_text)
        cwe = extract_crew_cwe(combined_text)

        key = (fp, line, desc[:50].lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)

        provenance: dict[str, Any] = {}
        why, sugg = inline_meta.get((fp, line), (None, None))
        if why:
            provenance["why"] = why
        elif expl:
            provenance["why"] = expl.split(".")[0].strip()
        if sugg:
            provenance["suggestion_code"] = sugg

        findings.append(
            SastFinding(
                rule_id="CREW-ADVISORY-001",
                cwe=cwe,
                # Any mapped weakness except pure reliability ones is a security
                # finding (path traversal and XSS used to be labelled QUALITY).
                category="SECURITY" if cwe and cwe not in _RELIABILITY_CWES else "QUALITY",
                name=desc[:80].strip(),
                description=expl or desc,
                severity=sev,
                file_path=fp,
                line_number=line,
                snippet=snippet,
                fix_recommendation=sol
                or "Review advisory recommendation from Tech Lead.",
                analyzer_source="llm-crew",
                evidence_provenance=provenance,
            )
        )

    existing_cwes = {f.cwe for f in findings if f.cwe}
    for reason in blocking_reasons:
        if not reason or not isinstance(reason, str):
            continue
        cwe = extract_crew_cwe(reason)
        # Avoid creating generic unanchored L1 findings if the CWE is already covered by a concrete finding
        if cwe and cwe in existing_cwes:
            continue
        if any(reason[:40].lower() in k[2] for k in seen_keys):
            continue

        sev = extract_crew_severity(reason, default="HIGH")
        b_file, b_line, b_snippet = _anchor_reason(reason, changed_by_file, file_hint)
        key = (b_file, b_line, reason[:50].lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if cwe:
            existing_cwes.add(cwe)

        findings.append(
            SastFinding(
                rule_id="CREW-BLOCKING-001",
                cwe=cwe,
                category="SECURITY" if cwe and cwe not in _RELIABILITY_CWES else "QUALITY",
                name=reason[:80].strip(),
                description=reason,
                severity=sev,
                file_path=b_file,
                line_number=b_line,
                snippet=b_snippet,
                fix_recommendation="Remediate blocking issue identified by multi-agent review crew.",
                analyzer_source="llm-crew",
                evidence_provenance={} if b_snippet else {"anchor": "UNANCHORED"},
            )
        )

    return findings


_PATH_RE = re.compile(r"[\w./-]+\.\w+")
_TOKEN_RE = re.compile(r"\b[A-Za-z_]\w{2,}\b")
# A summary sentence must share at least this many code tokens with a line to claim it.
MIN_ANCHOR_TOKENS = 2


def _anchor_reason(
    reason: str,
    changed_by_file: dict[str, list[tuple[int, str]]],
    file_hint: str,
) -> tuple[str, int, str]:
    """Place a free-text blocking reason on the changed line it is about.

    Search every changed file (preferring files the text names) for the line
    sharing the most code tokens with the reason. If nothing matches well
    enough, return it unanchored (empty snippet) so policy withholds it instead
    of pinning it to the first file in the diff.
    """
    named = {
        f
        for f in changed_by_file
        for mention in _PATH_RE.findall(reason)
        if f.endswith(mention.lstrip("/")) or mention.lstrip("/").endswith(f)
    }
    candidates = named or set(changed_by_file)
    tokens = set(_TOKEN_RE.findall(reason))
    best: tuple[int, str, int, str] | None = None
    for path in sorted(candidates):
        for line, code in changed_by_file.get(path) or []:
            score = sum(1 for t in tokens if t in code)
            if score >= MIN_ANCHOR_TOKENS and (best is None or score > best[0]):
                best = (score, path, line, code.strip())
    if best:
        return best[1], best[2], best[3]
    return file_hint, 1, ""
