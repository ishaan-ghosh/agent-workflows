import json
import os
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest

from adapters import marketplace, status_line
from bundle import ROOT,build,payload
from handoff import capture,store,transition_prompt,verify


class Transition(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve()
        self.env={'HOME':str(self.home),'PATH':os.environ['PATH']}
        self.root=self.home/'.local/share/agent-workflows'
        subprocess.run(['git','init','-q',self.root],check=True)
        (self.root/'.gitignore').write_text('.local/\n')
        self.release=build(payload(),self.root)
        self.helper=ROOT/'claude_notify.mjs'

    def sample(self,used,session='session'):
        existing=dict(type='command',command='cat',refreshInterval=5)
        candidate=status_line(self.release,existing)
        self.assertEqual(candidate['refreshInterval'],5)
        with self.assertRaises(ValueError):
            status_line(self.release,candidate)
        data=json.dumps(dict(session_id=session,context_window=dict(used_percentage=used),
                             rate_limits=dict(five_hour=dict(used_percentage=99)),secret='never-store'))
        self.assertEqual(subprocess.check_output(['sh','-c',candidate['command']],
                         input=data,text=True,env=self.env),data)

    def notify(self,**extra):
        event={'session_id':'session','hook_event_name':'PostToolUse',**extra}
        return subprocess.check_output(['node',self.helper,'notify'],
                         input=json.dumps(event),text=True,env=self.env)

    def test_once_per_main_session(self):
        for used in [None,29.99,101]:
            self.sample(used)
            self.assertEqual(self.notify(),'')
        self.sample(30)
        self.assertEqual(self.notify(agent_id='child'),'')
        self.assertEqual(self.notify(session_id='other'),'')
        self.assertEqual(self.notify(hook_event_name='Stop'),'')
        self.assertIn('--claude-transition',self.notify())
        self.sample(45)
        self.assertEqual(self.notify(),'')
        for file in (self.home/'.agent-workflows-context').iterdir():
            self.assertNotIn('never-store',file.read_text())

    def test_stale_sample(self):
        self.sample(32)
        for file in (self.home/'.agent-workflows-context').iterdir():
            os.utime(file,(1,1))
        self.assertEqual(self.notify(),'')
        self.sample(33)
        self.assertIn('33%',self.notify(hook_event_name='UserPromptSubmit'))

    def test_cached_hook_retries_failed_delivery(self):
        dest=self.home/'market'
        marketplace(self.release,dest)
        self.helper=dest/'plugin/hooks/scripts/context.mjs'
        self.sample(30)
        reader,writer=os.pipe()
        os.close(reader)
        with os.fdopen(writer,'wb') as broken:
            result=subprocess.run(['node',self.helper,'notify'],stdout=broken,stderr=subprocess.PIPE,
                input=json.dumps(dict(session_id='session',hook_event_name='PostToolUse')),
                env=self.env,text=True)
        self.assertIn('--claude-transition',self.notify(hook_event_name='UserPromptSubmit'))
        self.assertEqual(self.notify(),'')
        self.assertEqual(result.returncode,0)

    def test_return_refresh(self):
        note='.local/note.md'
        directory=self.root/'.local/records'
        def save(text,agents):
            (self.root/note).write_text(text)
            record=capture(self.root,note,[])
            key=store(record,directory)
            return record,Path(transition_prompt(record,key,agents,directory))
        a,old=save('waiting',['worker-2'])
        b,new=save('returned',[])
        self.assertIn('worker-2',old.read_text())
        self.assertIn('None reported',new.read_text())
        self.assertIn('digest',verify(self.root,a))
        self.assertEqual(verify(self.root,b),[])
        self.assertEqual(new.stat().st_mode & 0o777,0o600)
        self.assertIn('Unknown',save('uncertain',None)[1].read_text())
        with self.assertRaises(ValueError):
            save('invalid',['bad\nagent'])

    def test_balanced_codex_splits_judgment_implementation_and_collection(self):
        files=payload('balanced')
        models={Path(p).stem:tomllib.loads(raw.decode())['model'] for p,raw in files.items()
                if p.startswith('codex/agents/')}
        astra,sol='gpt-6.3-astra','gpt-6.2-sol'
        self.assertEqual(models,dict(reviewer=astra,audit_verifier=astra,final_reviewer=astra,
                                     complex_worker=sol,mechanical_worker=sol,
                                     web_researcher=sol,github_researcher=sol,repo_explorer='gpt-6-luna'))
        routes=json.loads(files['routes.json'])
        self.assertEqual((routes['codex']['parent'],routes['codex']['planning']),(astra,astra))
        self.assertEqual(routes['claude']['worker'],'sonnet')
        self.assertEqual(json.loads(payload('economy')['routes.json'])['codex']['worker'],'gpt-6.2-sol')

    def test_profiles(self):
        for profile in ['economy','balanced','thorough']:
            files=payload(profile)
            routes=json.loads(files['routes.json'])
            self.assertEqual(routes['profile'],profile)
            self.assertFalse(any('context.mjs' in path for path in files if path.startswith('codex/')))
            for role,task in [('final_reviewer','gate'),('reviewer','review'),('complex_worker','complex'),
                              ('repo_explorer','collection'),('mechanical_worker','worker')]:
                data=tomllib.loads(files['codex/agents/'+role+'.toml'].decode())
                self.assertEqual(data['name'],role)
                self.assertEqual(data['model'],routes['codex'][task])
            self.assertIn(('model: '+routes['claude']['worker']).encode(),files['claude/agents/worker.md'])
