"""Executed only on the pinned SSH host. Input and output use private SSH pipes."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def handle(req):
    root = Path(req['root'])
    filename, alias = req['filename'], req['alias']
    require(root.is_absolute() and root.is_dir() and root.resolve() == root and
            root not in (Path('/'), Path.home()), 'invalid_remote_sign_directory')
    os.chdir(root)
    require(Path.cwd() == root, 'remote_directory_changed')
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}\.(?:jks|keystore)', filename, re.I),
            'invalid_sign_filename')
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', alias), 'invalid_sign_alias')
    dest = Path(filename)
    if req.get('resume'):
        require(re.fullmatch('[a-f0-9]{64}', req['resume']), 'invalid_sign_digest')
        require(dest.is_file() and not dest.is_symlink() and 0 < dest.stat().st_size <= 1048576,
                'missing_remote_key')
        data = dest.read_bytes()
        require(hashlib.sha256(data).hexdigest() == req['resume'], 'remote_key_changed')
        return transfer(data)
    require(not os.path.lexists(dest), 'sign_file_exists')
    require(Path('/usr/bin/keytool').is_file(), 'remote_keytool_missing')
    if req['action'] == 'probe':
        return dict(ready=True)
    require(req['action'] == 'generate', 'invalid_action')
    secret = req['password'].encode()
    require(len(secret) >= 8 and not any(c in secret for c in (b'\r', b'\n', b'\0')), 'invalid_password')
    with tempfile.TemporaryDirectory(dir=".", prefix='.sign-') as temp:
        key = Path(temp)/'new.jks'
        args = ['-keystore', str(key), '-storetype', 'JKS', '-alias', alias]
        result = sp.run(['/usr/bin/keytool','-genkeypair',*args,'-keyalg','RSA','-keysize','3072',
                         '-sigalg','SHA256withRSA','-validity','10000','-dname','CN=Android Release'],
                        input=secret+b'\n'+secret+b'\n\n', capture_output=True, timeout=90)
        require(result.returncode == 0 and key.is_file(), 'sign_keytool_failed')
        key.chmod(0o600)
        cert = sp.run(['/usr/bin/keytool','-exportcert',*args], input=secret+b'\n',
                      capture_output=True, timeout=30)
        require(cert.returncode == 0 and cert.stdout, 'sign_verify_failed')
        # Publish only a verified file, without ever replacing a concurrent writer.
        key_data = key.read_bytes()
        os.link(key, dest)
    require(dest.read_bytes() == key_data, 'sign_verify_failed')
    return dict(transfer(key_data), certificate_sha256=hashlib.sha256(cert.stdout).hexdigest())


def transfer(data):
    return dict(blob=base64.b64encode(data).decode(), sha256=hashlib.sha256(data).hexdigest())


if __name__ == '__main__':
    os.umask(0o077)
    try:
        response = handle(json.load(sys.stdin))
    except ValueError as exc:
        code = str(exc)
        response = dict(error=code if re.fullmatch('[a-z_]{1,48}', code) else 'invalid_sign_request')
    except (OSError, KeyError, TypeError, sp.SubprocessError):
        response = dict(error='remote_sign_failed')
    print(json.dumps(response))
