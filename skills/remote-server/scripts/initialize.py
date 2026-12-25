"""Local planning, atomic registration and concise init events."""
import fcntl
import git_bridge
from pathlib import Path
import re
import subprocess as sp
import time
from urllib.parse import urlsplit
from connect import identity
from registry import read,write,require,project_name,now,merge,pick
from session import Session


def arguments(parser):
    for key in ('server','target','repository','branch','config-dir','directory','docs'):
        parser.add_argument('--'+key)
    parser.add_argument('--mode',choices=['existing','new'])
    parser.add_argument('--auth',choices=['keychain','agent'])
    parser.add_argument('--status',action='store_true')


def clean_repo(value):
    if value.startswith('git@'):
        require(re.fullmatch(r'git@[\w.-]+:[\w./-]+',value),'invalid_repository')
        return value
    url=urlsplit(value)
    require(url.scheme in ('https','ssh') and url.hostname and re.fullmatch(r'[\w.-]+',url.hostname) and re.fullmatch(r'/[\w./-]+',url.path) and not url.query and not url.fragment,'invalid_repository')
    host=url.hostname+(':'+str(url.port) if url.port else '')
    return ('ssh://git@' if url.scheme=='ssh' else 'https://')+host+url.path


def detect(name,base=None):
    base=base or Path.home()/'StudioProjects'
    if not base.is_dir():return {}
    matches=[d for d in base.iterdir() if d.name.casefold()==name.casefold() and (d/'.git').exists() and not d.is_symlink()]
    require(len(matches)<2,'ambiguous_local_project')
    if not matches:return {}
    root=matches[0]
    def git(*args):
        return sp.run(['git','-C',str(root),*args],text=True,capture_output=True,timeout=5).stdout.strip()
    result=dict(branch=git('branch','--show-current'))
    origin=git('remote','get-url','origin')
    if origin:result['repository']=clean_repo(origin)
    configs=[d for d in ('env','config','buildSrc/src/main/kotlin/com/assemble/config') if (root/d).is_dir() and not (root/d).is_symlink()]
    if len(configs)==1:result['config_dir']=configs[0]
    return result


def save(a,project=None,sid=None,server=None,expected=None):
    a.file.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with open(str(a.file)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        raw,ver,data=read(a.file)
        require(project_name(data,a.name)==a.name,'reload_project')
        if expected is not None:require(data['projects'].get(a.name,{})==expected,'reload_project')
        if server:
            require(not any(k!=sid and identity(v)==identity(server) for k,v in data['servers'].items()),'ambiguous_server')
            old=data['servers'].setdefault(sid,{})
            require(not old or identity(old)==identity(server),'reload_server')
            require(not old.get('host_key_fingerprint') or old['host_key_fingerprint']==server.get('host_key_fingerprint'),'host_key_changed')
            merge(old,server)
        if project:
            if project.get('project_dir'):
                require(not any(k!=a.name and v.get('project_dir')==project['project_dir'] and v.get('server_id')==expected['server_id'] for k,v in data['projects'].items()),'directory_in_use')
            record=data['projects'].setdefault(a.name,{})
            if 'init_status' in project:record.pop('init_status',None)
            merge(record,project)
        write(a.file,raw,ver,data)


def plan(a,data,old):
    servers=data['servers']
    local={} if old.get('initialized') else detect(a.name)
    sid=a.server or old.get('server_id')
    server=servers.get(sid,{})
    if a.target:
        require(not a.server,'single_target_required')
        m=re.fullmatch(r'([\w.-]+)@([\w.-]+)(?::(\d+))?',a.target)
        require(m,'invalid_target')
        new=dict(username=m[1],host=m[2],port=int(m[3] or 22),auth_method=a.auth,connection_status='unverified')
        account=identity(new)
        found=[k for k,v in servers.items() if identity(v)==account]
        require(len(found)<=1,'ambiguous_server')
        sid=found[0] if found else next('server-%02d'%i for i in range(1,len(servers)+2) if 'server-%02d'%i not in servers)
        server=servers.get(sid,new)
    require(not old.get('server_id') or old['server_id']==sid,'server_conflict')
    require(not sid or server,'unknown_server')
    require(not a.auth or server.get('auth_method')==a.auth,'auth_conflict')
    repo=old.get('actual_origin') or old.get('source_repository') or old.get('repository')
    if a.repository and '://' in a.repository:require('@' not in a.repository.split('://',1)[1].split('/')[0] or a.repository.startswith('ssh://git@'),'use_clean_repository')
    if a.repository:require(clean_repo(a.repository)==a.repository,'use_clean_repository')
    if a.repository:require(not repo or clean_repo(repo)==clean_repo(a.repository),'repository_conflict')
    repository=repo or a.repository or local.get('repository')
    registered=old.get('last_sync',{}).get('branch') or old.get('default_branch')
    require(not registered or not a.branch or registered==a.branch,'branch_conflict')
    config=old.get('config_dir') or a.config_dir or local.get('config_dir')
    require(not a.config_dir or a.config_dir==config,'config_conflict')
    if config:require(not Path(config).is_absolute() and '..' not in Path(config).parts and Path(config).parts,'invalid_config')
    mode=a.mode or old.get('project_mode') or ('existing' if old.get('initialized') else None)
    require(not old.get('initialized') or mode=='existing','mode_conflict')
    require(not a.directory or not old.get('project_dir') or a.directory==old['project_dir'],'directory_conflict')
    p=dict(name=a.name,mode=mode,repository=clean_repo(repository) if repository else None,config_dir=config,
           branch=registered or a.branch or (local.get('branch') if mode=='existing' else None),directory=a.directory or old.get('project_dir'))
    missing=[k for k in ('mode','repository','config_dir') if not p[k]]
    if not server:missing.append('server')
    elif not server.get('auth_method'):missing.append('auth')
    return sid,server,p,missing


def run(a,data,old,emit,menu):
    if a.status:
        sync=old.get('last_sync',{})
        fallback=dict(stage='no_init_log',initialized=bool(old.get('initialized')),**pick(sync,'branch synced_at'))
        if sync.get('commit'):fallback['commit']=sync['commit'][:10]
        emit(project=a.name,**old.get('init_status',fallback))
        return
    start=time.monotonic()
    sid,server,p,missing=plan(a,data,old)
    if 'repository' in missing and not a.plan:
        p['repository']=clean_repo(git_bridge.prompt('address'))
        missing.remove('repository')
    if a.plan or missing:
        options={k:pick(v,'host port username connection_status') for k,v in data['servers'].items()} if 'server' in missing else {}
        if not a.plan:
            partial={k:v for k,v in dict(project_mode=p['mode'],config_dir=p['config_dir'],repository=old.get('repository') or p['repository']).items() if v}
            if server.get('auth_method'):partial['server_id']=sid
            if partial:save(a,partial,sid,server if partial.get('server_id') else None,old)
        emit(project=a.name,stage='plan' if a.plan else 'need_parameters',server=sid,plan=p,missing=missing,**({'servers':options} if options else {}))
        return
    require(p['repository'],'invalid_repository')
    require(not any(v.get('project','').casefold()==a.name.casefold() and v.get('status')=='running' for v in data['jobs'].values()),'existing_job')
    changes=dict(server_id=sid,project_mode=p['mode'],config_dir=p['config_dir'],repository=old.get('repository') or p['repository'])
    if not old.get('initialized'):changes['initialized']=False
    expected=dict(old,**changes)
    changes['init_status']=dict(stage='started',at=now())
    expected.update(changes)
    save(a,changes,sid,server,old)
    emit(stage='connecting',project=a.name,**pick(server,'host port username'),**pick(p,'repository config_dir branch'))
    phase='ssh'
    def finish(event,patch=None):
        event.update(at=now(),seconds=round(time.monotonic()-start,2))
        # Replace the previous event instead of retaining fields from older attempts.
        save(a,dict(patch or {},init_status=event),expected=expected)
        emit(project=a.name,**event)
    try:
        ssh=Session(a.file,sid,bootstrap=True)
        require(identity(ssh.server)==identity(server) and ssh.server.get('host_key_fingerprint')==server.get('host_key_fingerprint'),'server_changed')
        server=ssh.server
        phase='verify_server'
        version=ssh.call('identity')['version']
        verified=dict(server,host_key_fingerprint=server.get('host_key_fingerprint') or ssh.fingerprint,connection_status='verified',last_validation=dict(os_id='ubuntu',version_id=version,verified_at=now(),login_user=server['username'],effective_user='root'))
        save(a,sid=sid,server=verified,expected=expected)
        ssh.server=verified
        phase='checkout'
        occupied=[v['project_dir'] for k,v in data['projects'].items() if k!=a.name and v.get('server_id')==sid and v.get('project_dir')]
        result=git_bridge.call(ssh,'initialize',**p,registered=bool(old.get('project_dir')),selected=bool(a.directory),occupied=occupied,reviewed=a.docs or old.get('init_docs_digest'))
        if result['stage']!='initialized':
            finish(result)
            return 2
        ssh.initial_git_log=result['git_log']
        emit(stage='git_log',project=a.name,branch=result['branch'],git_log=result['git_log'])
        phase='register'
        t=now()
        directory=result['directory']
        patch=dict(initialized=True,initialized_at=old.get('initialized_at') or t,project_mode='existing',project_dir=directory,actual_origin=p['repository'],init_docs_digest=result['docs_digest'],last_sync=dict(branch=result['branch'],commit=result['commit'],synced_at=t))
        if not old.get('config_sync',{}).get('remote_root'):
            patch['config_sync']=dict(remote_root=str(Path(directory)/p['config_dir']))
        label={'current':'已是最新','updated':'已更新','cloned':'已克隆'}[result['change']]
        finish(dict(stage='initialized',status=label,server=server['host'],directory=directory,config=p['config_dir'],branch=result['branch'],commit=result['commit'][:10],untracked=result['untracked']),patch)
        if a.kind=='init':print(menu)
        return ssh
    except (ValueError,OSError,sp.SubprocessError,KeyError) as exc:
        reason=str(exc) if type(exc)==ValueError and re.fullmatch(r'[\w .:-]{1,80}',str(exc)) else type(exc).__name__
        finish(dict(stage='failed',phase=phase,reason=reason))
        return 1
