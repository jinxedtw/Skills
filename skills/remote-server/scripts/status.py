"""Per-command counters. Persist only numbers and fixed enumerations."""
import json,os,tempfile,time
from errors import HINTS

STATES={'RUNNING':'connecting git_log starting browser await_browser stream_verified progress started',
        'NEED_INPUT':'need_parameters review_inputs review_docs choose_directory existing_job review_config review_sign',
        'NEED_CONFIRM':'confirm_upload confirm_download confirm_sign',
        'FAILED':'attention failed branch_conflict tracked_changes'}
BY_STAGE={s:k for k,v in STATES.items() for s in v.split()}
metrics={}


def begin(args):
    metrics.clear()
    metrics.update(brief=getattr(args,'brief',False),kind=args.kind,started=time.monotonic(),ssh=0,reused=0,requests=0,cache='na',retries=0,resumed=bool(args.resume),errors=0,bytes=0)


def count(key):metrics[key]=metrics.get(key,0)+1


def event(**fields):
    stage=fields.get('stage')
    state=BY_STAGE.get(stage,'SUCCESS')
    if stage=='plan':state='SUCCESS'
    if state=='FAILED':count('errors')
    metrics['state']=state
    # Keep sync, confirmation, review and failure events intact. The job ID
    # remains available through existing_job if the session disconnects.
    if metrics.get('brief') and stage in ('starting','progress'):
        return
    reason=fields.get('reason')
    if reason in HINTS:fields['hint']=HINTS[reason]
    line=json.dumps(dict(state=state,**fields),ensure_ascii=False,separators=(',',':'))
    metrics['bytes']=metrics.get('bytes',0)+len(line.encode())+1
    print(line,flush=True)


def path(a):
    return a.file.parent/('stats-'+a.file.name)/(a.kind+'-'+(a.name or '_').casefold()+('.project' if a.name else '.all')+'.json')


def finish(a):
    if a.plan or getattr(a,"preflight",False) or getattr(a,'status',False) or a.stats:return
    dest=path(a)
    dest.parent.mkdir(mode=0o700,exist_ok=True)
    if dest.parent.is_symlink():return
    data=dict(metrics);data['seconds']=round(time.monotonic()-data.pop('started'),3)
    data['at']=int(time.time())
    with tempfile.NamedTemporaryFile(dir=dest.parent,mode='w',delete=False) as tmp:json.dump(data,tmp)
    os.replace(tmp.name,dest)
