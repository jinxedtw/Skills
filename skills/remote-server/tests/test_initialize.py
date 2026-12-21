import contextlib,io,json,os,subprocess as sp,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import remote,initialize as init,server_ops


class Init(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve();self.file=self.root/'registry.json'
        self.ops=vars(server_ops).copy()
        exec((remote.HERE/'init_ops.py').read_text(),self.ops)
        self.url='https://example.invalid/group/demo'
        self.src=self.root/'src';self.src.mkdir();self.base=self.root/'work';self.base.mkdir()
        self.git(self.src,'init','-q','-b','main')
        (self.src/'env').mkdir();(self.src/'env/file').write_text('a');self.commit()
        self.git(self.src,'branch','devB')
        self.options=dict(mode='existing',name='demo',branch='main',repository=self.url,config_dir='env')
        self.addCleanup(os.chdir,Path.cwd())
        env=patch.dict(os.environ,{'GIT_TERMINAL_PROMPT':'0'});env.start();self.addCleanup(env.stop)
        for name,branch in [('Demo','main'),('DemoB','devB')]:
            self.git(self.base,'clone','-q','-b',branch,str(self.src),name)
        original=self.ops['origin_id']
        self.ops['origin_id']=lambda value:original(self.url if value==str(self.src) else value)
    def git(self,path,*args):
        return sp.check_output(['git','-C',str(path),'-c','user.name=Test','-c','user.email=test@example.invalid',*args],text=True,stderr=sp.PIPE).strip()
    def commit(self):
        self.git(self.src,'add','.');self.git(self.src,'commit','-qm','fixture')
    def execute(self,**args):
        return self.ops['initialize_remote'](dict(self.options,**args),[self.base])
    def test_shared(self):
        self.assertEqual(self.execute()['change'],'current')
        (self.src/'env/file').write_text('b');self.commit()
        result=self.execute()
        self.assertEqual(result['change'],'updated')
        self.assertEqual(result['git_log'],self.git(self.src,'log','-1','--format=%h %ci %an %s'))
        self.assertEqual((self.base/'DemoB/env/file').read_text(),'a')
        self.assertEqual(self.execute(name='DemoB',branch='devB')['branch'],'devB')
        self.assertEqual(self.execute(name='DemoB',branch='devb')['stage'],'branch_conflict')
    def test_protect(self):
        (self.base/'Demo/env/file').write_text('mine')
        self.assertEqual(self.execute()['stage'],'tracked_changes')
        with self.assertRaisesRegex(ValueError,'wrong_origin'):self.execute(repository=self.url+'2')
        with self.assertRaisesRegex(ValueError,'directory_in_use'):self.execute(occupied=[str(self.base/'Demo')])
        self.assertEqual(self.execute(name='other')['stage'],'choose_directory')
    def test_docs(self):
        (self.base/'Demo/AGENTS.md').write_text('local rules')
        r=self.execute();self.assertEqual(r['stage'],'review_docs')
        self.assertEqual(self.execute(reviewed=r['digest'])['stage'],'initialized')
    def test_clone(self):
        orig=self.ops['command']
        def local(*args,**kw):
            if args[:2]==('git','clone'):args=(*args[:-2],str(self.src),args[-1])
            return orig(*args,**kw)
        self.ops['command']=local
        self.assertEqual(self.execute(name='New',mode='new')['change'],'cloned')
    def invoke(self,*words):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):remote.main(['init','Demo',*words,'--file',str(self.file)])
        return [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')][-1]
    def test_cli(self):
        parent=self
        class Transport:
            fingerprint='SHA256:fixture'
            def __init__(self,path,sid,bootstrap):self.server=init.read(path)[2]['servers'][sid]
            def call(self,action,**params):
                if action=='identity':return {'version':'24.04'}
                return parent.execute(**params)
        with patch.object(init,'Session',Transport),patch.object(init,'detect',return_value=dict(repository=self.url,config_dir='env',branch='main')):
            self.assertIn('server',self.invoke('--plan')['missing']);self.assertFalse(self.file.exists())
            r=self.invoke('--target','ubuntu@example.invalid','--auth','agent','--mode','existing')
            self.assertEqual(r['stage'],'initialized');self.assertEqual(self.invoke('--status'),r)
            self.assertEqual(self.invoke()['status'],'已是最新')
            (self.base/'Demo/env/file').write_text('changed')
            self.assertEqual(self.invoke()['stage'],'tracked_changes');self.assertNotIn('commit',self.invoke('--status'))
    def test_failure_status(self):
        with patch.object(init,'Session',side_effect=ValueError('SSH: permission denied')),patch.object(init,'detect',return_value=dict(repository=self.url,config_dir='env')):
            r=self.invoke('--target','ubuntu@example.invalid','--auth','agent','--mode','existing')
            self.assertEqual(r['phase'],'ssh');self.assertEqual(r['stage'],'failed')
            self.assertEqual(self.invoke('状态'),r)
            self.assertFalse(init.read(self.file)[2]['projects']['Demo']['initialized'])
    def test_missing_upstream(self):
        self.git(self.base/'Demo','branch','--unset-upstream')
        with self.assertRaisesRegex(ValueError,'verify_upstream'):self.execute()
    def test_clean(self):
        self.assertEqual(init.clean_repo('https://example:secret@example.invalid/group/demo'),self.url)
