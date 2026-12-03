"""CLI --repo-root: a local diff reviewed against the operator's own working tree."""

from __future__ import annotations

import sys

import pytest

from code_review_agent.source_snapshot import build_snapshot

DIFF = """diff --git a/app/util.py b/app/util.py
--- a/app/util.py
+++ b/app/util.py
@@ -1,2 +1,3 @@
 def add(a, b):
+    # sum two numbers
     return a + b
"""
SOURCE = "def add(a, b):\n    # sum two numbers\n    return a + b\n"


def _checkout(root, text=SOURCE):
    (root / "app").mkdir(parents=True)
    (root / "app" / "util.py").write_bytes(text.encode("utf-8"))
    return root


def test_trusted_local_source_gives_full_coverage(tmp_path):
    root = _checkout(tmp_path)
    snapshot = build_snapshot(DIFF, root=str(root), trusted_upload=True)
    assert [c.status for c in snapshot.coverage] == ["AVAILABLE"]
    assert snapshot.files[0].text == SOURCE


def test_working_tree_that_does_not_match_the_diff_is_not_used(tmp_path):
    root = _checkout(tmp_path, "def add(a, b):\n    return a - b\n")
    snapshot = build_snapshot(DIFF, root=str(root), trusted_upload=True)
    assert [c.status for c in snapshot.coverage] != ["AVAILABLE"]
    assert not snapshot.files


def test_untrusted_root_without_verified_commit_is_not_used(tmp_path):
    root = _checkout(tmp_path)
    snapshot = build_snapshot(DIFF, root=str(root))
    assert [c.status for c in snapshot.coverage] == ["MISSING"]


def test_cli_passes_repo_root_as_trusted_local_source(tmp_path, monkeypatch):
    import code_review_agent.main as main

    captured = {}
    monkeypatch.setattr(main, "kickoff", lambda **kwargs: captured.update(kwargs))
    diff_file = tmp_path / "change.diff"
    diff_file.write_text(DIFF, encoding="utf-8")
    root = _checkout(tmp_path / "repo")
    monkeypatch.setattr(
        sys, "argv", ["code-review-agent", "--file", str(diff_file), "--repo-root", str(root)]
    )
    main.cli_main()
    assert captured["repo_root"] == str(root)
    assert captured["trusted_local_source"] is True


def test_cli_without_repo_root_stays_untrusted(tmp_path, monkeypatch):
    import code_review_agent.main as main

    captured = {}
    monkeypatch.setattr(main, "kickoff", lambda **kwargs: captured.update(kwargs))
    diff_file = tmp_path / "change.diff"
    diff_file.write_text(DIFF, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["code-review-agent", "--file", str(diff_file)])
    main.cli_main()
    assert captured["trusted_local_source"] is False
    assert captured["repo_root"] is None


@pytest.mark.parametrize(
    "extra", [["--repo-root", "does-not-exist"], ["--pr", "o/r/pull/1", "--repo-root", "."]]
)
def test_cli_rejects_invalid_repo_root_use(tmp_path, monkeypatch, extra):
    import code_review_agent.main as main

    monkeypatch.setattr(main, "kickoff", lambda **kwargs: pytest.fail("must not run"))
    monkeypatch.chdir(tmp_path)
    argv = ["code-review-agent"] + (["--file", "x.diff"] if "--pr" not in extra else []) + extra
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        main.cli_main()


def test_flow_builds_snapshot_with_trusted_flag(tmp_path, monkeypatch):
    """The flow hands trusted_local_source to build_snapshot (and only then)."""
    import code_review_agent.source_snapshot as snapshots
    from code_review_agent.main import PRCodeReviewFlow

    seen = {}

    def fake_build(diff, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop after snapshot")

    monkeypatch.setattr(snapshots, "build_snapshot", fake_build)
    monkeypatch.chdir(tmp_path)
    flow = PRCodeReviewFlow(tracing=False)
    flow.state.pr_content = DIFF
    flow.state.repo_root = str(_checkout(tmp_path / "repo"))
    flow.state.trusted_local_source = True
    try:
        flow.kickoff(inputs={"id": "t"})
    except Exception:
        pass
    assert seen.get("trusted_upload") is True


def test_incomplete_review_explains_how_to_supply_source():
    from code_review_agent.main import _missing_source_hint

    hint = _missing_source_hint(build_snapshot(DIFF))
    assert "`app/util.py`" in hint and "--repo-root" in hint and "PR URL" in hint
    assert _missing_source_hint(None) == ""
