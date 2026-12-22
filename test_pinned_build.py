import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import full_setup
import portable_build
from bundle import ROOT


@unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned setup repositories')
class PinnedBuild(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.setup=self.base/'codex-setup'
        self.pin=json.loads((ROOT/'catalog/manifest.json').read_text())['pins']['codex-setup']
        # Give the fixture a separate worktree without copying or changing sibling files.
        subprocess.run(['git','init','-q','--template=',self.setup],check=True)
        objects=subprocess.check_output(['git','-C',full_setup.SETUP,'rev-parse',
                                         '--path-format=absolute','--git-path','objects'])
        (self.setup/'.git/objects/info/alternates').write_bytes(objects)
        self.enterContext(patch.object(full_setup,'SETUP',self.setup))

    def pinned(self,name):
        return subprocess.check_output(['git','-C',self.setup,'cat-file','blob',self.pin+':'+name])

    def test_clean_pin_and_dirty_worktree_produce_locked_installer(self):
        for name in full_setup.RUNTIME:
            path=self.setup/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(self.pinned(name))
        expected=json.loads((ROOT/'catalog/full.json').read_text())['balanced']
        for state in ('clean','dirty'):
            with self.subTest(state=state):
                if state=='dirty':
                    (self.setup/'lib/lifecycle.mjs').write_text('unreviewed')
                    (self.setup/'bin/bootstrap').write_text('unreviewed')
                base=self.base/state
                base.mkdir()
                files,_=full_setup.assemble(base)
                self.assertEqual(full_setup.fingerprint(files),expected)

    def test_portable_notices_ignore_worktree_edits(self):
        checkout=self.base/'agent-workflows'
        subprocess.run(['git','init','-q','--template=',checkout],check=True)
        (checkout/'.gitignore').write_text('.local/\n')
        (checkout/'catalog').mkdir()
        for name in ('portable.py','shared_runtime.py','bundle.py','routing.py','adapters.py',
                     'claude_switch.py','repair_launcher.mjs','catalog/candidates.json','catalog/full.json'):
            shutil.copyfile(ROOT/name,checkout/name)
        self.enterContext(patch.object(portable_build,'ROOT',checkout))
        name='THIRD_PARTY_NOTICES.md'
        expected=self.pinned(name)
        (self.setup/name).write_bytes(expected)
        first=portable_build.package('balanced')
        (self.setup/name).write_bytes(b'unreviewed notice')
        second=portable_build.package('balanced')
        with zipfile.ZipFile(second) as archive:
            self.assertEqual(archive.read('notices/codex.md'),expected)
        self.assertEqual(first,second)
