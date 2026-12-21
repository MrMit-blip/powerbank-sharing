"""Изолированное приложение для проверки коллекции Postman."""
import os
import secrets
from cryptography.fernet import Fernet

os.environ.update(DATABASE_URL='sqlite://', LOCAL_HTTP='1',
                  SECRET_KEY=secrets.token_hex(32), PROFILE_KEY=Fernet.generate_key().decode())
from app import app


def prepare():
    password = secrets.token_urlsafe(24)
    runner = app.test_cli_runner()
    runner.invoke(args=['seed'], catch_exceptions=False)
    result = runner.invoke(args=['init-admin'], input=password+'\n'+password+'\n',
                           catch_exceptions=False)
    if result.exit_code:
        raise RuntimeError('Не удалось создать администратора стенда.')
    return password


if __name__ == '__main__':
    print('Только для локальной коллекции Postman. Данные исчезнут при остановке.')
    print('adminPassword:', prepare(), flush=True)
    app.run(host='127.0.0.1', port=5051, use_reloader=False, threaded=False)

