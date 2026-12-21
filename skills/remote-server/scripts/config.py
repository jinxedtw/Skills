import base64,hashlib,json,os
from pathlib import Path
from config_io import apply_files,files,hashes,snapshot
from registry import now,require
from server_ops import clean_ds
from status import event


def run(a,settings,target,ssh,registry):
    root=Path(settings['local_dir']).expanduser()
    scope=settings.get('files')
    require(root.is_absolute() and root.is_dir() and root.resolve()==root and root not in (Path('/'),Path.home()) and scope,'verify_config_scope')
    base=a.file.parent.resolve()/'config-state'/a.name
    params=dict(target,scope=scope)
    cleaned=clean_ds(root)
    local=files(root,scope);offline=hashes(local)
    result=ssh.call('config',**params);online=result['files']
    tree=[]
    for f in sorted(root.rglob('*')):
        tree.append('  '*(len(f.relative_to(root).parts)-1)+f.name+('@' if f.is_symlink() else '/' if f.is_dir() else ''))
    diff=sorted(k for k in set(online)|set(offline) if online.get(k)!=offline.get(k))
    info=dict(local_dir=str(root),local_cleaned=cleaned,remote_cleaned=result['cleaned'],tree=tree,differences=diff)
    def update(state,**extra):
        registry(a.file,'project',a.name,dict(config_sync=dict(status=state,last_compared_at=now(),**extra)))
    def baseline(blobs,**extra):
        path=snapshot(base,blobs)
        update('awaiting_local_edit',baseline_manifest_file=str(path/'manifest.json'),baseline_snapshot_dir=str(path/'files'),pending=None,**extra)
    if not diff:
        require(not a.upload and not a.download,'candidate_changed')
        previous=settings.get('baseline_manifest_file')
        if not (settings.get('status')=='awaiting_local_edit' and previous and base in Path(previous).resolve().parents and Path(previous).is_file() and json.loads(Path(previous).read_text())==online):baseline(local)
        event(stage='ready_to_edit',**info);return
    original=None
    if settings.get('status') in ('awaiting_local_edit','awaiting_upload_confirmation','upload_failed') and settings.get('baseline_manifest_file'):
        manifest=Path(settings['baseline_manifest_file'])
        if base in manifest.resolve().parents:original=json.loads(manifest.read_text())
    direction='upload' if online==original else 'download'
    ident=hashlib.sha256(json.dumps([a.name,ssh.server['host'],ssh.server.get('host_key_fingerprint'),target,str(root),direction,online,offline],sort_keys=True).encode()).hexdigest()
    if a.upload or a.download:
        require(settings.get('pending')==ident and getattr(a,direction)==ident,'candidate_changed')
    if direction=='upload':
        for k in diff:
            if k.endswith('.json') and k in local:
                try:json.loads(local[k])
                except (ValueError,UnicodeError):raise ValueError('invalid_json') from None
        if any(not k.endswith('.json') or k not in local or k not in online for k in diff) and a.validated!=ident:
            event(stage='review_config',digest=ident,**info);return
    if not (a.upload or a.download):
        candidate=snapshot(base,local)
        update('conflict' if direction=='download' else 'awaiting_upload_confirmation',pending=ident,candidate_dir=str(candidate))
        event(stage='confirm_'+direction,digest=ident,**info);return
    require(files(root,scope)==local,'candidate_changed')
    if direction=='download':
        r=ssh.call('config',operation='download',expected=online,**params)
        after={k:base64.b64decode(v,validate=True) for k,v in r['data'].items()}
        require(hashes(after)==online,'baseline_changed')
        backup=apply_files(root,scope,local,after,base)
        extra=dict(last_local_backup_dir=backup)
    else:
        after=local
        try:
            r=ssh.call('config',operation='upload',expected=online,candidate=offline,data={k:base64.b64encode(v).decode() for k,v in local.items()},**params)
        except Exception:
            update('upload_failed',pending=None);raise
        extra=dict(last_remote_backup_dir=r['backup'])
    require(ssh.call('config',**params)['files']==hashes(files(root,scope))==hashes(after),'verify_config_write')
    baseline(after,last_synced_at=now(),**extra)
    event(stage='synced',direction=direction,files=diff)
