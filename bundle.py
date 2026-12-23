"""Build versioned skill payloads locally. No live client configuration or installation."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import tomllib
from routing import routed

ROOT=Path(__file__).resolve().parent
CAT=ROOT/'catalog'
SHARED=('shared-audit','worktree-handoff')
CLIENTS=('claude','codex')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok,message):
    if not ok:
        raise ValueError(message)


def checked(path):
    require(path.resolve(strict=True)==path and path.is_file(),f'Expected a regular file: {path}')
    return path.read_bytes()


def relative(name):
    p=Path(name)
    require(not p.is_absolute() and '..' not in p.parts and str(p)==name and p.parts,'Bad payload path')
    return name


def render(row):
    src=relative(row['source'])
    raw,codex=project(src)
    require(digest(raw)==row['sha256'],'Source drift: '+src)
    require(digest(codex)==row['codex_sha256'],'Codex output drift: '+src)
    return raw,codex


def project(src):
    raw=checked(CAT/'source'/src)
    overlay=CAT/'overlays'/(src+'.json')
    lines=raw.decode().splitlines(keepends=True)
    if os.path.lexists(overlay):
        limit=len(lines)
        for start,end,body in reversed(json.loads(checked(overlay))):
            require(0<=start<=end<=limit,'Invalid or overlapping overlay: '+src)
            lines[start:end]=[body]
            limit=start
    return raw,''.join(lines).encode()


def payload(profile='balanced'):
    config=json.loads(checked(ROOT/'profiles.json'))
    require(profile in config['profiles'],'Unknown profile')
    routes={}
    for client in CLIENTS:
        tiers={**config['profiles'][profile],**config['overrides'].get(client,{}).get(profile,{})}
        routes[client]={role:config['models'][client][tier] for role,tier in tiers.items()}
    manifest=json.loads(checked(CAT/'manifest.json'))
    files={}
    for row in manifest['files']:
        for client,name,raw in zip(CLIENTS,[row['source'],row['codex']],render(row)):
            key=f'{client}/skills/'+relative(name)
            require(key not in files,'Duplicate skill file')
            files[key]=raw
    for client in CLIENTS:
        roots=[p for p in files if p.startswith(client+'/') and p.endswith('/SKILL.md')]
        require(len(roots)==10,'Expected ten native workflows')
        for p in roots:
            require(files[p].decode().splitlines()[1]=='name: '+Path(p).parent.name,'Skill name mismatch')
    files['claude/.claude-plugin/plugin.json']=json.dumps(dict(name='dev-setup',version='0.1.4-preview.1',
        description='Isolated workflow skill payload for compatibility checks.')).encode()
    for rel,expected in json.loads(checked(CAT/'roles.json')).items():
        client,filename=relative(rel).split('/')
        raw=checked(CAT/'roles'/rel)
        require(client in CLIENTS and digest(raw)==expected,'Agent source drift')
        if client=='codex':
            # Discard the pinned model before applying the selected profile.
            raw=re.sub(rb'^model = "gpt-5\.6-(?:sol|luna)"\n',b'',raw,flags=re.M)
            role=tomllib.loads(raw.decode())
            require('model' not in role and role['name']==Path(filename).stem,'Invalid Codex agent')
        files[client+'/agents/'+filename]=raw
    for alias in ('audit','audit-flow'):
        files['claude/commands/'+alias+'.md']=(
            '---\ndescription: Route an explicit audit request to the shared audit workflow.\n---\n'
            'Use dev-setup:shared-audit for new audits. Keep existing audits on their original engine. '
            'Check the selected repository and scope before starting. Request: $ARGUMENTS\n').encode()
    for name in ('LICENSE','superpowers-LICENSE','claude-code-setup-notices.md','codex-setup-notices.md','manifest.json'):
        files['catalog/'+name]=checked(CAT/name)
    for name in ('handoff.py','audit/cli.mjs','audit/manifest.json',*(f'skills/{s}/SKILL.md' for s in SHARED)):
        files[name]=checked(ROOT/name)
    for name,expected in json.loads(files['audit/manifest.json'])['files'].items():
        key='audit/core/'+relative(name)
        files[key]=checked(ROOT/key)
        require(digest(files[key])==expected,'Audit package drift')
    files['claude/hooks/scripts/context.mjs']=checked(ROOT/'context.mjs')
    files['routes.json']=json.dumps(dict(profile=profile,**routes),sort_keys=True).encode()
    files={key:routed(key,raw,routes['claude']) for key,raw in files.items()}
    roles={'worker':'worker','reviewer':'review','audit_verifier':'gate','repo_explorer':'collection',
           'github_researcher':'research','web_researcher':'research','mechanical_worker':'worker',
           'complex_worker':'complex','final_reviewer':'gate'}
    files['codex/agents/final_reviewer.toml']=files['codex/agents/reviewer.toml'].replace(
        b'name = "reviewer"',b'name = "final_reviewer"').replace(b'description = "',b'description = "Final-diff gate. ')
    for key,raw in list(files.items()):
        if '/agents/' in key:
            client=key.split('/')[0]
            model=routes[client][roles[Path(key).stem.replace('-','_')]]
            if client=='codex':
                files[key]=(f'model = "{model}"\n').encode()+raw
            else:
                files[key]=re.sub(rb'^model: \w+$',b'model: '+model.encode(),raw,flags=re.M)
    return files


def describe(files):
    return json.dumps({'schema':1,'files':{k:digest(v) for k,v in files.items()},
        'links':{f'{c}/skills/{s}':'../../skills/'+s for c in CLIENTS for s in SHARED}},
        sort_keys=True,indent=2).encode()+b'\n'


def verify(path):
    require(path.resolve(strict=True)==path,'Unexpected symlink in release path')
    raw=checked(path/'bundle.json')
    require(digest(raw)==path.name,'Release ID mismatch')
    spec=json.loads(raw)
    require(spec['schema']==1,'Unknown bundle version')
    expected=set(spec['files'])|set(spec['links'])|{'bundle.json'}
    actual={str(f.relative_to(path)) for f in path.rglob('*') if f.is_symlink() or not f.is_dir()}
    require(actual==expected,'Unexpected or missing release contents')
    for key,sha in spec['files'].items():
        require(digest(checked(path/relative(key)))==sha,'Release drift: '+key)
    for key,target in spec['links'].items():
        file=path/relative(key)
        require(file.is_symlink() and os.readlink(file)==target and
                file.resolve(strict=True)==path/'skills'/file.name,'Skill link drift')
    return path


def build(files,checkout=ROOT):
    root=checkout/'.local/releases'
    require(root.resolve()==root,'Refusing symlinked staging root')
    subprocess.run(['git','--no-optional-locks','-C',checkout,'check-ignore','-q','--','.local/releases/test'],
                   env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')},check=True)
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    manifest=describe(files)
    dest=root/digest(manifest)
    if os.path.lexists(dest):
        return verify(dest)
    with tempfile.TemporaryDirectory(dir=root) as d:
        temp=Path(d)/'bundle'
        for key,data in {**files,'bundle.json':manifest}.items():
            p=temp/relative(key)
            p.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            with p.open('xb') as f:
                f.write(data)
        for key,target in json.loads(manifest)['links'].items():
            (temp/key).symlink_to(target,target_is_directory=True)
        temp.rename(dest)
    return verify(dest)


if __name__=='__main__':
    print(build(payload()))
