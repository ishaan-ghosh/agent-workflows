import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from full_setup import ROOT, assemble, fingerprint, prepare_shared


class SharedRuntime(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()

    def test_preserve_index_across_switch(self):
        preview=prepare_shared(self.home,'balanced')
        self.assertFalse((self.home/'.local').exists())
        first=prepare_shared(self.home,'balanced',apply=True)
        self.assertEqual(first,preview)
        target=self.home/'project'
        subprocess.run(['git','init','-q',target],check=True)
        (target/'.gitignore').write_text('.note\n')
        (target/'.note').write_text('Synthetic checkpoint')
        def run(release,*args):
            return json.loads(subprocess.check_output([sys.executable,'-B',release/'handoff.py',*args],cwd=target))
        record=run(first,'capture','.note')
        for profile in ['thorough','balanced']:
            release=prepare_shared(self.home,profile,apply=True)
            self.assertEqual(run(release,'resume',record['id'])['status'],'matched')
        (first/'handoff.py').write_text('changed')
        with self.assertRaisesRegex(ValueError,'drift'):
            prepare_shared(self.home,'balanced',apply=True)

    def test_unmanaged_root(self):
        target=self.home/'.local/share/agent-workflows'
        target.mkdir(parents=True)
        with self.assertRaises((ValueError,FileNotFoundError)):
            prepare_shared(self.home,'balanced',apply=True)
        self.assertEqual(list(target.iterdir()),[])

    def test_linked_parent(self):
        (self.home/'.local').symlink_to(self.home)
        with self.assertRaisesRegex(ValueError,'linked'):
            prepare_shared(self.home,'balanced',apply=True)
        self.assertFalse((self.home/'share').exists())

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires both sibling repositories')
    def test_all_installer_locks(self):
        for name,expected in json.loads((ROOT/'catalog/full.json').read_text()).items():
            base=self.home/name
            base.mkdir()
            files,release=assemble(base,name)
            self.assertEqual(fingerprint(files),expected)
            self.assertEqual(len(json.loads(files['release.json'])['artifacts']),50)
            self.assertIn(release.name,files['payload/skills/worktree-handoff/SKILL.md'].decode())
            self.assertNotEqual(fingerprint({**files,'bin/bootstrap':b'changed'}),expected)
