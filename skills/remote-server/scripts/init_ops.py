"""Remote init payload, loaded together with server_ops.py."""
from urllib.parse import urlsplit


def origin_id(value):
    if value.startswith('git@'):
        value='ssh://'+value.replace(':','/',1)
    url=urlsplit(value)
    need(url.scheme in ('https','ssh') and url.hostname and not url.query and not url.fragment,'invalid_origin')
    path=re.sub(r'\.git$','',url.path.rstrip('/'))
    return url.hostname,url.port,path.lower() if url.hostname=='github.com' else path


def checkout_info(path,expected):
    need(path.resolve()==path and path.is_dir() and (path/'.git').exists(),'invalid_checkout')
    def git(*args):
        return command('git','-C',str(path),*args)
    need(git('rev-parse','--show-toplevel')==str(path),'invalid_checkout')
    need(origin_id(git('remote','get-url','origin'))==origin_id(expected),'wrong_origin')
    return dict(directory=str(path),branch=git('branch','--show-current'))


def choose(p,roots):
    name=p['name']
    exact=[]
    others=[]
    for root in roots:
        if not root.exists():continue
        need(root.resolve()==root and os.access(root,os.R_OK|os.X_OK),'root_access')
        for base,dirs,_ in os.walk(root):
            parent=Path(base)
            for d in dirs:
                path=parent/d
                if d.casefold()==name.casefold():exact.append(path)
                elif (path/'.git').exists():others.append(path)
            dirs[:]=[d for d in dirs if not d.startswith('.') and not (parent/d/'.git').exists() and not (parent/d).is_symlink()] if len(parent.relative_to(root).parts)<2 else []
    if p.get('directory'):
        path=Path(p['directory'])
        need(path.is_absolute() and path.exists(),'registered_directory_missing')
        if p.get('registered') and any(x!=path for x in exact):
            need(p.get('selected'),'duplicate_directory')
        return checkout_info(path,p['repository'])
    if len(exact)==1:return checkout_info(exact[0],p['repository'])
    choices=[]
    for path in exact or others:
        try:choices.append(checkout_info(path,p['repository']))
        except (ValueError,OSError):
            if exact:raise
    if exact or (choices and p['mode']=='existing'):
        return dict(stage='choose_directory',candidates=choices[:12])
    need(p['mode']=='new','project_not_found')
    dest=roots[0]/name
    need(roots[0].is_dir() and os.access(roots[0],os.W_OK) and not dest.exists(),'clone_destination')
    need(str(dest) not in p.get('occupied',[]),'directory_in_use')
    dest.mkdir(mode=0o755)
    try:
        command('git','clone','--quiet','--',p.get('bundle_path') or p['repository'],str(dest),timeout=100)
        if p.get('bundle_path'):command('git','-C',str(dest),'remote','set-url','origin',p['repository'])
    except Exception:
        try:dest.rmdir()  # Only the empty directory created by this attempt.
        except OSError:pass
        raise
    return dict(checkout_info(dest,p['repository']),cloned=True)


def initialize_remote(p,roots=None):
    os.environ['GIT_TERMINAL_PROMPT']='0'
    need(re.fullmatch(r'[A-Za-z0-9_.-]+',p['name']) and p['name'] not in ('.','..'),'invalid_project')
    item=choose(p,roots or [Path('/usr/games'),Path('/home/ubuntu/work')])
    if 'stage' in item:return item
    root=Path(item['directory'])
    need(str(root) not in p.get('occupied',[]),'directory_in_use')
    branch=item['branch']
    if not branch or (p.get('branch') and branch!=p['branch']):
        return dict(stage='branch_conflict',expected=p.get('branch'),**item)
    os.chdir(root)
    config=root/p['config_dir']
    def check_config():
        need(root in config.parents and config.resolve()==config and config.is_dir(),'config_missing')
    def verify():
        checkout_info(root,p['repository'])
        need(command('git','branch','--show-current')==branch,'branch_changed')
        upstream=command('git','for-each-ref','--format=%(upstream:short)','refs/heads/'+branch)
        need(upstream=='origin/'+branch,'verify_upstream')
    with locked():
        verify()
        check_config()
        before=command('git','rev-parse','HEAD')
        tracked=command('git','status','--porcelain','-uno').splitlines()
        if tracked:
            return dict(stage='tracked_changes',files=command('git','diff','--name-only','HEAD').splitlines()[:10],count=len(tracked))
        docs={}
        for filename in ('AGENTS.md','README.md','BUILD.md','BUILDING.md','build.md','docs/build.md'):
            path=root/filename
            if path.is_file():
                need(path.resolve()==path,'unsafe_instructions')
                docs[filename]=digest(path)
        review=hashlib.sha256(json.dumps([str(root),branch,docs],sort_keys=True).encode()).hexdigest()
        if docs and review!=p.get('reviewed'):
            return dict(stage='review_docs',files=list(docs),digest=review,**item)
        try:
            fast_forward(p)
        except ValueError as exc:
            if str(exc).startswith('git_'):raise
            raise ValueError('pull_failed') from None
        verify()
        check_config()
        commit=command('git','rev-parse','HEAD')
        need(commit==command('git','rev-parse','@{u}'),'verify_local_commits')
        untracked=command('git','ls-files','--others','--exclude-standard').splitlines()
        return dict(stage='initialized',commit=commit,git_log=latest_log(commit),docs_digest=review,untracked=len(untracked),
                    change='cloned' if item.get('cloned') else 'current' if before==commit else 'updated',**item)
