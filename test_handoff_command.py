"""Run the personal command installer and handoff helper in disposable homes."""
import json
import os
from pathlib import Path
import subprocess
import hashlib
import sys
import tempfile
import tomllib
import unittest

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

    def invoke(self,action,ok=True):
        p=subprocess.run([sys.executable,'-B',ROOT/'install_handoff.py',action],
                         cwd=self.repo,env=self.env,text=True,capture_output=True)
        self.assertEqual(p.returncode==0,ok,p.stderr)
        return p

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
