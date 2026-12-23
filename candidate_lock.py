"""Print proposed digests for review, or refresh every lock after an intended edit."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from adapters import candidate_digest, codex_source, marketplace, upgrade
from bundle import CAT, ROOT, build, checked, digest, payload, project
from bundle import require
import claude_integration
from full_setup import assemble, fingerprint
from install_handoff import SOURCES, commands

PROFILES=('economy','balanced','thorough')


def candidate(profile):
    release=build(payload(profile))
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        marketplace(release,base/'claude')
        codex_source(base/'codex')
        upgrade(release,base/'codex')
        return {'bundle':release.name, **{client:candidate_digest(release,client,base/client)
                                        for client in ('claude','codex')}}


def full(profile):
    with tempfile.TemporaryDirectory() as tmp:
        return fingerprint(assemble(Path(tmp).resolve(),profile,locked=False)[0])


def save(path,data):
    text=json.dumps(data,indent=2)+'\n'
    if checked(path).decode()!=text:
        path.write_text(text)
        print('Updated',path.relative_to(ROOT))


def listed(folder,names,lock):
    """An unlisted file is never shipped, so say so."""
    actual={p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
    require(actual==set(names),f'{lock} does not match {folder}: {sorted(actual^set(names))}')


def check_claude_files():
    source=claude_integration.SOURCE
    listed(source/'agents',[name+'.md' for name,_ in claude_integration.AGENTS],'claude_integration.py')
    listed(source/'hooks/scripts',claude_integration.SCRIPTS,'claude_integration.py')


def released_commands():
    """Recognize this version's /handoff copies later, whichever installer wrote them."""
    home=Path('/home/user')
    bundle=json.loads(checked(CAT/'candidates.json'))['balanced']['bundle']
    return {path.relative_to(home).as_posix():digest(data) for path,data in commands(
        home,home/'.local/share/agent-workflows/.local/releases'/bundle,
        {name:checked(ROOT/'skills/handoff'/name) for name in SOURCES}).items() if 'agents/openai.yaml' not in str(path)}


def refresh():
    """Later locks depend on earlier ones, so the order matters."""
    check_claude_files()
    path=CAT/'manifest.json'
    manifest=json.loads(checked(path))
    listed(CAT/'source',[row['source'] for row in manifest['files']],'catalog/manifest.json')
    for row in manifest['files']:
        raw,codex=project(row['source'])
        if digest(raw)!=row['sha256'] and (CAT/'overlays'/(row['source']+'.json')).exists():
            print(f"Check the Codex version of {row['source']}. Its overlay replaces fixed line numbers.")
        row.update(sha256=digest(raw),codex_sha256=digest(codex))
    save(path,manifest)
    path=CAT/'roles.json'
    listed(CAT/'roles',json.loads(checked(path)),'catalog/roles.json')
    save(path,{name:digest(checked(CAT/'roles'/name)) for name in json.loads(checked(path))})
    path=ROOT/'audit/manifest.json'
    audit=json.loads(checked(path))
    listed(ROOT/'audit/core',audit['files'],'audit/manifest.json')
    audit['files']={name:digest(checked(ROOT/'audit/core'/name)) for name in audit['files']}
    save(path,audit)
    save(CAT/'candidates.json',{p:candidate(p) for p in PROFILES})
    save(CAT/'full.json',{p:full(p) for p in PROFILES})
    # Start from the committed list, so repeated runs do not collect unreleased versions.
    path=CAT/'handoff-commands.json'
    known=json.loads(subprocess.check_output(['git','-C',ROOT,'show','HEAD:catalog/handoff-commands.json']))
    for name,sha in released_commands().items():
        known[name]=[*(x for x in known.get(name,[]) if x!=sha),sha]
    save(path,known)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write',action='store_true',help='Update the locks in place. Review them with git diff.')
    if parser.parse_args().write:
        refresh()
    else:
        print(json.dumps({p:candidate(p) for p in PROFILES},indent=2))
