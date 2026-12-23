"""Run the personal command installer and handoff helper in disposable homes."""
import json
import io
import os
from pathlib import Path
import subprocess
import hashlib
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from bundle import ROOT,build,payload


class HandoffCommand(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()/'test home'
        self.env=dict(HOME=str(self.home),PATH=os.environ['PATH'])
        self.runtime=self.home/'.local/share/agent-workflows'
        self.runtime.mkdir(parents=True)
        self.repo=self.home/'target repo'
        for root in (self.repo,self.runtime):
            subprocess.run(['git','init','-q',root],check=True,env=self.env)
            (root/'.gitignore').write_text('.local/\n.agent/local/\n')
        self.helper=build(payload(),self.runtime)/'handoff.py'
        self.codex=self.home/'.agents/skills/handoff/SKILL.md'
        self.claude=self.home/'.claude/skills/handoff/SKILL.md'
        self.gemini=self.home/'.gemini/commands/handoff.toml'

    def invoke(self,action,ok=True,*,umask=-1):
        p=subprocess.run([sys.executable,'-B',ROOT/'install_handoff.py',action],
                         cwd=self.repo,env=self.env,text=True,capture_output=True,umask=umask)
        self.assertEqual(p.returncode==0,ok,p.stderr)
        return p

    def test_install_preserves_owner_access_under_restrictive_umask(self):
        writer=self.codex.parent/'scripts/pause.py'
        agent=self.codex.parent/'agents/openai.yaml'
        paths=(self.codex,self.claude,self.gemini,writer,agent)
        for path in paths:
            path.parent.mkdir(parents=True,exist_ok=True)
        self.invoke('install',umask=0o400)
        self.invoke('check')
        for path in paths:
            self.assertEqual(path.stat().st_mode & 0o777,0o600)

    @unittest.skipUnless(hasattr(os,'O_PATH') or hasattr(os,'O_SEARCH'),'opening an unreadable directory needs O_PATH or O_SEARCH')
    def test_install_and_upgrade_only_require_search_on_ancestors(self):
        parent=self.gemini.parent
        parent.mkdir(parents=True)
        self.addCleanup(parent.chmod,0o700)
        parent.chmod(0o300)
        expected=self.previous_commands()
        self.invoke('upgrade',umask=0o400)
        self.invoke('check')
        self.assertEqual(self.gemini.read_bytes(),expected[self.gemini])
        self.assertEqual(parent.stat().st_mode & 0o777,0o300)

    def previous_commands(self):
        self.invoke('install')
        # Reproduce the last recovery writer bound to its original Balanced bundle.
        previous=b'7b2c7821a926f1855d1032b54f3fa1f94ab7311a3a1da50b431f2db0a329de21'
        paths=(self.codex.parent/'scripts/pause.py',self.codex,self.claude,self.gemini)
        expected={path:path.read_bytes() for path in paths}
        for path,data in expected.items():
            prior=data.replace(self.helper.parent.name.encode(),previous)
            self.assertNotEqual(prior,data)
            path.write_bytes(prior)
        return expected

    def test_upgrade_preserves_the_previous_commands_and_retries(self):
        expected=self.previous_commands()
        originals={path:path.read_bytes() for path in expected}
        self.assertEqual(self.invoke('plan').stdout.count('Upgrade available'),4)
        self.invoke('install',ok=False)
        self.invoke('check',ok=False)
        self.assertEqual({p:p.read_bytes() for p in expected},originals)
        self.codex.write_bytes(expected[self.codex])
        self.gemini.unlink()
        self.invoke('upgrade')
        self.invoke('check')
        self.invoke('upgrade')
        self.assertEqual({p:p.read_bytes() for p in expected},expected)
        backups=list(self.home.rglob('.handoff-backup-*/previous'))
        self.assertEqual(len(backups),2)
        self.assertEqual({p.read_bytes() for p in backups},
                         {originals[self.claude],originals[self.codex.parent/'scripts/pause.py']})
        self.assertEqual(self.pause('updated')['status'],'matched')

    def test_upgrade_preflights_personal_changes_and_links(self):
        self.previous_commands()
        writer=self.codex.parent/'scripts/pause.py'
        old=writer.read_bytes()
        personal=self.home/'personal'
        self.gemini.rename(personal)
        for link in (self.gemini.hardlink_to,self.gemini.symlink_to):
            link(personal)
            self.invoke('upgrade',ok=False)
            self.assertEqual(writer.read_bytes(),old)
            self.gemini.unlink()
        self.gemini.write_text('my changes')
        self.invoke('upgrade',ok=False)
        self.assertEqual(self.gemini.read_text(),'my changes')
        self.assertEqual(writer.read_bytes(),old)
        self.assertFalse(list(self.home.rglob('.handoff-backup-*')))

    def test_upgrade_preserves_edits_after_preflight(self):
        from install_handoff import main
        expected=self.previous_commands()
        writer=self.codex.parent/'scripts/pause.py'
        old=writer.read_bytes()
        self.enterContext(patch.dict(os.environ,self.env))
        self.enterContext(patch('sys.argv',['install_handoff.py','upgrade']))
        self.enterContext(patch('sys.stdout',new=io.StringIO()))
        rename=os.rename
        def edit(*args,**kwargs):
            writer.write_bytes(b'late edit')
            return rename(*args,**kwargs)
        with patch('os.rename',side_effect=edit):
            with self.assertRaisesRegex(ValueError,'Command changed'):
                main()
        self.assertEqual(writer.read_bytes(),b'late edit')
        writer.write_bytes(old)
        def competing(*args,**kwargs):
            rename(*args,**kwargs)
            writer.write_bytes(b'competing')
        with patch('os.rename',side_effect=competing):
            with self.assertRaises(FileExistsError):
                main()
        self.assertEqual(writer.read_bytes(),b'competing')
        self.assertEqual([p.read_bytes() for p in writer.parent.glob('.handoff-backup-*/previous')],[old])
        self.assertNotEqual(self.codex.read_bytes(),expected[self.codex])

    def test_commands_use_one_transition_and_report_agent_changes(self):
        self.invoke('plan')
        self.assertFalse(self.codex.exists())
        self.invoke('install')
        self.invoke('install')
        self.invoke('check')
        body=self.codex.read_text().split('\n---\n',1)[1]
        self.assertEqual(self.claude.read_text().split('\n---\n',1)[1],body)
        self.assertEqual(tomllib.loads(self.gemini.read_text())['prompt'],body)
        self.assertIn(str(self.helper).replace(str(self.home),'$HOME'),body)
        note=self.repo/'.agent/local/handoffs/pause.md'
        note.parent.mkdir(parents=True)
        def capture(agent_args):
            p=subprocess.run([sys.executable,'-B',self.helper,'capture',note.relative_to(self.repo),
                              '--claude-transition',*agent_args],cwd=self.repo,env=self.env,
                             text=True,capture_output=True,check=True)
            d=json.loads(p.stdout)
            self.assertEqual(d['status'],'matched')
            self.assertTrue(Path(d['prompt_path']).is_absolute())
            return d['id'],Path(d['prompt_path']).read_text()
        note.write_text('Worker running')
        old,prompt=capture(['--running-agent','worker-1'])
        self.assertIn('worker-1',prompt)
        self.assertIn('Unknown',capture([])[1])
        note.write_text('Results collected')
        new,prompt=capture(['--no-running-agents'])
        self.assertIn('None reported',prompt)
        for key,status in [(old,'stale'),(new,'matched')]:
            p=subprocess.run([sys.executable,'-B',self.helper,'resume',key],cwd=self.repo,
                             env=self.env,text=True,capture_output=True)
            self.assertEqual(json.loads(p.stdout)['status'],status)

    def pause(self,text,*args,ok=True):
        script=self.codex.parent/'scripts/pause.py'
        p=subprocess.run([sys.executable,'-I','-B',script,'.agent/local/handoffs/current.md',*args],
                         cwd=self.repo,env=self.env,input=text,text=True,capture_output=True)
        self.assertEqual(p.returncode==0,ok,p.stderr)
        return json.loads(p.stdout) if ok else p.stderr

    def test_prompt_alone_resumes_without_a_skill_and_detects_late_results(self):
        self.invoke('install')
        self.assertIn('scripts/pause.py',self.codex.read_text())
        note=self.repo/'.agent/local/handoffs/current.md'
        paused=self.pause('working','--running-agent','search-2')
        prompt=Path(paused['prompt_path']).read_text()
        self.assertIn('search-2',prompt)
        resume=next(line for line in prompt.splitlines() if line.startswith('python3 '))
        def check(status):
            p=subprocess.run(['sh','-c',resume],cwd=self.repo,env=self.env,text=True,capture_output=True)
            result=json.loads(p.stdout)
            self.assertEqual(result['status'],status)
            self.assertEqual(self.repo/result['note'],note)
        check('matched')
        self.assertEqual(note.stat().st_mode & 0o777,0o600)
        self.pause('unrelated',ok=False)
        self.pause('unrelated','--replace','0'*64,ok=False)
        self.assertEqual(note.read_text(),'working')
        done=self.pause('finished','--replace',hashlib.sha256(b'working').hexdigest(),
                        '--no-running-agents')
        self.assertIn('None reported',Path(done['prompt_path']).read_text())
        self.assertEqual(note.read_text(),'finished')
        check('stale')

    def test_refresh_failure_restores_the_last_resumable_note(self):
        self.invoke('install')
        prior=self.pause('working')
        note=self.repo/'.agent/local/handoffs/current.md'
        ignore=self.runtime/'.gitignore'
        original=ignore.read_bytes()
        ignore.write_bytes(b'')
        self.assertIn('Local index must be ignored',
                      self.pause('new','--replace',prior['note_sha256'],ok=False))
        ignore.write_bytes(original)
        self.assertEqual(note.read_text(),'working')
        result=subprocess.run([sys.executable,'-B',self.helper,'resume',prior['id']],
                              cwd=self.repo,env=self.env,text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(result.stdout)['status'],'matched')
        refreshed=self.pause('new','--replace',prior['note_sha256'])
        backup=self.repo/refreshed['backup_path']
        self.assertEqual(backup.read_text(),'working')
        self.assertEqual(backup.parent.stat().st_mode & 0o777,0o700)

    def test_refresh_preserves_an_edit_after_digest_check(self):
        from skills.handoff.scripts import pause
        name='.agent/local/handoffs/current.md'
        note=self.repo/name
        note.parent.mkdir(parents=True)
        note.write_bytes(b'old')
        digest=hashlib.file_digest
        def edit_after_read(stream,algorithm):
            result=digest(stream,algorithm)
            if note.exists() and note.read_bytes()==b'old':
                note.write_bytes(b'editor')
            return result
        with patch('sys.stderr',new=io.StringIO()), patch.object(hashlib,'file_digest',side_effect=edit_after_read):
            with self.assertRaisesRegex(ValueError,'Note changed'):
                with pause.save(self.repo,name,b'new',hashlib.sha256(b'old').hexdigest()):
                    self.fail('Published over an edit')
        self.assertEqual(note.read_bytes(),b'editor')
        self.assertEqual(note.stat().st_nlink,1)

    def test_refresh_keeps_competing_creations_and_failed_attempts(self):
        from skills.handoff.scripts import pause
        name='.agent/local/handoffs/current.md'
        note=self.repo/name
        note.parent.mkdir(parents=True)
        note.write_bytes(b'old')
        prior=hashlib.sha256(b'old').hexdigest()
        self.enterContext(patch('sys.stderr',new=io.StringIO()))
        with self.assertRaisesRegex(ValueError,'Note changed'):
            with pause.save(self.repo,name,b'new',prior) as backup:
                note.write_bytes(b'editor')
                raise ValueError('capture failed')
        self.assertEqual(note.read_bytes(),b'editor')
        self.assertEqual((self.repo/backup).read_bytes(),b'old')
        write=pause.write_private
        def recreate(*args):
            with note.open('xb') as stream:
                stream.write(b'competing')
            return write(*args)
        with patch.object(pause,'write_private',side_effect=recreate):
            with self.assertRaises(FileExistsError):
                with pause.save(self.repo,name,b'new',hashlib.sha256(b'editor').hexdigest()):
                    self.fail('Published over competing creation')
        self.assertEqual(note.read_bytes(),b'competing')
        self.assertEqual({p.read_bytes() for p in note.parent.glob('.pause-*/previous.md')},
                         {b'old',b'editor'})

    def test_refresh_requires_ignored_recovery_files(self):
        self.invoke('install')
        (self.repo/'.gitignore').write_text('.agent/local/handoffs/current.md\n')
        prior=self.pause('old')
        self.pause('new','--replace',prior['note_sha256'],ok=False)
        note=self.repo/'.agent/local/handoffs/current.md'
        self.assertEqual(note.read_text(),'old')
        self.assertEqual(list(note.parent.iterdir()),[note])

    def test_writer_refuses_linked_leaves_parents_and_unignored_notes(self):
        self.invoke('install')
        note=self.repo/'.agent/local/handoffs/current.md'
        self.assertTrue((self.codex.parent/'scripts/pause.py').is_file())
        outside=self.home/'sentinel'
        outside.write_text('personal')
        args=['--replace',hashlib.sha256(outside.read_bytes()).hexdigest()]
        note.parent.mkdir(parents=True)
        for link in (note.symlink_to,note.hardlink_to):
            link(outside)
            self.assertIn('Unsafe existing note',self.pause('overwrite',*args,ok=False))
            self.assertEqual(outside.read_text(),'personal')
            note.unlink()
        note.parent.rmdir()
        note.parent.symlink_to(self.home)
        self.pause('overwrite',ok=False)
        self.assertFalse((self.home/'current.md').exists())
        note.parent.unlink()
        (self.repo/'.gitignore').write_text('')
        self.pause('not private',ok=False)
        self.assertFalse(note.exists())

    def test_refuses_existing_alias_before_writing_any_commands(self):
        alias=self.home/'.claude/commands/handoff.md'
        alias.parent.mkdir(parents=True)
        alias.write_text('personal')
        self.invoke('install',ok=False)
        self.assertFalse(self.codex.exists())
        self.assertEqual(alias.read_text(),'personal')

    def test_missing_leaf_under_link_is_rejected_before_any_write(self):
        other=self.home/'other'
        other.mkdir()
        (self.home/'.gemini').symlink_to(other)
        self.invoke('install',ok=False)
        self.assertFalse(self.codex.exists())
        self.assertEqual(list(other.iterdir()),[])

    def test_refuses_to_overwrite_personal_command(self):
        self.gemini.parent.mkdir(parents=True)
        self.gemini.write_text('user command')
        self.invoke('install',ok=False)
        self.assertFalse(self.codex.exists())
        self.assertEqual(self.gemini.read_text(),'user command')
