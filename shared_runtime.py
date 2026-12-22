"""Shared provisioning for local builds and extracted release payloads."""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from bundle import build, checked, describe, digest, relative, require, verify


def materialize(files,repo):
    repo.mkdir()
    for name,data in files.items():
        path=repo/relative(name)
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as f:
            f.write(data)
        path.chmod(0o755 if name.startswith('bin/') else 0o644)


def fingerprint(files):
    return digest(json.dumps({k:digest(v) for k,v in files.items()},sort_keys=True).encode())


def provision(home,files,expected,apply=False):
    """Keep helper releases independent of either client's rollback."""
    target=home/'.local/share/agent-workflows'
    require(target.is_absolute() and target.resolve()==target,'Unexpected linked helper root')
    require(digest(describe(files))==expected,'Unexpected helper build')
    env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    ignore=b'.local/\n'
    marker=b'agent-workflows shared runtime v1\n'
    if os.path.lexists(target):
        require(checked(target/'.local/owner')==marker and checked(target/'.gitignore')==ignore,
                'Unmanaged shared checkout')
        require((target/'.git').is_dir() and not (target/'.git').is_symlink(),'Missing shared Git root')
        require(subprocess.check_output(['git','-C',target,'rev-parse','--show-toplevel'],
                                        env=env,text=True).strip()==str(target),'Unexpected Git root')
    elif apply:
        target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            stage=Path(temp)/'runtime'
            stage.mkdir(mode=0o700)
            subprocess.run(['git','init','-q','--template=',stage],env=env,check=True)
            (stage/'.gitignore').write_bytes(ignore)
            (stage/'.local').mkdir(mode=0o700)
            (stage/'.local/owner').write_bytes(marker)
            require(not os.path.lexists(target),'Shared runtime appeared during initialization')
            stage.rename(target)
    release=target/'.local/releases'/expected
    require(release.resolve()==release,'Linked release directory')
    if os.path.lexists(release):
        return verify(release)
    return build(files,target) if apply else release
