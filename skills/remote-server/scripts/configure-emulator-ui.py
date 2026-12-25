"""Run on server. Verify cached assets in one Docker call; apply only changed profiles."""
import argparse
import hashlib
import re
from pathlib import Path
import subprocess
import urllib.request

JAR_SHA256 = '752773d862915f3c6f8a14419aa7ea91b8778c16d26eac7bfeb2acd49fe4b17b'
JAR_URL = 'https://raw.githubusercontent.com/NetrisTV/ws-scrcpy/master/vendor/Genymobile/scrcpy/scrcpy-server.jar'


CACHE_COMMON = r"""
const fs = require('fs'), crypto = require('crypto');
const root = '/ws-scrcpy/dist/';
const marker = root + '.remote-server-ui.json';
const files = ['index.js','public/bundle.js','public/index.html',
    'public/emulator-ui.js','vendor/Genymobile/scrcpy/scrcpy-server.jar'];
const hashes = () => Object.fromEntries(files.map(f => [f,
    crypto.createHash('sha256').update(fs.readFileSync(root+f)).digest('hex')]));
"""
CACHE_CHECK = CACHE_COMMON + r"""
try {
    const saved = JSON.parse(fs.readFileSync(marker, 'utf8'));
    if (saved.signature !== process.argv[1] || JSON.stringify(saved.hashes) !== JSON.stringify(hashes())) process.exit(1);
    console.log('current');
} catch (_) { process.exit(1); }
"""
CACHE_WRITE = CACHE_COMMON + r"""
const temp = marker + '.' + process.pid;
fs.writeFileSync(temp, JSON.stringify({signature: process.argv[1], hashes: hashes()}));
fs.renameSync(temp, marker);
"""

def configure(container):
    def run(*args, **kw):
        return subprocess.run(['docker', *args], check=True, capture_output=True, **kw).stdout
    root = '/ws-scrcpy/dist'
    index_path = root + '/public/index.html'
    js = Path(__file__).with_name('emulator-ui.js')
    if not js.is_file():
        raise ValueError('Upload emulator-ui.js beside this script')
    signature = hashlib.sha256(Path(__file__).read_bytes() + js.read_bytes() + JAR_SHA256.encode()).hexdigest()
    # Verify actual files, not only a historical marker. No large bundle crosses Docker stdout.
    probe = subprocess.run(['docker','exec',container,'node','-e',CACHE_CHECK,signature],
                           capture_output=True)
    if probe.returncode == 0 and probe.stdout.strip() == b'current':
        print('UI_CURRENT=true')
        return
    html = run('exec', container, 'cat', index_path).decode()
    if '<head>' not in html:
        raise ValueError('Unsupported ws-scrcpy index; no changes applied')
    # Cache locally; fail closed if upstream changes rather than trusting a moving URL.
    cache = Path('/var/lib/remote-server/ws-scrcpy')
    cache.mkdir(parents=True, exist_ok=True)
    jar = cache / 'scrcpy-server-1.19-ws8.jar'
    if not jar.exists() or hashlib.sha256(jar.read_bytes()).hexdigest() != JAR_SHA256:
        with urllib.request.urlopen(JAR_URL, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != JAR_SHA256:
            raise ValueError('Upstream scrcpy JAR changed; review and pin a new release')
        jar.write_bytes(data)
    for rel in ('index.js', 'public/bundle.js', 'public/index.html',
                'vendor/Genymobile/scrcpy/scrcpy-server.jar'):
        target = root + '/' + rel
        run('exec', container, 'sh', '-c', 'test -e "$1.remote-server-original" || cp -p "$1" "$1.remote-server-original"', 'sh', target)
    restart = False
    for rel in ('index.js', 'public/bundle.js'):
        target = root + '/' + rel
        data = run('exec', container, 'cat', target)
        if b'1.19-ws2' not in data and b'1.19-ws8' not in data:
            raise ValueError('Unsupported ws-scrcpy version; retain backups and inspect')
        restart = restart or (rel == 'index.js' and b'1.19-ws2' in data)
        run('exec', '-i', container, 'tee', target, input=data.replace(b'1.19-ws2', b'1.19-ws8'))
    run('cp', str(jar), container + ':' + root + '/vendor/Genymobile/scrcpy/scrcpy-server.jar')
    run('cp', str(js), container + ':' + root + '/public/emulator-ui.js')
    html = re.sub(r'<script[^>]+src=[\"\']preview-(?:fit|quality)\.js[^>]*></script>', '', html)
    if 'emulator-ui.js' not in html:
        html = html.replace('<head>', '<head><script src="emulator-ui.js?v=20261225"></script>', 1)
    run('exec', '-i', container, 'tee', index_path, input=html.encode())
    run('exec', container, 'node', '-e', CACHE_WRITE, signature)
    if restart:
        run('restart', container)
    print('UI_CONFIGURED=true')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('container')
    configure(parser.parse_args().container)
