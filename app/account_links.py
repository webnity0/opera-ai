"""Single-use account links. No tokens or recipient addresses are logged."""
import hashlib
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, ForeignKey, String, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, mapped_column

from .launch_config import deployment_mode
from .main import Base, LoginSession, SessionLocal, User, app, csrf_guard, db, hasher, log, me, rate_limit, verify_password


class AccountLink(Base):
    __tablename__ = 'account_links'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(12), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str] = mapped_column(String(255))
    issued_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class VerifiedAddress(Base):
    __tablename__ = 'verified_addresses'
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    verified_at: Mapped[datetime] = mapped_column(DateTime)


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def verified(session, user):
    record = session.get(VerifiedAddress, user.id)
    return bool(record and record.email == user.email)


def mail_ready():
    if deployment_mode() == 'demo' or os.getenv('OPERA_AUTH_EMAIL_ENABLED') != '1':
        return False
    try:
        public = urlsplit(os.getenv('PUBLIC_URL', ''))
    except ValueError:
        return False
    return bool(public.scheme == 'https' and public.hostname and not public.username
                and not public.query and not public.fragment and public.path in ('', '/')
                and os.getenv('BREVO_API_KEY') and os.getenv('BREVO_SENDER_EMAIL'))


def send_account_email(recipient, subject, body):
    sender = os.environ['BREVO_SENDER_EMAIL']
    response = httpx.post(
        'https://api.brevo.com/v3/smtp/email',
        headers={'api-key': os.environ['BREVO_API_KEY']},
        json={'sender': {'email': sender, 'name': 'OPERA AI'}, 'to': [{'email': recipient}],
              'subject': subject, 'textContent': body}, timeout=10,
    )
    response.raise_for_status()


def issue_link(email, purpose):
    if not mail_ready():
        return
    try:
        with SessionLocal() as session:
            user = session.scalar(select(User).where(User.email == email))
            if not user or (purpose == 'verify' and verified(session, user)):
                return
            now = utc_now()
            token = secrets.token_urlsafe(32)
            values = dict(user_id=user.id, purpose=purpose, token_hash=digest(token), email=user.email,
                          issued_at=now, expires_at=now + timedelta(minutes=30))
            insert = pg_insert if session.get_bind().dialect.name == 'postgresql' else sqlite_insert
            statement = insert(AccountLink).values(**values).on_conflict_do_update(
                index_elements=[AccountLink.user_id, AccountLink.purpose],
                set_={k: values[k] for k in ('token_hash', 'email', 'issued_at', 'expires_at')},
                where=AccountLink.issued_at <= now - timedelta(minutes=2),
            ).returning(AccountLink.user_id)
            if session.scalar(statement) is None:
                return
            session.commit()
        link = os.environ['PUBLIC_URL'].rstrip('/') + '/#account-' + purpose + '=' + token
        action = 'Réinitialisez votre mot de passe' if purpose == 'reset' else 'Vérifiez votre adresse e-mail'
        send_account_email(email, f'OPERA AI — {action}',
                           f'{action} dans les 30 minutes : {link}\nIgnorez ce message si vous n’êtes pas à l’origine de la demande.')
    except Exception:
        logging.getLogger('opera.accounts').warning('account_link_delivery_failed purpose=%s', purpose)


class AddressInput(BaseModel):
    email: str = Field(max_length=255)


class TokenInput(BaseModel):
    token: str = Field(min_length=43, max_length=43, pattern=r'^[A-Za-z0-9_-]+$')


class ResetInput(TokenInput):
    password: str = Field(min_length=12, max_length=128)
    confirmation: str = Field(min_length=12, max_length=128)


def consume(session, token, purpose):
    criteria = (AccountLink.token_hash == digest(token), AccountLink.purpose == purpose,
                AccountLink.expires_at > utc_now())
    identity = session.scalar(select(AccountLink.user_id).where(*criteria))
    user = session.get(User, identity, with_for_update=True) if identity else None
    if not user:
        raise HTTPException(400, 'Lien invalide, expiré ou déjà utilisé.')
    email = session.scalar(delete(AccountLink).where(*criteria).returning(AccountLink.email))
    if email != user.email:
        raise HTTPException(400, 'Lien invalide, expiré ou déjà utilisé.')
    return user


@app.post('/api/account/reset/request', dependencies=[Depends(csrf_guard)])
def request_reset(payload: AddressInput, request: Request, background: BackgroundTasks):
    rate_limit(request, 'reset-request', 8)
    background.add_task(issue_link, payload.email.strip().lower(), 'reset')
    return {'ok': True}


@app.post('/api/account/reset/confirm', dependencies=[Depends(csrf_guard)])
def confirm_reset(payload: ResetInput, request: Request, response: Response, session=Depends(db)):
    rate_limit(request, 'reset-confirm', 12)
    if payload.password != payload.confirmation:
        raise HTTPException(422, 'Les mots de passe diffèrent.')
    user = consume(session, payload.token, 'reset')
    user.password_hash = hasher.hash(payload.password)
    session.execute(delete(AccountLink).where(AccountLink.user_id == user.id))
    session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    log(session, user, 'Mot de passe réinitialisé')
    session.commit()
    response.delete_cookie('opera_session', path='/')
    return {'ok': True}


@app.post('/api/account/verify/request', dependencies=[Depends(csrf_guard)])
def request_verification(request: Request, background: BackgroundTasks, user=Depends(me)):
    rate_limit(request, 'verify-request', 8)
    if not mail_ready():
        raise HTTPException(503, 'Vérification d’adresse indisponible pour le moment.')
    background.add_task(issue_link, user.email, 'verify')
    return {'ok': True}


@app.post('/api/account/verify/confirm', dependencies=[Depends(csrf_guard)])
def confirm_verification(payload: TokenInput, request: Request, session=Depends(db)):
    rate_limit(request, 'verify-confirm', 12)
    user = consume(session, payload.token, 'verify')
    record = session.get(VerifiedAddress, user.id)
    if record:
        record.email = user.email
        record.verified_at = utc_now()
    else:
        session.add(VerifiedAddress(user_id=user.id, email=user.email, verified_at=utc_now()))
    log(session, user, 'Adresse e-mail vérifiée')
    session.commit()
    return {'ok': True}


class EmailChangeInput(AddressInput):
    password: str = Field(max_length=128)


def send_notice(recipient, subject, body):
    try:
        send_account_email(recipient, subject, body)
    except Exception:
        logging.getLogger('opera.accounts').warning('account_notice_delivery_failed')


@app.post('/api/account/email/change/request', dependencies=[Depends(csrf_guard)])
def request_email_change(payload: EmailChangeInput, request: Request, background: BackgroundTasks,
                         user=Depends(me), session=Depends(db)):
    rate_limit(request, 'email-change', 5)
    if not mail_ready():
        raise HTTPException(503, 'Changement d’adresse indisponible : vérifiez la configuration de la messagerie.')
    target = payload.email.strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', target):
        raise HTTPException(422, 'Adresse e-mail invalide.')
    session.refresh(user, with_for_update=True)
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(400, 'Mot de passe actuel incorrect.')
    if target == user.email or session.scalar(select(User.id).where(User.email == target)) is not None:
        raise HTTPException(409, 'Cette adresse ne peut pas être utilisée.')
    now = utc_now()
    existing = session.get(AccountLink, (user.id, 'change'))
    if existing and existing.issued_at > now - timedelta(minutes=2):
        raise HTTPException(429, 'Patientez deux minutes avant de demander un autre lien.')
    token = secrets.token_urlsafe(32)
    values = dict(token_hash=digest(token), email=target, issued_at=now, expires_at=now+timedelta(minutes=30))
    if existing:
        for k,v in values.items(): setattr(existing,k,v)
    else:
        session.add(AccountLink(user_id=user.id,purpose='change',**values))
    session.commit()
    link = os.environ['PUBLIC_URL'].rstrip('/') + '/#account-change=' + token
    background.add_task(send_notice, target, 'OPERA AI — Confirmez votre nouvelle adresse',
        f'Confirmez votre nouvelle adresse dans les 30 minutes : {link}\nIgnorez ce message si vous n’êtes pas à l’origine de la demande.')
    return {'ok':True}


@app.post('/api/account/email/change/confirm', dependencies=[Depends(csrf_guard)])
def confirm_email_change(payload: TokenInput, request: Request, response: Response, background: BackgroundTasks, session=Depends(db)):
    rate_limit(request, 'email-change-confirm', 12)
    if not mail_ready():
        raise HTTPException(503, 'Changement d’adresse indisponible.')
    criteria = (AccountLink.token_hash == digest(payload.token), AccountLink.purpose == 'change', AccountLink.expires_at > utc_now())
    identity = session.scalar(select(AccountLink.user_id).where(*criteria))
    user = session.get(User, identity, with_for_update=True) if identity else None
    if not user:
        raise HTTPException(400, 'Lien invalide, expiré ou déjà utilisé.')
    target = session.scalar(delete(AccountLink).where(*criteria).returning(AccountLink.email))
    if not target:
        raise HTTPException(400, 'Lien invalide, expiré ou déjà utilisé.')
    old = user.email
    user.email = target
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, 'Cette adresse ne peut pas être utilisée.')
    record = session.get(VerifiedAddress, user.id)
    if record:
        record.email = target
        record.verified_at = utc_now()
    else:
        session.add(VerifiedAddress(user_id=user.id, email=target, verified_at=utc_now()))
    session.execute(delete(AccountLink).where(AccountLink.user_id == user.id))
    session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    log(session, user, 'Adresse e-mail modifiée')
    session.commit()
    response.delete_cookie('opera_session', path='/')
    background.add_task(send_notice, old, 'OPERA AI — Votre adresse e-mail a changé',
        'Votre adresse de connexion a été modifiée. Si vous n’êtes pas à l’origine de ce changement, contactez le support OPERA AI.')
    return {'ok':True}
