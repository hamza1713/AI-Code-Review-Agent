# Release evidence register

Reviewed 2026-12-16 against main `a58b0b5` and the Phase 0 and 1 changes. Refresh this register on the release commit. Keep historical reports with their original dates and test counts.

| Claim | Evidence and limits | Decision |
| --- | --- | --- |
| Build and test coverage | [Main CI run](https://github.com/hamza1713/AI-Code-Review-Agent/actions/runs/47110794245) passed 11 jobs at the base revision. | Repeat CI on the candidate. A tag, verified digest, signatures and operator record are separate evidence. |
| Review completeness | [Historical advisory run](https://github.com/hamza1713/AI-Code-Review-Agent/actions/runs/47105967308) succeeded with incomplete analysis. New Action summaries and outputs show coverage separately. | Include incomplete reviews in the denominator. Missing or false completion requires manual review. |
| Scanner regression | The November formal capture recorded 24 findings. The December development replay matches the committed deterministic baseline with five findings over 20 PRs. The 14 synthetic fixtures exercise known cases. | Do not infer improvement or accuracy from counts. Assess independently adjudicated labels and owner-approved limits. |
| Review quality | The development quality gate awaits labels. The 100 held-out PRs remain separate. Calibration screenshots use illustrative data. | No real-world precision or recall claim. Follow the [labeling guide](LABELING_GUIDE.md) and [pilot runbook](PILOT_RUNBOOK.md). |
| Model-only publication | The verifier runs by default and may reuse the primary model. Missing, disabled, failed, ambiguous and refuted verification withhold the model-only comment. Agreement is one of several conditions. | Begin a fresh profile cohort. Keep posting disabled until approval. |
| Data handling | [Browser retention](OPERATIONS.md#browser-review-retention) covers input cleanup and expiring results. [Other evidence and exports](DATA_TRANSFER_POLICY.md) can contain source. | Never promise zero storage, verified local-only processing, cryptographic disposal or complete tenant isolation. |
| Operations | Local recovery tests use a disposable SQLite database and simulated writes. | Before private intake, verify data approval, encrypted off-host restore, matching image rollback and alert delivery on the actual host. |

## Candidate evidence to retain

Record the source SHA, reviewer profile ID, input manifest SHA-256, split, test commands, timestamps and machine-readable gate results. Preserve the original baseline. Record the tested image ID, registry manifest digest, signature identity, SBOM, provenance and separate operator decision using the [release procedure](RELEASE_GATES.md).

Keep one installation per trusted team. The MCP interface offers local code review tools. It does not provide a database access-control service.
