import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from bundle import ROOT,CAT,CLIENTS,SHARED,build,payload,verify
from preview import select,current
from bundle import render


class PackageTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        subprocess.run(['git','init','-q',self.root],check=True)
        (self.root/'.gitignore').write_text('.local/\n')
        self.files=payload()
        self.first=build(self.files,self.root)

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned sibling repositories')
    def test_upgrade_inputs(self):
        from claude_upgrade import fixture
        for upstream in (False,True):
            with self.subTest(upstream=upstream):
                market=self.root/str(upstream)
                fixture(self.first,market,upstream)
                self.assertTrue((market/'candidate-status.json').is_file())
                for phase,engine in [('before',market/'original/skills/audit-flow'),
                                     ('after',self.first/'audit/core/legacy')]:
                    subprocess.run(['node',ROOT/'audit_upgrade.fixture.mjs',phase,engine],
                                   cwd=market,check=True,env={'HOME':str(market),'PATH':os.environ['PATH']})

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned sibling repositories')
    def test_native_sources(self):
        manifest=json.loads((CAT/'manifest.json').read_text())
        for client,repo,prefix,skip in [('claude','claude-code-setup','skills/','audit-flow/'),
                                        ('codex','codex-setup','payload/skills/','codex-audit-flow/')]:
            def git(*args):
                return subprocess.check_output(['git','-C',ROOT.parent/repo,*args])
            rev=manifest['pins'][repo]
            paths=git('ls-tree','-r','--name-only','-z',rev,prefix).decode().split('\0')[:-1]
            keys=[p for p in paths if not p.startswith(prefix+skip) and not p.endswith('LICENSE')]
            self.assertEqual(len(keys),23)
            i=CLIENTS.index(client)
            baseline={row[('source','codex')[i]]:render(row)[i] for row in manifest['files']}
            for p in keys:
                self.assertEqual(baseline[p.removeprefix(prefix)],git('show',rev+':'+p))

    def test_dispatch(self):
        for name,model in [('worker','sonnet'),('reviewer','sonnet'),('audit-verifier','opus'),
                           ('repo-explorer','haiku')]:
            self.assertIn(f'\nmodel: {model}\n'.encode(),self.files[f'claude/agents/{name}.md'])
        for path,data in self.files.items():
            if path.startswith('codex/skills/'):
                self.assertNotRegex(data,rb'\b(Astra|Sol|Luna)\b')
            if path.startswith('claude/skills/'):
                self.assertNotIn(b'pinned to opus',data)
        plans=self.files['claude/skills/writing-plans/SKILL.md']
        self.assertEqual(plans.count(b'with `model: "opus"` on the whole branch'),2)

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned setup')
    def test_adapter_lock(self):
        from adapters import marketplace, codex_source, upgrade, check_candidate
        market=self.root/'market'
        marketplace(self.first,market)
        check_candidate(self.first,'claude',market)
        (market/'plugin/hooks/hooks.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'adapter output drift'):
            check_candidate(self.first,'claude',market)
        repo=self.root/'codex'
        codex_source(repo)
        upgrade(self.first,repo)
        check_candidate(self.first,'codex',repo)
        (repo/'payload/agents/final_reviewer.toml').write_text('changed')
        with self.assertRaisesRegex(ValueError,'source drift'):
            check_candidate(self.first,'codex',repo)

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned setup')
    def test_upstream_claude(self):
        from adapters import marketplace
        marketplace(self.first,self.root/'market')
        plugin=self.root/'market/plugin'
        metadata=json.loads((plugin/'.claude-plugin/plugin.json').read_text())
        self.assertNotIn('email',metadata['author'])
        self.assertEqual(len(list((plugin/'agents').glob('*.md'))),7)
        catalog=json.loads((plugin/".claude-plugin/marketplace.json").read_text())
        self.assertEqual(catalog["name"],"claude-code-setup")
        self.assertEqual([(p["name"],p["source"]) for p in catalog["plugins"]],[("dev-setup","./")])
        for role in (plugin/"agents").glob("*.md"):
            self.assertNotIn("audit-flow",role.read_text())
        self.assertIn('model: opus',(plugin/'agents/adversarial-reviewer.md').read_text())
        critic=(plugin/'agents/adversarial-reviewer.md').read_text()
        self.assertIn('critique of the initial review',critic)
        self.assertIn('primary-initial.md',critic)
        self.assertIn('peer-review.md',critic)
        self.assertNotIn('blind peer and final-diff stages',critic)
        verifier=(plugin/'agents/audit-verifier.md').read_text()
        self.assertIn('dev-setup:adversarial-reviewer only for the critique',verifier)
        self.assertIn('dev-setup:reviewer for primary, blind peer and final',verifier)
        self.assertNotIn('adversarial-reviewer for blind peer',verifier)
        header,body=(plugin/'agents/reviewer.md').read_text().split('\n---\n',1)
        self.assertIn('dev-setup:adversarial-reviewer only to critique recorded initial reports',header)
        self.assertIn('Use separate sessions for primary, blind peer and independent final review.',body)
        self.assertNotIn('dev-setup:adversarial-reviewer',body)
        for name in ('brainstorming/spec-document-reviewer-prompt.md',
                     'writing-plans/plan-document-reviewer-prompt.md','writing-plans/SKILL.md'):
            text=(plugin/'skills'/name).read_text()
            self.assertIn('dev-setup:reviewer',text)
            self.assertNotIn('dev-setup:adversarial-reviewer',text)
            self.assertIn('model: "opus"',text)
        audit=(plugin/'skills/shared-audit/SKILL.md').read_text()
        self.assertIn('blind peer with `model: "sonnet"`',audit)
        self.assertIn('dev-setup:adversarial-reviewer for the critique',audit)
        self.assertIn('Use a fresh dev-setup:reviewer for independent final review and '
                      'dev-setup:audit-verifier for focused verification with `model: "opus"`.',audit.splitlines())
        self.assertIn('--stage critique',audit)
        self.assertIn('mandatory critique',(plugin/'skills/shared-audit/FINDINGS-SCHEMA.md').read_text())
        self.assertIn('dev-setup:audit-verifier',audit)
        self.assertIn('before synthesis',audit)
        self.assertIn('non-opus',(plugin/'skills/shared-audit/FINDINGS-SCHEMA.md').read_text())

    def test_shared_critique_routing(self):
        from adapters import projection
        for client in CLIENTS:
            data=projection(self.first,client)
            prompt=data['skills/shared-audit/SKILL.md'].decode()
            self.assertIn('mandatory critique of the initial review',prompt)
            self.assertIn('--stage critique',prompt)
            self.assertIn('--stage final-diff',prompt)
        self.assertIn(b'critique of the initial review',self.files['codex/agents/audit_verifier.toml'])

    @unittest.skipUnless(os.environ.get('CHECK_LOCAL_PINS'),'requires pinned setup')
    def test_marketplace_hooks(self):
        from adapters import marketplace
        marketplace(self.first,self.root/'market')
        plugin=self.root/'market/plugin'
        def invoke(name,event,**extra):
            result=subprocess.run(['node',plugin/f'hooks/scripts/{name}-policy.mjs'],
                env={'HOME':str(self.root),'PATH':os.environ['PATH'],**extra},cwd=plugin,
                input=json.dumps(event),capture_output=True,text=True,check=True)
            self.assertEqual(result.stderr,'')
            return json.loads(result.stdout or '{}').get('hookSpecificOutput',{})
        session=invoke('session',{'hook_event_name':'SessionStart'})['additionalContext']
        self.assertIn('Haiku',session)
        def launch(role,model,**extra):
            return invoke('model',dict(hook_event_name='PreToolUse',tool_name='Agent',
                tool_input=dict(subagent_type=role,model=model)),**extra)
        for family in ['haiku','sonnet','opus']:
            self.assertEqual(launch('general-purpose',family),{})
        for family in ('opus','sonnet'):
            for suffix in ('','[1m]'):
                name=f'claude-{family}-5-6{suffix}'
                self.assertEqual(launch('dev-setup:reviewer',name,MODEL_POLICY_ALLOWED=family),{})
                self.assertEqual(launch('dev-setup:worker',name,MODEL_POLICY_ALLOWED='haiku')['permissionDecision'],'deny')
        for role,model in [('dev-setup:worker',None),('fork','opus'),('general-purpose','invalid')]:
            self.assertEqual(launch(role,model)['permissionDecision'],'deny')
        self.assertEqual(launch('general-purpose','haiku',MODEL_POLICY_ALLOWED='opus')['permissionDecision'],'deny')
        self.assertEqual(launch("fork","opus",MODEL_POLICY_MODE="off"),{})
        self.assertIn("additionalContext",launch("fork","opus",MODEL_POLICY_MODE="warn"))
        self.assertEqual(launch("fork","opus",MODEL_POLICY_MODE="ask")["permissionDecision"],"ask")

    def test_cross_client_rollback(self):
        target=self.root/'target'
        subprocess.run(['git','init','-q',target],check=True)
        (target/'.gitignore').write_text('.private/\n')
        (target/'.private').mkdir()
        (target/'.private/session.md').write_text('Keep approvals separate.')
        def run(client,*args):
            skill=self.root/'.local/preview'/client/'skills/worktree-handoff'
            script=skill.resolve().parents[1]/'handoff.py'
            return json.loads(subprocess.check_output([sys.executable,'-B',script,*args],cwd=target))
        first=select(self.first.name,self.root)
        record=run('claude','capture','.private/session.md')
        self.assertEqual(record['status'],'matched')
        self.assertEqual(first,build(self.files,self.root))
        changed=self.files.copy()
        changed['skills/shared-audit/SKILL.md']+=b'\n'
        second=build(changed,self.root)
        self.assertNotEqual(first,second)
        for r in (second,first):
            self.assertEqual(select(r.name,self.root),r)
            self.assertEqual(run('codex','resume',record['id'])['status'],'matched')
            for client in CLIENTS:
                for skill in SHARED:
                    self.assertEqual((r/client/'skills'/skill).resolve(),r/'skills'/skill)
            data=json.loads(subprocess.check_output(['node',r/'audit/cli.mjs','doctor','--engine']))
            self.assertEqual(data['files'],22)

    def test_reject_changed_version_before_switch(self):
        select(self.first.name,self.root)
        second=build({**self.files,'extra':b'test'},self.root)
        (second/'extra').write_bytes(b'drift')
        with self.assertRaisesRegex(ValueError,'drift'):
            select(second.name,self.root)
        self.assertEqual(current(self.root),self.first)

    def test_unknown_files_and_links(self):
        (self.first/'unexpected').touch()
        with self.assertRaises(ValueError):verify(self.first)
        (self.root/'.local/preview').symlink_to('/tmp')
        with self.assertRaises(ValueError):select(self.first.name,self.root)
        self.assertEqual(os.readlink(self.root/'.local/preview'),'/tmp')

    def test_no_home_config_or_evidence(self):
        for p in self.files:
            self.assertFalse(any(x in Path(p).parts for x in ['.local','.git','.codex','.claude']))
            self.assertNotIn(Path(p).name,['config.toml','auth.json','.credentials.json','settings.json'])

    def test_cannot_redirect_ignore_check(self):
        other=self.root/'other'
        subprocess.run(['git','init','-q',other],check=True)
        with patch.dict(os.environ,{'GIT_DIR':str(self.root/'.git'),'GIT_WORK_TREE':str(self.root)}):
            with self.assertRaises(subprocess.CalledProcessError):
                build(self.files,other)
        self.assertFalse((other/'.local').exists())

    def test_first_publication_collision(self):
        link=self.root/'.local/preview'
        def race(_):
            link.write_text('unmanaged')
            return None
        with patch('preview.selected_key',side_effect=race), self.assertRaises(FileExistsError):
            select(self.first.name,self.root)
        self.assertEqual(link.read_text(),'unmanaged')

    def test_rollback_after_corruption(self):
        other=build({**self.files,'other':b'preview'},self.root)
        select(other.name,self.root)
        (other/'other').write_text('damaged')
        with self.assertRaises(ValueError):
            current(self.root)
        self.assertEqual(select(self.first.name,self.root),self.first)
        self.assertEqual((other/'other').read_text(),'damaged')

    def test_agent_references(self):
        import re
        import tomllib
        claude=self.first/'claude'
        names={f.stem for f in (claude/'agents').glob('*.md')}
        self.assertEqual(len(names),6)
        names.update(p.stem for p in (claude/'commands').glob('*.md'))
        names.update(p.name for p in (claude/'skills').iterdir())
        for p in (claude/'skills').glob('*/*.md'):
            self.assertFalse(set(re.findall(r'dev-setup:([a-z-]+)',p.read_text()))-names)
        roles=list((self.first/'codex/agents').glob('*.toml'))
        self.assertEqual(len(roles),8)
        for role in roles:
            data=tomllib.loads(role.read_text())
            self.assertTrue(data['model'].startswith('gpt-'))
            if not role.stem.endswith('_worker'):
                self.assertEqual(data['sandbox_mode'],'read-only')
