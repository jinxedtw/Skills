"""Short-lived OpenSSH multiplexing, restricted to one pinned login."""
import hashlib
import re
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import fcntl
import stat
import status
from connect import BASE, HELPER, identity, prepare, pin
from registry import read, require


class Session:
    def __init__(self, path, sid, bootstrap=False):
        self.registry_path,self.sid=path,sid
        server = read(path)[2]['servers'][sid]
        self.server = server
        require(bootstrap or server.get('host_key_fingerprint') and server.get('connection_status')=='verified', 'verify_host_first')
        account = identity(server)
        tag = hashlib.sha256(json.dumps([str(path.resolve()),sid,account,server.get('host_key_fingerprint') or os.urandom(16).hex(),server['auth_method'],server.get('key_file')]).encode()).hexdigest()[:24]
        directory = BASE/'sockets'
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o077, 'unsafe_socket_directory')
        self.addr = ['-p',str(server.get('port',22)),'-l',server['username'],server['host']]
        self.base = ['/usr/bin/ssh','-F','/dev/null','-T','-C','-S',str(directory/tag),'-o','ConnectTimeout=10','-o','UpdateHostKeys=no']
        with (directory/(tag+'.lock')).open('a') as lock, tempfile.TemporaryDirectory() as folder:
            fcntl.flock(lock,fcntl.LOCK_EX)
            options = pin(server,folder)
            if sp.run(self.base+['-O','check']+self.addr,capture_output=True,timeout=5).returncode==0:
                status.count('reused')
                return
            env = dict(os.environ,LC_ALL='C')
            if server['auth_method'] in ('keychain','password'):
                require(HELPER.is_file() and not HELPER.is_symlink() and HELPER.stat().st_uid==os.getuid() and not HELPER.stat().st_mode & 0o022, 'verify_keychain_helper')
                prepared=prepare(path,sid,'ssh')
                expected=dict(server,auth_method='keychain',keychain_account=account) if bootstrap else server
                require(prepared==expected,'reload_server')
                self.server=prepared
                env.update(SSH_ASKPASS=str(HELPER),SSH_ASKPASS_REQUIRE='force',DISPLAY=':0',REMOTE_SERVER_ACCOUNT=account)
                options += ['-o','NumberOfPasswordPrompts=1','-o','PreferredAuthentications=password']
            else:
                options += ['-o','BatchMode=yes','-o','PreferredAuthentications=publickey']
                if server.get('key_file'):
                    options += ['-i',str(Path(server['key_file']).expanduser()),'-o','IdentitiesOnly=yes']
            if not server.get('host_key_fingerprint'):
                options+=['-v']
            cmd=self.base+options+['-M','-N','-f','-o','ControlPersist=90','-o','ServerAliveInterval=20','-o','ServerAliveCountMax=3']+self.addr
            with tempfile.TemporaryFile() as err:
                status.count('ssh')
                try:
                    result=sp.run(cmd,env=env,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=err,timeout=120)
                except sp.TimeoutExpired:
                    raise ValueError('SSH: timed out') from None
                if result.returncode:
                    err.seek(0)
                    reason=err.read().lower()
                    for keyword in ('host key','permission denied','timed out','refused','cancelled'):
                        if keyword.encode() in reason:
                            raise ValueError('SSH: '+keyword)
                    if any(message in reason for message in (b'no route to host',b'network is unreachable',b'could not resolve hostname')):
                        raise ValueError('SSH: unreachable')
                    raise ValueError('ssh_failed')
                self.fingerprint=server.get('host_key_fingerprint')
                if not self.fingerprint:
                    err.seek(0)
                    keys=set(re.findall(rb'Server host key: [^ ]+ (SHA256:[A-Za-z0-9+/]+)',err.read()))
                    require(len(keys)==1,'verify_fingerprint')
                    self.fingerprint=keys.pop().decode()
                    pin(dict(server,host_key_fingerprint=self.fingerprint),folder)

    def run(self, command, payload=b'', timeout=120):
        # If the master has expired, fail closed instead of opening an unpinned connection.
        cmd=self.base+['-o','ProxyCommand=/usr/bin/false','-o','BatchMode=yes']+self.addr+[command]
        if hasattr(payload,'fileno'):return sp.run(cmd,stdin=payload,capture_output=True,timeout=timeout)
        return sp.run(cmd,input=payload,capture_output=True,timeout=timeout)

    def call(self, action, **params):
        status.count('requests')
        folder=Path(__file__).parent
        program=(folder/('job_wait.py' if action=='wait' else 'server_ops.py')).read_bytes()
        if action=='config':program+=b'\n'+(folder/'config_io.py').read_bytes()
        if action=='initialize':
            program+=b'\n'+(folder/'init_ops.py').read_bytes()
        if action in ('start','preflight') and params['spec'].get('package_env_bundle'):
            program+=b'\n'+(folder/'bundle_delivery.py').read_bytes()
        if action=='start':
            params['worker']=program.decode()+'\n'+(folder/'build_job.py').read_text()
            params['checksum']=hashlib.sha256(params['worker'].encode()).hexdigest()
        payload=program+b'\nrun('+repr(dict(action=action,**params)).encode()+b')\n'
        command='''grep -qx ID=ubuntu /etc/os-release || exit 41
if [ "$(id -u)" = 0 ]; then exec python3 -; fi
sudo -n -H python3 - || exit 42'''
        status.metrics['payload_bytes']=status.metrics.get('payload_bytes',0)+len(payload)
        reply=self.run(command,payload,timeout=220)
        require(reply.returncode!=41,'ubuntu_required')
        require(reply.returncode!=42,'check_sudo_or_python')
        require(reply.returncode==0,'session_interrupted_or_sudo_failed')
        try:
            out=json.loads(reply.stdout)
        except ValueError:
            raise ValueError('invalid_remote_response') from None
        if action=='wait' and out.get('status')=='failed' and out.get('stage'):
            return out
        require('error' not in out,out.get('error'))
        return out
