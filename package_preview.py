"""Build reproducible local release archives. No writes to installed CLI homes."""
import gzip
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

from adapters import check_candidate, codex_source, marketplace, projection, upgrade
from bundle import ROOT, build, checked, digest, payload, relative, require, verify


def stage(base, profile):
    shared = base/'agent-workflows'
    shared.mkdir()
    (shared/'.gitignore').write_bytes(b'.local/\n')
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    subprocess.run(['git','init','-q','--template=',shared],env=env,check=True)
    release = build(payload(profile),shared)
    marketplace(release,base/'claude')
    codex = base/'codex'
    codex_source(codex)
    upgrade(release,codex)
    for client in ('claude','codex'):
        check_candidate(release,client,base/client)

    # Only include files explicitly covered by the two locked projections.
    spec = json.loads(checked(codex/'candidate.json'))
    paths = [shared/'.gitignore',codex/'candidate.json']
    paths.extend(codex/relative(row['source']) for row in spec['artifacts'])
    paths.extend(p for p in (base/'claude').rglob('*') if p.is_file())
    paths.extend(p for p in release.rglob('*') if p.is_file() or p.is_symlink())
    files = {str(p.relative_to(base)):p for p in paths}
    require(len(files)==len(paths),'Duplicate archive entry')
    limited = {}
    for name,data in projection(release,'codex').items():
        source = 'codex/payload/'+name
        require(checked(files[source])==data,'Unexpected projection')
        if name.startswith('skills/'):
            target = 'user_home/.agents/'+name
        else:
            require(name.startswith('agents/') and name.endswith('.toml'),'Unexpected target')
            target = 'codex_home/'+name
        limited[target] = source
    plan = dict(schema=1,profile=profile,bundle=release.name,skills_and_agents=limited,
                files={k:digest(checked(p)) for k,p in files.items() if not p.is_symlink()},
                links={k:os.readlink(p) for k,p in files.items() if p.is_symlink()})
    (base/'package.json').write_text(json.dumps(plan,sort_keys=True,indent=2)+'\n')
    files['package.json'] = base/'package.json'
    return files


def archive(files):
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer,mode='wb',mtime=0) as gz:
        with tarfile.open(fileobj=gz,mode='w') as tar:
            for name,p in sorted(files.items()):
                entry = tarfile.TarInfo(relative(name))
                if p.is_symlink():
                    entry.type = tarfile.SYMTYPE
                    entry.linkname = os.readlink(p)
                    tar.addfile(entry)
                else:
                    raw = checked(p)
                    entry.size = len(raw)
                    entry.mode = 0o600
                    tar.addfile(entry,io.BytesIO(raw))
    return buffer.getvalue()


def roundtrip(raw, files, dest):
    # Only restore members that exactly match the freshly staged inventory.
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as tar:
        require(tar.getnames()==sorted(files),'Archive inventory mismatch')
        for member in tar.getmembers():
            path = dest/relative(member.name)
            require(path.resolve()==path,'Unexpected link in destination')
            path.parent.mkdir(parents=True,exist_ok=True)
            source = files[member.name]
            if source.is_symlink():
                require(member.issym() and member.linkname==os.readlink(source),'Link mismatch')
                path.symlink_to(member.linkname)
            else:
                require(member.isreg(),'Expected a file')
                data = tar.extractfile(member).read()
                require(data==checked(source),'Archive content mismatch')
                with path.open('xb') as stream:
                    stream.write(data)
    plan = json.loads(checked(dest/'package.json'))
    release = verify(dest/'agent-workflows/.local/releases'/plan['bundle'])
    for client in ('claude','codex'):
        check_candidate(release,client,dest/client)
    return plan


def package(profile):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        files = stage(root,profile)
        raw = archive(files)
        roundtrip(raw,files,root/'unpacked')
        output = ROOT/'.local/packages'
        require(output.resolve()==output,'Unexpected output link')
        subprocess.run(['git','-C',ROOT,'check-ignore','-q','--','.local/packages/example'],
                       env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')},check=True)
        output.mkdir(mode=0o700,parents=True,exist_ok=True)
        path = output/f'{profile}-{digest(raw)}.tar.gz'
        with tempfile.TemporaryDirectory(dir=output) as staging:
            ready = Path(staging)/'ready'
            ready.write_bytes(raw)
            ready.chmod(0o600)
            try:
                os.link(ready,path)
            except FileExistsError:
                require(checked(path)==raw,'Existing archive differs')
        return path


if __name__=='__main__':
    for profile in ('economy','balanced','thorough'):
        print(package(profile))
