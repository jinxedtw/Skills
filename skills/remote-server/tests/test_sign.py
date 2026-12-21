import contextlib, hashlib, io, json, secrets, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import remote, signing


class SignTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def invoke(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            remote.main(list(args))
        return json.loads(out.getvalue())

    def test_requires_directory(self):
        with patch.object(signing, 'password') as ask:
            self.assertEqual(self.invoke('签名')['missing'], ['output_dir'])
            for path in ['relative', str(self.root/'missing')]:
                with self.assertRaises(ValueError):
                    self.invoke('sign', path)
            with self.assertRaises(ValueError):
                self.invoke('sign', str(self.root), '--filename', '../out.jks')
            ask.assert_not_called()

    def test_inspection(self):
        with patch.object(signing, 'password') as ask:
            args = ['sign', '--check-only', str(self.root)]
            self.assertEqual(self.invoke(*args)['state'], 'NEED_CONFIRM')
            self.assertEqual(list(self.root.iterdir()), [])
            folder = self.root/'keys'
            folder.mkdir()
            (folder/'key.KEYSTORE').write_bytes(b'fixture')
            self.assertEqual(self.invoke(*args)['stage'], 'sign_present')
            ask.assert_not_called()

    def test_guard_before_ssh(self):
        reg = self.root/'reg.json'
        reg.write_text(json.dumps(dict(schema_version=2, projects=dict(Demo=dict(
            config_sync=dict(local_dir=str(self.root)))), servers={}, jobs={})))
        before = reg.read_bytes()
        with patch.object(remote.initialize, 'run', return_value=None) as init:
            for action in ('config','init'):
                args = [action, 'Demo', '--file', str(reg)]
                self.assertEqual(self.invoke(*args)['stage'], 'confirm_sign')
                init.assert_not_called()
                remote.main([*args, '--skip-sign'])
                init.assert_called_once()
                init.reset_mock()
        self.assertEqual(reg.read_bytes(), before)

    def test_no_overwrite(self):
        key = self.root/'release.jks'
        key.write_bytes(b'original')
        with patch.object(signing, 'password') as ask:
            with self.assertRaisesRegex(ValueError,'sign_file_exists'):
                self.invoke('sign', str(self.root))
            ask.assert_not_called()
        self.assertEqual(key.read_bytes(), b'original')

    def test_cancel_and_mismatch(self):
        def result(code, data):
            return subprocess.CompletedProcess([],code,data)
        for replies, reason in [([result(1,b'')],'sign_cancelled'),
                                ([result(0,b'abcdefgh'),result(0,b'ijklmnop')],'sign_password_mismatch')]:
            with patch.object(signing.sp,'run',side_effect=replies), self.assertRaisesRegex(ValueError,reason):
                self.invoke('sign',str(self.root))
            self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(shutil.which('keytool'), 'JDK required')
    def test_keytool(self):
        secret = secrets.token_hex(16).encode()
        with patch.object(signing, 'password', return_value=secret):
            info = self.invoke('sign','--output-dir',str(self.root),'--alias','upload','--filename','app.jks')
        self.assertNotIn(secret.decode(),json.dumps(info))
        key = self.root/'app.jks'
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        exported = subprocess.run(['keytool','-exportcert','-alias','upload','-keystore',str(key)],
                                  input=secret+b'\n',capture_output=True,check=True)
        self.assertEqual(hashlib.sha256(exported.stdout).hexdigest(), info['certificate_sha256'])
        self.assertEqual(list(self.root.iterdir()), [key])
