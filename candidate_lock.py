"""Print proposed digests for review. Does not replace the current lock."""
import json
import tempfile
from pathlib import Path

from adapters import candidate_digest, codex_source, marketplace, upgrade
from bundle import build, payload


def candidate(profile):
    release=build(payload(profile))
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp).resolve()
        marketplace(release,base/'claude')
        codex_source(base/'codex')
        upgrade(release,base/'codex')
        return {'bundle':release.name, **{client:candidate_digest(release,client,base/client)
                                        for client in ('claude','codex')}}


if __name__=='__main__':
    print(json.dumps({p:candidate(p) for p in ('economy','balanced','thorough')},indent=2))
