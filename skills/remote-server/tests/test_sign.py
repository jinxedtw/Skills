import contextlib, hashlib, io, json, secrets, base64, subprocess, sys, tempfile, unittest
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
            self.assertEqual(self.invoke('签名')['missing'], ['output_dir','local_dir','project_or_server'])
            for path in ['relative', str(self.root/'missing')]:
                with self.assertRaises(ValueError):
                    self.invoke('sign','Demo','--local-dir',path,'--output-dir','/srv/config')
            with self.assertRaises(ValueError):
                self.invoke('sign','Demo','--local-dir',str(self.root),'--output-dir','/srv/config','--filename', '../out.jks')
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
            for action in ('init',):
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
                self.invoke('sign','Demo','--output-dir','/srv/config','--local-dir',str(self.root))
            ask.assert_not_called()
        self.assertEqual(key.read_bytes(), b'original')

    def test_cancel_and_mismatch(self):
        def result(code, data):
            return subprocess.CompletedProcess([],code,data)
        for replies, reason in [([result(1,b'')],'sign_cancelled'),
                                ([result(0,b'abcdefgh'),result(0,b'ijklmnop')],'sign_password_mismatch')]:
            with patch.object(signing.sp,'run',side_effect=replies), self.assertRaisesRegex(ValueError,reason):
                signing.password()
            self.assertEqual(list(self.root.iterdir()), [])

    def test_remote_only(self):
        reg=self.root/'registry.json'
        server=dict(host='example.invalid')
        reg.write_text(json.dumps(dict(schema_version=2,projects=dict(Demo=dict(server_id='s')),
                                       servers=dict(s=server),jobs={})))
        args=['sign','Demo','--output-dir','/srv/config','--local-dir',str(self.root),'--file',str(reg)]
        blob=secrets.token_bytes(64)
        digest=hashlib.sha256(blob).hexdigest()
        password=secrets.token_hex(16).encode()
        replies=[dict(ready=True),dict(blob=base64.b64encode(blob).decode(),sha256=digest,certificate_sha256='a'*64)]
        def transport(cmd,payload,timeout):
            self.assertNotIn(password.decode(),cmd)
            req=json.loads(payload)
            self.assertEqual(req['root'],'/srv/config')
            self.assertEqual(req['action'],'probe' if len(replies)==2 else 'generate')
            return subprocess.CompletedProcess([],0,json.dumps(replies.pop(0)).encode())
        out=io.StringIO()
        with patch.object(signing,'Session') as session,patch.object(signing,'password',return_value=password),patch.object(signing.sp,'run',side_effect=AssertionError('local keytool forbidden')),contextlib.redirect_stdout(out):
            session.return_value.server=server
            session.return_value.run.side_effect=transport
            remote.main(args)
        self.assertEqual((self.root/'release.jks').read_bytes(),blob)
        self.assertEqual((self.root/'release.jks').stat().st_mode & 0o777,0o600)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])['sha256'],digest)
        self.assertNotIn(password.decode(),out.getvalue())
        self.assertNotIn(base64.b64encode(blob).decode(),out.getvalue())
        self.assertFalse(replies)

    def test_reject_corrupt_copy(self):
        path=self.root/'release.jks'
        with self.assertRaisesRegex(ValueError,'sign_transfer_mismatch'):
            signing.publish(path,dict(blob='dGVzdA==',sha256='0'*64))
        self.assertFalse(path.exists())
