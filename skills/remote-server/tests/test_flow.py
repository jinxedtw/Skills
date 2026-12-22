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
    def test_config_history(self):
        legacy='2026-12-22T09:26:32.008358+00:00'
        remote.registry(self.file,'project','Demo',dict(config_sync=dict(last_synced_at=legacy)))
        self.assertEqual(self.run_config('--brief')['last_synced_at'],'2026-12-22T17:26:32+08:00')
        (self.local/'a.json').write_text('[1]')
        pending=self.run_config('--brief')
        self.assertEqual(pending['changes'],{'modify':['a.json']})
        self.assertNotIn('tree',pending)
        self.assertEqual(self.run_config('--history')['total'],1)
        sent=self.run_config('--upload',pending['digest'])
        (self.online/'a.json').write_text('[2]')
        received=self.run_config('--download',self.run_config()['digest'])
        self.run_config()
        old=self.file.read_bytes()
        with patch.object(self,'call',side_effect=AssertionError('unexpected SSH')):
            history=self.run_config('--history','--limit','0')
            self.assertEqual(self.run_config('--history','--limit','1')['history'],history['history'][:1])
        self.assertEqual(old,self.file.read_bytes())
        rows=history['history']
        self.assertEqual([r['direction'] for r in rows],['download','upload','legacy'])
        self.assertEqual([r['at'] for r in rows],[received['synced_at'],sent['synced_at'],'2026-12-22T17:26:32+08:00'])
        self.assertEqual(rows[1]['changes'],pending['changes'])
        self.assertNotIn('[1]',str(rows))
        with self.assertRaisesRegex(ValueError,'invalid_arguments'):
            self.run_config('--history','--upload',pending['digest'])

    def test_replacement_review_and_history(self):
        self.run_config()
        (self.local/'a.json').unlink()
        new=self.local/'adConfig.json'
        new.write_text('{')
        with self.assertRaisesRegex(ValueError,'invalid_json'):self.run_config('--brief')
        new.write_text('{}')
        p=self.run_config('--brief')
        self.assertEqual(p['stage'],'review_config')
        self.assertEqual(p['changes'],{'add':['adConfig.json'],'delete':['a.json']})
        self.assertEqual(p['new_scope'],['adConfig.json'])
        self.assertFalse((self.online/new.name).exists())
        with self.assertRaisesRegex(ValueError,'candidate_changed'):self.run_config('--upload',p['digest'])
        new.write_text('[1]')
        with self.assertRaisesRegex(ValueError,'candidate_changed'):
            self.run_config('--validated',p['digest'],'--upload',p['digest'])
        self.assertEqual(self.run_config('--history')['total'],0)
        p=self.run_config('--brief')
        done=self.run_config('--validated',p['digest'],'--upload',p['digest'])
        self.assertEqual(done['stage'],'synced')
        self.assertFalse((self.online/'a.json').exists())
        self.assertEqual((self.online/new.name).read_bytes(),new.read_bytes())
        self.assertEqual(self.run_config('--history')['history'][0]['changes'],p['changes'])
        self.assertEqual(self.run_config()['stage'],'ready_to_edit')

    def test_explicit_setup(self):
        remote.registry(self.file,'project','Demo',dict(config_sync=dict(local_dir=None,files=[])))
        with self.assertRaisesRegex(ValueError,'config_setup'):self.run_config()
        result=self.run_config('--local-dir',str(self.local),'--include','a.json')
        self.assertEqual(result['stage'],'ready_to_edit')
        with self.assertRaisesRegex(ValueError,'verify_config_scope'):
            self.run_config('--local-dir',str(self.online))
        with self.assertRaisesRegex(ValueError,'verify_config_scope'):
            self.run_config('--include','extra.jks')
        (self.local/'sub').mkdir()
        (self.local/'sub/other.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'config_scope_changed'):self.run_config()
        self.assertEqual(self.run_config('--history')['total'],0)

    def test_failed_transfer_and_retry(self):
        self.run_config()
        (self.local/'a.json').write_text('[3]')
        p=self.run_config()
        with patch.object(config_io,'apply_files',side_effect=ValueError('config_rolled_back')):
            with self.assertRaisesRegex(ValueError,'config_rolled_back'):
                self.run_config('--upload',p['digest'])
        self.assertEqual(self.run_config('--history')['total'],0)
        with self.assertRaisesRegex(ValueError,'candidate_changed'):
            self.run_config('--upload',p['digest'])
        p=self.run_config()
        self.assertEqual(self.run_config('--upload',p['digest'])['stage'],'synced')
        self.assertEqual(self.run_config('--history')['total'],1)
        with self.assertRaisesRegex(ValueError,'candidate_changed'):
            self.run_config('--upload',p['digest'])
        self.assertEqual(self.run_config('--history')['total'],1)

    def test_repository_identity(self):
        identity=server_ops.origin_id
        url='https://git.example.invalid/group/Repo'
        for same in ['https://example:demo@git.example.invalid/group/Repo.git/',
                     'git@git.example.invalid:group/Repo.git','ssh://git@git.example.invalid/group/Repo']:
            self.assertEqual(identity(url),identity(same))
        for other in [url.lower(),url+'2',url.replace('git.','other.'),url.replace('/group',':444/group')]:
            self.assertNotEqual(identity(url),identity(other))
        with self.assertRaisesRegex(ValueError,'invalid_origin'):identity(url+'?x=1')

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
