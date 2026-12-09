"""Founder dashboard. Separate credentials; anonymous aggregate audience and prospect classification."""
import os, secrets, csv, io, logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Request, Response, Query
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse
from sqlalchemy import select, func, delete, String, Integer, Date
from pydantic import BaseModel
from typing import Literal
from sqlalchemy.orm import Mapped, mapped_column
from .main import app, Base, engine, db, SessionLocal, rate_limit, today_fr, User, Organization, Audit, csrf_guard
from pathlib import Path
from . import integrations
from .launch_config import deployment_mode
from .main import Billing, BillingPlan, StripeReceipt

class Audience(Base):
    __tablename__='founder_audience_daily'
    day: Mapped[object]=mapped_column(Date,primary_key=True)
    source: Mapped[str]=mapped_column(String(24),primary_key=True)
    views: Mapped[int]=mapped_column(Integer,default=0)

class FounderLead(Base):
    __tablename__='founder_lead_classification'
    org_id: Mapped[int]=mapped_column(Integer,primary_key=True)
    status: Mapped[str]=mapped_column(String(12),default='pending')

SOURCES=('Google','LinkedIn','Instagram','UNIKT','HEXABIM','G2/Capterra','Product Hunt','Facebook','Autres référents','Direct / inconnu')

def source_for(request):
    utm=request.query_params.get('utm_source','').lower().strip()
    try: host=(urlsplit(request.headers.get('referer','')).hostname or '').lower()
    except ValueError: host=''
    aliases={'Google':('google','google.fr','google.com'),'LinkedIn':('linkedin','linkedin.com','lnkd.in'),'Instagram':('instagram','instagram.com'),'UNIKT':('unikt','unikt.fr'),'HEXABIM':('hexabim','hexabim.com'),'G2/Capterra':('g2','g2.com','capterra','capterra.com','capterra.fr'),'Product Hunt':('producthunt','producthunt.com'),'Facebook':('facebook','facebook.com','fb.com')}
    for label,domains in aliases.items():
        if utm in domains:return label
        if any('.' in x and (host==x or host.endswith('.'+x)) for x in domains):return label
    if host:
        try: own=urlsplit(str(request.base_url)).hostname
        except ValueError: own=''
        if host!=own:return 'Autres référents'
    return 'Direct / inconnu'

def record_view(request):
    if os.getenv('AUDIENCE_ENABLED','1')!='1' or request.cookies.get('opera_session') or request.headers.get('sec-gpc')=='1' or request.headers.get('dnt')=='1':return
    ua=request.headers.get('user-agent','').lower()
    if not ua or any(s in ua for s in ('bot','crawler','spider','curl','monitor','uptime','headless','preview')):return
    if 'prefetch' in (request.headers.get('purpose','')+request.headers.get('sec-purpose','')).lower():return
    try:
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sq_insert
        insert=pg_insert if engine.dialect.name=='postgresql' else sq_insert
        day=today_fr(); stmt=insert(Audience).values(day=day,source=source_for(request),views=1)
        with SessionLocal() as s:
            s.execute(stmt.on_conflict_do_update(index_elements=['day','source'],set_={'views':Audience.views+1}));s.execute(delete(Audience).where(Audience.day<day-timedelta(days=365)));s.commit()
    except Exception:
        logging.getLogger(__name__).warning('Audience aggregate write failed')

basic=HTTPBasic(auto_error=False)
def founder(request:Request,credentials:HTTPBasicCredentials=Depends(basic)):
    secret=os.getenv('FOUNDER_ADMIN_PASSWORD','')
    if len(secret)<32:raise HTTPException(404,'Espace non configuré')
    if credentials is None:raise HTTPException(401,'Authentification administrateur requise',headers={'WWW-Authenticate':'Basic realm="OPERA Founder", charset="UTF-8"'})
    valid_user=secrets.compare_digest(credentials.username.encode(),b'admin')
    valid_password=secrets.compare_digest(credentials.password.encode(),secret.encode())
    if not (valid_user and valid_password):
        rate_limit(request,'founder-failed',10)
        raise HTTPException(401,'Identifiants incorrects',headers={'WWW-Authenticate':'Basic realm="OPERA Founder", charset="UTF-8"'})

@app.get('/admin',dependencies=[Depends(founder)])
def admin_page():
    return FileResponse(Path(__file__).parent/'static'/'admin.html',headers={'X-Robots-Tag':'noindex, nofollow'})

@app.get('/api/admin/overview',dependencies=[Depends(founder)])
def overview(days:int=Query(30,ge=1,le=365),s=Depends(db)):
    start=today_fr()-timedelta(days=days-1)
    start_utc=datetime.combine(start,datetime.min.time(),tzinfo=__import__('zoneinfo').ZoneInfo('Europe/Paris')).astimezone(timezone.utc).replace(tzinfo=None)
    rows=s.execute(select(Audience.day,Audience.source,Audience.views).where(Audience.day>=start).order_by(Audience.day)).all()
    by_source={k:0 for k in SOURCES}; daily={str(start+timedelta(days=i)):0 for i in range(days)}
    for day,source,views in rows:
        by_source[source]=by_source.get(source,0)+views;daily[str(day)]=daily.get(str(day),0)+views
    registrations=s.execute(select(Audit.org_id,func.min(Audit.created_at)).where(Audit.action=='Création du compte').group_by(Audit.org_id)).all()
    created={org:dt for org,dt in registrations}
    classifications={x.org_id:x.status for x in s.scalars(select(FounderLead))}
    users=s.execute(select(User,Organization.name).join(Organization,Organization.id==User.org_id).order_by(User.id.desc())).all()
    seen=set(); prospects=[]; pending=[]; ignored=[]; new=0
    for user,name in users:
        org=user.org_id
        if org in seen:continue
        seen.add(org)
        if reserved_email(user.email):continue
        status=classifications.get(org,'pending')
        item={'id':org,'name':name,'email':user.email,'created':created[org].isoformat() if org in created else None}
        if status=='prospect':
            prospects.append(item)
            if org in created and created[org].replace(tzinfo=None)>=start_utc:new+=1
        elif status=='ignore':ignored.append(item)
        else:pending.append(item)
    mode = deployment_mode()
    payments_enabled = mode == 'commercial' and integrations.live_billing() and integrations.billing_ready()
    revenue = paying = 0
    receipt_count = 0
    if mode == 'commercial':
        revenue, receipt_count = s.execute(select(
            func.coalesce(func.sum(StripeReceipt.captured_cents - StripeReceipt.refunded_cents), 0),
            func.count(StripeReceipt.charge_id)).where(StripeReceipt.created_at >= start_utc)).one()
        paid_orgs = select(StripeReceipt.org_id).where(StripeReceipt.captured_cents > StripeReceipt.refunded_cents)
        paying = s.scalar(select(func.count(Billing.org_id)).join(BillingPlan, BillingPlan.org_id == Billing.org_id)
            .where(Billing.state == 'active', BillingPlan.plan.in_(integrations.PLANS), Billing.org_id.in_(paid_orgs))) or 0
    return {'days':days,'views':sum(by_source.values()),'sources':by_source,'daily':daily,'tracking_since':s.scalar(select(func.min(Audience.day))),
            'prospect_count':len(prospects),'new_prospects':new,'prospects':prospects[:500],'pending':pending[:500],'pending_count':len(pending),'ignored':ignored[:500],'ignored_count':len(ignored),
            'paying_customers':paying,'real_revenue_eur':revenue/100,'real_receipt_count':receipt_count,'real_payments_enabled':payments_enabled,'mode':mode,'audience_enabled':os.getenv('AUDIENCE_ENABLED','1')=='1'}

def reserved_email(email):
    domain=email.rsplit('@',1)[-1].lower().rstrip('.')
    return domain in ('example.com','example.net','example.org','localhost') or domain.endswith(('.example','.invalid','.test','.localhost','.example.com','.example.net','.example.org'))

class LeadUpdate(BaseModel):
    status: Literal['prospect','ignore','pending']

@app.post('/api/admin/accounts/{org_id}/classification',dependencies=[Depends(founder),Depends(csrf_guard)])
def classify_account(org_id:int,payload:LeadUpdate,request:Request,s=Depends(db)):
    if request.headers.get('x-opera-admin')!='1':raise HTTPException(403,'Requête refusée')
    user=s.scalar(select(User).where(User.org_id==org_id).order_by(User.id))
    if not user or reserved_email(user.email):raise HTTPException(404,'Compte non disponible')
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sq_insert
    insert=pg_insert if engine.dialect.name=='postgresql' else sq_insert
    stmt=insert(FounderLead).values(org_id=org_id,status=payload.status)
    s.execute(stmt.on_conflict_do_update(index_elements=['org_id'],set_={'status':payload.status}));s.commit()
    return {'ok':True}

@app.get('/api/admin/audience.csv',dependencies=[Depends(founder)])
def export_audience(days:int=Query(30,ge=1,le=365),s=Depends(db)):
    buf=io.StringIO();w=csv.writer(buf);w.writerow(['date','source','pages_vues'])
    for row in s.execute(select(Audience.day,Audience.source,Audience.views).where(Audience.day>=today_fr()-timedelta(days=days-1)).order_by(Audience.day,Audience.source)):w.writerow(row)
    return Response(buf.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="opera-audience.csv"'})

@app.get('/brand/logo.png',include_in_schema=False)
def logo():return FileResponse(Path(__file__).parent/'static'/'logo.png',media_type='image/png')
@app.get('/brand/icon.png',include_in_schema=False)
def icon():return FileResponse(Path(__file__).parent/'static'/'icon.png',media_type='image/png')
@app.get('/robots.txt',include_in_schema=False)
def robots():return Response('User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /depot\n',media_type='text/plain')
