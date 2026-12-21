import re
from registry import require

def pack_task(build,plan,sync):
    require(plan.get('package_environment')=='production' and plan.get('build_type')=='release','pack_release_only')
    module=plan['module'].strip(':')
    require(plan['artifact_type'] in ('apk','aab'),'review_task_mapping')
    channels=[value for value in (build.get('channel'),build.get('apk_flavor'),sync.get('configured_flavor'),plan.get('channel')) if value]
    require(all(isinstance(c,str) and re.fullmatch('[a-z][a-zA-Z0-9]*',c) for c in channels),'pack_channel_unresolved')
    require(len(set(channels))<=1,'pack_channel_conflict')
    if channels:
        require(sync.get('standard_module')!=module,'pack_channel_conflict')
        require(not any(x.get('channel_resolved') and not x.get('channel') for x in (build,plan)),'pack_channel_conflict')
        plan.update(channel=channels[0],channel_resolved=True)
    else:
        require(not sync.get('has_flavors') and (sync.get('standard_module')==module or build.get('channel_resolved') or plan.get('channel_resolved')),'pack_channel_unresolved')
        plan.update(channel=None,channel_resolved=True)
    flavor=plan.get('channel') or ''
    prefix='assemble' if plan['artifact_type']=='apk' else 'bundle'
    return ':'+module+':'+prefix+flavor[:1].upper()+flavor[1:]+'Release'


def spec_for(project,plan,kind,sync):
    b=project['build']
    variant=plan['build_type']
    task=b.get('environment_commands',{}).get(plan['package_environment']) if kind=='check' else b.get('command')
    module=plan['module'].strip(':')
    need_type=plan['artifact_type']
    if kind=='pack':
        expected=pack_task(b,plan,sync)
        flavor=plan.get('channel') or ''
    else:
        require(plan.get('channel')==b.get('channel'),'review_task_parameters')
        flavor=b.get('apk_flavor','')
        require(not flavor or re.fullmatch('[a-z][a-zA-Z0-9]*',flavor),'review_task_mapping')
        expected=':'+module+':assemble'+flavor[:1].upper()+flavor[1:]+variant.title()
    if not task and ((kind=='pack' and flavor) or (not plan.get('channel') and sync.get('standard_module')==module)):
        task=['sh','gradlew',expected]
    require(task,'review_task_parameters')
    require(task[:3]==['sh','gradlew',expected] and re.fullmatch(r'[A-Za-z0-9_:-]+',module),'review_task_mapping')
    require(all(re.fullmatch(r'--(console=plain|no-daemon|daemon|max-workers=[1-9][0-9]*|build-cache|no-build-cache|parallel|no-parallel)',flag) for flag in task[3:]),'review_task_flags')
    if b.get('gradle_build_cache') is True and '--no-build-cache' not in task and '--build-cache' not in task:
        task=[*task,'--build-cache']
    if kind=='pack':
        require(b['upload']['owner'] in ('project','skill') and b['upload']['execution_user']=='root','verify_upload_owner')
        require(need_type=='apk' or b.get('delivery_type')=='zip','review_packaging')
    if kind=='pack' and need_type=='aab' and b.get('aab_heap_gb') is not None:
        heap=b['aab_heap_gb']
        require(type(heap) is int and 1<=heap<=8,'review_task_flags')
        task=[*task,'-Dorg.gradle.jvmargs=-Xmx%dg -Dfile.encoding=UTF-8'%heap]
        if not any(flag.startswith('--max-workers=') for flag in task):
            task.append('--max-workers=2')
        if not any(flag in task for flag in ('--daemon','--no-daemon')):
            task.append('--no-daemon')
    output=module.replace(':','/')+'/build/outputs/'+('apk' if need_type=='apk' else 'bundle')+'/'+variant
    if flavor:
        base=module.replace(':','/')+'/build/outputs/'
        output=base+('apk/'+flavor+'/'+variant if need_type=='apk' else 'bundle/'+flavor+variant.title())
    typ='apk' if need_type=='apk' else 'zip'
    options={}
    if kind=='pack' and need_type=='aab' and b['upload']['owner']=='skill':
        require(b.get('packaging') in ('env_bundle','mongo_bundle') and flavor and sync.get('configured_flavor')==flavor and not sync.get('signals',{}).get('upload'),'review_packaging')
        if sync.get('pack_source'):
            require(b['packaging']==sync['pack_source']+'_bundle','pack_channel_conflict')
        typ='aab'
        options['package_env_bundle']=True
        if b['packaging']=='mongo_bundle':
            profile=b.get('verified_profile',{})
            require(profile.get('package') and profile.get('certificate'),'review_package_certificate')
            options.update(mongo_bundle=True,expected_package=profile['package'],expected_certificate=profile['certificate'])
    return dict(**options,command=task,output=output,type=typ,commit=sync['commit'],fingerprint=sync['fingerprint'],
                config=project['config_sync']['remote_root'],config_sha256=sync['config_sha256'])
