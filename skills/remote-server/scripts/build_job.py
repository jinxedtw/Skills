"""Remote Ubuntu worker. Run from the verified checkout as its build user."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time


def save(folder, **fields):
    tmp = folder/'state.tmp'
    tmp.write_text(json.dumps(dict(fields, updated_at=time.time())))
    tmp.replace(folder/'state.json')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def scan(root):
    for path in root.rglob('*'):
        if path.suffix.lower() not in ('.aab','.apk','.zip') or path.is_symlink() or not path.is_file():
            continue
        stat = path.stat()
        yield path, (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def platforms(sdk):
    return {p.name for p in (sdk/'platforms').glob('android-*')
            if (p/'android.jar').is_file() and (p/'package.xml').is_file()}


def installed_target(log, previous, sdk):
    # Only when this invocation completed an SDK install and then missed that exact target.
    match = re.search(rb"Failed to find target with hash string 'android-([0-9]{1,3})'", log)
    if not match or b'Execution failed for task' in log or b'> Task ' in log:
        return None
    api = match[1]
    name = 'android-'+api.decode()
    if (name in platforms(sdk)-previous and
            re.search(rb'Install Android SDK Platform '+api+rb' \(revision [^"\n]+\)" finished', log)):
        return name
    return None


def gradle(folder, spec, lock, root, git):
    sdk = Path(os.environ.get('ANDROID_HOME','/nonexistent'))
    retries = []
    while True:
        previous = platforms(sdk)
        before = dict(scan(root))
        log_path = folder/'build.log'
        save(folder, status='running', stage='gradle', pid=os.getpid(), sdk_retries=retries)
        with log_path.open('xb') as log:
            proc = subprocess.run(spec['command'], stdout=log, stderr=subprocess.STDOUT,
                                  pass_fds=(lock.fileno(),))
        if not proc.returncode or not spec.get('check_sdk_retry') or len(retries)>=2:
            return proc, before, retries
        with log_path.open('rb') as f:
            if os.fstat(f.fileno()).st_size > 1048576:
                return proc, before, retries
            target = installed_target(f.read(), previous, sdk)
        if not target or target in retries:
            return proc, before, retries
        need(git('rev-parse','HEAD')==spec['commit'] and not git('status','--porcelain','-uno'),
             'checkout_changed')
        need(fingerprint()==spec['fingerprint'],'build_inputs_changed')
        need(hashlib.sha256(json.dumps(manifest(Path(spec['config'])),sort_keys=True).encode()).hexdigest()
             ==spec['config_sha256'],'config_changed')
        retries.append(target)
        log_path.rename(folder/('sdk-'+target+'.log'))


def worker(folder, lock):
    spec = json.loads((folder/'request.json').read_text())
    stage = 'preflight'
    result = {}
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def git(*args):
            return subprocess.check_output(['git',*args],text=True,timeout=20).strip()
        if git('rev-parse','HEAD') != spec['commit'] or git('rev-parse','--show-toplevel') != str(Path.cwd()):
            raise ValueError('checkout changed')
        root = Path(spec['output']).resolve()
        root.relative_to(Path.cwd())
        if root == Path.cwd():
            raise ValueError('select a dedicated output directory')
        if 'fingerprint' in spec:
            need(fingerprint()==spec['fingerprint'],'build_inputs_changed')
            if spec.get('config'):
                need(hashlib.sha256(json.dumps(manifest(Path(spec['config'])),sort_keys=True).encode()).hexdigest()==spec['config_sha256'],'config_changed')
        stage = 'gradle'
        package=spec.get('package_env_bundle',False)
        with isolate_bundles(folder,root) if package else contextlib.nullcontext():
            proc, before, retries = gradle(folder, spec, lock, root, git)
            generated=dict(scan(root))
        if retries:result['sdk_retries']=retries
        result['exit_code'] = proc.returncode
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode,'gradle')
        stage = 'artifacts'
        if git('rev-parse','HEAD') != spec['commit']:
            raise ValueError('checkout changed')
        if spec.get('config'):
            need(hashlib.sha256(json.dumps(manifest(Path(spec['config'])),sort_keys=True).encode()).hexdigest()==spec['config_sha256'],'config_changed')
        artifacts = []
        for path, fp in generated.items():
            if fp == before.get(path) or not fp[2] or path.suffix.lower() != '.'+spec['type']:
                continue
            path.resolve().relative_to(root)
            if package:
                need(not artifacts,'ambiguous_bundle')
                original=path
                stage='package'
                save(folder,status='running',stage=stage,pid=os.getpid())
                path=package_env_bundle(folder,path,spec)
                dest=folder/'artifacts'/path.name
            else:
                dest = folder/'artifacts'/path.relative_to(root)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,dest)
            checksum = digest(dest)
            if digest(path) != checksum:
                raise ValueError('unstable output')
            artifacts.append(dict(path=str(dest), source=str(path),size_bytes=dest.stat().st_size,sha256=checksum))
            if package:
                artifacts[-1]['bundle']=dict(path=str(original),size_bytes=original.stat().st_size,sha256=digest(original))
        if not artifacts:
            raise ValueError('no fresh output')
        save(folder,status='ready',stage='verify',artifacts=artifacts,**result)
    except Exception as exc:
        codes={'wrong_variant','wrong_package','verify_config_scope','verify_bundle','verify_certificate',
               'verify_zip','zip_failed','ambiguous_bundle','checkout_changed','config_changed','build_inputs_changed'}
        if type(exc)==ValueError and str(exc) in codes:result['reason']=str(exc)
        save(folder,status='failed',stage=stage,error='no_fresh_output' if str(exc)=='no fresh output' else type(exc).__name__,**result)
        raise


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','poll','worker','lock-path'])
    parser.add_argument('id',nargs='?')
    args = parser.parse_args()
    lock = Path.cwd()/'.git'
    if not lock.is_dir():
        lock = Path(subprocess.check_output(['git','rev-parse','--absolute-git-dir'],text=True).strip())
    lock = lock.resolve()/'remote-server.lock'
    if args.action == 'lock-path':
        print(lock)
        return
    if not re.fullmatch('[a-f0-9]{32}',args.id or ''):
        sys.exit('invalid job ID')
    folder = Path.home()/'.remote-build-jobs'/args.id
    if args.action == 'start':
        spec = json.load(sys.stdin)
        cmd = spec['command']
        if not (isinstance(cmd,list) and all(isinstance(x,str) for x in cmd) and len(cmd)>2 and cmd[:2] in (['sh','gradlew'],['sh','gradew']) and spec['type'] in ('aab','apk','zip') and spec['commit'] and spec['output']):
            sys.exit('invalid build request')
        folder.mkdir(parents=True,exist_ok=False)
        (folder/'request.json').write_text(json.dumps(spec))
        save(folder,status='starting',stage='preflight')
        with (folder/'worker.log').open('xb') as log:
            subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'worker',args.id],start_new_session=True,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
    elif args.action == 'worker':
        with lock.open('a') as f:
            worker(folder,f)
        return
    print((folder/'state.json').read_text())


if __name__ == '__main__':
    main()
