import sys,select
from registry import require
from status import event as emit

def display_device(ssh,server):
    r=server['review']
    device=dict(containers=[r['web_container'],r['android_container']],ports=[int(r['web_port']),int(r['adb_port'])],
                mounts=[r['apk_dir'],r['data_dir']],serial=r['serial'],source=r['allowed_source_ip'],hd=r.get('emulator_profile')=='android16-hd-arm64')
    ssh.call('device',images=[r.get('web_image_id'),r.get('android_image_id')],**device)
    url='http://%s:%d/'%(server['host'],device['ports'][0])
    emit(stage='browser',url=url,serial=device['serial'],allowed_source=device['source'])
    return device,url


def confirm_browser(device):
    emit(stage='await_browser',serial=device['serial'])
    require(select.select([sys.stdin],[],[],300)[0] and sys.stdin.readline().strip()=='visible '+device['serial'],'browser_unconfirmed')



def verify_isolated(url,device):
    import ipaddress, os, shutil, subprocess
    from pathlib import Path
    source = ipaddress.IPv4Address(device['source'])
    require(source.is_global,'browser_source')
    deps = Path.home()/'.cache/codex-runtimes/codex-primary-runtime/dependencies/node'
    node = deps/'bin/node'
    if not node.is_file():
        node = shutil.which('node')
    require(node,'browser_runtime')
    env = {k:os.environ[k] for k in ('HOME','PATH','TMPDIR','LANG') if k in os.environ}
    env['NODE_PATH'] = str(deps/'node_modules')
    script = Path(__file__).with_name('isolated.cjs')
    minimum = ['1000','2200'] if device.get('hd') else []
    proc = subprocess.run([node,script,url,device['serial'],str(source),*minimum],env=env,
                          capture_output=True,timeout=110)
    code = proc.stdout.strip()
    if proc.returncode or code != b'verified':
        allowed = (b'browser_launch',b'browser_source',b'browser_device',b'browser_stream',b'browser_resolution')
        raise ValueError(code.decode() if code in allowed else 'browser_runtime')
    emit(stage='stream_verified')
