"""Ask native CLIs to list staged skills offline. No credential or working tree mounts."""
from pathlib import Path
import subprocess
import json
import uuid
import os
import tempfile
import shutil
from adapters import marketplace, projection
from bundle import build, payload, verify, CLIENTS, require
from isolated import BASE, IMAGE, native_binary

PROBE=r"""
import subprocess,os,sys,json,pathlib
client=sys.argv[1]
home=pathlib.Path('/tmp/home')
home.mkdir()
helpers=home/'.local/share/agent-workflows/.local/releases'
helpers.mkdir(parents=True)
(helpers/sys.argv[2]).symlink_to('/release')
os.chdir('/tmp')
os.environ.update(HOME=str(home),CODEX_HOME=str(home/'.codex'),DISABLE_AUTOUPDATER='1',
                  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1')
if client=='codex':
    (home/'.codex').mkdir()
    (home/'.codex/agents').mkdir()
    (home/'.agents').mkdir()
    (home/'.agents/skills').mkdir()
    for folder, target in [('skills','.agents/skills'),('agents','.codex/agents')]:
        for entry in (pathlib.Path('/market/codex')/folder).iterdir():
            (home/target/entry.name).symlink_to(entry)
    cmd=['codex','app-server']
elif len(sys.argv)>3:
    exec(pathlib.Path('/market/rehearsal.py').read_text())
else:
    for args in [['marketplace','add','/market'],['install','dev-setup@workflow-preview']]:
        subprocess.run(['claude','plugin',*args],check=True,stdout=sys.stderr)
    cached=list((home/'.claude/plugins/cache').rglob('worktree-handoff/SKILL.md'))
    if len(cached)!=1 or cached[0].is_symlink():raise RuntimeError('Missing cached handoff')
    cmd=['claude','-p','--strict-mcp-config','--setting-sources','user',
         '--no-session-persistence','--verbose','--input-format','stream-json','--output-format','stream-json']
skills=home/'.agents/skills' if client=='codex' else cached[0].parents[1]
for skill,helper in [('worktree-handoff','handoff.py'),('shared-audit','audit/cli.mjs')]:
    text=(skills/skill/'SKILL.md').read_text()
    path=helpers/sys.argv[2]/helper
    if str(path) not in os.path.expandvars(text) or not path.is_file():
        raise RuntimeError('Missing helper '+helper)
proc=subprocess.Popen(cmd,stdin=-1,stdout=-1,text=True)
def send(data):
    print(json.dumps(data),file=proc.stdin,flush=True)
def recv(key,expected):
    for line in proc.stdout:
        event=json.loads(line)
        if event.get(key)==expected:
            return event
    raise RuntimeError('No initialization response')
if client=='codex':
    send(dict(id=1,method='initialize',params=dict(clientInfo=dict(name='skill_check',version='1.0.0'))))
    recv('id',1)
    send(dict(method='initialized',params={}))
    send(dict(id=2,method='skills/list',params=dict(cwds=['/tmp'],forceReload=True)))
    item=recv('id',2)['result']['data'][0]
    names=[s['name'] for s in item['skills'] if s['enabled']]
    if item.get('errors'):raise RuntimeError(str(item['errors'])[:500])
else:
    send(dict(type='control_request',request_id='probe',request=dict(subtype='initialize')))
    data=recv('type','control_response')['response']['response']
    expected={'dev-setup:'+p.stem for p in pathlib.Path('/market/plugin/agents').glob('*.md')}
    assert len(expected)==7
    assert sum(a['name'] in expected for a in data['agents'])==7
    available={agent['name'] for agent in data['agents']}
    if expected-available:raise RuntimeError('Missing agents: '+str(expected-available))
    names=[s['name'] for s in data['commands'] if s['name'].startswith('dev-setup:')]
    names=[n.split(':',1)[1] for n in names]
proc.terminate()
proc.wait(timeout=5)
if len(sys.argv)>3:
    rollback()
print(json.dumps(names))
"""

def discover(release,client):
    with tempfile.TemporaryDirectory() as tmp:
        market=Path(tmp)/'market'
        marketplace(release,market)
        for name,data in projection(release,'codex').items():
            path=market/'codex'/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        probe(release,client,market)

def probe(release,client,market,upgrade=False):
    verify(release)
    require(client in CLIENTS,'Unknown client')
    binary=native_binary(client)
    name='skill-check-'+uuid.uuid4().hex
    mounts=[]
    if (market/'github').is_file():
        # The host Git and the slim image use different glibc versions. Mount
        # only this binary and its runtime, never host Git settings or keys.
        libs=Path('/lib/x86_64-linux-gnu')
        for path in [Path('/usr/bin/git'),*(libs/f for f in
                ('ld-linux-x86-64.so.2','libc.so.6','libpcre2-8.so.0','libz.so.1'))]:
            mounts+=['--mount',f'type=bind,src={path.resolve(strict=True)},dst=/git-host/{path.name},readonly']
    cmd=BASE+['--name',name,'--user',f'{os.getuid()}:{os.getgid()}','-w','/tmp',
              '--mount',f'type=bind,src={release},dst=/release,readonly',
              '--mount',f'type=bind,src={market},dst=/market,readonly',
              '--mount',f'type=bind,src={binary},dst=/usr/local/bin/{client},readonly',
              *(['--mount',f'type=bind,src={Path(shutil.which("node")).resolve()},dst=/usr/local/bin/node,readonly'] if upgrade else []),
              *mounts,IMAGE,'python','-I','-B','-c',PROBE,client,release.name,*(['upgrade'] if upgrade else [])]
    try:
        result=subprocess.run(cmd,timeout=60 if upgrade else 25,capture_output=True,text=True)
    except subprocess.TimeoutExpired:
        subprocess.run(['docker','kill',name],stdout=-3,stderr=-3,timeout=10)
        raise
    require(result.returncode==0,result.stderr[-800:])
    names=json.loads(result.stdout)
    expected={d.name for d in (release/client/'skills').iterdir()}
    commands={'audit','audit-flow'} if client=='claude' else set()
    missing=sorted(n for n in expected|commands if names.count(n)!=1)
    require(not missing,f'{client} missing or duplicated: {missing}')
    print(client,'discovered',len(expected),'skills')

if __name__=='__main__':
    release=build(payload())
    for client in CLIENTS:
        discover(release,client)
