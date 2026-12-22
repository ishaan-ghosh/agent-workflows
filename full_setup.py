"""Assemble the locked full Codex payload with the modernized installer."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from bundle import ROOT, checked, digest, payload, relative, require
from package_preview import stage
from shared_runtime import materialize, fingerprint, provision

SETUP=ROOT.parent/'codex-setup'
RUNTIME=('bin/bootstrap','bin/codex-setup','scripts/codex-setup.mjs','scripts/browser-smoke.mjs',
         'toolchain/package.json','toolchain/package-lock.json','component-lock.json',
         'lib/atomic.mjs','lib/config.mjs','lib/lifecycle.mjs','lib/release.mjs','lib/safety.mjs',
         'lib/toolchain-installer.mjs')


def pinned_codex(name):
    pin=json.loads(checked(ROOT/'catalog/manifest.json'))['pins']['codex-setup']
    require(re.fullmatch('[0-9a-f]{40}',pin),'Expected a full Codex commit ID')
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_NO_LAZY_FETCH']='1'
    return subprocess.check_output(['git','--no-replace-objects','-C',SETUP,
                                    'cat-file','blob',pin+':'+relative(name)],env=env)


def runtime_files():
    files={key:pinned_codex(key) for key in RUNTIME}
    overlay=json.loads(checked(ROOT/'catalog/runtime-overlay.json'))
    require(set(overlay)=={'bin/bootstrap','component-lock.json','toolchain/package.json',
                           'toolchain/package-lock.json'},'Unexpected runtime overlay inventory')
    for key,row in overlay.items():
        require(digest(files[key])==row['sha256'],'Runtime source drift: '+key)
        lines=files[key].decode().splitlines(keepends=True)
        limit=len(lines)
        for start,end,body in reversed(row['changes']):
            require(0<=start<=end<=limit,'Invalid or overlapping runtime overlay: '+key)
            lines[start:end]=[body]
            limit=start
        files[key]=''.join(lines).encode()
        require(digest(files[key])==row['codex_sha256'],'Runtime overlay drift: '+key)
    return files


def assemble(base,profile='balanced'):
    stage(base,profile)
    repo=base/'codex'
    plan=json.loads(checked(base/'package.json'))
    files=runtime_files()
    files['release.json']=checked(repo/'candidate.json')
    for item in json.loads(files['release.json'])['artifacts']:
        key=relative(item['source'])
        files[key]=checked(repo/key)
        require(digest(files[key])==item['sha256'],'Payload mismatch')
    release=base/'agent-workflows/.local/releases'/plan['bundle']
    require(fingerprint(files)==json.loads(checked(ROOT/'catalog/full.json'))[profile],
            'Full installer differs from the reviewed runtime and payload')
    return files,release


def prepare_shared(home,profile,apply=False):
    expected=json.loads(checked(ROOT/'catalog/candidates.json'))[profile]['bundle']
    return provision(home,payload(profile),expected,apply)


def build_full(profile):
    with tempfile.TemporaryDirectory() as tmp:
        files,release=assemble(Path(tmp).resolve(),profile)
        out=ROOT/'.local/full'
        require(out.resolve()==out,'Refusing linked output directory')
        subprocess.run(['git','-C',ROOT,'check-ignore','-q','--','.local/full/example'],
                       env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')},check=True)
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        dest=out/fingerprint(files)
        if not dest.exists():
            with tempfile.TemporaryDirectory(dir=out) as staging:
                repo=Path(staging)/'setup'
                materialize(files,repo)
                repo.rename(dest)
        require(dest.resolve()==dest,'Unexpected installer symlink')
        actual={str(p.relative_to(dest)):checked(p) for p in dest.rglob('*')
                if p.is_symlink() or not p.is_dir()}
        require(actual==files,'Existing installer drift')
        for name in files:
            require((dest/name).stat().st_mode & 0o777 == (0o755 if name.startswith('bin/') else 0o644),
                    'Installer permissions changed')
        return dict(profile=profile,installer=str(dest),shared_release=release.name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    profiles=('economy','balanced','thorough')
    parser.add_argument('--profile',choices=profiles)
    parser.add_argument('--prepare-shared',action='store_true',
                        help='Create the selected shared helper release in this user home')
    args=parser.parse_args()
    if args.prepare_shared and not args.profile:
        parser.error('--prepare-shared requires a single --profile')
    for name in ([args.profile] if args.profile else profiles):
        result=build_full(name)
        if args.prepare_shared:
            result['prepared']=str(prepare_shared(Path.home(),name,apply=True))
        print(json.dumps(result))
