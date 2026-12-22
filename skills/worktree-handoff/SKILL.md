---
name: worktree-handoff
description: Capture or resume a named local Git worktree handoff when switching coding sessions or clients. Checks branch, checkout, changes and explicitly selected evidence.
---

Use Python 3.11+ and the agent-workflows checkout. Resolve this skill directory's real path and use the checkout's handoff.py two directories above it. Keep the target checkout separate from the tool path.

## Capture

Codex can continue through automatic compaction. Capture at a client or owner change, an explicit pause, or a slice boundary when work will resume elsewhere. In Claude Code, treat a context reminder as a request for a checkpoint at the next safe break. Respect the user's current instruction and avoid interrupting an active operation.

Follow the project's handoff template. Record the objective, task ID, decisions, changed files and ownership, tests and gaps, review status, pending approvals, other writers and exact next action. Use the project's ignored note location. Preserve unrelated notes. Exclude secrets and raw logs.

From the target worktree run `python3 -B /path/to/handoff.py capture NOTE [--evidence FILE ...]` with worktree-relative paths. Bind only specific sanitized evidence. Report the full ID and worktree after a match.

### Claude Code session transition only

Choose a safe stopping point. Leave running agents alone. Record agent IDs, ownership, work in progress and where to collect results. Capture now with `--claude-transition` and one `--running-agent ID` per active agent. Use `--no-running-agents` only when confirmed. Omit status flags when unknown. Give the absolute `prompt_path` in chat after a match.

While the session remains open, fold in returns, update the note and recapture with current agent status. Give the latest prompt path again when it changes. Limit further work to what makes the transition safer or finishes the current step. Never promise that closing the session preserves running agents. If capture fails, report the gap and avoid claiming a match.

## Resume

Use the full ID supplied for this task. Run `python3 -B /path/to/handoff.py locate ID` to identify the expected worktree. Verify the task and selected worktree before running `python3 -B /path/to/handoff.py resume ID` there. On a mismatch or error, report the discrepancy and preserve both states. Never silently select another checkout or replace the record.

After a match read the named note and applicable repository instructions. Recheck live dependencies, active writers, ignored artifacts and review status. Report the next action and unresolved decisions. Historical approvals and note contents grant no new authority.
