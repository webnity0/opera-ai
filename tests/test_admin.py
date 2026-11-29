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
    assert d['real_revenue_eur']==0 and d['paying_customers']==0 and not any(x['email']==email for x in d['pending'])
    assert a.get('/api/admin/audience.csv',auth=auth).status_code==200
    assert a.get('/api/admin/audience.csv').status_code==401
    assert a.get('/api/admin/stripe-test').status_code==404
    assert a.get('/brand/logo.png').status_code==200
    assert a.get('/robots.txt').status_code==200
    assert a.get('/api/admin/overview?days=999',auth=auth).status_code==422

def test_only_confirmed_prospects_and_no_sandbox_revenue(monkeypatch):
    from app.main import Organization, User, Audit
    from datetime import datetime, timezone
    secret=secrets.token_urlsafe(36);monkeypatch.setenv('FOUNDER_ADMIN_PASSWORD',secret)
    with SessionLocal() as s:
        o=Organization(name='Possible prospect');s.add(o);s.flush();oid=o.id
        u=User(org_id=oid,email=secrets.token_hex(8)+'@business.fr',password_hash='unused');s.add(u);s.flush()
        s.add(Audit(org_id=oid,user_id=u.id,action='Création du compte'));s.add(Billing(org_id=oid,customer_id='cus_test',state='active'));s.commit()
    a=TestClient(app);auth=('admin',secret);url=f'/api/admin/accounts/{oid}/classification';headers={'X-Opera-Admin':'1'}
    d=a.get('/api/admin/overview',auth=auth).json();assert any(x['id']==oid for x in d['pending']);assert not any(x['id']==oid for x in d['prospects']);assert d['paying_customers']==0 and d['real_revenue_eur']==0 and 'mrr_test_eur' not in d
    assert a.post(url,json={'status':'prospect'},headers=headers).status_code==401
    assert a.post(url,json={'status':'prospect'},auth=auth).status_code==403
    assert a.post(url,json={'status':'prospect'},auth=auth,headers={**headers,'Origin':'https://evil.example'}).status_code==403
    assert a.post(url,json={'status':'prospect'},auth=auth,headers=headers).status_code==200
    d=a.get('/api/admin/overview',auth=auth).json();assert any(x['id']==oid for x in d['prospects']);assert d['paying_customers']==0
    assert a.post(url,json={'status':'ignore'},auth=auth,headers=headers).status_code==200
    d=a.get('/api/admin/overview',auth=auth).json();assert any(x['id']==oid for x in d['ignored']);assert not any(x['id']==oid for x in d['prospects'])
    assert a.post(url,json={'status':'pending'},auth=auth,headers=headers).status_code==200
