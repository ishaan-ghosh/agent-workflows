import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import adapters
import claude_integration
import full_setup
import portable_build
from bundle import ROOT


class VendoredBuild(unittest.TestCase):
    """The checkout alone is enough to build, and unreviewed vendor edits stop the build."""
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        self.vendor=self.base/'vendor'
        shutil.copytree(ROOT/'vendor',self.vendor)
        self.enterContext(patch.object(full_setup,'SETUP',self.vendor/'codex-setup'))
        self.enterContext(patch.object(claude_integration,'SOURCE',self.vendor/'claude-code-setup'))
        # Build output goes to a scratch checkout with no sibling repositories.
        self.checkout=self.base/'agent-workflows'
        subprocess.run(['git','init','-q','--template=',self.checkout],check=True)
        (self.checkout/'.gitignore').write_text('.local/\n')
        (self.checkout/'catalog').mkdir()
        for name in ('portable.py','shared_runtime.py','bundle.py','routing.py','adapters.py',
                     'claude_switch.py','repair_launcher.mjs','check_install.mjs','catalog/candidates.json','catalog/full.json'):
            shutil.copyfile(ROOT/name,self.checkout/name)
        shutil.copyfile(ROOT/'install_handoff.py',self.checkout/'install_handoff.py')
        shutil.copyfile(ROOT/'catalog/handoff-commands.json',self.checkout/'catalog/handoff-commands.json')
        shutil.copytree(ROOT/'skills/handoff',self.checkout/'skills/handoff')
        self.enterContext(patch.object(portable_build,'ROOT',self.checkout))

    def test_builds_locked_installer(self):
        path=portable_build.package('balanced')
        with zipfile.ZipFile(path) as archive:
            plan=json.loads(archive.read('plan.json'))
            self.assertEqual(archive.read('notices/codex.md'),
                             (self.vendor/'codex-setup/THIRD_PARTY_NOTICES.md').read_bytes())
        self.assertEqual(plan['full'],json.loads((ROOT/'catalog/full.json').read_text())['balanced'])
        self.assertEqual(portable_build.package('balanced'),path)

    def test_unreviewed_edits_stop_the_build(self):
        for name in ('codex-setup/lib/lifecycle.mjs','codex-setup/bin/bootstrap',
                     'codex-setup/toolchain/package-lock.json','codex-setup/THIRD_PARTY_NOTICES.md',
                     'claude-code-setup/agents/worker.md','claude-code-setup/hooks/scripts/read-policy.mjs'):
            with self.subTest(name=name):
                path=self.vendor/name
                original=path.read_bytes()
                path.write_bytes(original+b'\n')
                with self.assertRaises(ValueError):
                    portable_build.package('balanced')
                path.write_bytes(original)

    def test_unreviewed_codex_payload_stops_the_build(self):
        # codex_source reads the checkout's vendor directory directly.
        original=adapters.codex_source
        def edited(repo):
            original(repo)
            path=repo/'payload/bin/codex'
            path.write_bytes(path.read_bytes()+b'\n')
        with patch('package_preview.codex_source',edited), self.assertRaisesRegex(ValueError,'drift'):
            portable_build.package('balanced')

    def test_a_toolchain_change_alone_is_a_new_codex_version(self):
        # Otherwise an update would report success and leave the old Codex in place.
        from candidate_lock import candidate
        locked=json.loads((ROOT/'catalog/candidates.json').read_text())['balanced']
        read=adapters.checked
        for name in ('component-lock.json','package-lock.json'):
            with self.subTest(name=name), patch.object(
                    adapters,'checked',lambda path,name=name: read(path)+(b'\n' if path.name==name else b'')):
                changed=candidate('balanced')
                self.assertNotEqual(changed['codex'],locked['codex'])
                self.assertEqual(changed['claude'],locked['claude'])

    def test_unshipped_claude_files_are_named(self):
        import candidate_lock
        for name in ('agents/extra.md','hooks/scripts/extra.mjs'):
            with self.subTest(name=name):
                path=self.vendor/'claude-code-setup'/name
                path.write_text('x')
                with self.assertRaisesRegex(ValueError,'extra'):
                    candidate_lock.check_claude_files()
                path.unlink()
        candidate_lock.check_claude_files()


if __name__=='__main__':
    unittest.main()
