from pathlib import Path
import shutil, os, sys, tempfile, subprocess, zipfile, threading, socket, webbrowser, secrets, time, json, urllib.request, logging, traceback, contextlib, signal
from cryptography.fernet import Fernet
base=Path(__file__).resolve().parent
test='--check' in sys.argv
def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]
def unpack(name,path):
    with zipfile.ZipFile(base/name) as z:
        z.extractall(path)
def ready(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=2) as res:
            return res.status==200
    except Exception:
        return False
def setup_tls(data):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from datetime import datetime,timezone,timedelta
    import ipaddress
    now=datetime.now(timezone.utc)
    def issue(name,issuer=None):
        k=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        subject=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,name)])
        cert=(x509.CertificateBuilder().subject_name(subject).public_key(k.public_key())
              .issuer_name(issuer[0].subject if issuer else subject)
              .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
              .not_valid_after(now+timedelta(days=2))
              .add_extension(x509.BasicConstraints(ca=not issuer,path_length=None),critical=True))
        if name=='server':
            cert=cert.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),critical=False)
        cert=cert.sign(issuer[1] if issuer else k,hashes.SHA256())
        (data/(name+'.crt')).write_bytes(cert.public_bytes(ser.Encoding.PEM))
        if issuer:
            (data/(name+'.key')).write_bytes(k.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.TraditionalOpenSSL,ser.NoEncryption()))
        return cert,k
    ca=issue('ca')
    issue('server',ca)
    issue('demo',ca)
    hba=data/'pg_hba.conf'
    hba.write_bytes(b'hostssl postgres demo 127.0.0.1/32 cert\n'+hba.read_bytes())
    with (data/'postgresql.conf').open('a',encoding='ascii') as f:
        print("\nssl = on\nssl_ca_file = 'ca.crt'\nshared_buffers = '32MB'\nmax_connections = 40",file=f)
    return dict(sslmode='verify-full',sslrootcert='data/ca.crt',sslcert='data/demo.crt',sslkey='data/demo.key')

def run(t):
    os.chdir(t)
    print('Контакт   /   Подготовка локальной PostgreSQL…',flush=True)
    pg=t/'postgres'
    unpack('postgres.zip',pg)
    bindir=pg/'bin'
    backup='--backup' in sys.argv
    proc=None
    if backup:
        print('Запасной режим: готовая пустая PostgreSQL + pgAdmin',flush=True)
        unpack('empty-pg.zip',t/'data')
        pw=secrets.token_hex(18)
        dbport=port()
        pgexe=bindir/'postgres.exe'
        tls=setup_tls(t/'data')
        opts=dict(cwd=t,creationflags=subprocess.CREATE_NO_WINDOW,
                  env=dict(os.environ,PATH=str(bindir)+os.pathsep+os.environ.get('PATH','')))
        import ctypes
        controlled=bool(ctypes.windll.shell32.IsUserAnAdmin())
        with (t/'commands.log').open('ab') as log:
            if controlled:
                print('Окно с повышенными правами. Запуск PostgreSQL через pg_ctl.',flush=True)
                subprocess.run([bindir/'pg_ctl.exe','-D','data','-l','server.log','-o',f'-h 127.0.0.1 -p {dbport}','-w','start'],
                    stdin=subprocess.DEVNULL,stdout=log,stderr=log,check=True,timeout=90,**opts)
            else:
                proc=subprocess.Popen([pgexe,'-D','data','-h','127.0.0.1','-p',str(dbport)],
                    stdin=subprocess.DEVNULL,stdout=log,stderr=log,**opts)
    else:
        for name in ('initdb.exe','postgres.exe','pg_ctl.exe','libpq.dll','vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll','libssl-3-x64.dll','libcrypto-3-x64.dll','libintl-8.dll','libiconv-2.dll','icuuc78.dll','icudt78.dll'):
            if not (bindir/name).is_file():
                raise FileNotFoundError('После распаковки отсутствует '+name+'. Проверьте комплектность папки.')
        probe="import ctypes,sys,os; d=os.add_dll_directory(sys.argv[1]); ctypes.WinDLL(os.path.join(sys.argv[1],'libpq.dll'))"
        subprocess.run([sys.executable,'-I','-B','-c',probe,str(bindir)],check=True,timeout=20)
        pgenv=dict(os.environ,PATH=str(bindir)+os.pathsep+os.environ.get('PATH',''))
        def pgcmd(name,*args):
            with (t/'commands.log').open('ab') as log:
                subprocess.run([pg/'bin'/(name+'.exe'),*args],cwd=t,env=pgenv,stdin=subprocess.DEVNULL,stdout=log,stderr=log,check=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
        pw=secrets.token_hex(18)
        (t/'key').write_text(pw,encoding='ascii')
        pgcmd('initdb','-D','data','-U','demo','--pwfile','key','-A','scram-sha-256','--no-locale','--no-sync','-E','UTF8')
        dbport=port()
        pgcmd('pg_ctl','-D','data','-l','server.log','-o',f'-h 127.0.0.1 -p {dbport}','-w','start')
    server=child=None
    try:
        import psycopg2
        if backup:
            for _ in range(120):
                if proc and proc.poll() is not None:raise RuntimeError('Не удалось запустить PostgreSQL.')
                try:
                    dbconn=psycopg2.connect(host='127.0.0.1',port=dbport,user='demo',dbname='postgres',connect_timeout=3,**tls)
                    break
                except psycopg2.OperationalError:
                    if _==119:raise
                    time.sleep(.25)
            with contextlib.closing(dbconn):
                dbconn.autocommit=True
                dbconn.cursor().execute('ALTER ROLE demo PASSWORD %s',(pw,))
            (t/'data/demo.key').unlink()
            print('PostgreSQL запущена.',flush=True)
        conn=psycopg2.connect(host='127.0.0.1',port=dbport,user='demo',password=pw,dbname='postgres')
        conn.autocommit=True
        conn.cursor().execute('CREATE DATABASE contact')
        conn.close()
        os.environ.update(SECRET_KEY=secrets.token_hex(32),PROFILE_KEY=Fernet.generate_key().decode(),DATABASE_URL=f'postgresql+psycopg2://demo:{pw}@127.0.0.1:{dbport}/contact',LOCAL_HTTP='1')
        from app import app,db,User,bcrypt
        from werkzeug.serving import make_server
        logging.getLogger('werkzeug').setLevel(logging.ERROR)
        app.config['SESSION_COOKIE_NAME']='contact_'+secrets.token_hex(6)
        print('Загрузка 5000 учебных аренд…',flush=True)
        res=app.test_cli_runner().invoke(args=['seed'],catch_exceptions=False)
        if res.exit_code: raise RuntimeError(res.output)
        password=secrets.token_hex(6)
        viewer=secrets.token_hex(16)
        with app.app_context():
            for login,role in [('admin','admin'),('student','client')]:
                db.session.add(User(login=login,role=role,password=bcrypt.hashpw(password.encode(),bcrypt.gensalt(12))))
            db.session.commit()
            db.session.execute(db.text("CREATE ROLE reader LOGIN PASSWORD '"+viewer+"'"))
            db.session.execute(db.text("GRANT CONNECT ON DATABASE contact TO reader"))
            db.session.execute(db.text("GRANT USAGE ON SCHEMA public TO reader"))
            db.session.execute(db.text("GRANT SELECT ON rental,bank,station,event TO reader"))
            db.session.execute(db.text("GRANT SELECT(id,login,role,blocked) ON users TO reader"))
            db.session.commit()
        server=make_server('127.0.0.1',0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        url=f'http://127.0.0.1:{server.server_port}/'
        if not ready(url): raise RuntimeError('Сайт не отвечает')
        print('\nСайт  '+url,flush=True)
        if not test:
            print('Клиент   student      Администратор   admin\nПароль для обоих учебных входов  '+password+'\n')
            webbrowser.open(url)
        print('Подготовка pgAdmin… Оставьте это окно открытым.',flush=True)
        import http.cookiejar
        adminport=port()
        key=secrets.token_urlsafe(27)
        pgurl=f'http://127.0.0.1:{adminport}/?key={key}'
        (t/'passfile').write_text(f'127.0.0.1:{dbport}:*:reader:{viewer}\n',encoding='ascii')
        config={'Name':'Kontakt','Group':'Servers','Host':'127.0.0.1','Port':dbport,'MaintenanceDB':'contact','Username':'reader','SSLMode':'prefer','ConnectionParameters':{'passfile':str(t/'passfile'),'sslmode':'prefer'}}
        (t/'servers.json').write_text(json.dumps({'Servers':{'1':config}}),encoding='utf8')
        env=dict(os.environ,PGPASSFILE=str(t/'passfile'),PGADMIN_INT_PORT=str(adminport),PGADMIN_INT_KEY=key)
        for k in ('DATABASE_URL','SECRET_KEY','PROFILE_KEY'):env.pop(k,None)
        adm=t/'adm'
        pgarchive=t/'pgadmin.zip'
        with pgarchive.open('wb') as dest:
            for part in sorted(base.glob('pgadmin.part*')):
                with part.open('rb') as source:shutil.copyfileobj(source,dest)
        with zipfile.ZipFile(pgarchive) as archive:
            files=archive.infolist()
            for idx,file in enumerate(files):
                archive.extract(file,adm)
                if idx and idx%2000==0:print('pgAdmin   '+str(idx*100//len(files))+' %',flush=True)
        with (t/'admin.log').open('wb') as log:
            child=subprocess.Popen([sys.executable,'-I','-B','-X','utf8',base/'admin.py',adm],env=env,cwd=t,stdout=log,stderr=log,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        op=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        opened=False
        for _ in range(160):
            if child.poll() is not None:break
            try:
                with op.open(pgurl,timeout=4) as resp:
                    if resp.status==200:
                        opened=True
                        break
            except Exception:
                time.sleep(.5)
        if not opened:
            if test:raise RuntimeError('pgAdmin не запустился')
            print('pgAdmin не открылся. Сайт доступен по адресу выше.')
            input('Для остановки сайта нажмите Enter. ')
            return
        print('pgAdmin   →   Servers   →   Kontakt   →   Databases   →   contact',flush=True)
        if test:
            import sqlite3
            dbfile=next(t.rglob('pgadmin4.db'))
            with contextlib.closing(sqlite3.connect(dbfile)) as sq:
                print(sq.execute('select name,port,maintenance_db,username from server').fetchall())
            conn=psycopg2.connect(host='127.0.0.1',port=dbport,user='reader',password=viewer,dbname='contact')
            cur=conn.cursor()
            cur.execute('select count(*) from rental')
            assert cur.fetchone()[0]==5000
            import re
            client=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            def post(path,**values):
                page=client.open(url).read().decode()
                values['csrf_token']=re.search(r'name="csrf_token" type="hidden" value="([^"]+)"',page)[1]
                return client.open(url+path,urllib.parse.urlencode(values).encode()).read().decode()
            post('account/login',login='student',password=password)
            post('rent/1',station='1')
            cur.execute('select id from rental where finish is null')
            rid=cur.fetchone()[0]
            post('return/'+str(rid),station='3')
            cur.execute('select destination from rental where id=%s',(rid,))
            assert cur.fetchone()[0]==3
            cur.execute((base.parent/'Показать аренды.sql').read_text(encoding='utf-8-sig'))
            assert cur.fetchone()[0]==rid
            conn.close()
            print('OK 5000, rent, return, pgAdmin',flush=True)
        else:
            webbrowser.open(pgurl)
            print('Пароль reader на случай запроса в pgAdmin   '+viewer)
            while True:
                k=input('\n1 — открыть сайт, 2 — pgAdmin, 0 — остановить стенд: ').strip()
                if k=='0':break
                if k=='1':webbrowser.open(url)
                if k=='2':webbrowser.open(pgurl)
    finally:
        if child and child.poll() is None:child.terminate();child.wait(timeout=10)
        if server:server.shutdown();server.server_close()
        if not backup:
            pgcmd('pg_ctl','-D','data','-m','fast','-w','stop')
        elif not proc or proc.poll() is None:
            try:
                if (bindir/'libpq.dll').exists() and (bindir/'pg_ctl.exe').exists():
                    subprocess.run([bindir/'pg_ctl.exe','-D','data','-m','fast','-w','stop'],
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20,**opts)
                    if proc:proc.wait(timeout=4)
            except (OSError,subprocess.TimeoutExpired):pass
            finally:
                if proc and proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)

with tempfile.TemporaryDirectory(prefix='kontakt-',ignore_cleanup_errors=True) as folder:
    t=Path(folder)
    try:run(t)
    except KeyboardInterrupt:print('Остановка.')
    except Exception:
        import re
        print('Ошибка запуска. Подробности PostgreSQL',flush=True)
        for n in ('commands.log','server.log'):
            if (t/n).exists():
                msg=(t/n).read_text(encoding='utf-8',errors='replace')
                for line in msg.splitlines()[-12:]:
                    if not re.search('password|secret|key=|postgresql://|statement:',line,re.I):
                        print(line,flush=True)
        print('Запускайте обычным двойным щелчком без прав администратора.')
        print('Для демонстрации сайта без базы PostgreSQL откройте «Только сайт.cmd».' if '--backup' in sys.argv else 'При ошибке PostgreSQL откройте «Запасной запуск.cmd» с готовой базой и pgAdmin.')
        traceback.print_exc()
        sys.exit(1)
    finally:os.chdir(base)
print('Стенд остановлен.')
