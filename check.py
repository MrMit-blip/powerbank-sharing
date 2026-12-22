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
assert 'href="/real"' in guest
city = get(a, '/real')
assert city.count('data-lat=') == city.count('pm2blm') == 195
assert 'Точка №195' in city and '/rent/' not in city
public = get(a, '/real?view=addresses')
assert public.count('class="stock-state"') == 3 and 'https://chargers.yandex.ru/' in public
from app import public_inventory
import json, tempfile
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp)/'availability.json'
    assert public_inventory(path, 1000) == {}
    path.write_text('{')
    assert public_inventory(path, 1000) == {}
    for count, stamp, valid in [(0,999,True),(4,1000,True),(-1,998,False),(True,999,False),
                                (2,910,False),(1,1001,False),('2',999,False)]:
        row = dict(available=count, updated=stamp)
        path.write_text(json.dumps({'29549616549':row,'other':row}))
        assert public_inventory(path,1000) == ({'29549616549':row} if valid else {})
assert 'stations' in a.get('/real/availability').get_json()
assert public.count('data-lat=') == public.count('yandex.ru/maps/org/beri_zaryad/') == 3
assert all(x in public for x in ('Подружка', 'Мидийное место', 'Канело'))
assert 'Свободно устройств' not in public and '/rent/' not in public and 'id="only"' not in public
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
assert 'href="/me">У вас в аренде' in get(a, '/')
assert 'action="/rent/' not in get(a, '/')
post(b,'/rent/1',409)
post(a,'/rent/2',409)
with app.app_context():
    rid=Rental.query.filter_by(finish=None).one().id
post(b,f'/return/{rid}',403)
get(a,'/me',snap='profile')
post(a,f'/return/{rid}')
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
get(m,'/audit',snap='audit')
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
