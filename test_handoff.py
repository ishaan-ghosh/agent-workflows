import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from handoff import capture, store, load, verify, transition_prompt


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.repo=self.base/'work tree'
        self.repo.mkdir()
        self.directory=self.base/'records'
        self.cmd('init','-q','-b','main')
        (self.repo/'.gitignore').write_text('.agent/local/\n.pi/local/\n.private/\n')
        self.note='.agent/local/handoffs/current.md'
        self.write(self.note,'Pending review. Nothing approved.')
        self.write('.agent/handoffs/TEMPLATE.md','Template')
        self.write('module/a','original\n')

    def cmd(self,*args):
        subprocess.run(['git','-C',self.repo,'-c','user.name=Fixture','-c',
                        'user.email=test@example.invalid','-c','commit.gpgSign=false',*args],
                       check=True,capture_output=True)

    def write(self,name,value):
        p=self.repo/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(value)

    def commit(self):
        self.cmd('add','.')
        self.cmd('commit','-qm','base')

    def record(self):
        return capture(self.repo,self.note,[])

    def test_unborn_private_index_roundtrip(self):
        record=self.record()
        key=store(record,self.directory)
        self.assertEqual(key,store(record,self.directory))
        self.assertEqual(verify(self.repo/'module',load(key,self.directory)),[])
        file=self.directory/(key+'.json')
        self.assertEqual(file.stat().st_mode & 0o777,0o600)
        self.assertNotIn('Pending review',file.read_text())
        file.write_text('{}')
        with self.assertRaises(ValueError): load(key,self.directory)

    def test_failed_private_writes_allow_identical_retries(self):
        record=self.record()
        script="""
import resource, signal, sys
from pathlib import Path
from handoff import capture, store, transition_prompt
root, note, directory, key = sys.argv[1:]
record = capture(Path(root), note, [])
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (8, 8))
try:
    if key:
        transition_prompt(record, key, [], Path(directory))
    else:
        store(record, Path(directory))
except OSError as exc:
    import errno
    if exc.errno != errno.EFBIG:
        raise
else:
    raise AssertionError('Expected capped write to fail')
"""
        def interrupt(key):
            subprocess.run([sys.executable,'-B','-c',script,self.repo,self.note,self.directory,key],
                           cwd=Path(__file__).resolve().parent,check=True)
        interrupt('')
        self.assertEqual(list(self.directory.iterdir()),[])
        key=store(record,self.directory)
        interrupt(key)
        self.assertEqual(list(self.directory.iterdir()),[self.directory/(key+'.json')])
        prompt=Path(transition_prompt(record,key,[],self.directory))
        self.assertIn(key,prompt.read_text())
        self.assertEqual(prompt.stat().st_mode & 0o777,0o600)
        prompt.write_bytes(b'personal')
        with self.assertRaisesRegex(ValueError,'Prompt changed'):
            transition_prompt(record,key,[],self.directory)
        self.assertEqual(prompt.read_bytes(),b'personal')

    def test_same_status_different_bytes(self):
        self.commit()
        self.write('module/a','change A\n')
        record=self.record()
        self.write('module/a','change B\n')
        self.assertIn('unstaged',verify(self.repo,record))
        self.cmd('add','module/a')
        staged=self.record()
        self.write('module/a','change C\n')
        self.cmd('add','module/a')
        self.assertIn('index',verify(self.repo,staged))

    def test_untracked_change(self):
        self.commit()
        self.write('new file','abc')
        record=self.record()
        self.write('new file','defgh')
        self.assertIn('changes',verify(self.repo,record))

    def test_branch_detached_and_worktree(self):
        self.commit()
        record=self.record()
        other=self.base/'other'
        self.cmd('worktree','add','-q','--detach',str(other),'HEAD')
        self.assertIn('root',verify(other,record))
        self.cmd('switch','-qc','different')
        self.assertEqual(verify(self.repo,record),['branch'])
        self.cmd('switch','-q','--detach')
        detached=self.record()
        self.assertEqual(verify(self.repo,detached),[])
        self.cmd('commit','--allow-empty','-qm','different')
        self.assertIn('head',verify(self.repo,detached))

    def test_note_and_evidence(self):
        self.commit()
        self.write('.private/receipt','ok')
        record=capture(self.repo,self.note,['.private/receipt'])
        self.write('.private/receipt','changed')
        self.assertEqual(verify(self.repo,record),['evidence'])
        self.write(self.note,'new note')
        self.assertIn('digest',verify(self.repo,record))
        (self.repo/'.private/receipt').unlink()
        with self.assertRaises(FileNotFoundError): verify(self.repo,record)

    def test_unsafe_note_or_evidence(self):
        self.commit()
        for path in ('module/a','../escape','/etc/passwd','.git/config'):
            with self.assertRaises(ValueError): capture(self.repo,path,[])
        (self.repo/'.private').symlink_to(self.base)
        with self.assertRaises(ValueError): capture(self.repo,self.note,['.private/work tree/module/a'])
        with self.assertRaises(ValueError): load('../other',self.directory)
        with self.assertRaises(ValueError): capture(self.repo,self.note,['../escape'])

    def test_pi_named_note(self):
        (self.repo/'.agent/handoffs/TEMPLATE.md').unlink()
        self.write('.pi/handoffs/TEMPLATE.md','Template')
        self.write('.pi/local/handoffs/task.md','review')
        self.commit()
        with self.assertRaises(ValueError): self.record()
        record=capture(self.repo,'.pi/local/handoffs/task.md',[])
        self.assertEqual(verify(self.repo,record),[])

    def test_ignore_git_environment_redirect(self):
        self.commit()
        record=self.record()
        with patch.dict(os.environ,{'GIT_DIR':'/bogus','GIT_WORK_TREE':'/bogus'}):
            self.assertEqual(verify(self.repo,record),[])
