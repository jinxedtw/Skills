"""Package a fresh, signed env or mongo release when the project only renames AABs."""
import contextlib
import xml.etree.ElementTree as ET


@contextlib.contextmanager
def isolate_bundles(folder,root):
    # Some bundle tasks rename every AAB in the variant directory.
    backup=folder/'prior-bundles'
    backup.mkdir()
    try:
        for old in root.glob('*.aab'):
            need(old.is_file() and not old.is_symlink(),'invalid_prior_bundle')
            old.rename(backup/old.name)
        yield
    finally:
        for old in backup.iterdir():
            if not (root/old.name).exists():
                old.rename(root/old.name)


def bundle_identity(spec,module):
    mongo=spec.get('mongo_bundle',False)
    values=pack_properties(Path(spec['config']),mongo)
    field='packageId' if mongo else 'packageName'
    need(all(values.get(k) for k in (field,'keystore','keyName','storePwd')),'verify_config_scope')
    name=values[field].strip()
    flavor=values['flavor']
    need(name and name!='com.test.app','wrong_package')
    need(spec['command'][2].endswith(':bundle'+flavor[:1].upper()+flavor[1:]+'Release'),'wrong_variant')
    if mongo:need(name==spec['expected_package'],'wrong_package')
    key=(module/values['keystore']).resolve()
    need(key.is_file(),'verify_certificate')
    result=sp.run(['keytool','-exportcert','-keystore',str(key),'-alias',values['keyName']],
                  input=(values['storePwd']+'\n').encode(),capture_output=True,timeout=20)
    cert=result.stdout
    need(result.returncode==0 and cert,'verify_certificate')
    if mongo:need(hashlib.sha256(cert).hexdigest()==spec['expected_certificate'],'verify_certificate')
    return name,flavor,cert,values.get('zipPassword')


def package_env_bundle(folder,source,spec):
    import pexpect
    import shutil
    module=source.parents[4]
    name,flavor,cert,password=bundle_identity(spec,module)
    variant=flavor+'Release'
    need(source.parent.name==variant,'wrong_variant')
    meta=module/'build/intermediates/merged_manifests'/variant/('process'+variant[:1].upper()+variant[1:]+'Manifest')/'AndroidManifest.xml'
    manifest=ET.parse(meta).getroot()
    need(manifest.get('package')==name,'wrong_package')
    stage=folder/'package'
    stage.mkdir()
    copy=stage/source.name
    shutil.copyfile(source,copy)
    mapping='BUNDLE-METADATA/com.android.tools.build.obfuscation/proguard.map'
    with zipfile.ZipFile(source) as z:
        names=z.namelist()
        need(len(set(names))==len(names) and name.encode() in z.read('base/manifest/AndroidManifest.xml'),'wrong_package')
    if mapping in names:
        sp.run(['zip','-q','-d',str(copy),mapping],capture_output=True,check=True)
    with zipfile.ZipFile(copy) as z,zipfile.ZipFile(source) as original:
        need(len(z.namelist())==len(set(z.namelist())) and set(z.namelist())==set(names)-{mapping},'verify_bundle')
        for item in z.namelist():
            # Reading to EOF verifies CRC. Bound memory even for a large single asset.
            with z.open(item) as new,original.open(item) as old:
                while True:
                    block=new.read(1048576)
                    need(block==old.read(1048576),'verify_bundle')
                    if not block:break
    result=sp.run(['jarsigner','-J-Duser.language=en','-verify','-verbose','-certs',str(copy)],capture_output=True,timeout=90)
    need(result.returncode==0 and b'jar verified.' in result.stdout and b'unsigned entries' not in result.stdout,'verify_certificate')
    signed=sp.run(['keytool','-printcert','-rfc','-jarfile',str(copy)],capture_output=True,timeout=60,check=True)
    import base64
    leaf=re.search(rb'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----',signed.stdout,re.S)
    need(leaf and base64.b64decode(leaf[1])==cert,'verify_certificate')
    target=copy.with_suffix('.zip')
    child=pexpect.spawn('zip',['-qe',target.name,copy.name],cwd=str(stage),echo=False,timeout=90,env=dict(os.environ,LC_ALL='C'))
    password=password or '123456'
    try:
        for prompt in (b'Enter password:',b'Verify password:'):
            child.expect_exact(prompt)
            child.sendline(password.encode())
        child.expect(pexpect.EOF)
    finally:
        child.close()
    need(child.exitstatus==0,'zip_failed')
    with zipfile.ZipFile(target) as archive:
        need(archive.namelist()==[copy.name] and archive.getinfo(copy.name).flag_bits & 1,'verify_zip')
        with archive.open(copy.name,pwd=password.encode()) as stream:
            h=hashlib.sha256()
            for block in iter(lambda:stream.read(1048576),b''):h.update(block)
            need(h.hexdigest()==digest(copy),'verify_zip')
    return target
