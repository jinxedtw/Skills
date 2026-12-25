"""Local registry. Queries never create, migrate or lock files."""
import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid
from urllib.parse import urlsplit

_STDIN = object()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pick(obj, keys):
    return {k: obj[k] for k in keys.split() if k in obj}


def merge(target, patch):
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(target.get(k), dict):
            merge(target[k], v)
        else:
            target[k] = v


def migrate(data):
    version = data.get('schema_version', 1)
    require(version in (1, 2) and isinstance(data.get('projects'), dict), 'unsupported schema')
    if version == 2:
        require(all(isinstance(data.get(k), dict) for k in ('servers', 'jobs')), 'invalid v2')
        # Normalize stored task kinds only. Never accept retired command names.
        for job in data['jobs'].values():
            if job.get('kind') in ('build','review','install'):
                job['kind'] = {'build':'pack','review':'check','install':'check'}[job['kind']]
        return data
    require('servers' not in data and 'jobs' not in data, 'ambiguous legacy schema')
    servers, jobs = {}, {}
    for name, p in data['projects'].items():
        require('server_id' not in p, 'ambiguous legacy project')
        if p.get('server'):
            server = p.pop('server')
            for key in ('connection_status', 'last_validation'):
                if key in p:
                    require(key not in server, 'duplicate validation field')
                    server[key] = p.pop(key)
            review = p.get('review', {})
            shared = {k: review.pop(k) for k in list(review) if not k.startswith('last_')}
            if shared:
                require('review' not in server, 'duplicate review field')
                server['review'] = shared
            # Never choose between conflicting credential references or host keys.
            sid = next((k for k, v in servers.items() if v == server and server.get('host')), None)
            if not sid:
                sid = 'server-%02d' % (len(servers) + 1)
                servers[sid] = server
            p['server_id'] = sid
        b, u = p.get('last_build') or {}, p.get('last_upload') or {}
        if b:
            job = dict(b, project=name, server_id=p.get('server_id'), kind='pack', legacy=True)
            if u.get('local_artifact') and any(a.get('path') == u['local_artifact'] for a in b.get('artifacts', [])):
                job['upload'] = u.copy()
            jobs['legacy-' + name] = job
    data.update(schema_version=2, servers=servers, jobs=jobs)
    return data


def read(path):
    raw = path.read_bytes() if path.exists() else None
    obj = json.loads(raw) if raw is not None else {'projects': {}}
    return raw, obj.get('schema_version', 1), migrate(obj)


def write(path, raw, version, data):
    if raw is not None and version == 1:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name+'.v1-', suffix='.bak', delete=False) as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    require((path.read_bytes() if path.exists() else None) == raw, 'registry changed')
    os.replace(f.name, path)


def project_name(data, name):
    """Resolve only project codes. Preserve paths, identifiers and original spelling."""
    matches = [key for key in data['projects'] if key.casefold() == name.casefold()]
    require(len(matches) <= 1, 'ambiguous_project')
    return matches[0] if matches else name


def history(data, name, count):
    rows = []
    for jid, job in data['jobs'].items():
        if name and job['project'].casefold() != name.casefold():
            continue
        row = pick(job, 'project server_id kind legacy started_at completed_at duration_seconds branch commit package_name version_name version_code package_environment artifact_type channel status stage')
        row['id'] = jid
        row['artifacts'] = [dict(pick(a, 'sha256 size_bytes'), name=Path(a['path']).name) for a in job.get('artifacts', []) if isinstance(a,dict) and isinstance(a.get('path'),str)]
        upload = job.get('upload') or {}
        row['upload_status'] = upload.get('status')
        row.update(pick(job,'build_status install_status'))
        link = upload.get('download_url') or ''
        if upload.get('status') == 'success' and urlsplit(link).netloc in ('mega.nz','mega.co.nz','mega.io') and link.startswith('https://'):
            row['download_url'] = link
        rows.append(row)
    def stamp(r):
        value = r.get('started_at') or r.get('completed_at')
        try:
            return dt.datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()
        except (ValueError, AttributeError, OSError, OverflowError):
            return float('-inf')
    return sorted(rows, key=stamp, reverse=True)[:count or None]


def check_credentials(value):
    if isinstance(value, dict):
        for key, child in value.items():
            require(key.lower() not in {'password','password_file','passwd','ssh_password','sudo_password','passphrase','private_key'}, 'Use Keychain or a key reference')
            check_credentials(child)
    elif isinstance(value, list):
        for child in value:
            check_credentials(child)


def config_history(settings):
    # Older registries kept only one timestamp. Never infer direction from backup paths.
    rows = settings.get('history', [])
    last = settings.get('last_synced_at')
    if last and not rows:
        return [dict(at=last, direction='legacy')]
    return rows


def update(data, args, patch=_STDIN):
    if args.action == 'migrate':
        return {'schema_version': 2, 'servers': len(data['servers']), 'jobs': len(data['jobs'])}
    patch = json.load(sys.stdin) if patch is _STDIN else patch
    require(isinstance(patch, dict), 'expected JSON object')
    check_credentials(patch)
    name = args.name
    require(name and re.fullmatch(r'[A-Za-z0-9_.-]+', name) and name not in ('.','..'), 'invalid name')
    if args.action in ('project','begin'):
        name = project_name(data, name)
    if args.action == 'server':
        s = data['servers'].setdefault(name, {})
        for k in ('host','port','username','host_key_fingerprint'):
            require(k not in patch or not s.get(k) or patch[k] == s[k], 'identity change requires separate server')
        merge(s, patch)
        require(s.get('host') and s.get('username'), 'missing server identity')
        s.setdefault('port', 22)
    elif args.action == 'project':
        require(not {'server','last_validation','connection_status'} & patch.keys(), 'use server record')
        p = data['projects'].setdefault(name, {})
        if 'server_id' in patch:
            require(patch['server_id'] in data['servers'], 'unknown server')
            if p.get('server_id') != patch['server_id']:
                p['initialized'] = False
        # Append under the same lock and atomic replacement as the verified baseline.
        sync = patch.get('config_sync', {})
        entry = sync.pop('sync_entry', None)
        if entry is not None:
            require(entry['at'] == sync['last_synced_at'] and
                    entry['direction'] in ('upload','download'), 'invalid sync entry')
            sync['history'] = config_history(p.get('config_sync', {})) + [entry]
        merge(p, patch)
    elif args.action == 'begin':
        p = data['projects'][name]
        require(p.get('server_id') in data['servers'], 'missing server')
        require(patch.get('kind') in ('pack','check'), 'missing kind')
        if patch['kind']=='check':
            require(patch.get('artifact_type','apk')=='apk', 'check requires apk')
            patch['artifact_type']='apk'
        require(not any(v.get('project','').casefold()==name.casefold() and v.get('status')=='running' for v in data['jobs'].values()),'existing_job')
        jid = uuid.uuid4().hex
        data['jobs'][jid] = dict(patch, project=name, server_id=p['server_id'], started_at=now(), status='running', stage='prepare')
        return {'id': jid}
    else:
        job = data['jobs'][name]
        require(not job.get('legacy') and job['status'] != 'success', 'closed job')
        require(not {'project','server_id','started_at','kind','legacy'} & patch.keys(), 'immutable job identity')
        merge(job, patch)
        require(job['status'] in ('running','failed','success'), 'invalid status')
        if job['status'] == 'running':
            job.pop('completed_at', None)
            job.pop('duration_seconds', None)
        else:
            job['completed_at'] = now()
            job['duration_seconds'] = round((dt.datetime.fromisoformat(job['completed_at']) - dt.datetime.fromisoformat(job['started_at'])).total_seconds(), 2)
        if job['status'] == 'success':
            require(job.get('artifacts') and all(isinstance(a.get('path'),str) and a['path'] and a.get('size_bytes',0)>0 and re.fullmatch('[a-fA-F0-9]{64}',a.get('sha256','')) for a in job['artifacts']), 'missing artifact verification')
            if job['kind'] == 'pack':
                u = job['upload']
                require(u['status']=='success' and u.get('remote_path') and u.get('download_url'), 'missing delivery')
            else:
                require(job.get('install_status')=='success', 'installation not confirmed')
        p = data['projects'][project_name(data, job['project'])]
        if job['kind']=='pack' and p.get('server_id') == job['server_id']:
            p['last_build'] = dict(pick(job, 'commit command completed_at log_path artifacts package_environment artifact_type'), job_id=name, status=job.get('build_status',job['status']))
            p['last_upload'] = dict(job.get('upload',{}), job_id=name)
    return {'saved': name}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('--file', type=Path, default=Path.home()/'.codex/remote-build/build-services.json')
    parser.add_argument('action', choices=['list','history','check','plan','migrate','server','project','begin','record'])
    parser.add_argument('name', nargs='?')
    parser.add_argument('--limit', type=int, default=10)
    args = parser.parse_args()
    return operate(args)


def operate(args, patch=_STDIN):
    """CLI and in-process callers share the same validation, lock and atomic writes."""
    path = args.file.expanduser()
    require(not path.is_symlink() and args.limit >= 0, 'invalid path or limit')
    if args.action in ('list','history','check','plan'):
        data = read(path)[2]
        if args.name:
            args.name = project_name(data, args.name)
            require(args.name in data['projects'], 'unknown project')
        if args.action in ('check','plan'):
            require(args.name, 'missing project')
            project = data['projects'][args.name]
            if args.action == 'check':
                sid = project.get('server_id')
                require(sid in data['servers'], 'missing server')
                server = data['servers'][sid]
                names = pick(server.get('review',{}),'web_container android_container web_port web_bind adb_port apk_dir data_dir network')
                return dict(pick(server,'host port username'),server_id=sid,review=names)
            request = json.load(sys.stdin) if patch is _STDIN else patch
            require(request.get('kind') in ('pack','check'), 'invalid kind')
            keys = 'module package_environment artifact_type channel channel_resolved'
            plan = pick(request.get('detected',{}),keys)
            saved = pick(project.get('build',{}),keys)
            if saved.get('channel') is None and not saved.get('channel_resolved'):
                saved.pop('channel',None)
                saved.pop('channel_resolved',None)
            if request['kind']=='check':
                saved.pop('package_environment',None)
                plan.pop('package_environment',None)
                require(request.get('artifact_type','apk')=='apk', 'check requires apk')
                request['artifact_type']='apk'
            plan.update(saved)
            plan.update(pick(request,keys))
            if request['kind']=='pack':
                require(request.get('package_environment','production')=='production','pack_release_only')
                plan['package_environment']='production'
                # Old saved APK choices never change the default for a new pack.
                plan['artifact_type']=request.get('artifact_type','aab')
                if 'channel' not in request and not plan.get('channel_resolved') and not plan.get('channel'):
                    flavor=project.get('build',{}).get('apk_flavor')
                    if flavor:
                        plan.update(channel=flavor,channel_resolved=True)
            if 'channel' in request:
                plan['channel_resolved']=True
            require(plan.get('artifact_type') in (None,'apk','aab'), 'invalid artifact type')
            if plan.get('package_environment'):
                build_type = {'test':'debug','production':'release'}.get(plan['package_environment'])
                require(build_type and request.get('build_type',build_type)==build_type,'Invalid build type')
                plan['build_type'] = build_type
            plan['config_source'] = 'server_production'
            plan['keep_application_id'] = True
            plan['missing']=[key for key in ('module','package_environment','artifact_type') if not plan.get(key)]
            return plan
        if args.action == 'history':
            return history(data,args.name,args.limit)
        rows = []
        for name,p in sorted(data['projects'].items()):
            if args.name and args.name != name:
                continue
            s = data['servers'].get(p.get('server_id'),{})
            rows.append(dict(pick(s,'host port username connection_status'), project=name,server_id=p.get('server_id'),initialized=p.get('initialized',False),branch=p.get('last_sync',{}).get('branch')))
        return rows
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(str(path)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        raw,version,data = read(path)
        result = update(data,args,patch)
        if args.action != 'migrate' or version != 2:
            write(path,raw,version,data)
        return result


if __name__ == '__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        sys.exit('Registry operation failed: '+(str(exc) if type(exc) is ValueError else type(exc).__name__))
