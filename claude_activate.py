"""Check by default. Switch the installed user plugin only on explicit request."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from adapters import check_candidate, marketplace, status_line
from bundle import ROOT, verify
from claude_switch import OLD, NEW, read, require, transition, preflight_activation, verify_cache


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('check','activate','rollback'),default='check',nargs='?')
    args=parser.parse_args()
    home=Path.home()
    require(not os.getenv('CLAUDE_CONFIG_DIR'),'Custom Claude home unsupported')
    client=home/'.local/bin/claude'
    shared=home/'.local/share/agent-workflows/.local'
    lock=read(ROOT/'catalog/candidates.json')['balanced']
    release=verify(shared/'releases'/lock['bundle'])
    market=shared/'marketplaces'/lock['claude']
    require(market.resolve()==market,'Unexpected marketplace link')
    settings=home/'.claude/settings.json'
    config=read(settings)
    registry=settings.parent/'plugins'
    old=read(registry/'installed_plugins.json')['plugins'][OLD]
    require(len(old)==1 and old[0]['scope']=='user' and old[0]['version'] in ('0.1.3','0.1.4'),
            'Unexpected original installation')
    require(Path(old[0]['installPath']).is_dir(),'Original plugin unavailable')
    sources=read(registry/'known_marketplaces.json')
    source=sources['claude-code-setup']['source']
    require(source['source']=='github' and source==config['extraKnownMarketplaces']['claude-code-setup']['source'],
            'Original marketplace mismatch')
    for table in (sources,config.get('extraKnownMarketplaces',{})):
        if 'workflow-preview' in table:
            require(table['workflow-preview']['source']==dict(source='directory',path=str(market)),
                    'Preview marketplace name occupied')
    enabled=config['enabledPlugins']
    active=enabled.get(NEW) is True
    require([k for k,v in enabled.items() if k.startswith('dev-setup@') and v]==[NEW if active else OLD],
            'Expected one enabled dev-setup plugin')
    status=config['statusLine']
    if active:
        tail=status['command'].partition(' sample | (\n')[2]
        original={**status,'command':tail[:-2]}
        wrapper=status_line(release,original)
        require(wrapper==status,'Unexpected active status wrapper')
    else:
        wrapper=status_line(release,status)
    installed=registry/'installed_plugins.json'
    if market.exists():
        check_candidate(release,'claude',market)
        if args.action=='check' and not active:
            preflight_activation(installed,market)
    else:
        require(not active,'Active marketplace absent')
        with tempfile.TemporaryDirectory() as tmp:
            staged=Path(tmp)/'market'
            marketplace(release,staged)
            check_candidate(release,'claude',staged)
            if args.action!='rollback':
                preflight_activation(installed,staged)
            if args.action=='activate':
                market.parent.mkdir(mode=0o700,exist_ok=True)
                with tempfile.TemporaryDirectory(dir=market.parent) as out:
                    ready=Path(out)/'ready'
                    shutil.copytree(staged,ready)
                    check_candidate(release,'claude',ready)
                    ready.rename(market)
    if args.action!='check' and active!=(args.action=='activate'):
        require(shutil.which('node'),'Node required')
        require(subprocess.run(['pgrep','-u',str(os.getuid()),'-x','claude'],stdout=-3).returncode==1,
                'Close active Claude processes before switching')
        with tempfile.TemporaryDirectory() as tmp:
            def cli(*options):
                subprocess.run([client,'plugin',*options],cwd=tmp,check=True,timeout=30,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                               env=dict(os.environ,DISABLE_AUTOUPDATER='1',CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1'))
            transition(home,market,wrapper,cli,rollback=args.action=='rollback')
        active=not active
    if active:
        verify_cache(installed,market)
        version=read(market/'plugin/.claude-plugin/plugin.json')['version']
        print('Balanced preview active',version,'with 30% wrapper')
    else:
        print('GitHub plugin active',old[0]['version'],'Balanced preview verified')

if __name__=='__main__':
    main()
