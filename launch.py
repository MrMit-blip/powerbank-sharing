"""Локальная демонстрация на SQLite. Запускается из Запуск.cmd."""
import os
from pathlib import Path
import subprocess
import sys
import webbrowser

from werkzeug.serving import make_server


def main():
    os.chdir(Path(__file__).resolve().parent)
    if not Path('.env').exists():
        if Path('instance/demo.db').exists():
            sys.exit('Для существующей базы восстановите исходный файл .env с ключами.')
        subprocess.run([sys.executable, 'setup_demo.py'], check=True)

    from app import app, db, Station
    if app.config['SQLALCHEMY_DATABASE_URI'] != 'sqlite:///demo.db':
        sys.exit('Для другой базы используйте ручной запуск из README.md.')
    if app.config['SESSION_COOKIE_SECURE']:
        sys.exit('Для локальной демонстрации по HTTP задайте LOCAL_HTTP=1 в .env.')

    with app.app_context():
        empty = not db.inspect(db.engine).has_table('station') or not Station.query.first()
    if empty:
        print('Подготовка 5000 тестовых аренд...', flush=True)
        subprocess.run([sys.executable, '-m', 'flask', '--app', 'app', 'seed'], check=True)
    subprocess.run([sys.executable, '-m', 'flask', '--app', 'app', 'upgrade'], check=True)
    subprocess.run([sys.executable, '-m', 'flask', '--app', 'app', 'init-admin'], check=True)

    with make_server('127.0.0.1', 5000, app, threaded=True) as server:
        url = 'http://127.0.0.1:5000/'
        print(f'Откройте {url} в браузере. Для остановки нажмите Ctrl+C.', flush=True)
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == '__main__':
    main()
