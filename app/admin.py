"""Read-only founder dashboard. Separate credentials; anonymous aggregate audience."""
import os, secrets, csv, io, logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Request, Response, Query
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse
from sqlalchemy import select, func, delete, String, Integer, Date
from sqlalchemy.orm import Mapped, mapped_column
from .main import app, Base, engine, db, SessionLocal, rate_limit, today_fr, User, Organization, Audit, Billing, BillingPlan, BillingDetails, Trial, Company, Document, Attachment, AutoReminder, access_info
from . import integrations
from pathlib import Path

class Audience(Base):
    __tablename__='founder_audience_daily'
    day: Mapped[object]=mapped_column(Date,primary_key=True)
    source: Mapped[str]=mapped_column(String(24),primary_key=True)
    views: Mapped[int]=mapped_column(Integer,default=0)

Base.metadata.create_all(engine)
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
    created={org:dt for org,dt in registrations};new=sum(dt.replace(tzinfo=None)>=start_utc for dt in created.values())
    billing={b.org_id:b for b in s.scalars(select(Billing))};plans={p.org_id:p.plan for p in s.scalars(select(BillingPlan))};details={d.org_id:d for d in s.scalars(select(BillingDetails))}
    trials={t.org_id:t.ends_at for t in s.scalars(select(Trial))}; users=s.execute(select(User,Organization.name).join(Organization,Organization.id==User.org_id).order_by(User.id.desc())).all()
    seen=set();counts={'active':0,'trial':0,'expired':0,'other':0,'cancel_pending':0,'stripe_trial':0}; breakdown={k:0 for k in integrations.PLANS};mrr=0;accounts=[]
    for user,name in users:
        org=user.org_id
        if org in seen:continue
        seen.add(org);b=billing.get(org);plan=plans.get(org,'');d=details.get(org);state=b.state if b else 'none'
        tier,until=access_info(user,s)
        if state=='active' and tier in ('essential','professional','business') and plan in integrations.PLANS:
            counts['active']+=1;breakdown[plan]+=1;_,amount,interval=integrations.PLANS[plan];mrr+=amount/(12 if interval=='year' else 1)
        elif state=='trialing':counts['stripe_trial']+=1
        elif state in ('past_due','unpaid','incomplete','unrecognized','paused'):counts['other']+=1
        elif tier=='trial':counts['trial']+=1
        else:counts['expired']+=1
        if d and d.cancel_pending and state in ('active','trialing'):counts['cancel_pending']+=1
        accounts.append({'id':org,'name':name,'email':user.email,'state':state,'tier':tier,'plan':plan,'trial_until':until,'cancel_pending':bool(d and d.cancel_pending),'created':created[org].isoformat() if org in created else None})
    count=lambda model:s.scalar(select(func.count()).select_from(model))
    return {'days':days,'views':sum(by_source.values()),'sources':by_source,'daily':daily,'tracking_since':s.scalar(select(func.min(Audience.day))), 'new_accounts':new,'organizations':len(seen),'users':len(users),'counts':counts,'plans':breakdown,'mrr_test_eur':round(mrr/100,2),'real_revenue_eur':0,'accounts':accounts[:500],'accounts_truncated':len(accounts)>500,'usage':{'companies':count(Company),'documents':count(Document),'pdfs':count(Attachment),'auto_reminders':count(AutoReminder)},'services':{'database':True,'stripe_test_configured':integrations.billing_ready(),'brevo_configured':integrations.brevo_ready(),'ai_configured':bool(integrations.ai_config()),'audience_enabled':os.getenv('AUDIENCE_ENABLED','1')=='1'},'mode':'demo','billing_source':'local Stripe webhook snapshot; sandbox only'}

@app.get('/api/admin/audience.csv',dependencies=[Depends(founder)])
def export_audience(days:int=Query(30,ge=1,le=365),s=Depends(db)):
    buf=io.StringIO();w=csv.writer(buf);w.writerow(['date','source','pages_vues'])
    for row in s.execute(select(Audience.day,Audience.source,Audience.views).where(Audience.day>=today_fr()-timedelta(days=days-1)).order_by(Audience.day,Audience.source)):w.writerow(row)
    return Response(buf.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="opera-audience.csv"'})

@app.get('/api/admin/stripe-test',dependencies=[Depends(founder)])
def stripe_test(days:int=Query(30,ge=1,le=365),s=Depends(db)):
    if not integrations.billing_ready():raise HTTPException(503,'Stripe test non configuré')
    customers=set(s.scalars(select(Billing.customer_id)))
    if not customers:return {'amount_eur':0,'invoices':0,'complete':True}
    from zoneinfo import ZoneInfo
    start=datetime.combine(today_fr()-timedelta(days=days-1),datetime.min.time(),tzinfo=ZoneInfo('Europe/Paris')).timestamp()
    amount=0;count=0;cursor='';complete=False
    try:
        for _ in range(5):
            page=integrations.stripe_request('invoices?status=paid&limit=100'+('&starting_after='+cursor if cursor else ''))
            entries=page['data']
            for i in entries:
                paid=i.get('status_transitions',{}).get('paid_at') or 0
                if i.get('livemode') is False and i.get('customer') in customers and i.get('currency')=='eur' and paid>=start:
                    amount+=int(i.get('amount_paid',0));count+=1
            if not page.get('has_more') or not entries:complete=True;break
            from urllib.parse import quote
            cursor=quote(entries[-1]['id'],safe='')
    except Exception:raise HTTPException(502,'Lecture Stripe test indisponible')
    return {'amount_eur':round(amount/100,2),'invoices':count,'complete':complete}

@app.get('/brand/logo.png',include_in_schema=False)
def logo():return FileResponse(Path(__file__).parent/'static'/'logo.png',media_type='image/png')
@app.get('/brand/icon.png',include_in_schema=False)
def icon():return FileResponse(Path(__file__).parent/'static'/'icon.png',media_type='image/png')
@app.get('/robots.txt',include_in_schema=False)
def robots():return Response('User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /depot\n',media_type='text/plain')
