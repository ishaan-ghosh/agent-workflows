# Shared audit engine

This checkout supplies a single Node 22 launcher for both project-local skill paths. The five executable helpers, profiles, fragments, schemas, license and test suite in core are based on the revision in manifest.json. Examples in the schemas and tests use neutral project names. The launcher checks the file digests before loading the helpers. The manifest detects accidental package drift. It is not a signature.

## Required review sequence

Adversarial review means a critique of the recorded initial review. The critic tries to disprove claims and tests shared assumptions against the frozen evidence. An additional code review cannot substitute for the critique.

1. Finish implementation and freeze the target. Record the primary report and an independent blind peer report using separate sessions.
2. Dispatch a fresh critic with both reports and `critique-prompt.md`. Require a verdict for each claim, including challenges to clean conclusions, and record `critique.md` with `--stage critique`. The engine checks the report summaries and binds both inputs by digest.
3. Run a fresh independent final code review with `--stage final-diff`. Keep earlier reports out of this session. Reconcile any disagreements and verify single-source findings against the target before synthesis.

The launcher enforces stage order and evidence bindings. The orchestrator checks whether the critique actually tested the claims. The five pinned scripts under `core/legacy/scripts` support completion of matching pre-upgrade Claude audits only. Use the version that started each active audit.

## Local readiness

From a trusted target worktree, set CLI to the absolute path of agent-workflows/audit/cli.mjs. Run `node "$CLI" doctor commit` or `node "$CLI" doctor pr`. These commands only check local routing and ignore rules. Run `node "$CLI" doctor --engine` to compare engine and launcher identities across clients.

- A repository with the supported wrapper uses its tracked wrapper and checker. Changes to the pinned executable identities require a new compatibility check. The wrapper owns profile integrity and artifact paths.
- Projects with Pi profiles use their tracked .pi/audit profiles and ignored .pi/local/audits directories for commit and PR reviews.
- Projects without profiles use the packaged defaults. The ignored .audit/local/audits directory must be provisioned separately. The launcher does not write Git exclusions.
- The adapter rejects local override files and Pi platform audits pending dedicated compatibility tests. Keep those workflows on their existing tooling.

## Activation and rollback

Keep sessions already doing reviews on the exact engine and worktree that started them. The shared launcher records workflow-engine.json inside each new ignored audit directory. It checks the engine version, checkout, snapshot and run ID before recording or finalizing. Never manufacture this file to adopt an existing audit.

For new reviews follow [the shared skill](../skills/shared-audit/SKILL.md). The launcher validates evidence supplied by the orchestrator. It does not launch reviewers or grant release permissions. Keep a single orchestrator, preserve the independent review requirements and request human disposition before corrections.

The project-local symlinks do not install skills globally. Rollout requires versioned setup integration and a fresh session smoke test per client. Keep the old package available for unfinished runs. If an updated client fails verification, use the previous integration for new work and retain both versions' audit directories.

## Local validation

Run `node --test audit/core/test/start-audit.test.mjs audit/compat.test.mjs`. Set CHECK_LOCAL_PINS=1 to include optional projects from ignored `.local/audit-projects.json`. Each key names a sibling checkout with a `revision` and a boolean `wrapped` field. The integration suite copies only committed policy inputs into disposable Git fixtures. Reports and reviewer identities in tests are synthetic.
