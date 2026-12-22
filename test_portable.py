import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from bundle import ROOT


@unittest.skipUnless(os.getenv('CHECK_LOCAL_PINS'),'needs local build inputs')
class PortableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from portable_build import package
        cls.path=package('balanced')

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.home=self.root/'home'
        self.home.mkdir()
        self.exe=self.root/'setup.pyz'
        shutil.copyfile(self.path,self.exe)
        self.env={'HOME':str(self.home),'PATH':os.environ['PATH'],'CODEX_HOME':str(self.home/'.codex'),
                  'DISABLE_AUTOUPDATER':'1','CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC':'1'}

    def invoke(self,*args,fail=False):
        proc=subprocess.run([sys.executable,'-I','-B',self.exe,*args],env=self.env,cwd=self.root,
                            text=True,capture_output=True,timeout=90)
        self.assertEqual(proc.returncode!=0,fail,proc.stderr[-400:]+proc.stdout[-400:])
        return proc.stdout

    def test_standalone_plan(self):
        launcher=self.home/'.local/bin/codex'
        launcher.parent.mkdir(parents=True)
        launcher.symlink_to('standalone')
        self.assertIn('codex-managed',self.invoke('plan','codex'))
        self.assertEqual(os.readlink(launcher),'standalone')
        self.assertFalse((self.home/'.local/share').exists())

    def test_shared_init_retry(self):
        self.env["PATH"] = str(self.root)
        self.invoke("install","shared",fail=True)
        self.assertFalse((self.home/".local/share/agent-workflows").exists())
        self.env["PATH"] = os.environ["PATH"]
        self.invoke("install","shared")
        self.invoke("doctor","shared")

    def test_shared_install(self):
        self.invoke('install','shared')
        self.invoke('install','shared')
        self.invoke('doctor','shared')
        runtime=self.home/'.local/share/agent-workflows/.local/releases'
        releases=list(runtime.iterdir())
        self.assertEqual(len(releases),1)
        (releases[0]/'handoff.py').write_text('edited')
        self.invoke('install','shared',fail=True)

    def test_block_links(self):
        (self.home/'.local').symlink_to(self.root)
        self.invoke('install','shared',fail=True)
        self.assertFalse((self.root/'share').exists())

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_clean_claude(self):
        settings=self.home/'.claude/settings.json'
        self.invoke('install','claude')
        config=json.loads(settings.read_text())
        self.assertIn('context.mjs',config['statusLine']['command'])
        self.assertTrue(config['enabledPlugins']['dev-setup@workflow-preview'])
        self.invoke('install','claude')
        self.invoke('doctor','claude')
        self.invoke('rollback','claude')
        config=json.loads(settings.read_text())
        self.assertNotIn('statusLine',config)
        self.assertFalse(config['enabledPlugins'].get('dev-setup@workflow-preview'))

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_native_profile_switch(self):
        from portable_build import package
        settings=self.home/'.claude/settings.json'
        self.invoke('install','claude')
        self.invoke('rollback','claude')
        config=json.loads(settings.read_text())
        original=dict(type='command',command='echo edited',refreshInterval=8)
        config['statusLine']=original
        settings.write_text(json.dumps(config))
        for installer in (package('economy'),self.path):
            shutil.copyfile(installer,self.exe)
            self.invoke('install','claude')
            self.invoke('doctor','claude')
            self.invoke('rollback','claude')
            self.assertEqual(json.loads(settings.read_text())['statusLine'],original)

    def test_writer_lock_survives_parent_exit_until_claude_finishes(self):
        from portable_build import package
        other=package('economy')
        self.env['PATH']=str(self.root)+os.pathsep+self.env['PATH']
        self.env['TMPDIR']=str(self.root)
        ready=self.home/'started'
        finish=self.home/'finish'
        stub=self.root/'claude'
        stub.write_text(f'''#!{sys.executable}
from pathlib import Path
import time
home=Path.home()
(home/'started').touch(exist_ok=False)
for _ in range(300):
    if (home/'finish').exists() or not home.exists():
        break
    time.sleep(0.05)
''')
        stub.chmod(0o755)
        def attempt(installer,action):
            return subprocess.run([sys.executable,'-I','-B',installer,action,'claude'],
                                  env=self.env,cwd=self.root,capture_output=True,text=True,timeout=5)
        with subprocess.Popen([sys.executable,'-I','-B',self.exe,'install','claude'],
                              env=self.env,cwd=self.root,stdout=subprocess.DEVNULL) as first:
            try:
                for _ in range(100):
                    if ready.exists() or first.poll() is not None:
                        break
                    time.sleep(0.05)
                self.assertTrue(ready.exists())
                blocked=attempt(other,'install')
                self.assertNotEqual(blocked.returncode,0)
                self.assertIn('retry',blocked.stderr)
                releases=self.home/'.local/share/agent-workflows/.local/releases'
                self.assertEqual(len(list(releases.iterdir())),1)
                first.kill()
                first.wait(timeout=5)
                blocked=attempt(self.exe,'rollback')
                self.assertNotEqual(blocked.returncode,0)
                self.assertIn('retry',blocked.stderr)
            finally:
                finish.touch()
                if first.poll() is None:
                    first.kill()
        for _ in range(10):
            result=attempt(self.exe,'rollback')
            if 'retry' not in result.stderr:
                break
            time.sleep(0.05)
        self.assertEqual(result.returncode,0,result.stderr)

    def toolchain(self):
        src=Path.home()/'.local/share/codex-setup/toolchains/current'
        if not os.getenv('TEST_COPY_TOOLCHAIN') or not src.is_symlink():
            self.skipTest('requires local toolchain copy')
        dest=self.home/'.local/share/codex-setup/toolchains'
        shutil.copytree(src.resolve(),dest/src.readlink(),symlinks=True)
        (dest/'current').symlink_to(src.readlink())

    def test_codex_coexistence(self):
        self.toolchain()
        launcher=self.home/'.local/bin/codex'
        launcher.parent.mkdir(parents=True)
        launcher.symlink_to('standalone')
        self.invoke('install','both')
        self.invoke('doctor','both')
        self.invoke('install','both')
        self.assertEqual(os.readlink(launcher),'standalone')
        self.assertTrue(launcher.with_name('codex-managed').is_file())
        self.invoke('rollback','both')
        self.assertEqual(os.readlink(launcher),'standalone')
        self.assertFalse(launcher.with_name('codex-managed').exists())

    def test_launcher_repair(self):
        self.invoke('install','shared')
        self.toolchain()
        from full_setup import build_full
        setup=Path(build_full('balanced')['installer'])/'bin/codex-setup'
        launcher=self.home/'.local/bin/codex'
        launcher.parent.mkdir(parents=True)
        launcher.symlink_to('standalone')
        subprocess.run([setup,'install','--migrate-codex-launcher'],cwd=self.root,env=self.env,check=True)
        expected=launcher.read_bytes()
        launcher.rename(self.root/'old')
        launcher.symlink_to('unrelated')
        self.invoke('repair-launcher','codex',fail=True)
        self.assertEqual(os.readlink(launcher),'unrelated')
        launcher.rename(self.root/'other')
        launcher.symlink_to('standalone')
        self.invoke('check-launcher','codex')
        self.assertTrue(launcher.is_symlink())
        self.invoke('repair-launcher','codex')
        self.assertEqual(launcher.read_bytes(),expected)
        self.invoke('doctor','codex')
        self.invoke('rollback','codex')
        self.assertEqual(os.readlink(launcher),'standalone')

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_status_preservation(self):
        path=self.home/'.claude/settings.json'
        path.parent.mkdir()
        original=dict(type='command',command='cat',refreshInterval=8)
        path.write_text(json.dumps(dict(statusLine=original,env=dict(FIXTURE='keep'))))
        self.invoke('install','claude')
        data=json.loads(path.read_text())
        altered=json.loads(path.read_text())
        altered['statusLine']['command']=altered['statusLine']['command'].replace('cat','echo other')
        path.write_text(json.dumps(altered))
        self.invoke('rollback','claude',fail=True)
        self.assertEqual(json.loads(path.read_text()),altered)
        path.write_text(json.dumps(data))
        self.invoke('rollback','claude')
        after=json.loads(path.read_text())
        self.assertEqual(after['statusLine'],original)
        self.assertEqual(after['env'],dict(FIXTURE='keep'))

    def test_reject_archive_drift(self):
        import zipfile
        with zipfile.ZipFile(self.exe,'a') as z:
            z.writestr('extra','unexpected')
        self.invoke('install','shared',fail=True)
        self.assertFalse((self.home/'.local').exists())
