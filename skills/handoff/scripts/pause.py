"""Save a private note from stdin and create a self-contained resume prompt."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

RELEASE = ".local/share/agent-workflows/.local/releases/@BUNDLE@"
sys.path.insert(0, str(Path.home()/RELEASE))
import handoff as h


def require(ok, message):
    if not ok:
        raise ValueError(message)


def write_private(directory, name, body):
    """Publish via a pinned directory. Never write through an existing entry."""
    tmp = '.pause-' + secrets.token_hex(16)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
            info = os.fstat(stream.fileno())
        os.link(tmp, name, src_dir_fd=directory, dst_dir_fd=directory)
        return info
    finally:
        try:
            os.unlink(tmp, dir_fd=directory)
        except FileNotFoundError:
            pass


DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def checked_note(directory, name, digest):
    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Unsafe existing note')
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, 'rb') as stream:
        require(os.path.samestat(info, os.fstat(fd)), 'Note replaced during update')
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest, 'Note changed')
    return info


def restore(archive, source, directory, name):
    # Never replace a path that an editor recreated while the note was moved.
    os.link(source, name, src_dir_fd=archive, dst_dir_fd=directory, follow_symlinks=False)
    os.unlink(source, dir_fd=archive)


@contextmanager
def refresh(root, directory, note, body, replace):
    original = checked_note(directory, note.name, replace)
    folder = note.parent / ('.pause-' + secrets.token_hex(16))
    for leaf in ('previous.md', 'attempt.md'):
        require(h.git(root, 'check-ignore', '--', str(folder/leaf)), 'Backup must be ignored')
    os.mkdir(folder.name, 0o700, dir_fd=directory)
    archive = os.open(folder.name, DIR, dir_fd=directory)
    try:
        # Move the actual entry, then recheck it. An editor can ignore flock
        # and change either the contents or the inode after the first check.
        os.rename(note.name, 'previous.md', src_dir_fd=directory, dst_dir_fd=archive)
        try:
            moved = checked_note(archive, 'previous.md', replace)
            require(os.path.samestat(original, moved), 'Note replaced during update')
            published = write_private(directory, note.name, body)
        except BaseException:
            restore(archive, 'previous.md', directory, note.name)
            raise
        try:
            yield str(folder/'previous.md')
        except BaseException:
            # Keep the failed attempt for recovery. If it became an editor's
            # version, return that version to its name instead of discarding it.
            os.rename(note.name, 'attempt.md', src_dir_fd=directory, dst_dir_fd=archive)
            try:
                attempt = checked_note(archive, 'attempt.md', h.sha(body))
                require(os.path.samestat(published, attempt), 'Saved note replaced')
            except BaseException:
                restore(archive, 'attempt.md', directory, note.name)
                raise
            restore(archive, 'previous.md', directory, note.name)
            raise
    except BaseException:
        print(f'Check private recovery directory {folder} before retrying.', file=sys.stderr)
        raise
    finally:
        os.close(archive)


@contextmanager
def save(root, name, body, replace):
    note = Path(name)
    require(str(note) == name and note.suffix == '.md' and
            note.parent.as_posix() in ('.agent/local/handoffs', '.pi/local/handoffs'),
            'Expected a named local handoff Markdown file')
    if (root/'.agent/handoffs/TEMPLATE.md').is_file():
        require(name == '.agent/local/handoffs/current.md', 'Use the project current.md')
    elif (root/'.pi/handoffs/TEMPLATE.md').is_file():
        require(note.parts[0] == '.pi', 'Use the project Pi handoff directory')
    require(body.strip() and h.git(root, 'check-ignore', '--', name), 'Expected an ignored nonempty note')
    directory = os.open(root, DIR)
    try:
        for part in note.parent.parts:
            try:
                os.mkdir(part, 0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(part, DIR, dir_fd=directory)
            os.close(directory)
            directory = child
        # Serialize cooperating writers across the digest check and replacement.
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if replace is None:
            write_private(directory, note.name, body)
            yield None
        else:
            with refresh(root, directory, note, body, replace) as backup:
                yield backup
    finally:
        os.close(directory)


def prompt(record, key, agents):
    source = Path(h.transition_prompt(record, key, agents))
    original = source.read_bytes()
    require(source.name == 'next-' + h.sha(original) + '.md', 'Transition prompt changed')
    extra = f"""
If the skill is unavailable, run this from the worktree above before reading the note.
Require a matched result and use its note path. Stop on any mismatch or error.

```sh
python3 -I -B "$HOME/{RELEASE}/handoff.py" resume {key}
```
"""
    raw = original + extra.encode()
    name = 'next-' + h.sha(raw) + '.md'
    directory = os.open(h.INDEX, DIR)
    try:
        try:
            write_private(directory, name, raw)
        except FileExistsError:
            require(h.regular_digest(h.INDEX, name) == h.sha(raw), 'Existing prompt changed')
    finally:
        os.close(directory)
    return str(h.INDEX/name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('note')
    parser.add_argument('--replace', metavar='PRIOR_SHA256')
    parser.add_argument('--evidence', action='append', default=[])
    status = parser.add_mutually_exclusive_group()
    status.add_argument('--running-agent', action='append')
    status.add_argument('--no-running-agents', action='store_true')
    args = parser.parse_args()
    agents = [] if args.no_running_agents else args.running_agent
    for agent in agents or ():
        require(re.fullmatch(r'[a-zA-Z0-9_./:@-]{1,128}', agent), 'Invalid agent ID')
    root = h.worktree(Path.cwd())
    body = sys.stdin.buffer.read()
    for name in args.evidence:
        h.regular_digest(root, name)
    with save(root, args.note, body, args.replace) as backup:
        record = h.capture(root, args.note, args.evidence)
        require(record['digest'] == h.sha(body), 'Saved note changed')
        key = h.store(record)
        path = prompt(record, key, agents)
        require(not h.verify(root, record), 'Checkpoint changed during capture')
    print(json.dumps(dict(status='matched', id=key, root=str(root), note_sha256=record['digest'],
                          prompt_path=path, backup_path=backup)))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f'Pause stopped. Check the note before retrying. {exc}')
