"""Install a shared runtime and either or both client adapters. Run plan first."""
import sys

# The imports below fail on an older Python, so check first. Apple's python3 is 3.9.
if sys.version_info<(3,11):
    sys.exit('This setup needs Python 3.11 or newer, and this is '+'.'.join(map(str,sys.version_info[:3]))+
             '. Nothing was changed.\nOn a Mac, run "brew install python", open a new terminal, check that '
             '"python3 --version" shows the new version, then run the same command again.')

import argparse
from contextlib import contextmanager, nullcontext
import errno
import fcntl
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import zipfile

from adapters import candidate_digest,status_line
from bundle import checked,describe,digest,relative,require,verify
from install_handoff import commands,install as install_command,preflight
from claude_switch import OLD,NEW,read,transition,optional,plugin_files,preview_cache,verify_cache,check_marker,preflight_cache,unrelated
from shared_runtime import fingerprint,materialize,provision


def unpack():
    with zipfile.ZipFile(sys.argv[0]) as z:
        plan=json.loads(z.read('plan.json'))
        names=z.namelist()
        require(len(names)==len(set(names)) and set(names)==set(plan['files'])|{'plan.json'},
                'Installer inventory mismatch')
        files={}
        for name,sha in plan['files'].items():
            relative(name)
            raw=z.read(name)
            require(digest(raw)==sha,'Installer content mismatch')
            files[name]=raw
    def tree(prefix):
        return {k[len(prefix):]:v for k,v in files.items() if k.startswith(prefix)}
    shared=tree('shared/')
    codex=tree('codex/')
    require(digest(describe(shared))==plan['lock']['bundle'],'Shared release mismatch')
    require(fingerprint(codex)==plan['full'],'Codex package mismatch')
    for name in ('repair_launcher.mjs','check_install.mjs'):
        codex[name]=files[name]
    return plan,shared,codex,tree('claude/'),tree('handoff/')


def layout(home,files):
    codex_home=codex_root(home)
    state=codex_home/'.codex-setup/state.json'
    path=home/'.local/bin/codex'
    existing=os.path.lexists(state)
    separate=os.path.lexists(path)
    if existing:
        data=read(state)
        names=[x['target'] for x in data['resources'] if x['targetRoot']=='local_bin']
        require(sum(n in names for n in ('codex','codex-managed'))==1,'Unknown launcher layout')
        separate='codex-managed' in names
    if separate:
        spec=json.loads(files['release.json'])
        rows=[a for a in spec['artifacts'] if a.get('target_root')=='local_bin' and a['target']=='codex']
        require(len(rows)==1 and rows[0]['source']=='payload/bin/codex','Unexpected launcher')
        rows[0]['target']='codex-managed'
        spec['version']+='.sidecar'
        files['release.json']=json.dumps(spec,sort_keys=True,indent=2).encode()+b'\n'
    return existing,'codex-managed' if separate else 'codex'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('plan','install','doctor','rollback','check-launcher','repair-launcher'))
    parser.add_argument('client',choices=('shared','claude','codex','both'))
    parser.add_argument('--migrate-managed-config',action='store_true')
    args=parser.parse_args()
    home=Path.home().resolve()
    require(Path.home().is_absolute(),'Absolute home required')
    action=args.action
    require(not action.endswith('-launcher') or args.client=='codex','Launcher action requires codex only')
    both=args.client=='both'
    use_codex=both or args.client=='codex'
    use_claude=both or args.client=='claude'
    require(not args.migrate_managed_config or use_codex and action=='install','Invalid migration option')
    require(args.client!='shared' or action!='rollback','Shared versions are retained for rollback')
    plan,shared,codex,plugin,handoff=unpack()
    print('Profile',plan['profile'],flush=True)
    lock=plan['lock']
    # A competing "both" operation must stop before provisioning either client.
    with claude_writer(home,action) if use_claude else nullcontext() as writer:
        release=provision(home,shared,lock['bundle'])
        print('Shared runtime',release,flush=True)
        if use_codex:
            installed,launcher=layout(home,codex)
            outdated=installed and codex_state(home)['releaseManifestSha256']!=digest(codex['release.json'])
            print('Codex launcher',launcher,'existing installation, to be updated' if outdated and action in ('plan','install')
                  else 'existing installation' if installed else 'new installation',flush=True)
        if use_claude:
            print('Claude local marketplace',lock['claude'],flush=True)
        problems=[]
        if use_codex and action in ('plan','install'):
            require(not args.migrate_managed_config or not installed,'Config migration is only valid on initial install')
            if outdated or not installed:
                problems=codex_problems(home,codex,args.migrate_managed_config)
        if action=='plan':
            for problem in problems:
                print('Before installing Codex:',problem,flush=True)
            for client,used in (('codex',use_codex),('claude',use_claude)):
                if used:
                    manage_handoff(action,home,release,handoff,client)
            check_python(use_codex or use_claude)
            return
        require(not problems,'Codex needs attention first. Nothing was changed.\n'+'\n'.join(problems))
        if action=='install':
            release=provision(home,shared,lock['bundle'],apply=True)
        elif not action.endswith('-launcher'):
            # An older codex-setup installation can need a launcher repair
            # before anything from this package is installed.
            require(os.path.lexists(release),'The version in this file is not installed for this user')
            verify(release)
        if use_codex:
            run_client('codex',action,
                       action=='rollback' and codex_already_undone(home,installed,outdated,release,handoff,json.loads(codex['release.json'])['version']),
                       lambda:manage_codex(action,home,codex,installed,args.migrate_managed_config,outdated),
                       lambda:manage_handoff(action,home,release,handoff,'codex'))
        if use_claude:
            if action=='install':
                retire_claude(home,release.parents[1],lock['claude'],writer)
            run_client('claude',action,
                       action=='rollback' and claude_already_undone(home,release.parents[1],lock['claude']),
                       lambda:_manage_claude(action,home,release,plugin,lock['claude'],writer),
                       lambda:manage_handoff(action,home,release,handoff,'claude'))
    check_python(action in ('install','doctor') and (use_codex or use_claude))


def check_python(used):
    """The /handoff command runs python3 later, whichever Python runs this file."""
    python=shutil.which('python3')
    try:
        suitable=python and not subprocess.run([python,'-I','-c','import sys; sys.exit(sys.version_info<(3,11))'],
                                               capture_output=True).returncode
    except OSError:
        suitable=False
    if used and not suitable:
        print('/handoff needs python3 to be version 3.11 or newer. The python3 on your PATH is older or missing. '
              'On a Mac, run "brew install python" and open a new terminal.',flush=True)


TITLES={'claude':'Claude Code','codex':'Codex'}


def run_client(client,action,nothing_to_undo,operate,handoff):
    """Operate one client and then its /handoff command, so an interrupted rollback can be repeated."""
    if action=='rollback' and nothing_to_undo:
        print(f'Nothing to roll back for {TITLES[client]}. The version in this file is not installed or was already rolled back.',flush=True)
    else:
        operate()
    if action in ('install','doctor','rollback'):
        handoff()


def codex_root(home):
    path=Path(os.environ.get('CODEX_HOME') or home/'.codex')
    require(path.is_absolute(),'CODEX_HOME must be absolute')
    return path


def codex_state(home):
    return read(codex_root(home)/'.codex-setup/state.json')


@contextmanager
def codex_setup(home,files):
    """Unpack the Codex installer and yield its directory, environment and toolchain root."""
    codex_home=codex_root(home)
    data=Path(os.environ.get('CODEX_SETUP_DATA_HOME') or
              Path(os.environ.get('XDG_DATA_HOME') or home/'.local/share')/'codex-setup')
    require(data.is_absolute() and data.resolve()==data,'Invalid toolchain root')
    env=dict(os.environ,HOME=str(home),CODEX_HOME=str(codex_home),CODEX_SETUP_DATA_HOME=str(data))
    for name in ('CODEX_SETUP_ROOT','CODEX_SETUP_NODE','CODEX_SETUP_TOOLCHAIN_ROOT'):
        env.pop(name,None)
    with tempfile.TemporaryDirectory() as tmp:
        repo=Path(tmp).resolve()/'codex'
        materialize(files,repo)
        yield repo,env,data


def codex_lock_problem(home):
    lock=codex_root(home)/'.codex-setup/lifecycle.lock'
    if os.path.lexists(lock):
        return (f'Another Codex setup is running, or an earlier one was killed. If none is running, remove {lock} '
                'and run the same command again.')


def codex_problems(home,files,migrate):
    """Explain what would stop an install or update before downloading anything."""
    locked=codex_lock_problem(home)
    if locked:
        return [locked]
    with codex_setup(home,files) as (repo,env,data):
        node=data/'toolchains/current/node/bin/node'
        node=node if node.is_file() else shutil.which('node')
        result=node and subprocess.run([node,repo/'check_install.mjs',home,codex_root(home),data,str(migrate).lower()],
                                       cwd=repo,env=env,capture_output=True,text=True)
    # An Intel Node also runs on an Apple Silicon Mac. The setup downloads its own native one.
    translated=result and 'unsupported v1 platform: darwin-x64' in result.stdout and os.uname().machine=='arm64'
    if not result or result.returncode or translated:
        print('Existing Codex files could not be checked in advance. '
              'Put a current Node for this system on PATH to check them before the download.',flush=True)
        return []
    problems=[]
    for row in json.loads(result.stdout):
        path,message,remaining=row.get('path'),row['message'],row.get('remaining')
        if row.get('launcher')=='repairable':
            text=('Your codex command no longer starts the managed version, probably because Codex updated itself. '
                  'Run this file with "repair-launcher codex" to restore it, then run install again.')
        elif row.get('launcher')=='linked':
            text=(f'{path} now links to another Codex. Remove that link and run this file with '
                  '"repair-launcher codex" to restore the managed command, then run install again.')
        elif row.get('settings'):
            text=(f'{path} has managed settings that were changed. Set these back, then run install again: '
                  +', '.join(row['settings']))
        elif row.get('managed') and 'conflicts with' not in message:
            text=f'{path} changed since it was installed. Restore the original, then run install again. ({message})'
        elif message.startswith('unsupported v1 platform'):
            text=('The Codex side supports Apple Silicon Macs and x64 Linux with glibc 2.28 or newer, so not Alpine, '
                  f'ARM Linux or Intel Macs. You can still set up Claude Code with "install claude". ({message})')
        elif message.startswith('unmanaged file blocks install'):
            text=f'{path} already exists. Move it aside, then run install again.'
        elif path and not remaining:
            text=f'{path}: {message}. Change this, or add --migrate-managed-config to install to save and replace your values.'
        elif path:
            text=f'{path}: {remaining}. Change this, then run install again.'
            if remaining!=message:
                text+=' The other differences can be replaced with --migrate-managed-config.'
        else:
            text=message
        problems.append(text)
    return problems


def codex_already_undone(home,installed,outdated,release,files,version):
    """Decide whether a rollback has nothing left to do. Stop if this looks like the wrong file or directory."""
    if not installed:
        require(not os.path.lexists(home/'.local/bin/codex-read-policy'),
                f'Codex is installed for this user, but not in {codex_root(home)}. '
                'Set CODEX_HOME to the directory used at installation')
        return True
    if outdated:
        name=HANDOFF['codex'][0]
        row=handoff_record(release.parents[1]).get(name)
        setup=codex_root(home)/'.codex-setup'
        def led_here(state):
            """Rolling back this version is what made the current one active again."""
            undone=optional(setup/'backups'/state['lastTransaction']/'transaction.json')
            return (undone.get('previousState') or {}).get('lastTransaction')==codex_state(home)['lastTransaction']
        past=[read(path) for path in setup.glob('state.rolled-back-*.json')]
        require(any(state['version']==version and led_here(state) for state in past) and (not row or row['ours'][-1]==digest(commands(home,release,files)[home/name])),
                'A different version of the Codex setup is installed. Use the file that installed it')
        return True
    return False


def claude_already_undone(home,local,sha):
    if optional(local/f'claude-{sha}.json').get('phase')!='inactive':
        return False
    require(not optional(home/'.claude/settings.json').get('enabledPlugins',{}).get(NEW),
            'A different version of the Claude Code setup is active. Use the file that installed it')
    return True


WRITER='.agents/skills/handoff/scripts/pause.py'
HANDOFF={'claude':('.claude/skills/handoff/SKILL.md',),
         'codex':('.agents/skills/handoff/SKILL.md','.agents/skills/handoff/agents/openai.yaml')}


def manage_handoff(action,home,release,files,client):
    """Manage one client's /handoff command. Report problems without failing the client."""
    try:
        message=handoff_step(action,home,release,files,client)
    except (OSError,ValueError) as error:
        message=f'{error}. {TITLES[client]} itself is not affected.'
    print(f'/handoff for {TITLES[client]}: {message}',flush=True)


def handoff_step(action,home,release,files,client):
    everything=commands(home,release,files)
    targets={home/name:everything[home/name] for name in (WRITER,*HANDOFF[client])}
    local=release.parents[1]
    state=local/'handoff.json'
    if action=='doctor':
        record=handoff_record(local)
        if not any(name in record for name in HANDOFF[client]):
            return 'not installed by this setup'
        # The shared writer can come from another client's newer or older release.
        broken=[str(path) for path,data in targets.items() if not path.is_file() or digest(path.read_bytes())
                not in (digest(data),*record.get(path.relative_to(home).as_posix(),{}).get('ours',()))]
        if broken:
            return f'damaged or missing: {", ".join(broken)}. Move any changed file aside and run install again.'
        return 'ready'
    with handoff_lock(local) if action!='plan' else nullcontext():
        # Each row lists the digests this installer wrote and the digest of the
        # recognized copy it replaced, if there was one.
        record=handoff_record(local)
        if action=='rollback':
            kept=[undo_command(home,name,record,state) for name in HANDOFF[client]]
            # Keep the shared writer while another client's installed command needs
            # it. Afterwards restore the copy it replaced, or remove it if unused.
            shared=any(name in record for names in HANDOFF.values() for name in names)
            if WRITER in record and not shared and (record[WRITER]['replaced'] or not any(
                    path!=home/WRITER and os.path.lexists(path) and WRITER.encode() in path.read_bytes()
                    for path in everything)):
                kept.append(undo_command(home,WRITER,record,state))
            kept=[path for path in kept if path]
            return f'kept {", ".join(kept)}, changed since installation' if kept else 'rolled back'
        known=json.loads(files['known.json'])
        for name,row in record.items():
            known[name]=[*known.get(name,[]),*row['ours']]
        try:
            pending=preflight(home,targets,known,True,report=lambda *_:None)
        except ValueError as error:
            return (f'not installed. {error}. This setup never replaces your own files. '
                    'Move it aside and run install again to use the supplied command.')
        if action=='plan':
            return 'will be installed' if pending else 'already installed'
        for path,data,prior in pending:
            name=path.relative_to(home).as_posix()
            row=record.setdefault(name,dict(ours=[],replaced=None))
            if prior is not None and digest(prior) not in row['ours']:
                row['replaced']=digest(prior)
            row['ours'].append(digest(data))
            # Save intent first. Rollback compares digests, so a crash on either side is safe.
            save_state(state,record)
            install_command(home,path,data,prior)
        return 'ready'


def handoff_record(local):
    path=local/'handoff.json'
    try:
        data=optional(path)
        valid=all(isinstance(row['ours'],list) and row['ours'] and (row['replaced'] is None or isinstance(row['replaced'],str))
                  for row in data.values())
    except (AttributeError,KeyError,TypeError,ValueError):
        valid=False
    require(valid,f'{path} is damaged. Move it aside')
    return data


@contextmanager
def handoff_lock(local):
    fd=os.open(local,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save_state(path,data):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged=Path(tmp)/'state'
        staged.write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')
        os.replace(staged,path)


def undo_command(home,name,record,state):
    """Remove our file and put back the copy it replaced. Return the path if the user changed it."""
    row=record.get(name)
    if not row:
        return None
    path=home/name
    require(path.resolve()==path,f'Linked command path: {path}')
    kept=os.path.lexists(path)
    if path.is_file() and digest(path.read_bytes()) in row['ours']:
        path.unlink()
        kept=False
    for backup in path.parent.glob('.handoff-backup-*/previous'):
        sha=digest(checked(backup))
        if sha==row['replaced'] and not os.path.lexists(path):
            os.link(backup,path)
        elif sha not in row['ours'] and not (os.path.lexists(path) and os.path.samefile(backup,path)):
            continue
        backup.unlink()
        backup.parent.rmdir()
    restored=os.path.lexists(path) and digest(path.read_bytes())==row['replaced']
    del record[name]
    save_state(state,record)
    for parent in path.parents:
        # Remove directories up to the skill itself, and only when empty.
        if not parent.is_dir() or any(parent.iterdir()):
            break
        parent.rmdir()
        if parent.name=='handoff':
            break
    return str(path) if kept and not restored else None


SILENT_STATUS=dict(type='command',command='cat >/dev/null',refreshInterval=5)


def checksum(data):
    return digest(json.dumps(data,sort_keys=True).encode())


def check_record(record,sha):
    require(isinstance(record,dict) and record.get('previous') in (OLD,None)
            and type(record.get('generated')) is bool and type(record.get('owned')) is bool
            and re.fullmatch('[a-f0-9]{64}',str(record.get('release')))
            and ('switchFrom' not in record or (
                isinstance(record['switchFrom'],str) and re.fullmatch('[a-f0-9]{64}',record['switchFrom'])
                and record['switchFrom']!=sha and record['owned']))
            and record.get('phase') in ('active','inactive','installing','rolling-back')
            and record.get('recordHash')==checksum([sha,{k:v for k,v in record.items() if k!='recordHash'}]),
            'Invalid Claude rollback record')


def save_record(state,sha,expected,record,phase):
    updated={**record,'phase':phase}
    updated.pop('recordHash',None)
    updated['recordHash']=checksum([sha,updated])
    with tempfile.TemporaryDirectory(dir=state.parent) as tmp:
        staged=Path(tmp)/'state'
        with staged.open('x') as f:
            json.dump(updated,f)
            f.flush()
            os.fsync(f.fileno())
        require(optional(state)==expected,'Claude installation history changed')
        os.replace(staged,state)
    return updated


def preview_source(market,settings,installed,history,can_replace,cancelling):
    """Only repoint an installer-created, disabled user registration after rollback."""
    registry=optional(installed.parent/'known_marketplaces.json')
    declared=settings.get('extraKnownMarketplaces',{})
    name='workflow-preview'
    plugins=optional(installed).get('plugins',{})
    if name not in registry and name not in declared:
        require('switchFrom' not in history,'Missing previous marketplace')
        require(NEW not in plugins,'Missing preview registration')
        return True,None
    info=registry.get(name,{})
    source=info.get('source')
    declaration=declared.get(name,{}).get('source')
    if source!=declaration:
        # Claude persists its registry and user settings independently. A
        # pending install may reconcile only its recorded pair of endpoints.
        require(history.get('owned') and history.get('phase') in ('installing','rolling-back')
                and not settings.get('enabledPlugins',{}).get(NEW)
                and not any(k!=NEW and k.endswith('@'+name) for k in (*plugins,*settings.get('enabledPlugins',{}))),
                'Unexpected preview registration')
        incoming=dict(source='directory',path=str(market))
        if 'switchFrom' in history:
            outgoing=dict(source='directory',path=str(market.parent/history['switchFrom']))
            require((source,declaration) in ((incoming,outgoing),(outgoing,incoming)),
                    'Unexpected preview registration')
        else:
            require(history.get('registering') and NEW not in plugins
                    and ((name not in registry and declaration==incoming)
                         or (name not in declared and source==incoming)),
                    'Unexpected preview registration')
            source=incoming
    require(isinstance(source,dict) and source.get('source')=='directory'
            and isinstance(source.get('path'),str),'Unexpected preview registration')
    current=Path(source.get('path',''))
    require(current.parent==market.parent and re.fullmatch('[a-f0-9]{64}',current.name)
            and source==dict(source='directory',path=str(current))
            and info.get('installLocation',str(current))==str(current),'Preview name occupied by another release')
    old=history.get('switchFrom')
    if current==market and not old:
        return history.get('owned',False),None
    require(can_replace and (not old or current.name in (old,market.name))
            and not any(k!=NEW and k.endswith('@'+name) for k in (*plugins,*settings.get('enabledPlugins',{}))),
            'Preview name occupied by another release')
    if settings.get('enabledPlugins',{}).get(NEW):
        require(old and current==market,'Unexpected active preview')
    entries=plugins.get(NEW,[])
    prior=market.parent/(old or current.name)
    local=market.parents[1]
    previous=read(local/('claude-'+prior.name+'.json'))
    check_record(previous,prior.name)
    require(previous['phase']=='inactive' and previous['owned'] and prior.resolve()==prior
            and candidate_digest(local/'releases'/previous['release'],'claude',prior)==prior.name,
            'Previous preview is unmanaged, active or changed')
    if NEW not in plugins and previous.get('registeredOnly') is True:
        return True,prior
    require(len(entries)==1 and entries[0].get('scope')=='user','Unexpected preview scope')
    # The CLI commits registration and cache separately. Either one may
    # already be restored after a second interruption during cancellation.
    if old and entries[0]['version']==read(market/'plugin/.claude-plugin/plugin.json')['version']:
        if cancelling and not settings.get('enabledPlugins',{}).get(NEW):
            # Only leaving a disabled, interrupted update can tolerate changed
            # bytes. Never activate it or redirect a foreign cache entry.
            cache=preview_cache(installed,market)
            require(entries[0]['installPath']==str(cache) and cache.is_dir(),'Unexpected cache')
            # The native update writes a retirement marker here.
            check_marker(cache)
            list(plugin_files(cache))
        else:
            verify_cache(installed,market)
    else:
        verify_cache(installed,prior)
    return True,prior


def sync_preview(root,settings,installed,destination,cli):
    registry=root/'plugins/known_marketplaces.json'
    source=dict(source='directory',path=str(destination))
    if (optional(registry).get('workflow-preview',{}).get('source')!=source
            or settings.get('extraKnownMarketplaces',{}).get('workflow-preview',{}).get('source')!=source):
        cli('marketplace','add',str(destination),'--scope','user')
    require(read(registry)['workflow-preview']['source']==source,'Different preview source')
    version=read(destination/'plugin/.claude-plugin/plugin.json')['version']
    entries=optional(installed).get('plugins',{})
    if NEW in entries:
        if entries[NEW][0]['version']!=version:
            cli('update',NEW,'--scope','user')
        verify_cache(installed,destination)
    after=read(root/'settings.json')
    require(after['extraKnownMarketplaces']['workflow-preview']['source']==source
            and unrelated(after)==unrelated(settings)
            and after.get('statusLine')==settings.get('statusLine')
            and after.get('enabledPlugins',{})==settings.get('enabledPlugins',{}),
            'Claude changed its settings while switching versions. Run the same command again')


@contextmanager
def claude_writer(home,action):
    if action not in ('install','rollback'):
        yield None
        return
    # The home directory is shared across profiles and exists even on first
    # install. Closing the descriptor releases the lock without stale files.
    fd=os.open(home,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another Claude setup is running in this home. Please retry when it finishes.') from None
        yield fd
    finally:
        os.close(fd)


def manage_claude(action,home,release,plugin,sha):
    with claude_writer(home,action) as writer:
        _manage_claude(action,home,release,plugin,sha,writer)


def _manage_claude(action,home,release,plugin,sha,writer):
    require(not os.getenv('CLAUDE_CONFIG_DIR'),'Custom Claude configuration root unsupported')
    client=shutil.which('claude')
    require(client and shutil.which('node'),'Claude CLI and Node required')
    root=home/'.claude'
    require((root/'plugins').resolve()==root/'plugins','Linked Claude configuration root')
    settings=optional(root/'settings.json')
    enabled=settings.get('enabledPlugins',{})
    active=[k for k,v in enabled.items() if v and k.startswith('dev-setup@')]
    require(active in ([],[OLD],[NEW]),'Unexpected dev-setup plugin selection')
    local=release.parents[1]
    market=local/'marketplaces'/sha
    require(market.resolve()==market,'Linked marketplace')
    state=local/('claude-'+sha+'.json')
    installed=root/'plugins/installed_plugins.json'
    history=optional(state)
    if os.path.lexists(state):
        check_record(history,sha)
        require(history['release']==release.name,'Claude release mismatch')
    phase=history.get('phase')
    switching='switchFrom' in history and phase in ('installing','rolling-back')
    can_switch=(action=='install' and phase in (None,'inactive')) or (
        switching and action in ('install','rollback'))
    owned,prior=preview_source(market,settings,installed,history,can_switch and (switching or active!=[NEW]),
                               switching and action=='rollback')
    if not market.exists():
        require(action=='install' and active!=[NEW],'Marketplace missing')
        market.parent.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=market.parent) as tmp:
            stage=Path(tmp)/'ready'
            materialize(plugin,stage)
            require(candidate_digest(release,'claude',stage)==sha,'Marketplace mismatch')
            stage.rename(market)
    require(candidate_digest(release,'claude',market)==sha,'Marketplace drift')
    # Claude can populate a version directory before recording the install.
    # Check that directory before registration or disabling the previous plugin.
    indexed=NEW in optional(installed).get('plugins',{})
    if prior or (action=='install' and not indexed):
        destination=prior if action=='rollback' else market
        preflight_cache(installed,destination,retained=indexed)
    status=settings.get('statusLine')
    require('statusLine' not in settings or isinstance(status,dict),'Unsupported status line')
    resume=phase in ('installing','rolling-back')
    if active==[NEW] or (not prior and indexed):
        verify_cache(installed,market)
    if resume or active==[NEW]:
        require(phase in ('active','installing','rolling-back'),'Missing active Claude rollback record')
        record=dict(history)
        if not prior:
            record.pop('switchFrom',None)
        edited='context.mjs" sample' in str((status or {}).get('command'))
        if (action=='rollback' or resume) and not edited:
            # The wrapper is not in place, or the user has since replaced or removed
            # the whole status line. Continue from what is there now.
            record['generated']=status is None
            record['wrapperHash']=checksum(status_line(release,status if status is not None else SILENT_STATUS))
            resume=True
        if checksum(status)==record['wrapperHash']:
            require(isinstance(status,dict) and isinstance(status.get('command'),str),'Expected status wrapper')
            tail=status['command'].partition(' sample | (\n')[2]
            wrapper=status_line(release,{**status,'command':tail[:-2]})
            require(wrapper==status,'Status wrapper mismatch')
        else:
            require(resume and not edited and record['generated']==(status is None),
                    'The installed status line was edited. Undo that edit, or replace the whole status line with your own'
                    if edited else 'The status line was replaced after installation. Roll back to keep yours, then install again')
            wrapper=status_line(release,status if status is not None else SILENT_STATUS)
            require(checksum(wrapper)==record['wrapperHash'],'Status line changed during installation')
        require(not record['generated'] or wrapper==status_line(release,SILENT_STATUS),
                'Unexpected generated status line')
        if resume:
            require(action!='doctor','Incomplete Claude switch. Retry install or rollback.')
        elif action!='rollback':
            print('Claude plugin and status wrapper verified')
            return
    else:
        require(action=='install' and phase in (None,'inactive'),'Packaged Claude plugin inactive')
        record=dict(previous=OLD if active else None,generated=status is None,release=release.name,owned=owned)
        if prior:
            record['switchFrom']=prior.name
        elif 'workflow-preview' not in optional(root/'plugins/known_marketplaces.json'):
            record['registering']=True
        wrapper=status_line(release,status if status is not None else SILENT_STATUS)
        record['wrapperHash']=checksum(wrapper)
    if record['previous']==OLD:
        entries=read(installed)['plugins'][OLD]
        require(len(entries)==1 and entries[0]['scope']=='user' and entries[0]['version'] in ('0.1.3','0.1.4'),
                'Unexpected previous plugin')
    pending=save_record(state,sha,history,record,'rolling-back' if action=='rollback' else 'installing')
    with tempfile.TemporaryDirectory() as tmp:
        def cli(*args):
            # If this installer is killed, the native command may still be
            # writing. Its inherited descriptor keeps the same lock alive.
            subprocess.run([client,'plugin',*args],cwd=tmp,timeout=45,check=True,stdout=-3,stderr=-3,
                           pass_fds=(writer,),
                           env=dict(os.environ,DISABLE_AUTOUPDATER='1',CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1'))
        partial=record.get('registering') and (
            ('workflow-preview' in optional(root/'plugins/known_marketplaces.json')) !=
            ('workflow-preview' in settings.get('extraKnownMarketplaces',{})))
        if partial or (prior and action=='install'):
            sync_preview(root,settings,installed,market,cli)
        transition(home,market,wrapper,cli,rollback=action=='rollback',
                   previous=record['previous'],generated=record['generated'],resume=resume)
        # Only restore the former cache after deactivating the incoming plugin.
        # Keep switchFrom durable until both the CLI and status line are settled.
        if prior and action=='rollback':
            sync_preview(root,optional(root/'settings.json'),installed,prior,cli)
    record.pop('switchFrom',None)
    record.pop('registering',None)
    # A pending registration is intent only. A cancelled operation can leave
    # no registration at all, or can restore the previous profile instead.
    expected=dict(source='directory',path=str(market))
    registry=optional(root/'plugins/known_marketplaces.json')
    declared=optional(root/'settings.json').get('extraKnownMarketplaces',{})
    record['owned']=(record['owned']
                     and registry.get('workflow-preview',{}).get('source')==expected
                     and declared.get('workflow-preview',{}).get('source')==expected)
    record['registeredOnly']=(record['owned'] and action=='rollback'
                              and NEW not in optional(installed).get('plugins',{}))
    save_record(state,sha,pending,record,'inactive' if action=='rollback' else 'active')
    print('Claude',action,'complete')


def retire_claude(home,local,sha,writer):
    """Undo an older release of this setup so the new one can take its place."""
    enabled=optional(home/'.claude/settings.json').get('enabledPlugins',{}).get(NEW)
    source=optional(home/'.claude/plugins/known_marketplaces.json').get('workflow-preview',{}).get('source',{})
    active=Path(source.get('path','')).name
    record=optional(local/f'claude-{active}.json') if re.fullmatch('[a-f0-9]{64}',active) else {}
    # An interrupted switch may have disabled the plugin already. Finish undoing it.
    if active!=sha and (record.get('phase')=='active' and enabled or record.get('phase') in ('installing','rolling-back')):
        check_record(record,active)
        _manage_claude('rollback',home,local/'releases'/record['release'],{},active,writer)
    # This version's own switch may have stopped before another version was installed.
    # That record no longer describes what is registered, so start again.
    state=local/f'claude-{sha}.json'
    mine=optional(state)
    if active not in ('',sha,mine.get('switchFrom')) and mine.get('phase') in ('installing','rolling-back'):
        check_record(mine,sha)
        save_record(state,sha,mine,{k:v for k,v in mine.items() if k not in ('switchFrom','registering')},'inactive')


def finish(args,**options):
    """Run a step that must not stop halfway. Ctrl-C and closing the terminal do not reach it."""
    previous=signal.signal(signal.SIGINT,signal.SIG_IGN)
    try:
        subprocess.run(args,check=True,start_new_session=True,**options)
    finally:
        signal.signal(signal.SIGINT,previous)


def manage_codex(action,home,files,installed,migrate,outdated=False):
    require(not migrate or not installed,'Config migration is only valid on initial install')
    require(installed or action=='install','No managed installation')
    require(not outdated or action!='doctor','Use the matching installer for the installed Codex release, '
            'or run install to update it')
    with codex_setup(home,files) as (repo,env,data):
        def run(*args):
            subprocess.run(args,cwd=repo,env=env,check=True)
        def rehearse(*args):
            subprocess.run([*args,'--dry-run'],cwd=repo,env=env,check=True,stdout=subprocess.DEVNULL)
        def change(*args):
            finish(args,cwd=repo,env=env)
        setup=repo/'bin/codex-setup'
        current=data/'toolchains/current'
        if action.endswith('-launcher'):
            locked=codex_lock_problem(home)
            require(not locked,locked)
            run(current/'node/bin/node',repo/'repair_launcher.mjs',action,home,codex_root(home),data)
            return
        if action=='install' and (outdated or not installed):
            # A toolchain is named after the lock files it was built from.
            name=f'-c{digest(files["component-lock.json"])[:12]}-p{digest(files["toolchain/package-lock.json"])[:12]}'
            if not os.path.lexists(current) or not os.readlink(current).endswith(name):
                run(repo/'bin/bootstrap')
        if action=='install' and outdated:
            # An update that fails after taking its lock puts the previous toolchain back. A dry run would not.
            change(setup,'update')
        elif action=='install' and not installed:
            flags=['--migrate-managed-config'] if migrate else []
            rehearse(setup,'install',*flags)
            change(setup,'install',*flags)
        if action=='rollback':
            locked=codex_lock_problem(home)
            require(not locked,locked)
            rehearse(setup,'rollback')
            change(setup,'rollback')
        else:
            run(setup,'doctor')


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,subprocess.SubprocessError,zipfile.BadZipFile) as error:
        if isinstance(error,OSError) and error.errno==errno.ENOEXEC:
            error=f'{error.filename} is not a working program. Run it in a terminal to see why, then try again'
        sys.exit(f'Setup stopped: {error}')
