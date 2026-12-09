"""OPERA AI beta: tenant-isolated document metadata. PDF storage and assisted text extraction."""
import asyncio
import csv
import re
import io
import logging
import os
import secrets
import hashlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

def today_fr(): return datetime.now(ZoneInfo("Europe/Paris")).date()
from .launch_config import data_partition, deployment_mode, public_page_for_mode, registration_open, support_address
from .pdf_tools import MAX_BYTES
from .pdf_isolation import process_pdf
from sqlalchemy.exc import IntegrityError
from threading import Lock
from time import monotonic
from threading import BoundedSemaphore
from collections import deque
from urllib.parse import quote
from html import escape
from fastapi import BackgroundTasks, FastAPI, Depends, HTTPException, Request, Response, UploadFile, File, Form
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Integer, ForeignKey, Date, DateTime, LargeBinary, select, func, delete, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, Session
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///./opera_beta.db')
if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql+psycopg://', 1)
if DATABASE_URL.startswith('postgresql://'):
    DATABASE_URL = DATABASE_URL.replace('postgresql://', 'postgresql+psycopg://', 1)
SECRET_KEY = os.getenv('SECRET_KEY', '')
if os.getenv('RENDER') and (len(SECRET_KEY) < 48 or DATABASE_URL.startswith('sqlite:') or os.getenv('COOKIE_SECURE','1') != '1'):
    raise RuntimeError('Production: PostgreSQL, SECRET_KEY >= 48 et COOKIE_SECURE=1 requis')
if not SECRET_KEY:
    # Ephemeral secret: safe for local testing, but sessions expire on server restart.
    SECRET_KEY = secrets.token_urlsafe(48)
engine = create_engine(DATABASE_URL, connect_args={'check_same_thread': False} if DATABASE_URL.startswith('sqlite:') else {}, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)
hasher = PasswordHasher()

def verify_password(password, encoded):
    try:
        return hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False
signer = URLSafeTimedSerializer(SECRET_KEY, salt='opera-session-v1')

class Base(DeclarativeBase): pass
class DeploymentPartition(Base):
    __tablename__ = 'deployment_partition'
    id: Mapped[int] = mapped_column(primary_key=True)
    partition: Mapped[str] = mapped_column(String(12))


class Organization(Base):
    __tablename__ = 'organizations'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
class User(Base):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
class Company(Base):
    __tablename__ = 'companies'
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    name: Mapped[str] = mapped_column(String(160))
    contact: Mapped[str] = mapped_column(String(160), default='')
    email: Mapped[str] = mapped_column(String(255), default='')
class Document(Base):
    __tablename__ = 'documents'
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey('companies.id'))
    kind: Mapped[str] = mapped_column(String(150))
    reference: Mapped[str] = mapped_column(String(200), default='')
    expiry: Mapped[date] = mapped_column(Date)
    notes: Mapped[str] = mapped_column(String(500), default='')
class Attachment(Base):
    __tablename__ = 'attachments'
    document_id: Mapped[int] = mapped_column(ForeignKey('documents.id', ondelete='CASCADE'), primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    filename: Mapped[str] = mapped_column(String(180))
    data: Mapped[bytes] = mapped_column(LargeBinary)
class Audit(Base):
    __tablename__ = 'audit'
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    action: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

class LoginSession(Base):
    __tablename__ = 'login_sessions'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)

class Reminder(Base):
    __tablename__ = 'reminders'
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey('documents.id'), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))

app = FastAPI(title='OPERA AI', version='2.0-ultimate-rc-commercial', docs_url=None, redoc_url=None, openapi_url=None)

_pdf_requests = BoundedSemaphore(2)

def body_limit(path: str) -> int:
    if path == '/api/companies/xlsx-preview':
        return 576 * 1024
    if path in ('/api/pdf/analyze', '/api/documents/upload', '/api/public/deposit'):
        return MAX_BYTES + 65536
    if path.startswith('/api/documents/') and path.endswith('/renew'):
        return MAX_BYTES + 65536
    return 65536


async def bounded_body(request: Request, limit: int):
    length = request.headers.get('content-length')
    if length is not None:
        if not re.fullmatch(r'[0-9]{1,20}', length):
            return Response(status_code=400)
        if int(length) > limit:
            return Response(status_code=413)
    body = bytearray()
    try:
        async with asyncio.timeout(30):
            async for chunk in request.stream():
                if len(chunk) > limit - len(body):
                    return Response(status_code=413)
                body.extend(chunk)
    except TimeoutError:
        return Response(status_code=408)
    except ClientDisconnect:
        return Response(status_code=400)
    if length is not None and len(body) != int(length):
        return Response(status_code=400)
    return bytes(body)


_upload_slots = BoundedSemaphore(2)


@app.middleware('http')
async def security_headers(request: Request, call_next):
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        limit = body_limit(request.url.path)
        is_upload = limit > 65536
        if is_upload and not _upload_slots.acquire(blocking=False):
            return Response(status_code=429, headers={'Retry-After': '5'})
        try:
            body = await bounded_body(request, limit)
            if isinstance(body, Response):
                return body
            request._body = body
            response = await call_next(request)
        finally:
            if is_upload:
                _upload_slots.release()
    else:
        response = await call_next(request)
    route = request.scope.get('route')
    route_template = getattr(route, 'path', None)
    if response.status_code >= 400 and route_template and route_template != '/':
        logging.getLogger('opera.requests').log(
            logging.WARNING if response.status_code >= 500 else logging.INFO,
            'route=%s method=%s status=%d', route_template, request.method, response.status_code,
        )
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
    if os.getenv('RENDER'): response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api/') or request.url.path in ('/depot','/admin') else 'no-cache'
    return response

def db():
    with SessionLocal() as session:
        yield session

def me(request: Request, session: Session = Depends(db)) -> User:
    token = request.cookies.get('opera_session')
    if not token:
        raise HTTPException(401, 'Connexion requise')
    entry = session.get(LoginSession, hashlib.sha256(token.encode()).hexdigest())
    if not entry or entry.expires_at.replace(tzinfo=None) <= datetime.now(timezone.utc).replace(tzinfo=None):
        raise HTTPException(401, 'Session expirée')
    user = session.get(User, entry.user_id)
    if not user:
        raise HTTPException(401, 'Compte introuvable')
    return user

def access_info(user, session):
    b=session.get(Billing,user.org_id)
    plan=session.get(BillingPlan,user.org_id)
    detail=session.get(BillingDetails,user.org_id)
    if b and plan and plan.plan in integrations.PLANS and b.state in ('active','trialing'):
        expired=False
        if detail and detail.cancel_pending and detail.ends_at:
            expired=datetime.fromisoformat(detail.ends_at)<=datetime.now(timezone.utc)
        if not expired: return plan.plan.split('_')[0],None
    trial=session.get(Trial,user.org_id)
    # Legacy pilot accounts receive the same fixed 14-day period, based on original registration.
    if not trial:
        created=session.scalar(select(func.min(Audit.created_at)).where(Audit.org_id==user.org_id))
        end=(created.date() if created else today_fr())+timedelta(days=14)
    else: end=trial.ends_at
    return ('trial' if today_fr()<end else 'expired'),end.isoformat()

LIMITS={'trial':(15,100),'essential':(15,100),'professional':(50,300),'business':(150,1000),'expired':(0,0)}

def write_access(user:User=Depends(me),session:Session=Depends(db)):
    tier,_=access_info(user,session)
    if tier=='expired': raise HTTPException(403,'Essai terminé : choisissez une formule. Lecture et export restent disponibles.')
    return tier

def check_quota(user,session,table,extra=1):
    if engine.dialect.name=='postgresql': session.execute(text('SELECT pg_advisory_xact_lock(726384, :org)'),{'org':user.org_id})
    tier,_=access_info(user,session)
    maximum=LIMITS[tier][0 if table is Company else 1]
    count=session.scalar(select(func.count()).select_from(table).where(table.org_id==user.org_id))
    if count+extra>maximum: raise HTTPException(409,'Limite de votre formule atteinte.')

def csrf_guard(request: Request):
    if request.method in ('POST','PUT','PATCH','DELETE'):
        if request.headers.get('sec-fetch-site') == 'cross-site': raise HTTPException(403, 'Origine refusée')
        origin = request.headers.get('origin')
        if origin:
            from urllib.parse import urlparse
            target = urlparse(str(request.base_url))
            source = urlparse(origin)
            if source.netloc != target.netloc or source.scheme not in ('http', 'https') or (os.getenv('COOKIE_SECURE','1') == '1' and source.scheme != 'https'):
                raise HTTPException(403, 'Origine refusée')

_attempts = {}
_attempt_lock = Lock()
def rate_limit(request, action, maximum):
    now = monotonic()
    key = (request.client.host if request.client else 'unknown', action)
    with _attempt_lock:
        for k in list(_attempts):
            if not _attempts[k] or _attempts[k][-1] < now - 600: del _attempts[k]
        if key not in _attempts and len(_attempts) >= 5000: raise HTTPException(429, 'Réessayez plus tard')
        q = _attempts.setdefault(key, deque())
        while q and q[0] < now - 600: q.popleft()
        if len(q) >= maximum: raise HTTPException(429, 'Réessayez plus tard')
        q.append(now)

def log(session, user, action):
    session.add(Audit(org_id=user.org_id, user_id=user.id, action=action))

class RegisterIn(BaseModel):
    organization: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=12, max_length=128)
class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=128)
class CompanyIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    contact: str = Field(default='', max_length=160)
    email: str = Field(default='', max_length=255)
class DocIn(BaseModel):
    company_id: int
    kind: str = Field(min_length=2, max_length=150)
    expiry: date
    reference: str = Field(default='', max_length=200)
    notes: str = Field(default='', max_length=500)

def set_cookie(response, user, session):
    token = secrets.token_urlsafe(32)
    session.execute(delete(LoginSession).where(LoginSession.user_id == user.id, LoginSession.expires_at < datetime.now(timezone.utc).replace(tzinfo=None)))
    session.add(LoginSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), user_id=user.id, expires_at=datetime.now(timezone.utc).replace(tzinfo=None)+timedelta(days=7)))
    session.commit()
    response.set_cookie('opera_session', token, max_age=604800, httponly=True, secure=os.getenv('COOKIE_SECURE','1') == '1', samesite='lax', path='/')

@app.get('/')
def home(request: Request, background_tasks: BackgroundTasks):
    from .admin import record_view
    background_tasks.add_task(record_view, request)
    page = Path(__file__).parent / 'static' / 'index.html'
    address = support_address()
    signups_open = registration_open()
    mode = deployment_mode()
    if mode == 'demo' and signups_open and not address:
        return FileResponse(page)
    closed = '' if signups_open else ' data-signups-closed'
    support = f' data-support="{escape(address, quote=True)}"' if address else ''
    html = public_page_for_mode(page.read_text(encoding='utf-8'), mode, signups_open)
    return HTMLResponse(html.replace('<body>', f'<body data-mode="{mode}"{closed}{support}>', 1))

@app.get('/sitemap.xml', include_in_schema=False)
def sitemap():
    return Response(
        content="""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
    <url>
        <loc>https://opera-ai-0i54.onrender.com/</loc>
    </url>
</urlset>""",
        media_type="application/xml"
    )


@app.get('/robots.txt', include_in_schema=False)
def robots():
    return Response(
        content="User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /api/\nSitemap: https://opera-ai-0i54.onrender.com/sitemap.xml\n",
        media_type="text/plain"
    )
@app.get('/health')
def health():
    try:
        with engine.connect() as connection: connection.execute(text('SELECT 1'))
    except Exception:
        logging.getLogger('opera.database').warning('health_check_failed')
        raise HTTPException(503, 'Base indisponible')
    return {'status': 'ok', 'version': app.version}

@app.post('/api/register', dependencies=[Depends(csrf_guard)])
def register(payload: RegisterIn, response: Response, request: Request, background_tasks: BackgroundTasks, session: Session = Depends(db)):
    if not registration_open():
        raise HTTPException(403, 'Les nouvelles inscriptions sont temporairement fermées.')
    rate_limit(request, 'register', 10)
    email = payload.email.strip().lower()
    if len(payload.organization.strip()) < 2 or email.count('@') != 1 or any(c.isspace() for c in email) or not email.split('@')[0] or '.' not in email.split('@')[-1]:
        raise HTTPException(422, 'E-mail invalide')
    if session.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, 'Adresse déjà utilisée')
    org = Organization(name=payload.organization.strip())
    session.add(org); session.flush()
    user = User(org_id=org.id, email=email, password_hash=hasher.hash(payload.password))
    session.add(user)
    try: session.flush()
    except IntegrityError:
        session.rollback(); raise HTTPException(409, 'Adresse déjà utilisée')
    session.add(Trial(org_id=org.id,ends_at=today_fr()+timedelta(days=14)))
    log(session, user, 'Création du compte')
    session.commit(); set_cookie(response, user, session)
    if account_links.mail_ready():
        background_tasks.add_task(account_links.issue_link, user.email, 'verify')
    return {'email': user.email, 'organization': org.name}

@app.post('/api/login', dependencies=[Depends(csrf_guard)])
def login(payload: LoginIn, response: Response, request: Request, session: Session = Depends(db)):
    rate_limit(request, 'login', 20)
    user = session.scalar(select(User).where(User.email == payload.email.strip().lower()).with_for_update())
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, 'Identifiants incorrects')
    set_cookie(response, user, session)
    return {'email': user.email}

@app.post('/api/logout', dependencies=[Depends(csrf_guard)])
def logout(response: Response, request: Request, session: Session = Depends(db)):
    token = request.cookies.get('opera_session')
    if token:
        session.execute(delete(LoginSession).where(LoginSession.token_hash == hashlib.sha256(token.encode()).hexdigest()))
        session.commit()
    response.delete_cookie('opera_session', path='/')
    return {'ok': True}

@app.get('/api/me')
def profile(user: User = Depends(me), session: Session = Depends(db)):
    org = session.get(Organization, user.org_id)
    return {'email': user.email, 'organization': org.name,
            'email_verified': account_links.verified(session, user),
            'account_email_available': account_links.mail_ready(),
            'closure_requires_support': account_closure_requires_support(user, session)}

@app.get('/api/companies')
def companies(user: User = Depends(me), session: Session = Depends(db)):
    return [{'id': c.id, 'name': c.name, 'contact': c.contact, 'email': c.email} for c in session.scalars(select(Company).where(Company.org_id == user.org_id).order_by(Company.name))]

@app.post('/api/companies', dependencies=[Depends(csrf_guard),Depends(write_access)])
def add_company(payload: CompanyIn, user: User = Depends(me), session: Session = Depends(db)):
    check_quota(user,session,Company)
    c = Company(org_id=user.org_id, **payload.model_dump())
    session.add(c); log(session,user,'Entreprise créée'); session.commit()
    return {'id': c.id}

@app.delete('/api/companies/{company_id}', dependencies=[Depends(csrf_guard)])
def delete_company(company_id: int, user: User = Depends(me), session: Session = Depends(db)):
    c = session.scalar(select(Company).where(Company.id == company_id, Company.org_id == user.org_id))
    if not c: raise HTTPException(404, 'Entreprise introuvable')
    if session.scalar(select(Document.id).where(Document.org_id == user.org_id, Document.company_id == company_id)):
        raise HTTPException(409, 'Supprimez d’abord les documents associés')
    session.execute(delete(rc10.ProjectCompany).where(rc10.ProjectCompany.company_id==c.id)); session.delete(c); log(session,user,'Entreprise supprimée'); session.commit()
    return {'ok': True}

def status(expiry):
    days = (date.fromisoformat(expiry) - today_fr()).days
    return "expired" if days < 0 else "soon" if days <= 30 else "valid"

def doc_dict(d, company):
    days = (d.expiry - today_fr()).days
    return {'id': d.id, 'company_id': d.company_id, 'company': company, 'kind': d.kind, 'expiry': d.expiry.isoformat(), 'reference': d.reference, 'notes': d.notes, 'days': days, 'status': status(d.expiry.isoformat())}

@app.get('/api/documents')
def documents(user: User = Depends(me), session: Session = Depends(db)):
    rows = session.execute(select(Document, Company.name).join(Company, Document.company_id == Company.id).where(Document.org_id == user.org_id, Company.org_id == user.org_id).order_by(Document.expiry)).all()
    attached = set(session.scalars(select(Attachment.document_id).where(Attachment.org_id == user.org_id)))
    return [dict(doc_dict(d, name), has_pdf=d.id in attached) for d,name in rows]

@app.post('/api/documents', dependencies=[Depends(csrf_guard),Depends(write_access)])
def add_doc(payload: DocIn, user: User = Depends(me), session: Session = Depends(db)):
    c = session.scalar(select(Company).where(Company.id == payload.company_id, Company.org_id == user.org_id))
    if not c: raise HTTPException(404, 'Entreprise introuvable')
    check_quota(user,session,Document)
    d = Document(org_id=user.org_id, **payload.model_dump())
    session.add(d); log(session,user,'Document ajouté'); session.commit()
    return {'id': d.id}

@app.put('/api/documents/{document_id}', dependencies=[Depends(csrf_guard),Depends(write_access)])
def edit_doc(document_id: int, payload: DocIn, user: User = Depends(me), session: Session = Depends(db)):
    release.lock_storage(session)
    d = session.scalar(select(Document).where(Document.id == document_id, Document.org_id == user.org_id))
    c = session.scalar(select(Company).where(Company.id == payload.company_id, Company.org_id == user.org_id))
    if not d or not c: raise HTTPException(404, 'Document ou entreprise introuvable')
    if d.company_id != payload.company_id or d.expiry != payload.expiry or d.kind != payload.kind:
        session.execute(delete(AutoReminder).where(AutoReminder.document_id == d.id, AutoReminder.org_id == user.org_id))
    if d.company_id != payload.company_id or d.expiry != payload.expiry or d.kind != payload.kind:
        session.execute(delete(release.Deposit).where(release.Deposit.document_id==d.id,release.Deposit.org_id==user.org_id))
    for key,value in payload.model_dump().items(): setattr(d,key,value)
    log(session,user,'Document modifié'); session.commit()
    return {'ok': True}

@app.delete('/api/documents/{document_id}', dependencies=[Depends(csrf_guard)])
def delete_doc(document_id: int, user: User = Depends(me), session: Session = Depends(db)):
    release.lock_storage(session)
    d = session.scalar(select(Document).where(Document.id == document_id, Document.org_id == user.org_id))
    if not d: raise HTTPException(404, 'Document introuvable')
    session.execute(delete(Attachment).where(Attachment.document_id == d.id, Attachment.org_id == user.org_id))
    session.execute(delete(Reminder).where(Reminder.document_id == d.id, Reminder.org_id == user.org_id))
    session.execute(delete(AutoReminder).where(AutoReminder.document_id == d.id, AutoReminder.org_id == user.org_id))
    session.execute(delete(release.Deposit).where(release.Deposit.document_id==d.id,release.Deposit.org_id==user.org_id))
    session.execute(delete(ReminderDelivery).where(ReminderDelivery.document_id==d.id,ReminderDelivery.org_id==user.org_id))
    session.delete(d); log(session,user,'Document supprimé'); session.commit()
    return {'ok': True}

@app.get('/api/dashboard')
def dashboard(user: User = Depends(me), session: Session = Depends(db)):
    docs = session.scalars(select(Document).where(Document.org_id == user.org_id)).all()
    return {'companies': session.scalar(select(func.count()).select_from(Company).where(Company.org_id == user.org_id)), 'documents': len(docs), 'expired': sum(d.expiry < today_fr() for d in docs), 'soon': sum(today_fr() <= d.expiry <= today_fr()+timedelta(days=30) for d in docs)}

@app.get('/api/audit')
def audit(user: User = Depends(me), session: Session = Depends(db)):
    return [{'action':a.action,'at':a.created_at.replace(tzinfo=timezone.utc).isoformat()} for a in session.scalars(select(Audit).where(Audit.org_id == user.org_id).order_by(Audit.id.desc()).limit(30))]

@app.get('/api/export.csv')
def export_csv(user: User = Depends(me), session: Session = Depends(db)):
    rows = documents(user,session)
    buf = io.StringIO(); writer = csv.writer(buf)
    writer.writerow(['Entreprise','Document','Référence','Échéance','Jours restants','Statut','Notes'])
    def safe_cell(value):
        if isinstance(value, str) and (value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@'))):
            return "'" + value
        return value
    for d in rows: writer.writerow([safe_cell(d[k]) for k in ('company','kind','reference','expiry','days','status','notes')])
    return Response('\ufeff'+buf.getvalue(), media_type='text/csv; charset=utf-8', headers={'Content-Disposition':'attachment; filename="opera-export.csv"'})


def checked_pdf(data,mode):
    if not _pdf_requests.acquire(blocking=False): raise HTTPException(503,'Analyse occupée, réessayez dans un instant')
    try:
        try: return process_pdf(data,mode)
        except ValueError as exc: raise HTTPException(422,str(exc)) from exc
        except RuntimeError as exc: raise HTTPException(503,str(exc)) from exc
    finally: _pdf_requests.release()

@app.post('/api/pdf/analyze', dependencies=[Depends(csrf_guard),Depends(write_access)])
def pdf_analysis(request: Request, file: UploadFile = File(...), user: User = Depends(me)):
    rate_limit(request, 'pdf', 20)
    return checked_pdf(file.file.read(MAX_BYTES+1),'analyze')

@app.post('/api/documents/upload', dependencies=[Depends(csrf_guard),Depends(write_access)])
def upload_document(request: Request, file: UploadFile = File(...), company_id: int = Form(...), kind: str = Form(..., min_length=2,max_length=150), expiry: date = Form(...), reference: str = Form('',max_length=200), notes: str = Form('',max_length=500), user: User = Depends(me), session: Session = Depends(db)):
    c = session.scalar(select(Company).where(Company.id == company_id, Company.org_id == user.org_id))
    if not c: raise HTTPException(404, 'Entreprise introuvable')
    rate_limit(request,'pdf',20)
    data = file.file.read(MAX_BYTES+1)
    checked_pdf(data,'validate')
    if engine.dialect.name == 'postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(726381)'))
    used = session.scalar(select(func.coalesce(func.sum(func.length(Attachment.data)),0)).where(Attachment.org_id == user.org_id))
    total = session.scalar(select(func.coalesce(func.sum(func.length(Attachment.data)),0)))
    if used + release.pending_storage(session,user.org_id) + len(data) > 50*1024*1024 or total + release.pending_storage(session) + len(data) > 400*1024*1024:
        raise HTTPException(409, 'Quota de stockage pilote atteint')
    count = session.scalar(select(func.count()).select_from(Attachment).where(Attachment.org_id == user.org_id))
    if count >= 100: raise HTTPException(409, 'Limite pilote : 100 PDF par organisation')
    check_quota(user,session,Document)
    d = Document(org_id=user.org_id,company_id=company_id,kind=kind,expiry=expiry,reference=reference,notes=notes)
    session.add(d); session.flush()
    filename = (file.filename or 'document.pdf').replace('\\','/').split('/')[-1][:170]
    if not filename.lower().endswith('.pdf'): filename += '.pdf'
    session.add(Attachment(document_id=d.id,org_id=user.org_id,filename=filename,data=data))
    log(session,user,'PDF enregistré'); session.commit()
    return {'id':d.id}

@app.get('/api/documents/{document_id}/pdf')
def download_pdf(document_id: int, user: User = Depends(me), session: Session = Depends(db)):
    a = session.scalar(select(Attachment).join(Document, Attachment.document_id == Document.id).where(Attachment.document_id == document_id, Attachment.org_id == user.org_id, Document.org_id == user.org_id))
    if not a: raise HTTPException(404, 'PDF introuvable')
    return Response(a.data, media_type='application/octet-stream', headers={'Content-Disposition':"attachment; filename=\"document.pdf\"; filename*=UTF-8''"+quote(a.filename,safe='')})


class SettingsIn(BaseModel):
    organization: str = Field(min_length=2,max_length=150)
class PasswordIn(BaseModel):
    current: str = Field(max_length=128)
    new: str = Field(min_length=12,max_length=128)

@app.put('/api/settings', dependencies=[Depends(csrf_guard)])
def settings(payload: SettingsIn, user: User = Depends(me), session: Session = Depends(db)):
    org = session.get(Organization, user.org_id)
    if len(payload.organization.strip()) < 2: raise HTTPException(422,'Nom invalide')
    org.name = payload.organization.strip()
    log(session,user,'Paramètres modifiés'); session.commit()
    return {'ok':True}

@app.post('/api/password', dependencies=[Depends(csrf_guard)])
def password(payload: PasswordIn, request: Request, response: Response, user: User = Depends(me), session: Session = Depends(db)):
    rate_limit(request,'password',5)
    session.refresh(user, with_for_update=True)
    if not verify_password(payload.current,user.password_hash): raise HTTPException(400,'Mot de passe actuel incorrect')
    user.password_hash = hasher.hash(payload.new)
    session.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    session.execute(delete(account_links.AccountLink).where(
        account_links.AccountLink.user_id == user.id,
    ))
    log(session,user,'Mot de passe modifié'); session.commit()
    response.delete_cookie('opera_session',path='/')
    return {'ok':True}

@app.put('/api/companies/{company_id}', dependencies=[Depends(csrf_guard),Depends(write_access)])
def edit_company(company_id:int,payload:CompanyIn,user:User=Depends(me),session:Session=Depends(db)):
    c=session.scalar(select(Company).where(Company.id==company_id,Company.org_id==user.org_id))
    if not c: raise HTTPException(404,'Entreprise introuvable')
    if c.email != payload.email:
        session.execute(delete(AutoReminder).where(AutoReminder.org_id==user.org_id, AutoReminder.document_id.in_(select(Document.id).where(Document.company_id==c.id,Document.org_id==user.org_id))))
    for k,v in payload.model_dump().items(): setattr(c,k,v)
    log(session,user,'Entreprise modifiée'); session.commit()
    return {'ok':True}

@app.get('/api/reminders')
def reminders(user:User=Depends(me),session:Session=Depends(db)):
    rows=session.execute(select(Reminder.document_id,func.max(Reminder.created_at)).where(Reminder.org_id==user.org_id).group_by(Reminder.document_id)).all()
    return {str(i):dt.replace(tzinfo=timezone.utc).isoformat() for i,dt in rows}

@app.post('/api/reminders/{document_id}', dependencies=[Depends(csrf_guard),Depends(write_access)])
def reminder(document_id:int,user:User=Depends(me),session:Session=Depends(db)):
    d=session.scalar(select(Document).where(Document.id==document_id,Document.org_id==user.org_id))
    if not d: raise HTTPException(404,'Document introuvable')
    session.add(Reminder(org_id=user.org_id,document_id=d.id))
    log(session,user,'Relance déclarée envoyée'); session.commit()
    return {'ok':True}

# Optional integrations. The pilot never activates real payments by default.
from . import integrations as integrations
import hmac
import json
from fastapi import Header

class Billing(Base):
    __tablename__='billing_accounts'
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'),primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(100),unique=True)
    subscription_id: Mapped[str] = mapped_column(String(100),default='')
    state: Mapped[str] = mapped_column(String(30),default='none')

class BillingPlan(Base):
    __tablename__='billing_plans'
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'),primary_key=True)
    plan: Mapped[str] = mapped_column(String(40),default='')

class BillingDetails(Base):
    __tablename__='billing_details'
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'),primary_key=True)
    ends_at: Mapped[str] = mapped_column(String(40),default='')
    cancel_pending: Mapped[int] = mapped_column(Integer,default=0)

class StripeReceipt(Base):
    """Minimal live-only projection of authoritative Stripe charges, not accounting records."""
    __tablename__ = 'stripe_live_receipts'
    charge_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    captured_cents: Mapped[int] = mapped_column(Integer)
    refunded_cents: Mapped[int] = mapped_column(Integer)

class Trial(Base):
    __tablename__='workspace_trials'
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'),primary_key=True)
    ends_at: Mapped[date] = mapped_column(Date)

class AutoReminder(Base):
    __tablename__='auto_reminders'
    document_id: Mapped[int] = mapped_column(ForeignKey('documents.id',ondelete='CASCADE'),primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'),index=True)
    last_expiry: Mapped[str] = mapped_column(String(10),default='')
    last_stage: Mapped[int] = mapped_column(Integer,default=0)


class ReminderDelivery(Base):
    __tablename__ = 'commercial_reminder_deliveries'
    document_id: Mapped[int] = mapped_column(ForeignKey('documents.id', ondelete='CASCADE'), primary_key=True)
    expiry: Mapped[date] = mapped_column(Date, primary_key=True)
    stage: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey('organizations.id'), index=True)
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime)


def commercial_reminder_access(user, session):
    allowed = {x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS', '').split(',') if x.strip()}
    return (integrations.commercial_reminders_ready()
            and (user.email in allowed or os.getenv('OPERA_REMINDERS_ALL_VERIFIED') == '1')
            and account_links.verified(session, user)
            and access_info(user, session)[0] in ('trial', 'professional', 'business'))


@app.get('/api/capabilities')
def capabilities(user:User=Depends(me),session:Session=Depends(db)):
    from .ocr_tools import available
    b=session.get(Billing,user.org_id)
    plan=session.get(BillingPlan,user.org_id)
    details=session.get(BillingDetails,user.org_id)
    tier,trial_until=access_info(user,session)
    return {'generative':bool(integrations.ai_config()) and tier in ('trial','professional','business'),'tier':tier,'company_limit':LIMITS[tier][0],'document_limit':LIMITS[tier][1],'cancel_pending':bool(details and details.cancel_pending),'ends_at':details.ends_at if details else '', 'trial_until':trial_until or '', 'plan':plan.plan if plan and b and b.state in ('active','trialing') else '', 'ocr':available(),'email':(deployment_mode() == 'demo' and integrations.mail_ready() and user.email in {x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS','').split(',')}) or commercial_reminder_access(user,session),'email_test':deployment_mode() == 'demo' and integrations.brevo_ready() and user.email in {x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS','').split(',')},'billing':integrations.billing_ready(),'billing_email_verified':account_links.verified(session,user),'subscription':b.state if b else 'none','billing_test':not integrations.live_billing()}

def stripe_hosted_url(result, customer, host, checkout=False):
    from urllib.parse import urlsplit
    url = result.get('url', '')
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != host or not parsed.path:
        raise HTTPException(502, 'Adresse Stripe non reconnue')
    if integrations.live_billing():
        if result.get('livemode') is not True or result.get('customer') != customer:
            raise HTTPException(502, 'Session Stripe non reconnue')
        if checkout and (result.get('mode') != 'subscription' or result.get('status') != 'open'):
            raise HTTPException(502, 'Session de paiement non reconnue')
    return url


@app.post('/api/billing/checkout',dependencies=[Depends(csrf_guard)])
def checkout(request:Request,plan:str='essential_monthly',user:User=Depends(me),session:Session=Depends(db)):
    rate_limit(request,'checkout',5)
    if not integrations.billing_ready(): raise HTTPException(503,'Paiement non configuré')
    if integrations.live_billing() and not account_links.verified(session, user):
        raise HTTPException(403, 'Vérifiez votre adresse e-mail avant de souscrire.')
    base=os.environ['PUBLIC_URL'].rstrip('/')
    if not base.startswith('https://'): raise HTTPException(503,'URL publique HTTPS requise')
    if plan not in integrations.PLANS: raise HTTPException(422,'Offre inconnue')
    try:
        price_id=integrations.checked_price(plan)
        # Serialize checkout creation per organization in PostgreSQL.
        if engine.dialect.name=='postgresql': session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'),{'org':user.org_id})
        b=session.get(Billing,user.org_id)
        if not b:
            customer_data = {'email': user.email, 'metadata[org_id]': str(user.org_id)}
            if integrations.live_billing():
                identity = hashlib.sha256(f'{SECRET_KEY}:stripe-live:{user.org_id}'.encode()).hexdigest()
                customer = integrations.stripe_request('customers', customer_data, idempotency_key=identity)
                if customer.get('livemode') is not True:
                    raise HTTPException(502, 'Client Stripe incompatible.')
            else:
                customer = integrations.stripe_request('customers', customer_data)
            b=Billing(org_id=user.org_id,customer_id=customer['id']);session.add(b);session.flush()
            if integrations.live_billing():
                # Keep the association even if checkout creation times out.
                org_id = user.org_id
                session.commit()
                if engine.dialect.name == 'postgresql':
                    session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'), {'org': org_id})
                b = session.get(Billing, org_id, populate_existing=True)
        if b.state in ('active','trialing','past_due','unpaid','incomplete','paused'): raise HTTPException(409,'Gérez votre abonnement existant')
        subscriptions=integrations.stripe_request('subscriptions?customer='+quote(b.customer_id,safe='')+'&status=all&limit=100')
        if subscriptions.get('has_more') or any(x.get('status') in ('active','trialing','past_due','unpaid','incomplete','paused') for x in subscriptions.get('data',[])): raise HTTPException(409,'Gérez votre abonnement existant')
        existing=integrations.stripe_request('checkout/sessions?customer='+quote(b.customer_id,safe='')+'&status=open&limit=100')
        open_sessions = existing.get('data', [])
        if open_sessions or existing.get('has_more'):
            if integrations.live_billing() and len(open_sessions)==1 and not existing.get('has_more') and (open_sessions[0].get('metadata') or {}).get('opera_plan')==plan:
                return {'url':stripe_hosted_url(open_sessions[0], b.customer_id, 'checkout.stripe.com', checkout=True)}
            raise HTTPException(409,'Un paiement est déjà en cours. Reprenez la formule sélectionnée précédemment ou attendez son expiration.')
        payload={'mode':'subscription','customer':b.customer_id,'line_items[0][price]':price_id,'line_items[0][quantity]':'1','success_url':base+'/?payment=returned','cancel_url':base+'/?payment=cancelled'}
        if integrations.live_billing():
            payload.update({'metadata[opera_plan]':plan,'client_reference_id':str(user.org_id),
                            'subscription_data[metadata][opera_org_id]':str(user.org_id), 'locale':'fr'})
        result=integrations.stripe_request('checkout/sessions',payload)
        url=stripe_hosted_url(result,b.customer_id,'checkout.stripe.com',checkout=True)
        session.commit()
        return {'url':url}
    except HTTPException: raise
    except Exception: raise HTTPException(502,'Service de paiement indisponible')

@app.post('/api/billing/portal',dependencies=[Depends(csrf_guard)])
def billing_portal(user:User=Depends(me),session:Session=Depends(db)):
    b=session.get(Billing,user.org_id)
    if os.getenv('STRIPE_SECRET_KEY','').startswith('sk_live_') and not integrations.billing_ready():
        raise HTTPException(403,'Paiement réel désactivé')
    if not integrations.billing_ready() or not b: raise HTTPException(404,'Aucun compte de facturation')
    try:
        result = integrations.stripe_request('billing_portal/sessions',{'customer':b.customer_id,'return_url':os.environ['PUBLIC_URL'].rstrip('/')+'/','locale':'fr'})
        return {'url':stripe_hosted_url(result,b.customer_id,'billing.stripe.com')}
    except HTTPException: raise
    except Exception: raise HTTPException(502,'Portail indisponible')

def sync_billing(session,b,current):
    items=current.get('items',{}).get('data',[])
    price_id=items[0].get('price',{}).get('id') if len(items)==1 and items[0].get('quantity',1)==1 else None
    plan=next((k for k,v in integrations.billing_prices().items() if v[0]==price_id),'')
    if plan and integrations.live_billing():
        price = items[0]['price']
        _, amount, interval = integrations.billing_prices()[plan]
        recurring = price.get('recurring') or {}
        if (price.get('livemode') is not True or price.get('unit_amount') != amount
                or price.get('currency') != 'eur' or recurring.get('interval') != interval
                or recurring.get('interval_count') != 1):
            plan = ''
    record=session.get(BillingPlan,b.org_id)
    if not record: record=BillingPlan(org_id=b.org_id);session.add(record)
    record.plan=plan
    detail=session.get(BillingDetails,b.org_id)
    if not detail: detail=BillingDetails(org_id=b.org_id);session.add(detail)
    detail.cancel_pending=int(bool(current.get('cancel_at_period_end') or current.get('cancel_at')))
    stamp=current.get('cancel_at') or current.get('current_period_end') or (items[0].get('current_period_end') if items else None)
    detail.ends_at=datetime.fromtimestamp(stamp,timezone.utc).isoformat() if isinstance(stamp,(int,float)) else ''
    b.subscription_id=current['id'];b.state=current['status'] if plan or current['status'] not in ('active','trialing') else 'unrecognized';session.commit()

@app.post('/api/billing/manage',dependencies=[Depends(csrf_guard)])
def manage_billing(request:Request, action:str, plan:str='', user:User=Depends(me),session:Session=Depends(db)):
    rate_limit(request,'billing-manage',10)
    if not integrations.billing_ready(): raise HTTPException(503,'Facturation indisponible')
    if action not in ('sync','cancel','resume','change'): raise HTTPException(422,'Action inconnue')
    if engine.dialect.name=='postgresql': session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'),{'org':user.org_id})
    b=session.get(Billing,user.org_id)
    if not b or not b.subscription_id: raise HTTPException(404,'Aucun abonnement associé')
    path='subscriptions/'+quote(b.subscription_id,safe='')
    def verify(obj):
        if obj.get('id')!=b.subscription_id or obj.get('customer')!=b.customer_id or obj.get('livemode') is not integrations.live_billing(): raise HTTPException(409,'Abonnement Stripe non reconnu')
    try:
        current=integrations.stripe_request(path);verify(current)
        if action!='sync':
            if current.get('status') not in ('active','trialing'): raise HTTPException(409,'Abonnement non actif')
            if action=='change':
                if plan not in integrations.PLANS: raise HTTPException(422,'Formule inconnue')
                items=current.get('items',{}).get('data',[])
                if len(items)!=1 or not items[0].get('id') or items[0].get('quantity',1)!=1: raise HTTPException(409,'Abonnement non compatible')
                price_id = integrations.checked_price(plan)
                if integrations.live_billing():
                    if current.get('cancel_at_period_end') or current.get('cancel_at'):
                        raise HTTPException(409, 'Réactivez le renouvellement avant de changer de formule.')
                    if items[0].get('price', {}).get('id') == price_id:
                        return {'ok':True,'cancel_pending':False}
                    base = os.environ['PUBLIC_URL'].rstrip('/')
                    # In Live, show Stripe's real price/proration and require the
                    # customer's confirmation before changing paid entitlements.
                    result = integrations.stripe_request('billing_portal/sessions', {
                        'customer': b.customer_id, 'return_url': base+'/', 'locale':'fr',
                        'flow_data[type]':'subscription_update_confirm',
                        'flow_data[subscription_update_confirm][subscription]': b.subscription_id,
                        'flow_data[subscription_update_confirm][items][0][id]':items[0]['id'],
                        'flow_data[subscription_update_confirm][items][0][price]':price_id,
                        'flow_data[subscription_update_confirm][items][0][quantity]':'1',
                        'flow_data[after_completion][type]':'redirect',
                        'flow_data[after_completion][redirect][return_url]':base+'/?payment=returned',
                    })
                    return {'url':stripe_hosted_url(result,b.customer_id,'billing.stripe.com')}
                data={'items[0][id]':items[0]['id'],'items[0][price]':price_id,'proration_behavior':'none'}
            elif action=='cancel': data={'cancel_at_period_end':'true'}
            else: data={'cancel_at_period_end':'false'}
            current=integrations.stripe_request(path,data);verify(current)
        sync_billing(session,b,current)
        return {'ok':True,'cancel_pending':bool(current.get('cancel_at_period_end') or current.get('cancel_at'))}
    except HTTPException: raise
    except Exception: raise HTTPException(502,'Stripe indisponible ou environnement incorrect. Actualisez le statut avant de réessayer.')

@app.post('/webhooks/stripe')
async def stripe_webhook(request: Request):
    if deployment_mode() != 'demo' and not integrations.billing_ready():
        raise HTTPException(403, 'Paiement désactivé')
    if deployment_mode() == 'demo' and os.getenv('STRIPE_SECRET_KEY','').startswith('sk_live_'):
        raise HTTPException(403, 'Paiement réel désactivé')
    secret=os.getenv('STRIPE_WEBHOOK_SECRET',''); body=await request.body()
    if not secret or not integrations.valid_stripe_signature(body,request.headers.get('stripe-signature',''),secret): raise HTTPException(400,'Signature invalide')
    try: event=json.loads(body); obj=event['data']['object']
    except (ValueError,KeyError,TypeError): raise HTTPException(400,'Événement invalide')
    if not isinstance(event, dict) or not isinstance(obj, dict):
        raise HTTPException(400, 'Événement invalide')
    if (integrations.live_billing() and event.get('livemode') is not True
            or not integrations.live_billing() and event.get('livemode') is True):
        raise HTTPException(400, 'Événement Stripe émis dans un autre environnement')
    if event.get('type') in ('customer.subscription.created', 'customer.subscription.updated', 'customer.subscription.deleted'):
        subscription_id = obj.get('id')
        customer_id = obj.get('customer')
        if not isinstance(subscription_id, str) or not re.fullmatch(r'sub_[A-Za-z0-9_]+', subscription_id):
            raise HTTPException(400, 'Abonnement invalide')
        if not isinstance(customer_id, str) or not re.fullmatch(r'cus_[A-Za-z0-9_]+', customer_id):
            raise HTTPException(400, 'Client Stripe invalide')
        await run_in_threadpool(sync_subscription_event, subscription_id, customer_id)
    elif integrations.live_billing() and event.get('type') in ('charge.succeeded', 'charge.captured', 'charge.refunded', 'charge.updated'):
        charge_id = obj.get('id')
        customer_id = obj.get('customer')
        if customer_id is None:
            return {'received': True}
        if not isinstance(charge_id, str) or not re.fullmatch(r'ch_[A-Za-z0-9_]+', charge_id):
            raise HTTPException(400, 'Paiement invalide')
        if not isinstance(customer_id, str) or not re.fullmatch(r'cus_[A-Za-z0-9_]+', customer_id):
            raise HTTPException(400, 'Client Stripe invalide')
        await run_in_threadpool(sync_live_charge, charge_id, customer_id)
    return {'received': True}


def sync_live_charge(charge_id: str, customer_id: str):
    # Never use the amount in an event or record a sandbox payment. Re-read Stripe
    # under the per-organization lock so replay and out-of-order events are safe.
    if not integrations.live_billing() or not integrations.billing_ready():
        return
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    with SessionLocal.begin() as session:
        account = session.scalar(select(Billing).where(Billing.customer_id == customer_id))
        if not account:
            return
        if engine.dialect.name == 'postgresql':
            session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'), {'org': account.org_id})
            session.refresh(account)
        try:
            charge = integrations.stripe_request('charges/' + charge_id)
        except Exception as exc:
            raise HTTPException(502, 'Vérification Stripe indisponible') from exc
        if (charge.get('id') != charge_id or charge.get('customer') != account.customer_id
                or charge.get('livemode') is not True or charge.get('currency') != 'eur'):
            raise HTTPException(409, 'Paiement Stripe non reconnu')
        if charge.get('status') != 'succeeded' or charge.get('paid') is not True or charge.get('captured') is not True:
            return
        captured, refunded, stamp = (charge.get(k) for k in ('amount_captured', 'amount_refunded', 'created'))
        if (any(type(v) is not int for v in (captured, refunded, stamp))
                or not 0 <= refunded <= captured <= 99999999):
            raise HTTPException(409, 'Montant Stripe non reconnu')
        try:
            created = datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError) as exc:
            raise HTTPException(409, 'Date Stripe non reconnue') from exc
        existing = session.get(StripeReceipt, charge_id)
        if existing and existing.org_id != account.org_id:
            raise HTTPException(409, 'Paiement déjà associé à un autre compte')
        insert = pg_insert if engine.dialect.name == 'postgresql' else sqlite_insert
        statement = insert(StripeReceipt).values(charge_id=charge_id, org_id=account.org_id,
            created_at=created, captured_cents=captured, refunded_cents=refunded)
        session.execute(statement.on_conflict_do_update(index_elements=['charge_id'],
            set_={'captured_cents': captured, 'refunded_cents': refunded},
            where=StripeReceipt.org_id == account.org_id))


def sync_subscription_event(subscription_id: str, customer_id: str):
    with SessionLocal() as session:
        b=session.scalar(select(Billing).where(Billing.customer_id==customer_id))
        if b:
            if engine.dialect.name=='postgresql':
                session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'),{'org':b.org_id});session.refresh(b)
            # Fetch current Stripe state to avoid replay/out-of-order stale updates.
            try: current=integrations.stripe_request('subscriptions/'+subscription_id)
            except Exception: raise HTTPException(502,'Vérification Stripe indisponible')
            if current.get('id') == subscription_id and current.get('customer') == b.customer_id and current.get('livemode') is integrations.live_billing():
                # An old cancelled subscription must not overwrite a different active one.
                if b.subscription_id and b.subscription_id != current['id'] and b.state in ('active','trialing','past_due','unpaid','incomplete','paused'):
                    return
                sync_billing(session,b,current)

@app.post('/api/auto-reminders/test',dependencies=[Depends(csrf_guard),Depends(write_access)])
def test_reminder_mail(request:Request,user:User=Depends(me)):
    if deployment_mode() != 'demo':
        raise HTTPException(403, 'Envoi de test indisponible sur cet espace')
    if not integrations.brevo_ready() or user.email not in {x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS','').split(',') if x.strip()}: raise HTTPException(403,'Test de messagerie non autorisé')
    rate_limit(request,'test_email',2)
    try:
        integrations.send_mail(os.environ['BREVO_SENDER_EMAIL'],'OPERA AI — Test de messagerie','Bonjour, ceci est un message de test OPERA AI. Aucun document ni donnée client n’a été transmis.')
    except Exception: raise HTTPException(502,'Envoi de test indisponible. Vérifiez la configuration Brevo.')
    return {'ok':True}

@app.get('/api/auto-reminders')
def auto_list(user:User=Depends(me),session:Session=Depends(db)):
    return list(session.scalars(select(AutoReminder.document_id).where(AutoReminder.org_id==user.org_id)))

@app.put('/api/auto-reminders/{document_id}',dependencies=[Depends(csrf_guard),Depends(write_access)])
def auto_enable(document_id:int,user:User=Depends(me),session:Session=Depends(db)):
    if deployment_mode() == 'demo':
        if not integrations.mail_ready() or user.email not in {x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS','').split(',')}: raise HTTPException(503,'Envoi automatique non activé pour ce compte')
    elif not commercial_reminder_access(user, session):
        raise HTTPException(503, 'Relances automatiques indisponibles ou non autorisées pour ce compte')
    if access_info(user,session)[0] not in ('trial','professional','business'): raise HTTPException(403,'Relances automatiques : formule Professional ou Business')
    d=session.scalar(select(Document).where(Document.id==document_id,Document.org_id==user.org_id))
    if not d: raise HTTPException(404,'Document introuvable')
    c=session.get(Company,d.company_id)
    if not c or c.org_id!=user.org_id or not c.email or '@' not in c.email: raise HTTPException(422,'Adresse de contact requise')
    if deployment_mode() != 'demo' and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', c.email): raise HTTPException(422,'Adresse de contact invalide')
    if not session.get(AutoReminder,d.id): session.add(AutoReminder(document_id=d.id,org_id=user.org_id));session.commit()
    return {'ok':True}

@app.delete('/api/auto-reminders/{document_id}',dependencies=[Depends(csrf_guard)])
def auto_disable(document_id:int,user:User=Depends(me),session:Session=Depends(db)):
    session.execute(delete(AutoReminder).where(AutoReminder.document_id==document_id,AutoReminder.org_id==user.org_id));session.commit();return {'ok':True}

@app.get('/api/auto-reminders/deliveries')
def reminder_deliveries(user: User = Depends(me), session: Session = Depends(db)):
    rows = session.execute(select(ReminderDelivery, Document.kind, Company.name)
        .join(Document, Document.id == ReminderDelivery.document_id)
        .join(Company, Company.id == Document.company_id)
        .where(ReminderDelivery.org_id == user.org_id, Document.org_id == user.org_id,
               Company.org_id == user.org_id).order_by(ReminderDelivery.created_at.desc()).limit(30)).all()
    return [{'document_id': r.document_id, 'kind': kind, 'company': name,
             'expiry': r.expiry.isoformat(), 'stage': r.stage, 'state': r.state,
             'at': r.created_at.isoformat()} for r,kind,name in rows]


_commercial_job_lock = Lock()


def process_commercial_reminder(document_id):
    # Durable claim before the provider call. If the process crashes or the
    # response is ambiguous, never retry this stage automatically.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    with SessionLocal.begin() as s:
        rule = s.get(AutoReminder, document_id, with_for_update=True)
        if not rule:
            return None
        d = s.get(Document, document_id)
        if not d or d.org_id != rule.org_id:
            return None
        c = s.get(Company, d.company_id)
        owner = s.scalar(select(User).where(User.org_id == d.org_id).order_by(User.id))
        if not c or c.org_id != d.org_id or not owner or not commercial_reminder_access(owner,s):
            return None
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', c.email or ''):
            return None
        days = (d.expiry-today_fr()).days
        stage = 3 if days<0 else 2 if days<=7 else 1 if days<=30 else 0
        if not stage:
            return None
        if s.scalar(select(ReminderDelivery.document_id).where(ReminderDelivery.document_id==d.id,
                ReminderDelivery.expiry==d.expiry, ReminderDelivery.stage>=stage).limit(1)) is not None:
            return None
        identity = (d.id, d.expiry, stage)
        org_id = d.org_id
        draft = release.reminder_draft(s, org_id, d, c)
        insert = pg_insert if engine.dialect.name == 'postgresql' else sqlite_insert
        statement = insert(ReminderDelivery).values(document_id=d.id,expiry=d.expiry,stage=stage,
            org_id=org_id,state='sending',created_at=datetime.now(timezone.utc).replace(tzinfo=None))
        if s.scalar(statement.on_conflict_do_nothing(index_elements=['document_id','expiry','stage'])
                .returning(ReminderDelivery.document_id)) is None:
            return None
    result = 'uncertain'
    try:
        integrations.send_commercial_reminder(draft['email'], draft['subject'], draft['body'])
        result = 'accepted'
    except Exception:
        logging.getLogger('opera.reminders').warning('commercial_delivery_unconfirmed')
    with SessionLocal.begin() as s:
        receipt = s.get(ReminderDelivery, identity)
        if receipt and receipt.org_id == org_id:
            receipt.state = result
            doc = s.get(Document, document_id)
            if result == 'accepted' and doc and doc.org_id == org_id:
                s.add(Reminder(org_id=org_id,document_id=document_id))
                rule = s.get(AutoReminder,document_id)
                if rule and rule.org_id==org_id and doc.expiry==identity[1]:
                    rule.last_expiry=identity[1].isoformat(); rule.last_stage=identity[2]
    return result


def commercial_reminder_batch():
    from sqlalchemy import case, exists
    today = today_fr()
    stage = case((Document.expiry < today, 3), (Document.expiry <= today+timedelta(days=7), 2), else_=1)
    with SessionLocal() as s:
        already_claimed = exists(select(ReminderDelivery.document_id).where(
            ReminderDelivery.document_id==Document.id, ReminderDelivery.expiry==Document.expiry,
            ReminderDelivery.stage>=stage))
        candidates = list(s.scalars(select(Document.id).join(AutoReminder,AutoReminder.document_id==Document.id)
            .where(AutoReminder.org_id==Document.org_id,Document.expiry<=today+timedelta(days=30),~already_claimed)
            .order_by(Document.expiry,Document.id).limit(250)))
    sent=failed=0
    for document_id in candidates:
        if sent+failed >= 10:
            break
        result=process_commercial_reminder(document_id)
        if result == 'accepted': sent+=1
        elif result == 'uncertain': failed+=1
    return {'sent':sent,'failed':failed}


def run_commercial_reminders(x_job_secret):
    if not integrations.commercial_reminders_ready():
        raise HTTPException(503, 'Relances automatiques indisponibles sur cet espace')
    if not hmac.compare_digest(os.environ['REMINDER_JOB_SECRET'],x_job_secret):
        raise HTTPException(403, 'Non autorisé')
    if engine.dialect.name == 'postgresql':
        # Session-level advisory lock on a dedicated connection survives the
        # individual durable claim commits; release before pooling it again.
        with engine.connect() as conn:
            locked=conn.scalar(text('SELECT pg_try_advisory_lock(726382)'));conn.commit()
            if not locked: return {'sent':0,'busy':True}
            try:
                return commercial_reminder_batch()
            finally:
                try:
                    conn.execute(text('SELECT pg_advisory_unlock(726382)'));conn.commit()
                except Exception:
                    conn.invalidate()
    if not _commercial_job_lock.acquire(blocking=False):
        return {'sent':0,'busy':True}
    try:
        return commercial_reminder_batch()
    finally:
        _commercial_job_lock.release()


@app.post('/jobs/reminders')
def run_reminders(x_job_secret:str=Header(default=''),session:Session=Depends(db)):
    if deployment_mode() == 'commercial':
        return run_commercial_reminders(x_job_secret)
    if deployment_mode() != 'demo':
        raise HTTPException(503, 'Relances automatiques indisponibles sur cet espace')
    secret=os.getenv('REMINDER_JOB_SECRET','')
    if not integrations.mail_ready() or len(secret)<32 or not hmac.compare_digest(secret,x_job_secret): raise HTTPException(403,'Non autorisé')
    # One transaction per batch, advisory lock prevents overlapping jobs on PostgreSQL.
    if engine.dialect.name=='postgresql':
        if not session.scalar(text('SELECT pg_try_advisory_xact_lock(726382)')): return {'sent':0,'busy':True}
    allowed={x.strip().lower() for x in os.getenv('REMINDER_ALLOWED_ACCOUNTS','').split(',') if x.strip()}
    eligible=select(User.org_id).where(User.email.in_(allowed))
    rows=session.execute(select(AutoReminder,Document,Company).join(Document,AutoReminder.document_id==Document.id).join(Company,Document.company_id==Company.id).where(AutoReminder.org_id==Document.org_id,Company.org_id==Document.org_id,Document.org_id.in_(eligible),Document.expiry<=today_fr()+timedelta(days=30)).order_by(Document.expiry)).all()
    sent=0;failed=0
    for rule,d,c in rows:
        owner=session.scalar(select(User).where(User.org_id==d.org_id,User.email.in_(allowed)))
        if not owner or access_info(owner,session)[0] not in ('trial','professional','business'):continue
        days=(d.expiry-today_fr()).days; stage=3 if days<0 else 2 if days<=7 else 1 if days<=30 else 0
        if not stage or not c.email or (rule.last_expiry==d.expiry.isoformat() and rule.last_stage>=stage):continue
        if sent+failed>=10:break
        try:
            draft=release.reminder_draft(session,d.org_id,d,c)
            integrations.send_mail(c.email,draft['subject'],draft['body'])
        except Exception:
            logging.getLogger('opera.reminders').warning('scheduled_delivery_failed')
            failed += 1
            continue
        rule.last_expiry=d.expiry.isoformat();rule.last_stage=stage;session.add(Reminder(org_id=d.org_id,document_id=d.id));sent+=1
    session.commit();return {'sent':sent,'failed':failed}


@app.get('/api/storage')
def storage(user:User=Depends(me),session:Session=Depends(db)):
    count, used=session.execute(select(func.count(),func.coalesce(func.sum(func.length(Attachment.data)),0)).where(Attachment.org_id==user.org_id)).one()
    return {'files':count,'bytes':used+release.pending_storage(session,user.org_id),'max_files':100,'max_bytes':50*1024*1024}

@app.get('/api/workspace-export.json')
def workspace_export(user:User=Depends(me),session:Session=Depends(db)):
    from fastapi.responses import JSONResponse
    org=session.get(Organization,user.org_id)
    data={'organization':org.name,'email':user.email,'companies':companies(user,session),'documents':documents(user,session),'reminders':reminders(user,session),'exported_at':datetime.now(timezone.utc).isoformat()}
    return JSONResponse(data,headers={'Content-Disposition':'attachment; filename="opera-workspace.json"'})


def account_closure_requires_support(user, session):
    org = user.org_id
    return bool(session.get(Billing, org) or session.get(BillingPlan, org) or session.get(BillingDetails, org)
        or session.scalar(select(StripeReceipt.charge_id).where(StripeReceipt.org_id==org).limit(1))
        or session.scalar(select(func.count(User.id)).where(User.org_id==org)) != 1)


class CloseAccountInput(BaseModel):
    password: str = Field(max_length=128)
    confirmation: str = Field(max_length=20)


@app.post('/api/account/close', dependencies=[Depends(csrf_guard)])
def close_account(payload: CloseAccountInput, request: Request, response: Response,
                  user: User = Depends(me), session: Session = Depends(db)):
    rate_limit(request,'account-close',3)
    if payload.confirmation != 'SUPPRIMER':
        raise HTTPException(422,'Saisissez SUPPRIMER pour confirmer.')
    session.refresh(user, with_for_update=True)
    if not verify_password(payload.password,user.password_hash):
        raise HTTPException(400,'Mot de passe actuel incorrect.')
    org = user.org_id
    if engine.dialect.name == 'postgresql':
        # Do not close an organization while a commercial reminder job can send.
        if not session.scalar(text('SELECT pg_try_advisory_xact_lock(726382)')):
            raise HTTPException(409,'Une tâche est en cours. Réessayez plus tard.')
        session.execute(text('SELECT pg_advisory_xact_lock(7831, :org)'), {'org':org})
    release.lock_storage(session)
    if engine.dialect.name == 'postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(726384, :org)'), {'org':org})
    if account_closure_requires_support(user,session):
        raise HTTPException(409,'Un historique de facturation ou plusieurs utilisateurs sont associés à cet espace. Exportez vos données et contactez le support pour la fermeture.')
    # No accounting or payment records are destroyed automatically. All workspace
    # data for an unbilled single-user organization are deleted in one transaction.
    project_ids=select(rc10.Project.id).where(rc10.Project.org_id==org)
    session.execute(delete(rc10.ProjectCompany).where(rc10.ProjectCompany.project_id.in_(project_ids)))
    for table in (rc10.Project,release.Deposit,ReminderDelivery,AutoReminder,Reminder,Attachment,
                  Document,Company,release.ReminderSettings,Trial,Audit,admin.FounderLead):
        session.execute(delete(table).where(table.org_id==org))
    for table in (account_links.AccountLink,account_links.VerifiedAddress,LoginSession):
        session.execute(delete(table).where(table.user_id==user.id))
    session.execute(delete(User).where(User.id==user.id,User.org_id==org))
    session.execute(delete(Organization).where(Organization.id==org))
    session.commit()
    response.delete_cookie('opera_session',path='/')
    return {'ok':True}


@app.get('/api/workspace-export.zip')
def workspace_archive(request: Request, user: User = Depends(me), session: Session = Depends(db)):
    # File names are controlled by the server, not the uploaded file name. Keep
    # the original name in the manifest and preserve the original PDF bytes.
    import tempfile
    import zipfile
    rate_limit(request, 'workspace-export', 3)
    release.lock_storage(session)
    org = session.get(Organization, user.org_id)
    manifest = {'organization': org.name, 'email': user.email,
        'companies': companies(user, session), 'documents': documents(user, session),
        'projects': rc10.projects(user, session), 'reminder_settings': release.reminder_settings(session, user.org_id),
        'reminders': [{'document_id': r.document_id, 'at': r.created_at.isoformat()} for r in session.scalars(
            select(Reminder).where(Reminder.org_id == user.org_id))],
        'audit': [{'action': r.action, 'at': r.created_at.isoformat()} for r in session.scalars(
            select(Audit).where(Audit.org_id == user.org_id).order_by(Audit.id))],
        'exported_at': datetime.now(timezone.utc).isoformat(), 'files': []}
    stream = tempfile.SpooledTemporaryFile(max_size=1024*1024, mode='w+b')
    try:
        with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_STORED) as archive:
            attachments = select(Attachment).join(Document, Document.id == Attachment.document_id).where(
                Attachment.org_id == user.org_id, Document.org_id == user.org_id).execution_options(yield_per=1)
            for a in session.scalars(attachments):
                path = f'documents/{a.document_id}.pdf'
                archive.writestr(path, a.data)
                manifest['files'].append({'path': path, 'document_id': a.document_id, 'original_name': a.filename})
            deposits = select(release.Deposit).join(Document, Document.id == release.Deposit.document_id).where(
                release.Deposit.org_id == user.org_id, Document.org_id == user.org_id,
                release.Deposit.state == 'received').execution_options(yield_per=1)
            for a in session.scalars(deposits):
                if a.data is not None:
                    path = f'depots-a-valider/{a.id}.pdf'
                    archive.writestr(path, a.data)
                    manifest['files'].append({'path': path, 'document_id': a.document_id, 'original_name': a.filename})
            archive.writestr('donnees.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        # Release the storage transaction before transmitting the file.
        session.rollback()
        stream.seek(0)
    except BaseException:
        stream.close()
        raise
    def chunks():
        try:
            while chunk := stream.read(65536):
                yield chunk
        finally:
            stream.close()
    return StreamingResponse(chunks(), media_type='application/zip',
        headers={'Content-Disposition': 'attachment; filename="opera-workspace.zip"'})


@app.put('/api/documents/{document_id}/renew', dependencies=[Depends(csrf_guard),Depends(write_access)])
def renew_pdf(document_id:int, request:Request, file:UploadFile=File(...), expiry:date=Form(...), reference:str=Form('',max_length=200), user:User=Depends(me), session:Session=Depends(db)):
    rate_limit(request,'pdf',20)
    d=session.scalar(select(Document).where(Document.id==document_id,Document.org_id==user.org_id))
    if not d: raise HTTPException(404,'Document introuvable')
    data=file.file.read(MAX_BYTES+1); checked_pdf(data,'validate')
    if engine.dialect.name=='postgresql': session.execute(text('SELECT pg_advisory_xact_lock(726381)'))
    a=session.scalar(select(Attachment).where(Attachment.document_id==d.id,Attachment.org_id==user.org_id))
    old=len(a.data) if a else 0
    used=session.scalar(select(func.coalesce(func.sum(func.length(Attachment.data)),0)).where(Attachment.org_id==user.org_id))
    total=session.scalar(select(func.coalesce(func.sum(func.length(Attachment.data)),0)))
    count=session.scalar(select(func.count()).select_from(Attachment).where(Attachment.org_id==user.org_id))
    if used+release.pending_storage(session,user.org_id)-old+len(data)>50*1024*1024 or total+release.pending_storage(session)-old+len(data)>400*1024*1024 or (not a and count>=100): raise HTTPException(409,'Quota de stockage pilote atteint')
    filename=(file.filename or 'document.pdf').replace(chr(92),'/').split('/')[-1][:170]
    if not filename.lower().endswith('.pdf'): filename+='.pdf'
    if a: a.data=data; a.filename=filename
    else: session.add(Attachment(document_id=d.id,org_id=user.org_id,filename=filename,data=data))
    session.execute(delete(release.Deposit).where(release.Deposit.document_id==d.id,release.Deposit.org_id==user.org_id))
    d.expiry=expiry; d.reference=reference
    # Re-confirm permission after a renewal; old PDF is replaced, not archived.
    session.execute(delete(AutoReminder).where(AutoReminder.document_id==d.id,AutoReminder.org_id==user.org_id))
    session.execute(delete(Reminder).where(Reminder.document_id==d.id,Reminder.org_id==user.org_id))
    log(session,user,'Document renouvelé · PDF remplacé');session.commit()
    return {'ok':True}

@app.get('/api/calendar.ics')
def calendar_export(user:User=Depends(me),session:Session=Depends(db)):
    def escape_ics(v):
        return str(v).replace(chr(92),chr(92)*2).replace('\r\n','\n').replace('\r','\n').replace('\n',chr(92)+'n').replace(';',chr(92)+';').replace(',',chr(92)+',')
    def fold(line):
        parts=[]; part=''
        for c in line:
            if len((part+c).encode('utf-8'))>75: parts.append(part);part=' '
            part+=c
        parts.append(part);return '\r\n'.join(parts)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//OPERA AI//Echeances//FR','CALSCALE:GREGORIAN']
    for d in documents(user,session):
        day=date.fromisoformat(d['expiry'])
        if day==date.max: continue
        lines.extend(['BEGIN:VEVENT',f'UID:opera-{user.org_id}-{d["id"]}@opera-local',f'DTSTAMP:{stamp}',f'DTSTART;VALUE=DATE:{day:%Y%m%d}',f'DTEND;VALUE=DATE:{day+timedelta(days=1):%Y%m%d}','SUMMARY:'+escape_ics(d['kind']+' - '+d['company']),'BEGIN:VALARM','ACTION:DISPLAY','TRIGGER:-P7D','DESCRIPTION:Renouvellement documentaire','END:VALARM','END:VEVENT'])
    lines.append('END:VCALENDAR')
    return Response('\r\n'.join(map(fold,lines))+'\r\n',media_type='text/calendar',headers={'Content-Disposition':'attachment; filename="opera-echeances.ics"'})


@app.post('/api/demo/seed', dependencies=[Depends(csrf_guard),Depends(write_access)])
def seed_demo(user:User=Depends(me),session:Session=Depends(db)):
    if deployment_mode() != 'demo':
        raise HTTPException(404, 'Fonction indisponible')
    """Explicit, tenant-local fictional onboarding, only in an empty workspace."""
    if engine.dialect.name=='postgresql':
        session.execute(text('SELECT pg_advisory_xact_lock(726383, :org)'),{'org':user.org_id})
    if session.scalar(select(Company.id).where(Company.org_id==user.org_id).limit(1)):
        raise HTTPException(409,'Le jeu de démonstration est réservé aux espaces vides.')
    check_quota(user,session,Company,3);check_quota(user,session,Document,3)
    for name,kind,days in [('Atlas Démo','Assurance décennale',-5),('Horizon Démo','Attestation URSSAF',12),('Vertex Démo','Extrait Kbis',90)]:
        c=Company(org_id=user.org_id,name=name,contact='Contact fictif',email='');session.add(c);session.flush()
        session.add(Document(org_id=user.org_id,company_id=c.id,kind=kind,expiry=today_fr()+timedelta(days=days),reference='DEMO',notes='Exemple fictif – aucun document réel.'))
    log(session,user,'Exemples fictifs ajoutés');session.commit()
    return {'ok':True}

class CompanyBatch(BaseModel):
    rows: list[CompanyIn] = Field(min_length=1,max_length=100)

@app.post('/api/companies/import', dependencies=[Depends(csrf_guard),Depends(write_access)])
def import_companies(payload:CompanyBatch,user:User=Depends(me),session:Session=Depends(db)):
    if engine.dialect.name=='postgresql': session.execute(text('SELECT pg_advisory_xact_lock(726384, :org)'),{'org':user.org_id})
    existing={c.name.strip().casefold() for c in session.scalars(select(Company).where(Company.org_id==user.org_id))}
    added=0; skipped=0
    for row in payload.rows:
        values=row.model_dump(); values={k:v.strip() for k,v in values.items()}
        if len(values['name'])<2: raise HTTPException(422,'Nom d’entreprise invalide')
        if values['email'] and not __import__('re').fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',values['email']): raise HTTPException(422,'Adresse e-mail invalide : '+values['name'])
        if values['name'].casefold() in existing: skipped+=1;continue
        check_quota(user,session,Company)
        session.add(Company(org_id=user.org_id,**values));existing.add(values['name'].casefold());added+=1
    log(session,user,'Import groupé des entreprises');session.commit()
    return {'added':added,'skipped':skipped}

class AssistantIn(BaseModel):
    question: str = Field(min_length=2,max_length=500)

@app.post('/api/assistant', dependencies=[Depends(csrf_guard),Depends(write_access)])
def assistant_query(payload:AssistantIn, user:User=Depends(me),session:Session=Depends(db)):
    from .assistant import answer
    import unicodedata
    q=''.join(c for c in unicodedata.normalize('NFKD',payload.question.lower()) if not unicodedata.combining(c))
    if any(k in q for k in ('chantier','dossier incomplet','documents manquants','pieces manquantes')):
        projects=[rc10.project_row(p,session,user.org_id) for p in session.scalars(select(rc10.Project).where(rc10.Project.org_id==user.org_id))]
        gaps=[f"{p['name']} — {c['name']} : {', '.join(c['missing'])}" for p in projects for c in p['companies'] if c['missing']]
        message=f"{len(projects)} chantier(s) suivi(s). {len(gaps)} dossier(s) comportent des pièces manquantes ou expirées selon vos exigences."
        if gaps:message+='\n'+'\n'.join(gaps[:25])
        return {'title':'Suivi des chantiers','message':message,'items':[],'total':len(gaps)}
    rows=documents(user,session)
    safe=[{k:d[k] for k in ('id','company','kind','expiry','days','status')} for d in rows]
    count=session.scalar(select(func.count()).select_from(Company).where(Company.org_id==user.org_id))
    return answer(payload.question,safe,count)

from . import rc10  # register optional RC10 routes
from . import release

from . import admin  # founder-only analytics
from . import account_links

# All model modules are loaded. Create missing tables in one schema pass.
Base.metadata.create_all(engine)


def initialize_partition():
    expected = data_partition()
    with SessionLocal.begin() as session:
        if engine.dialect.name == 'postgresql':
            session.execute(text('SELECT pg_advisory_xact_lock(726385)'))
        marker = session.get(DeploymentPartition, 1)
        if marker:
            if marker.partition != expected:
                raise RuntimeError('Base incompatible avec OPERA_MODE')
            return
        if expected == 'customer' and session.scalar(select(Organization.id).limit(1)) is not None:
            raise RuntimeError('La première activation commerciale exige une base dédiée vide')
        session.add(DeploymentPartition(id=1, partition=expected))


initialize_partition()
