import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_stream_limit_without_content_length():
    def chunks():
        yield b'x' * 40_000
        yield b'x' * 30_000

    response = TestClient(app).post('/api/login', content=chunks())
    assert response.status_code == 413


def test_reject_inconsistent_content_length():
    response = TestClient(app).post('/api/login', content=b'{}', headers={'Content-Length': '8'})
    assert response.status_code == 400


@pytest.mark.parametrize('obj', [[], {}, {'id': 'cus_invalid', 'customer': 'cus_valid'}])
def test_signed_invalid_subscription_event(monkeypatch, obj):
    monkeypatch.setenv('STRIPE_WEBHOOK_SECRET', 'local-test-signature')
    monkeypatch.setenv('STRIPE_SECRET_KEY', 'sk_test_local_fixture')
    event = {'type': 'customer.subscription.updated', 'livemode': False, 'data': {'object': obj}}
    body = json.dumps(event).encode()
    timestamp = int(time.time())
    signature = hmac.new(
        b'local-test-signature', str(timestamp).encode() + b'.' + body, hashlib.sha256,
    ).hexdigest()
    response = TestClient(app).post('/webhooks/stripe', content=body, headers={
        'Stripe-Signature': f't={timestamp},v1={signature}',
    })
    assert response.status_code == 400


def test_signup_pause_keeps_login_available(monkeypatch):
    from test_v2 import register

    client = TestClient(app)
    register(client)
    monkeypatch.setenv('OPERA_SIGNUPS_OPEN', '0')
    assert 'data-signups-closed' in client.get('/').text
    assert client.post('/api/register', json={
        'organization': 'Organisation fictive',
        'email': 'new@example.com',
        'password': 'test-password-1234',
    }).status_code == 403
    assert client.get('/api/me').status_code == 200


@pytest.mark.parametrize('address, shown', [
    ('support@example.com', True),
    ('invalid@example.com?bcc=other@example.com', False),
    ('', False),
])
def test_configured_support_contact(monkeypatch, address, shown):
    monkeypatch.setenv('OPERA_SUPPORT_EMAIL', address)
    response = TestClient(app).get('/')
    assert (f'data-support="{address}"' in response.text) == shown


def test_normalized_document_categories():
    from app.rc10 import document_kind_key

    assert document_kind_key('  ASSURANCE   DÉCENNALE ') == document_kind_key('assurance decennale')
    assert document_kind_key('Attestation de vigilance URSSAF') == document_kind_key('attestation urssaf')
    assert document_kind_key('Assurance RC') != document_kind_key('Assurance décennale')


def test_diagnostics_do_not_log_request_values(caplog):
    import logging

    with caplog.at_level(logging.INFO, logger='opera.requests'):
        response = TestClient(app).post('/api/login', json={
            'email': 'logging-test@example.invalid', 'password': 'password-never-log-this',
        })
    assert response.status_code == 401
    assert 'route=/api/login method=POST status=401' in caplog.text
    assert 'logging-test@example.invalid' not in caplog.text
    assert 'password-never-log-this' not in caplog.text


@pytest.mark.parametrize('kind, message', [
    ('form', 'Conservez l’original'),
    ('protected', 'protégé par mot de passe'),
    ('pages', '30 pages'),
])
def test_pdf_rejection_messages(kind, message):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject
    from app.pdf_tools import validate_pdf

    writer = PdfWriter()
    for _ in range(31 if kind == 'pages' else 1):
        writer.add_blank_page(width=200, height=200)
    if kind == 'form':
        writer.root_object[NameObject('/AcroForm')] = DictionaryObject()
    if kind == 'protected':
        writer.encrypt('local-test-password')
    file = BytesIO()
    writer.write(file)
    with pytest.raises(ValueError, match=message):
        validate_pdf(file.getvalue())
