"""Small, read-only SSH payload for a single build wait."""
import json, os, re, time
from pathlib import Path


def build_summary(folder,state):
    if state.get('stage')=='package':
        if state['status']=='running':state['progress']='package'
        return state
    path=folder/'build.log'
    try:
        with path.open('rb') as f:
            f.seek(max(0,os.fstat(f.fileno()).st_size-262144))
            tail=f.read()
    except FileNotFoundError:
        return state
    if state['status']=='failed':
        tasks=re.findall(rb"Execution failed for task '(:[a-zA-Z0-9_:-]{1,128})'",tail)
        if tasks:state['failed_task']=tasks[-1].decode()
        for marker,reason in ((b'Failed to find target with hash string','sdk_platform'),
                              (b'OutOfMemoryError','gradle_memory'),(b'Could not resolve','dependencies'),
                              (b'No matching client found','firebase_package'),
                              (b'Keystore file not found','verify_certificate')):
            if marker in tail:
                state['reason']=reason
                break
    if state['status']=='ready':
        warnings=[code for marker,code in ((b'parsing kotlin metadata','kotlin_metadata'),
                  (b'Missing class ','missing_classes')) if marker in tail]
        if warnings:state['warnings']=warnings
    if state['status']=='running':
        for marker,phase in ((b'WithR8','r8'),(b'compile','compile'),
                             (b'> Task ','tasks'),(b'Installing Android SDK','sdk')):
            if marker in tail:
                state['progress']=phase
                break
    return state


def wait(folder):
    end=time.monotonic()+85
    while True:
        state=json.loads((folder/'state.json').read_text())
        if state['status'] not in ('starting','running') or time.monotonic()>end:
            return build_summary(folder,state)
        time.sleep(2)


def run(p):
    if os.geteuid()!=0:
        print(json.dumps(dict(error='need_root')))
        return
    if p.get('action')!='wait' or not re.fullmatch('[0-9a-f]{32}',p.get('id','')):
        print(json.dumps(dict(error='invalid_id')))
        return
    try:
        state=wait(Path.home()/'.remote-build-jobs'/p['id'])
    except (OSError, ValueError, KeyError):
        state=dict(error='inspect_job')
    print(json.dumps(state))
