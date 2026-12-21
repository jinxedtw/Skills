import contextlib, hashlib, io, json, subprocess as sp, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, patch
scripts=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(scripts))
import server_ops as ops, session, job_wait


class ReleasePath(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.props=self.root/'mongo.properties'
        self.props.write_text('flavor = sample\npackageId=com.example.fixture\nkeyName=test\nstorePwd=fixture\nkeystore=dummy.jks\n')
        (self.root/'dummy.jks').touch()
        self.spec=dict(mongo_bundle=True,package_env_bundle=True,config=str(self.root),
                       command=['sh','gradlew',':app:bundleSampleRelease','-Dorg.gradle.jvmargs=-Xmx5g -Dfile.encoding=UTF-8'],
                       expected_package='com.example.fixture',expected_certificate=hashlib.sha256(b'public').hexdigest(),
                       output=str(self.root/'build/outputs/bundle/sampleRelease'))
        self.ops={'__name__':'payload'}
        exec((scripts/'server_ops.py').read_text()+'\n'+(scripts/'bundle_delivery.py').read_text(),self.ops)

    def test_channel_source_is_unambiguous(self):
        text='create(mongo.getProperty("flavor"))'
        self.assertEqual(ops.pack_flavor(text,self.root),'sample')
        with self.assertRaisesRegex(ValueError,'pack_channel_conflict'):
            ops.pack_flavor(text+' create(env.getProperty("flavor"))',self.root)
        self.props.write_text('flavor=sample\nflavor=test')
        with self.assertRaisesRegex(ValueError,'pack_channel_conflict'):
            ops.pack_flavor(text,self.root)

    def test_cert_before_gradle(self):
        with patch.object(sp,'run',return_value=sp.CompletedProcess([],0,b'public')) as run:
            result=self.ops['bundle_identity'](self.spec,self.root)
            self.assertEqual(result[:2],('com.example.fixture','sample'))
            self.assertNotIn('fixture',run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs['input'],b'fixture\n')
            with self.assertRaisesRegex(ValueError,'verify_certificate'):
                self.ops['bundle_identity'](dict(self.spec,expected_certificate='bad'),self.root)

    def test_wrong_channel_or_package_stops_before_signing(self):
        for change in [dict(command=['sh','gradlew',':app:bundleOtherRelease']),dict(expected_package='other')]:
            with patch.object(sp,'run') as run,self.assertRaises(ValueError):
                self.ops['bundle_identity'](dict(self.spec,**change),self.root)
            run.assert_not_called()

    def test_budget_and_missing_tools(self):
        self.ops.update(command=Mock(return_value='valid'),bundle_identity=Mock(),heap_budget=lambda:4)
        p=dict(owner='skill',spec=self.spec)
        with patch('shutil.which',return_value='present'),patch('importlib.util.find_spec',return_value=True):
            with self.assertRaisesRegex(ValueError,'insufficient_heap_budget'):
                self.ops['release_checks'](p)
            self.ops['heap_budget']=lambda:7
            self.assertEqual(self.ops['release_checks'](p)['heap_gb'],5)
        with patch('shutil.which',side_effect=lambda name:name!='zip'),self.assertRaisesRegex(ValueError,'bundle_tools_missing'):
            self.ops['release_checks'](p)

    def test_wait_payload_is_read_only(self):
        ssh=Mock()
        ssh.run.return_value=sp.CompletedProcess([],0,b'{"status":"ready"}')
        session.Session.call(ssh,'wait',id='a'*32)
        payload=ssh.run.call_args.args[1]
        self.assertNotIn(b'mega-put',payload)
        self.assertLess(len(payload),(scripts/'server_ops.py').stat().st_size//4)
        folder=self.root/'.remote-build-jobs'/('a'*32)
        folder.mkdir(parents=True)
        (folder/'state.json').write_text('{"status":"failed","stage":"gradle","error":"CalledProcessError"}')
        (folder/'build.log').write_text('OutOfMemoryError: Java heap space\nsensitive fixture')
        out=io.StringIO()
        with patch.object(Path,'home',return_value=self.root),patch('os.geteuid',return_value=0),contextlib.redirect_stdout(out):
            exec(payload,{})
        self.assertEqual(json.loads(out.getvalue())['reason'],'gradle_memory')
        self.assertNotIn('sensitive',out.getvalue())

    def test_wait_invalid_id(self):
        out=io.StringIO()
        with patch('os.geteuid',return_value=0),contextlib.redirect_stdout(out):
            job_wait.run({'action':'wait','id':'../invalid'})
        self.assertEqual(json.loads(out.getvalue()),{'error':'invalid_id'})
