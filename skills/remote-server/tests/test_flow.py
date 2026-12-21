import sys,subprocess as sp,tempfile,unittest,json,contextlib,io,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import remote,config_io,git_bridge,server_ops,initialize

class Test(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.local=self.root/'local';self.online=self.root/'online'
        for folder in (self.local,self.online):
            folder.mkdir();(folder/'a.json').write_text('{}');(folder/'extra.jks').write_text('excluded')
        self.file=self.root/'data.json'
        self.server=dict(host='example.invalid',username='demo')
        project=dict(initialized=True,server_id='s',project_dir='/project',last_sync=dict(branch='main'),repository='https://example.invalid/group/repo',config_sync=dict(remote_root='/project/env',local_dir=str(self.local),files=['a.json']))
        self.file.write_text(json.dumps(dict(schema_version=2,projects=dict(Demo=project),servers=dict(s=self.server),jobs={})))
    def call(self,action,**p):
        if action=='identity':return dict(version='24.04')
        with patch.object(config_io,'clean_ds',server_ops.clean_ds,create=True),patch.object(Path,'home',return_value=self.root):
            return config_io.config_action(p,self.online)
    def run_config(self,*args):
        self.server=remote.read(self.file)[2]['servers']['s'];buf=io.StringIO()
        with patch.object(remote,'Session',return_value=self),contextlib.redirect_stdout(buf):remote.main(['config','demo','--file',str(self.file),*args])
        self.assertNotIn('excluded',buf.getvalue());return json.loads(buf.getvalue().splitlines()[-1])
    def test_signature_comparison(self):
        self.assertEqual(self.run_config()['signatures']['status'],'match')
        local=self.local/'extra.jks';online=self.online/'extra.jks'
        local.write_bytes(b'different')
        r=self.run_config()
        self.assertEqual(r['stage'],'review_sign')
        self.assertEqual(r['signatures']['different'],['extra.jks'])
        local.unlink()
        self.assertEqual(self.run_config()['signatures']['missing_local'],['extra.jks'])
        online.unlink()
        self.assertEqual(self.run_config()['stage'],'confirm_sign')
        self.assertEqual(self.run_config('--skip-sign')['signatures']['status'],'missing_both')
        local.write_bytes(b'x')
        self.assertEqual(self.run_config()['signatures']['missing_remote'],['extra.jks'])
        online.touch()
        self.assertEqual(self.run_config()['signatures']['invalid'],['extra.jks'])
        self.assertEqual(local.read_bytes(),b'x')
    def test_signature_change_after_confirmation(self):
        self.run_config()
        (self.local/'a.json').write_text('[]')
        pending=self.run_config()
        for folder in (self.local,self.online):
            (folder/'extra.jks').write_bytes(b'new')
        with self.assertRaisesRegex(ValueError,'candidate_changed'):
            self.run_config('--upload',pending['digest'])
        self.assertEqual((self.online/'a.json').read_text(),'{}')
    def test_sync(self):
        self.assertEqual(self.run_config()['stage'],'ready_to_edit')
        (self.local/'a.json').write_text('{"v":2}')
        event=self.run_config();self.assertEqual(event['state'],'NEED_CONFIRM')
        self.assertEqual((self.online/'a.json').read_text(),'{}')
        self.assertEqual(self.run_config('--upload',event['digest'])['stage'],'synced')
        (self.online/'a.json').write_text('{"v":3}')
        r=self.run_config();self.assertEqual(r['stage'],'confirm_download')
        self.run_config('--download',r['digest'])
        self.assertEqual((self.local/'a.json').read_text(),'{"v":3}')
        self.assertEqual(self.run_config('--stats')['metrics']['state'],'SUCCESS')
    def test_stale(self):
        self.run_config();(self.local/'a.json').write_text('[]');event=self.run_config()
        (self.online/'a.json').write_text('[2]')
        with self.assertRaisesRegex(ValueError,'candidate_changed'):self.run_config('--upload',event['digest'])
        self.assertEqual((self.online/'a.json').read_text(),'[2]')
    def test_rollback(self):
        old={'a.json':b'{}','b.json':b'[]'};(self.local/'b.json').write_bytes(old['b.json'])
        replace=config_io.replace_one
        def fail(root,name,value,meta):
            if name=='b.json':raise OSError()
            replace(root,name,value,meta)
        with patch.object(config_io,'replace_one',fail),self.assertRaisesRegex(ValueError,'config_rolled_back'):
            config_io.apply_files(self.local,list(old),old,dict.fromkeys(old,b'[1]'),self.root/'backups')
        self.assertEqual(config_io.files(self.local,list(old)),old)
    def test_cancel(self):
        with patch.object(git_bridge.sp,'run',return_value=sp.CompletedProcess([],2)),patch.object(git_bridge,'BASE',self.root):
            (self.root/'bin').mkdir();(self.root/'bin/git-prompt').touch(mode=0o700)
            with self.assertRaisesRegex(ValueError,'git_prompt_cancelled'):git_bridge.prompt('login','https://example.invalid/demo')
    def test_reject(self):
        a=remote.parse(['init','Demo','--repository','https://user:example@example.invalid'])
        with self.assertRaisesRegex(ValueError,'use_clean_repository'):initialize.plan(a,dict(servers={}),dict(initialized=True))
    def test_auth_retry(self):
        ok=sp.CompletedProcess([],0,b'',b'')
        denied=sp.CompletedProcess([],128,b'',b'Authentication failed')
        url='https://example.invalid/demo'
        with patch.object(git_bridge.sp,'run',side_effect=[ok,ok,denied,denied,ok,ok,ok]),patch.object(git_bridge,'prompt') as ask:
            git_bridge.bundle(self.root,url,'main')
            self.assertEqual([c.args for c in ask.call_args_list],[('login',url),('retry',url)])

    def test_stop_on_cancel_or_network_failure(self):
        for error,reason in [(b'could not read Username','git_prompt_cancelled'),(b'network timeout','mac_git_fetch_failed')]:
            ok=sp.CompletedProcess([],0,b'',b'')
            failure=sp.CompletedProcess([],128,b'',error)
            with patch.object(git_bridge.sp,'run',side_effect=[ok,ok,failure]),patch.object(git_bridge,'prompt',side_effect=ValueError('git_prompt_cancelled')) as ask:
                with self.assertRaisesRegex(ValueError,reason):git_bridge.bundle(self.root,'https://example.invalid/demo','main')
                self.assertEqual(ask.call_count,int(reason=='git_prompt_cancelled'))

    def test_bundle(self):
        def git(*args):return sp.check_output(['/usr/bin/git','-C',str(self.local),*args],stderr=sp.PIPE)
        git('init','-b','main');git('add','a.json');git('-c','user.name=Demo','-c','user.email=demo@example.invalid','commit','-m','demo');git('branch','other')
        original=sp.run
        def simulate(args,**kw):
            return original([str(self.local) if arg=='https://example.invalid/demo' else arg for arg in args],**kw)
        target=self.root/'mac';target.mkdir()
        with patch.object(sp,'run',simulate):file,branch=git_bridge.bundle(target,'https://example.invalid/demo',None)
        self.assertEqual(branch,'main');self.assertNotIn(b'other',git('bundle','list-heads',str(file)))
        git('clone',str(file),str(self.root/'clone'));self.assertTrue((self.root/'clone/a.json').exists())
