"""macOS password SSH transport. Password bytes stay in the native helper and SSH."""
import argparse
import base64
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

from registry import read, write, require

BASE = Path.home()/'.codex/remote-build'
HELPER = BASE/'bin/remote-keychain'


def native(*args):
    sp.run([HELPER,*args], check=True, stdout=sp.DEVNULL)


def identity(s):
    host, user, port = s['host'], s['username'], int(s.get('port',22))
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]*',host) and
            re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*',user) and 0 < port < 65536, 'Invalid SSH target')
    return f'{port}|{user}@{host}'


def prepare(path, sid, action):
    with open(str(path)+'.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        raw, version, data = read(path)
        s = data['servers'][sid]
        require(s.get('auth_method') in ('password','keychain'), 'Use the existing key/agent transport')
        account = identity(s)
        require(s.get('keychain_account',account)==account, 'Keychain reference mismatch')
        legacy = s.get('password_file')
        old = None
        if legacy:
            old = Path(legacy).expanduser()
            require(old.parent == BASE/'credentials' and not old.is_symlink() and not old.parent.is_symlink(), 'Unexpected legacy path')
        if old and old.exists():
            require(action=='migrate','Run explicit credential migration first')
            require(all(identity(v)==account for v in data['servers'].values() if v.get('password_file')==legacy),'Shared credential needs separate review')
            before = old.stat()
            native('import', account, old)
            native('check', account)
        elif action != 'migrate':
            native('replace' if action=='replace' else 'ensure',account)
        elif not legacy:
            return s
        s.pop('password_file',None)
        s.update(auth_method='keychain',keychain_account=account)
        if legacy or version != 2 or read(path)[2]['servers'][sid] != s:
            write(path,raw,version,data)
        if old and old.exists() and not any(v.get('password_file')==legacy for v in data['servers'].values()):
            require(read(path)[2]['servers'][sid]==s and old.stat()==before,'Legacy file changed, retained')
            native('import',account,old)
            old.unlink()
            print('Keychain verified, legacy file removed')
        elif action=='migrate':
            print('Reference updated. Missing credentials will prompt on first use.')
        return s


def pin(s, folder):
    fingerprint = s.get('host_key_fingerprint')
    if not fingerprint:
        require(s.get('connection_status')!='verified','Missing registered fingerprint')
        return ['-o','StrictHostKeyChecking=accept-new']
    host,port=s['host'],int(s.get('port',22))
    target=host if port==22 else f'[{host}]:{port}'
    keys=sp.run(['/usr/bin/ssh-keygen','-F',target],capture_output=True,text=True,check=True).stdout
    for line in keys.splitlines():
        if not line or line.startswith(('#','@')):
            continue
        fields=line.split()
        key=base64.b64decode(fields[2],validate=True)
        actual='SHA256:'+base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip('=')
        if actual==fingerprint:
            known=Path(folder)/'known_hosts'
            known.write_text(line+'\n')
            return ['-o','StrictHostKeyChecking=yes','-o',f'UserKnownHostsFile={known}', '-o','GlobalKnownHostsFile=/dev/null']
    raise ValueError('Host key mismatch. Stopped before authentication.')


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser()
    parser.add_argument('--file',type=Path,default=BASE/'build-services.json')
    parser.add_argument('action',choices=['migrate','replace','ssh','check'])
    parser.add_argument('server')
    parser.add_argument('command',nargs='?')
    args=parser.parse_args()
    path=args.file.expanduser()
    require(path.is_file() and not path.is_symlink(), 'Registry not found or unsafe')
    require(HELPER.is_file() and not HELPER.is_symlink() and HELPER.stat().st_uid==os.getuid() and not HELPER.stat().st_mode & 0o022, 'Install the private native helper')
    if args.action=='check':
        native('check',identity(read(path)[2]['servers'][args.server]))
        print('Keychain entry accessible')
        return 0
    s=prepare(path,args.server,args.action)
    if args.action!='ssh':
        return 0
    with tempfile.TemporaryDirectory() as folder:
        env=dict(os.environ,SSH_ASKPASS=str(HELPER),SSH_ASKPASS_REQUIRE='force',DISPLAY=':0',REMOTE_SERVER_ACCOUNT=identity(s),LC_ALL='C')
        options=['-F','/dev/null','-T','-o','ConnectTimeout=10','-o','NumberOfPasswordPrompts=1','-o','PreferredAuthentications=password','-o','UpdateHostKeys=no']
        cmd=['/usr/bin/ssh',*options,*pin(s,folder),'-p',str(s.get('port',22)),'-l',s['username'],s['host'],args.command or 'bash -se']
        return sp.run(cmd,env=env).returncode


if __name__=='__main__':
    try:
        sys.exit(main())
    except (ValueError,OSError,KeyError,sp.CalledProcessError) as exc:
        sys.exit(str(exc) if type(exc) is ValueError else 'Connection helper stopped: '+type(exc).__name__)
