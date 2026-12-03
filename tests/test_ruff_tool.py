"""
Unit tests for Ruff linter integration and RuffTool.
Verifies Ruff detection of unused imports, undefined variables, and formatting findings.
"""

import pytest

from code_review_agent.tools.ruff_tool import RuffRunner, RuffTool


class TestRuffTool:
    """Test suite for Ruff fast Python linter."""

    def test_ruff_is_available(self):
        """Confirm Ruff is available in test environment."""
        assert RuffRunner.is_available() is True

    @pytest.mark.slow
    def test_diff_only_scan_does_not_guess_about_unused_imports(self):
        """Without the whole module an added import may be used in unchanged code."""
        diff_with_import = """diff --git a/app/service.py b/app/service.py
--- a/app/service.py
+++ b/app/service.py
@@ -1,2 +1,3 @@
+import sys
 def run():
     return 42
"""
        codes = [f.code for f in RuffRunner.scan_diff(diff_with_import)]
        assert "F401" not in codes

    @pytest.mark.slow
    def test_full_source_reports_bugs_but_not_style_rules(self):
        """Real-PR finding: Ruff's broad defaults (PYI, DTZ, I) flooded other repos with style noise."""
        from code_review_agent.source_snapshot import build_snapshot
        from code_review_agent.tools.full_source_scan import scan_full_source

        lines = [
            "import os",
            "import datetime as dt",
            "",
            "",
            "def stamp(value: int | float | None = None):",
            "    print(undefined_name)",
            "    return dt.datetime(2020, 1, 1)",
        ]
        diff = "\n".join(
            [
                "diff --git a/app/stamp.py b/app/stamp.py",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/app/stamp.py",
                f"@@ -0,0 +1,{len(lines)} @@",
                *("+" + line for line in lines),
            ]
        ) + "\n"
        snapshot = build_snapshot(diff)
        codes = {f.rule_id for f in scan_full_source(snapshot, "ruff")}
        assert {"ruff-F401", "ruff-F821"} <= codes
        assert not {c for c in codes if c.split("-", 1)[1][:3] in {"PYI", "DTZ"} or c == "ruff-I001"}

    @pytest.mark.slow
    def test_ruff_tool_wrapper_formatted_output(self):
        """Confirm RuffTool BaseTool outputs clear message to CrewAI agents."""
        tool = RuffTool()
        diff_clean = """diff --git a/app/clean.py b/app/clean.py
--- a/app/clean.py
+++ b/app/clean.py
@@ -1,2 +1,3 @@
 def add(a: int, b: int) -> int:
+    return a + b
"""
        output = tool._run(diff_clean)
        assert "No code quality issues" in output or "Ruff Linter" in output
