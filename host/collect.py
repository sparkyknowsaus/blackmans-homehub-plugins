#!/usr/bin/python3
"""Host-only collector; never emits environment, container names, logs or paths."""
import json, os, shutil, subprocess, tempfile, time
from pathlib import Path
from datetime import datetime, timezone
OUT=Path('/var/lib/homehub-health')
BACKUPS=('familienhub-backup.service','ntfy-backup.service')

def cmd(args, timeout=10):
    try:
        p=subprocess.run(args,check=True,capture_output=True,text=True,timeout=timeout,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'})
        return p.stdout
    except (OSError,subprocess.SubprocessError): return None

def cpu_sample():
    v=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]));return sum(v),v[3]+v[4]
def cpu():
    a,b=cpu_sample();time.sleep(1);c,d=cpu_sample();return round(100*(1-(d-b)/(c-a)),1) if c>a else None

def memory():
    m={l.split(':')[0]:int(l.split()[1]) for l in Path('/proc/meminfo').read_text().splitlines() if len(l.split())>=2 and l.split()[1].isdigit()}
    return round(100*(1-m['MemAvailable']/m['MemTotal']),1)
def storage():
    s=shutil.disk_usage('/mnt/storage');return {'percent':round(s.used/s.total*100,1),'free_gib':round(s.free/2**30,1)}

def backup(unit):
    raw=cmd(['systemctl','show',unit,'--no-pager','-p','LoadState','-p','ActiveState','-p','Result','-p','ExecMainStatus','-p','ExecMainExitTimestamp'])
    if raw is None:return {'status':'unknown','finished':None}
    p=dict(l.split('=',1) for l in raw.splitlines() if '=' in l)
    finished=None
    if p.get('ExecMainExitTimestamp'):
        x=cmd(['date','-d',p['ExecMainExitTimestamp'],'+%s'])
        try: finished=int(x)
        except (TypeError,ValueError):pass
    status='unknown'
    if p.get('LoadState')=='loaded':
        if p.get('ActiveState') in ('activating','active','deactivating'):status='running'
        elif p.get('Result') not in ('success',None,''):status='failed'
        elif finished and p.get('ExecMainStatus')=='0':status='success'
    return {'status':status,'finished':finished}

def docker():
    raw=cmd(['docker','ps','-a','--no-trunc','--format','{{.ID}}'])
    if raw is None:return None
    ids=raw.split();counts=dict(running=0,unhealthy=0,starting=0,stopped=0,without_healthcheck=0)
    if len(ids)>500:return None
    if not ids:return counts
    raw=cmd(['docker','inspect','--format','{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}',*ids],15)
    if raw is None or len(raw.splitlines())!=len(ids):return None
    for line in raw.splitlines():
        status,health=line.split()
        if status!='running':counts['stopped']+=1;continue
        counts['running']+=1
        if health=='unhealthy':counts['unhealthy']+=1
        elif health=='starting':counts['starting']+=1
        elif health=='none':counts['without_healthcheck']+=1
        elif health!='healthy':return None
    return counts

def updates():
    # Cached metadata only. No package lists downloaded, no packages installed.
    raw=cmd(['apt','list','--upgradable'],30)
    files=list(Path('/var/lib/apt/lists').glob('*Packages*'))
    stamp=max((p.stat().st_mtime for p in files if p.is_file()),default=None)
    # Packages file mtime can be upstream publication time; explicitly label as such.
    if raw is None or not files:return {'count':None,'metadata_epoch':stamp,'checked':time.time()}
    lines=[l for l in raw.splitlines() if '[upgradable from:' in l]
    return {'count':len(lines),'metadata_epoch':stamp,'checked':time.time()}

def safe(fn):
    try:return fn()
    except (OSError,ValueError,KeyError,ZeroDivisionError):return None

def main():
    # Directory pre-created by root. Never write through a user-controlled path.
    if not OUT.is_dir() or OUT.is_symlink() or OUT.stat().st_uid!=0 or OUT.stat().st_mode&0o022:raise SystemExit('Unsafe health output directory')
    old={}
    try:old=json.loads((OUT/'health.json').read_text())
    except (OSError,ValueError):pass
    u=old.get('updates')
    if not isinstance(u,dict) or not isinstance(u.get('checked'),(int,float)) or not 0<=time.time()-u['checked']<86400:u=safe(updates)
    data={'schema':1,'generated':time.time(),'cpu':safe(cpu),'ram':safe(memory),'storage':safe(storage),'backups':{x:safe(lambda:backup(x)) for x in BACKUPS},'docker':safe(docker),'updates':u,'reboot_required':Path('/run/reboot-required').exists(),'uptime_seconds':safe(lambda:int(float(Path('/proc/uptime').read_text().split()[0])))}
    fd,path=tempfile.mkstemp(dir=OUT,prefix='.health-')
    try:
        with os.fdopen(fd,'w') as f:json.dump(data,f,allow_nan=False);f.flush();os.fsync(f.fileno());os.fchmod(f.fileno(),0o644)
        os.replace(path,OUT/'health.json')
    finally:
        if os.path.exists(path):os.unlink(path)
if __name__=='__main__':main()
