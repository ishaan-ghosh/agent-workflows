# Agent workflows

One setup for Claude Code and Codex: the same engineering skills, shared audit, handoffs and model routing in both clients. This repository replaces [claude-code-setup](https://github.com/ishaan-ghosh/claude-code-setup) and [codex-setup](https://github.com/ishaan-ghosh/codex-setup).

## Install

You need Git and Python 3.11+ as `python3`. On a Mac, run `brew install python` first, because Apple's `python3` is 3.9. Claude Code also needs its CLI and Node on PATH. Codex supports Apple Silicon macOS and x64 Linux, and downloads its own CLI, Node and Chromium. That covers current Ubuntu, Debian, Fedora and Arch, but not Alpine or ARM Linux.

Download `setup.pyz` and `setup.pyz.sha256` from the [latest release](https://github.com/ishaan-ghosh/agent-workflows/releases/latest) into the same directory. Check the file, preview the changes, then install:

```sh
sha256sum -c setup.pyz.sha256   # macOS: shasum -a 256 -c setup.pyz.sha256
python3 -I setup.pyz plan both
python3 -I setup.pyz install both
```

Use `claude` or `codex` in place of `both` for one client. Close open sessions of that client first and start a new one afterwards. For Codex, `~/.local/bin` must be on your PATH.

Keep `setup.pyz`. `doctor` checks an installation and `rollback` undoes it, and both need the file that installed it.

You get:

- The shared skills, read-only reviewers and workers, and the `shared-audit` and `worktree-handoff` workflows.
- `/handoff` in Claude Code and `$handoff` in Codex. If you already have your own handoff command, yours is kept.
- Model routing from the Balanced profile. Claude uses Opus for planning, complex work and final checks, Sonnet for routine work and first reviews, and Haiku for lookups. Codex uses Astra for planning, reviews and verification, Sol for implementation and research, and Luna for lookups.

### Update

Download the new `setup.pyz` and run `plan`, then `install`, as above. It replaces an older version of this setup, the `dev-setup` plugin from claude-code-setup, or a Codex installation from codex-setup. Rolling back afterwards returns Codex to the version you had before the update. Claude Code returns to the plugin and status line you had before this setup. Keep the older `setup.pyz` as well. You need it to roll back further, and `install codex` with it restores the `$handoff` command of that version.

An update stops without changing anything if a Codex file or setting it manages was changed, for example if you picked another default model. `plan` lists what to put back. If it says your `codex` command no longer starts the managed version, run `python3 -I setup.pyz repair-launcher codex` first. That puts `codex` back on the version this setup pins.

If you chose another Claude Code status line command since the install, or removed it, updating and rolling back keep your choice.

To remove the setup from Claude Code, use `rollback`, not `/plugin`. If you disabled the plugin there, enable it again before updating or rolling back.

### If you already use Codex

With Node on PATH, `plan` lists what blocks the install, using the installer's own checks. Nothing is changed or downloaded until these are resolved. Without Node, the same checks run after the download.

- **An existing `AGENTS.md`, agent or skill with the same name:** move it aside, for example `mv ~/.codex/AGENTS.md ~/.codex/AGENTS.personal.md`. The setup manages its own copy, so keep personal rules in your projects' `AGENTS.md` files.
- **Different values in `config.toml`:** change them, or run `python3 -I setup.pyz install codex --migrate-managed-config` to save your values and replace them. The flag covers simple settings. `plan` names any others, such as an existing Playwright server, for you to change by hand.

You can install `claude` on its own in the meantime.

[Installer details](#installer-details) covers existing configurations, launchers and recovery.

## What stays on your machine

| Location | Purpose |
|---|---|
| `~/.local/share/agent-workflows/` | Installed helper versions, local Claude marketplace and ignored private handoff index. Keep this directory. Its local Git root supports the handoff index. |
| `~/.agents/skills/` and `$CODEX_HOME/agents/` | Codex skills and role definitions. The full installation also manages configuration, hooks and a launcher. |
| Claude Code user settings and plugin cache | Plugin selection, hooks, agent definitions and the wrapped status line. |

You do not need a clone of this repository to use the setup. Models follow newer family aliases for Claude. Codex models are fixed in `profiles.json`.

## Pause for a handoff

The installer adds the command for the clients you select. To add it for Gemini CLI
as well, install the Balanced shared runtime, then run `python3 -B install_handoff.py plan`,
`python3 -B install_handoff.py install` and `python3 -B install_handoff.py check`
from a checkout. That command writes a Codex skill under `~/.agents/skills/handoff/`, a Claude
Code skill under `~/.claude/skills/handoff/` and a Gemini CLI command at
`~/.gemini/commands/handoff.toml`. Existing conflicting files stop installation.
Keep the referenced shared release available for the command and older handoffs.

To upgrade an existing installation, prepare the current Balanced shared release
with `python3 -B full_setup.py --profile balanced --prepare-shared`. Keep older
releases for existing prompts. Run `python3 -B install_handoff.py plan` and
review the paths. With no other command writers active, run
`python3 -B install_handoff.py upgrade` followed by
`python3 -B install_handoff.py check`. Only recognized earlier versions listed
by path and digest in `catalog/handoff-commands.json` qualify for replacement.
The upgrade keeps private backups beside the commands and prints their paths.
If interrupted, inspect those backups and the command paths before retrying.
The upgrade can resume a mix of old, current and missing files. Resolve personal
changes separately. The ordinary `install` command still refuses differing files.

The helper publishes complete records and prompts without overwriting existing
entries. If a write runs out of space, free space and retry. A damaged record
left by an older version still requires inspection before reuse.

All three commands use the installed Codex skill's Python writer, even when the
Codex CLI is absent. It saves ignored Markdown notes under
`.agent/local/handoffs/` or `.pi/local/handoffs/`. The prompt includes a
verification command for sessions without the resume skill.

Type `$handoff` in Codex or `/handoff` in Claude Code or Gemini CLI. The
orchestrator finishes a coherent step, saves the task state in the project's
ignored handoff area and gives you a prompt file path. If agents are still
working or their status is unknown, keep the original session open. Collect
late results and use the newest verified prompt. A fresh session may have no
access to the old agents. The command leaves the decision to exit with you.

Prefer a new note for each checkpoint. If the project requires refreshing
`current.md`, keep exclusive access and a verified private backup. The writer
also saves the previous note under an ignored `.pause-*/previous.md` beside
the note and returns its `backup_path`. If capture fails it attempts to restore
the previous note and keeps the failed attempt as `attempt.md`. After a conflict
or interruption, inspect the note and the recovery directory before retrying.
A competing edit may be in either place.

## Installer details

Choose `claude`, `codex`, `shared` or `both` for `plan`, `install`, `doctor` and `rollback`. Confirm the SHA-256 against the release before executing the file. The embedded inventory checks consistency only.

The plan reports destinations and launcher selection. Installation prepares the shared runtime, then Codex, then Claude. They are separate operations. If one stops, check each client separately. Repeating an install verifies an existing matching release. Keep the matching installer and use `python3 -I setup.pyz rollback claude` or `python3 -I setup.pyz rollback codex` for installs made by this package. The shared runtime and previous releases remain available. A Claude activation made by the older checkout script still uses that script for rollback.

- Claude needs the native CLI and Node on PATH. The package preserves an existing command status line or adds a silent context sampler if absent. Rollback disables the local preview, restores the previous selection and restores or removes the wrapper. A status line you replaced yourself is kept. An edit inside the wrapper stops the rollback. Retry an interrupted switch with the matching installer using `install claude` to finish or `rollback claude` to restore the previous selection. To change your status command while the setup is active, replace it, then roll back and install again. Installing a different version or profile first rolls back the active one made by this package. Until activation finishes, cancelling a profile switch restores the previous marketplace. Rolling back a completed installation leaves the inactive marketplace registered. Recovery checks the saved profile paths and cached files before reusing them. If unrelated registration or cache changes are detected, the installer stops. Keep your previous installer for older releases.
  - Run one Claude install or rollback at a time per home directory, including when using `both`. If another setup is running, wait for it to finish and retry. Older installers and manual Claude commands do not participate in this lock.
  - Both activation routes check the destination cache before changing registration. For a missing version, the nearest existing directory must allow creation. During cancellation, an unexpected `.orphaned_at` in the outgoing cache blocks Claude from overwriting it. Inspect and preserve the entry before retrying.
  - A profile switch can replace an inactive marketplace that the installer recognizes as its own. While the first install is pending, including after an interruption, avoid manually registering `workflow-preview` at the exact directory generated by the installer. Automatic recovery cannot distinguish that manual registration from a successful installer write and may redirect it during a later profile switch.
- Codex uses the full pinned setup. A new machine downloads Node, npm dependencies and Chromium during bootstrap. Existing configuration conflicts stop installation. Review the affected paths before opting into `--migrate-managed-config` on the first installation. Keep CODEX_HOME stable.
- If a fresh installation already has `~/.local/bin/codex`, the package leaves that entry under its original owner and installs the managed command as `~/.local/bin/codex-managed`. Existing managed setups keep their original launcher name.
- `python3 -I setup.pyz check-launcher codex` checks the recorded launcher, including one made by an older version. If the launcher is not in place, it also checks the rest of the managed installation. The launcher can be repaired if it is missing or the original saved symlink is back. If the check says so and replacement is intended, `python3 -I setup.pyz repair-launcher codex` restores the recorded wrapper under the lifecycle lock and runs doctor. This does not disable the standalone updater. A different symlink or additional drift stops recovery.

## Maintaining

Everything the build reads is in this repository. `catalog` holds the shared skills and roles, `vendor/claude-code-setup` the Claude hooks, agents and policy, and `vendor/codex-setup` the Codex installer, configuration and pinned toolchain. Edit them here. The old repositories are kept for their history.

1. Make the change. Shared skills live in `catalog/source`. If a file also has an entry in `catalog/overlays`, check its Codex version, because overlays replace fixed line numbers. The Claude agents, hooks and policy ship from `vendor/claude-code-setup`, and the Codex roles from `catalog/roles/codex`. `claude_integration.py`, `adapters.py` and `routing.py` adjust some of this text during the build, including the whole critique section of the Claude `adversarial-reviewer`, so check them if an edit does not appear.
2. Run `python3 -B candidate_lock.py --write` and review `git diff`. The locks cover the skills, roles, hooks, configuration and pinned toolchain, and a build stops if any of them differs. They do not cover the installer's own Python code or the `/handoff` files.
3. Run `node --test` and `python3 -B -m unittest -q`. With a local Codex toolchain, `TEST_COPY_TOOLCHAIN=1` adds the full Codex install, update, launcher repair and rollback tests.
4. Run `python3 -B portable_build.py --profile balanced`. It writes one installer under ignored `.local/installers/`. Copy it to `setup.pyz`, run `sha256sum setup.pyz > setup.pyz.sha256` and attach both to a GitHub release.

Set `CHECK_LOCAL_PINS=1` to also compare the shared skills with their original commits and rehearse upgrades from old plugin versions. Those two checks need full clones of the old repositories beside this checkout. The [catalog](catalog/README.md) lists additional integration checks. Historical benchmarks, private project pins and held-out probes stay local. The published tests use synthetic inputs and public setup revisions.

## License

The original code and documentation in this repository are available under
the [MIT License](LICENSE). Third-party materials retain their own licenses.
See the [Claude Code notices](catalog/claude-code-setup-notices.md),
[Codex notices](catalog/codex-setup-notices.md) and
[Superpowers license](catalog/superpowers-LICENSE).
