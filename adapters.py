"""Project verified releases into temporary native setup fixtures."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from bundle import ROOT, SHARED, build, checked, digest, payload, relative, render, require, verify


def check_candidate(release,client,folder):
    verify(release)
    profile=json.loads(checked(release/'routes.json'))['profile']
    lock=json.loads(checked(ROOT/'catalog/candidates.json'))[profile]
    require(release.name==lock['bundle'],'Candidate bundle differs from locked version')
    require(candidate_digest(release,client,folder)==lock[client],client+' adapter output drift')


def candidate_digest(release,client,folder):
    if client=='claude':
        files={str(p.relative_to(folder)):digest(checked(p)) for p in folder.rglob('*')
               if not p.is_dir() or p.is_symlink()}
        # Include the wrapper template, never a user's actual command or settings.
        wrapper=status_line(release,dict(type='command',command='cat',refreshInterval=5))
        return digest(json.dumps([files,wrapper],sort_keys=True).encode())
    require(client=='codex','Unknown candidate client')
    raw=checked(folder/'candidate.json')
    for item in json.loads(raw)['artifacts']:
        path=folder/relative(item['source'])
        require(digest(checked(path))==item['sha256'],'Codex candidate source drift')
    return digest(raw)


def projection(release, client):
    verify(release)
    require(client in ('claude','codex'), 'Unknown client')
    tree = release/client
    files = {str(p.relative_to(tree)):p.read_bytes() for p in tree.rglob('*') if p.is_file()}
    base = f'$HOME/.local/share/agent-workflows/.local/releases/{release.name}'
    if client=='claude':
        for alias in ('audit','audit-flow'):
            key = f'commands/{alias}.md'
            legacy = (f'For an existing dev-setup 0.1.3 audit from the pinned Claude setup, the original '
                      f'helpers are in "{base}/audit/core/legacy/scripts". Check the original engine identity '
                      'and run ownership before resuming. Preserve its directory, prompts and receipts. '
                      'Stop on a mismatch. Never start a replacement for an active run. ')
            files[key] = files[key].replace(b'Check the selected',legacy.encode()+b'Check the selected')
    for name in SHARED:
        key = f'skills/{name}/SKILL.md'
        text = (release/key).read_text()
        start = text.index('\n---\n') + 5
        end = text.index('\n\n', start+1)
        helper = 'audit/cli.mjs' if name=='shared-audit' else 'handoff.py'
        paragraph = text[start:end]
        if name=='shared-audit':
            paragraph = paragraph[paragraph.index('Run from the selected'):]
        else:
            paragraph = 'Use Python 3.11+ from the selected worktree.'
        files[key] = (text[:start]+f'\nUse "{base}/{helper}" as '+
                      ('CLI' if name=='shared-audit' else '/path/to/handoff.py')+
                      f' below. The workflow checkout for references is "{base}". '+paragraph+text[end:]).encode()
    return files


def status_line(release, existing):
    """Render a candidate user setting in memory. Never read or write live settings."""
    verify(release)
    require(existing.get('type')=='command' and isinstance(existing.get('command'),str)
            and existing['command'].strip(),'Expected an existing status command')
    require('context.mjs" sample' not in existing['command'],'Already wrapped')
    script = f'$HOME/.local/share/agent-workflows/.local/releases/{release.name}/claude/hooks/scripts/context.mjs'
    require((release/'claude/hooks/scripts/context.mjs').is_file(),'Missing status helper')
    return {**existing,'command':f'node "{script}" sample | (\n'+existing['command']+'\n)'}


def marketplace(release, dest):
    dest.mkdir()
    files = projection(release,'claude')
    from claude_integration import integrate
    integrate(files,release)
    # The status line uses the immutable shared sampler. Cache the independently
    # versioned notification handler in the plugin so Codex needs no reinstall.
    files['hooks/scripts/context.mjs'] = checked(ROOT/'claude_notify.mjs')
    hooks = json.loads(files['hooks/hooks.json'])
    for event in ('UserPromptSubmit','PostToolUse'):
        hooks['hooks'].setdefault(event,[]).append({'hooks':[dict(type='command',
            command='node "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/context.mjs" notify',timeout=3)]})
    files['hooks/hooks.json'] = json.dumps(hooks).encode()
    # The Claude cache key includes the plugin version. Bind the hooks and projected
    # skill paths too, as they are generated after the shared bundle was hashed.
    metadata='.claude-plugin/plugin.json'
    plugin=json.loads(files[metadata])
    fingerprint=digest(json.dumps({k:digest(v) for k,v in files.items()},sort_keys=True).encode())
    plugin['version']='0.1.5-preview.1.h'+fingerprint[:16]
    files[metadata]=json.dumps(plugin).encode()
    for rel, data in files.items():
        path = dest/'plugin'/rel
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
    (dest/'.claude-plugin').mkdir()
    (dest/'.claude-plugin/marketplace.json').write_text(json.dumps(dict(
        name='workflow-preview',owner={'name':'Local preview'},
        plugins=[dict(name='dev-setup',source='./plugin',description='Local workflow rehearsal')])))


def upgrade(release, repo):
    routes = json.loads((release/'routes.json').read_text())['codex']
    spec = json.loads((repo/'release.json').read_text())
    entries = {item['source']:item for item in spec['artifacts']}
    require(len(entries)==len(spec['artifacts']), 'Unexpected duplicate source')
    for rel, data in projection(release,'codex').items():
        source = 'payload/'+rel
        if source not in entries:
            if rel=='agents/final_reviewer.toml':
                entries[source] = dict(source=source,target_root='codex_home',target=rel,mode='0644')
            else:
                require(rel in {f'skills/{name}/SKILL.md' for name in SHARED}, 'Unexpected target')
                entries[source] = dict(source=source,target_root='user_home',target='.agents/'+rel,mode='0644')
        path = repo/source
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        entries[source]['sha256'] = digest(data)
    for name in ('AGENTS.md','config/managed.toml','profiles/review.config.toml'):
        source = 'payload/'+name
        path = repo/source
        data = path.read_text()
        if name=='AGENTS.md':
            data = data.replace('Use `codex-audit-flow` before', 'Keep active audits on their original engine. Use `shared-audit` for new audits before')
            data = re.sub(r'Luna subagents.*?for its role\.',
                          'Choose workers, reviewers and verifiers by role. Give each only the context needed. '
                          'Continue through automatic compaction. Use worktree-handoff when pausing or switching sessions.',
                          data,flags=re.S)
        else:
            data = re.sub(r'^(?:review_model|default_subagent_model|model) = "gpt-5\.6-(?:sol|luna)"\n',
                          '', data, flags=re.M)
            data = data.replace('model = "gpt-6-astra"', f'model = "{routes["parent"]}"')
            if name=='profiles/review.config.toml':
                data = f'model = "{routes["gate"]}"\n'+data
            require(f'model = "{routes["gate" if name.startswith("profiles") else "parent"]}"' in data
                    and 'gpt-5.6' not in data,f'Model replacement no longer matches {name}. Update adapters.py')
        if name=='AGENTS.md':
            require('Use `shared-audit` for new audits' in data and 'Choose workers, reviewers and verifiers by role' in data,
                    'Text replacement no longer matches AGENTS.md. Update adapters.py')
        path.write_text(data)
        entries[source]['sha256'] = digest(path.read_bytes())
    # Preserve the legacy engine's schema. Only replace example lines from
    # the pinned source with their neutral equivalents in the shared schemas.
    for name,lines in [('audit-metadata',(15,22)),('profile-schema',(25,26,41))]:
        source=f'payload/skills/codex-audit-flow/references/{name}.md'
        path=repo/source
        original=checked(path).splitlines(keepends=True)
        examples=checked(release/'audit/core'/(name.upper()+'.md')).splitlines(keepends=True)
        for number in lines:
            require(original[number-1].split(b':')[0]==examples[number-1].split(b':')[0],
                    f'Example line {number} moved in {name}. Update the line numbers in adapters.py')
            original[number-1]=examples[number-1]
        path.write_bytes(b''.join(original))
        entries[source]['sha256']=digest(checked(path))
    spec.update(artifacts=list(entries.values()))
    # A new toolchain alone must also be a new version, or installs would not update to it.
    locks=[digest(checked(ROOT/'vendor/codex-setup'/name)) for name in ('component-lock.json','toolchain/package-lock.json')]
    spec['version']='0.1.1-preview.2.h'+digest(json.dumps([spec,locks],sort_keys=True).encode())[:16]
    (repo/'candidate.json').write_text(json.dumps(spec))


def codex_source(repo):
    """Assemble the Codex setup. Its shared skills and roles exist only in the catalog."""
    repo.mkdir()
    source = ROOT/'vendor/codex-setup'
    paths = [source/'release.json',source/'tests/core/lifecycle.test.mjs']
    for name in ('lib','payload'):
        paths.extend(p for p in (source/name).rglob('*') if p.is_symlink() or not p.is_dir())
    for path in paths:
        dest = repo/path.relative_to(source)
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(checked(path))
    generated = {'skills/'+relative(row['codex']):render(row)[1]
                 for row in json.loads(checked(ROOT/'catalog/manifest.json'))['files']}
    generated.update({'agents/'+path.name:checked(path) for path in (ROOT/'catalog/roles/codex').iterdir()})
    for name,data in generated.items():
        dest = repo/'payload'/name
        require(not os.path.lexists(dest),f'Edit {name} in catalog, not in vendor')
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
    spec = json.loads(checked(repo/'release.json'))
    shipped = {str(p.relative_to(repo)) for p in (repo/'payload').rglob('*') if p.is_file()}
    listed = {item['source'] for item in spec['artifacts']}
    require(shipped==listed,f'Update vendor/codex-setup/release.json for {sorted(shipped^listed)}')
    for item in spec['artifacts']:
        item['sha256'] = digest(checked(repo/item['source']))
    (repo/'release.json').write_text(json.dumps(spec,indent=2)+'\n')


def rehearse(profile='balanced'):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        repo = root/'setup'
        codex_source(repo)
        home = root/'home'
        checkout = home/'.local/share/agent-workflows'
        subprocess.run(['git','init','-q',checkout],check=True)
        (checkout/'.gitignore').write_text('.local/\n')
        release = build(payload(profile),checkout)
        fixture = (repo/'tests/core/lifecycle.test.mjs').read_text().split('async function harness(')[0]
        require('function fakeToolchain(' in fixture and 'test(' not in fixture,'Fixture drift')
        script = repo/'tests/core/rehearse.mjs'
        script.write_text(fixture+(ROOT/'lifecycle.fixture.mjs').read_text())
        def run(step):
            subprocess.run(['node',script,step,release/'routes.json'],cwd=repo,env={'HOME':str(home),'PATH':os.environ['PATH']},check=True)
        run('install')
        upgrade(release,repo)
        check_candidate(release,'codex',repo)
        run('upgrade')


if __name__=='__main__':
    for profile in ('economy','balanced','thorough'):
        rehearse(profile)
