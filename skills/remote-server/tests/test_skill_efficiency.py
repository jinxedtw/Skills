import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(SCRIPTS))
import remote
spec=importlib.util.spec_from_file_location('emulator_ui',SCRIPTS/'configure-emulator-ui.py')
ui=importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)

class EfficientDefaults(unittest.TestCase):
    def test_check_is_isolated_unless_interactive_requested(self):
        self.assertTrue(remote.parse(['check','Demo']).isolated)
        self.assertTrue(remote.parse(['check','Demo','--brief']).brief)
        self.assertFalse(remote.parse(['check','Demo','--interactive']).isolated)
        with self.assertRaisesRegex(ValueError,'invalid_arguments'):
            remote.parse(['check','Demo','--isolated','--interactive'])

    def test_current_ui_uses_one_probe_and_never_downloads_or_writes(self):
        output=io.StringIO()
        with patch.object(ui.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'current\n')) as run, \
             patch.object(ui.urllib.request,'urlopen',side_effect=AssertionError('download')), \
             contextlib.redirect_stdout(output):
            ui.configure('web')
        self.assertEqual(run.call_count,1)
        self.assertIn('UI_CURRENT=true',output.getvalue())
        self.assertEqual(run.call_args.args[0][:4],['docker','exec','web','node'])

    @unittest.skipUnless(shutil.which('node'),'node unavailable')
    def test_cache_detects_file_drift_and_profile_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            names=['index.js','public/bundle.js','public/index.html','public/emulator-ui.js',
                   'vendor/Genymobile/scrcpy/scrcpy-server.jar']
            for name in names:
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(name)
            def execute(source,signature):
                source=source.replace("'/ws-scrcpy/dist/'",json.dumps(str(root)+'/'))
                return subprocess.run(['node','-e',source,signature],capture_output=True)
            self.assertEqual(execute(ui.CACHE_WRITE,'profile1').returncode,0)
            self.assertEqual(execute(ui.CACHE_CHECK,'profile1').stdout.strip(),b'current')
            self.assertNotEqual(execute(ui.CACHE_CHECK,'profile2').returncode,0)
            (root/'public/bundle.js').write_text('changed')
            self.assertNotEqual(execute(ui.CACHE_CHECK,'profile1').returncode,0)
            self.assertEqual(execute(ui.CACHE_WRITE,'profile1').returncode,0)
            self.assertEqual(execute(ui.CACHE_CHECK,'profile1').returncode,0)
            (root/'public/emulator-ui.js').unlink()
            self.assertNotEqual(execute(ui.CACHE_CHECK,'profile1').returncode,0)
