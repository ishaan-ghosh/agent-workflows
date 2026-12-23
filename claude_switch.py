"""Reversible user-scope switch. Keep the GitHub plugin installed for rollback."""
import json
import os
import re
import stat
import tempfile
from pathlib import Path

OLD='dev-setup@claude-code-setup'
NEW='dev-setup@workflow-preview'


def require(ok,message):
    if not ok:
        raise ValueError(message)


def read(path):
    require(path.resolve(strict=True)==path and path.is_file(),'Unexpected configuration path')
    def unique(items):
        require(len(dict(items))==len(items),'Duplicate JSON keys')
        return dict(items)
    return json.loads(path.read_bytes(),object_pairs_hook=unique)


def replace_status(path,expected,target):
    require(read(path)==expected,'Settings changed during switch')
    data={**expected,'statusLine':target}
    if target is None:
        data.pop("statusLine")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write((json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode())
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        require(read(path)==expected,'Concurrent settings change')
        os.replace(tmp.name,path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def unrelated(settings):
    copy=dict(settings)
    copy.pop('statusLine',None)
    for key,names in [('enabledPlugins',(OLD,NEW)),('extraKnownMarketplaces',('workflow-preview',))]:
        copy[key]={k:v for k,v in settings.get(key,{}).items() if k not in names}
    return copy


def optional(path):
    return read(path) if os.path.lexists(path) else {}


def preview_cache(installed,market):
    version=read(market/'plugin/.claude-plugin/plugin.json')['version']
    require(isinstance(version,str) and re.fullmatch(r'[0-9A-Za-z][0-9A-Za-z.+-]*',version),
            'Invalid preview version')
    cache=installed.parent/'cache/workflow-preview/dev-setup'/version
    require(cache.resolve()==cache,'Unexpected cache')
    return cache


def verify_cache(installed,market):
    entries=read(installed)['plugins'][NEW]
    require(len(entries)==1 and entries[0]['scope']=='user','Unexpected preview scope')
    cache=preview_cache(installed,market)
    require(entries[0]['installPath']==str(cache),'Unexpected cache')
    require(entries[0].get('version')==cache.name,'Preview cache mismatch')
    verify_cache_files(cache,market)


def preflight_cache(installed,market,*,retained=False):
    cache=preview_cache(installed,market)
    # A missing version can hide a non-directory or an inaccessible parent.
    # Claude must be able to create the first missing component.
    path=cache
    while True:
        try:
            info=path.lstat()
            break
        except FileNotFoundError:
            path=path.parent
        except OSError as exc:
            raise ValueError('Unexpected cache path') from exc
    if path==cache:
        verify_cache_files(cache,market,retained=retained)
    else:
        require(stat.S_ISDIR(info.st_mode) and os.access(path,os.W_OK|os.X_OK),
                'Unexpected cache path or permissions')


def preflight_activation(installed,market):
    if NEW in optional(installed).get('plugins',{}):
        verify_cache(installed,market)
    else:
        preflight_cache(installed,market)


def check_marker(cache,*,retained=False):
    try:
        info=(cache/'.orphaned_at').lstat()
    except FileNotFoundError:
        return
    require(retained and stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size==13,
            'Preview cache mismatch')


def plugin_files(root):
    for p in root.iterdir():
        require(not p.is_symlink(),'Unexpected plugin link')
        if p.is_dir():
            yield from plugin_files(p)
        else:
            require(p.is_file(),'Unexpected plugin entry')
            yield p


def verify_cache_files(cache,market,*,retained=False):
    def files(root):
        return {p.relative_to(root):p.read_bytes() for p in plugin_files(root)}
    require(cache.is_dir(),'Preview cache mismatch')
    check_marker(cache,retained=retained)
    actual=files(cache)
    # Claude stamps retired versions with epoch milliseconds and removes the
    # marker on update. The installed cache must still match exactly.
    marker=Path('.orphaned_at')
    if retained and marker in actual:
        stamp=actual.pop(marker)
        require(len(stamp)==13 and stamp.isdigit(),'Preview cache mismatch')
    require(actual==files(market/'plugin'),'Preview cache mismatch')


def transition(home,market,wrapper,cli,rollback=False,previous=OLD,generated=False,resume=False):
    path=home/'.claude/settings.json'
    before=optional(path)
    command=wrapper['command']
    header,sep,tail=command.partition(' sample | (\n')
    require(header.startswith('node "') and sep and tail.endswith('\n)'),'Unexpected wrapper')
    original=None if generated else {**wrapper,'command':tail[:-2]}
    start,end=(NEW,previous) if rollback else (previous,NEW)
    enabled=before.get('enabledPlugins',{})
    if resume:
        require(before.get('statusLine') in (wrapper,original),'Unexpected status line')
        selected=[k for k,v in enabled.items() if v and k.startswith('dev-setup@')]
        require(not selected or selected in ([NEW],[previous]),'Unexpected enabled plugins')
        start=selected[0] if selected else None
    else:
        require(before.get('statusLine')==(wrapper if rollback else original),'Unexpected status line')
        require((not start or enabled.get(start) is True) and not enabled.get(end),'Unexpected enabled plugins')
    registry=home/'.claude/plugins/known_marketplaces.json'
    installed=home/'.claude/plugins/installed_plugins.json'
    if not rollback:
        preflight_activation(installed,market)
        if 'workflow-preview' not in optional(registry):
            cli('marketplace','add',str(market),'--scope','user')
        info=read(registry)['workflow-preview']
        require(info['source']=={'source':'directory','path':str(market)},'Different preview source')
    try:
        if start and start!=end:
            cli('disable',start,'--scope','user')
        if end and start!=end:
            action='enable' if end in optional(installed).get('plugins',{}) else 'install'
            require(not rollback or action=='enable','Original plugin missing')
            if end==NEW and action=='enable':
                verify_cache(installed,market)
            cli(action,end,'--scope','user')
        after=optional(path)
        require(unrelated(after)==unrelated(before),'Unrelated settings changed')
        require(after.get('statusLine')==before.get('statusLine'),'Claude changed the status line while saving settings. Run the same command again')
        active=after.get('enabledPlugins',{})
        require((start==end or not active.get(start)) and (not end or active.get(end) is True),'Unexpected plugin selection')
        if not rollback:
            verify_cache(installed,market)
        target=original if rollback else wrapper
        if after.get('statusLine')!=target:
            replace_status(path,after,target)
    except (Exception,KeyboardInterrupt):
        active=optional(path).get('enabledPlugins',{})
        if start!=end and end and active.get(end):
            cli('disable',end,'--scope','user')
        if start and not active.get(start):
            cli('enable',start,'--scope','user')
        raise
