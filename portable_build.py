"""Build a deterministic, single-file installer from the reviewed local projections."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from adapters import check_candidate
from bundle import ROOT, checked, digest, payload, require
from full_setup import assemble, codex_file
from install_handoff import SOURCES


def package(profile):
    data={'__main__.py':checked(ROOT/'portable.py')}
    for name in ('shared_runtime','bundle','routing','adapters','claude_switch','install_handoff'):
        data[name+'.py']=checked(ROOT/(name+'.py'))
    for name in SOURCES:
        data['handoff/'+name]=checked(ROOT/'skills/handoff'/name)
    data['handoff/known.json']=checked(ROOT/'catalog/handoff-commands.json')
    lock=json.loads(checked(ROOT/'catalog/candidates.json'))[profile]
    with tempfile.TemporaryDirectory() as tmp:
        stage=Path(tmp).resolve()
        codex,release=assemble(stage,profile)
        check_candidate(release,'claude',stage/'claude')
        data.update({'codex/'+k:v for k,v in codex.items()})
        data.update({'shared/'+k:v for k,v in payload(profile).items()})
        for p in (stage/'claude').rglob('*'):
            if p.is_file():
                data[str(p.relative_to(stage))]=checked(p)
    for name in ('repair_launcher.mjs','check_install.mjs'):
        data[name]=checked(ROOT/name)
    data['notices/codex.md']=codex_file('THIRD_PARTY_NOTICES.md')
    require(data['notices/codex.md']==data['shared/catalog/codex-setup-notices.md'],
            'Codex notices differ from the reviewed catalog')
    data['plan.json']=json.dumps(dict(profile=profile,lock=lock,
        full=json.loads(checked(ROOT/'catalog/full.json'))[profile],
        files={k:digest(v) for k,v in data.items()}),sort_keys=True).encode()
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as archive:
        for name,raw in sorted(data.items()):
            archive.writestr(zipfile.ZipInfo(name),raw,compress_type=zipfile.ZIP_DEFLATED)
    raw=buf.getvalue()
    out=ROOT/'.local/installers'
    require(out.resolve()==out,'Unsafe build output')
    subprocess.run(['git','-C',ROOT,'check-ignore','-q','--','.local/installers/example'],check=True)
    out.mkdir(mode=0o700,parents=True,exist_ok=True)
    dest=out/f'agent-workflows-{profile}-{digest(raw)}.pyz'
    with tempfile.TemporaryDirectory(dir=out) as temp:
        path=Path(temp)/'archive'
        path.write_bytes(raw)
        try:
            os.link(path,dest)
        except FileExistsError:
            require(checked(dest)==raw,'Conflicting build output')
    return dest


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile',choices=['balanced','economy','thorough'],default='balanced')
    print(package(parser.parse_args().profile))
