"""Adapt the upstream 0.1.4 plugin without changing the installed shared release."""
import json
import re
import subprocess
from bundle import ROOT,checked,require

UPSTREAM='416770aa9ad91b38b04d119e40fc21dc4fb9bd1a'


def upstream(path):
    return subprocess.check_output(['git','-C',ROOT.parent/'claude-code-setup','show',UPSTREAM+':'+path])


def integrate(files,release):
    roles=json.loads(checked(release/'routes.json'))['claude']
    for name,tier in [('worker','worker'),('reviewer','review'),('adversarial-reviewer','gate'),
                      ('audit-verifier','gate'),('repo-explorer','collection'),
                      ('web-researcher','research'),('github-researcher','research')]:
        key=f'agents/{name}.md'
        text=upstream(key).decode()
        text=re.sub(r'^model: \w+$','model: '+roles[tier],text,flags=re.M)
        if name=='adversarial-reviewer':
            header=text[:text.index('You are an isolated')]
            header=re.sub(r'^description: .*$', 'description: Read-only critique of the recorded initial review reports for shared-audit.',header,flags=re.M)
            constraints=text[text.index('## Hard constraints'):text.index('## Adversarial stance')]
            text=header+constraints+'''## Adversarial review

Adversarial review is a critique of the initial review. Read primary-initial.md and peer-review.md after both are recorded. Follow critique-prompt.md and verify the bound target. Challenge every claim, severity, assumption and reproduction against direct evidence. Test clean conclusions and look for shared blind spots.

Return the two required summary lines and a reasoned verdict per claim with file locations, executed checks, counterevidence and gaps. Separate any new findings. Another independent review of the code cannot replace this critique. The parent records critique.md.
'''
        if name=='audit-verifier':
            text=re.sub(r'^description: .*$', 'description: Read-only focused verifier for disputed, single-source and Sonnet findings. Use dev-setup:reviewer for primary, blind peer and final code reviews. Use dev-setup:adversarial-reviewer only for the critique of the recorded initial reports.',text,flags=re.M)
        if name=='worker':
            text=text.replace(' Bounded mechanical edits with no judgment calls (split, stitch, rename, reformat) go to a general-purpose agent with model "haiku" instead.','')
            text=text.replace(' (Purely mechanical edits belong to a haiku general-purpose agent, not to you.)','')
        if name=='reviewer':
            text=re.sub(r'^description: .*$', 'description: Read-only primary, blind peer, independent final or single-pass reviewer. Use dev-setup:adversarial-reviewer only to critique recorded initial reports.',text,flags=re.M)
            text=re.sub(r'You are the initial \(primary\) reviewer: .*? verifies before they count\.',
                        'Primary findings need independent verification. When the peer is not Opus, require a focused Opus verifier for Sonnet findings.',text)
            text=text.replace('Blind peer and final-diff passes use the separate `dev-setup:adversarial-reviewer` agent, and focused',
                              'Use separate sessions for primary, blind peer and independent final review. Focused')
            text=text.replace('normally `primary`, or the assigned supplemental key','`primary`, `peer` or `final_diff`')
        files[key]=text.replace('audit-flow','shared-audit').encode()

    # Single-pass document reviews use the review agent with the gate model.
    for path in ('brainstorming/spec-document-reviewer-prompt.md',
                 'writing-plans/plan-document-reviewer-prompt.md','writing-plans/SKILL.md'):
        key='skills/'+path
        text=files[key].decode()
        if path.endswith('reviewer-prompt.md'):
            text=re.sub(r'(subagent_type: "dev-setup:reviewer", model: )"\w+"',
                        lambda m:m[1]+'"'+roles['gate']+'"',text)
        files[key]=text.encode()
    files['skills/shared-audit/FINDINGS-SCHEMA.md']=checked(release/'audit/core/FINDINGS-SCHEMA.md')+(
        b'\nClaude model rule: Sonnet primary findings require Opus verification. When the peer is non-opus, '
        b'dispatch a fresh Opus verifier for each primary finding before synthesis.\n')
    audit='skills/shared-audit/SKILL.md'
    text=files[audit].decode()
    start=text.index('In Claude Code')
    end=text.index('\n1.',start)
    files[audit]=(text[:start]+f'''Launch each stage separately with an explicit model. Never fork.
Use separate dev-setup:reviewer sessions for primary and blind peer with `model: "{roles['review']}"` for both.
Use dev-setup:adversarial-reviewer for the critique of both recorded reports with `model: "{roles['gate']}"`.
Use a fresh dev-setup:reviewer for independent final review and dev-setup:audit-verifier for focused verification with `model: "{roles['gate']}"`.
When the primary ran on Sonnet and the peer did not run on Opus, have a fresh Opus verifier inspect every primary finding before synthesis, even when the peer agrees.
Record the actual model and concrete reviewer keys. The orchestrator checks the model requirement. The finalizer alone cannot verify it.
Use dev-setup:worker for separately approved fixes with `model: "{roles['worker']}"`.
'''+text[end:]).replace('audit/core/FINDINGS-SCHEMA.md','FINDINGS-SCHEMA.md beside this skill').encode()

    for key in ('hooks/hooks.json','hooks/scripts/read-policy.mjs','hooks/scripts/session-policy.mjs',
                'LICENSE','THIRD_PARTY_NOTICES.md'):
        files[key]=upstream(key)
    files['hooks/scripts/upstream-model-policy.mjs']=upstream('hooks/scripts/model-policy.mjs')
    files['hooks/scripts/model-policy.mjs']=checked(ROOT/'claude_policy.mjs')
    key='policy/session-policy.md'
    text=upstream(key).decode()
    start=text.index('## Subagent models')
    end=text.index('## Workflows',start)
    files[key]=(text[:start]+f'''## Subagent models

Pass an explicit model on every launch, including named agents. Never fork.
Use {roles['collection'].title()} for mechanical context and {roles['research']} for research requiring judgment.
Use {roles['planning']} for planning, {roles['worker']} for routine implementation and {roles['complex']} for complex tasks.
Use {roles['review']} for primary and blind peer. Use {roles['gate']} for adversarial critique of the recorded reports, independent final reviews, single-pass reviews and focused verification.
Sonnet primary findings need an independent Opus evidence check before synthesis.
Respect user overrides. Record actual model identities and spot-check consequential facts.

'''+text[end:].replace('`audit-flow`','`shared-audit`')).encode()
    key='.claude-plugin/plugin.json'
    plugin=json.loads(upstream(key))
    require(plugin['version']=='0.1.4' and plugin['name']=='dev-setup','Unexpected plugin base')
    plugin['author'].pop('email',None)
    plugin['description']='Engineering workflows, shared audit and worktree handoffs with profile-based agent routing.'
    files[key]=json.dumps(plugin).encode()
    key='.claude-plugin/marketplace.json'
    catalog=json.loads(upstream(key))
    require(catalog['name']=='claude-code-setup' and len(catalog['plugins'])==1,'Unexpected marketplace')
    entry=catalog['plugins'][0]
    require(entry['name']==plugin['name'] and entry['source']=='./','Unexpected plugin identity')
    catalog['description']=entry['description']=plugin['description']
    catalog['owner'].pop('email',None)
    files[key]=json.dumps(catalog).encode()
