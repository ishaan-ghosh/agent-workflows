// Use upstream's family parsing and user allowlist. The active profile owns
// routing advice, and every agent must pass an explicit model, even if pinned.
import { readFileSync } from 'node:fs';
import { evaluate, readAllowed, readMode } from './upstream-model-policy.mjs';

try {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  const mode = readMode(process.env);
  const allowed = readAllowed(process.env);
  const result = evaluate(input, { mode: 'deny', allowed });
  if (mode !== 'off' && result?.hookSpecificOutput?.permissionDecision === 'deny') {
    const reason = 'Use a non-fork agent and explicitly set a model from the allowed list (' +
      allowed.join(', ') + '). Follow the current session policy for this task.';
    const output = mode === 'warn' ? { additionalContext: reason }
      : { permissionDecision: mode, permissionDecisionReason: reason };
    process.stdout.write(JSON.stringify({hookSpecificOutput:{hookEventName:'PreToolUse',...output}}));
  }
} catch {
  process.stderr.write('model-policy: unable to evaluate input\n');
}
