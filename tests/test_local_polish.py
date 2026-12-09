from app.pdf_tools import analyze_text
from app.release import deposit_page

def test_explicit_reference():
    assert analyze_text("Assurance décennale\nRéférence : TEST-2026-001\nExpiration : 31/12/2026")['reference'] == 'TEST-2026-001'
    assert analyze_text("Référence : TEST-2026-001\nRéférence : TEST-2026-002")['reference'] == ''

def test_deposit_copy_by_mode(monkeypatch):
    monkeypatch.setenv('OPERA_MODE','demo')
    assert 'phase de test' in deposit_page().body.decode()
    monkeypatch.setenv('OPERA_MODE','commercial')
    assert 'phase de test' not in deposit_page().body.decode()


def test_workspace_archive_and_deposit_suggestions():
    from io import BytesIO
    import json
    import zipfile
    from fastapi.testclient import TestClient
    from app.main import app
    from test_v2 import register
    from reportlab.pdfgen.canvas import Canvas

    owner, other, anon = TestClient(app), TestClient(app), TestClient(app)
    register(owner); register(other)
    company = owner.post('/api/companies', json={'name':'Archive privé'}).json()['id']
    output = BytesIO(); c = Canvas(output)
    c.drawString(40, 750, 'Assurance decennale')
    c.drawString(40, 730, 'Reference : TEST-2026-001')
    c.drawString(40, 710, 'Expiration : 31/12/2030')
    c.save(); pdf = output.getvalue()
    doc = owner.post('/api/documents/upload', data={'company_id':company, 'kind':'Assurance', 'expiry':'2030-12-31'}, files={'file':('archive.pdf', pdf)}).json()['id']
    token = owner.post(f'/api/documents/{doc}/deposit-link').json()['path'].split('#')[1]
    assert anon.post('/api/public/deposit', data={'token':token}, files={'file':('received.pdf',pdf)}).status_code == 200
    dep = owner.get('/api/deposits').json()[0]['id']
    assert other.post(f'/api/deposits/{dep}/suggestions').status_code == 404
    suggested = owner.post(f'/api/deposits/{dep}/suggestions').json()
    assert suggested['expiry'] == '2030-12-31' and suggested['reference'] == 'TEST-2026-001'
    assert anon.get('/api/workspace-export.zip').status_code == 401
    for client, expected in [(owner, True),(other, False)]:
        response = client.get('/api/workspace-export.zip')
        assert response.status_code == 200
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read('donnees.json'))
            assert ('Archive privé' in json.dumps(manifest, ensure_ascii=False)) is expected
            assert (f'documents/{doc}.pdf' in archive.namelist()) is expected
            if expected:
                assert archive.read(f'documents/{doc}.pdf') == pdf
                assert archive.read(f'depots-a-valider/{dep}.pdf') == pdf
                assert token not in json.dumps(manifest)


def test_live_receipts_exclude_sandbox_and_are_idempotent(monkeypatch):
    import hashlib, hmac, json, time, secrets
    from fastapi.testclient import TestClient
    from app.main import app, SessionLocal, Organization, Billing, BillingPlan
    from app import integrations
    client = TestClient(app)
    with SessionLocal.begin() as s:
        org = Organization(name='Live synthetic receipt test'); s.add(org); s.flush()
        s.add(Billing(org_id=org.id, customer_id='cus_receipt_fixture', state='active'))
        s.add(BillingPlan(org_id=org.id, plan='essential_monthly'))
    monkeypatch.setenv('OPERA_MODE','commercial')
    monkeypatch.setenv('STRIPE_ENVIRONMENT','live')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET','whsec_receipt_fixture')
    admin_secret = secrets.token_urlsafe(36)
    monkeypatch.setenv('FOUNDER_ADMIN_PASSWORD',admin_secret)
    monkeypatch.setattr(integrations,'billing_ready',lambda:True)
    charge = {'id':'ch_fixture', 'customer':'cus_receipt_fixture','livemode':True,'currency':'eur',
        'status':'succeeded','paid':True,'captured':True,'amount_captured':3900,'amount_refunded':0,'created':int(time.time())}
    calls=[]
    def stripe(path):
        calls.append(path); return dict(charge)
    monkeypatch.setattr(integrations,'stripe_request',stripe)
    def event(live=True,kind='charge.succeeded'):
        body=json.dumps({'type':kind,'livemode':live,'data':{'object':{'id':charge['id'],'customer':charge['customer'],'amount':999999}}}).encode()
        stamp=int(time.time()); sig=hmac.new(b'whsec_receipt_fixture',str(stamp).encode()+b'.'+body,hashlib.sha256).hexdigest()
        return client.post('/webhooks/stripe',content=body,headers={'stripe-signature':f't={stamp},v1={sig}'})
    assert event(False).status_code==400 and calls==[]
    assert event().status_code==event().status_code==200
    def overview():return client.get('/api/admin/overview',auth=('admin',admin_secret)).json()
    assert overview()['real_revenue_eur']==39 and overview()['paying_customers']==1
    charge['amount_refunded']=1000
    assert event(kind='charge.refunded').status_code==200
    assert event().status_code==200 and overview()['real_revenue_eur']==29
    charge['amount_refunded']=3900
    assert event(kind='charge.refunded').status_code==200
    assert overview()['real_revenue_eur']==0 and overview()['paying_customers']==0
    monkeypatch.setenv('OPERA_MODE','demo')
    assert overview()['real_revenue_eur']==0 and overview()['real_payments_enabled'] is False


def test_email_change_requires_password_and_new_address_confirmation(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app import account_links
    from test_v2 import register
    import secrets
    owner=TestClient(app); register(owner)
    old=owner.get('/api/me').json()['email']
    target=secrets.token_hex(8)+'@example.test'
    # test_v2.register uses this password; exercise the real hash check.
    from app.main import SessionLocal, User, hasher
    from sqlalchemy import select
    password='local-change-test-password'
    with SessionLocal.begin() as s:
        user=s.scalar(select(User).where(User.email==old)); user.password_hash=hasher.hash(password)
    monkeypatch.setattr(account_links,'mail_ready',lambda:True)
    monkeypatch.setenv('PUBLIC_URL','https://example.test')
    mail=[]
    monkeypatch.setattr(account_links,'send_account_email',lambda *args:mail.append(args))
    route='/api/account/email/change/request'
    assert owner.post(route,json={'email':target,'password':'wrong'}).status_code==400
    assert owner.post(route,json={'email':target,'password':password}).status_code==200
    assert len(mail)==1 and mail[0][0]==target
    assert owner.get('/api/me').json()['email']==old
    assert owner.post(route,json={'email':target,'password':password}).status_code==429
    token=mail[0][2].split('#account-change=')[1].split()[0]
    recipient=TestClient(app)
    confirm='/api/account/email/change/confirm'
    assert recipient.post(confirm,json={'token':token}).status_code==200
    assert recipient.post(confirm,json={'token':token}).status_code==400
    assert owner.get('/api/me').status_code==401
    assert owner.post('/api/login',json={'email':old,'password':password}).status_code==401
    assert owner.post('/api/login',json={'email':target,'password':password}).status_code==200
    assert owner.get('/api/me').json()['email_verified'] is True
    assert len(mail)==2 and mail[1][0]==old


def test_commercial_reminders_opt_in_and_durable_deduplication(monkeypatch):
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.main import app, SessionLocal, User, today_fr
    from app import account_links, integrations
    from test_v2 import register
    owner, other = TestClient(app), TestClient(app)
    email = register(owner); register(other)
    company = owner.post('/api/companies', json={'name':'Commercial reminder fixture','email':'contact@example.test'}).json()['id']
    expiry = (today_fr()+timedelta(days=5)).isoformat()
    document = owner.post('/api/documents', json={'company_id':company,'kind':'Assurance','expiry':expiry}).json()['id']
    second = owner.post('/api/documents', json={'company_id':company,'kind':'Kbis','expiry':expiry}).json()['id']
    secret = 'fixture-reminders-secret-not-for-production'
    for key, value in {'OPERA_MODE':'commercial','OPERA_COMMERCIAL_REMINDERS_ENABLED':'0',
        'BREVO_API_KEY':'fake-key','BREVO_SENDER_EMAIL':'sender@example.test','REMINDER_JOB_SECRET':secret,
        'REMINDER_ALLOWED_ACCOUNTS':email,'OPERA_REMINDERS_ALL_VERIFIED':'0'}.items():
        monkeypatch.setenv(key,value)
    calls=[]
    def mail(recipient, subject, body):
        calls.append((recipient, subject, body))
        if 'Kbis' in subject: raise TimeoutError('simulated ambiguous provider response')
    monkeypatch.setattr(integrations,'send_commercial_reminder',mail)
    url='/jobs/reminders'; headers={'x-job-secret':secret}
    assert owner.put(f'/api/auto-reminders/{document}').status_code==503
    assert owner.post(url,headers=headers).status_code==503
    monkeypatch.setenv('OPERA_COMMERCIAL_REMINDERS_ENABLED','1')
    assert owner.put(f'/api/auto-reminders/{document}').status_code==503
    assert owner.post(url,headers={'x-job-secret':'wrong'}).status_code==403
    with SessionLocal.begin() as s:
        u=s.scalar(select(User).where(User.email==email))
        s.add(account_links.VerifiedAddress(user_id=u.id,email=email,verified_at=account_links.utc_now()))
    assert owner.get('/api/capabilities').json()['email'] is True
    assert owner.post(url,headers=headers).json()=={'sent':0,'failed':0}
    assert calls==[]
    assert owner.put(f'/api/auto-reminders/{document}').status_code==200
    assert owner.put(f'/api/auto-reminders/{second}').status_code==200
    assert owner.post(url,headers=headers).json()=={'sent':1,'failed':1}
    assert owner.post(url,headers=headers).json()=={'sent':0,'failed':0}
    assert len(calls)==2 and all(x[0]=='contact@example.test' for x in calls)
    assert {r['state'] for r in owner.get('/api/auto-reminders/deliveries').json()}=={'accepted','uncertain'}
    assert other.get('/api/auto-reminders/deliveries').json()==[]
    assert owner.delete(f'/api/documents/{second}').status_code==200


def test_close_account_preserves_other_accounts_and_billing_records():
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.main import app, SessionLocal, Organization, User, Billing
    from test_v2 import register
    a,b=TestClient(app),TestClient(app)
    email=register(a); other_email=register(b)
    cid=a.post('/api/companies',json={'name':'Company to delete'}).json()['id']
    a.post('/api/documents',json={'company_id':cid,'kind':'Assurance','expiry':'2030-01-01'})
    a.post('/api/projects',json={'name':'Project to delete','companies':[cid]})
    b.post('/api/companies',json={'name':'Company to preserve'})
    assert a.post('/api/account/close',json={'password':'wrong','confirmation':'SUPPRIMER'}).status_code==400
    assert a.post('/api/account/close',json={'password':'test-password-1234','confirmation':'no'}).status_code==422
    with SessionLocal.begin() as s:
        u=s.scalar(select(User).where(User.email==other_email))
        s.add(Billing(org_id=u.org_id,customer_id='cus_preserve_billing',state='canceled'))
    assert b.get('/api/me').json()['closure_requires_support'] is True
    assert b.post('/api/account/close',json={'password':'test-password-1234','confirmation':'SUPPRIMER'}).status_code==409
    from app.main import _attempts
    _attempts.clear()
    assert a.post('/api/account/close',json={'password':'test-password-1234','confirmation':'SUPPRIMER'}).status_code==200
    assert a.get('/api/me').status_code==401
    assert a.post('/api/login',json={'email':email,'password':'test-password-1234'}).status_code==401
    assert b.get('/api/companies').json()[0]['name']=='Company to preserve'
    with SessionLocal() as s:
        assert s.scalar(select(User).where(User.email==email)) is None
        assert s.scalar(select(Billing).where(Billing.customer_id=='cus_preserve_billing')) is not None


def test_live_checkout_and_hosted_plan_confirmation(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.main import app, SessionLocal, User, Billing
    from app import account_links, integrations
    from test_v2 import register
    a=TestClient(app); email=register(a)
    monkeypatch.setenv('OPERA_MODE','commercial');monkeypatch.setenv('STRIPE_ENVIRONMENT','live')
    monkeypatch.setenv('PUBLIC_URL','https://example.test')
    monkeypatch.setattr(integrations,'billing_ready',lambda:True)
    for i,plan in enumerate(integrations.PLANS):
        monkeypatch.setenv('STRIPE_PRICE_'+plan.upper(),f'price_livecheckout{i}')
    assert a.post('/api/billing/checkout').status_code==403
    with SessionLocal.begin() as s:
        u=s.scalar(select(User).where(User.email==email))
        s.add(account_links.VerifiedAddress(user_id=u.id,email=email,verified_at=account_links.utc_now()))
    prices={v[0]:v for v in integrations.billing_prices().values()}
    checkout_session={}; calls=[]; customer='cus_live_checkout_fixture'; subscription='sub_live_checkout_fixture'
    def stripe(path,data=None,**kwargs):
        calls.append((path,data,kwargs))
        if path.startswith('prices/'):
            pid,amt,interval=prices[path.split('/')[1]]
            return {'id':pid,'livemode':True,'active':True,'currency':'eur','unit_amount':amt,'recurring':{'interval':interval,'interval_count':1}}
        if path=='customers':
            assert kwargs.get('idempotency_key');return {'id':customer,'livemode':True}
        if path.startswith('subscriptions?'): return {'data':[]}
        if path.startswith('checkout/sessions?'):return {'data':[dict(checkout_session)] if checkout_session else []}
        if path=='checkout/sessions':
            checkout_session.update({'url':'https://checkout.stripe.com/c/pay/fixture','customer':customer,'livemode':True,'mode':'subscription','status':'open','metadata':{'opera_plan':data['metadata[opera_plan]']}})
            return dict(checkout_session)
        if path=='subscriptions/'+subscription:
            return {'id':subscription,'customer':customer,'livemode':True,'status':'active','items':{'data':[{'id':'si_fixture','quantity':1,'price':{'id':integrations.billing_prices()['essential_monthly'][0]}}]}}
        if path=='billing_portal/sessions':
            return {'url':'https://billing.stripe.com/p/session/fixture','customer':customer,'livemode':True}
        raise AssertionError(path)
    monkeypatch.setattr(integrations,'stripe_request',stripe)
    assert a.post('/api/billing/checkout').json()['url'].startswith('https://checkout.stripe.com/')
    assert a.post('/api/billing/checkout').status_code==200
    assert sum(path=='checkout/sessions' for path,_,_ in calls)==1
    assert a.post('/api/billing/checkout?plan=professional_annual').status_code==409
    with SessionLocal.begin() as s:
        b=s.scalar(select(Billing).where(Billing.customer_id==customer));b.subscription_id=subscription;b.state='active'
    result=a.post('/api/billing/manage?action=change&plan=professional_annual')
    assert result.status_code==200 and result.json()['url'].startswith('https://billing.stripe.com/')
    path,data,_=calls[-1]
    assert path=='billing_portal/sessions' and data['flow_data[type]']=='subscription_update_confirm'
    assert data['flow_data[subscription_update_confirm][items][0][price]']==integrations.billing_prices()['professional_annual'][0]
    assert not any(path=='subscriptions/'+subscription and data is not None for path,data,_ in calls)
