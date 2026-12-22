"""Record or verify a local, tool-independent Git handoff without editing its note."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


HOME = Path(__file__).resolve().parent
# Versioned builds share the checkout's ignored index across upgrades and rollback.
if (HOME.parent.name == 'releases' and HOME.parent.parent.name == '.local'
        and re.fullmatch('[0-9a-f]{64}', HOME.name) and (HOME / 'bundle.json').is_file()):
    HOME = HOME.parents[2]
INDEX = HOME / '.local' / 'handoff-index'


def git(root, *args, allowed=(0,)):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    cmd = ['git', '--no-optional-locks', '-c', 'core.fsmonitor=false',
           '-c', 'core.untrackedCache=false', '-C', root, *args]
    child = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if child.returncode not in allowed:
        raise ValueError(f'Git {args[0]} failed. Check the worktree and repository permissions.')
    return child.stdout


def line(root, *args, **kwargs):
    return os.fsdecode(git(root, *args, **kwargs).removesuffix(b'\n'))


def worktree(cwd):
    return Path(line(cwd, 'rev-parse', '--show-toplevel')).resolve(strict=True)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(root):
    branch = line(root, 'symbolic-ref', '-q', 'HEAD', allowed=(0, 1))
    head = line(root, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}', allowed=(0, 1))
    if not head:
        if not branch:
            raise ValueError('Unresolvable HEAD')
        git(root, 'show-ref', '--verify', '--quiet', branch, allowed=(1,))
    return dict(root=str(root), gitdir=line(root, 'rev-parse', '--absolute-git-dir'),
                branch=branch or '(detached)', head=head or '(unborn)')


def regular_digest(root, name):
    rel = Path(name)
    if rel.is_absolute() or '..' in rel.parts or '.git' in rel.parts or str(rel) != name:
        raise ValueError('Use canonical repository-relative paths')
    path = root / rel
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Expected a regular file without symlinks')
    with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def snapshot(root):
    before = identity(root)
    # Stage entries include blob IDs, modes and conflict stages. The worktree
    # diff is hashed in memory and never written to the handoff index.
    index = git(root, 'ls-files', '--stage', '-z')
    status = git(root, 'status', '--porcelain=v1', '-z', '--no-renames',
                 '--untracked-files=all', '--ignore-submodules=none').split(b'\0')
    changes = []
    submodules = {e.split(b'\t', 1)[1] for e in index.split(b'\0') if e.startswith(b'160000 ')}
    for item in filter(None, status):
        path = item[3:]
        if path in submodules:
            raise ValueError('Changed submodule needs its own handoff')
        entry = [item[:2].decode('ascii'), os.fsdecode(path)]
        if item.startswith(b'?? '):
            # Do not open arbitrary untracked files, which can include credentials.
            s = (root / os.fsdecode(path)).lstat()
            entry.append([s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_ino])
        changes.append(entry)
    diff = git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-color',
               '--no-renames', '--binary', '--ignore-submodules=none', '--')
    if before != identity(root):
        raise ValueError('Git identity changed during inspection')
    return dict(**before, index=sha(index), unstaged=sha(diff), changes=changes)


def capture(root, note, evidence):
    root = worktree(root)
    path = root / note
    if not git(root, 'check-ignore', '--', note, allowed=(0, 1)) or path.stat().st_size == 0:
        raise ValueError('Use a nonempty ignored handoff note')
    if (root / '.agent/handoffs/TEMPLATE.md').is_file():
        if note != '.agent/local/handoffs/current.md':
            raise ValueError('Use .agent/local/handoffs/current.md')
    elif (root / '.pi/handoffs/TEMPLATE.md').is_file():
        if Path(note).parent != Path('.pi/local/handoffs') or not note.endswith('.md'):
            raise ValueError('Use a named .pi/local/handoffs/*.md file')
    digest = regular_digest(root, note)
    files = {name: regular_digest(root, name) for name in sorted(set(evidence))}
    state = snapshot(root)
    if digest != regular_digest(root, note):
        raise ValueError('Note changed during inspection')
    return dict(version=1, note=note, digest=digest, evidence=files, state=state)


def publish(path, raw, conflict):
    # Keep interrupted writes out of immutable, content-addressed names.
    # A racing publisher may win, but only identical content is reusable.
    if not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.handoff-') as staged:
            staged.write(raw)
            staged.flush()
            os.fsync(staged.fileno())
            try:
                os.link(staged.name, path)
            except FileExistsError:
                pass
    if regular_digest(path.parent, path.name) != sha(raw):
        raise ValueError(conflict)


def store(record, directory=INDEX):
    if directory == INDEX:
        if not git(HOME, 'check-ignore', '--', '.local/handoff-index/example.json', allowed=(0, 1)):
            raise ValueError('Local index must be ignored')
    if directory.resolve() != directory:
        raise ValueError('Refusing symlinked handoff index')
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    raw = json.dumps(record, sort_keys=True, indent=2).encode() + b'\n'
    key = sha(raw)
    publish(directory / (key + '.json'), raw, 'Existing handoff record changed')
    return key


def load(key, directory=INDEX):
    if not re.fullmatch('[0-9a-f]{64}', key):
        raise ValueError('Supply the full handoff ID')
    if directory.resolve() != directory:
        raise ValueError('Refusing symlinked handoff index')
    name = key + '.json'
    if regular_digest(directory, name) != key:
        raise ValueError('Handoff record changed')
    raw = (directory / name).read_bytes()
    if sha(raw) != key:
        raise ValueError('Handoff record changed during read')
    record = json.loads(raw)
    if record['version'] != 1:
        raise ValueError('Unsupported handoff version')
    return record


def verify(cwd, record):
    root = worktree(cwd)
    # Never follow paths from a different worktree.
    mismatches = [k for k, v in identity(root).items() if v != record['state'][k]]
    if mismatches:
        return mismatches
    current = capture(root, record['note'], record['evidence'])
    return ([k for k in ('digest','evidence') if record[k] != current[k]] +
            [k for k in record['state'] if record['state'][k] != current['state'][k]])


def transition_prompt(record, key, agents, directory=INDEX):
    """Write an immutable Claude transition prompt alongside the private record."""
    if load(key, directory) != record:
        raise ValueError('Prompt record mismatch')
    if agents is None:
        status = 'Unknown. Check the previous session before assigning overlapping work.'
    elif not agents:
        status = 'None reported at capture.'
    else:
        if any(not re.fullmatch(r'[a-zA-Z0-9_./:@-]{1,128}', name) for name in agents):
            raise ValueError('Use agent IDs only. Put scope and ownership in the handoff.')
        status = ', '.join(sorted(set(agents)))
    raw = f"""Resume in {json.dumps(record['state']['root'])} with the worktree-handoff skill.
Run resume for ID {key} and check for a match before relying on the note.
Read the verified note and current project instructions. On drift, reconcile with the owner before editing.

Running agents at capture
{status}

Check for later returns and the latest handoff. Preserve active agents and their work.
Confirm ownership before dispatch. A fresh session may lack access to the previous session's agents.
Parallelize independent work as much as possible within current permissions.
Give writers disjoint scopes, integrate centrally and keep independent review, tests and security checks.
Prioritize high-impact issues. Defer minor fixes unless essential to functionality or security.
Recheck approvals. This prompt grants no new authority.
""".encode()
    path = directory / ('next-' + sha(raw) + '.md')
    publish(path, raw, 'Prompt changed')
    return str(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-C', type=Path, default=Path.cwd(), help='worktree or nested directory')
    cmd = parser.add_subparsers(required=True, dest='action')
    save = cmd.add_parser('capture', help='register an existing ignored note')
    save.add_argument('note')
    save.add_argument('--claude-transition', action='store_true')
    agents = save.add_mutually_exclusive_group()
    agents.add_argument('--running-agent', action='append', metavar='ID')
    agents.add_argument('--no-running-agents', action='store_true')
    save.add_argument('--evidence', action='append', default=[], help='specific sanitized local evidence file')
    for action in ('locate', 'resume'):
        cmd.add_parser(action).add_argument('id')
    args = parser.parse_args()
    if args.action == 'capture':
        if (args.running_agent or args.no_running_agents) and not args.claude_transition:
            parser.error('Agent status requires --claude-transition')
        record = capture(args.C, args.note, args.evidence)
        key = store(record)
    else:
        key = args.id
        record = load(key)
    result = dict(id=key, action=args.action, note=record['note'],
                  root=record['state']['root'], branch=record['state']['branch'],
                  head=record['state']['head'], changes=len(record['state']['changes']),
                  evidence=list(record['evidence']), authorization_granted=False)
    if args.action != 'locate':
        result['mismatches'] = verify(args.C, record)
        result['status'] = 'stale' if result['mismatches'] else 'matched'
    else:
        result['status'] = 'unverified'
    if args.action == 'capture' and args.claude_transition and not result['mismatches']:
        result['prompt_path'] = transition_prompt(record,key,[] if args.no_running_agents else args.running_agent)
    print(json.dumps(result, indent=2))
    return 1 if result['status']=='stale' else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(json.dumps(dict(status='blocked', reason=str(error), authorization_granted=False)),file=sys.stderr)
        sys.exit(2)
