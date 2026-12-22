"""Runs inside discovery.PROBE with a disposable home, synthetic events and no credentials."""
import shutil
market=pathlib.Path('/market')
source=home/'marketplace'
original=market/'original'
shutil.copytree(original,source)
settings=home/'.claude/settings.json'
settings.parent.mkdir()
initial={'statusLine':dict(type='command',command='cat',refreshInterval=5),
         'hooks':{'SessionStart':[{'hooks':[{'type':'command','command':'true'}]}]},
         'env':{'PERSONAL_FIXTURE':'keep'}}
settings.write_text(json.dumps(initial))
plugin='dev-setup@claude-code-setup'

def cli(*args):
    subprocess.run(['claude','plugin',*args],check=True,stdout=sys.stderr,timeout=12)

def installed(version):
    state=json.loads((settings.parent/'plugins/installed_plugins.json').read_text())
    entries=state['plugins'][plugin]
    assert len(entries)==1 and entries[0]['version']==version,entries
    path=pathlib.Path(entries[0]['installPath'])
    assert path.resolve().is_relative_to(settings.parent/'plugins/cache')
    config=json.loads(settings.read_text())
    assert config['enabledPlugins'][plugin] and config['env']==initial['env']
    assert config['hooks']==initial['hooks']
    return path

github=(market/'github').exists()
def publish_snapshot(message):
    subprocess.run(['git','-C',str(source),'add','-A'],check=True)
    subprocess.run(['git','-C',str(source),'-c','user.name=Fixture','-c','user.email=test@example.invalid',
                    'commit','-qm',message],check=True)

if github:
    tools=market/'git-bin'
    os.environ.update(PATH=str(tools)+':'+os.environ['PATH'],GIT_EXEC_PATH=str(tools),GIT_CONFIG_NOSYSTEM='1')
    subprocess.run(['git','init','-q','--template=','-b','main',str(source)],check=True)
    publish_snapshot('baseline')
    for prefix in ('https://github.com/','git@github.com:','ssh://git@github.com/'):
        for suffix in ('.git',''):
            subprocess.run(['git','config','--global','--add','url.'+source.as_uri()+'.insteadOf',
                            prefix+'fixture/claude-code-setup'+suffix],check=True)
cli('marketplace','add','fixture/claude-code-setup' if github else str(source))
cli('install',plugin)
baseline=json.loads((original/'.claude-plugin/plugin.json').read_text())['version']
assert baseline in ('0.1.3','0.1.4')
old=installed(baseline)
if github:
    source_info=json.loads((settings.parent/'plugins/known_marketplaces.json').read_text())['claude-code-setup']
    assert source_info['source']['source']=='github','Marketplace source was not GitHub'
    assert source_info['source']['repo']=='fixture/claude-code-setup'
    assert not source_info['source'].get('ref')
before=json.loads(settings.read_text())
assert before['statusLine']==initial['statusLine']
saved=home/'saved'
switch=(market/'switch.py').exists()
if switch:
    import runpy
    transition=runpy.run_path(str(market/'switch.py'))['transition']
    saved=source
    source=market/'plugin'
    original_plugin=plugin
    plugin='dev-setup@workflow-preview'
    wrapper=json.loads((market/'candidate-status.json').read_text())
    transition(home,market,wrapper,cli)
    assert not json.loads(settings.read_text())['enabledPlugins'].get(original_plugin)
else:
    source.rename(saved)
    shutil.copytree(market/'plugin',source)
    assert (source/'.claude-plugin/marketplace.json').is_file()
    if github:
        (saved/'.git').rename(source/'.git')
        publish_snapshot('balanced candidate')
    cli('marketplace','update','claude-code-setup')
    cli('update',plugin)
version=json.loads((source/'.claude-plugin/plugin.json').read_text())['version']
assert version.startswith('0.1.5-preview.')
cache=installed(version)
assert len(list((cache/'agents').glob('*.md')))==7
cached=[cache/'skills/worktree-handoff/SKILL.md']
assert cached[0].is_file() and not cached[0].is_symlink()
for p in source.rglob('*'):
    if p.is_file() and '.git' not in p.parts and p.name!='marketplace.json':
        assert (cache/p.relative_to(source)).read_bytes()==p.read_bytes(),p.name

def check_legacy():
    core=helpers/sys.argv[2]/'audit/core/legacy/scripts'
    for name in ['record-stage.mjs','finalize-audit.mjs']:
        assert (core/name).read_bytes()==(saved/'skills/audit-flow/scripts'/name).read_bytes()
        subprocess.run(['node',core/name,'--help'],check=True,stdout=subprocess.DEVNULL)
    for name in ['audit','audit-flow']:
        assert str(core) in os.path.expandvars((cache/'commands'/(name+'.md')).read_text())
check_legacy()
config=json.loads(settings.read_text())
assert config['statusLine']==(wrapper if switch else initial['statusLine'])
config['statusLine']=json.loads((market/'candidate-status.json').read_text())
settings.write_text(json.dumps(config))
os.environ['CLAUDE_PLUGIN_ROOT']=str(cache)
hooks=json.loads((cache/'hooks/hooks.json').read_text())['hooks']
for name,groups in json.loads((saved/'hooks/hooks.json').read_text())['hooks'].items():
    assert all(group in hooks[name] for group in groups)

def invoke(command,event):
    return subprocess.check_output(['sh','-c',command],input=json.dumps(event),text=True)
def test_sample(used,expected):
    event={'session_id':'fixture','context_window':{'used_percentage':used}}
    assert invoke(config['statusLine']['command'],event)==json.dumps(event)
    commands=[h['command'] for g in hooks['PostToolUse'] for h in g['hooks'] if 'context.mjs' in h['command']]
    assert len(commands)==1
    result=invoke(commands[0],dict(session_id='fixture',hook_event_name='PostToolUse'))
    if expected:
        assert '--claude-transition' in json.loads(result)['hookSpecificOutput']['additionalContext']
    else:
        assert not result
test_sample(29,False)
test_sample(30,True)
test_sample(31,False)
exec((market/'prompt.py').read_text())
cmd=['claude','-p','--strict-mcp-config','--setting-sources','user','--no-session-persistence',
     '--verbose','--input-format','stream-json','--output-format','stream-json']

def rollback():
    global plugin
    if switch:
        transition(home,market,wrapper,cli,rollback=True)
        current=json.loads(settings.read_text())
        assert current['statusLine']==before['statusLine']
        assert not current['enabledPlugins'].get(plugin)
        plugin=original_plugin
        assert installed(baseline)==old
        return
    source.rename(home/'candidate')
    saved.rename(source)
    if github:
        (home/'candidate/.git').rename(source/'.git')
        publish_snapshot('restore original')
    cli('marketplace','update','claude-code-setup')
    cli('update',plugin)
    restored=installed(baseline)
    current=json.loads(settings.read_text())
    assert current['statusLine']==config['statusLine']
    current['statusLine']=initial['statusLine']
    assert current==before
    settings.write_text(json.dumps(current))
    for p in source.rglob('*'):
        if p.is_file() and '.git' not in p.parts and p.name!='marketplace.json':
            assert (restored/p.relative_to(source)).read_bytes()==p.read_bytes(),p.name
