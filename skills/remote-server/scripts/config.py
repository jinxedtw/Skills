import base64,hashlib,json,os
from pathlib import Path
from config_io import apply_files,files,hashes,snapshot,signature_hashes
from registry import now,require
from server_ops import clean_ds
from status import event


def signature_report(local,remote):
    if not local and not remote:
        return dict(status='missing_both',message='两端均缺少签名。是否在远程生成并同步同一份到本地？已有应用请先找回原签名。')
    report=dict(missing_local=sorted(remote.keys()-local.keys()),
                missing_remote=sorted(local.keys()-remote.keys()),
                different=sorted(k for k in local.keys() & remote.keys() if local[k]!=remote[k]),
                invalid=sorted(k for k in local.keys() | remote.keys() if local.get(k,'-') is None or remote.get(k,'-') is None))
    if not any(report.values()):
        return dict(status='match',files=sorted(local))
    return dict(status='mismatch',message='签名缺失、为空或内容不一致，请核实原签名，勿重新生成或覆盖。',**report)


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
    local_keys=signature_hashes(root)
    remote_keys=result['signatures']
    report=signature_report(local_keys,remote_keys)
    info.update(signatures=report,remote_dir=settings['remote_root'])
    if report['status']!='match' and not a.skip_sign:
        event(stage='confirm_sign' if report['status']=='missing_both' else 'review_sign',**info)
        return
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
    ident=hashlib.sha256(json.dumps([a.name,ssh.server['host'],ssh.server.get('host_key_fingerprint'),target,str(root),direction,online,offline,local_keys,remote_keys],sort_keys=True).encode()).hexdigest()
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
    require(signature_hashes(root)==local_keys,'signatures_changed')
    params['expected_signatures']=remote_keys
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
    verified=ssh.call('config',**params)
    require(verified['signatures']==remote_keys and signature_hashes(root)==local_keys,'signatures_changed')
    require(verified['files']==hashes(files(root,scope))==hashes(after),'verify_config_write')
    baseline(after,last_synced_at=now(),**extra)
    event(stage='synced',direction=direction,files=diff,signatures=report)
