"""Print proposed digests for review, or refresh every lock after an intended edit."""
import argparse
import json
import tempfile
from pathlib import Path

from adapters import candidate_digest, codex_source, marketplace, upgrade
from bundle import CAT, ROOT, build, checked, digest, payload, project
from full_setup import assemble, fingerprint

PROFILES=('economy','balanced','thorough')


def candidate(profile):
    release=build(payload(profile))
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        marketplace(release,base/'claude')
        codex_source(base/'codex')
        upgrade(release,base/'codex')
        return {'bundle':release.name, **{client:candidate_digest(release,client,base/client)
                                        for client in ('claude','codex')}}


def full(profile):
    with tempfile.TemporaryDirectory() as tmp:
        return fingerprint(assemble(Path(tmp).resolve(),profile,locked=False)[0])


def save(path,data):
    text=json.dumps(data,indent=2)+'\n'
    if checked(path).decode()!=text:
        path.write_text(text)
        print('Updated',path.relative_to(ROOT))


def refresh():
    """Later locks depend on earlier ones, so the order matters."""
    path=CAT/'manifest.json'
    manifest=json.loads(checked(path))
    for row in manifest['files']:
        raw,codex=project(row['source'])
        if digest(raw)!=row['sha256'] and (CAT/'overlays'/(row['source']+'.json')).exists():
            print(f"Check the Codex version of {row['source']}. Its overlay replaces fixed line numbers.")
        row.update(sha256=digest(raw),codex_sha256=digest(codex))
    save(path,manifest)
    path=CAT/'roles.json'
    save(path,{name:digest(checked(CAT/'roles'/name)) for name in json.loads(checked(path))})
    path=ROOT/'audit/manifest.json'
    audit=json.loads(checked(path))
    audit['files']={name:digest(checked(ROOT/'audit/core'/name)) for name in audit['files']}
    save(path,audit)
    save(CAT/'candidates.json',{p:candidate(p) for p in PROFILES})
    save(CAT/'full.json',{p:full(p) for p in PROFILES})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write',action='store_true',help='Update the locks in place. Review them with git diff.')
    if parser.parse_args().write:
        refresh()
    else:
        print(json.dumps({p:candidate(p) for p in PROFILES},indent=2))
