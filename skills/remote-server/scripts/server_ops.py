"""Static SSH payload. Only structured, non-secret results travel back."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import zipfile
from urllib.parse import urlsplit


def need(value, code):
    if not value:
        raise ValueError(code)


def command(*args, timeout=25, data=None):
    r=sp.run(args,capture_output=True,input=data,timeout=timeout)
    if r.returncode and args[0]=='git':
        err=r.stderr.lower()
        if any(t in err for t in (b'authentication failed',b'could not read username',b'could not read password',b'permission denied (publickey',b'error: 401',b'error: 403',b'access denied')):
            raise ValueError('git_auth_required')
        if b'host key verification failed' in err:raise ValueError('git_host_key')
        if b'repository not found' in err:raise ValueError('git_repo_or_access')
    need(r.returncode==0, 'failed_'+Path(args[0]).name)
    return r.stdout.decode().strip()


def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda:f.read(1048576),b''):
            h.update(part)
    return h.hexdigest()


def clean_ds(root):
    need(root.is_dir() and not root.is_symlink(),'config_missing')
    count=0
    for file in root.rglob('.DS_Store'):
        if not file.is_symlink() and file.is_file() and root.resolve() in file.resolve().parents:
            file.unlink()
            count+=1
    return count


def manifest(root):
    need(root.is_dir() and not root.is_symlink(),'config_missing')
    files={}
    for path in sorted(root.rglob('*')):
        need(not path.is_symlink(),'config_symlink')
        if path.is_file() and path.name!='.DS_Store' and path.suffix.lower() not in ('.jks','.keystore','.zip'):
            files[str(path.relative_to(root))]=digest(path)
    return files


def fingerprint():
    h=hashlib.sha256()
    paths=set(command('git','ls-files','-co','--exclude-standard','-z').split('\0'))
    for pattern in ('gradle.properties','local.properties','gradlew','gradew','gradle/wrapper/*','*/libs/*.aar','*/libs/*.jar','*.gradle*','*/*.gradle*','*.jks','*.keystore','*/*.jks','*/*.keystore'):
        paths.update(str(x) for x in Path('.').glob(pattern) if x.is_file())
    for name in sorted(paths):
        if not name or set(Path(name).parts[:-1]) & {'build','.gradle','.kotlin'}:
            continue
        if name.startswith(('buildSrc/','gradle/','build-logic/')) or name.endswith(('.jks','.keystore','.gradle','.gradle.kts','.sh','gradle.properties','local.properties','AGENTS.md','gradlew','gradew','.aar','.jar','AndroidManifest.xml')):
            path=Path(name)
            need(path.is_file() and not path.is_symlink(),'invalid_build_input')
            h.update(name.encode()+b'\0'+digest(path).encode())
    return h.hexdigest()


def origin_id(value):
    if value.startswith('git@'):
        value='ssh://'+value.replace(':','/',1)
    url=urlsplit(value)
    need(url.scheme in ('https','ssh') and url.hostname and not url.query and not url.fragment,'invalid_origin')
    path=re.sub(r'\.git$','',url.path.rstrip('/'))
    return url.hostname,url.port,path.lower() if url.hostname=='github.com' else path


def project(p):
    root=Path(p['directory'])
    need(root.is_absolute() and root.resolve()==root,'invalid_checkout')
    os.chdir(root)
    need(command('git','rev-parse','--show-toplevel')==str(root),'invalid_checkout')
    need(origin_id(command('git','remote','get-url','origin'))==origin_id(p['repository']),'wrong_origin')
    branch=command('git','branch','--show-current')
    need(branch and branch==p['branch'] and command('git','rev-parse','--abbrev-ref','@{u}')=='origin/'+branch,'verify_branch')
    return root


@contextlib.contextmanager
def locked():
    lock=Path(command('git','rev-parse','--absolute-git-dir'))/'remote-server.lock'
    with lock.open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def latest_log(commit):
    line=command('git','log','-1','--no-show-signature','--format=%h %ci %an %s',commit,'--')
    line=' '.join(''.join(c if c.isprintable() else ' ' for c in line).split())
    return re.sub(r'(?i)(?:\S+://\S+|(?:token|password|secret|api[_-]?key)\s*[:=]\s*\S+|[a-z0-9_-]{32,})','[redacted]',line)[:500]


def fast_forward(p):
    if p.get('bundle_path'):
        branch=p['branch']
        command('git','check-ref-format','refs/heads/'+branch)
        ref='refs/remotes/origin/'+branch
        command('git','fetch','--no-tags',p['bundle_path'],'refs/heads/'+branch+':'+ref,timeout=180)
        command('git','-c','merge.autoStash=false','merge','--ff-only','--quiet',ref,timeout=100)
    else:
        command('git','-c','rebase.autoStash=false','-c','merge.autoStash=false','pull','--no-rebase','--ff-only','--quiet',timeout=100)


def pack_properties(folder,mongo):
    path=folder/('mongo.properties' if mongo else 'env.properties')
    need(path.is_file() and not folder.is_symlink() and not path.is_symlink(),'pack_channel_unresolved')
    values={}
    keys={'flavor','packageId','packageName','keystore','keyName','storePwd','zipPassword'}
    for line in path.read_text().splitlines():
        match=re.fullmatch(r'\s*([\w.]+)\s*[=:]\s*(.*)',line)
        if not match or match[1] not in keys:continue
        need(match[1] not in values,'pack_channel_conflict' if match[1]=='flavor' else 'verify_config_scope')
        values[match[1]]=match[2]
    flavor=values.get('flavor','').strip()
    need(re.fullmatch('[a-z][a-zA-Z0-9]*',flavor),'pack_channel_unresolved')
    values['flavor']=flavor
    return values


def pack_source(text):
    sources=set(re.findall(r"""create\s*\(\s*(\w+)\.getProperty\(\s*["']flavor["']\s*\)\s*\)""",text))
    need(len(sources)<=1,'pack_channel_conflict')
    if sources:return 'mongo' if 'mongo' in sources else 'env'


def pack_flavor(text,folder):
    source=pack_source(text)
    if source:return pack_properties(folder,source=='mongo')['flavor']


def sync(p):
    root=project(p)
    with locked():
        before=command('git','status','--porcelain','-uno')
        if p['pull']:
            need(not before,'inspect_tracked_changes')
        others=command('git','ls-files','--others','--exclude-standard').splitlines()
        if p['pull']:
            os.environ['GIT_TERMINAL_PROMPT']='0'
            if p.get('verified_tip'):
                need(command('git','rev-parse','HEAD')==p['verified_tip']==command('git','rev-parse','@{u}'),'checkout_changed')
            else:
                fast_forward(p)
            project(p)
            need(command('git','rev-parse','HEAD')==command('git','rev-parse','@{u}'),'verify_local_commits')
        result=dict(commit=command('git','rev-parse','HEAD'),fingerprint=fingerprint(),untracked=len(others))
        if p['pull']:result['git_log']=latest_log(result['commit'])
        if p.get('module') and re.fullmatch(r'[A-Za-z0-9_:-]+',p['module']):
            module=p['module'].strip(':');base=Path(module.replace(':','/'))
            files=[x for x in (base/'build.gradle',base/'build.gradle.kts',Path('build.gradle'),Path('build.gradle.kts')) if x.is_file() and not x.is_symlink()]
            text='\n'.join(f.read_text(errors='ignore') for f in files)
            if 'com.android.application' in text and 'productFlavors' not in text and (Path('gradlew')).is_file():result['standard_module']=module
            result['has_flavors']='productFlavors' in text
            result['signals']=dict(signing='signingConfig' in text,upload='mega-put' in text,export='mega-export' in text)
        if p.get('config'):
            folder=Path(p['config'])
            need(root in folder.resolve().parents,'config_outside_project')
            if p.get('pack') and result.get('has_flavors'):
                result['configured_flavor']=pack_flavor(text,folder)
                result['pack_source']=pack_source(text)
            result['config_sha256']=hashlib.sha256(json.dumps(manifest(folder),sort_keys=True).encode()).hexdigest()
        return result


def prepare_device(p):
    """Never change networking or recreate a container. Guard before any start."""
    guard(p)
    web,android=p['containers']
    need(all(re.fullmatch(r'[a-zA-Z0-9][\w.-]*',v) for v in (web,android)),'check_containers')
    info=json.loads(command('docker','inspect',web,android))
    need(len(info)==2 and len(p['ports'])==len(p['mounts'])==2,'check_containers')
    stopped=[]
    for obj,name,port,bind,dest,src in zip(info,(web,android),(8000,5555),p['ports'],('/apk','/data'),p['mounts']):
        need(obj['Name']=='/'+name,'check_containers')
        check_binding(obj,port,bind,dest,src)
        if not obj['State']['Running']:
            need(obj['State']['Status'] in ('created','exited'),'recover_emulator')
            need(set(obj['HostConfig']['PortBindings'])=={str(port)+'/tcp'},'check_ports')
            stopped.append(name)
    if stopped:
        # A stopped container must match its previously verified image.
        images=p.get('images',[])
        need(len(images)==2 and all(im and im==obj['Image'] for im,obj in zip(images,info)),'verify_device_images')
        if android in stopped:
            need(Path('/sys/module/binder_linux').exists() or Path('/dev/binder').exists(),'check_binder')
        command('docker','start',*reversed(stopped),timeout=40)
        guard(p)
    deadline=time.monotonic()+60
    while True:
        try:
            device(p)
            return dict(ready=True)
        except ValueError as exc:
            if str(exc) not in ('failed_docker','failed_curl','android_not_ready','check_android_ip') or time.monotonic()>=deadline:
                raise
            time.sleep(2)


def check_binding(obj,port,bind,dest,src):
    need(any(m['Destination']==dest and m['Source']==src for m in obj['Mounts']),'check_mounts')
    bindings=obj['HostConfig']['PortBindings'].get(str(port)+'/tcp') or []
    need(len(bindings)==1 and bindings[0]['HostPort']==str(bind),'check_ports')


def device(p):
    web,android=p['containers']
    info=json.loads(command('docker','inspect',web,android))
    for obj,port,bind,dest,src in zip(info,(8000,5555),p['ports'],('/apk','/data'),p['mounts']):
        need(obj['State']['Running'],'recover_emulator')
        check_binding(obj,port,bind,dest,src)
    serial=p['serial']
    ip=serial.split(':')[0]
    need(serial==ip+':5555' and any(n['IPAddress']==ip for n in info[1]['NetworkSettings']['Networks'].values()),'check_bridge')
    need('inet '+ip+'/' in command('docker','exec',android,'ip','-4','addr'),'check_android_ip')
    adb=['docker','exec',web,'adb']
    if serial+'\tdevice' not in command(*adb,'devices'):
        command(*adb,'connect',serial)
    adb+=['-s',serial]
    need(command(*adb,'get-state')=='device' and command(*adb,'shell','getprop','sys.boot_completed')=='1','android_not_ready')
    command('curl','--noproxy','*','-fsS','--max-time','5','-o','/dev/null','http://127.0.0.1:%d/'%p['ports'][0])
    return adb


def guard(p):
    # Fast path is restricted to the known single-interface INPUT / DOCKER-USER policy.
    interfaces=set(re.findall(r'\bdev (\S+)',command('ip','route','show','default')))
    need(len(interfaces)==1,'inspect_firewall')
    iface=interfaces.pop()
    for tool in ('iptables','ip6tables'):
        need(command(tool,'-S','FORWARD').splitlines()[1]=='-A FORWARD -j DOCKER-USER','inspect_forwarding')
        for chain in ('INPUT','DOCKER-USER'):
            rules=[line for line in command(tool,'-S',chain).splitlines() if line.startswith('-A ')][:2]
            for index,port in enumerate(p['ports']):
                source='! -s '+p['source']+'/32 ' if index==0 and tool=='iptables' else ''
                rule='-A %s %s-i %s -p tcp -m conntrack --ctorigdstport %d --ctdir ORIGINAL -m comment --comment remote-preview -j DROP'%(chain,source,iface,port)
                need(rule in rules,'inspect_firewall')


def heap_budget():
    # Account for free memory and cgroup limits. Do not derive a JVM flag from untrusted text.
    try:
        available=int(re.search(r'MemAvailable:\s+(\d+)',Path('/proc/meminfo').read_text())[1])*1024
        for limit,used in (('memory.max','memory.current'),('memory/memory.limit_in_bytes','memory/memory.usage_in_bytes')):
            root=Path('/sys/fs/cgroup')
            if (root/limit).is_file():
                maximum=(root/limit).read_text().strip()
                if maximum.isdigit():
                    available=min(available,int(maximum)-int((root/used).read_text()))
        return max(0,available//(1024**3))
    except (OSError,TypeError,ValueError):
        return None


def release_checks(p):
    import shutil
    spec=p['spec']
    need(re.fullmatch(r':[A-Za-z0-9_:-]+:(?:assemble|bundle)[A-Za-z0-9]*Release',spec['command'][2]),'pack_release_only')
    tools=['mega-whoami','mega-put','mega-export','mega-ls']
    if p.get('owner')=='skill':tools.append('mega-mkdir')
    need(all(shutil.which(t) for t in tools),'verify_mega_tools')
    result={}
    if spec.get('package_env_bundle'):
        import importlib.util
        need(all(shutil.which(t) for t in ('keytool','jarsigner','zip')) and
             importlib.util.find_spec('pexpect') is not None,'bundle_tools_missing')
        # Validate against the configured certificate before running Gradle.
        bundle_identity(spec,Path(spec['output']).resolve().parents[3])
        available=heap_budget()
        heap=next((int(m[1]) for flag in spec['command']
                   if (m:=re.match(r'-Dorg\.gradle\.jvmargs=-Xmx([1-8])g\b',flag))),None)
        if heap and available is not None:
            need(available>=heap+1,'insufficient_heap_budget')
        result.update(heap_gb=heap,available_gb=available)
    account=command('mega-whoami')
    need(account and (not p.get('account') or p['account'] in account.split()),'verify_mega')
    return result


def preflight(p):
    project(p)
    with locked():
        need(command('git','rev-parse','HEAD')==p['spec']['commit'],'checkout_changed')
        need(not command('git','status','--porcelain','-uno'),'inspect_tracked_changes')
        need(Path(p['sdk'],'build-tools').is_dir(),'verify_sdk')
        command('java','-version')
        return release_checks(p)


def start(p,folder):
    project(p)
    spec=p['spec']
    if p['kind']=='pack':release_checks(p)
    root=folder.parent
    root.mkdir(mode=0o700,exist_ok=True)
    worker=root/(folder.name+'.py')
    with worker.open('x') as f:
        f.write(p['worker'])
    need(digest(worker)==p['checksum'],'worker_transfer')
    os.environ['ANDROID_HOME']=p['sdk']
    os.environ['ANDROID_SDK_ROOT']=p['sdk']
    need(Path(p['sdk'],'build-tools').is_dir(),'verify_sdk')
    command('java','-version')

    command('python3',str(worker),'start',folder.name,data=json.dumps(spec).encode())
    return dict(log_path=str(folder/'build.log'))


def probe_job(folder,expected):
    need(all((folder/file).is_file() for file in ('request.json','state.json')),'inspect_start')
    spec=json.loads((folder/'request.json').read_text())
    need(hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()==expected,'job_mismatch')
    need(json.loads((folder/'state.json').read_text()).get('status') in ('starting','running','failed','ready'),'inspect_start')
    return dict(log_path=str(folder/'build.log'))


def verify_apk(p,apk):
    for tools in sorted(Path(p['sdk'],'build-tools').iterdir(),reverse=True):
        if (tools/'aapt').is_file() and (tools/'apksigner').is_file():
            break
    data=command(str(tools/'aapt'),'dump','badging',str(apk))
    match=re.search(r"package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'",data)
    need(match and match[1]==p['package'],'wrong_package')
    need(('application-debuggable' in data)==(p['variant']=='debug'),'wrong_variant')
    cert=command(str(tools/'apksigner'),'verify','--print-certs',str(apk))
    sha=re.search(r'certificate SHA-256 digest: ([a-f0-9]{64})',cert)
    need(sha and sha[1]==p['certificate'],'verify_certificate')
    return dict(package_name=match[1],version_code=int(match[2]),version_name=match[3])


def deliver(p,folder):
    state=json.loads((folder/'state.json').read_text())
    need(state['status']=='ready' and len(state['artifacts'])==1,'inspect_candidates')
    artifact=state['artifacts'][0]
    path=Path(artifact['path'])
    need(folder/'artifacts' in path.resolve().parents and digest(path)==artifact['sha256'],'artifact_changed')
    if p['kind']=='check':
        result=verify_apk(p,path)
        guard(p)
        adb=device(p)
        name=folder.name+'.apk'
        dest=Path(p['mounts'][0])/name
        if not dest.exists():
            with dest.open('xb') as f, path.open('rb') as source:
                import shutil
                shutil.copyfileobj(source,f)
        shared='/apk/'+name
        need(command('docker','exec',p['containers'][0],'sha256sum',shared).split()[0]==artifact['sha256'],'transfer_failed')
        with (folder/'install.log').open('x') as log:
            proc=sp.run(adb+['install','-r',shared],capture_output=True,text=True,timeout=150)
            log.write(proc.stdout+proc.stderr)
            need(proc.returncode==0 and 'Success' in proc.stdout.splitlines(),'inspect_install_log')
        return dict(result,install_status='success',shared=str(dest))
    need(p['kind']=='pack' and p.get('variant')=='release','pack_release_only')
    return upload(p,path,artifact,folder)


def upload(p,path,artifact,folder):
    owner=p['owner']
    if path.suffix=='.apk':
        result=verify_apk(p,path)
    else:
        need(path.suffix=='.zip' and (owner=='project' or (owner=='skill' and artifact.get('bundle'))),'verify_packaging')
        with zipfile.ZipFile(path) as z:
            entries=z.infolist()
            need(len(entries)==1 and entries[0].filename==path.stem+'.aab' and entries[0].flag_bits & 1,'verify_zip')
        result={}
    dest=p['remote_dir'].rstrip('/')+'/'+path.name
    need(dest.startswith('/') and '..' not in dest.split('/') and not re.search(r'[\r\n]',dest),'verify_destination')
    if owner=='skill':
        need(path.suffix=='.apk' or (path.suffix=='.zip' and artifact.get('bundle')),'verify_packaging')
        dest=p['remote_dir'].rstrip('/')+'/'+folder.name+'/'+path.name
        with (folder/'upload.started').open('x'):
            command('mega-mkdir','-p',str(Path(dest).parent))
            command('mega-put',str(path),str(Path(dest).parent)+'/',timeout=140)
    listing=command('mega-ls','-l',dest)
    need(any(line.endswith(path.name) and str(artifact['size_bytes']) in line.split() for line in listing.splitlines()),'verify_mega_size')
    if owner=='project':
        with (folder/'build.log').open('rb') as f:
            f.seek(max(0,os.fstat(f.fileno()).st_size-131072))
            output=f.read().decode(errors='replace')
    else:
        output=command('mega-export','-a',dest)
    link=re.search(r'Exported\s+'+re.escape(dest)+r':\s*(https://mega\.nz/file/[\w-]+#[\w-]+)',output)
    need(link,'verify_export')
    result['upload']=dict(owner=owner,status='success',local_artifact=str(path),remote_path=dest,download_url=link[1])
    return result


def perform(p):
    os.umask(0o077)
    need(os.geteuid()==0,'need_root')
    action=p['action']
    if action=='identity':
        os_release=Path('/etc/os-release').read_text()
        need('ID=ubuntu' in os_release.splitlines(),'ubuntu_required')
        return dict(version=re.search(r'^VERSION_ID="?([0-9.]+)',os_release,re.M)[1],user=os.environ.get('SUDO_USER','root'),pwd=os.getcwd())
    if action=='initialize':
        return initialize_remote(p)
    if action=='preflight':return preflight(p)
    if action=='sync':
        return sync(p)
    if action=='config':
        root=project(p)
        config=Path(p['config'])
        need(root in config.resolve().parents,'config_outside_project')
        need(config.resolve()==config and config!=root,'config_target')
        with locked():
            return config_action(p,config)
    if action=='rules':
        guard(p)
        return dict(restricted=True)
    if action=='device':
        return prepare_device(p)
    need(re.fullmatch('[0-9a-f]{32}',p['id']),'invalid_id')
    folder=Path.home()/'.remote-build-jobs'/p['id']
    if action=='start':
        return start(p,folder)
    if action=='probe_job':
        return probe_job(folder,p['expected'])
    if action=='deliver':
        return deliver(p,folder)
    raise ValueError('unknown_action')


def run(p):
    try:
        print(json.dumps(perform(p)))
    except Exception as exc:
        code=str(exc) if type(exc)==ValueError and re.fullmatch('[a-zA-Z0-9_.-]+',str(exc)) else type(exc).__name__
        print(json.dumps(dict(error=code)))
