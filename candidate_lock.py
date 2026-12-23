"""Print proposed digests for review. Does not replace the current lock."""
import argparse
import json
import tempfile
from pathlib import Path

from adapters import candidate_digest, codex_source, marketplace, upgrade
from bundle import build, payload
from full_setup import assemble, fingerprint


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


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full',action='store_true',help='Print catalog/full.json, after updating candidates.json')
    propose=full if parser.parse_args().full else candidate
    print(json.dumps({p:propose(p) for p in ('economy','balanced','thorough')},indent=2))
