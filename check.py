"""Run against an isolated empty test database only."""
import csv, os, secrets, re
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from cryptography.fernet import Fernet
os.environ.update(DATABASE_URL=os.getenv('TEST_DATABASE_URL','sqlite://'),
                  SECRET_KEY=secrets.token_hex(), PROFILE_KEY=Fernet.generate_key().decode(),
                  LOCAL_HTTP='1')
from app import app, db, User, Rental, Station, cipher, seed, export, Ticket, Event, now

from app import format_moscow
from datetime import datetime, timezone, timedelta
assert format_moscow(datetime(2026,12,31,21,5,7), seconds=True) == '01.01.2027 00:05:07'
assert format_moscow(datetime(2026,12,31,23,15,tzinfo=timezone(timedelta(hours=3)))) == '31.12.2026 23:15'
app.testing = True
with app.app_context():
    assert not db.inspect(db.engine).get_table_names()
    print(db.engine.dialect.name)
    app.test_cli_runner().invoke(args=["seed"],catch_exceptions=False)
    assert Rental.query.count() == 5000
    app.test_cli_runner().invoke(args=["export"],catch_exceptions=False)
    exports = []
    for filename, delimiter in [('datalens.csv', ','), ('excel.csv', ';')]:
        assert Path(filename).read_bytes().startswith(b'\xef\xbb\xbf')
        with open(filename, encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.reader(stream, delimiter=delimiter))
        assert len(rows) == 5001 and all(len(row) == 3 for row in rows)
        assert {row[1] for row in rows[1:]} == {
            'Красная площадь', 'ЖД вокзал', 'ЮЗГУ', 'Парк «Бородино»', 'ТЦ «Европа»'}
        exports.append(rows[1:])
    assert exports[0] == exports[1]
    assert exports[0][51][0] == '2026-09-02'  # 21:15 UTC → 00:15 МСК
    print('seed', Rental.query.count())


def get(c, path, status=200, snap=None):
    r = c.get(path)
    assert r.status_code == status
    if snap and os.getenv('SNAP'):
        save(snap, r)
    return r.text


def save(name, response):
    html = re.sub('value="[^"]+"', 'value=""', response.text)
    Path('../build/'+name+'.html').write_text(html.replace('/static/', '../project/static/'), encoding='utf8')


def post(c, path, status=302, **values):
    if path == '/account/register':
        values.setdefault('confirm', values.get('password'))
    token = re.search('name="csrf_token" type="hidden" value="([^"]+)"', get(c, '/'))[1]
    r = c.post(path, data=dict(values,csrf_token=token))
    print(path, r.status_code)
    assert r.status_code == status
    return r


a,b,m = [app.test_client() for i in range(3)]
guest = get(a, '/')
assert 'id="auth"' in guest and guest.count('class="pin ') == 5
assert guest.count('data-lat=') == guest.count('data-lon=') == 5
assert all(name in guest for name in ['Красная площадь','ЖД вокзал','ЮЗГУ','Бородино','Европа'])
assert 'https://tile.openstreetmap.org' in a.get('/').headers['Content-Security-Policy']
for asset in ('style.css', 'ui.js'):
    assert a.get('/static/' + asset).status_code == 200
get(a, '/me', 403)
assert a.post('/account/register').status_code == 400
pwd = secrets.token_hex(12)
for c,name in zip((a,b,m),('alpha','beta','manager')):
    post(c, '/account/register', login=name,password=pwd)
with app.app_context():
    result = app.test_cli_runner().invoke(args=['init-admin'], input=pwd+'\n'+pwd+'\n')
    assert result.exit_code == 0 and User.query.filter_by(role='admin').count() == 1
    assert app.test_cli_runner().invoke(args=['init-admin']).exit_code == 0
post(m,'/account/login',login='admin',password=pwd)
get(a,'/admin',403)
for bad in [dict(login='a'), dict(login='not valid'), dict(phone='abcd'), dict(role='admin'),
            dict(password='123'), dict(password='я'*37), dict(confirm='wrong'), dict(remember='2')]:
    post(app.test_client(), '/account/register', 400, **dict({'login':'testnew','password':pwd}, **bad))
post(a, '/phone', 400, phone='1.5')
get(m, '/stats?station=text',400)
post(m,'/admin/new',login='operator',password=pwd,confirm=pwd,current=pwd,phone='',role='staff')
get(m,'/admin',snap='admin')
with app.app_context():
    uid=User.query.filter_by(login='operator').one().id
    admin_id=User.query.filter_by(login='admin').one().id
edit=f'/admin/edit/{uid}'
get(m,edit)
post(m,f'/admin/edit/{admin_id}',400,role='client',current=pwd,login='admin',phone='')
operator=app.test_client()
post(operator,'/account/login',login='operator',password=pwd)
get(operator,'/admin',403)
for url in ('/admin/rentals','/admin/returns'):
    for client in (a,operator,app.test_client()):
        get(client,url,403)
assert 'Все павербанки на станциях' in get(m,'/admin/rentals')
get(operator,'/stats')
newpwd=secrets.token_hex(14)
changed=dict(login='operator2',role='client',phone='+70000000001',password=newpwd,confirm=newpwd,current=pwd)
post(m,edit,400,**dict(changed,role='unknown'))
post(m,edit,409,**dict(changed,login='alpha'))
post(m,edit,**changed)
get(operator,'/me',403)
post(operator,'/account/login',401,login='operator2',password=pwd)
post(operator,'/account/login',login='operator2',password=newpwd)
assert '+70000000001' in get(operator,'/me')
post(operator,'/password',401,current=pwd,password=pwd,confirm=pwd)
post(operator,'/password',current=newpwd,password=pwd,confirm=pwd)
get(operator,'/me',403)
post(operator,'/account/login',login='operator2',password=pwd)
with app.app_context():
    assert all(pwd not in e.action and newpwd not in e.action and '70000000001' not in e.action for e in Event.query.all())
get(a,'/',snap='map')
post(a,'/phone',phone='+70000000000')
with app.app_context():
    u = User.query.filter_by(login='alpha').one()
    assert b'+70000000000' not in u.phone and cipher.decrypt(u.phone)==b'+70000000000'
    assert u.password!=pwd.encode()
post(a,'/phone',phone='')
post(a,'/rent/1')
assert '/admin/rentals' in get(m,'/') and '/admin/rentals' not in get(a,'/')
active = get(m,'/admin/rentals?q=%E2%84%961')
assert all(label in active for label in ('>alpha</a>', 'Павербанк № 1', 'Красная площадь'))
assert '>alpha</a>' not in get(m,'/admin/returns?q=alpha')
assert 'href="/me">У вас в аренде' in get(a, '/')
assert 'action="/rent/' not in get(a, '/')
post(b,'/rent/1',409)
post(a,'/rent/2',409)
with app.app_context():
    rid=Rental.query.filter_by(finish=None).one().id
post(b,f'/return/{rid}',403)
assert ' МСК' in get(a,'/me',snap='profile')
post(a,f'/return/{rid}')
assert '>alpha</a>' not in get(m,'/admin/rentals')
assert '>alpha</a>' in get(m,'/admin/returns?q=alpha')
assert 'Страница 2' in get(m,'/admin/returns?page=2')
assert 'action="/rent/1"' in get(a, '/')
post(a,f'/return/{rid}',403)
get(a,'/audit',403,'deny')
post(a,'/rotate/1',403)
post(m,'/switch/2')
post(b,'/rent/5',409)
post(m,'/switch/2')
def rotate():
    return re.search('id="token">([^<]+)',post(m,'/rotate/1',200).text)[1]
def ping(t,s=1):
    return b.post(f'/device/{s}',headers={'Authorization':'Bearer '+t}).status_code
t=rotate()
assert ping(t)==200 and ping(t,2)==401
new=rotate()
assert ping(t)==401 and ping(new)==200
print('device 200 401 401 200')
get(m,'/stats',snap='stats')
assert 'Время московское' in get(m,'/audit',snap='audit')
# Проверка дополнительных сценариев на отдельной тестовой базе.
from app import Bank, FailedLogin, rentals
from datetime import timedelta
with app.app_context():
    for secs, fee in [(0,50),(3600,50),(3601,100),(7200,100)]:
        end = now()
        assert Rental(start=end-timedelta(seconds=secs),finish=end).cost == fee
    alpha_id=User.query.filter_by(login='alpha').one().id
block=f'/admin/access/{alpha_id}'
post(a,block,403,state='block',current=pwd)
post(m,f'/admin/access/{admin_id}',403,state='block',current=pwd)
post(a,'/rent/2',station='1')
assert 'data-clock' in get(a,'/me')
post(m,block,400,state='block',current=pwd)
with app.app_context():
    trip=Rental.query.filter_by(finish=None).one()
    url=f'/return/{trip.id}'
    trip.start=now()-timedelta(minutes=65)
    db.session.commit()
post(a,url,400,station='bad')
post(m,'/switch/3')
post(a,url,400,station='3')
post(m,'/switch/3')
post(a,url,station='3')
with app.app_context():
    assert db.session.get(Bank,2).station==3 and db.session.get(Bank,2).charge()==80
    assert rentals()[-1][1]=='Красная площадь'
assert 'Возврат · ЮЗГУ' in get(a,'/me') and '100 ₽' in get(a,'/me')
post(a,'/rent/2',409,station='1')
post(m,block,state='block',current=pwd)
get(a,'/me',403)
post(a,'/account/login',403,login='alpha',password=pwd)
post(m,block,state='allow',current=pwd)
for _ in range(5):
    post(a,'/account/login',401,login='Alpha',password='not-the-password')
post(a,'/account/login',429,login='alpha',password=pwd)
with app.app_context():
    FailedLogin.query.update({FailedLogin.at:now()-timedelta(minutes=6)})
    db.session.commit()
post(a,'/account/login',login='alpha',password=pwd)
log=get(m,'/audit')
assert 'Превышен лимит входов' in log and 'Заблокирован пользователь' in log and 'alpha' in log
post(a,'/rent/1',station='1')
with app.app_context():
    last=Rental.query.filter_by(finish=None).one().id
post(a,f'/return/{last}',station='3')
post(a,'/rent/4',station='1')
with app.app_context():
    last=Rental.query.filter_by(finish=None).one().id
post(a,f'/return/{last}',400,station='3')
post(a,f'/return/{last}',station='1')
print('charge, time, cost, return, blocking, rate limit, Russian audit OK')
if os.environ['DATABASE_URL'].startswith('postgresql'):
    barrier=Barrier(2)
    def race(c):
        with c.session_transaction() as s:
            pass
        token=re.search('name="csrf_token" type="hidden" value="([^"]+)"',get(c,'/'))[1]
        barrier.wait()
        return c.post('/rent/3',data={'csrf_token':token}).status_code
    with ThreadPoolExecutor(2) as pool:
        results=sorted(pool.map(race,[a,b]))
    print('race', results)
    assert results==[302,409]
    with app.app_context():
        assert Rental.query.filter_by(bank=3,finish=None).count()==1
post(a,'/logout')
get(a,'/me',403)
post(a,'/account/login',login='alpha',password=pwd)
cookie_name = app.config['SESSION_COOKIE_NAME']
assert a.get_cookie(cookie_name).expires is None
with app.app_context():
    uid = User.query.filter_by(login='alpha').one().id
    assert 3590 <= Ticket.query.filter_by(uid=uid).one().expires - time.time() <= 3600

# Закрытие браузера оставляет только постоянные cookie.
for mode, login in [('login', 'alpha'), ('register', 'remember_test')]:
    client = app.test_client()
    assert 'name="remember"' in get(client, '/')
    post(client, '/account/'+mode, login=login, password=pwd, remember='1')
    get(client, '/me')
    cookie = client.get_cookie(cookie_name)
    assert cookie.http_only and cookie.same_site == 'Lax'
    assert abs(cookie.expires.timestamp() - time.time() - 30*86400) < 10
    with app.app_context():
        uid = User.query.filter_by(login=login).one().id
        ticket = Ticket.query.filter_by(uid=uid).order_by(Ticket.expires.desc()).first()
        assert abs(ticket.expires - cookie.expires.timestamp()) < 2
    reopened = app.test_client()
    reopened.set_cookie(cookie_name, cookie.value)
    assert login in get(reopened, '/me')
    post(reopened, '/logout')
    assert reopened.get_cookie(cookie_name) is None
    get(client, '/me', 403)
print('remember: login, registration, restore, logout OK')
post(a,'/account/login',login='alpha',password=pwd,remember='1')
with app.app_context():
    Ticket.query.update({Ticket.expires:0})
    db.session.commit()
get(a,'/me',403)
print('OK')
