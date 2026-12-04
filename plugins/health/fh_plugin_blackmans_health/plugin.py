"""Administrator-only, bounded read-only host snapshot."""
import json, math, time
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from app.plugins import Plugin
from app.core.security import get_current_user
ID='blackmans_health'
PATH=Path('/app/homehub-health/health.json')
router=APIRouter(prefix='/api/plugins/'+ID)
def admin(user):
    return getattr(user,'is_admin',False) is True or getattr(user,'role',None)=='admin'
def number(x,low=0,high=1e12):
    return x if type(x) in (int,float) and math.isfinite(x) and low<=x<=high else None
def read():
    try:
        with PATH.open('rb') as f: raw=f.read(32769)
        if len(raw)>32768:raise ValueError('size')
        d=json.loads(raw); age=time.time()-d['generated']
        if d['schema']!=1 or not -30<=age<=300: return {'status':'stale'}
        s=d.get('storage') or {}; docker=d.get('docker'); updates=d.get('updates') or {}; backups=d.get('backups') or {}
        clean={'status':'available','age_seconds':max(0,int(age)),'cpu':number(d.get('cpu'),0,100),'ram':number(d.get('ram'),0,100),'storage':{'percent':number(s.get('percent'),0,100),'free_gib':number(s.get('free_gib'))},'uptime_seconds':number(d.get('uptime_seconds')),'reboot_required':d.get('reboot_required') if type(d.get('reboot_required')) is bool else None,'docker':None,'updates':{'count':number(updates.get('count'),0,100000),'metadata_epoch':number(updates.get('metadata_epoch')),'checked':number(updates.get('checked'))},'backups':{}}
        if isinstance(docker,dict):clean['docker']={k:number(docker.get(k),0,500) for k in ('running','unhealthy','starting','stopped','without_healthcheck')}
        for unit in ('familienhub-backup.service','ntfy-backup.service'):
            b=backups.get(unit) or {}; status=b.get('status');clean['backups'][unit]={'status':status if status in ('success','failed','running','unknown') else 'unknown','finished':number(b.get('finished'))}
        return clean
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):return {'status':'unavailable'}
@router.get('/config')
async def config(user=Depends(get_current_user)):
    if not admin(user):raise HTTPException(403,'Administrator access required')
    return read()
def pct(n):return 'Unavailable' if n is None else f'{n:g}%'
def backup_text(b):
    if b['status']!='success':return b['status'].capitalize()
    t=b['finished'];return 'Success (overdue)' if t is None or time.time()-t>26*3600 else 'Success'
class HomePlugin(Plugin):
    def __init__(self):super().__init__(id=ID,name='Private Server Health',version='0.1.0')
    def routers(self):return [router]
    async def today_cards(self,user,db):
        if not admin(user):return []
        d=read(); lines=['Health data unavailable or stale.']
        if d['status']=='available':
            b=d['backups']['familienhub-backup.service']; docker=d['docker']; u=d['updates']['count']; reboot=d['reboot_required']
            dl='Unavailable' if not docker or any(v is None for v in docker.values()) else f"{docker['running']:g} running · {docker['unhealthy']:g} unhealthy · {docker['stopped']:g} stopped"
            lines=[f"CPU {pct(d['cpu'])} · RAM {pct(d['ram'])}",f"Storage {pct(d['storage']['percent'])}",f"Last HomeHub backup: {backup_text(b)}",f"Docker: {dl}",f"Ubuntu updates (cached): {u:g}" if u is not None else 'Ubuntu updates: unavailable', 'Reboot required: '+('Yes' if reboot is True else 'No' if reboot is False else 'Unknown')]
        return [dict(id='health',title='Home server',icon='build',lines=lines)]
