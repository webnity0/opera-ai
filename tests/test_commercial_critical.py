from datetime import timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject
from sqlalchemy import select

from app import account_links, integrations
from app.main import SessionLocal, app, initialize_partition
from app.pdf_tools import validate_pdf

PASSWORD = 'original-test-password'
NEW_PASSWORD = 'new-test-password'


def register(client):
    email = f'{uuid4()}@example.com'
    assert client.post('/api/register', json={
        'email': email, 'password': PASSWORD, 'organization': 'Organisation test',
    }).status_code == 200
    return email


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setenv('OPERA_MODE', 'prelaunch')
    monkeypatch.setenv('OPERA_SIGNUPS_OPEN', '1')
    monkeypatch.setenv('OPERA_AUTH_EMAIL_ENABLED', '1')
    monkeypatch.setenv('PUBLIC_URL', 'https://example.test')
    monkeypatch.setenv('BREVO_API_KEY', 'local-fixture')
    monkeypatch.setenv('BREVO_SENDER_EMAIL', 'sender@example.test')
    sent = []
    monkeypatch.setattr(account_links, 'send_account_email', lambda email, subject, body: sent.append((email, body)))
    return sent


def issued_token(mail, action):
    return mail[-1][1].split(f'#account-{action}=', 1)[1].splitlines()[0]


def test_verification_and_password_reset(mail):
    owner = TestClient(app)
    email = register(owner)
    assert owner.get('/api/me').json()['email_verified'] is False
    verification = issued_token(mail, 'verify')
    assert owner.post('/api/account/verify/request').status_code == 200
    assert len(mail) == 1
    other = TestClient(app)
    assert other.post('/api/account/verify/confirm', json={'token': verification}).status_code == 200
    assert owner.get('/api/me').json()['email_verified'] is True
    assert other.post('/api/account/verify/confirm', json={'token': verification}).status_code == 400
    assert other.post('/api/login', json={'email': email, 'password': PASSWORD}).status_code == 200

    unknown = TestClient(app).post('/api/account/reset/request', json={'email': 'unknown@example.invalid'})
    reset = other.post('/api/account/reset/request', json={'email': email})
    assert unknown.json() == reset.json() == {'ok': True}
    assert len(mail) == 2
    token = issued_token(mail, 'reset')
    with SessionLocal() as session:
        link = session.scalar(select(account_links.AccountLink).where(account_links.AccountLink.email == email))
        assert link.token_hash == account_links.digest(token) and link.token_hash != token
    data = {'token': token, 'password': NEW_PASSWORD, 'confirmation': NEW_PASSWORD}
    assert other.post('/api/account/reset/confirm', json={**data, 'confirmation': PASSWORD}).status_code == 422
    assert other.post('/api/account/reset/confirm', json=data).status_code == 200
    assert other.post('/api/account/reset/confirm', json=data).status_code == 400
    assert owner.get('/api/me').status_code == other.get('/api/me').status_code == 401
    assert owner.post('/api/login', json={'email': email, 'password': PASSWORD}).status_code == 401
    assert owner.post('/api/login', json={'email': email, 'password': NEW_PASSWORD}).status_code == 200


def test_expired_password_link_cannot_be_used(mail):
    client = TestClient(app)
    email = register(client)
    client.post('/api/account/reset/request', json={'email': email})
    token = issued_token(mail, 'reset')
    with SessionLocal.begin() as session:
        link = session.scalar(select(account_links.AccountLink).where(account_links.AccountLink.token_hash == account_links.digest(token)))
        link.expires_at = account_links.utc_now() - timedelta(seconds=1)
    result = client.post('/api/account/reset/confirm', json={
        'token': token, 'password': NEW_PASSWORD, 'confirmation': NEW_PASSWORD,
    })
    assert result.status_code == 400
    assert client.post('/api/login', json={'email': email, 'password': PASSWORD}).status_code == 200


@pytest.mark.parametrize('mode', ['prelaunch', 'commercial'])
def test_non_demo_mode_blocks_demo_data_and_defaults_closed(monkeypatch, mode):
    client = TestClient(app)
    register(client)
    monkeypatch.setenv('OPERA_MODE', mode)
    monkeypatch.delenv('OPERA_SIGNUPS_OPEN', raising=False)
    assert f'data-mode="{mode}"' in client.get('/').text
    assert 'Tarifs envisagés HT.' not in client.get('/').text
    assert client.post('/api/demo/seed').status_code == 404
    assert client.post('/api/register', json={
        'email': 'closed@example.invalid', 'password': PASSWORD, 'organization': 'Test organisation',
    }).status_code == 403
    with pytest.raises(RuntimeError, match='Base incompatible'):
        initialize_partition()


def test_live_requires_all_independent_guards(monkeypatch):
    options = {
        'OPERA_MODE': 'commercial', 'STRIPE_ENVIRONMENT': 'live', 'STRIPE_LIVE_ENABLED': '1',
        'PUBLIC_URL': 'https://example.test', 'DATABASE_URL': 'postgresql://test@localhost/test',
        'STRIPE_SECRET_KEY': 'sk_live_local_fixture', 'STRIPE_WEBHOOK_SECRET': 'whsec_local_fixture',
    }
    options.update({'STRIPE_PRICE_' + plan.upper(): f'price_fixture{i}' for i, plan in enumerate(integrations.PLANS)})
    for key, value in options.items():
        monkeypatch.setenv(key, value)
    assert integrations.billing_ready()
    for setting in ('STRIPE_LIVE_ENABLED', 'STRIPE_PRICE_ESSENTIAL_ANNUAL', 'DATABASE_URL', 'OPERA_MODE'):
        with monkeypatch.context() as context:
            context.delenv(setting)
            assert not integrations.billing_ready()
    price, amount, interval = integrations.billing_prices()['essential_monthly']
    value = {'id': price, 'livemode': False, 'active': True, 'currency': 'eur', 'unit_amount': amount,
             'recurring': {'interval': interval, 'interval_count': 1}}
    monkeypatch.setattr(integrations, 'stripe_request', lambda *_: value)
    with pytest.raises(ValueError):
        integrations.checked_price('essential_monthly')
    value['livemode'] = True
    assert integrations.checked_price('essential_monthly') == price


def test_passive_form_original_round_trip(monkeypatch):
    from reportlab.pdfgen.canvas import Canvas

    output = BytesIO()
    canvas = Canvas(output)
    canvas.drawString(40, 750, 'Assurance decennale')
    canvas.acroForm.textfield(name='reference', value='OPERA-42', x=40, y=700)
    canvas.showPage()
    canvas.save()
    pdf = output.getvalue()
    assert len(validate_pdf(pdf).pages) == 1
    client = TestClient(app)
    register(client)
    company = client.post('/api/companies', json={'name': 'Entreprise témoin'}).json()['id']
    uploaded = client.post('/api/documents/upload', data={'company_id': company, 'kind': 'Assurance', 'expiry': '2030-01-01'},
                           files={'file': ('passive.pdf', pdf, 'application/pdf')})
    assert uploaded.status_code == 200, uploaded.text
    assert client.get(f"/api/documents/{uploaded.json()['id']}/pdf").content == pdf


@pytest.mark.parametrize('kind, message', [('embedded', 'pièce jointe'), ('dynamic-form', 'action active')])
def test_pdf_embedded_content_still_rejected(kind, message):
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    if kind == 'embedded':
        writer.add_attachment('fixture.txt', b'local synthetic fixture')
    else:
        writer.root_object[NameObject('/AcroForm')] = DictionaryObject({
            NameObject('/Fields'): ArrayObject(), NameObject('/XFA'): ArrayObject(),
        })
    output = BytesIO()
    writer.write(output)
    with pytest.raises(ValueError, match=message):
        validate_pdf(output.getvalue())


def test_live_webhook_uses_authoritative_price_and_customer(monkeypatch, mail):
    import hmac
    import json
    import time
    from app.main import Billing, User

    client = TestClient(app)
    email = register(client)
    with SessionLocal.begin() as session:
        org = session.scalar(select(User.org_id).where(User.email == email))
        session.add(Billing(org_id=org, customer_id='cus_live_fixture'))
    monkeypatch.setenv('OPERA_MODE', 'commercial')
    monkeypatch.setenv('STRIPE_ENVIRONMENT', 'live')
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET', 'whsec_local_fixture')
    monkeypatch.setenv('STRIPE_PRICE_ESSENTIAL_MONTHLY', 'price_live_fixture')
    monkeypatch.setattr(integrations, 'billing_ready', lambda: True)
    price = {'id': 'price_live_fixture', 'livemode': True, 'unit_amount': 3900, 'currency': 'eur',
             'recurring': {'interval': 'month', 'interval_count': 1}}
    subscription = {'id': 'sub_live_fixture', 'customer': 'cus_live_fixture', 'livemode': True,
                    'status': 'active', 'items': {'data': [{'quantity': 1, 'price': price}]}}
    monkeypatch.setattr(integrations, 'stripe_request', lambda *_: subscription)

    def send(live):
        body = json.dumps({'type': 'customer.subscription.updated', 'livemode': live, 'data': {
            'object': {'id': 'sub_live_fixture', 'customer': 'cus_live_fixture'},
        }}).encode()
        timestamp = int(time.time())
        signature = hmac.new(b'whsec_local_fixture', str(timestamp).encode() + b'.' + body, 'sha256').hexdigest()
        return client.post('/webhooks/stripe', content=body, headers={'Stripe-Signature': f't={timestamp},v1={signature}'})

    assert send(False).status_code == 400
    assert client.get('/api/capabilities').json()['tier'] == 'trial'
    subscription['customer'] = 'cus_different'
    assert send(True).status_code == 200
    assert client.get('/api/capabilities').json()['tier'] == 'trial'
    subscription['customer'] = 'cus_live_fixture'
    assert send(True).status_code == send(True).status_code == 200
    assert client.get('/api/capabilities').json()['tier'] == 'essential'
    price['unit_amount'] = 1
    assert send(True).status_code == 200
    assert client.get('/api/capabilities').json()['tier'] == 'trial'


def test_data_partition_persists_across_processes(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, 'DATABASE_URL': f'sqlite:///{tmp_path / "customer.db"}',
           'OPERA_SIGNUPS_OPEN': '1', 'OPERA_AUTH_EMAIL_ENABLED': '0'}
    setup = '''
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
assert client.post('/api/register', json={'email':'migration@example.invalid',
    'password':'temporary-test-password','organization':'Fixture'}).status_code == 200
'''
    verify = '''
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
assert client.post('/api/login', json={'email':'migration@example.invalid',
    'password':'temporary-test-password'}).status_code == 200
assert client.get('/api/me').json()['email_verified'] is False
'''
    for mode, code in [('prelaunch', setup), ('commercial', verify)]:
        result = subprocess.run([sys.executable, '-c', code], env={**env, 'OPERA_MODE': mode},
                                capture_output=True, check=False)
        assert result.returncode == 0, result.stderr.decode()
    opposite = subprocess.run([sys.executable, '-c', 'import app.main'], env={**env, 'OPERA_MODE': 'demo'},
                              capture_output=True, check=False)
    assert opposite.returncode != 0
    assert b'Base incompatible avec OPERA_MODE' in opposite.stderr
