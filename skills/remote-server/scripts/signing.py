"""Local Android release keys. Never pass passwords in arguments or logs."""
import hashlib
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile

from registry import require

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
    emit(stage='confirm_sign', output_dir=str(root),
         question='正式配置目录中未找到签名文件。是否在此目录生成新签名？已有应用请先找回原签名。')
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


def generate(root, filename, alias):
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}\.(?:jks|keystore)', filename, re.I),
            'invalid_sign_filename')
    require(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', alias), 'invalid_sign_alias')
    dest = root/filename
    require(not os.path.lexists(dest), 'sign_file_exists')
    secret = password()
    with tempfile.TemporaryDirectory(dir=root, prefix='.sign-') as temp:
        key = Path(temp)/'new.jks'
        args = ['-keystore', str(key), '-storetype', 'JKS', '-alias', alias]
        result = sp.run(['keytool','-genkeypair',*args,'-keyalg','RSA','-keysize','3072',
                         '-sigalg','SHA256withRSA','-validity','10000','-dname','CN=Android Release'],
                        input=secret+b'\n'+secret+b'\n\n', capture_output=True, timeout=90)
        require(result.returncode == 0 and key.is_file(), 'sign_keytool_failed')
        key.chmod(0o600)
        cert = sp.run(['keytool','-exportcert',*args], input=secret+b'\n',
                      capture_output=True, timeout=30)
        require(cert.returncode == 0 and cert.stdout, 'sign_verify_failed')
        # Publish only a verified file, without ever replacing a concurrent writer.
        os.link(key, dest)
    return dict(path=str(dest), alias=alias, certificate_sha256=hashlib.sha256(cert.stdout).hexdigest())


def run(args, emit):
    value = args.output_dir or args.directory
    if not value:
        emit(stage='need_parameters', missing=['output_dir'])
        return
    root = directory(value)
    if args.check_only:
        if check(root, emit):
            emit(stage='sign_present', output_dir=str(root))
        return
    emit(stage='sign_created', **generate(root, args.filename, args.alias))
