// Claude plugin hook. The shared status-line sampler stores only a percentage.
import { readFileSync, lstatSync, openSync, closeSync, writeSync, unlinkSync, fstatSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

function notify(event) {
  const hook = event.hook_event_name;
  if (typeof event.session_id !== 'string' || !event.session_id || event.agent_id) return;
  if (!['PostToolUse', 'UserPromptSubmit'].includes(hook)) return;
  const dir = join(homedir(), '.agent-workflows-context');
  const meta = lstatSync(dir);
  if (!meta.isDirectory() || meta.uid !== process.getuid() || (meta.mode & 0o077)) return;
  const key = join(dir, createHash('sha256').update(event.session_id).digest('hex'));
  const sample = lstatSync(key);
  const age = Date.now() - sample.mtimeMs;
  if (!sample.isFile() || sample.size > 64 || age < 0 || age > 120000) return;
  const value = Number(readFileSync(key, 'utf8'));
  if (!Number.isFinite(value) || value < 30 || value > 100) return;
  const additionalContext = 'Claude context reached '+value+'% used (30% checkpoint). '+
    'Choose a safe transition point. Do not stop running agents. Use dev-setup:worktree-handoff with --claude-transition, report the prompt file path, and refresh the note and prompt as agents return. '+
    'Respect the current request, permissions and other writers. If a note cannot be saved safely, summarize in chat instead. No need to restart a completed task.';
  const data = Buffer.from(JSON.stringify({hookSpecificOutput:{hookEventName:hook, additionalContext}}));
  const marker = key+'.sent';
  const fd = openSync(marker, 'wx', 0o600);
  try {
    // One small synchronous write exposes EPIPE before we commit the marker.
    if (writeSync(1, data) !== data.length) throw new Error('Incomplete hook output');
  } catch {
    const own = fstatSync(fd);
    const current = lstatSync(marker);
    if (own.dev === current.dev && own.ino === current.ino) unlinkSync(marker);
  } finally {
    closeSync(fd);
  }
}

try {
  if (process.argv[2] === 'notify') notify(JSON.parse(readFileSync(0, 'utf8')));
} catch { /* Missing sample, duplicate event or unavailable state. */ }
