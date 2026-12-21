"""Remote-only generation, identical local copy. Never pass passwords in arguments or logs."""
import base64
import hashlib
import json
import shlex
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile

from registry import require, read, project_name
from session import Session

EXTENSIONS = {'.jks', '.keystore', '.p12', '.pfx', '.pkcs12'}


def directory(value):
    path = Path(value).expanduser()
    require(path.is_absolute() and path.is_dir() and not path.is_symlink()
            and path.resolve() not in (Path('/'), Path.home()), 'invalid_sign_directory')
    return path.resolve()


def has_key(root):
    def fail(error):
        raise error
    for base, folders, names in os.walk(root, onerror=fail):
        folders[:] = [d for d in folders if d != '.git' and not (Path(base)/d).is_symlink()]
        for name in names:
            path = Path(base)/name
            if path.suffix.lower() in EXTENSIONS and not path.is_symlink() and path.is_file():
                require(path.stat().st_size > 0, 'empty_sign_file')
                return True
    return False


def check(root, emit):
    if has_key(root):
        return True
    emit(stage='confirm_sign', local_dir=str(root),
         question='正式配置目录中未找到签名文件。是否在远程配置目录生成新签名并复制到此本地目录？已有应用请先找回原签名。')
    return False


def password():
    def ask(prompt):
        dialog = 'text returned of (display dialog "' + prompt + '" default answer "" with hidden answer buttons {"取消", "确定"} default button "确定" cancel button "取消")'
        result = sp.run(['/usr/bin/osascript', '-e', dialog], capture_output=True, timeout=300)
        require(result.returncode == 0, 'sign_cancelled')
        return result.stdout.rstrip(b'\r\n')
    value = ask('设置 Android 签名密码（至少 8 位，密钥与密钥库共用，请妥善备份）')
    require(len(value.decode('utf-8')) >= 8 and not any(c in value for c in (b'\r', b'\n', b'\0')), 'invalid_sign_password')
    require(value == ask('再次输入签名密码'), 'sign_password_mismatch')
    return value


def request(ssh, params):
    # The command contains static code only. No credentials in argv, logs or the registry.
    worker = Path(__file__).with_name('server_sign.py').read_text()
    cmd = '/usr/bin/python3 -I -c ' + shlex.quote(worker)
    command = ('grep -qx ID=ubuntu /etc/os-release || exit 41\n'
               'if [ "$(id -u)" = 0 ]; then exec ' + cmd + '; fi\nexec sudo -n -H ' + cmd)
    result = ssh.run(command, json.dumps(params).encode(), timeout=150)
    require(result.returncode == 0, 'remote_sign_connection_failed')
    reply = json.loads(result.stdout)
    require(isinstance(reply, dict), 'invalid_sign_response')
    if 'error' in reply:
        raise ValueError(reply['error'] if reply['error'] in (
            'invalid_remote_sign_directory', 'remote_directory_changed', 'remote_key_changed',
            'sign_file_exists', 'missing_remote_key', 'remote_keytool_missing',
            'sign_keytool_failed', 'sign_verify_failed') else 'remote_sign_failed')
    return reply


def publish(dest, reply):
    blob = base64.b64decode(reply['blob'], validate=True)
    require(0 < len(blob) <= 1048576 and hashlib.sha256(blob).hexdigest() == reply['sha256'],
            'sign_transfer_mismatch')
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.sign-') as temp:
        path = Path(temp)/'verified.jks'
        path.write_bytes(blob)
        path.chmod(0o600)
        require(hashlib.sha256(path.read_bytes()).hexdigest() == reply['sha256'], 'sign_copy_mismatch')
        os.link(path, dest)
    require(hashlib.sha256(dest.read_bytes()).hexdigest() == reply['sha256'], 'sign_copy_mismatch')


def run(args, emit):
    if args.check_only:
        require(not (args.output_dir or args.server or args.resume_sha256), 'invalid_arguments')
        require(not (args.local_dir and args.project), 'invalid_arguments')
        source = args.local_dir or args.project
        if not source:
            emit(stage='need_parameters', missing=['local_dir'])
            return
        root = directory(source)
        if check(root, emit):
            emit(stage='sign_present', local_dir=str(root))
        return
    missing = [name for name in ('output_dir','local_dir') if not getattr(args,name)]
    if not (args.project or args.server):
        missing.append('project_or_server')
    if missing:
        emit(stage='need_parameters', missing=missing)
        return
    require(not (args.project and args.server), 'choose_one_sign_target')
    remote = Path(args.output_dir)
    require(remote.is_absolute() and remote != Path('/') and '..' not in remote.parts
            and not re.search(r'[\x00-\x1f]', args.output_dir), 'invalid_remote_sign_directory')
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}\.(?:jks|keystore)',args.filename,re.I),
            'invalid_sign_filename')
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}',args.alias),'invalid_sign_alias')
    root = directory(args.local_dir)
    dest = root/args.filename
    require(not os.path.lexists(dest), 'local_sign_file_exists')
    require(not args.file.expanduser().is_symlink(), 'unsafe_registry')
    data = read(args.file.expanduser())[2]
    sid = args.server
    if args.project:
        name = project_name(data,args.project)
        sid = data['projects'].get(name,{}).get('server_id')
    require(sid in data['servers'], 'unknown_sign_server')
    server = data['servers'][sid]
    info = dict(server=server['host'], remote_path=str(remote/args.filename), local_path=str(dest))
    emit(stage='connecting', **info)
    ssh = Session(args.file.expanduser(),sid)
    require(ssh.server == server, 'server_changed')
    params = dict(root=str(remote),filename=args.filename,alias=args.alias)
    if args.resume_sha256:
        require(re.fullmatch('[a-f0-9]{64}',args.resume_sha256),'invalid_sign_digest')
        reply = request(ssh,dict(params,action='copy',resume=args.resume_sha256))
        require(reply.get('sha256') == args.resume_sha256,'remote_key_changed')
    else:
        require(request(ssh,dict(params,action='probe')).get('ready') is True,'remote_not_ready')
        reply = request(ssh,dict(params,action='generate',password=password().decode()))
        require(re.fullmatch('[a-f0-9]{64}',reply['certificate_sha256']),'invalid_sign_response')
        info.update(alias=args.alias,certificate_sha256=reply['certificate_sha256'])
    require(re.fullmatch('[a-f0-9]{64}',reply['sha256']),'invalid_sign_response')
    try:
        publish(dest,reply)
    except (OSError, KeyError, ValueError):
        emit(stage='failed',reason='remote_created_copy_failed',sha256=reply['sha256'],**info)
        return 1
    emit(stage='sign_copied' if args.resume_sha256 else 'sign_created',sha256=reply['sha256'],**info)
