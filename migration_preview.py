"""Read-only target comparison. Do not read authentication data or emit setting values."""
import json
import os
from pathlib import Path
import tempfile
import tomllib

from bundle import checked, relative, require
from package_preview import stage


def path_kind(path):
    if path.is_symlink():
        return 'link'
    if path.is_file():
        return 'file'
    if path.is_dir():
        return 'directory'
    return 'other' if os.path.lexists(path) else 'absent'


def compare(root,name):
    require(root.is_absolute() and '..' not in root.parts,'Expected absolute client home')
    path = root
    if root.resolve()!=root:
        return 'linked parent'
    if path_kind(root) not in ('absent','directory'):
        return 'blocked parent'
    for part in Path(relative(name)).parts[:-1]:
        path = path/part
        if path_kind(path) not in ('directory','absent'):
            return 'blocked parent'
    return path_kind(root/name)


def limited_targets(plan):
    targets=set()
    for key in plan['skills_and_agents']:
        parts = Path(relative(key)).parts
        if parts[:3]==('user_home','.agents','skills') and len(parts)>=5:
            targets.add(('user_home','/'.join(parts[1:4])))
        else:
            require(len(parts)==3 and parts[:2]==('codex_home','agents') and key.endswith('.toml'),
                    'Unknown limited target')
            targets.add(('codex_home','/'.join(parts[1:])))
    return sorted(targets)


def conflicts(roots,targets):
    result={}
    for root,name in targets:
        status=compare(roots[root],name)
        if status!='absent':
            result[root+'/'+name]=status
    return result


def differences(current,proposed,prefix=''):
    for name,value in proposed.items():
        key=prefix+name
        if name not in current:
            yield key,'new'
        elif type(current[name])!=type(value):
            yield key,'type conflict'
        elif isinstance(value,dict):
            yield from differences(current[name],value,key+'.')
        elif current[name]!=value:
            yield key,'different'


def report(base,home,codex,claude):
    plan=json.loads(checked(base/'package.json'))
    spec=json.loads(checked(base/'codex/candidate.json'))
    roots={'user_home':home,'codex_home':codex,'local_bin':home/'.local/bin'}
    full=[(row['target_root'],row['target']) for row in spec['artifacts']]
    limited=limited_targets(plan)
    result=dict(profile=plan['profile'],managed_state=compare(codex,'.codex-setup/state.json'),
                shared_home=compare(home,'.local/share/agent-workflows'),
                limited_target_count=len(limited),limited_conflicts=conflicts(roots,limited),
                full_existing=conflicts(roots,full),toml_review={})
    for row in spec['artifacts']:
        if row.get('kind')!='toml-merge' or row['target_root']!='codex_home':
            continue
        name=row['target']
        if compare(codex,name)=='file':
            old=tomllib.loads(checked(codex/name).decode())
            new=tomllib.loads(checked(base/'codex'/relative(row['source'])).decode())
            result['toml_review'][name]=dict(differences(old,new))
    def metadata(name):
        if compare(claude,name)=='absent':
            return {}
        return json.loads(checked(claude/name))
    key='dev-setup@claude-code-setup'
    settings=metadata('settings.json')
    plugins=metadata('plugins/installed_plugins.json').get('plugins',{}).get(key,[])
    source=metadata('plugins/known_marketplaces.json').get('claude-code-setup',{}).get('source',{})
    result['claude']=dict(enabled=settings.get('enabledPlugins',{}).get(key) is True,
                          installations=len(plugins),matches_rehearsed_version=len(plugins)==1
                          and plugins[0].get('version')=='0.1.3' and plugins[0].get('scope')=='user',
                          github_marketplace=source.get('source')=='github',
                          existing_status_command=settings.get('statusLine',{}).get('type')=='command',
                          personal_instructions=compare(claude,'CLAUDE.md'))
    return result


if __name__=='__main__':
    home=Path.home()
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        stage(base,'balanced')
        print(json.dumps(report(base,home,Path(os.getenv('CODEX_HOME',home/'.codex')),
                                Path(os.getenv('CLAUDE_CONFIG_DIR',home/'.claude'))),indent=2))
