"""Учебный стенд проката. Время в БД — UTC."""
import csv, hashlib, os, re, secrets, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import bcrypt
from cryptography.fernet import Fernet
from flask import Flask, abort, g, session, request, redirect, render_template, flash
import click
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


MOSCOW = timezone(timedelta(hours=3), 'MSK')


def moscow_time(value):
    # В SQLite и PostgreSQL храним время без смещения в UTC.
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(MOSCOW)


@app.template_filter('msk')
def format_moscow(value, seconds=False):
    return moscow_time(value).strftime('%d.%m.%Y %H:%M:%S' if seconds else '%d.%m.%Y %H:%M')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    login = db.Column(db.String(32), unique=True, nullable=False)
    password = db.Column(db.LargeBinary, nullable=False)
    phone = db.Column(db.LargeBinary)
    blocked = db.Column(db.Boolean, nullable=False, default=False)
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


    level = db.Column(db.Integer)
    docked = db.Column(db.DateTime)

    def charge(self):
        if self.level is None:
            return 100 - ((self.id-1)*7 % 23)
        minutes = max(0, (now()-self.docked).total_seconds() // 120)
        return min(100, self.level + int(minutes))


class Rental(db.Model):
    origin = db.Column(db.ForeignKey('station.id'), nullable=False)
    destination = db.Column(db.ForeignKey('station.id'))
    initial = db.Column(db.Integer, default=100, nullable=False)

    @property
    def seconds(self):
        return max(0, int(((self.finish or now())-self.start).total_seconds()))

    @property
    def cost(self):
        return 50 * max(1, (self.seconds+3599)//3600)

    @property
    def charge(self):
        return max(0, self.initial - self.seconds//300)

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


class FailedLogin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), index=True, nullable=False)
    source = db.Column(db.String(64), index=True, nullable=False)
    at = db.Column(db.DateTime, default=now, index=True, nullable=False)


@app.cli.command('upgrade')
def upgrade():
    """Идемпотентное дополнение базы предыдущей версии."""
    db.create_all()
    columns = {
        'users': {'blocked': 'BOOLEAN NOT NULL DEFAULT FALSE'},
        'bank': {'level': 'INTEGER', 'docked': 'TIMESTAMP'},
        'rental': {'origin': 'INTEGER REFERENCES station(id)',
                   'destination': 'INTEGER REFERENCES station(id)',
                   'initial': 'INTEGER NOT NULL DEFAULT 100'}}
    with db.engine.begin() as conn:
        for table, additions in columns.items():
            present = {c['name'] for c in db.inspect(conn).get_columns(table)}
            for column, ddl in additions.items():
                if column not in present:
                    conn.execute(db.text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}'))
        conn.execute(db.text('UPDATE rental SET origin=(SELECT station FROM bank WHERE bank.id=rental.bank) WHERE origin IS NULL'))
        conn.execute(db.text('UPDATE rental SET destination=origin WHERE finish IS NOT NULL AND destination IS NULL'))


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    uid = db.Column(db.ForeignKey('users.id'))
    action = db.Column(db.String(80), nullable=False)
    at = db.Column(db.DateTime, default=now, nullable=False)


@app.before_request
def identify():
    g.user = None
    if (request.method == 'POST' and db.engine.dialect.name == 'sqlite'
            and not db.session().in_transaction()):
        # SQLite не поддерживает FOR UPDATE. До чтения остатков резервируем запись.
        db.session.execute(db.text('BEGIN IMMEDIATE'))
    if 'sid' in session:
        ticket = db.session.get(Ticket, digest(session['sid']))
        if ticket and ticket.expires > time.time():
            g.user = db.session.get(User, ticket.uid)
            if not g.user or g.user.blocked:
                g.user = None
                session.clear()
        else:
            session.clear()


def require(*roles):
    if not g.user or g.user.role not in roles:
        abort(403)


ROLES = {'client': 'Клиент', 'staff': 'Сотрудник', 'admin': 'Администратор'}


def invalid(message):
    g.validation_error = message
    abort(400)


def fields(*allowed):
    if request.files or set(request.form) - set(allowed) - {'csrf_token'}:
        invalid('В форме есть недопустимые поля.')
    if any(len(request.form.getlist(k)) != 1 for k in request.form):
        invalid('Одно поле передано несколько раз.')


def login_value(value):
    if not re.fullmatch(r'[A-Za-z0-9_-]{3,32}', value):
        invalid('Логин должен содержать от 3 до 32 латинских букв, цифр, дефисов или подчёркиваний.')
    return value.lower()


def phone_value(value):
    if not value:
        return None
    if not re.fullmatch(r'\+?[0-9]{10,15}', value):
        invalid('Введите от 10 до 15 цифр без пробелов. В начале допустим знак +.')
    return cipher.encrypt(value.encode())


def good_password(value):
    return (len(value) >= 10 and len(value.encode()) <= 72
            and value.isprintable() and bool(value.strip()))


def new_hash():
    value = request.form['password']
    if not good_password(value):
        invalid('Новый пароль должен содержать от 10 символов и занимать до 72 байт UTF-8.')
    if value != request.form['confirm']:
        invalid('Пароли не совпадают.')
    return bcrypt.hashpw(value.encode(), bcrypt.gensalt(12))


def confirm_identity():
    current = request.form['current'].encode()
    if not 10 <= len(current) <= 72 or not bcrypt.checkpw(current, g.user.password):
        abort(401)


def revoke(uid):
    Ticket.query.filter_by(uid=uid).delete()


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
@app.errorhandler(429)
@app.errorhandler(409)
def failure(error):
    status = getattr(error, 'code', error)
    db.session.rollback()
    record(f'{status} / {request.endpoint}')
    return render_template('page.html', error=status, detail=g.get('validation_error')), status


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
    docked = Bank.query.filter(~Bank.id.in_(taken)).order_by(Bank.id).all()
    free = [b for b in docked if b.charge() >= 20]
    active = Rental.query.filter_by(uid=g.user.id, finish=None).first() if g.user else None
    return render_template('page.html', stations=Station.query.order_by(Station.id).all(),
                           free=free, docked=docked, active=active, locations=KURSK)


@app.post('/account/<mode>')
def account(mode):
    allowed = ['login', 'password', 'remember']
    fields(*allowed, *(['confirm', 'phone'] if mode == 'register' else []))
    if request.form.get('remember', '0') not in ('0', '1'):
        invalid('Неверное значение параметра запоминания.')
    name = login_value(request.form['login'])
    pwd = request.form['password'].encode()
    if mode == 'register':
        user = User(login=name, phone=phone_value(request.form.get('phone')), password=new_hash())
        db.session.add(user)
        db.session.flush()
    elif mode == 'login':
        key, source = digest(name), digest(request.remote_addr or 'local')
        FailedLogin.query.filter(FailedLogin.at <= now()-timedelta(minutes=5)).delete()
        user = User.query.filter_by(login=name).with_for_update().first()
        errors = FailedLogin.query.filter_by(name=key)
        if errors.count() >= 5 or FailedLogin.query.filter_by(source=source).count() >= 30:
            abort(429)
        if not user or not 10 <= len(pwd) <= 72 or not bcrypt.checkpw(pwd, user.password):
            db.session.add(FailedLogin(name=key, source=source))
            db.session.commit()
            abort(401)
        if user.blocked:
            g.validation_error = 'Аккаунт заблокирован. Обратитесь к администратору.'
            abort(403)
        errors.delete()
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
    taken = db.select(Rental.bank).where(Rental.finish.is_(None))
    counts = dict(db.session.query(Bank.station, db.func.count(Bank.id))
                  .filter(~Bank.id.in_(taken)).group_by(Bank.station).all())
    choices = [s for s in Station.query.filter_by(enabled=True).order_by(Station.id)
               if counts.get(s.id, 0) < 6]
    return render_template('page.html', history=history, phone=phone, choices=choices, locations=KURSK)


@app.post('/phone')
def phone():
    require('client', 'staff', 'admin')
    fields('phone')
    g.user.phone = phone_value(request.form['phone'])
    record('profile')
    flash('Телефон обновлён.')
    return redirect('/me')


@app.post('/password')
def password():
    require(*ROLES)
    fields('current', 'password', 'confirm')
    confirm_identity()
    g.user.password = new_hash()
    revoke(g.user.id)
    record('password changed')
    session.clear()
    flash('Пароль изменён. Войдите с новым паролем.')
    return redirect('/')


@app.get('/admin/rentals', defaults={'returned': False})
@app.get('/admin/returns', defaults={'returned': True})
def admin_rentals(returned):
    require('admin')
    query = request.args.get('q', '').strip().lower()
    if len(query) > 32:
        invalid('Слишком длинный запрос.')
    rows = (db.session.query(Rental, User.login, Station)
            .join(User, User.id == Rental.uid)
            .join(Bank, Bank.id == Rental.bank)
            .join(Station, Station.id == Rental.origin)
            .filter(Rental.finish.is_not(None) if returned else Rental.finish.is_(None)))
    if query:
        match = User.login.contains(query, autoescape=True)
        number = query.lstrip('№').strip()
        if number.isascii() and number.isdigit() and len(number) <= 9:
            bank = Rental.bank == int(number)
            match = bank if query.startswith('№') else (match | bank)
        rows = rows.filter(match)
    when = Rental.finish if returned else Rental.start
    page = rows.order_by(when.desc(), Rental.id.desc()).paginate(per_page=20)
    return render_template('page.html', loans=page, returned=returned, search=query,
                           locations=KURSK)


@app.get('/admin')
def admin():
    require('admin')
    query = request.args.get('q', '').strip()
    if len(query) > 32:
        invalid('Слишком длинный запрос.')
    users = User.query.filter(User.login.contains(query.lower(), autoescape=True))
    page = users.order_by(User.id.desc()).paginate(per_page=10)
    return render_template('page.html', users=page, search=query, roles=ROLES)


@app.route('/admin/new', methods=['GET', 'POST'])
@app.route('/admin/edit/<int:uid>', methods=['GET', 'POST'])
def edit_user(uid=None):
    require('admin')
    target = db.get_or_404(User, uid) if uid is not None else None
    if request.method == 'GET':
        return render_template('page.html', editing=True, target=target, roles=ROLES,
                               phone=cipher.decrypt(target.phone).decode()
                               if target and target.phone else '')
    fields('login', 'phone', 'role', 'password', 'confirm', 'current')
    confirm_identity()
    role = request.form['role']
    if target and target.blocked and role == 'admin':
        invalid('Сначала разблокируйте пользователя.')
    if role not in ROLES:
        invalid('Выберите роль из списка.')
    if target is g.user and role != 'admin':
        invalid('Нельзя снять с себя права администратора.')
    if target and role != target.role and Rental.query.filter_by(uid=uid, finish=None).first():
        invalid('До изменения роли необходимо вернуть устройство.')
    login = login_value(request.form['login'])
    phone = phone_value(request.form['phone'])
    reset = bool(request.form.get('password') or request.form.get('confirm'))
    if target is g.user and reset:
        invalid('Смените собственный пароль в личном кабинете.')
    if not target:
        target = User(password=new_hash())
        db.session.add(target)
    elif reset:
        target.password = new_hash()
    old_role = target.role
    changed = uid is not None and (role != old_role or login != target.login or reset)
    target.login, target.phone, target.role = login, phone, role
    db.session.flush()
    if changed:
        revoke(target.id)
    action = 'user create' if uid is None else 'user edit'
    if uid is not None and reset:
        action += ' + password'
    record(f'{action} #{target.id} {old_role or "-"} -> {role}')
    if changed and target is g.user:
        session.clear()
        flash('Логин изменён. Войдите заново.')
        return redirect('/')
    flash('Пользователь сохранён.')
    return redirect('/admin')


@app.post('/admin/access/<int:uid>')
def access(uid):
    require('admin')
    fields('current', 'state')
    confirm_identity()
    state = request.form['state']
    if state not in ('block', 'allow'):
        invalid('Неверное действие.')
    target = User.query.filter_by(id=uid).with_for_update().first_or_404()
    if target.role == 'admin':
        abort(403)
    if state == 'block' and Rental.query.filter_by(uid=uid, finish=None).first():
        invalid('Сначала необходимо вернуть павербанк.')
    target.blocked = state == 'block'
    revoke(uid)
    if not target.blocked:
        FailedLogin.query.filter_by(name=digest(target.login)).delete()
    record(f'{state} {uid}')
    flash('Аккаунт заблокирован.' if target.blocked else 'Блокировка снята.')
    return redirect('/admin')


@app.post('/rent/<int:bid>')
def rent(bid):
    require('client')
    fields('station')
    user = User.query.filter_by(id=g.user.id).populate_existing().with_for_update().one()
    if user.blocked or user.role != 'client':
        abort(403)
    bank = Bank.query.filter_by(id=bid).with_for_update().first_or_404()
    if request.form.get('station', str(bank.station)) != str(bank.station) or bank.charge() < 20:
        abort(409)
    station = Station.query.filter_by(id=bank.station).with_for_update().one()
    if not station.enabled:
        abort(409)
    db.session.add(Rental(bank=bid, uid=g.user.id, origin=station.id, initial=bank.charge()))
    record(f'rent {bid}')
    return redirect('/me')


@app.post('/return/<int:rid>')
def finish(rid):
    require('client')
    fields('station')
    rental = Rental.query.filter_by(id=rid, uid=g.user.id, finish=None).with_for_update().first()
    if not rental:
        abort(403)
    dest = request.form.get('station', str(rental.origin))
    if dest not in {str(k) for k in KURSK}:
        invalid('Выберите станцию возврата.')
    sid = int(dest)
    station = Station.query.filter_by(id=sid).with_for_update().first_or_404()
    if not station.enabled:
        invalid('Станция закрыта. Выберите другую.')
    taken = db.select(Rental.bank).where(Rental.finish.is_(None))
    occupied = Bank.query.filter(Bank.station == sid, ~Bank.id.in_(taken)).count()
    if occupied >= 6:
        invalid('На станции нет свободных ячеек. Выберите другую.')
    bank = db.session.get(Bank, rental.bank)
    rental.finish = now()
    rental.destination = sid
    bank.station, bank.level, bank.docked = sid, rental.charge, rental.finish
    record(f'returned {bank.id} {sid}')
    return redirect('/me')


@app.post('/switch/<int:sid>')
def switch(sid):
    require('staff', 'admin')
    stations = Station.query.order_by(Station.id).with_for_update().all()
    station = next((s for s in stations if s.id == sid), None)
    if not station:
        abort(404)
    if station.enabled and not any(s.enabled and s.id != sid and
            Bank.query.filter(Bank.station == s.id, ~Bank.id.in_(
                db.select(Rental.bank).where(Rental.finish.is_(None)))).count() < 6
            for s in stations):
        invalid('Оставьте открытой хотя бы одну станцию со свободной ячейкой.')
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


@app.template_filter('event_ru')
def event_ru(action):
    simple = {'login':'Вход', 'logout':'Выход', 'register':'Регистрация',
              'profile':'Изменён телефон', 'password changed':'Изменён пароль',
              'admin initialized':'Создан администратор'}
    if action in simple:
        return simple[action]
    key, *args = action.split()
    if key.isdigit():
        label = {'400':'Ошибка формы', '401':'Ошибка авторизации', '403':'Доступ запрещён',
                 '409':'Конфликт данных', '429':'Превышен лимит входов'}.get(key, 'Ошибка')
        area = {'account':'вход или регистрация','admin':'управление','audit':'журнал',
                'rent':'выдача','finish':'возврат','device':'станция','password':'пароль',
                'edit_user':'изменение пользователя','stats':'аналитика','access':'блокировка',
                'rotate':'смена ключа','me':'кабинет','phone':'телефон','switch':'доступность',
                'admin_rentals':'список аренд'}.get(args[-1] if args else '', 'запрос')
        return f'{label} · {area} ({key})'
    if key == 'user':
        verb = 'Создан' if args[0]=='create' else 'Изменён'
        uid = next((v for v in args if v.startswith('#')), '')
        return f'{verb} пользователь {uid}' + (' · сброс пароля' if 'password' in args else '')
    if key == 'role':
        return 'Назначена роль «'+ROLES.get(args[0], 'неизвестно')+'»'
    if key == 'returned':
        return f'Возврат № {args[0]} · {KURSK[int(args[1])][0]}'
    if key == 'switch':
        return ('Открыта' if args[1]=='True' else 'Закрыта')+' станция № '+args[0]
    label = {'rent':'Выдан павербанк', 'return':'Завершена аренда', 'rotate':'Смена ключа станции',
             'ping':'Подключение станции', 'block':'Заблокирован пользователь',
             'allow':'Разблокирован пользователь'}.get(key)
    return f'{label} № {args[0]}' if label and args else 'Системное событие'


@app.get('/audit')
def audit():
    require('admin')
    page = Event.query.order_by(Event.id.desc()).paginate(per_page=50)
    ids = {e.uid for e in page.items if e.uid}
    names = dict(db.session.query(User.id, User.login).filter(User.id.in_(ids)).all())
    return render_template('page.html', events=page.items, log_page=page, names=names)


@app.get('/stats')
def stats():
    require('staff', 'admin')
    sid = request.args.get('station', type=int)
    if 'station' in request.args and sid not in KURSK:
        invalid('Неизвестный номер станции.')
    rows = rentals(sid)
    counts = {}
    for _, name, _ in rows:
        counts[name] = counts.get(name, 0) + 1
    return render_template('page.html', counts=counts, sid=sid, points=Station.query.all(),
        total=len(rows), avg=round(sum(x[2] for x in rows)/max(1, len(rows)), 1))


def rentals(sid=None):
    query = db.session.query(Rental, Station).join(
        Bank, Rental.bank == Bank.id).join(Station, Rental.origin == Station.id
        ).filter(Rental.finish.is_not(None))
    if sid is not None:
        query = query.filter(Station.id == sid)
    return [(moscow_time(r.start).date(), station.title, int((r.finish-r.start).total_seconds()//60))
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
        db.session.add(Rental(uid=bid, bank=bid, origin=(bid-1)//4+1, destination=(bid-1)//4+1, start=start,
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
    if user.blocked and value == 'admin':
        raise SystemExit('Сначала разблокируйте пользователя.')
    if value != user.role and Rental.query.filter_by(uid=user.id, finish=None).first():
        raise SystemExit('Сначала верните устройство.')
    if user.role == 'admin' and value != 'admin' and User.query.filter_by(role='admin').count() == 1:
        raise SystemExit('Нельзя снять права последнего администратора.')
    user.role = value
    Ticket.query.filter_by(uid=user.id).delete()
    db.session.add(Event(uid=user.id, action='role '+value))
    db.session.commit()


def admin_password_window(name):
    import tkinter as tk
    from tkinter import ttk

    root = tk.Tk()
    root.title('Контакт · Первый запуск')
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=24)
    frame.pack()
    ttk.Label(frame, text=f'Администратор · {name}', font=('Segoe UI', 15, 'bold')).pack(anchor='w')
    ttk.Label(frame, text='От 10 символов, до 72 байт в UTF-8').pack(anchor='w', pady=(4, 10))
    fields = []
    for label in ('Новый пароль', 'Повторите пароль'):
        ttk.Label(frame, text=label).pack(anchor='w')
        entry = ttk.Entry(frame, show='•', width=36, font=('Segoe UI', 12))
        entry.pack(fill='x', pady=(3, 10))
        fields.append(entry)
    visible = tk.BooleanVar(root)
    result = None

    def toggle():
        for field in fields:
            field.configure(show='' if visible.get() else '•')

    def save(event=None):
        nonlocal result
        value = fields[0].get()
        if not good_password(value):
            message.configure(text='Проверьте длину пароля. Одних пробелов недостаточно.')
            fields[0].focus_set()
        elif value != fields[1].get():
            message.configure(text='Пароли не совпадают. Проверьте оба поля.')
            fields[1].focus_set()
        else:
            result = value
            root.destroy()

    ttk.Checkbutton(frame, text='Показать пароль', variable=visible, command=toggle).pack(anchor='w')
    message = ttk.Label(frame, foreground='#a32b25', wraplength=320)
    message.pack(anchor='w', pady=6)
    ttk.Button(frame, text='Создать администратора', command=save).pack(fill='x', ipady=5)
    fields[0].bind('<Return>', lambda e: fields[1].focus_set())
    fields[1].bind('<Return>', save)
    root.bind('<Escape>', lambda e: root.destroy())
    fields[0].focus_set()
    root.lift()
    root.mainloop()
    if result is None:
        raise click.Abort()
    return result


@app.cli.command('init-admin')
def init_admin():
    """Первый администратор создаётся только из локальной консоли."""
    if User.query.filter_by(role='admin').first():
        click.echo('Администратор уже создан. Используйте существующий логин.')
        return
    name = 'admin'
    while User.query.filter_by(login=name).first():
        name = 'admin_' + secrets.token_hex(3)
    click.echo(f'Первый запуск. Логин администратора: {name}')
    value = None
    if os.name == 'nt' and click.get_text_stream('stdin').isatty():
        try:
            import tkinter
        except ImportError:
            click.echo('Окно недоступно. В консоли символы пароля скрыты.')
        else:
            try:
                value = admin_password_window(name)
            except tkinter.TclError:
                click.echo('Окно недоступно. В консоли символы пароля скрыты.')
    while value is None:
        value = click.prompt('Придумайте пароль (от 10 символов, до 72 байт)',
                             hide_input=True, confirmation_prompt='Повторите пароль')
        if good_password(value):
            break
        value = None
        click.echo('Пароль не подходит. Используйте минимум 10 символов, не только пробелы.')
    admin_user = User(login=name, role='admin',
                      password=bcrypt.hashpw(value.encode(), bcrypt.gensalt(12)))
    db.session.add(admin_user)
    db.session.flush()
    db.session.add(Event(uid=admin_user.id, action='admin initialized'))
    db.session.commit()
    click.echo(f'Готово. Для входа используйте логин {name} и заданный пароль.')
