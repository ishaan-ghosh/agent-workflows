"""Install a personal pause command without changing versioned clients or their settings."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import tomllib

from bundle import ROOT,checked,require,verify


def commands(home):
    lock=json.loads(checked(ROOT/'catalog/candidates.json'))['balanced']
    release=verify(home/'.local/share/agent-workflows/.local/releases'/lock['bundle'])
    helper=release/'handoff.py'
    require(checked(helper)==checked(ROOT/'handoff.py'),'Handoff helper differs from checkout')
    skill=ROOT/'skills/handoff'
    template=checked(skill/'SKILL.md').decode()
    marker='Use the helper from the installed worktree-handoff skill.'
    require(template.count(marker)==1,'Missing handoff helper instruction')
    path='$HOME/'+str(helper.relative_to(home))
    text=template.replace(marker,f'Use `"{path}"` as HELPER.')
    script=home/'.agents/skills/handoff/scripts/pause.py'
    pause=checked(skill/'scripts/pause.py').replace(b'@BUNDLE@',release.name.encode())
    text=text.replace('PAUSE_SCRIPT', '"$HOME/.agents/skills/handoff/scripts/pause.py"')
    header,body=text.split('\n---\n',1)
    description=next(line.removeprefix('description: ') for line in header.splitlines()
                     if line.startswith('description: '))
    gemini=f'description = {json.dumps(description)}\nprompt = {json.dumps(body)}\n'
    require(tomllib.loads(gemini)['prompt']==body,'Invalid Gemini command')
    return {
        script:pause,
        home/'.agents/skills/handoff/SKILL.md':text.encode(),
        home/'.agents/skills/handoff/agents/openai.yaml':checked(skill/'agents/openai.yaml'),
        home/'.claude/skills/handoff/SKILL.md':(header+'\ndisable-model-invocation: true\n---\n'+body).encode(),
        home/'.gemini/commands/handoff.toml':gemini.encode(),
    }


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['plan','install','check'])
    args=parser.parse_args()
    home=Path.home().resolve(strict=True)
    targets=commands(home)
    require(not os.path.lexists(home/'.claude/commands/handoff.md'),
            'Existing Claude /handoff command')
    missing=[]
    for path,data in targets.items():
        require(path.resolve()==path,f'Linked command path: {path}')
        for parent in path.parents:
            if parent==home:
                break
            require(not os.path.lexists(parent) or parent.is_dir(),f'Obstructed path: {parent}')
        if os.path.lexists(path):
            require(checked(path)==data,f'Existing command differs: {path}')
            print('Verified',path)
        else:
            missing.append((path,data))
            print('Missing',path)
    if args.action=='check':
        require(not missing,'Handoff command installation incomplete')
    elif args.action=='install':
        for path,data in missing:
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            require(path.parent.resolve(strict=True)==path.parent,f'Linked command path: {path}')
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                staged=Path(tmp)/'command'
                staged.write_bytes(data)
                staged.chmod(0o600)
                os.link(staged,path)
            print('Installed',path)


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError) as exc:
        raise SystemExit(f'Handoff setup stopped: {exc}')
