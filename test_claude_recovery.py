"""Exercise portable Claude recovery offline, including process stops between CLI writes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from adapters import candidate_digest
from bundle import digest
from claude_switch import NEW, OLD, optional, read
from portable import manage_claude
from shared_runtime import materialize


def save(path,data):
    path.write_text(json.dumps(data))


class ClaudeRecovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name).resolve()
        self.local=self.home/'.local'
        (self.local/'releases').mkdir(parents=True)
        plugins=self.home/'.claude/plugins'
        plugins.mkdir(parents=True)
        self.settings=plugins.parent/'settings.json'
        self.installed=plugins/'installed_plugins.json'
        self.registry=plugins/'known_marketplaces.json'
        self.package=self.build('1.0.0')
        self.state=self.local/('claude-'+self.package[2]+'.json')
        self.enterContext(patch.dict(os.environ,{'HOME':str(self.home),'PATH':os.environ['PATH']},clear=True))
        self.enterContext(patch('shutil.which',side_effect=lambda name:name))
        self.cli=self.enterContext(patch('subprocess.run',side_effect=self.plugin))
        self.stop=None

    def build(self,version):
        files={'claude/hooks/scripts/context.mjs':version.encode()}
        manifest=json.dumps(dict(schema=1,files={k:digest(v) for k,v in files.items()},links={})).encode()
        release=self.local/'releases'/digest(manifest)
        materialize({**files,'bundle.json':manifest},release)
        plugin={'plugin/.claude-plugin/plugin.json':json.dumps(dict(name='dev-setup',version=version)).encode()}
        plugin['.claude-plugin/marketplace.json']=json.dumps(dict(name='workflow-preview',
            owner={'name':'Recovery fixture'},plugins=[dict(name='dev-setup',source='./plugin')])).encode()
        folder=self.home/version
        materialize(plugin,folder)
        return release,plugin,candidate_digest(release,'claude',folder)

    def plugin(self,args,**kwargs):
        self.assertEqual(args[:2],['claude','plugin'])
        self.assertEqual(args[-2:],['--scope','user'])
        settings=optional(self.settings)
        action,target=args[2:4]
        if action=='marketplace':
            self.assertEqual(target,'add')
            info=dict(source=dict(source='directory',path=args[4]))
            save(self.registry,{'workflow-preview':dict(info,installLocation=args[4])})
            settings.setdefault('extraKnownMarketplaces',{})['workflow-preview']=info
        else:
            if action in ('install','update'):
                market=Path(read(self.registry)['workflow-preview']['source']['path'])
                version=read(market/'plugin/.claude-plugin/plugin.json')['version']
                cache=self.installed.parent/'cache/workflow-preview/dev-setup'/version
                shutil.copytree(market/'plugin',cache,dirs_exist_ok=True)
                if action=='install' and self.stop=='cache':
                    self.stop=None
                    raise KeyboardInterrupt
                data=optional(self.installed)
                if action=='update':
                    previous=Path(data['plugins'][target][0]['installPath'])
                    (cache/'.orphaned_at').unlink(missing_ok=True)
                data.setdefault('plugins',{})[target]=[dict(scope='user',installPath=str(cache),version=version)]
                save(self.installed,data)
                if action=='update':
                    (previous/'.orphaned_at').write_text('1797919035560')
            if action!='update':
                settings.setdefault('enabledPlugins',{})[target]=action!='disable'
        save(self.settings,settings)
        if self.stop==action:
            self.stop=None
            self.at_stop=read(self.settings)
            raise KeyboardInterrupt

    def invoke(self,action,package=None):
        manage_claude(action,self.home,*(package or self.package))

    def test_competing_profile_cannot_enter_during_install_or_rollback(self):
        other=self.build('1.0.1')
        other_state=self.local/('claude-'+other[2]+'.json')
        other_market=self.local/'marketplaces'/other[2]
        observed=[]
        def compete(args,**kwargs):
            if args[2] in ('marketplace','disable'):
                observed.append(args[2])
                self.cli.side_effect=self.plugin
                try:
                    for action in ('install','rollback'):
                        with self.assertRaisesRegex(ValueError,'Claude.*retry'):
                            self.invoke(action,other)
                    self.assertFalse(other_state.exists())
                    self.assertFalse(other_market.exists())
                finally:
                    self.cli.side_effect=compete
            self.plugin(args,**kwargs)
        self.cli.side_effect=compete
        self.invoke('install')
        self.invoke('doctor')
        self.invoke('rollback')
        self.assertEqual(observed,['marketplace','disable'])
        self.cli.side_effect=self.plugin
        self.invoke('install',other)
        self.invoke('doctor',other)

    def test_changed_rollback_metadata_never_discards_a_command(self):
        save(self.settings,dict(statusLine=dict(type='command',command='cat')))
        self.invoke('install')
        before=read(self.settings)
        record=read(self.state)
        self.cli.reset_mock()
        for changes in [dict(generated=True),dict(previous=OLD),dict(wrapperHash='0'*64)]:
            save(self.state,{**record,**changes})
            for action in ('doctor','rollback','install'):
                with self.subTest(changes=changes,action=action),self.assertRaises(ValueError):
                    self.invoke(action)
                self.assertEqual(read(self.settings),before)
                self.cli.assert_not_called()

    def test_reinstall_preserves_edits_after_completed_rollback_only(self):
        self.invoke('install')
        self.invoke('rollback')
        edited=dict(type='command',command='echo changed')
        save(self.settings,{**read(self.settings),'statusLine':edited,'env':{'FIXTURE':'keep'}})
        self.invoke('install')
        self.invoke('doctor')
        self.invoke('rollback')
        self.assertEqual(read(self.settings)['statusLine'],edited)
        self.assertEqual(read(self.settings)['env'],{'FIXTURE':'keep'})

    def test_resume_unwrapped_activation_without_status(self):
        self.stop='install'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        # Replay the state left by an abrupt exit without exception cleanup.
        save(self.settings,self.at_stop)
        self.assertTrue(read(self.settings)['enabledPlugins'][NEW])
        with self.assertRaises(ValueError):
            self.invoke('doctor')
        self.invoke('install')
        self.invoke('doctor')
        self.invoke('rollback')
        self.assertNotIn('statusLine',read(self.settings))
        self.assertFalse(read(self.settings)['enabledPlugins'][NEW])

    def seed_previous(self):
        save(self.installed,dict(plugins={OLD:[dict(scope='user',version='0.1.4')]}))
        save(self.settings,dict(statusLine=dict(type='command',command='cat'),enabledPlugins={OLD:True}))

    def test_interrupt_after_disable_restores_previous_plugin_and_can_retry(self):
        self.seed_previous()
        self.stop='disable'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        self.assertTrue(read(self.settings)['enabledPlugins'][OLD])
        self.invoke('install')
        self.invoke('rollback')
        self.assertTrue(read(self.settings)['enabledPlugins'][OLD])
        self.assertEqual(read(self.settings)['statusLine']['command'],'cat')

    def test_rollback_from_both_disabled_after_hard_exit(self):
        self.seed_previous()
        self.stop='disable'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        save(self.settings,self.at_stop)
        self.assertFalse(read(self.settings)['enabledPlugins'][OLD])
        self.invoke('rollback')
        self.assertTrue(read(self.settings)['enabledPlugins'][OLD])
        self.assertEqual(read(self.settings)['statusLine']['command'],'cat')

    def test_command_edited_after_activation_is_kept(self):
        for action in ('rollback','install'):
            with self.subTest(action=action):
                self.setUp()
                self.seed_previous()
                self.stop='install'
                with self.assertRaises(KeyboardInterrupt):
                    self.invoke('install')
                save(self.settings,{**self.at_stop,'statusLine':dict(type='command',command='echo edited')})
                self.cli.reset_mock()
                with self.assertRaises(ValueError):
                    self.invoke('doctor')
                self.cli.assert_not_called()
                self.stop=None
                self.invoke(action)
                if action=='install':
                    self.assertIn('echo edited',read(self.settings)['statusLine']['command'])
                    self.invoke('rollback')
                self.assertTrue(read(self.settings)['enabledPlugins'][OLD])
                self.assertFalse(read(self.settings)['enabledPlugins'][NEW])
                self.assertEqual(read(self.settings)['statusLine']['command'],'echo edited')

    def test_profile_change_only_after_rollback_preserves_unrelated_settings(self):
        self.seed_previous()
        save(self.settings,{**read(self.settings),'env':{'FIXTURE':'keep'}})
        self.invoke('install')
        other=self.build('1.0.1')
        self.cli.reset_mock()
        with self.assertRaises(ValueError):
            self.invoke('install',other)
        self.cli.assert_not_called()
        self.invoke('rollback')
        for package in (other,self.package):
            self.invoke('install',package)
            self.invoke('doctor',package)
            self.assertEqual(Path(read(self.registry)['workflow-preview']['source']['path']).name,package[2])
            self.invoke('rollback',package)
            self.assertEqual(read(self.settings)['env'],{'FIXTURE':'keep'})
            self.assertTrue(read(self.settings)['enabledPlugins'][OLD])

    def test_update_commits_index_before_retiring_outgoing_cache(self):
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        previous=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        marker=previous/'.orphaned_at'
        self.invoke('install',other)
        self.invoke('rollback',other)
        current=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        self.assertTrue(marker.is_file())
        original_save=save
        def stop_before_index(path,data):
            if path==self.installed:
                raise KeyboardInterrupt
            original_save(path,data)
        with patch(self.__class__.__module__+'.save',side_effect=stop_before_index):
            with self.assertRaises(KeyboardInterrupt):
                self.invoke('install')
        self.assertFalse(marker.exists())
        self.assertFalse((current/'.orphaned_at').exists())
        self.assertEqual(read(self.installed)['plugins'][NEW][0]['installPath'],str(current))
        self.invoke('install')
        self.assertTrue((current/'.orphaned_at').is_file())
        self.invoke('doctor')
        self.invoke('rollback')

    def test_interrupted_cache_update_can_finish(self):
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        self.stop='update'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install',other)
        self.invoke('install',other)
        self.invoke('doctor',other)
        self.invoke('rollback',other)

    def test_cancel_profile_switch_at_each_cli_boundary(self):
        self.seed_previous()
        self.invoke('install')
        self.invoke('rollback')
        baseline=read(self.settings)
        source=read(self.registry)
        other=self.build('1.0.1')
        for stop in ('before','marketplace','update'):
            with self.subTest(stop=stop):
                if stop=='before':
                    self.cli.side_effect=KeyboardInterrupt
                else:
                    self.stop=stop
                with self.assertRaises(KeyboardInterrupt):
                    self.invoke('install',other)
                self.cli.side_effect=self.plugin
                self.invoke('rollback',other)
                self.assertEqual(read(self.registry),source)
                self.assertEqual(read(self.settings),baseline)
                self.assertEqual(read(self.installed)['plugins'][NEW][0]['version'],'1.0.0')
        self.invoke('install',other)
        self.invoke('doctor',other)
        self.invoke('rollback',other)

    def test_resume_interrupted_profile_cancellation(self):
        self.invoke('install')
        self.invoke('rollback')
        source=read(self.registry)
        other=self.build('1.0.1')
        self.stop='update'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install',other)
        self.stop='marketplace'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('rollback',other)
        self.invoke('rollback',other)
        self.assertEqual(read(self.registry),source)
        self.assertNotIn('statusLine',read(self.settings))
        self.assertEqual(read(self.installed)['plugins'][NEW][0]['version'],'1.0.0')

    def test_external_registration_is_never_redirected(self):
        self.invoke('install')
        self.invoke('rollback')
        self.state.unlink()
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        before=read(self.registry)
        self.cli.reset_mock()
        with self.assertRaises(ValueError):
            self.invoke('install',other)
        self.cli.assert_not_called()
        self.assertEqual(read(self.registry),before)

    def test_reject_redirected_identical_cache_before_switch_or_rollback(self):
        self.invoke('install')
        other=self.build('1.0.1')
        original=read(self.installed)
        cache=Path(original['plugins'][NEW][0]['installPath'])
        redirected=cache.parents[2]/'other-market/other-plugin'/cache.name
        shutil.copytree(cache,redirected)
        def reject(action,package):
            data=read(self.installed)
            data['plugins'][NEW][0]['installPath']=str(redirected)
            save(self.installed,data)
            paths=[self.installed,self.settings,self.registry,self.state]
            before=[p.read_bytes() for p in paths]
            self.cli.reset_mock()
            with self.assertRaisesRegex(ValueError,'Unexpected cache'):
                self.invoke(action,package)
            self.cli.assert_not_called()
            self.assertEqual(before,[p.read_bytes() for p in paths])
            self.assertFalse((redirected/'.orphaned_at').exists())
            save(self.installed,original)
        reject('doctor',self.package)
        reject('rollback',self.package)
        self.invoke('rollback')
        reject('install',other)
        self.invoke('install',other)
        self.invoke('doctor',other)

    def test_profile_change_rejects_unrelated_plugin_and_cache_drift(self):
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        before=read(self.registry)
        data=read(self.installed)
        self.cli.reset_mock()
        save(self.installed,dict(plugins={**data['plugins'],'other@workflow-preview':[]}))
        with self.assertRaises(ValueError):
            self.invoke('install',other)
        save(self.installed,data)
        cache=Path(data['plugins'][NEW][0]['installPath'])
        (cache/'drift').write_text('unmanaged')
        with self.assertRaises(ValueError):
            self.invoke('install',other)
        self.cli.assert_not_called()
        self.assertEqual(read(self.registry),before)

    def test_rollback_before_first_cli_write_does_not_create_settings(self):
        self.cli.side_effect=KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        self.cli.reset_mock()
        self.invoke('rollback')
        self.cli.assert_not_called()
        self.assertFalse(self.settings.exists())

    def test_missing_cache_requires_writable_nearest_parent_before_registration(self):
        parent=self.installed.parent/'cache'
        parent.mkdir()
        parent.chmod(0o500)
        try:
            if os.access(parent,os.W_OK):
                self.skipTest('Privileged user bypasses directory write restrictions')
            with self.assertRaisesRegex(ValueError,'Unexpected cache'):
                self.invoke('install')
            self.cli.assert_not_called()
            for path in (self.registry,self.settings,self.installed,self.state):
                self.assertFalse(path.exists())
        finally:
            parent.chmod(0o700)
        self.invoke('install')
        self.invoke('doctor')

    def test_checkout_activation_checks_path_before_any_cli_and_checks_active_bytes(self):
        import claude_activate
        from adapters import status_line
        self.seed_previous()
        release,plugin,sha=self.package
        market=self.home/'.local/share/agent-workflows/.local/marketplaces'/sha
        market.parent.mkdir(parents=True)
        materialize(plugin,market)
        info={'source':{'source':'github','repo':'fixture'}}
        save(self.registry,{'claude-code-setup':info})
        settings=read(self.settings)
        settings['extraKnownMarketplaces']=read(self.registry)
        save(self.settings,settings)
        data=read(self.installed)
        data['plugins'][OLD][0]['installPath']=str(self.home)
        save(self.installed,data)
        catalog=self.home/'catalog'
        catalog.mkdir()
        save(catalog/'candidates.json',dict(balanced=dict(bundle=release.name,claude=sha)))
        self.enterContext(patch.object(claude_activate,'ROOT',self.home))
        self.enterContext(patch.object(claude_activate,'verify',return_value=release))
        self.enterContext(patch.object(claude_activate,'check_candidate'))
        self.cli.side_effect=lambda args,**kw: subprocess.CompletedProcess(args,1)
        parent=self.installed.parent/'cache'
        parent.write_text('keep')
        for action in ('check','activate'):
            with patch('sys.argv',['claude_activate.py',action]), self.assertRaisesRegex(ValueError,'Unexpected cache'):
                claude_activate.main()
        self.assertFalse(any(c.args[0][0]!='pgrep' for c in self.cli.call_args_list))
        parent.unlink()
        cache=parent/'workflow-preview/dev-setup/1.0.0'
        shutil.copytree(market/'plugin',cache)
        settings.update(enabledPlugins={NEW:True},statusLine=status_line(release,settings['statusLine']))
        save(self.settings,settings)
        entry=dict(scope='user',version='1.0.0',installPath=str(market/'plugin'))
        data['plugins'][NEW]=[entry]
        save(self.installed,data)
        with patch('sys.argv',['claude_activate.py','check']):
            with self.assertRaisesRegex(ValueError,'Unexpected cache'):
                claude_activate.main()
            entry['installPath']=str(cache)
            save(self.installed,data)
            (cache/'extra').write_text('keep')
            with self.assertRaisesRegex(ValueError,'cache mismatch'):
                claude_activate.main()

    def test_cancel_never_overwrites_reserved_marker_on_disabled_cache(self):
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        self.stop='update'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install',other)
        marker=Path(read(self.installed)['plugins'][NEW][0]['installPath'])/'.orphaned_at'
        state=self.local/('claude-'+other[2]+'.json')
        paths=(state,self.registry,self.settings,self.installed)
        before=[p.read_bytes() for p in paths]
        self.cli.reset_mock()
        for create in (marker.mkdir,lambda:marker.write_text('1797919035560'),
                       lambda:marker.symlink_to(self.home/'missing'),lambda:marker.write_text('keep')):
            create()
            with self.assertRaisesRegex(ValueError,'cache mismatch'):
                self.invoke('rollback',other)
            self.cli.assert_not_called()
            self.assertEqual([p.read_bytes() for p in paths],before)
            marker.rmdir() if marker.is_dir() else marker.unlink()
        self.invoke('rollback',other)

    def test_obstructed_cache_parent_blocks_first_install_and_retry_before_any_write(self):
        self.seed_previous()
        parent=self.installed.parent/'cache/workflow-preview/dev-setup'
        parent.parent.mkdir(parents=True)
        for retry in (False,True):
            if retry:
                self.stop='marketplace'
                with self.assertRaises(KeyboardInterrupt):
                    self.invoke('install')
            parent.write_text('preserve')
            paths=(self.settings,self.installed,self.registry,self.state)
            def snapshot():
                return [p.read_bytes() if p.exists() else None for p in paths]
            before=snapshot()
            self.cli.reset_mock()
            with self.assertRaisesRegex(ValueError,'Unexpected cache'):
                self.invoke('install')
            self.cli.assert_not_called()
            self.assertEqual(snapshot(),before)
            self.assertEqual(parent.read_text(),'preserve')
            parent.rename(self.home/('saved-'+str(retry)))
        self.invoke('install')
        self.invoke('doctor')
        self.invoke('rollback')

    def test_first_install_preserves_an_unindexed_cache_before_registration(self):
        cache=self.installed.parent/'cache/workflow-preview/dev-setup/1.0.0'
        manifest=cache/'.claude-plugin/plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('local edit')
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()
        self.assertEqual(manifest.read_text(),'local edit')
        for path in (self.registry,self.settings,self.installed,self.state):
            self.assertFalse(path.exists())

    def test_first_retry_checks_unindexed_files_and_accepts_a_clean_cache(self):
        self.seed_previous()
        self.stop='cache'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        self.assertNotIn(NEW,read(self.installed)['plugins'])
        self.assertTrue(read(self.settings)['enabledPlugins'][OLD])
        cache=self.installed.parent/'cache/workflow-preview/dev-setup/1.0.0'
        manifest=cache/'.claude-plugin/plugin.json'
        original=manifest.read_bytes()
        paths=(self.registry,self.settings,self.installed,self.state)
        before=[p.read_bytes() for p in paths]
        self.cli.reset_mock()
        for file in (manifest,cache/'extra.txt'):
            with self.subTest(file=file.name):
                file.write_text('keep')
                with self.assertRaisesRegex(ValueError,'cache mismatch'):
                    self.invoke('install')
                self.cli.assert_not_called()
                self.assertEqual(file.read_text(),'keep')
                self.assertEqual([p.read_bytes() for p in paths],before)
                file.rename(self.home/file.name)
                manifest.write_bytes(original)
        self.invoke('install')
        self.invoke('doctor')
        self.invoke('rollback')
        self.assertTrue(read(self.settings)['enabledPlugins'][OLD])

    def test_inactive_cache_checked_before_any_mutation(self):
        self.seed_previous()
        self.invoke('install')
        self.invoke('rollback')
        cache=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        (cache/'drift').write_text('unexpected')
        before=self.state.read_bytes()
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()
        self.assertEqual(self.state.read_bytes(),before)

    def test_changed_retained_destination_stops_before_profile_switch(self):
        self.invoke('install')
        self.invoke('rollback')
        cache=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        other=self.build('1.0.1')
        self.invoke('install',other)
        self.invoke('rollback',other)
        extra=cache/'drift'
        extra.write_text('keep')
        paths=(self.state,self.settings,self.registry,self.installed,extra)
        before=[p.read_bytes() for p in paths]
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()
        self.assertEqual([p.read_bytes() for p in paths],before)
        self.invoke('install',other)
        self.invoke('doctor',other)

    def test_retained_cache_accepts_only_native_retirement_marker(self):
        self.invoke('install')
        self.invoke('rollback')
        cache=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        marker=cache/'.orphaned_at'
        other=self.build('1.0.1')
        self.invoke('install',other)
        self.invoke('rollback',other)
        stamp=marker.read_bytes()
        marker.write_text('unmanaged')
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()
        marker.unlink()
        marker.mkdir()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        marker.rmdir()
        marker.write_bytes(stamp)
        alias=self.home/'personal'
        alias.hardlink_to(marker)
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()
        alias.unlink()
        self.invoke('install')
        self.invoke('doctor')
        self.assertFalse(marker.exists())

    def test_cancel_interrupted_switch_preserves_disabled_drifted_cache(self):
        self.seed_previous()
        self.invoke('install')
        self.invoke('rollback')
        paths=(self.settings,self.registry,self.installed)
        baseline=[read(p) for p in paths]
        other=self.build('1.0.1')
        self.stop='update'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install',other)
        extra=Path(read(self.installed)['plugins'][NEW][0]['installPath'])/'drift'
        extra.write_text('keep')
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install',other)
        self.cli.assert_not_called()
        self.invoke('rollback',other)
        self.assertEqual([read(p) for p in paths],baseline)
        self.assertEqual(extra.read_text(),'keep')
        self.invoke('install')
        self.invoke('doctor')

    def test_cancel_checks_both_cache_paths_before_any_write(self):
        self.invoke('install')
        self.invoke('rollback')
        previous=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        other=self.build('1.0.1')
        self.stop='update'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install',other)
        data=read(self.installed)
        entry=data['plugins'][NEW][0]
        incoming=Path(entry['installPath'])
        state=self.local/('claude-'+other[2]+'.json')
        before=state.read_bytes()
        self.cli.reset_mock()
        (previous/'drift').write_text('keep')
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('rollback',other)
        (previous/'drift').rename(self.home/'preserved')
        (incoming/'link').symlink_to(self.home/'preserved')
        with self.assertRaisesRegex(ValueError,'plugin link'):
            self.invoke('rollback',other)
        (incoming/'link').unlink()
        entry['installPath']=str(previous)
        save(self.installed,data)
        with self.assertRaisesRegex(ValueError,'Unexpected cache'):
            self.invoke('rollback',other)
        self.cli.assert_not_called()
        self.assertEqual(state.read_bytes(),before)

    def test_switch_after_first_registration_only(self):
        self.stop='marketplace'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        self.invoke('install',other)
        self.invoke('doctor',other)
        self.invoke('rollback',other)
        self.assertNotIn('statusLine',read(self.settings))

    def test_cancel_after_activation_before_commit(self):
        self.seed_previous()
        self.invoke('install')
        self.invoke('rollback')
        baseline=read(self.settings)
        source=read(self.registry)
        other=self.build('1.0.1')
        from portable import save_record
        def crash(*args):
            if args[-1]=='active':
                raise SystemExit
            return save_record(*args)
        with patch('portable.save_record',side_effect=crash), self.assertRaises(SystemExit):
            self.invoke('install',other)
        self.invoke('rollback',other)
        self.assertEqual(read(self.settings),baseline)
        self.assertEqual(read(self.registry),source)

    def test_split_first_registration_recovers_only_owned_path(self):
        self.stop='marketplace'
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        config=read(self.settings)
        save(self.settings,{'extraKnownMarketplaces':{'workflow-preview':{
            'source':{'source':'directory','path':'/somewhere/else'}}}})
        self.cli.reset_mock()
        with self.assertRaises(ValueError):
            self.invoke('rollback')
        self.cli.assert_not_called()
        save(self.settings,{})
        self.invoke('rollback')
        self.assertEqual(read(self.settings),config)
        other=self.build('1.0.1')
        self.invoke('install',other)
        self.invoke('doctor',other)

    def test_profile_split_write_in_either_order(self):
        self.seed_previous()
        self.invoke('install')
        self.invoke('rollback')
        other=self.build('1.0.1')
        baseline=read(self.settings)
        source=read(self.registry)
        for path,old in ((self.settings,baseline),(self.registry,source)):
            self.stop='marketplace'
            with self.assertRaises(KeyboardInterrupt):
                self.invoke('install',other)
            save(path,old)
            self.invoke('rollback',other)
            self.assertEqual(read(self.registry),source)
            self.assertEqual(read(self.settings),baseline)

    def test_cache_rejects_unexpected_nested_metadata(self):
        self.invoke('install')
        self.invoke('rollback')
        cache=Path(read(self.installed)['plugins'][NEW][0]['installPath'])
        (cache/'marketplace.json').write_text('{}')
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'cache mismatch'):
            self.invoke('install')
        self.cli.assert_not_called()

    def test_no_ownership_if_cancelled_before_registration(self):
        self.cli.side_effect=KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.invoke('install')
        self.cli.side_effect=self.plugin
        self.invoke('rollback')
        self.assertFalse(self.registry.exists())
        market=self.local/'marketplaces'/self.package[2]
        self.plugin(['claude','plugin','marketplace','add',str(market),'--scope','user'])
        other=self.build('1.0.1')
        self.cli.reset_mock()
        with self.assertRaisesRegex(ValueError,'unmanaged'):
            self.invoke('install',other)
        self.cli.assert_not_called()
        self.assertFalse(read(self.state)['owned'])
        self.assertFalse(read(self.state)['registeredOnly'])
