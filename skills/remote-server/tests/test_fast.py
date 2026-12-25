import json, os, subprocess as sp, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import job_wait, build_job, check, git_bridge, remote, server_ops as ops, status
from session import Session


class FastPaths(unittest.TestCase):
    url='https://example.invalid/app.git'
    sha='a'*40

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        base=patch.object(git_bridge,'BASE',self.root/'transport')
        base.start()
        self.addCleanup(base.stop)

    def test_registry_in_process_preserves_atomic_merges(self):
        from concurrent.futures import ThreadPoolExecutor
        path=self.root/'registry.json'
        path.write_text(json.dumps(dict(schema_version=2,servers={},projects={'Demo':{}},jobs={})))
        def write(index):
            remote.registry(path,'project','Demo',{'marks':{str(index):index}})
        with patch.object(sp,'run',side_effect=AssertionError('unexpected subprocess')):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(write,range(20)))
            self.assertEqual(json.loads(path.read_text())['projects']['Demo']['marks'],{str(i):i for i in range(20)})
            self.assertEqual(remote.registry(path,'list')[0]['project'],'Demo')
        patch_data={'build':{'module':'app'}}
        remote.registry(path,'project','Demo',patch_data)
        patch_data['build']['module']='changed'
        self.assertEqual(json.loads(path.read_text())['projects']['Demo']['build']['module'],'app')
        with patch.object(sys.stdin,'read',side_effect=AssertionError('unexpected stdin')):
            with self.assertRaisesRegex(ValueError,'registry_project_failed'):
                remote.registry(path,'project','Demo',None)

    def test_cached_bundle_fetches_new_commits_and_keeps_full_history(self):
        src=self.root/'source'
        src.mkdir()
        def git(*args):
            return sp.check_output(['/usr/bin/git','-C',str(src),*args],stderr=sp.PIPE).decode().strip()
        git('init','-b','main')
        def commit(text):
            (src/'file').write_text(text)
            git('add','file')
            git('-c','user.name=Demo','-c','user.email=demo@example.invalid','commit','-m',text)
            return git('rev-parse','HEAD')
        first=commit('first')
        git('branch','other')
        url='https://example.invalid/demo'
        original=sp.run
        def simulate(args,**kwargs):
            return original([str(src) if arg==url else arg for arg in args],**kwargs)
        with patch.object(sp,'run',simulate):
            for name,text in [('cold','first'),('warm','second')]:
                expected=first if text=='first' else commit(text)
                target=self.root/name
                target.mkdir()
                file,branch=git_bridge.cached_bundle(target,url,'main')
                heads=git('bundle','list-heads',str(file))
                self.assertEqual(branch,'main')
                self.assertIn(expected,heads)
                self.assertNotIn('other',heads)
                clone=self.root/(name+'-clone')
                git('clone',str(file),str(clone))
                self.assertEqual((clone/'file').read_text(),text)
                self.assertEqual(sp.check_output(['/usr/bin/git','-C',str(clone),'rev-list','--count','HEAD']).strip(),b'1' if text=='first' else b'2')
            # A rewritten upstream must be observed, never silently served from cache.
            git('reset','--hard',first)
            target=self.root/'rewritten'
            target.mkdir()
            file,_=git_bridge.cached_bundle(target,url,'main')
            self.assertTrue(git('bundle','list-heads',str(file)).startswith(first))

    def test_cached_bundle_rejects_symlink_cache(self):
        git_bridge.BASE.mkdir()
        (git_bridge.BASE/'git-cache').symlink_to(self.root,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,'unsafe_git_cache'),patch.object(git_bridge,'bundle') as bundle:
            git_bridge.cached_bundle(self.root,self.url,'main')
        bundle.assert_not_called()

    def test_match_exact_ref_only(self):
        for name,accepted in [('main',True),('Main',False),('other/main',False)]:
            with patch.object(git_bridge,'authenticated',return_value=f'{self.sha}\trefs/heads/{name}\n'.encode()):
                self.assertEqual(git_bridge.same_tip(self.url,'main',self.sha),accepted)

    def test_no_bundle_unchanged(self):
        ssh=Mock()
        ssh.call.side_effect=[ValueError('git_auth_required'),{'commit':self.sha}]
        with patch.object(git_bridge,'same_tip',return_value=True),patch.object(git_bridge,'bundle') as transfer:
            git_bridge.call(ssh,'sync',repository=self.url,pull=True,branch='main',last_tip=self.sha)
            transfer.assert_not_called()
            self.assertEqual(ssh.call.call_args.kwargs['verified_tip'],self.sha)

    def test_fallback_when_changed(self):
        for same in [False,True]:
            ssh=Mock()
            ssh.call.side_effect=[ValueError('git_auth_required'),ValueError('checkout_changed')]
            with patch.object(git_bridge,'same_tip',return_value=same),patch.object(git_bridge,'bundle',side_effect=ValueError('fallback')):
                with self.assertRaisesRegex(ValueError,'fallback'):
                    git_bridge.call(ssh,'sync',repository=self.url,pull=True,branch='main',last_tip=self.sha)

    def test_dirty_tree_stops(self):
        ssh=Mock()
        ssh.call.side_effect=[ValueError('git_auth_required'),ValueError('inspect_tracked_changes')]
        with patch.object(git_bridge,'same_tip',return_value=True),self.assertRaisesRegex(ValueError,'inspect_tracked_changes'):
            git_bridge.call(ssh,'sync',repository=self.url,pull=True,branch='main',last_tip=self.sha)

    def test_platform_must_be_new_and_complete(self):
        d=self.root/'platforms/android-36'
        d.mkdir(parents=True)
        msg=b'''"Install Android SDK Platform 36 (revision 2)" finished.
Failed to find target with hash string 'android-36' in: /sdk'''
        self.assertIsNone(build_job.installed_target(msg,set(),self.root))
        for f in ('android.jar','package.xml'):(d/f).touch()
        self.assertEqual(build_job.installed_target(msg,set(),self.root),'android-36')
        self.assertIsNone(build_job.installed_target(msg,{'android-36'},self.root))
        self.assertIsNone(build_job.installed_target(msg+b'\n> Task :app:compile',set(),self.root))

    def test_only_check_retries_in_same_job(self):
        for enabled in [False,True]:
            d=self.root/str(enabled)
            d.mkdir()
            spec=dict(check_sdk_retry=enabled,command=['sh','gradlew'],commit=self.sha,
                      fingerprint='fp',config=str(d),config_sha256=ops.hashlib.sha256(b'{}').hexdigest())
            def git(*args):return self.sha if args[0]=='rev-parse' else ''
            with patch.object(build_job,'need',ops.need,create=True),patch.object(build_job,'fingerprint',return_value='fp',create=True),patch.object(build_job,'manifest',return_value={},create=True),patch.object(build_job,'installed_target',side_effect=['android-36','android-35']),patch.object(build_job.subprocess,'run',return_value=sp.CompletedProcess([],1)) as run, (d/'lock').open('w') as lock:
                build_job.gradle(d,spec,lock,d,git)
                self.assertEqual(run.call_count,3 if enabled else 1)

    def test_summary_never_forwards_log(self):
        (self.root/'build.log').write_text("private text\nWARNING: R8: Missing class hidden\nparsing kotlin metadata\n> Task :app:minifyReleaseWithR8")
        self.assertEqual(job_wait.build_summary(self.root,dict(status='running'))['progress'],'r8')
        self.assertEqual(job_wait.build_summary(self.root,dict(status='ready'))['warnings'],['kotlin_metadata','missing_classes'])

    def test_failed_worker_is_not_ssh_failure(self):
        failed=dict(status='failed',stage='gradle',error='CalledProcessError')
        ssh=Mock()
        ssh.run.return_value=sp.CompletedProcess([],0,json.dumps(failed).encode())
        self.assertEqual(Session.call(ssh,'wait',id='b'*32),failed)

    def test_browser_closed_on_invalid_source(self):
        with patch.object(sp,'run') as invoke,self.assertRaisesRegex(ValueError,'browser_source'):
            check.verify_isolated(self.url,dict(source='127.0.0.1',serial='dev'))
        invoke.assert_not_called()

    def test_only_positive_browser_signal(self):
        for code in [b'browser_stream',b'not_verified',b'']:
            with patch.object(sp,'run',return_value=sp.CompletedProcess([],0,code)),self.assertRaises(ValueError):
                check.verify_isolated(self.url,dict(source='8.8.8.8',serial='dev'))

    def test_firewall_first(self):
        with patch.object(ops,'guard',side_effect=ValueError('inspect_firewall')),patch.object(ops,'command') as command,self.assertRaises(ValueError):
            ops.prepare_device({})
        command.assert_not_called()

    def test_stop_if_images_changed(self):
        p=dict(containers=['web','android'],ports=[8000,5555],mounts=['/apk','/data'],images=['one','two'])
        objs=[dict(Name='/'+name,State=dict(Status='exited',Running=False),Image=im,
                   Mounts=[dict(Destination=mount,Source=mount)],
                   HostConfig=dict(PortBindings={str(port)+'/tcp':[dict(HostPort=str(port))]}))
              for name,im,mount,port in zip(p['containers'],p['images'],p['mounts'],p['ports'])]
        objs[1]['State']['Running']=True
        with patch.object(ops,'guard'),patch.object(ops,'command',return_value=json.dumps(objs)) as command,patch.object(ops,'device'):
            with self.assertRaisesRegex(ValueError,'verify_device_images'):
                ops.prepare_device(dict(p,images=[]))
            self.assertEqual(command.call_count,1)
            ops.prepare_device(p)
            command.assert_called_with('docker','start','web',timeout=40)
