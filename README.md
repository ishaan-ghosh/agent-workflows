# Agent workflows

See the [shared workflow preview](catalog/README.md) for model profiles, Claude handoffs at 30% context used, Codex continuation and isolated installer checks. The preview is local. Selecting a build leaves your installed clients unchanged.

## What each machine needs

Once installed, both clients can use the shared workflows from any project. There is no need to clone this repository into each project or keep the development checkout open.

| Location | Purpose |
|---|---|
| `~/.local/share/agent-workflows/` | Installed helper versions, local Claude marketplace and ignored private handoff index. Keep this directory. Its local Git root supports the handoff index. |
| `~/.agents/skills/` and `$CODEX_HOME/agents/` | Codex skills and role definitions. The full installation also manages configuration, hooks and a launcher. |
| Claude Code user settings and plugin cache | Plugin selection, hooks, agent definitions and the wrapped status line. |
| Source checkout and sibling setup repositories | Build, evaluate, update and roll back packages. The checkout may also contain unpublished changes and local evidence. |

A new user needs the shared runtime and the adapter for each client they use. Cloning this repository alone activates neither client. Current source builds read pinned Git objects from sibling claude-code-setup and codex-setup checkouts. See [installation and rollback](catalog/README.md) for the local preview. The portable installer is available as a local build. It has not been published. Models can follow newer family aliases independently of the installed workflow version.

## Pause for a handoff

With the Balanced shared runtime installed, run `python3 -B install_handoff.py plan`,
then `python3 -B install_handoff.py install` and `python3 -B install_handoff.py check`
from this checkout. This optional personal command is separate from the portable
installer. It writes a Codex skill under `~/.agents/skills/handoff/`, a Claude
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

## Portable installer preview

For a source build, place full clones of [claude-code-setup](https://github.com/ishaan-ghosh/claude-code-setup) and [codex-setup](https://github.com/ishaan-ghosh/codex-setup) beside this checkout. Fetch tags and history so Git can resolve the revisions in `catalog/manifest.json` and `claude_integration.py`. The Codex runtime uses four reviewed changes in `catalog/runtime-overlay.json`. The build checks the source and resulting hashes and reads third-party notices from the pinned revision. Local edits in the sibling checkouts are unnecessary.

A maintainer runs `python3 -B portable_build.py --profile balanced` with the pinned sibling repositories. This produces a single Python zip application under ignored `.local/installers/`. The recipient needs only the reviewed installer, Python 3.11+, Git, and prerequisites for the selected client. Confirm its SHA-256 against a trusted release digest before executing it. The embedded inventory checks consistency only.

Use the actual path in place of `setup.pyz`. Choose `claude`, `codex`, `shared` or `both`. For example, for both clients run

```sh
python3 -I setup.pyz plan both
python3 -I setup.pyz install both
python3 -I setup.pyz doctor both
```

The plan reports destinations and launcher selection. Installation prepares the shared runtime, then Codex, then Claude. They are separate operations. If one stops, check each client separately. Repeating an install verifies an existing matching release. Keep the matching installer and use `python3 -I setup.pyz rollback claude` or `python3 -I setup.pyz rollback codex` for installs made by this package. The shared runtime and previous releases remain available. A Claude activation made by the older checkout script still uses that script for rollback.

- Claude needs the native CLI and Node on PATH. The package preserves an existing command status line or adds a silent context sampler if absent. Rollback disables the local preview, restores the previous selection and restores or removes the wrapper. Retry an interrupted switch with the matching installer using `install claude` to finish or `rollback claude` to restore the previous selection. After rollback you can change your status command and reinstall. To switch profiles, roll back with the original package before installing the new one. Until activation finishes, cancelling a profile switch restores the previous marketplace. Rolling back a completed installation leaves the inactive marketplace registered. Recovery checks the saved profile paths and cached files before reusing them. If unrelated registration or cache changes are detected, the installer stops. Keep your previous installer for older releases.
  - Run one Claude install or rollback at a time per home directory, including when using `both`. If another setup is running, wait for it to finish and retry. Older installers and manual Claude commands do not participate in this lock.
  - Both activation routes check the destination cache before changing registration. For a missing version, the nearest existing directory must allow creation. During cancellation, an unexpected `.orphaned_at` in the outgoing cache blocks Claude from overwriting it. Inspect and preserve the entry before retrying.
  - A profile switch can replace an inactive marketplace that the installer recognizes as its own. While the first install is pending, including after an interruption, avoid manually registering `workflow-preview` at the exact directory generated by the installer. Automatic recovery cannot distinguish that manual registration from a successful installer write and may redirect it during a later profile switch.
- Codex uses the full pinned setup. A new machine downloads Node, npm dependencies and Chromium during bootstrap. Existing configuration conflicts stop installation. Review the affected paths before opting into `--migrate-managed-config` on the first installation. Keep CODEX_HOME stable.
- If a fresh installation already has `~/.local/bin/codex`, the package leaves that entry under its original owner and installs the managed command as `~/.local/bin/codex-managed`. Existing managed setups keep their original launcher name.
- For a previously migrated installation, `python3 -I setup.pyz check-launcher codex` checks the exact release, original saved symlink and the rest of the managed installation. Only if that check succeeds and replacement is intended, `python3 -I setup.pyz repair-launcher codex` restores the recorded wrapper under the lifecycle lock and runs doctor. This does not disable the standalone updater. A different symlink or additional drift stops recovery.

## Release checks

Run `node --test` and `python3 -B -m unittest -q` from the checkout. Set `CHECK_LOCAL_PINS=1` when the sibling setup repositories and both CLIs are available. The [catalog](catalog/README.md) lists additional integration checks. Historical benchmarks, private project pins and held-out probes stay local. The published tests use synthetic inputs and public setup revisions.

## License

The original code and documentation in this repository are available under
the [MIT License](LICENSE). Third-party materials retain their own licenses.
See the [Claude Code notices](catalog/claude-code-setup-notices.md),
[Codex notices](catalog/codex-setup-notices.md) and
[Superpowers license](catalog/superpowers-LICENSE).
