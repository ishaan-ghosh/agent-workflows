import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

class NativeTests(unittest.TestCase):
    def test_standalone_and_managed(self):
        from isolated import native_binary
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'HOME':tmp,'CODEX_SETUP_DATA_HOME':'','XDG_DATA_HOME':''}):
            home=Path(tmp).resolve()
            launcher=home/'.local/bin/codex'
            launcher.parent.mkdir(parents=True)
            launcher.write_bytes(b'\x7fELF')
            self.assertEqual(native_binary('codex'),launcher)
            launcher.write_text('#!/bin/sh\ntoolchain=$data_root/toolchains/current\n')
            with self.assertRaises(ValueError):
                native_binary('codex')
            tool=home/'.local/share/codex-setup/toolchains/current/app/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex'
            tool.parent.mkdir(parents=True)
            tool.write_bytes(b'\x7fELF')
            tool.chmod(0o755)
            self.assertEqual(native_binary('codex'),tool)
            tool.write_text('#!/bin/sh')
            with self.assertRaises(ValueError):
                native_binary('codex')
