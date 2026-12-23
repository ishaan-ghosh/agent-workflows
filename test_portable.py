import contextlib
import io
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

    def handoff(self,action,*clients,home=None,known=None,release='a'*64):
        from portable import manage_handoff
        home=home or self.home
        files={p:(ROOT/'skills/handoff'/p).read_bytes() for p in ('SKILL.md','scripts/pause.py','agents/openai.yaml')}
        files['known.json']=json.dumps(known or {}).encode()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            local=home/'.local/share/agent-workflows/.local'
            if action!='plan':
                local.mkdir(parents=True,exist_ok=True)
            for client in clients:
                manage_handoff(action,home,local/'releases'/release,files,client)
        return out.getvalue()

    def owned(self,home=None):
        return sorted(p.relative_to(home or self.home).as_posix() for p in (home or self.home).rglob('*')
                      if p.is_file() and 'agent-workflows' not in p.parts)

    def test_handoff_follows_the_selected_clients(self):
        codex=self.home/'.agents/skills/handoff'
        claude=self.home/'.claude/skills/handoff'
        self.handoff('plan','claude','codex')
        self.assertEqual(self.owned(),[])
        self.handoff('install','claude','codex')
        self.assertIn('ready',self.handoff('doctor','claude','codex'))
        self.assertEqual({p.relative_to(codex).as_posix() for p in codex.rglob('*') if p.is_file()},
                         {'SKILL.md','agents/openai.yaml','scripts/pause.py'})
        self.handoff('rollback','codex')
        # Claude still needs the shared writer.
        self.assertEqual([p.name for p in codex.rglob('*') if p.is_file()],['pause.py'])
        self.assertIn('ready',self.handoff('doctor','claude'))
        self.handoff('rollback','claude')
        self.assertFalse(codex.exists() or claude.exists())

    def test_handoff_leaves_personal_commands_alone(self):
        for name in ('.claude/skills/handoff/SKILL.md','.claude/commands/handoff.md',
                     '.agents/skills/handoff/scripts/pause.py'):
            with self.subTest(name=name):
                home=self.root/name.replace('/','-')
                own=home/name
                own.parent.mkdir(parents=True)
                own.write_text('mine')
                for action in ('install','doctor','rollback'):
                    output=self.handoff(action,'claude',home=home)
                    self.assertEqual(self.owned(home),[name])
                    self.assertEqual(own.read_text(),'mine')
                    if action=='install':
                        self.assertIn('own file',output)

    def test_personal_claude_command_does_not_block_codex(self):
        own=self.home/'.claude/commands/handoff.md'
        own.parent.mkdir(parents=True)
        own.write_text('mine')
        self.handoff('install','claude','codex')
        self.assertTrue((self.home/'.agents/skills/handoff/SKILL.md').is_file())
        self.assertFalse((self.home/'.claude/skills').exists())
        (self.home/'.agents/skills/handoff/SKILL.md').unlink()
        self.assertIn('damaged or missing',self.handoff('doctor','claude','codex'))

    def test_rollback_only_undoes_what_the_installer_wrote(self):
        from install_handoff import commands
        release=self.home/'.local/share/agent-workflows/.local/releases'/('a'*64)
        files={p:(ROOT/'skills/handoff'/p).read_bytes() for p in ('SKILL.md','scripts/pause.py','agents/openai.yaml')}
        # A copy that was already there and current is not ours to delete.
        for path,data in commands(self.home,release,files).items():
            if '.gemini' not in path.parts:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
        before=self.owned()
        self.handoff('install','claude','codex')
        self.handoff('rollback','claude','codex')
        self.assertEqual(self.owned(),before)

    def test_rollback_restores_the_copy_it_upgraded(self):
        from bundle import digest
        command=self.home/'.claude/skills/handoff/SKILL.md'
        command.parent.mkdir(parents=True)
        command.write_text('earlier supported copy')
        known={'.claude/skills/handoff/SKILL.md':[digest(command.read_bytes())]}
        self.handoff('install','claude',known=known)
        self.assertNotEqual(command.read_text(),'earlier supported copy')
        self.handoff('install','claude',known=known)
        self.handoff('rollback','claude',known=known)
        self.assertEqual(command.read_text(),'earlier supported copy')
        self.assertEqual(self.owned(),['.claude/skills/handoff/SKILL.md'])

    def test_handoff_moves_between_releases_and_repairs_missing_files(self):
        command=self.home/'.claude/skills/handoff/SKILL.md'
        self.handoff('install','claude')
        self.handoff('install','claude',release='b'*64)
        self.assertIn('b'*64,command.read_text())
        command.unlink()
        self.assertIn('damaged or missing',self.handoff('doctor','claude',release='b'*64))
        self.handoff('install','claude',release='b'*64)
        command.write_text('garbage')
        output=self.handoff('install','claude',release='b'*64)
        self.assertIn(str(command),output)
        self.assertIn('damaged or missing',self.handoff('doctor','claude',release='b'*64))
        self.handoff('rollback','claude',release='b'*64)
        self.assertEqual(self.owned(),['.claude/skills/handoff/SKILL.md'])
        self.assertEqual(command.read_text(),'garbage')

    def test_handoff_permission_errors_do_not_fail_the_client(self):
        command=self.home/'.claude/skills/handoff/SKILL.md'
        command.parent.mkdir(parents=True)
        command.write_text('mine')
        command.chmod(0)
        self.addCleanup(command.chmod,0o600)
        for action in ('install','doctor','rollback'):
            self.handoff(action,'claude')
        self.assertIn('Claude Code itself is not affected',self.handoff('install','claude'))

    def test_interrupted_rollback_can_be_repeated(self):
        from portable import run_client
        self.handoff('install','claude','codex')
        with contextlib.redirect_stdout(io.StringIO()):
            run_client('codex','rollback',True,lambda: self.fail('Codex was already rolled back'),
                       lambda: self.handoff('rollback','codex'))
        self.assertFalse((self.home/'.agents/skills/handoff/SKILL.md').exists())

    def test_codex_conflicts_are_reported_before_any_change(self):
        codex=self.home/'.codex'
        codex.mkdir()
        (codex/'AGENTS.md').write_text('mine')
        (codex/'config.toml').write_text('model="mine"\napproval_policy="on-request"\n[agents]\nenabled=false\n')
        output=self.invoke('plan','codex')
        self.assertIn('AGENTS.md',output)
        self.assertIn('agents.enabled, model',output)
        self.assertNotIn('approval_policy',output)
        self.assertIn('--migrate-managed-config',output)
        for client in ('codex','both'):
            self.invoke('install',client,fail=True)
            self.assertEqual({p.name for p in self.home.iterdir()},{'.codex'})
        (codex/'AGENTS.md').unlink()
        (codex/'config.toml').unlink()
        self.assertNotIn('AGENTS.md',self.invoke('plan','codex'))

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_clean_claude(self):
        settings=self.home/'.claude/settings.json'
        self.invoke('install','claude')
        config=json.loads(settings.read_text())
        self.assertIn('context.mjs',config['statusLine']['command'])
        self.assertTrue(config['enabledPlugins']['dev-setup@workflow-preview'])
        self.invoke('install','claude')
        self.invoke('doctor','claude')
        command=self.home/'.claude/skills/handoff/SKILL.md'
        writer=self.home/'.agents/skills/handoff/scripts/pause.py'
        self.assertIn('disable-model-invocation: true',command.read_text())
        self.assertTrue(writer.is_file())
        self.assertFalse((writer.parents[1]/'SKILL.md').exists())
        command.unlink()
        self.assertIn('damaged or missing',self.invoke('doctor','claude'))
        self.invoke('install','claude')
        self.invoke('rollback','claude')
        self.assertIn('already rolled back',self.invoke('rollback','claude'))
        config=json.loads(settings.read_text())
        self.assertNotIn('statusLine',config)
        self.assertFalse(command.parent.exists())
        self.assertFalse(writer.parents[1].exists())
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
        # Codex rolls back, then Claude refuses. Repeating the command must finish the job.
        settings=self.home/'.claude/settings.json'
        installed=settings.read_text()
        altered=json.loads(installed)
        altered['statusLine']['command']+=' '
        settings.write_text(json.dumps(altered))
        self.invoke('rollback','both',fail=True)
        settings.write_text(installed)
        self.assertIn('Nothing to roll back for Codex',self.invoke('rollback','both'))
        self.assertEqual(list(self.home.rglob('handoff')),[])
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
