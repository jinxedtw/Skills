"""Shared by the local CLI and the remote payload. No file contents in events."""
import base64,hashlib,json,os,re,stat,tempfile
from pathlib import Path


def ensure(ok,code):
    if not ok:raise ValueError(code)


def safe(root,name):
    path=root/name
    ensure(name and not Path(name).is_absolute() and '..' not in Path(name).parts and path.resolve()==path and not path.is_symlink() and root in path.parents,'unsafe_config_path')
    return path


def hashes(blobs):
    return {k:hashlib.sha256(v).hexdigest() for k,v in blobs.items()}


def signature_hashes(root):
    """Keys are compared separately and never included in config snapshots."""
    ensure(root.is_dir() and root.resolve()==root and root!=Path('/'),'unsafe_config_path')
    result={}
    def fail(error):
        raise error
    for base,dirs,names in os.walk(root,onerror=fail):
        dirs[:]=[d for d in dirs if d!='.git' and not (Path(base)/d).is_symlink()]
        for name in names:
            path=Path(base)/name
            if path.suffix.lower() not in ('.jks','.keystore','.p12','.pfx','.pkcs12'):continue
            ensure(not path.is_symlink() and path.is_file(),'unsafe_sign_file')
            h=hashlib.sha256()
            with path.open('rb') as f:
                for block in iter(lambda:f.read(65536),b''):h.update(block)
            result[str(path.relative_to(root))]=h.hexdigest() if path.stat().st_size else None
    return result


def files(root,scope):
    ensure(root.is_dir() and root.resolve()==root and root!=Path('/'),'unsafe_config_path')
    result={}
    for name in scope:
        path=safe(root,name)
        ensure(not any(x.startswith('.') for x in Path(name).parts) and not re.search(r'password|passwd|secret|credential|\.(jks|keystore|zip|pem|p12|pfx|pkcs12|key|bak|swp)$|~$',name,re.I),'verify_config_scope')
        if path.exists():
            ensure(path.is_file() and path.stat().st_size<16777216,'invalid_config_file')
            result[name]=path.read_bytes()
    for base,dirs,names in os.walk(root,onerror=lambda e:(_ for _ in ()).throw(e)):
        dirs[:]=[d for d in dirs if not d.startswith('.') and not (Path(base)/d).is_symlink()]
        for name in names:
            if not name.startswith('.') and name.lower().endswith(('.json','.kt','.kts','.properties','.yaml','.yml','.xml','.toml')) and not re.search('password|passwd|secret|credential',name,re.I):
                ensure(str((Path(base)/name).relative_to(root)) in scope,'config_scope_changed')
    return result


def snapshot(base,blobs):
    base.mkdir(mode=0o700,parents=True,exist_ok=True)
    ensure(base.resolve()==base and not base.stat().st_mode & 0o077,'unsafe_backup')
    folder=Path(tempfile.mkdtemp(dir=base))
    for name,data in blobs.items():
        dest=safe(folder/'files',name);dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True);dest.write_bytes(data)
    (folder/'manifest.json').write_text(json.dumps(hashes(blobs),sort_keys=True))
    return folder


def replace_one(root,name,value,meta):
    dest=safe(root,name)
    if value is None:
        dest.unlink();return
    dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as tmp:
        stage=Path(tmp.name)
        try:
            tmp.write(value);tmp.flush();os.fsync(tmp.fileno())
            if meta:
                if os.geteuid()==0:os.fchown(tmp.fileno(),meta.st_uid,meta.st_gid)
                os.fchmod(tmp.fileno(),stat.S_IMODE(meta.st_mode)&0o777)
            os.replace(stage,dest)
        finally:
            if stage.exists():stage.unlink()


def apply_files(root,scope,before,after,backups):
    ensure(hashes(files(root,scope))==hashes(before),'baseline_changed')
    ensure(after and set(after)<=set(scope),'verify_config_scope')
    backup=snapshot(backups,before)
    staged=snapshot(backups,after)
    done=[];meta={}
    try:
        expected=dict(before)
        for name in sorted(set(before)|set(after)):
            if before.get(name)==after.get(name):continue
            ensure(files(root,scope)==expected,'baseline_changed')
            meta[name]=safe(root,name).stat() if name in before else None
            value=safe(staged/'files',name).read_bytes() if name in after else None
            ensure(value==after.get(name),'candidate_changed')
            replace_one(root,name,value,meta[name]);done.append(name)
            if value is None:expected.pop(name)
            else:expected[name]=value
        ensure(files(root,scope)==after,'verify_config_write')
    except Exception as exc:
        if not done:raise
        skipped=[]
        for name in reversed(done):
            try:
                f=safe(root,name)
                ensure((f.read_bytes() if f.exists() else None)==after.get(name),'later_change')
                replace_one(root,name,before.get(name),meta[name])
            except Exception:skipped.append(name)
        (backup/'rollback.json').write_text(json.dumps(dict(written=done,unrestored=skipped)))
        raise ValueError('partial_rollback' if skipped else 'config_rolled_back') from exc
    return str(backup)


def config_action(p,root):
    cleaned=clean_ds(root)
    blobs=files(root,p['scope']);result=dict(cleaned=cleaned,files=hashes(blobs),signatures=signature_hashes(root))
    if p.get('operation'):
        ensure(result['signatures']==p['expected_signatures'],'signatures_changed')
        ensure(result['files']==p['expected'],'baseline_changed')
        if p['operation']=='download':
            result['data']={k:base64.b64encode(v).decode() for k,v in blobs.items()}
        elif p['operation']=='upload':
            after={k:base64.b64decode(v,validate=True) for k,v in p['data'].items()}
            ensure(hashes(after)==p['candidate'],'candidate_changed')
            result['backup']=apply_files(root,p['scope'],blobs,after,Path.home()/'.remote-build-config-backups')
            result['files']=hashes(files(root,p['scope']))
    return result
