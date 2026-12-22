"""Учебный стенд проката. Время в БД — UTC."""
import csv, json, hashlib, os, re, secrets, time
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


# Координаты зданий, а не отдельных ячеек. Карточка оператора указана в каждом пункте.
PUBLIC_POINTS = (
    dict(id=1, title='Подружка', address='ул. Ленина, 8', lat=51.732687, lon=36.192458,
         hint='У кассы самообслуживания', org=29549616549),
    dict(id=2, title='Мидийное место', address='ул. Ленина, 60А', lat=51.741433, lon=36.193293,
         hint='Справа у стойки', org=97124575032),
    dict(id=3, title='Кофейня «Канело»', address='ул. Ленина, 86', lat=51.744979, lon=36.193895,
         hint='На шкафу у входа', org=191380319776),
)


def public_inventory(path, current):
    # Файл формируется внешним источником, не связан с учебными арендами.
    try:
        feed = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        feed = {}
    result = {}
    for point in PUBLIC_POINTS:
        key = str(point['org'])
        row = feed.get(key) if isinstance(feed, dict) else None
        if not isinstance(row, dict):
            continue
        count, stamp = row.get('available'), row.get('updated')
        if (type(count) is int and 0 <= count <= 999 and type(stamp) is int
                and current - 90 < stamp <= current):
            result[key] = dict(available=count, updated=stamp)
    return result


@app.get('/real/availability')
def availability():
    current = time.time()
    path = Path(app.instance_path) / 'availability.json'
    return dict(serverTime=current, stations=public_inventory(path, current))


def city_points():
    # Локальная нумерация с севера на юг. Совпадающие координаты допустимы.
    with Path(__file__).with_name('kursk.csv').open(encoding='utf-8') as stream:
        for i, point in enumerate(csv.DictReader(stream), 1):
            lat, lon = float(point['lat']), float(point['lon'])
            north = (lat - 51.730846) * 111
            east = (lon - 36.193015) * 69
            if abs(north) < 1.6 and abs(east) < 1.6:
                area = 'Центр'
            elif abs(north) > 2 * abs(east):
                area = 'Север' if north > 0 else 'Юг'
            elif abs(east) > 2 * abs(north):
                area = 'Восток' if east > 0 else 'Запад'
            else:
                area = ('Северо-' if north > 0 else 'Юго-') + ('восток' if east > 0 else 'запад')
            yield dict(id=i, title=f'Точка №{i:03d}', address=area, lat=lat, lon=lon)


CITY_POINTS = tuple(city_points())


@app.get('/real')
def public_map():
    city = request.args.get('view') != 'addresses'
    return render_template('page.html', stations=CITY_POINTS if city else PUBLIC_POINTS,
                           real=True, city=city)


@app.get('/')
def home():
    taken = db.select(Rental.bank).where(Rental.finish.is_(None))
    free = Bank.query.filter(~Bank.id.in_(taken)).order_by(Bank.id).all()
    active = Rental.query.filter_by(uid=g.user.id, finish=None).first() if g.user else None
    return render_template('page.html', stations=Station.query.order_by(Station.id).all(),
                           free=free, active=active, locations=KURSK)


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
        user = User.query.filter_by(login=name).first()
        if not user or not 10 <= len(pwd) <= 72 or not bcrypt.checkpw(pwd, user.password):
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
    page = Event.query.order_by(Event.id.desc()).paginate(per_page=50)
    return render_template('page.html', events=page.items, log_page=page)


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
