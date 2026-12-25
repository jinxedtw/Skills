"""Prepare a local Android 16 ARM64 image from the pinned Google emulator image.
Run as root on the selected Linux server; never touches existing containers/data.
"""
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile

BASE = 'redroid/redroid@sha256:d89f520484bd16aac244e9832a150f72a8b9296f0b4439f3667c8181d1f3b77f'
TARGET = 'remote-server/redroid16-arm64:20261224'
SOURCE = 'https://dl.google.com/android/repository/sys-img/google_apis/x86_64-36_r07.zip'
SOURCE_SHA1 = 'c6bf44bdcd885bb902b4ba752d111a073ad7a817'

def digest(path, algorithm='sha256'):
    h = hashlib.new(algorithm)
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''): h.update(block)
    return h.hexdigest()

def extract_system(image, output):
    # Layout pinned by the complete official archive checksum, not a general LP parser.
    base = 4096 * 512
    with open(image, 'rb') as src:
        src.seek(base + 12288)
        header = bytearray(src.read(128))
        magic, major, minor, size = struct.unpack_from('<IHHI', header)
        if (magic, major, size) != (0x414C5030, 10, 128):
            raise ValueError('Unexpected LP metadata version')
        saved = bytes(header[12:44]); header[12:44] = bytes(32)
        if hashlib.sha256(header).digest() != saved:
            raise ValueError('LP header checksum mismatch')
        tables = src.read(struct.unpack_from('<I', header, 44)[0])
        if hashlib.sha256(tables).digest() != bytes(header[48:80]):
            raise ValueError('LP table checksum mismatch')
        po, pn, ps = struct.unpack_from('<III', header, 80)
        eo, en, es = struct.unpack_from('<III', header, 92)
        if ps != 52 or es != 24: raise ValueError('Unexpected LP entry size')
        for i in range(pn):
            p = tables[po+i*ps:po+(i+1)*ps]
            if p[:36].split(b'\0')[0] != b'system': continue
            first, count = struct.unpack_from('<II', p, 40)
            if first+count > en: raise ValueError('Invalid LP extent count')
            with open(output, 'wb') as dst:
                for j in range(first, first+count):
                    sectors, kind, sector, device = struct.unpack_from('<QIQI', tables, eo+j*es)
                    if kind != 0 or device != 0: raise ValueError('Unsupported LP extent')
                    src.seek(base + sector*512)
                    remaining = sectors*512
                    while remaining:
                        chunk = src.read(min(8*1024*1024, remaining))
                        if not chunk: raise ValueError('Truncated system image')
                        dst.write(chunk); remaining -= len(chunk)
            return
    raise ValueError('system partition not found')

def main():
    if os.geteuid() != 0: raise ValueError('Run on server as root')
    if os.uname().machine != 'x86_64': raise ValueError('This profile requires x86_64')
    run = lambda *a: subprocess.run(a, check=True)
    if subprocess.run(['docker','image','inspect',TARGET], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode == 0:
        print(TARGET); return
    cache = Path('/var/lib/remote-server/nativebridge16')
    cache.mkdir(parents=True, exist_ok=True)
    payload = cache/'payload/system'
    required = ['lib64/libndk_translation.so', 'lib64/libberberis_exec_region.so',
                'lib64/arm64', 'bin/arm64', 'etc/ld.config.arm64.txt']
    manifest = cache/'payload-sha256.json'
    import json
    def hashes():
        return {str(p.relative_to(payload)): digest(p) for p in payload.rglob('*')
                if p.is_file() and not p.is_symlink()}
    valid = (manifest.is_file() and all((payload/p).exists() for p in required)
             and json.loads(manifest.read_text()) == hashes())
    if not valid:
        if shutil.disk_usage(cache).free < 8*1024**3:
            raise ValueError('Need 8 GiB free for official image extraction')
        archive = cache/'system.zip'
        if not archive.exists() or digest(archive, 'sha1') != SOURCE_SHA1:
            part = cache/'system.zip.part'
            with urllib.request.urlopen(SOURCE, timeout=120) as response, open(part,'wb') as dst:
                shutil.copyfileobj(response, dst, 8*1024*1024)
            if digest(part, 'sha1') != SOURCE_SHA1: raise ValueError('Official image checksum mismatch')
            part.replace(archive)
        image = cache/'official-system.img'
        with zipfile.ZipFile(archive) as z, z.open('x86_64/system.img') as src, open(image,'wb') as dst:
            shutil.copyfileobj(src, dst, 8*1024*1024)
        ext4 = cache/'system.ext4'
        extract_system(image, ext4)
        with tempfile.TemporaryDirectory(prefix='nativebridge-', dir=cache) as mount:
            run('mount','-o','ro,noload,loop',str(ext4),mount)
            try:
                source = Path(mount)/'system'
                files = [p for p in (source/'lib64').iterdir()
                         if 'ndk_translation' in p.name or 'berberis' in p.name]
                files += [source/'lib64/arm64', source/'bin/arm64']
                files += list((source/'etc').glob('ld.config.arm*.txt'))
                files += list((source/'etc').glob('cpuinfo.arm*.txt'))
                files += [source/'etc/binfmt_misc', source/'etc/init/ndk_translation.rc']
                for p in files:
                    dest = payload/p.relative_to(source); dest.parent.mkdir(parents=True, exist_ok=True)
                    if p.is_dir(): shutil.copytree(p, dest, symlinks=True, dirs_exist_ok=True)
                    else: shutil.copy2(p, dest, follow_symlinks=False)
            finally: run('umount',mount)
        link = payload/'lib64/libnb.so'
        if not link.is_symlink():
            if link.exists(): raise ValueError('Unexpected libnb.so file')
            link.symlink_to('libndk_translation.so')
        if not all((payload/p).exists() for p in required): raise ValueError('Incomplete bridge payload')
        manifest.write_text(json.dumps(hashes(), sort_keys=True, indent=2)+'\n')
        image.unlink()  # Only our extracted temporary image; preserve archive and ext4.
    (cache/'.dockerignore').write_text('*\n!Dockerfile\n!payload/\n!payload/**\n')
    (cache/'Dockerfile').write_text('FROM '+BASE+'\nCOPY payload/system/ /system/\n')
    run('docker','build','-t',TARGET,str(cache))
    print(TARGET)

if __name__ == '__main__': main()
