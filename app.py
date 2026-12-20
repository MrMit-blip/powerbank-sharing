"""Учебный стенд проката. Время в БД — UTC."""
import csv, hashlib, os, re, secrets, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import bcrypt
from cryptography.fernet import Fernet
from flask import Flask, abort, g, session, request, redirect, render_template
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect
from sqlalchemy.exc import IntegrityError

config = Path(__file__).with_name('.env')
if config.exists():
    for line in config.read_text(encoding='utf-8-sig').splitlines():
        if line.strip() and not line.startswith('#'):
            k, v = line.split('=', 1)
            os.environ.setdefault(k.strip(), v.strip())
app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ['SECRET_KEY'],
    SQLALCHEMY_DATABASE_URI=os.environ['DATABASE_URL'],
    SESSION_COOKIE_SECURE=os.getenv('LOCAL_HTTP') != '1',
    SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_REFRESH_EACH_REQUEST=False,
    MAX_CONTENT_LENGTH=16384)
cipher = Fernet(os.environ['PROFILE_KEY'].encode())
db = SQLAlchemy(app)
csrf = CSRFProtect(app)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    login = db.Column(db.String(32), unique=True, nullable=False)
    password = db.Column(db.LargeBinary, nullable=False)
    phone = db.Column(db.LargeBinary)
    role = db.Column(db.String(12), nullable=False, default='client')


class Ticket(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    uid = db.Column(db.ForeignKey('users.id'), nullable=False)
    expires = db.Column(db.Integer, nullable=False)


# Учебные точки в Курске. Ключи соответствуют постоянным номерам станций.
KURSK = {
    1: ('Красная площадь', 'Центральный округ', 51.730748, 36.192808),
    2: ('ЖД вокзал', 'Привокзальная пл., 1', 51.750481, 36.226993),
    3: ('ЮЗГУ', 'ул. 50 лет Октября, 94', 51.738439, 36.148308),
    4: ('Парк «Бородино»', 'Парк Героев Гражданской войны', 51.745000, 36.189167),
    5: ('ТЦ «Европа»', 'ул. Карла Маркса, 10', 51.750444, 36.192200),
}


class Station(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    enabled = db.Column(db.Boolean, default=True, nullable=False)
    fingerprint = db.Column(db.String(64))

    @property
    def title(self):
        return KURSK[self.id][0] if self.id in KURSK else self.name


class Bank(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    station = db.Column(db.ForeignKey('station.id'), nullable=False)


class Rental(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    uid = db.Column(db.ForeignKey('users.id'), nullable=False)
    bank = db.Column(db.ForeignKey('bank.id'), nullable=False)
    start = db.Column(db.DateTime, default=now, nullable=False)
    finish = db.Column(db.DateTime)
    __table_args__ = (
        db.Index('one_bank', bank, unique=True,
                 postgresql_where=finish.is_(None), sqlite_where=finish.is_(None)),
        db.Index('one_client', uid, unique=True,
                 postgresql_where=finish.is_(None), sqlite_where=finish.is_(None)),
        db.CheckConstraint('finish IS NULL OR finish >= start'),
    )


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    uid = db.Column(db.ForeignKey('users.id'))
    action = db.Column(db.String(80), nullable=False)
    at = db.Column(db.DateTime, default=now, nullable=False)


@app.before_request
def identify():
    g.user = None
    if 'sid' in session:
        ticket = db.session.get(Ticket, digest(session['sid']))
        if ticket and ticket.expires > time.time():
            g.user = db.session.get(User, ticket.uid)
        else:
            session.clear()


def require(*roles):
    if not g.user or g.user.role not in roles:
        abort(403)


def record(action):
    db.session.add(Event(uid=g.user.id if g.get("user") else None, action=action))
    db.session.commit()


@app.errorhandler(IntegrityError)
def conflict(error):
    db.session.rollback()
    return failure(409)


@app.errorhandler(400)
@app.errorhandler(401)
@app.errorhandler(403)
@app.errorhandler(409)
def failure(error):
    status = getattr(error, 'code', error)
    db.session.rollback()
    record(f'{status} / {request.endpoint}')
    return render_template('page.html', error=status), status


@app.after_request
def protect(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; img-src 'self' https://tile.openstreetmap.org; "
        "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.get('/')
def home():
    taken = db.select(Rental.bank).where(Rental.finish.is_(None))
    free = Bank.query.filter(~Bank.id.in_(taken)).order_by(Bank.id).all()
    active = Rental.query.filter_by(uid=g.user.id, finish=None).first() if g.user else None
    return render_template('page.html', stations=Station.query.order_by(Station.id).all(),
                           free=free, active=active, locations=KURSK)


@app.post('/account/<mode>')
def account(mode):
    name = request.form['login'].strip().lower()
    pwd = request.form['password'].encode()
    if not re.fullmatch('[a-z0-9_-]{3,32}', name) or not 10 <= len(pwd) <= 72:
        abort(400)
    if mode == 'register':
        user = User(login=name, password=bcrypt.hashpw(pwd, bcrypt.gensalt(12)))
        db.session.add(user)
        db.session.flush()
    elif mode == 'login':
        user = User.query.filter_by(login=name).first()
        if not user or not bcrypt.checkpw(pwd, user.password):
            abort(401)
    else:
        abort(404)
    if 'sid' in session:
        Ticket.query.filter_by(key=digest(session['sid'])).delete()
    session.clear()
    session.permanent = request.form.get('remember') == '1'
    lifetime = app.permanent_session_lifetime if session.permanent else timedelta(hours=1)
    session['sid'] = secrets.token_urlsafe(32)
    g.user = user
    db.session.add(Ticket(key=digest(session['sid']), uid=user.id,
                          expires=int(time.time() + lifetime.total_seconds())))
    record(mode)
    return redirect('/me')


@app.post('/logout')
def logout():
    if 'sid' in session:
        Ticket.query.filter_by(key=digest(session['sid'])).delete()
    session.clear()
    record('logout')
    return redirect('/')


@app.get('/me')
def me():
    require('client', 'staff', 'admin')
    phone = cipher.decrypt(g.user.phone).decode() if g.user.phone else ''
    history = Rental.query.filter_by(uid=g.user.id).order_by(Rental.id.desc()).all()
    return render_template('page.html', history=history, phone=phone)


@app.post('/phone')
def phone():
    require('client', 'staff', 'admin')
    value = request.form['phone'].strip()
    if value and not re.fullmatch(r'\+?[0-9]{10,15}', value):
        abort(400)
    g.user.phone = cipher.encrypt(value.encode()) if value else None
    record('profile')
    return redirect('/me')


@app.post('/rent/<int:bid>')
def rent(bid):
    require('client')
    bank = db.get_or_404(Bank, bid)
    station = Station.query.filter_by(id=bank.station).with_for_update().one()
    if not station.enabled:
        abort(409)
    db.session.add(Rental(bank=bid, uid=g.user.id))
    record(f'rent {bid}')
    return redirect('/me')


@app.post('/return/<int:rid>')
def finish(rid):
    require('client')
    changed = Rental.query.filter_by(id=rid, uid=g.user.id, finish=None).update(
        {Rental.finish: now()})
    if not changed:
        abort(403)
    record(f'return {rid}')
    return redirect('/me')


@app.post('/switch/<int:sid>')
def switch(sid):
    require('staff', 'admin')
    station = Station.query.filter_by(id=sid).with_for_update().first_or_404()
    station.enabled = not station.enabled
    record(f'switch {sid} {station.enabled}')
    return redirect('/')


@app.post('/rotate/<int:sid>')
def rotate(sid):
    require('admin')
    station = db.get_or_404(Station, sid)
    token = secrets.token_urlsafe(32)
    station.fingerprint = digest(token)
    record(f'rotate {sid}')
    return render_template('page.html', token=token)


@app.post('/device/<int:sid>')
@csrf.exempt
def device(sid):
    # Только машинная авторизация. Браузерная сессия прав не даёт.
    g.user = None
    station = db.session.get(Station, sid)
    header = request.headers.get('Authorization', '')
    if not (header.startswith('Bearer ') and station and station.enabled
            and station.fingerprint and secrets.compare_digest(
                station.fingerprint, digest(header[7:]))):
        abort(401)
    record(f'ping {sid}')
    return {'station': sid, 'ok': True}


@app.get('/audit')
def audit():
    require('admin')
    return render_template('page.html', events=Event.query.order_by(Event.id.desc()).limit(50).all())


@app.get('/stats')
def stats():
    require('staff', 'admin')
    sid = request.args.get('station', type=int)
    rows = rentals(sid)
    counts = {}
    for _, name, _ in rows:
        counts[name] = counts.get(name, 0) + 1
    return render_template('page.html', counts=counts, sid=sid, points=Station.query.all(),
        total=len(rows), avg=round(sum(x[2] for x in rows)/max(1, len(rows)), 1))


def rentals(sid=None):
    query = db.session.query(Rental, Station).join(
        Bank, Rental.bank == Bank.id).join(Station, Bank.station == Station.id
        ).filter(Rental.finish.is_not(None))
    if sid is not None:
        query = query.filter(Station.id == sid)
    return [(r.start.date(), station.title, int((r.finish-r.start).total_seconds()//60))
            for r, station in query.order_by(Rental.id)]


@app.cli.command('seed')
def seed():
    import random
    db.create_all()
    if Station.query.first() or User.query.first():
        raise SystemExit('Нужна пустая база')
    rng = random.Random(51)
    for name, *_ in KURSK.values():
        db.session.add(Station(name=name))
    db.session.flush()
    for i in range(20):
        db.session.add(Bank(station=i//4+1))
        db.session.add(User(login=f'archive{i}', password=bcrypt.hashpw(
            secrets.token_bytes(32), bcrypt.gensalt(10))))
    db.session.flush()
    for i in range(5000):
        bid = rng.choices(range(1, 21), weights=[6]*4+[5]*4+[4]*4+[3]*4+[2]*4)[0]
        start = datetime(2026, 9, 1) + timedelta(minutes=25*i)
        db.session.add(Rental(uid=bid, bank=bid, start=start,
                              finish=start+timedelta(minutes=rng.randint(3, 24))))
    db.session.commit()


@app.cli.command('export')
def export():
    rows = rentals()
    for path, separator, headers in [
        ('datalens.csv', ',', ['day', 'station', 'minutes']),
        ('excel.csv', ';', ['Дата', 'Станция', 'Длительность, мин']),
    ]:
        with open(path, 'w', newline='', encoding='utf-8-sig') as stream:
            writer = csv.writer(stream, delimiter=separator)
            writer.writerow(headers)
            writer.writerows(rows)


@app.cli.command('role')
def role():
    user = User.query.filter_by(login=input('Логин: ').strip()).one()
    value = input('client/staff/admin: ').strip()
    if value not in ('client', 'staff', 'admin'):
        raise SystemExit('Ошибка роли')
    user.role = value
    Ticket.query.filter_by(uid=user.id).delete()
    db.session.add(Event(uid=user.id, action='role '+value))
    db.session.commit()


