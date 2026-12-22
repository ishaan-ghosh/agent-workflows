// "sample" forwards status-line input unchanged. "notify" consumes only session metadata.
import { readFileSync, mkdirSync, lstatSync, openSync, closeSync, writeFileSync, renameSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { createHash, randomUUID } from 'node:crypto';

function run(raw, mode) {
  const event = JSON.parse(raw);
  if (typeof event.session_id !== 'string' || !event.session_id || event.agent_id) return;
  const hook = event.hook_event_name;
  const used = event.context_window?.used_percentage;
  if (mode === 'sample') {
    if (!Number.isFinite(used) || used < 0 || used > 100) return;
  } else if (mode !== 'notify' || !['PostToolUse','UserPromptSubmit'].includes(hook)) return;

  const dir = join(homedir(), '.agent-workflows-context');
  try { mkdirSync(dir, {mode:0o700}); } catch (e) { if (e.code !== 'EEXIST') throw e; }
  const meta = lstatSync(dir);
  if (!meta.isDirectory() || meta.uid !== process.getuid() || (meta.mode & 0o077)) return;
  const key = join(dir, createHash('sha256').update(event.session_id).digest('hex'));
  if (mode === 'sample') {
    const tmp = key + '.' + randomUUID();
    writeFileSync(tmp, String(used), {flag:'wx',mode:0o600});
    renameSync(tmp, key);
    return;
  }
  const age = Date.now() - statSync(key).mtimeMs;
  if (age < 0 || age > 120000) return;
  const value = Number(readFileSync(key, 'utf8'));
  if (!Number.isFinite(value) || value < 30 || value > 100) return;
  closeSync(openSync(key+'.sent','wx',0o600));
  const additionalContext = 'Claude context reached '+value+'% used (30% checkpoint). '+
    'Choose a safe transition point. Do not stop running agents. Use dev-setup:worktree-handoff with --claude-transition, report the prompt file path, and refresh the note and prompt as agents return. '+
    'Respect the current request, permissions and other writers. If a note cannot be saved safely, summarize in chat instead. No need to restart a completed task.';
  process.stdout.write(JSON.stringify({hookSpecificOutput:{hookEventName:hook,additionalContext}}));
}

const raw = readFileSync(0);
if (process.argv[2] === 'sample') process.stdout.write(raw);
try { run(raw,process.argv[2]); } catch { /* missing sample, duplicate or unavailable state */ }
