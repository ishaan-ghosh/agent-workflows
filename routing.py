"""Apply personal dispatch defaults after validating the two source snapshots."""
import re


def routed(path, raw, models):
    if path == 'codex/agents/audit_verifier.toml':
        return raw.replace(b'Read-only focused verifier for disputed or single-reviewer audit findings.',
                           b'Read-only critic of recorded audit reports and focused finding verifier.').replace(
            b'Verify only the supplied finding scope',
            b'Adversarial review is a critique of the initial review. For the critique stage,\n'
            b'read primary-initial.md and peer-review.md, challenge each claim and clean\n'
            b'conclusion against the target, and return verdicts in the generated format.\n'
            b'For focused verification, verify only the supplied finding scope')
    if not path.endswith('.md'):
        return raw
    text = raw.decode()
    if path == 'skills/shared-audit/SKILL.md':
        text = text.replace('Sonnet for the primary',models['review'].title()+' for the primary')
        text = text.replace('Sonnet for any',models['worker'].title()+' for any')
        text = text.replace('Opus for final',models['gate'].title()+' for final')
    elif path == 'claude/agents/reviewer.md':
        text = text.replace('a separate adversarial whole-target gate', 'an independent final code review')
    elif path.startswith('claude/skills/'):
        policy = ('Always pass an explicit model. Never fork. '
                  f'Use {models["worker"]} for routine implementation, {models["complex"]} for complex work, '
                  f'{models["review"]} for first review, {models["gate"]} for critique, final review and verification, '
                  f'{models["research"]} for research and {models["collection"]} for mechanical gathering. '
                  'Spot-check consequential facts.')
        text = re.sub(r'^<!-- dev-setup adaptation: .*model: opus.* -->$',
                      policy, text, flags=re.M)
        text = re.sub(r'^Pick the agent by the kind of work: .*$',policy,text,flags=re.M)
        text = text.replace('model: "opus"',f'model: "{models["planning"]}"')
        for role in ('worker', 'reviewer'):
            model = models['worker' if role=='worker' else 'review']
            text = text.replace(f'subagent_type: "dev-setup:{role}"',
                                f'subagent_type: "dev-setup:{role}", model: "{model}"')
        text = text.replace('(pinned to the most capable model)', f'(model: "{models["gate"]}")')
        text = text.replace('fresh `dev-setup:reviewer` on the whole branch',
                            f'fresh `dev-setup:reviewer` with `model: "{models["gate"]}"` on the whole branch')
        text = text.replace('dev-setup:audit-flow skill', 'dev-setup:shared-audit skill')
        text = text.replace('model: "sonnet"` to collect context (file sweeps',
                            f'model: "{models["collection"]}"` to collect context (file sweeps')
    elif path.startswith('codex/skills/'):
        for old, new in (
            ('Astra remains', 'The parent remains'), ('this Astra session', 'this session'),
            ('Luna or Sol', '`mechanical_worker` or `complex_worker`'),
            ('bounded Luna `repo_explorer`', 'bounded `repo_explorer`'),
            ('Sol reviewer', 'reviewer'), ('Luna', '`mechanical_worker`'), ('Sol', '`complex_worker`')
        ):
            text = re.sub(r'\b'+re.escape(old)+r'(?!\w)', lambda _: new, text)
        if re.search(r'\b(?:Astra|Sol|Luna)\b', text):
            raise ValueError('Unresolved model routing in '+path)
    return text.encode()
