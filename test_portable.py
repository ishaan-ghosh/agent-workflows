import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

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

    def test_nothing_installed_is_explained(self):
        for action in ('doctor','rollback'):
            proc=subprocess.run([sys.executable,'-I','-B',self.exe,action,'both'],env=self.env,text=True,capture_output=True)
            self.assertEqual(proc.returncode,1)
            self.assertIn('not installed for this user',proc.stderr)
        self.assertEqual(list(self.home.iterdir()),[])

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
        self.assertIn('AGENTS.md already exists',output)
        self.assertIn('model, agents.enabled',output)
        self.assertNotIn('approval_policy',output)
        self.assertIn('--migrate-managed-config',output)
        for client in ('codex','both'):
            self.invoke('install',client,fail=True)
            self.assertEqual({p.name for p in self.home.iterdir()},{'.codex'})
        (codex/'AGENTS.md').unlink()
        (codex/'config.toml').unlink()
        self.assertNotIn('Before installing',self.invoke('plan','codex'))

    def test_codex_conflicts_the_flag_cannot_replace(self):
        codex=self.home/'.codex'
        codex.mkdir()
        config=codex/'config.toml'
        for text,expected in [('model="mine"\n[mcp_servers.playwright]\ncommand="npx"\n','mcp_servers.playwright.command. Change this'),
                              ('notes = [\n  1,\n]\n','config.toml'),('broken = = 1\n','config.toml')]:
            with self.subTest(text=text):
                config.write_text(text)
                self.assertIn(expected,self.invoke('plan','codex'))
                self.invoke('install','codex','--migrate-managed-config',fail=True)
                self.assertEqual({p.name for p in self.home.iterdir()},{'.codex'})
        config.unlink()
        (codex/'hooks.json').write_text(json.dumps(dict(hooks=dict(UserPromptSubmit=[]))))
        self.assertIn('hooks.json',self.invoke('plan','codex'))
        (codex/'hooks.json').unlink()
        (self.home/'real.toml').write_text('')
        config.symlink_to(self.home/'real.toml')
        self.assertIn('symbolic link',self.invoke('plan','codex'))

    def test_rollback_with_the_wrong_file_or_directory_stops(self):
        import portable
        from bundle import digest
        self.handoff('install','codex')
        release=self.home/'.local/share/agent-workflows/.local/releases'/('a'*64)
        files={p:(ROOT/'skills/handoff'/p).read_bytes() for p in ('SKILL.md','scripts/pause.py','agents/openai.yaml')}
        undone=lambda installed,outdated,release=release: portable.codex_already_undone(self.home,installed,outdated,release,files,'v2')
        setup=self.home/'.codex/.codex-setup'
        setup.mkdir(parents=True)
        def rolled_back(version,transaction,previous):
            (setup/f'state.rolled-back-{transaction}.json').write_text(json.dumps(dict(version=version,lastTransaction=transaction)))
            path=setup/'backups'/transaction/'transaction.json'
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(previousState=dict(lastTransaction=previous))))
        (setup/'state.json').write_text(json.dumps(dict(lastTransaction='active')))
        rolled_back('v1','t1','active')
        rolled_back('v2','t2','older')
        # Versions that differ only in Codex files share their /handoff command.
        with patch.dict(os.environ,CODEX_HOME=str(self.home/'.codex')), self.assertRaisesRegex(ValueError,'different version'):
            undone(True,True)
        rolled_back('v2','t3','active')
        self.enterContext(patch.dict(os.environ,CODEX_HOME=str(self.home/'.codex')))
        self.assertTrue(undone(True,True))
        with self.assertRaisesRegex(ValueError,'different version'):
            undone(True,True,release.with_name('b'*64))
        self.assertTrue(undone(False,False))
        helper=self.home/'.local/bin/codex-read-policy'
        helper.parent.mkdir(parents=True)
        helper.write_text('')
        with self.assertRaisesRegex(ValueError,'CODEX_HOME'):
            undone(False,False)
        local=release.parents[1]
        (local/'claude-x.json').write_text(json.dumps(dict(phase='inactive')))
        self.assertTrue(portable.claude_already_undone(self.home,local,'x'))
        (self.home/'.claude').mkdir()
        (self.home/'.claude/settings.json').write_text(json.dumps(dict(enabledPlugins={'dev-setup@workflow-preview':True})))
        with self.assertRaisesRegex(ValueError,'different version'):
            portable.claude_already_undone(self.home,local,'x')

    def test_shared_writer_is_restored_and_accepted_across_releases(self):
        from bundle import digest
        writer=self.home/'.agents/skills/handoff/scripts/pause.py'
        old={writer:b'old writer',self.home/'.claude/skills/handoff/SKILL.md':b'old handoff/scripts/pause.py',
             self.home/'.agents/skills/handoff/SKILL.md':b'old handoff/scripts/pause.py too'}
        for path,data in old.items():
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        known={p.relative_to(self.home).as_posix():[digest(d)] for p,d in old.items()}
        self.handoff('install','codex','claude',known=known)
        # Claude moves to another release, which also moves the shared writer.
        self.handoff('install','claude',known=known,release='b'*64)
        self.assertIn('ready',self.handoff('doctor','codex'))
        self.handoff('rollback','codex',known=known)
        self.handoff('rollback','claude',known=known,release='b'*64)
        self.assertEqual({p:p.read_bytes() for p in old},old)
        self.assertEqual(list(self.home.rglob('.handoff-backup-*')),[])

    def test_interrupted_restore_leaves_a_normal_file(self):
        from bundle import digest
        command=self.home/'.claude/skills/handoff/SKILL.md'
        command.parent.mkdir(parents=True)
        command.write_text('old')
        known={'.claude/skills/handoff/SKILL.md':[digest(b'old')]}
        self.handoff('install','claude',known=known)
        backup=next(command.parent.glob('.handoff-backup-*/previous'))
        command.unlink()
        command.hardlink_to(backup)
        self.handoff('rollback','claude',known=known)
        self.assertEqual((command.read_text(),command.stat().st_nlink),('old',1))

    def test_damaged_handoff_record_is_named(self):
        self.handoff('install','claude')
        record=self.home/'.local/share/agent-workflows/.local/handoff.json'
        for text in ('','[]','{"a":1}','{"a":{"ours":[]}}'):
            record.write_text(text)
            for action in ('install','doctor','rollback'):
                self.assertIn('handoff.json is damaged',self.handoff(action,'claude'))

    def test_released_handoff_commands_are_recorded(self):
        from candidate_lock import released_commands
        known=json.loads((ROOT/'catalog/handoff-commands.json').read_text())
        for name,sha in released_commands().items():
            self.assertIn(sha,known[name],'Run candidate_lock.py --write')

    def test_old_python_is_named(self):
        # Apple's python3 is 3.9. Importing the rest of the installer needs 3.11.
        script='import runpy,sys; sys.version_info=(3,9,6); exe=sys.argv[1]; sys.argv=[exe,"plan","both"]; runpy.run_path(exe,run_name="__main__")'
        proc=subprocess.run([sys.executable,'-B','-c',script,self.exe],env=self.env,cwd=self.root,text=True,capture_output=True)
        self.assertEqual(proc.returncode,1)
        self.assertIn('Python 3.11 or newer, and this is 3.9.6',proc.stderr)
        self.assertIn('brew install python',proc.stderr)
        self.assertNotIn('Traceback',proc.stderr)
        self.assertEqual(list(self.home.iterdir()),[])

    def test_old_python3_on_path_is_reported_for_handoff(self):
        # /handoff runs python3 later, whichever Python runs the installer.
        fake=self.root/'bin/python3'
        fake.parent.mkdir()
        fake.write_text('#!/bin/sh\nexit 1\n')
        fake.chmod(0o755)
        self.assertNotIn('needs python3',self.invoke('plan','claude'))
        self.env['PATH']=f'{fake.parent}:{self.env["PATH"]}'
        for client in ('claude','codex'):
            self.assertIn('/handoff needs python3',self.invoke('plan',client))
        # One that cannot start at all, such as a leftover script with a missing interpreter.
        for text in ('#!/nowhere/python\n',''):
            fake.write_text(text)
            self.assertIn('/handoff needs python3',self.invoke('plan','claude'))
        self.assertNotIn('needs python3',self.invoke('plan','shared'))

    def test_unsuitable_node_is_not_blamed_on_the_users_files(self):
        old=self.root/'old.cjs'
        old.write_text('delete globalThis.structuredClone\n')
        self.env['NODE_OPTIONS']=f'--require {old}'
        output=self.invoke('plan','codex')
        self.assertIn('could not be checked in advance',output)
        self.assertNotIn('Before installing',output)

    def test_interrupt_lets_a_codex_change_finish(self):
        script="import portable,sys; portable.finish(['sh','-c','echo started; sleep 1; echo done >done'],cwd=sys.argv[1])"
        proc=subprocess.Popen([sys.executable,'-B','-c',script,self.root],cwd=ROOT,stdout=subprocess.PIPE,
                              text=True,start_new_session=True)
        self.assertEqual(proc.stdout.readline(),'started\n')
        os.killpg(proc.pid,signal.SIGINT)
        proc.wait(10)
        proc.stdout.close()
        self.assertEqual((self.root/'done').read_text(),'done\n')

    def test_unfinished_claude_command_is_explained(self):
        # npm 12 skips install scripts by default, which leaves a text file in place of the program.
        fake=self.root/'bin/claude'
        fake.parent.mkdir()
        fake.write_text('echo "Error: claude native binary not installed." >&2\n')
        fake.chmod(0o755)
        self.env['PATH']=f'{fake.parent}:{self.env["PATH"]}'
        proc=subprocess.run([sys.executable,'-I','-B',self.exe,'install','claude'],env=self.env,cwd=self.root,text=True,capture_output=True)
        self.assertEqual(proc.returncode,1)
        self.assertIn('is not a working program',proc.stderr)
        self.assertIn(str(fake),proc.stderr)
        fake.unlink()
        if shutil.which('claude'):
            self.invoke('install','claude')
            self.invoke('rollback','claude')

    def test_unsupported_system_is_explained(self):
        import portable
        result=subprocess.CompletedProcess([],0,json.dumps([dict(message='unsupported v1 platform: linux-arm64')]),'')
        with patch.object(portable,'codex_setup',lambda *a:contextlib.nullcontext((self.root,{},self.root))), \
                patch('subprocess.run',return_value=result):
            problems=portable.codex_problems(self.home,{},False)
        self.assertEqual(len(problems),1)
        self.assertIn('x64 Linux',problems[0])
        self.assertIn('install claude',problems[0])

    def test_intel_node_on_apple_silicon_does_not_block(self):
        import portable
        result=subprocess.CompletedProcess([],0,json.dumps([dict(message='unsupported v1 platform: darwin-x64')]),'')
        for machine,blocked in (('arm64',0),('x86_64',1)):
            with self.subTest(machine=machine), contextlib.redirect_stdout(io.StringIO()) as output, \
                    patch.object(portable,'codex_setup',lambda *a:contextlib.nullcontext((self.root,{},self.root))), \
                    patch('subprocess.run',return_value=result), \
                    patch('os.uname',return_value=os.uname_result(('Darwin','mac','25','25',machine))):
                self.assertEqual(len(portable.codex_problems(self.home,{},False)),blocked)
            self.assertEqual('could not be checked' in output.getvalue(),not blocked)

    def test_leftover_codex_lock_stops_before_the_download(self):
        lock=self.home/'.codex/.codex-setup/lifecycle.lock'
        lock.mkdir(parents=True)
        self.assertIn(str(lock),self.invoke('plan','codex'))
        self.invoke('install','codex',fail=True)
        self.assertEqual([p.name for p in self.home.iterdir()],['.codex'])
        (lock.parent/'state.json').write_text(json.dumps(dict(releaseManifestSha256='x',resources=[dict(targetRoot='local_bin',target='codex')])))
        proc=subprocess.run([sys.executable,'-I','-B',self.exe,'repair-launcher','codex'],env=self.env,cwd=self.root,text=True,capture_output=True)
        self.assertIn(str(lock),proc.stderr)

    def test_outdated_codex_install_is_checked_before_an_update(self):
        codex=self.home/'.codex'
        (codex/'.codex-setup').mkdir(parents=True)
        state=codex/'.codex-setup/state.json'
        state.write_text(json.dumps(dict(releaseManifestSha256='old',resources=[dict(targetRoot='local_bin',target='codex')])))
        output=self.invoke('plan','both')
        self.assertIn('to be updated',output)
        self.assertIn('managed state is missing or has an unsupported schema',output)
        before=state.read_bytes()
        self.invoke('install','both',fail=True)
        self.assertFalse((self.home/'.local/share/agent-workflows').exists())
        self.assertEqual(state.read_bytes(),before)
        self.invoke('doctor','codex',fail=True)

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_newer_file_updates_claude_in_place(self):
        from portable_build import package
        older=self.root/'older.pyz'
        shutil.copyfile(package('economy'),older)
        settings=self.home/'.claude/settings.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps(dict(statusLine=dict(type='command',command='echo mine'),model='opus')))
        newer,self.exe=self.exe,older
        self.invoke('install','claude')
        first=json.loads(settings.read_text())
        self.exe=newer
        self.invoke('install','claude')
        self.invoke('doctor','claude')
        second=json.loads(settings.read_text())
        self.assertNotEqual(first['statusLine'],second['statusLine'])
        self.assertTrue(second['enabledPlugins']['dev-setup@workflow-preview'])
        self.invoke('rollback','claude')
        after=json.loads(settings.read_text())
        self.assertEqual(after['statusLine']['command'],'echo mine')
        self.assertFalse(after['enabledPlugins']['dev-setup@workflow-preview'])
        self.assertEqual(list(self.home.glob('.claude/skills/handoff')),[])

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_newer_file_finishes_an_interrupted_claude_update(self):
        from portable_build import package
        import portable
        newer=self.exe
        self.exe=self.root/'older.pyz'
        shutil.copyfile(package('economy'),self.exe)
        self.invoke('install','claude')
        local=self.home/'.local/share/agent-workflows/.local'
        state=next(local.glob('claude-*.json'))
        # Retiring the older version was killed after disabling its plugin.
        record=json.loads(state.read_text())
        portable.save_record(state,state.stem.removeprefix('claude-'),record,record,'rolling-back')
        subprocess.run(['claude','plugin','disable','dev-setup@workflow-preview','--scope','user'],
                       env=self.env,cwd=self.root,check=True,capture_output=True)
        self.exe=newer
        self.invoke('install','claude')
        self.invoke('doctor','claude')
        self.invoke('rollback','claude')
        self.assertNotIn('statusLine',json.loads((self.home/'.claude/settings.json').read_text()))

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_a_replaced_status_line_is_kept(self):
        from portable_build import package
        settings=self.home/'.claude/settings.json'
        mine=dict(type='command',command='echo chosen later')
        def choose(value):
            data=json.loads(settings.read_text())
            data.pop('statusLine')
            settings.write_text(json.dumps({**data,**({'statusLine':value} if value else {})}))
        newer,self.exe=self.exe,self.root/'older.pyz'
        shutil.copyfile(package('economy'),self.exe)
        self.invoke('install','claude')
        choose(mine)
        self.exe=newer
        self.invoke('install','claude')
        self.assertIn('echo chosen later',json.loads(settings.read_text())['statusLine']['command'])
        self.invoke('doctor','claude')
        self.invoke('rollback','claude')
        self.assertEqual(json.loads(settings.read_text())['statusLine'],mine)
        self.invoke('install','claude')
        choose(None)
        self.invoke('rollback','claude')
        after=json.loads(settings.read_text())
        self.assertNotIn('statusLine',after)
        self.assertFalse(after['enabledPlugins']['dev-setup@workflow-preview'])

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_unfinished_version_can_be_installed_after_another_one(self):
        import portable
        from portable_build import package
        newer,older=self.exe,self.root/'older.pyz'
        shutil.copyfile(package('economy'),older)
        local=self.home/'.local/share/agent-workflows/.local'
        for phase in ('installing','rolling-back'):
            with self.subTest(phase=phase):
                self.exe=newer
                self.invoke('install','claude')
                with zipfile.ZipFile(newer) as archive:
                    sha=json.loads(archive.read('plan.json'))['lock']['claude']
                self.invoke('rollback','claude')
                self.exe=older
                self.invoke('install','claude')
                # The newer version's first attempt had stopped before it was registered.
                state=local/f'claude-{sha}.json'
                record=json.loads(state.read_text())
                portable.save_record(state,sha,record,{**record,'registering':True},phase)
                self.exe=newer
                self.invoke('install','claude')
                self.invoke('doctor','claude')
                self.invoke('rollback','claude')
                self.assertNotIn('statusLine',json.loads((self.home/'.claude/settings.json').read_text()))

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_edited_wrapper_during_an_unfinished_switch_is_explained(self):
        import portable
        settings=self.home/'.claude/settings.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps(dict(statusLine=dict(type='command',command='echo mine'))))
        self.invoke('install','claude')
        state=next((self.home/'.local/share/agent-workflows/.local').glob('claude-*.json'))
        record=json.loads(state.read_text())
        portable.save_record(state,state.stem.removeprefix('claude-'),record,record,'rolling-back')
        data=json.loads(settings.read_text())
        data['statusLine']['command']+=' '
        settings.write_text(json.dumps(data))
        for action in ('rollback','install'):
            proc=subprocess.run([sys.executable,'-I','-B',self.exe,action,'claude'],env=self.env,cwd=self.root,text=True,capture_output=True)
            self.assertIn('replace the whole status line with your own',proc.stderr)

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_status_line_changed_during_an_unfinished_switch(self):
        import portable
        settings=self.home/'.claude/settings.json'
        settings.parent.mkdir()
        local=self.home/'.local/share/agent-workflows/.local'
        def choose(command):
            data=json.loads(settings.read_text()) if settings.exists() else {}
            settings.write_text(json.dumps({**data,'statusLine':dict(type='command',command=command)}))
        choose('echo first')
        for phase in ('installing','rolling-back'):
            for action in ('install','rollback'):
                with self.subTest(phase=phase,action=action):
                    self.invoke('install','claude')
                    state=next(local.glob('claude-*.json'))
                    record=json.loads(state.read_text())
                    portable.save_record(state,state.stem.removeprefix('claude-'),record,record,phase)
                    choose(f'echo {phase} {action}')
                    self.invoke(action,'claude')
                    if action=='install':
                        self.invoke('doctor','claude')
                        self.invoke('rollback','claude')
                    self.assertEqual(json.loads(settings.read_text())['statusLine']['command'],f'echo {phase} {action}')

    @unittest.skipUnless(shutil.which('claude'),'requires Claude CLI')
    def test_status_line_field_dropped_by_claude(self):
        # The Claude CLI removes status line fields it does not know when it saves settings.
        settings=self.home/'.claude/settings.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps(dict(statusLine=dict(type='command',command='echo mine',description='d'))))
        first=subprocess.run([sys.executable,'-I','-B',self.exe,'install','claude'],env=self.env,cwd=self.root,text=True,capture_output=True)
        if first.returncode:
            self.assertIn('Run the same command again',first.stderr)
            self.invoke('install','claude')
        self.invoke('doctor','claude')
        self.invoke('rollback','claude')
        self.assertEqual(json.loads(settings.read_text())['statusLine']['command'],'echo mine')

    def test_newer_file_updates_codex_in_place(self):
        self.toolchain()
        from portable_build import package
        older=self.root/'older.pyz'
        shutil.copyfile(package('economy'),older)
        launcher=self.home/'.local/bin/codex'
        role=self.home/'.codex/agents/reviewer.toml'
        newer,self.exe=self.exe,older
        self.invoke('install','codex')
        before=role.read_text()
        self.assertIn('gpt-6.2-sol',before)
        self.exe=newer
        self.assertIn('to be updated',self.invoke('plan','codex'))
        role.write_text(before+'# mine')
        self.assertIn('reviewer.toml',self.invoke('plan','codex'))
        self.invoke('install','codex',fail=True)
        self.assertEqual(role.read_text(),before+'# mine')
        role.write_text(before)
        config=self.home/'.codex/config.toml'
        original=config.read_text()
        config.write_text(original.replace('model = "gpt-6.2-sol"','model = "gpt-6"',1))
        self.assertNotEqual(config.read_text(),original)
        self.assertIn('Set these back, then run install again: model = "gpt-6.2-sol"',self.invoke('plan','codex'))
        config.write_text(original)
        self.invoke('install','codex')
        self.invoke('doctor','codex')
        self.assertIn('gpt-6.3-astra',role.read_text())
        self.invoke('rollback','codex')
        self.assertEqual(role.read_text(),before)
        self.exe=older
        self.invoke('doctor','codex')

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
        self.assertNotIn('[dry-run]',self.invoke('install','both'))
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
        # Like an older codex-setup installation, there is no shared runtime yet.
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
        self.assertFalse((self.home/'.local/share/agent-workflows').exists())
        self.invoke('install','codex')
        self.invoke('doctor','codex')
        self.invoke('rollback','codex')
        self.assertEqual(os.readlink(launcher),'standalone')

    def test_launcher_repair_without_an_earlier_codex(self):
        self.toolchain()
        from portable_build import package
        newer,self.exe=self.exe,self.root/'older.pyz'
        shutil.copyfile(package('economy'),self.exe)
        self.invoke('install','codex')
        launcher=self.home/'.local/bin/codex'
        expected=launcher.read_bytes()
        for action in ('check-launcher','repair-launcher'):
            self.assertIn('already in place',self.invoke(action,'codex'))
        launcher.unlink()
        launcher.symlink_to('standalone')
        self.exe=newer
        self.assertIn('Remove that link',self.invoke('plan','codex'))
        self.invoke('repair-launcher','codex',fail=True)
        self.assertEqual(os.readlink(launcher),'standalone')
        launcher.unlink()
        self.assertIn('repair-launcher codex',self.invoke('plan','codex'))
        self.invoke('repair-launcher','codex')
        self.assertEqual(launcher.read_bytes(),expected)
        self.invoke('install','codex')
        self.invoke('rollback','codex')
        self.exe=self.root/'older.pyz'
        self.invoke('rollback','codex')
        self.assertFalse(launcher.exists())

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
