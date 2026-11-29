import secrets
from fastapi.testclient import TestClient
from app.main import app,SessionLocal,Billing
from app.admin import Audience
from sqlalchemy import delete
from app import integrations

def test_founder_access_and_tracking(monkeypatch):
    monkeypatch.delenv('FOUNDER_ADMIN_PASSWORD',raising=False)
    a=TestClient(app);assert a.get('/admin').status_code==404
    secret=secrets.token_urlsafe(36);monkeypatch.setenv('FOUNDER_ADMIN_PASSWORD',secret)
    assert a.get('/api/admin/overview').status_code==401
    assert a.get('/admin',auth=('admin','wrong')).status_code==401
    auth=('admin',secret);r=a.get('/admin',auth=auth);assert r.status_code==200 and r.headers['cache-control']=='no-store'
    with SessionLocal() as s:s.execute(delete(Audience));s.commit()
    headers={'user-agent':'Mozilla/5.0'}
    assert a.get('/?utm_source=linkedin',headers=headers).status_code==200
    a.get('/',headers={**headers,'referer':'https://www.google.fr/search?q=private'})
    a.get('/',headers={**headers,'sec-gpc':'1'})
    a.get('/',headers={'user-agent':'Googlebot'})
    b=TestClient(app);email=secrets.token_hex(8)+'@example.com';assert b.post('/api/register',json={'organization':'Admin test','email':email,'password':'a-long-test-password'}).status_code==200
    b.get('/',headers=headers);assert b.get('/api/admin/overview').status_code==401
    d=a.get('/api/admin/overview?days=7',auth=auth).json();assert d['views']==2 and d['sources']['LinkedIn']==1 and d['sources']['Google']==1
    assert d['real_revenue_eur']==0 and any(x['email']==email for x in d['accounts'])
    assert a.get('/api/admin/audience.csv',auth=auth).status_code==200
    assert a.get('/api/admin/audience.csv').status_code==401
    assert a.get('/api/admin/stripe-test').status_code==401
    assert a.get('/brand/logo.png').status_code==200
    assert a.get('/robots.txt').status_code==200
    assert a.get('/api/admin/overview?days=999',auth=auth).status_code==422

def test_stripe_test_scoped(monkeypatch):
    from datetime import datetime,timezone
    from app.main import Organization
    secret=secrets.token_urlsafe(36);monkeypatch.setenv('FOUNDER_ADMIN_PASSWORD',secret)
    monkeypatch.setattr(integrations,'billing_ready',lambda:True)
    with SessionLocal() as s:
        o=Organization(name='Stripe test org');s.add(o);s.flush();s.add(Billing(org_id=o.id,customer_id='cus_founder_test',state='none'));s.commit()
    stamp=int(datetime.now(timezone.utc).timestamp());base={'livemode':False,'currency':'eur','status_transitions':{'paid_at':stamp},'amount_paid':3900}
    monkeypatch.setattr(integrations,'stripe_request',lambda path:{'data':[{**base,'customer':'cus_founder_test'},{**base,'customer':'cus_unrelated'},{**base,'customer':'cus_founder_test','livemode':True}],'has_more':False})
    a=TestClient(app);r=a.get('/api/admin/stripe-test',auth=('admin',secret));assert r.json()=={'amount_eur':39.0,'invoices':1,'complete':True}
