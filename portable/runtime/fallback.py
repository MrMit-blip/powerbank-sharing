from pathlib import Path
import os,sys,logging,secrets,webbrowser,threading,tempfile
from cryptography.fernet import Fernet
from werkzeug.serving import make_server
def main():
    print('Запасной режим — сайт с временной SQLite без pgAdmin. Подготовка 5000 аренд…',flush=True)
    with tempfile.TemporaryDirectory(prefix='contact-sqlite-') as td:
        os.environ.update(SECRET_KEY=secrets.token_hex(32),PROFILE_KEY=Fernet.generate_key().decode(),DATABASE_URL='sqlite:///'+(Path(td)/'demo.db').as_posix(),LOCAL_HTTP='1')
        from app import app,db,User,bcrypt
        app.config['SESSION_COOKIE_NAME']='demo_'+secrets.token_hex(6)
        logging.getLogger('werkzeug').setLevel(logging.ERROR)
        result=app.test_cli_runner().invoke(args=['seed'],catch_exceptions=False)
        if result.exit_code:raise RuntimeError(result.output)
        password=secrets.token_hex(6)
        with app.app_context():
            for login,role in [('admin','admin'),('student','client')]:
                db.session.add(User(login=login,role=role,password=bcrypt.hashpw(password.encode(),bcrypt.gensalt(12))))
            db.session.commit()
            engine=db.engine
        with make_server('127.0.0.1',0,app,threaded=True) as server:
            url=f'http://127.0.0.1:{server.server_port}/'
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                if '--check' in sys.argv:
                    import urllib.request
                    assert urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=5).status==200
                    with engine.connect() as c:
                        assert c.exec_driver_sql('select count(*) from rental').scalar()==5000
                    print('SQLite HTTP 200, 5000 OK')
                else:
                    print('Сайт  '+url)
                    print('Логины student и admin. Учебный пароль  '+password)
                    webbrowser.open(url)
                    input('Оставьте окно открытым. Для остановки нажмите Enter. ')
            finally:
                server.shutdown()
                engine.dispose()
if __name__=='__main__':main()
