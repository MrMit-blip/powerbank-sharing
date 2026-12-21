from pathlib import Path
import secrets
from cryptography.fernet import Fernet
with Path(__file__).with_name('.env').open('x') as out:
    print('SECRET_KEY='+secrets.token_hex(32), 'PROFILE_KEY='+Fernet.generate_key().decode(),
          'DATABASE_URL=sqlite:///demo.db', 'LOCAL_HTTP=1', sep='\n', file=out)

