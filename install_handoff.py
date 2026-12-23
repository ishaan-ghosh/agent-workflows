"""Install a personal pause command without changing versioned clients or their settings."""
import argparse
import json
import os
from pathlib import Path
import secrets
import stat
import tomllib

from bundle import ROOT,checked,digest,require,verify

SOURCES=('SKILL.md','scripts/pause.py','agents/openai.yaml')


def commands(home,release,files):
    """Render every command for a shared release. `files` holds the skills/handoff sources."""
    helper=release/'handoff.py'
    template=files['SKILL.md'].decode()
    marker='Use the helper from the installed worktree-handoff skill.'
    require(template.count(marker)==1,'Missing handoff helper instruction')
    path='$HOME/'+str(helper.relative_to(home))
    text=template.replace(marker,f'Use `"{path}"` as HELPER.')
    script=home/'.agents/skills/handoff/scripts/pause.py'
    pause=files['scripts/pause.py'].replace(b'@BUNDLE@',release.name.encode())
    text=text.replace('PAUSE_SCRIPT', '"$HOME/.agents/skills/handoff/scripts/pause.py"')
    header,body=text.split('\n---\n',1)
    description=next(line.removeprefix('description: ') for line in header.splitlines()
                     if line.startswith('description: '))
    gemini=f'description = {json.dumps(description)}\nprompt = {json.dumps(body)}\n'
    require(tomllib.loads(gemini)['prompt']==body,'Invalid Gemini command')
    return {
        script:pause,
        home/'.agents/skills/handoff/SKILL.md':text.encode(),
        home/'.agents/skills/handoff/agents/openai.yaml':files['agents/openai.yaml'],
        home/'.claude/skills/handoff/SKILL.md':(header+'\ndisable-model-invocation: true\n---\n'+body).encode(),
        home/'.gemini/commands/handoff.toml':gemini.encode(),
    }


# Pin directories without requiring permission to list their contents.
DIR=getattr(os,'O_PATH',getattr(os,'O_SEARCH',os.O_RDONLY)) | os.O_DIRECTORY | os.O_NOFOLLOW


def publish(directory,path,data,prior):
    # Pin the destination while moving the old entry and exclusively creating
    # the new one. Never replace a file that appeared after preflight.
    token=secrets.token_hex(16)
    tmp='.handoff-stage-'+token
    fd=os.open(tmp,os.O_CREAT | os.O_EXCL | os.O_WRONLY,0o600,dir_fd=directory)
    try:
        with os.fdopen(fd,'wb') as stream:
            os.fchmod(stream.fileno(),0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if prior is None:
            os.link(tmp,path.name,src_dir_fd=directory,dst_dir_fd=directory)
            return
        folder='.handoff-backup-'+token
        os.mkdir(folder,0o700,dir_fd=directory)
        backup=os.open(folder,DIR,dir_fd=directory)
        try:
            print('Backup',path.parent/folder/'previous',flush=True)
            os.rename(path.name,'previous',src_dir_fd=directory,dst_dir_fd=backup)
            try:
                info=os.stat('previous',dir_fd=backup,follow_symlinks=False)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink==1,
                        f'Unsafe command during upgrade: {path}')
                old=os.open('previous',os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=backup)
                with os.fdopen(old,'rb') as stream:
                    require(stream.read()==prior,f'Command changed during upgrade: {path}')
                os.link(tmp,path.name,src_dir_fd=directory,dst_dir_fd=directory)
            except BaseException:
                os.link('previous',path.name,src_dir_fd=backup,dst_dir_fd=directory,follow_symlinks=False)
                os.unlink('previous',dir_fd=backup)
                raise
        finally:
            os.close(backup)
    finally:
        os.unlink(tmp,dir_fd=directory)


def install(home,path,data,prior):
    directory=os.open(home,DIR)
    try:
        for part in path.parent.relative_to(home).parts:
            try:
                os.mkdir(part,0o700,dir_fd=directory)
            except FileExistsError:
                pass
            child=os.open(part,DIR,dir_fd=directory)
            os.close(directory)
            directory=child
        publish(directory,path,data,prior)
    finally:
        os.close(directory)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['plan','install','upgrade','check'])
    args=parser.parse_args()
    home=Path.home().resolve(strict=True)
    lock=json.loads(checked(ROOT/'catalog/candidates.json'))['balanced']
    release=verify(home/'.local/share/agent-workflows/.local/releases'/lock['bundle'])
    require(checked(release/'handoff.py')==checked(ROOT/'handoff.py'),'Handoff helper differs from checkout')
    skill=ROOT/'skills/handoff'
    targets=commands(home,release,{name:checked(skill/name) for name in SOURCES})
    known=json.loads(checked(ROOT/'catalog/handoff-commands.json'))
    pending=preflight(home,targets,known,args.action in ('plan','upgrade'))
    if args.action=='check':
        require(not pending,'Handoff command installation incomplete')
    elif args.action in ('install','upgrade'):
        for path,data,prior in pending:
            install(home,path,data,prior)
            print('Installed',path)


def preflight(home,targets,known,replace,report=print):
    """List the writes still needed. Raise before any write if a file is not ours."""
    require(home/'.claude/skills/handoff/SKILL.md' not in targets
            or not os.path.lexists(home/'.claude/commands/handoff.md'),
            'Existing Claude /handoff command')
    pending=[]
    for path,data in targets.items():
        require(path.resolve()==path,f'Linked command path: {path}')
        for parent in path.parents:
            if parent==home:
                break
            require(not os.path.lexists(parent) or parent.is_dir(),f'Obstructed path: {parent}')
        if not os.path.lexists(path):
            pending.append((path,data,None))
            report('Missing',path)
            continue
        current=checked(path)
        if current==data:
            report('Verified',path)
            continue
        require(replace and path.lstat().st_nlink==1 and
                digest(current) in known.get(str(path.relative_to(home)),[]),
                f'Existing command differs: {path}')
        pending.append((path,data,current))
        report('Upgrade available',path)
    return pending


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError) as exc:
        raise SystemExit(f'Handoff setup stopped: {exc}')
