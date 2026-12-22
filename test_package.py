import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bundle import checked, digest
from migration_preview import compare, conflicts, limited_targets, report
from package_preview import archive, roundtrip, stage


@unittest.skipUnless(os.getenv('CHECK_LOCAL_PINS'),'requires pinned setup commits')
class Package(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base=Path(tmp.name).resolve()
        cls.files=stage(cls.base,'balanced')
        cls.raw=archive(cls.files)

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.home=root/'home'
        self.home.mkdir()
        self.codex=root/'separate-codex'
        self.codex.mkdir()
        (self.home/'.codex').symlink_to(self.codex)
        self.dest=root/'unpacked'
        self.plan=roundtrip(self.raw,self.files,self.dest)

    def test_reproducible_inventory(self):
        self.assertEqual(archive(self.files),self.raw)
        for name,sha in self.plan['files'].items():
            self.assertEqual(digest(checked(self.dest/name)),sha)
            self.assertFalse({'.git','auth.json','settings.json','.credentials.json'} & set(Path(name).parts))
        self.assertEqual(len(limited_targets(self.plan)),20)
        with self.assertRaises(ValueError):
            roundtrip(self.raw,{},self.dest.parent/'bad')

    def test_preflight_blocks_unmanaged_slots(self):
        skill=self.home/'.agents/skills/shared-audit'
        skill.mkdir(parents=True)
        (self.codex/'agents').symlink_to(self.home)
        (self.codex/'config.toml').write_text('model="private-test"\n')
        results=report(self.dest,self.home,self.codex,self.home/'.claude')
        self.assertEqual(len(results['limited_conflicts']),9)
        self.assertEqual(results['toml_review']['config.toml']['model'],'different')
        self.assertNotIn('private-test',json.dumps(results))
        self.assertEqual(compare(self.home/'.codex','config.toml'),'linked parent')

    def test_independent_codex_and_handoff(self):
        roots={'user_home':self.home,'codex_home':self.codex}
        launcher=self.home/'.local/bin/codex'
        launcher.parent.mkdir(parents=True)
        launcher.symlink_to('standalone-fixture')
        config=[self.codex/'config.toml', self.codex/'dev-net.config.toml']
        for path in config:
            path.write_bytes(b'# personal fixture\n')
        self.assertFalse(conflicts(roots,limited_targets(self.plan)))
        for dest,source in self.plan['skills_and_agents'].items():
            root,name=dest.split('/',1)
            target=roots[root]/name
            target.parent.mkdir(parents=True,exist_ok=True)
            with target.open('xb') as stream:
                stream.write(checked(self.dest/source))
        self.assertEqual(os.readlink(launcher),'standalone-fixture')
        self.assertTrue(all(p.read_bytes()==b'# personal fixture\n' for p in config))
        self.assertFalse((self.codex/'hooks.json').exists())
        shared=self.home/'.local/share/agent-workflows'
        shared.parent.mkdir(parents=True)
        (self.dest/'agent-workflows').rename(shared)
        project=self.home/'project'
        env={'HOME':str(self.home),'PATH':os.environ['PATH'],'GIT_CONFIG_NOSYSTEM':'1'}
        for repo in (shared,project):
            subprocess.run(['git','init','-q','--template=',repo],check=True,env=env)
        (project/'.gitignore').write_text('.local/\n')
        (project/'.local').mkdir()
        note=project/'.local/note.md'
        note.write_text('Synthetic checkpoint with worker-1 still active.')
        def run(skills,*args):
            text=checked(skills/'worktree-handoff/SKILL.md').decode()
            script=shared/'.local/releases'/self.plan['bundle']/'handoff.py'
            self.assertIn(str(script),text.replace('$HOME',str(self.home)))
            return json.loads(subprocess.check_output([sys.executable,'-B',script,*args],cwd=project,env=env))
        record=run(self.dest/'claude/plugin/skills','capture','.local/note.md',
                   '--claude-transition','--running-agent','worker-1')
        self.assertIn('worker-1',checked(Path(record['prompt_path'])).decode())
        resumed=run(self.home/'.agents/skills','resume',record['id'])
        self.assertEqual(resumed['status'],'matched')
        self.assertFalse(resumed['authorization_granted'])
