"""Rehearse updating a pinned local marketplace inside a disposable offline container."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from adapters import marketplace, status_line, check_candidate
from bundle import ROOT, build, digest, payload, require, verify
from discovery import probe


# Version 0.1.4 in the archived setup repository. Its adapted copy is in vendor/.
UPSTREAM='416770aa9ad91b38b04d119e40fc21dc4fb9bd1a'

# The new review workflow changes the schemas, prompt and tests. Preserve
# their pinned upstream identities and verify the new bytes via the locked
# release manifest. Legacy executable helpers must still match byte for byte.
UPSTREAM_HASHES={
    'PROFILE-SCHEMA.md':'4b175d83b6b01646140a37fadff057ef47206f90c7b78387ab4d4a3d9e37d9d8',
    'AUDIT-METADATA.md':'39dc06bf85d5ffea29e33766c62110d3b4e463f10f1a55724e9cec13df593c98',
    'test/start-audit.test.mjs':'923c793f35340c3df1373e84aaaca336ddbef63769aa35f6292644baa092ecb2',
    'defaults/prompts/output-format.md':'30ffd2abbd3314b3fe10005750d435ee9e66cbe2fac16b1c5c143b0072a4319a',
    'FINDINGS-SCHEMA.md':'8b5a4d7203abd50c88e7fe8d8315b6ba0d16354a4b629ba7a7555e51e47827c5',
}


def fixture(release, market, upstream=False):
    verify(release)
    marketplace(release,market)
    check_candidate(release,'claude',market)
    pin=UPSTREAM if upstream else json.loads((release/'catalog/manifest.json').read_text())['pins']['claude-code-setup']
    def git(*args):
        return subprocess.check_output(['git','-C',ROOT.parent/'claude-code-setup',*args])
    paths=git('ls-tree','-rz','--name-only',pin,'.claude-plugin','agents','commands',
              'skills','policy','hooks/hooks.json','hooks/scripts','LICENSE','THIRD_PARTY_NOTICES.md')
    for item in paths.split(b'\0'):
        if not item:
            continue
        path=market/'original'/item.decode()
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(git('show',pin+':'+item.decode()))
    expected=dict(UPSTREAM_HASHES)
    if upstream:
        expected['FINDINGS-SCHEMA.md']='e8d75932cf2e46572b7d6f4b954fec95a9b7d2840aada5b9ba85f384cd5914a3'
    projected=json.loads((release/'audit/manifest.json').read_bytes())['files']
    for item in (market/'original/skills/audit-flow').rglob('*'):
        if item.is_file() and item.name!='SKILL.md':
            name=item.relative_to(market/'original/skills/audit-flow').as_posix()
            target=release/'audit/core'/name
            if name in expected:
                require(digest(item.read_bytes())==expected.pop(name) and digest(target.read_bytes())==projected[name],
                        'Audit projection drift: '+name)
                continue
            if name.startswith('scripts/'):
                target=release/'audit/core/legacy'/name
            require(item.read_bytes()==target.read_bytes(),'Original engine differs: '+name)
    require(not expected,'Missing upstream audit files')
    setting=dict(type='command',command='cat',refreshInterval=5)
    (market/'candidate-status.json').write_text(json.dumps(status_line(release,setting)))
    (market/'rehearsal.py').write_bytes((ROOT/'claude_cache.fixture.py').read_bytes())
    (market/'prompt.py').write_bytes((ROOT/'claude_prompt.fixture.py').read_bytes())


def github_fixture(market):
    (market/'github').touch()
    tools=market/'git-bin'
    tools.mkdir()
    for name in ('git','git-upload-pack'):
        script=tools/name
        script.write_text('#!/bin/sh\nexec /git-host/ld-linux-x86-64.so.2 --library-path /git-host --argv0 '+name+' /git-host/git "$@"\n')
        script.chmod(0o755)


def rehearse(profile,github=False,upstream=False,local_switch=False):
    with tempfile.TemporaryDirectory() as tmp:
        release=build(payload(profile))
        market=Path(tmp)/'market'
        fixture(release,market,upstream)
        if local_switch:
            (market/'switch.py').write_bytes((ROOT/'claude_switch.py').read_bytes())
        if github:
            github_fixture(market)
        def stage(phase,engine):
            subprocess.run(['node',ROOT/'audit_upgrade.fixture.mjs',phase,engine],cwd=tmp,
                env={'HOME':tmp,'PATH':os.environ['PATH'],'GIT_CONFIG_NOSYSTEM':'1'},check=True)
        stage('before',market/'original/skills/audit-flow')
        probe(release,'claude',market,upgrade=True)
        stage('after',release/'audit/core/legacy')
        print(profile,'offline GitHub mirror' if github else 'local directory',
              'Claude upgrade, cached hook, legacy helper comparison and rollback passed')
        return json.loads((market/'plugin/.claude-plugin/plugin.json').read_text())['version']


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--github-mirror',action='store_true',help='Use a disposable offline Git mirror on Linux x86-64')
    parser.add_argument("--upstream", action="store_true", help="Start from 0.1.4 instead of 0.1.3")
    parser.add_argument('--local-switch',action='store_true')
    args=parser.parse_args()
    versions={rehearse(p,args.github_mirror,args.upstream,args.local_switch) for p in ('economy','balanced','thorough')}
    require(len(versions)==3,'Claude profile cache collision')
