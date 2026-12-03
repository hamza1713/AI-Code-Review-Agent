"""Step 3: find what the reviewer missed on real PRs.

New deterministic rules for the exact misses (pathlib joins with client file
names, unescaped HTML, SQL clause fragments) and whole-function context for the
model stages.
"""

from __future__ import annotations

import textwrap
from unittest.mock import MagicMock, patch

import pytest

from code_review_agent.context_engine.changed_functions import (
    build_changed_function_context,
)
from code_review_agent.source_snapshot import build_snapshot
from code_review_agent.tools.ast_security_scanner import ASTSecurityScanner
from code_review_agent.tools.full_source_scan import scan_full_source

NEW_RULES = ("SEC-PATH-002", "SEC-XSS-001", "SEC-SQLI-003")


def _new_file_diff(path: str, code: str) -> str:
    lines = textwrap.dedent(code).strip("\n").splitlines()
    return (
        f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines)
    )


def _hits(path, code):
    return sorted(
        (f.rule_id, f.line_number)
        for f in ASTSecurityScanner.scan_diff(_new_file_diff(path, code))
        if f.rule_id in NEW_RULES
    )


# ── SEC-PATH-002 ─────────────────────────────────────────────────────────────


def test_upload_filename_joined_with_pathlib_is_flagged():  # pyagsapi
    code = """
    from pathlib import Path
    def convert(files, tmp_dir):
        for file in files:
            local_file = tmp_dir / file.filename
            safe = tmp_dir / Path(file.filename).name
    """
    assert _hits("app/routes/convert.py", code) == [("SEC-PATH-002", 4)]


def test_stored_filename_attribute_is_flagged():  # PyTables
    code = """
    def read_from_filenode(path, fnode):
        path = path / fnode.node.attrs._filename
        return path
    """
    assert _hits("tables/nodes/filenode.py", code) == [("SEC-PATH-002", 2)]


# ── SEC-XSS-001 ──────────────────────────────────────────────────────────────


def test_unescaped_html_interpolation_is_flagged():  # pit-panel
    code = """
    import html
    from fastapi.responses import HTMLResponse
    def error(r, msg, count):
        a = HTMLResponse(f"<span>Error: {r['stderr']}</span>")
        b = HTMLResponse(f"<span>{html.escape(msg)}</span>")
        c = HTMLResponse("<p>" + msg + "</p>")
        d = HTMLResponse(f"<p>{int(count)} items</p>")
        e = HTMLResponse("<p>static</p>")
    """
    assert _hits("src/routes.py", code) == [("SEC-XSS-001", 4), ("SEC-XSS-001", 6)]


# ── SEC-SQLI-003 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "line, flagged",
    [
        ('conditions += " and " + previous_sle.get("warehouse_condition")', True),  # erpnext
        ('where_clause = " WHERE name = " + request.args["name"]', True),
        ('query += f" AND owner = {user}"', True),
        ('conditions += " and posting_date <= %(date)s"', False),
        ('query += " AND id = " + str(int(user_id))', True),
        ('query += " AND id = " + int(user_id)', False),
        ('message = "Tom" + " and " + name', False),
    ],
)
def test_sql_fragment_rule(line, flagged):
    code = f"def build(previous_sle, request, user, user_id, name, base):\n    {line}\n"
    assert bool(_hits("app/queries.py", code)) is flagged


def test_new_rules_run_on_the_full_source_path():
    diff = _new_file_diff(
        "app/u.py",
        """
        def upload(tmp_dir, file):
            return tmp_dir / file.filename
        """,
    )
    rules = {f.rule_id for f in scan_full_source(build_snapshot(diff), "ast")}
    assert "SEC-PATH-002" in rules


# ── changed-function context ─────────────────────────────────────────────────

SOURCE = """import os


def helper():
    return 1


def process(file):
    ext = os.path.splitext(file)[1]
    tmp = f"/tmp/upload{ext}"
    with open(tmp, "wb") as out:
        out.write(b"x")
    return tmp


def untouched():
    return 2
"""
DIFF = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -8,3 +8,3 @@ def helper():
 def process(file):
-    ext = os.path.splitext(file)[1] or ".raw"
+    ext = os.path.splitext(file)[1]
     tmp = f"/tmp/upload{ext}"
"""


def test_context_contains_the_whole_changed_function_only():
    context = build_changed_function_context(DIFF, {"app.py": SOURCE})
    assert "### app.py (lines 8-13" in context
    assert '+    9 |     ext = os.path.splitext(file)[1]' in context
    assert "with open(tmp" in context and "return tmp" in context  # beyond the hunk
    assert "def untouched" not in context and "def helper" not in context


def test_context_for_non_python_files_uses_a_window_and_respects_the_limit():
    text = "\n".join(f"line {n}" for n in range(1, 200))
    diff = (
        "diff --git a/conf.yml b/conf.yml\n--- a/conf.yml\n+++ b/conf.yml\n"
        "@@ -100,1 +100,1 @@\n-old\n+line 100\n"
    )
    context = build_changed_function_context(diff, {"conf.yml": text})
    assert "(lines 85-115" in context
    assert build_changed_function_context(diff, {}) == ""
    assert "truncated" in build_changed_function_context(diff, {"conf.yml": text}, max_chars=50) or (
        build_changed_function_context(diff, {"conf.yml": text}, max_chars=50) == ""
    )


def test_flow_puts_function_context_inside_the_untrusted_envelope(tmp_path):
    from code_review_agent.main import PRCodeReviewFlow
    from code_review_agent.models import SummarizedFindingsJSON

    (tmp_path / "app.py").write_bytes(SOURCE.encode())
    flow = PRCodeReviewFlow()
    flow.state.pr_content = DIFF
    flow.state.input_snapshot = build_snapshot(DIFF, root=str(tmp_path), trusted_upload=True)
    flow.state.review_result = {"verdict": "COMMENT", "confidence": 70, "findings": "x"}
    summary = SummarizedFindingsJSON(confidence=90, findings="ok")
    captured = {}

    def kickoff(self, inputs):
        captured.update(inputs)
        return MagicMock(pydantic=summary, raw=summary.model_dump_json(), token_usage={})

    with patch("code_review_agent.crews.code_review_crew.crew.CodeReviewCrew.kickoff", kickoff):
        flow.full_crew_review()
    content = captured["file_content"]
    assert "Full source of the changed functions" in content
    tag_open = content.index("<UNTRUSTED_PR_DIFF_")
    tag_close = content.index("</UNTRUSTED_PR_DIFF_")
    assert tag_open < content.index("Full source of the changed functions") < tag_close
    assert flow.state.analyzer_status["function_context"] == "COMPLETED"
