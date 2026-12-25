import contextlib, io, json, os, subprocess as sp, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import remote, server_ops as ops


class Fake:
    calls=[]
    fingerprint='v1'
    def __init__(self,path,sid):
        self.server=remote.read(path)[2]['servers'][sid]
    def call(self,action,**params):
        self.calls.append(action)
        if action=='preflight':return dict(available_gb=7)
        if action=='identity':return {'version':'20.04'}
        if action=='device':return {'ready':True}
        if action=='sync':return dict(git_log='aaaaaaa Test fixture',commit='a'*40,config_sha256='x',fingerprint=self.fingerprint,untracked=0)
        if action=='start':return {'log_path':'/log'}
        if action=='wait':return dict(status='ready',artifacts=[dict(path='/out',size_bytes=42,sha256='a'*64)])
        if action=='deliver':
            if params['kind']=='check':return dict(version_name='1',version_code=1,package_name='demo',shared='/apk/result',install_status='success')
            return dict(upload=dict(status='success',remote_path='/out',download_url='https://mega.nz/file/demo#example'))
        raise AssertionError(action)


class Flow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'reg.json'
        Fake.calls=[];Fake.fingerprint='v1'
        isolated=patch.object(remote,'verify_isolated')
        self.isolated=isolated.start();self.addCleanup(isolated.stop)
        b=dict(module='app',channel_resolved=True,sdk_dir='/sdk',artifact_type='aab',delivery_type='zip',command=['sh','gradlew',':app:bundleRelease'],package_environment='production',upload=dict(owner='project',execution_user='root',remote_dir='/builds'),environment_commands={'test':['sh','gradlew',':app:assembleDebug']},verified_profile=dict(package='demo',certificate='a'*64))
        r=dict(web_container='web',android_container='android',web_port=8000,adb_port=5555,apk_dir='/apk',data_dir='/data',serial='demo:5555',allowed_source_ip='192.0.2.1')
        p=dict(build=b,server_id='s',initialized=True,project_dir='/project',last_sync={'branch':'main'},repository='https://example.invalid/a/b',config_sync=dict(remote_root='/project/config'))
        self.path.write_text(json.dumps(dict(schema_version=2,servers={'s':dict(host='example.invalid',username='ubuntu',review=r)},projects={'Demo':p},jobs={})))
    def invoke(self,*args):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),patch.object(remote,'Session',Fake):
            remote.main([*args,'--file',str(self.path)])
        return json.loads(out.getvalue().splitlines()[-1])
    def test_git_log(self):
        for args in [('pack','Demo'),('check','Demo','测试包')]:
            out=io.StringIO()
            with contextlib.redirect_stdout(out),patch.object(remote,'Session',Fake):
                remote.main([*args,'--file',str(self.path)])
            events=[json.loads(line) for line in out.getvalue().splitlines()]
            logs=[e for e in events if e.get('stage')=='git_log']
            self.assertEqual(len(logs),1)
            self.assertEqual((logs[0]['state'],logs[0]['branch'],logs[0]['git_log']),('RUNNING','main','aaaaaaa Test fixture'))

    def test_pdf33_flavor(self):
        remote.registry(self.path,'project','Demo',dict(build=dict(apk_flavor='okqwe',environment_commands=dict(production=['sh','gradlew',':app:assembleOkqweRelease']))))
        self.assertEqual(self.invoke('check','Demo','正式包')['task'],':app:assembleOkqweRelease')

    def test_all_pack_release_only(self):
        data=json.loads(self.path.read_text())
        data['projects']['Demo']['build']['package_environment']='test'
        data['projects']['PDF33']=data['projects']['Demo']
        self.path.write_text(json.dumps(data))
        for args in [('pack','pdf33','测试包'),('发包','Demo','--debug'),('demo','打包','测试包','--plan')]:
            with self.assertRaisesRegex(ValueError,'pack_release_only'):
                self.invoke(*args)
        for project in ('PDF33','Demo'):
            self.assertEqual(self.invoke('pack',project,'--plan')['plan']['build_type'],'release')
        self.assertFalse(Fake.calls)

    def test_pack_conflicting_channel_stops_before_connection(self):
        with self.assertRaisesRegex(ValueError,'pack_channel_conflict'):
            self.invoke('pack','Demo','渠道=alpha','渠道=beta')
        remote.registry(self.path,'project','Demo',dict(build=dict(channel='alpha')))
        with self.assertRaisesRegex(ValueError,'pack_channel_conflict'):
            self.invoke('pack','Demo','无渠道')
        self.assertFalse(Fake.calls)

    def test_pack_defaults_to_aab_even_after_apk(self):
        remote.registry(self.path,'project','Demo',dict(build=dict(artifact_type='apk')))
        for args in [('pack','Demo'),('Demo','打包'),('发包','Demo','正式包')]:
            self.assertEqual(self.invoke(*args,'--plan')['plan']['artifact_type'],'aab')
        for flag in ('APK','apk','--apk'):
            self.assertEqual(self.invoke('pack','Demo',flag,'--plan')['plan']['artifact_type'],'apk')
        self.assertEqual(self.invoke('check','Demo','测试包','--plan')['plan']['artifact_type'],'apk')

    def test_mongo_bundle(self):
        folder=self.path.parent
        (folder/'mongo.properties').write_text('flavor=okqwe\n')
        text='create(mongo.getProperty("flavor"))'
        self.assertEqual(ops.pack_flavor(text,folder),'okqwe')
        project=json.loads(self.path.read_text())['projects']['Demo']
        b=project['build']
        b.pop('command')
        b.pop('channel_resolved')
        b.update(packaging='mongo_bundle',apk_flavor='okqwe')
        b['upload']['owner']='skill'
        sync=dict(commit='a',fingerprint='x',config_sha256='y',has_flavors=True,configured_flavor='okqwe')
        plan=self.invoke('pack','Demo','--plan')['plan']
        plan.pop('channel_resolved',None)
        spec=remote.spec_for(project,plan,'pack',sync)
        self.assertTrue(spec['mongo_bundle'])
        b['aab_heap_gb']=5
        self.assertIn('-Dorg.gradle.jvmargs=-Xmx5g -Dfile.encoding=UTF-8',remote.spec_for(project,plan,'pack',sync)['command'])
        b['aab_heap_gb']='unsafe'
        with self.assertRaisesRegex(ValueError,'review_task_flags'):
            remote.spec_for(project,plan,'pack',sync)
        self.assertEqual(spec['command'][2],':app:bundleOkqweRelease')
        self.assertEqual(spec['output'],'app/build/outputs/bundle/okqweRelease')

    def test_pack_channels(self):
        project=json.loads(self.path.read_text())['projects']['Demo']
        build=project['build']
        build.pop('channel_resolved')
        build.pop('command')
        sync=dict(commit='a',fingerprint='x',config_sha256='y',has_flavors=True)
        plan=self.invoke('pack','Demo','--plan')['plan']
        plan.pop('channel_resolved',None)
        with self.assertRaisesRegex(ValueError,'pack_channel_unresolved'):
            remote.spec_for(project,plan,'pack',sync)
        folder=self.path.parent
        (folder/'env.properties').write_text('flavor=wack\n')
        sync['configured_flavor']=ops.pack_flavor('create(aa.getProperty("flavor"))',folder)
        for typ,task,output in [('apk','assembleWackRelease','apk/wack/release'),('aab','bundleWackRelease','bundle/wackRelease')]:
            spec=remote.spec_for(project,dict(plan,artifact_type=typ),'pack',sync)
            self.assertEqual(spec['command'][2],':app:'+task)
            self.assertEqual(spec['output'],'app/build/outputs/'+output)
        for other in ('other',None):
            with self.assertRaisesRegex(ValueError,'pack_channel_conflict'):
                remote.spec_for(project,dict(plan,channel=other,channel_resolved=True),'pack',sync)
        for task in ('bundleRelease','bundleWackDebug','bundleOtherRelease'):
            build['command']=['sh','gradlew',':app:'+task]
            with self.assertRaisesRegex(ValueError,'review_task_mapping'):
                remote.spec_for(project,plan.copy(),'pack',sync)

    def test_pack_resume_rejects_test_and_wrong_channel(self):
        plan=self.invoke('pack','Demo','--plan')['plan']
        job=dict(kind='pack',stage='gradle',package_environment='test',build_type='debug',artifact_type='aab',
                 plan=plan,command=['sh','gradlew',':app:bundleWrongRelease'])
        jid=remote.registry(self.path,'begin','Demo',job)['id']
        with self.assertRaisesRegex(ValueError,'pack_release_only'):
            self.invoke('pack','Demo','--resume',jid)
        remote.registry(self.path,'record',jid,dict(package_environment='production',build_type='release'))
        with self.assertRaisesRegex(ValueError,'resume_channel_conflict'):
            self.invoke('pack','Demo','--resume',jid)
        self.assertFalse(Fake.calls)

    def test_isolated_check(self):
        args=['检查','Demo','测试包']
        with patch.object(remote,'verify_isolated') as verify,patch.object(remote,'confirm_browser') as manual:
            token=self.invoke(*args)['digest']
            self.assertEqual(self.invoke(*args,'--reviewed',token)['stage'],'installed')
            self.assertEqual(verify.call_count,2)
            manual.assert_not_called()

    def test_isolated_failure_stops_install(self):
        with patch.object(remote,'verify_isolated',side_effect=ValueError('browser_stream')):
            with self.assertRaisesRegex(ValueError,'browser_stream'):
                self.invoke('check','Demo','测试包','--isolated')
        self.assertNotIn('start',Fake.calls)
        self.assertNotIn('deliver',Fake.calls)

    def test_check(self):
        self.assertEqual(self.invoke('检查','Demo')['stage'],'need_parameters')
        self.assertNotIn('sync',Fake.calls)
        args=['check','Demo','测试包','--interactive']
        token=self.invoke(*args)['digest']
        with patch.object(remote,'confirm_browser',side_effect=ValueError('blocked')),self.assertRaises(ValueError):
            self.invoke(*args,'--reviewed',token)
        self.assertNotIn('deliver',Fake.calls)
        jid=self.invoke(*args)['ids'][0]
        with patch.object(remote,'confirm_browser'):
            self.assertEqual(self.invoke(*args,'--resume',jid)['stage'],'installed')
            self.assertEqual(Fake.calls.count('start'),1)
            self.assertEqual(self.invoke(*args)['stage'],'installed')
        Fake.fingerprint='v2'
        self.assertEqual(self.invoke(*args)['stage'],'review_inputs')
    def test_read_only_preflight(self):
        before=self.path.read_bytes()
        with patch.object(remote.git_bridge,'call',wraps=remote.git_bridge.call) as sync:
            result=self.invoke('pack','Demo','--preflight')
        self.assertFalse(sync.call_args.kwargs['pull'])
        self.assertEqual(result['stage'],'preflight')
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(Fake.calls,['identity','sync','preflight'])

    def test_preflight_invalid_options(self):
        for args in [('--resume','abc'),('--reviewed','abc'),('--plan',),('--debug',)]:
            with self.assertRaises(ValueError):self.invoke('pack','Demo','--preflight',*args)
        self.assertFalse(Fake.calls)

    def test_pack(self):
        token=self.invoke('发包','Demo')['digest']
        result=self.invoke('Demo','打包','--reviewed',token)
        self.assertEqual(result['stage'],'delivered')
        self.assertEqual((result['branch'],result['git_log']),('main','aaaaaaa Test fixture'))
        self.assertEqual(result['remote_path'],'/out')
        self.assertEqual(result['download_url'],'https://mega.nz/file/demo#example')
        self.assertNotIn('device',Fake.calls)
    def test_pack_after_init(self):
        token=self.invoke('pack','Demo')['digest']
        data=json.loads(self.path.read_text())
        data['projects']['Demo'].update(initialized=False,last_sync=dict(branch='main',commit='a'*40))
        self.path.write_text(json.dumps(data))
        ssh=Fake(self.path,'s')
        ssh.initial_git_log='aaaaaaa From initialization'
        with patch.object(remote.initialize,'run',return_value=ssh):
            result=self.invoke('pack','Demo','--reviewed',token)
        self.assertEqual(result['git_log'],ssh.initial_git_log)
    def test_brief_pack(self):
        args=['pack','Demo','--brief']
        review=self.invoke(*args)
        self.assertEqual(review['stage'],'review_inputs')
        out=io.StringIO()
        original=Fake.call
        def wait(session,action,**params):
            result=original(session,action,**params)
            if action=='wait':result['progress']='r8'
            return result
        with contextlib.redirect_stdout(out),patch.object(remote,'Session',Fake),patch.object(Fake,'call',wait):
            remote.main([*args,'--file',str(self.path),'--reviewed',review['digest']])
        events=[json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([e['stage'] for e in events],['connecting','git_log','delivered'])
        self.assertEqual(events[1]['git_log'],events[2]['git_log'])
        self.assertEqual(events[2]['remote_path'],'/out')
        self.assertEqual(events[2]['download_url'],'https://mega.nz/file/demo#example')
        self.assertEqual(Fake.calls.count('start'),1)
        self.assertEqual(Fake.calls.count('deliver'),1)
        self.assertEqual(self.invoke('pack','Demo')['stage'],'delivered')
        self.assertFalse(remote.status.metrics['brief'])

    def test_brief_failure(self):
        args=['pack','Demo','--brief']
        review=self.invoke(*args)
        original=Fake.call
        def fail(session,action,**params):
            if action=='wait':
                return dict(status='failed',stage='gradle',error='fixture',progress='compile')
            return original(session,action,**params)
        with patch.object(Fake,'call',fail):
            event=self.invoke(*args,'--reviewed',review['digest'])
        self.assertEqual((event['state'],event['at'],event['error']),('FAILED','gradle','fixture'))
        self.assertNotIn('deliver',Fake.calls)

    def test_pack_resume_log(self):
        token=self.invoke('pack','Demo','--brief')['digest']
        original=Fake.call
        def interrupted(session,action,**params):
            if action=='wait':raise ValueError('session_interrupted_or_sudo_failed')
            return original(session,action,**params)
        with patch.object(Fake,'call',interrupted),self.assertRaisesRegex(ValueError,'session_interrupted'):
            self.invoke('pack','Demo','--brief','--reviewed',token)
        jid=self.invoke('pack','Demo','--brief')['ids'][0]
        Fake.calls.clear()
        result=self.invoke('pack','Demo','--brief','--resume',jid)
        self.assertEqual(result['git_log'],'aaaaaaa Test fixture')
        self.assertNotIn('sync',Fake.calls)
        self.assertNotIn('start',Fake.calls)
    def test_local(self):
        raw=self.path.read_bytes()
        self.invoke('列表');self.invoke('check','Demo','--debug','--plan')
        self.assertEqual(raw,self.path.read_bytes());self.assertFalse(Fake.calls)
    def test_resume_start(self):
        args=['check','Demo','测试包','--interactive']
        token=self.invoke(*args)['digest']
        original=Fake.call
        def interrupted(session,action,**params):
            if action=='start':
                (self.path.parent/'request.json').write_text(json.dumps(params['spec']))
                (self.path.parent/'state.json').write_text(json.dumps(dict(status='running')))
                Fake.calls.append(action)
                raise ValueError('session_interrupted_or_sudo_failed')
            if action=='probe_job':return ops.probe_job(self.path.parent,params['expected'])
            return original(session,action,**params)
        with patch.object(Fake,'call',interrupted),patch.object(remote,'confirm_browser'):
            with self.assertRaisesRegex(ValueError,'session_interrupted'):
                self.invoke(*args,'--reviewed',token)
            jid=self.invoke(*args)['ids'][0]
            with self.assertRaisesRegex(ValueError,'job_mismatch'):ops.probe_job(self.path.parent,'different')
            self.assertEqual(self.invoke(*args,'--resume',jid)['stage'],'installed')
            self.assertEqual(Fake.calls.count('start'),1)
    def test_setup(self):
        data=json.loads(self.path.read_text());p=data['projects']['Demo']
        for obj,key,err in [(p['build'],'sdk_dir','sdk_setup'),(p,'config_sync','config_setup')]:
            obj.pop(key);self.path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError,err):self.invoke('check','Demo','测试包')
        self.assertFalse(Fake.calls)
    def test_slow_browser(self):
        args=['check','Demo','正式包']
        remote.registry(self.path,'project','Demo',dict(build=dict(environment_commands=dict(production=['sh','gradlew',':app:assembleRelease']))))
        token=self.invoke(*args)['digest']
        from types import SimpleNamespace
        from unittest.mock import Mock
        with patch.object(remote,'confirm_browser'),patch.object(remote,'time',SimpleNamespace(monotonic=Mock(side_effect=[0,120,121]))):
            self.assertEqual(self.invoke(*args,'--reviewed',token)['stage'],'installed')
    def test_config_compare(self):
        local=self.path.parent/'local';local.mkdir();(local/'file').write_text('data')
        (local/'existing.jks').write_text('fixture')
        remote.registry(self.path,'project','Demo',dict(config_sync=dict(local_dir=str(local.resolve()),files=['file'])))
        original=Fake.call
        def compare(session,action,**params):
            if action=='config':return dict(files={},cleaned=0,signatures=remote.config.signature_hashes(local.resolve()))
            return original(session,action,**params)
        with patch.object(Fake,'call',compare):self.assertEqual(self.invoke('配置','Demo')['differences'],['file'])
    def test_case_insensitive_project(self):
        self.assertEqual(self.invoke('列表','dEmO')['project'],'Demo')
        self.assertEqual(self.invoke('init','demo','--plan')['project'],'Demo')
        remote.registry(self.path,'project','DEMO',dict(project_mode='existing'))
        self.assertEqual(list(remote.read(self.path)[2]['projects']),['Demo'])
        jid=remote.registry(self.path,'begin','demo',dict(kind='check'))['id']
        self.assertEqual(self.invoke('history','DeMo')['project'],'Demo')
        self.assertEqual(self.invoke('检查','DEMO','测试包')['ids'],[jid])
        self.assertFalse(Fake.calls)
    def test_case_collision(self):
        data=json.loads(self.path.read_text())
        data['projects']['demo']=data['projects']['Demo']
        self.path.write_text(json.dumps(data))
        for action in ['list','init','pack']:
            with self.assertRaisesRegex(ValueError,'ambiguous_project'):self.invoke(action,'Demo')
        with self.assertRaisesRegex(ValueError,'ambiguous_project'):remote.registry(self.path,'project','DEMO',{})
        self.assertFalse(Fake.calls)
    def test_worker(self):
        folder=self.path.parent/'project';folder.mkdir()
        def git(*args):return sp.check_output(['git',*args],cwd=folder,text=True).strip()
        git('init','-q');(folder/'gradlew').write_text('mkdir -p out; echo demo >out/app.apk\n')
        git('add','gradlew');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
        previous=Path.cwd()
        try:
            os.chdir(folder);fingerprint=ops.fingerprint()
        finally:os.chdir(previous)
        worker=self.path.parent/'worker.py';worker.write_text(Path(ops.__file__).read_text()+'\n'+(remote.HERE/'build_job.py').read_text())
        spec=dict(command=['sh','gradlew',':app:assembleDebug'],type='apk',output='out',commit=git('rev-parse','HEAD'),fingerprint=fingerprint)
        for expected in ('ready','failed'):
            task=self.path.parent/expected;task.mkdir();(task/'request.json').write_text(json.dumps(spec))
            sp.run([sys.executable,'-c','import worker,pathlib,sys;worker.worker(pathlib.Path(sys.argv[1]),open(".git/lock","a"))',str(task)],cwd=folder,env=dict(os.environ,PYTHONPATH=str(self.path.parent)),capture_output=True)
            self.assertEqual(json.loads((task/'state.json').read_text())['status'],expected)
            (folder/'gradlew').write_text('exit 1')

if __name__=='__main__':unittest.main()
