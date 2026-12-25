"""Fetch on Mac only. A bundle contains the requested branch, never Git credentials."""
import fcntl,hashlib,os,re,stat,subprocess as sp,tempfile,time,uuid
from pathlib import Path
from connect import BASE
from registry import require
import status


def env():
    return dict(HOME=str(Path.home()),PATH='/usr/bin:/bin:/usr/sbin:/sbin',LC_ALL='C',GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',GIT_TERMINAL_PROMPT='0',GIT_ASKPASS='/usr/bin/false')


def prompt(mode,url=''):
    binary=BASE/'bin/git-prompt'
    require(binary.is_file() and not binary.is_symlink() and binary.stat().st_uid==os.getuid() and not binary.stat().st_mode & 0o022,'install_git_prompt')
    proc=sp.run([binary,mode,url],env=env(),cwd='/',capture_output=True,timeout=300)
    require(proc.returncode!=2,'git_prompt_cancelled')
    require(proc.returncode!=4,'git_keychain_save_failed')
    require(not proc.returncode,'check_git_input')
    if mode=='address':return proc.stdout.decode().strip()


def authenticated(git,url,*args):
    mode='login'
    while True:
        r=git(*args)
        if not r.returncode:return r.stdout
        error=r.stderr.lower()
        auth=any(x in error for x in (b'authentication failed',b'could not read username',
            b'could not read password',b'error: 401',b'error: 403',b'access denied'))
        if not auth:
            require(mode=='login' and b'repository not found' in error,'mac_git_fetch_failed')
        prompt(mode,url)
        mode='retry'
        status.count('retries')

def same_tip(url,branch,previous):
    if not re.fullmatch(r'[a-f0-9]{40,64}',previous or ''):
        return False
    require(re.fullmatch(r'https://[\w.-]+(?::\d+)?/[\w./-]+',url) and '..' not in url.split('/'),'use_clean_repository')
    ref = 'refs/heads/'+branch
    def git(*args):
        return sp.run(['/usr/bin/git','-c','credential.helper=','-c','credential.helper=osxkeychain',
                       '-c','credential.useHttpPath=true','-c','http.followRedirects=false',*args],
                      cwd='/',env=env(),capture_output=True,timeout=60)
    require(not git('check-ref-format',ref).returncode,'invalid_branch')
    tip=authenticated(git,url,'ls-remote','--refs',url,ref)
    return tip.splitlines()==[(previous+'\t'+ref).encode()]


def bundle(folder,url,branch,output=None):
    require(re.fullmatch(r'https://[\w.-]+(?::\d+)?/[\w./-]+',url) and '..' not in url.split('/'),'use_clean_repository')
    def git(*args):
        return sp.run(['/usr/bin/git','-c','credential.helper=','-c','credential.helper=osxkeychain','-c','credential.useHttpPath=true','-c','http.followRedirects=false',*args],cwd=folder,env=env(),capture_output=True,timeout=300)
    require(not git('init','--bare','-q').returncode,'git_init_failed')
    def fetch(*args):return authenticated(git,url,*args)
    if not branch:
        match=re.search(rb'^ref: refs/heads/(\S+)\s+HEAD',fetch('ls-remote','--symref',url,'HEAD'),re.M)
        require(match,'verify_branch');branch=match[1].decode()
    ref='refs/heads/'+branch
    require(not git('check-ref-format',ref).returncode,'invalid_branch')
    fetch('fetch','--no-tags',url,('+' if output else '')+ref+':'+ref)
    require(not git('symbolic-ref','HEAD',ref).returncode,'invalid_branch')
    dest=Path(output) if output else Path(folder)/'branch.bundle'
    require(not git('bundle','create',str(dest),ref,'HEAD').returncode,'bundle_failed')
    return dest,branch


def cached_bundle(folder,url,branch):
    """Reuse Mac Git objects; always fetch the live ref and produce a fresh full bundle."""
    directory=BASE/'git-cache'
    def private(path):
        path.mkdir(mode=0o700,parents=True,exist_ok=True)
        info=path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o077,'unsafe_git_cache')
    private(directory)
    tag=hashlib.sha256(url.encode()).hexdigest()
    fd=os.open(directory/(tag+'.lock'),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'a') as lock:
        info=os.fstat(lock.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o077,'unsafe_git_cache')
        fcntl.flock(lock,fcntl.LOCK_EX)
        repo=directory/tag
        private(repo)
        warm=(repo/'HEAD').is_file()
        result=bundle(repo,url,branch,output=Path(folder)/'branch.bundle')
        if warm:status.count('git_cache_reused')
        return result


def identity_fields(server):
    return tuple(server.get(k) for k in ('host','port','username','host_key_fingerprint'))


def refresh(ssh):
    # The original master may have expired while waiting for the Mac prompt.
    from session import Session
    renewed=Session(ssh.registry_path,ssh.sid)
    require(identity_fields(renewed.server)==identity_fields(ssh.server),'server_changed')
    ssh.base=renewed.base


def call(ssh,action,**p):
    try:return ssh.call(action,**p)
    except ValueError as exc:
        if str(exc) not in ('git_auth_required','git_repo_or_access') or not p['repository'].startswith('https://'):raise
    require(p.get('branch') or p.get('mode')=='new','confirm_git_branch')
    started=time.monotonic()
    if action=='sync' and p.get('pull') and same_tip(p['repository'],p['branch'],p.get('last_tip')):
        if time.monotonic()-started>70:refresh(ssh)
        try:
            result=ssh.call('sync',**dict(p,verified_tip=p['last_tip']))
            status.count('bundle_skipped')
            return result
        except ValueError as exc:
            if str(exc)!='checkout_changed':raise
    with tempfile.TemporaryDirectory() as tmp:
        file,branch=cached_bundle(tmp,p['repository'],p.get('branch'))
        refresh(ssh)
        key=uuid.uuid4().hex
        path='/root/.remote-build-jobs/'+key+'.bundle'
        status.count('requests')
        try:
            with file.open('rb') as source:
                r=ssh.run("sudo -n -H sh -c 'umask 077; mkdir -p /root/.remote-build-jobs && set -C && cat > "+path+"'",source,timeout=600)
            require(not r.returncode,'bundle_transfer_failed')
            status.count('retries')
            return ssh.call(action,**dict(p,branch=branch,bundle_path=path))
        finally:
            status.count('requests')
            require(not ssh.run('sudo -n rm -f -- '+path).returncode,'check_bundle_cleanup')
