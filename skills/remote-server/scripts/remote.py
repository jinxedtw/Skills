"""Public CLI. Each request resolves one project and uses one authenticated transport."""
import argparse
import initialize,git_bridge
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import status,errors
from check import display_device,confirm_browser,verify_isolated
from pack import spec_for, pack_task
from status import event as emit
import subprocess as sp
import sys
import time
from command import normalize
from registry import read, now, require, pick, project_name
from connect import BASE
from session import Session
import config
import registry as registry_store

HERE=Path(__file__).resolve().parent
MENU='列表 list · 历史 history · 初始化 init · 发包/打包 pack · 检查 check · 配置 config · 签名 sign <项目> --output-dir <远端目录> --local-dir <本地目录> · 帮助 help'


def registry(path,action,name=None,patch=None,*extra):
    require(not extra or len(extra)==2 and extra[0]=='--limit','invalid_arguments')
    args=argparse.Namespace(file=path,action=action,name=name,limit=int(extra[1]) if extra else 10)
    try:
        # Keep JSON value semantics without launching an interpreter for each stage.
        result=registry_store.operate(args,json.loads(json.dumps(patch)) if patch is not None else None)
        return json.loads(json.dumps(result))
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        if str(exc) in ('ambiguous_project','unknown project'):
            raise ValueError(str(exc)) from None
        raise ValueError('registry_'+action+'_failed') from None


class Parser(argparse.ArgumentParser):
    def error(self,message):
        raise ValueError('invalid_arguments')


def parse(argv):
    words=normalize(argv)
    kind=words.pop(0)
    parser=Parser(prog='remote.py '+kind)
    if kind=='sign':
        parser.allow_abbrev=False
        parser.add_argument('project',nargs='?')
        parser.add_argument('--server')
        parser.add_argument('--file',type=Path,default=BASE/'build-services.json')
        parser.add_argument('--output-dir')
        parser.add_argument('--local-dir')
        parser.add_argument('--resume-sha256')
        parser.add_argument('--filename',default='release.jks')
        parser.add_argument('--alias',default='release')
        parser.add_argument('--check-only',action='store_true')
        return parser.parse_args(words,namespace=argparse.Namespace(kind=kind))
    if kind in ('config','init'):
        parser.add_argument('--skip-sign',action='store_true')
    parser.add_argument('name',nargs='?')
    parser.add_argument('--file',type=Path,default=BASE/'build-services.json')
    parser.add_argument('--limit',type=int,default=5)
    parser.add_argument('--stats',action='store_true')
    if kind=='config':
        parser.allow_abbrev=False
        parser.add_argument('--validated')
        parser.add_argument('--brief',action='store_true')
        parser.add_argument('--history',action='store_true',help='local sync times, --limit 0 for all')
        parser.add_argument('--local-dir')
        parser.add_argument('--include',action='append',default=[],metavar='RELATIVE_FILE')
        g=parser.add_mutually_exclusive_group()
        for action in ('upload','download'):g.add_argument('--'+action)
    if kind in ('init','pack','check','config'):initialize.arguments(parser)
    parser.add_argument('--resume')
    parser.add_argument('--reviewed')
    if kind in ('pack','check'):
        parser.add_argument('--brief',action='store_true',help='omit routine start and progress events')
    if kind=='pack':
        parser.add_argument('--preflight',action='store_true')
    if kind=='check':
        mode=parser.add_mutually_exclusive_group()
        mode.add_argument('--isolated',dest='isolated',action='store_true',default=True)
        mode.add_argument('--interactive',dest='isolated',action='store_false')
    parser.add_argument('--plan',action='store_true')
    parser.add_argument('--channel',action='append')
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--debug',dest='env',action='store_const',const='test')
    group.add_argument('--release',dest='env',action='store_const',const='production')
    group=parser.add_mutually_exclusive_group()
    for t in ('apk','aab'):
        group.add_argument('--'+t,dest='artifact',action='store_const',const=t)
    aliases={'正式包':'--release','测试包':'--debug','APK':'--apk','AAB':'--aab','apk':'--apk','aab':'--aab','无渠道':'--channel='}
    if kind=='init' and words[1:2]==['状态']:words[1]='--status'
    args=parser.parse_args([aliases.get(w,w.replace('渠道=','--channel=',1) if w.startswith('渠道=') else w) for w in words])
    if kind=='config' and (args.upload or args.download):
        require(not (args.local_dir or args.include),'invalid_arguments')
    if getattr(args,'preflight',False):
        require(not (args.resume or args.reviewed or args.plan or args.stats or args.status),'invalid_arguments')
    if args.channel:
        if kind=='pack':
            require(len(set(args.channel))==1,'pack_channel_conflict')
        args.channel=args.channel[-1]
    args.file=args.file.expanduser().absolute()
    require(kind in ('pack','check') or not (args.env or args.artifact or args.resume or args.channel is not None or args.reviewed),'unexpected_build_option')
    require(not args.file.is_symlink(),'unsafe_registry')
    if kind not in ('history','list','help'):
        require(args.name,'need_project')
    if args.name:
        require(re.fullmatch(r'[A-Za-z0-9_.-]+',args.name) and args.name not in ('.','..'),'invalid_project')
    args.kind=kind
    return args


def build_plan(a):
    request={'kind':a.kind}
    if a.env: request['package_environment']=a.env
    if a.artifact: request['artifact_type']=a.artifact
    if a.channel is not None: request['channel']=a.channel or None
    return registry(a.file,'plan',a.name,request)


def main(argv):
    os.umask(0o077)
    a=parse(argv)
    if a.kind=='sign':
        import signing
        return signing.run(a,emit)
    if a.kind=='config' and a.history:
        require(a.limit>=0 and not (a.upload or a.download or a.validated or a.local_dir or a.include
                or a.stats or a.status or a.plan or a.skip_sign),'invalid_arguments')
        data=read(a.file)[2]
        name=project_name(data,a.name)
        require(name in data['projects'],'unknown project')
        return config.history(name,data['projects'][name].get('config_sync',{}),a.limit)
    if a.stats:
        path=status.path(a)
        emit(stage='stats',metrics=json.loads(path.read_text()) if path.is_file() else None)
        return
    status.begin(a)
    try:
        return execute(a)
    except (ValueError,OSError,KeyError,TypeError,sp.SubprocessError):
        status.count('errors');status.metrics['state']='FAILED'
        raise
    finally:
        try:status.finish(a)
        except OSError:pass


def execute(a):
    kind=a.kind
    if kind=='help':
        print(MENU)
        return
    if kind in ('list','history'):
        rows=registry(a.file,kind,a.name,None,'--limit',str(a.limit))
        for row in rows:
            if kind=='history':
                row=pick(row,'id project kind status stage completed_at version_name version_code package_environment upload_status download_url')
            else:row=pick(row,'project host initialized branch')
            emit(**{k:v for k,v in row.items() if v is not None})
        if not rows: emit(count=0)
        return
    data=read(a.file)[2]
    a.name=project_name(data,a.name)
    project=data['projects'].get(a.name,{})
    if kind=='pack':
        require(a.env != 'test','pack_release_only')
        a.env='production'
        if a.channel is not None:
            registered=project.get('build',{})
            for saved in (registered.get('channel'),registered.get('apk_flavor')):
                require(not saved or saved==a.channel,'pack_channel_conflict')
    inspecting=getattr(a,'preflight',False)
    if inspecting:
        require(project.get('initialized'),'initialize_first')
        require(not any(getattr(a,k,None) for k in ('target','server','mode','directory','config_dir','repository','branch','docs','auth')),'invalid_arguments')
    if (kind=='init' or (kind=='config' and not project.get('initialized'))) and not (a.skip_sign or a.plan or a.status):
        source=project.get('config_sync',{}).get('local_dir')
        if source:
            import signing
            if not signing.check(signing.directory(source),emit):return
    initial=None
    if kind=='init' or a.status or not project.get('initialized'):
        initial=initialize.run(a,data,project,emit,MENU)
        if initial is None or isinstance(initial,int):return initial
        if kind=='init':return
        data=read(a.file)[2]
        project=data['projects'][a.name]
    sid=project['server_id']
    server=data['servers'][sid]
    settings=project.get('config_sync',{})
    target=dict(directory=project['project_dir'],branch=project['last_sync']['branch'],repository=project.get('actual_origin') or project['repository'],config=settings.get('remote_root'))
    target_digest=hashlib.sha256(json.dumps([target,server['host'],server.get('host_key_fingerprint')],sort_keys=True).encode()).hexdigest()
    build=kind in ('pack','check')
    plan=build_plan(a) if build else {}
    if a.plan and not a.resume:
        emit(project=a.name,kind=kind,plan=plan)
        return
    if build or kind=='config':
        require(settings.get('remote_root'),'config_setup')
    if build:
        require(project.get('build',{}).get('sdk_dir'),'sdk_setup')
    if kind=='config':
        settings=config.prepare(a,settings)
    if kind=='check':
        require(all(server.get('review',{}).get(k) for k in 'web_container android_container web_port adb_port apk_dir data_dir serial allowed_source_ip'.split()),'device_setup')
    active=[k for k,v in data['jobs'].items() if v['project'].casefold()==a.name.casefold() and v['status']=='running']
    if build and active and not a.resume:
        emit(stage='existing_job',ids=active)
        return
    if a.resume:
        require(build and a.resume in active,'invalid_resume')
        job=data['jobs'][a.resume]
        require(job['server_id']==sid and job['kind']==kind and job.get('stage') in ('prepare','gradle','verify'),'inspect_job')
        if kind=='pack':
            require(job.get('package_environment')=='production' and job.get('build_type')=='release','pack_release_only')
            original=job['plan']
            require(original.get('channel')==job.get('channel') and original.get('artifact_type')==job.get('artifact_type'),'resume_channel_conflict')
            expected=pack_task(project['build'],original,{})
            require(original.get('channel')==job.get('channel'),'resume_channel_conflict')
            require(job.get('command',[])[:3]==['sh','gradlew',expected],'resume_channel_conflict')
        require(not a.env or a.env==job['package_environment'],'resume_environment_conflict')
        require(not a.artifact or a.artifact==job['artifact_type'],'resume_artifact_conflict')
        require(a.channel is None or (a.channel or None)==job.get('channel'),'resume_channel_conflict')
        plan=job['plan']
        if a.plan:
            emit(project=a.name,kind=kind,plan=plan)
            return
    if initial:
        ssh=initial
    else:
        emit(project=a.name,server=server['host'],user=server['username'],stage='connecting')
        ssh=Session(a.file,sid)
        require(ssh.server==server,'server_changed')
        version=ssh.call('identity')['version']
        if not inspecting:registry(a.file,'server',sid,dict(last_validation=dict(os_id='ubuntu',version_id=version,verified_at=now(),login_user=server['username'],effective_user='root')))
    if kind=='config':
        return config.run(a,settings,target,ssh,registry)
    device={}
    with ThreadPoolExecutor(max_workers=1) as pool:
        if kind=='check':
            def preview():
                device,url=display_device(ssh,server)
                if a.isolated:
                    verify_isolated(url,device)
                return device,url
            future=pool.submit(preview)
        missing=plan.get('missing',[])
        if not missing and not a.resume:
            sync=git_bridge.call(ssh,'sync',pull=not initial and not inspecting,pack=kind=='pack',module=plan.get('module'),last_tip=project['last_sync'].get('commit'),**target)
            if initial:
                require(sync['commit']==project['last_sync']['commit'],'checkout_changed')
                sync['git_log']=initial.initial_git_log
            elif not inspecting:
                emit(stage='git_log',project=a.name,branch=target['branch'],git_log=sync['git_log'])
                registry(a.file,'project',a.name,dict(last_sync=dict(branch=target['branch'],commit=sync['commit'],synced_at=now())))
        if kind=='check':
            device,url=future.result()
        if missing:
            emit(stage='need_parameters',missing=missing)
            return
    b=project['build']
    variant=plan['build_type']
    profile=b.get('verified_profile',{})
    delivery=dict(sdk=b['sdk_dir'],variant=variant,package=profile.get('package'),certificate=profile.get('certificate'),kind=kind,**device)
    if kind=='pack':
        require(b.get('upload',{}).get('owner') in ('skill','project'),'verify_upload_owner')
        delivery.update(pick(b['upload'],'owner remote_dir'))
        dest=delivery.get('remote_dir')
        require(dest and dest.startswith('/') and '..' not in dest.split('/') and not re.search(r'[\r\n]',dest),'verify_remote_directory')
    if a.resume:
        jid=a.resume
        require(job.get('delivery')==delivery and job.get('target_digest')==target_digest,'resume_target_changed')
        if job['stage']=='prepare':
            started=ssh.call('probe_job',id=jid,expected=job['spec_digest'])
            registry(a.file,'record',jid,dict(stage='gradle',**started))
    else:
        spec=spec_for(project,plan,kind,sync)
        if kind=='check':spec['check_sdk_retry']=True
        ident=hashlib.sha256(json.dumps([sid,target,sync['fingerprint'],sync['config_sha256'],spec['command'],spec['output'],delivery,target_digest,b.get('upload',{}).get('account')],sort_keys=True).encode()).hexdigest()
        key=kind+'_'+variant+'_'+plan['artifact_type']
        status.metrics['cache']='hit' if profile.get('inputs',{}).get(key)==ident else 'miss'
        if spec['type']=='apk':
            require(delivery['package'] and delivery['certificate'],'review_package_certificate')
        if inspecting:
            checks=ssh.call('preflight',spec=spec,sdk=b['sdk_dir'],owner=delivery['owner'],
                            account=b['upload'].get('account'),**target)
            emit(stage='preflight',commit=sync['commit'][:10],task=spec['command'][2],
                 output=spec['output'],owner=delivery['owner'],review=status.metrics['cache'],**checks)
            return
        if status.metrics['cache']=='miss':
            if a.reviewed!=ident:
                emit(stage='review_inputs',digest=ident,commit=sync['commit'],task=spec['command'][2],channel=plan.get('channel'),untracked=sync['untracked'],signals=sync.get('signals',{}))
                return
            registry(a.file,'project',a.name,dict(build=dict(verified_profile=dict(inputs={key:ident}))))
        patch=dict(kind=kind,plan=plan,target_digest=target_digest,spec_digest=hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest(),delivery=delivery,branch=target['branch'],execution_user='root',**pick(plan,'module channel package_environment build_type artifact_type'),**pick(spec,'commit command config_sha256'))
        if kind=='pack':
            patch['git_log']=sync['git_log']
            job=patch
        jid=registry(a.file,'begin',a.name,patch)['id']
        emit(stage='starting',id=jid,commit=spec['commit'][:10],variant=variant)
        try:
            started=ssh.call('start',id=jid,kind=kind,sdk=b['sdk_dir'],spec=spec,owner=delivery.get('owner'),account=b.get('upload',{}).get('account'),**target)
        except ValueError as exc:
            if str(exc) not in ('session_interrupted_or_sudo_failed','invalid_remote_response'):
                registry(a.file,'record',jid,dict(stage='prepare',status='failed'))
            raise
        registry(a.file,'record',jid,dict(stage='gradle',**started))
    if kind=='check':
        began=time.monotonic()
        if not a.isolated:confirm_browser(device)
        if time.monotonic()-began>70:
            ssh=Session(a.file,sid)
            require(ssh.server==read(a.file)[2]['servers'][sid] and all(ssh.server.get(k)==v for k,v in server.items() if k!='last_validation'),'server_changed')
        registry(a.file,'server',sid,dict(review=dict(verified_at=now(),public_url=url,control_verified=True)))
    reported=set()
    deadline=time.monotonic()+3600
    while True:
        state=ssh.call('wait',id=jid)
        for phase in [*state.get('sdk_retries',[]),state.get('progress')]:
            if phase and phase not in reported:
                reported.add(phase)
                emit(stage='progress',phase=phase)
        if state['status']=='ready': break
        if state['status']=='failed':
            registry(a.file,'record',jid,dict(status='failed',stage=state['stage'],build_status='failed'))
            emit(stage='failed',id=jid,at=state['stage'],error=state.get('error'),task=state.get('failed_task'),**pick(state,'reason'))
            return 1
        require(time.monotonic()<deadline,'resume_later')
    registry(a.file,'record',jid,dict(stage='verify',artifacts=state['artifacts']))
    try:
        result=ssh.call('deliver',id=jid,**delivery)
    except ValueError as exc:
        if str(exc) not in ('session_interrupted_or_sudo_failed','invalid_remote_response'):
            stage='install' if kind=='check' else 'delivery'
            registry(a.file,'record',jid,dict(status='failed',stage=stage,build_status='success'))
        raise
    registry(a.file,'record',jid,dict(stage='done',status='success',build_status='success',**result))
    if kind=='check':
        art=state['artifacts'][0]
        registry(a.file,'project',a.name,dict(review=dict(last_package_name=result['package_name'],last_package_environment=plan['package_environment'],last_version_name=result['version_name'],last_version_code=result['version_code'],last_install_status='success',last_installed_at=now(),last_shared_artifact=result['shared'],last_artifact=art['path'],last_artifact_sha256=art['sha256'])))
        emit(stage='installed',variant=variant,url=url,**pick(state,'warnings'),**pick(result,'version_name version_code package_name'))
    else:
        # Resume must report the original build, even if the branch has advanced.
        log=job.get('git_log') or job['commit'][:10]+' (旧任务未保存日志)'
        emit(stage='delivered',branch=job['branch'],git_log=log,**pick(result['upload'],'remote_path download_url'))


if __name__=='__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError,OSError,KeyError,TypeError,sp.SubprocessError) as exc:
        emit(stage='attention',reason=errors.code(exc))
        sys.exit(1)
