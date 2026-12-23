# Shared workflow preview

This catalog preserves the ten non-audit workflows from each pinned setup. Source files come from the Claude checkout. Codex overlays are JSON lists of zero-based, half-open line ranges and replacement text. Apply them from the end of the source toward the beginning. The manifest binds both input and output hashes. Source and overlay changes require reviewing both rendered variants. The original Superpowers versions differ, so the overlays include version differences in addition to client-specific instructions.

From agent-workflows, run `python3 -B bundle.py` to build a content-addressed local release. The release lives under ignored .local/releases. It contains the two skill layouts, their role definitions, audit engine, shared handoff helper and notices. Claude receives the dev-setup namespace with audit and audit-flow aliases. Codex roles retain the original reasoning and sandbox settings and omit the old GPT-5.6 model pins. Neither setup repository nor user configuration is written.

Use `python3 -B preview.py` to select the current build locally. Use `python3 -B preview.py RELEASE_ID` to select a prior verified build. The ignored .local/preview pointer is the only selector. Selection is serialized among cooperating preview processes. Keep other writers away from the selector during updates. Existing release directories remain available. Handoff IDs are shared across local releases through the checkout's ignored index.

## Disposable installer rehearsals

The pinned sources stay intact. Use `python3 -B preview.py --profile balanced` to select a local build. Economy, balanced and thorough are candidate profiles in profiles.json. Generated routes.json records requested defaults. Claude's parent is still set by the user. Codex's installer fixture sets the parent and defines a separate read-only final reviewer. Task classification depends on the orchestrator. Record resolved models during evaluations. Personal overrides take precedence.

## Claude session transitions

The Claude adapter can wrap a trusted existing status command with `status_line(release, existing)`. It returns a candidate setting in memory. No settings change occurs during a rehearsal. The sampler forwards input unchanged and saves only the context percentage under a hashed session ID in a private home directory. A sample at or above 30% used and at most two minutes old lets the next main-session PostToolUse or UserPromptSubmit send one reminder per session. A quiet session may have no subsequent event. Neither client is forcibly stopped. Codex has no sampler or threshold.

The reminder asks Claude to update the ignored note at a safe break, capture with `--claude-transition` and report the returned prompt_path. Repeat `--running-agent ID` for each active agent. Use `--no-running-agents` when confirmed. Leave status unspecified if uncertain. Keep the orchestrator open for returns, update the note and capture again. Use the most recent prompt file. A new session cannot assume control of an old agent. The helper verifies the worktree and note, but cannot observe live agents or decide ownership. Run `python3 -B -m unittest test_transition` to exercise synthetic samples and handoff refresh.

## Reproducing the offline checks

Run these from agent-workflows. The build reads `vendor/`. `claude_upgrade.py` also needs a full clone of claude-code-setup beside this checkout, because it starts from the old plugin versions. The native probes need the local Docker image pinned in isolated.py, both client binaries, Python 3.11+, Git and Node 22. The installer rehearsals run all three profiles in disposable homes. They leave the selected preview unchanged.

- `python3 -B candidate_lock.py | diff -u catalog/candidates.json -` compares regenerated digests against the saved candidates. The lock binds each shared bundle, Claude marketplace and synthetic status wrapper, plus the Codex manifest and referenced file hashes. It detects drift. It does not authenticate a publisher or contain personal settings. Review differences before replacing a lock.
- `CHECK_LOCAL_PINS=1 python3 -B -m unittest -q` and `CHECK_LOCAL_PINS=1 node --test` run the regression suites, including checks for changed hooks and agent definitions.
- `python3 -B adapters.py` copies the pinned Codex installer and payload into a temporary directory. It runs install, update, doctor and rollback with the upstream simulated toolchain. It checks the parent and eight role assignments, preserves the fixture launcher bytes and compares parsed configuration because the installer can reorder managed keys.
- `python3 -B claude_upgrade.py` upgrades a local Claude marketplace from the pinned 0.1.3 plugin, checks the cached files and native discovery, then rolls back. The fixture invokes the wrapper and cached hook with synthetic status events. A separate temporary Git project starts an audit with the old helpers and records its peer stage with the matching packaged helpers. All reports are synthetic. Keep real audits under their existing orchestrator.
- `python3 -B claude_upgrade.py --github-mirror` tests the unpinned GitHub registration on Linux x86-64. The network-disabled container uses the host Git binary and its runtime with an isolated Git configuration. Git rewrites only the synthetic fixture repository to a file URL. Three local commits exercise install, refresh and rollback. This checks Git transport and plugin caching without changing a real repository or testing GitHub authentication.
- `python3 -B discovery.py` uses local read-only binaries in separate network-disabled containers. Claude installs a local marketplace into a fresh cache. Codex discovers individually linked user skills. The probe checks the skill lists, Claude aliases and roles, and both helper paths. No provider calls or role dispatch are involved.

Client copies point to a specific release beneath `$HOME/.local/share/agent-workflows/.local/releases`. The checkout owns the ignored handoff index. Retain versions referenced by either client. The preview selector only affects checkout testing. The marketplace adapter adds hooks from the pinned Claude source separately. Never copy the bare Claude folder or load two dev-setup plugins together.

## Local archives and migration

Run `python3 -B package_preview.py` to build all three archives in ignored `.local/packages/`. Each filename includes the SHA-256 of its compressed bytes. The builder compares each candidate to the lock, packages an explicit file inventory and validates a fresh extraction. It rejects changed bytes at an existing path. Only trust artifacts from a reviewed build. A filename alone cannot establish provenance.

The archive includes the shared release, a Claude marketplace and the full Codex candidate with its payload. The top-level `package.json` records file hashes, relative links and a smaller Codex deployment plan under `skills_and_agents`. This plan uses only the projected skills and agent files. It preserves the existing parent model, config, launcher, global instructions and hooks. The profile still selects the requested models for individual roles. The full candidate requires the compatible setup lifecycle and toolchain. Neither option activates automatically.

Use `python3 -B migration_preview.py` to compare Balanced with local target paths. It reports managed state presence, existing full targets, collisions for the smaller plan, differences in candidate TOML keys and Claude integration metadata. It does not validate ownership, approvals, installed models or active agents. Never overwrite an existing skill directory, follow a linked mutation path or assume that a standalone installation can use a managed update.

The archives omit Git internals and private handoffs. The shared directory at `$HOME/.local/share/agent-workflows` needs a Git root with the packaged ignore rule for its private index. The disposable fixture initializes one in a temporary home. A real rollout must preserve any existing handoff index and old releases. Run `CHECK_LOCAL_PINS=1 python3 -B -m unittest test_package` to verify extraction, conflict handling and cross-client resume with a separate Codex home.

The Claude marketplace in the archive is a preview. Do not activate it alongside an installed dev-setup plugin. The plugin uses claude_notify.mjs to consume samples from the shared status command. A failed output write releases the notification marker so another eligible event can retry. Successful output does not prove model compliance. Preserve the existing status command and user policy, and keep active audit directories intact.

## Claude plugin and upgrade coverage

The archive's `claude/plugin` directory is the single `dev-setup@claude-code-setup` marketplace root for everyone. Its parent directory is a disposable discovery harness. Install only one copy. The plugin expects its pinned shared runtime under the current user's home. Updating the plugin alone does not provision that runtime or wrap an existing status command.

The shared bundle retains the 0.1.3 source pin. The Claude adapter reads [0.1.4](https://github.com/ishaan-ghosh/claude-code-setup/commit/416770aa9ad91b38b04d119e40fc21dc4fb9bd1a) from `vendor/claude-code-setup` and builds a separately locked 0.1.5 preview with seven agents. Recheck the installed version and upstream branch before rollout.

Balanced uses Sonnet for primary and blind peer review. Separate reviewer sessions inspect the frozen target. Adversarial review is a mandatory critique of the two recorded reports by a fresh Opus session. An independent final code review follows the critique. A fresh Opus verifier must inspect each Sonnet primary finding when the peer used Sonnet. Opus handles final and single-pass reviews. The orchestrator checks actual model identities before synthesis. The finalizer cannot enforce that choice.

Run `python3 -B claude_upgrade.py` with and without `--upstream` for the 0.1.4 and 0.1.3 baselines respectively. Repeat both with `--github-mirror`. Each run covers three profiles. A loopback endpoint checks the native prompt at 29%, 30% and 31% used, then deliberately rejects inference. The samples are synthetic. This checks delivery and deduplication without measuring model compliance or interactive status refresh timing.

Linux discovery and isolated trials resolve the managed Codex launcher to its native executable. They mount that file without the rest of the toolchain. Record a fresh harness digest before comparing new trials against historical measurements.

## Full Codex migration

Use `python3 -B full_setup.py --profile balanced` from agent-workflows to build the full installer under ignored `.local/full/`. The command only writes local build artifacts. It combines the locked 50-resource candidate with the runtime in `vendor/codex-setup`. The complete file inventory must match catalog/full.json. The vendored release.json still describes the older 47-resource payload. Use the generated installer directory for the consolidated setup.

Run `python3 -B full_rehearsal.py` for a disposable end-to-end test. It downloads the runtime, npm packages and Chromium. A private temporary home and separate CODEX_HOME contain synthetic data only. The standalone CLI starts a conversation against a loopback Responses server. The test checks migration flags, doctor, version parity, strict config parsing, session identity and prior input, Playwright, rollback and a second resume. It expects the standalone CLI to have the same version as the pin. A CLI may issue unrelated background requests, so the test checks for both prompts in the same request. This does not test subscription availability, model quality, interactive terminal state or active subagent survival.

For an approved deployment, keep the same absolute CODEX_HOME throughout. Checkpoint active tasks, record their worktrees and session IDs, let pending writers finish and close sessions before switching launchers. From agent-workflows, `python3 -B full_setup.py --profile balanced --prepare-shared` creates a private versioned helper store. Existing unmanaged directories block preparation. The store retains prior releases and its own handoff index across client rollback.

From the generated installer directory, use `./bin/bootstrap` to provision the managed runtime. Bootstrap does not install the payload. Review `./bin/codex-setup install --dry-run --migrate-codex-launcher --migrate-managed-config` before applying the same command without `--dry-run`. The two flags authorize separate changes. Balanced requests Astra 6.3 with high reasoning for the parent, adds role definitions and configures hooks, memory and Playwright. Review new settings as well as displaced ones.

Verify with `./bin/codex-setup doctor` and `~/.local/bin/codex --version`. Reopen each saved conversation from its original worktree using `codex resume SESSION_ID`. Check model, effort, active writers and pending approvals. A saved conversation does not guarantee restoration of processes or a fresh load of every instruction. Use a fresh session for the first workflow acceptance test. If reversal is necessary, stop new writes, review `./bin/codex-setup rollback --dry-run` and apply the recorded rollback only after approval. Recheck the launcher and personal settings. Rollback may reorder TOML keys and leaves the downloaded runtime and shared helper releases in place.

## Local Balanced activation

For an existing user-scoped GitHub installation of dev-setup 0.1.3 or 0.1.4 with the matching shared runtime installed, run `python3 -B claude_activate.py check`. The check verifies the locked Balanced projection and status command without changing the installed client. Test the switch in isolation with `python3 -B claude_upgrade.py --github-mirror --local-switch`. Add `--upstream` to start from 0.1.4.

After approval, close Claude sessions and run `python3 -B claude_activate.py activate`. The CLI registers a local workflow-preview marketplace under the shared store, disables the original plugin and enables the preview. Only the original status command is wrapped. Run `python3 -B claude_activate.py check` and `claude plugin list` to confirm. Open a fresh Claude session. The local snapshot stays pinned when the GitHub marketplace updates.

To return to the installed GitHub copy, close Claude sessions and run `python3 -B claude_activate.py rollback` from this checkout with its matching candidate lock. This disables the preview, enables the original plugin and restores the original command. Both marketplace registrations and plugin caches remain available. If settings, lock or marketplace paths have drifted, inspect them before switching. Keep the pinned shared runtime available.
