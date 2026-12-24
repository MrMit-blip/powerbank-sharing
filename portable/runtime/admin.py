from pathlib import Path
import os,sys
temp=Path.cwd()
adm=Path(sys.argv[1])
sys.path[0:0]=[str(adm/'pgadmin4'),str(adm)]
os.environ.update(APPDATA=str(temp),PGADMIN_SERVER_MODE='OFF')
import builtins
builtins.SERVER_MODE=False
import config
config.UPGRADE_CHECK_ENABLED=False
config.MASTER_PASSWORD_REQUIRED=False
config.USE_OS_SECRET_STORAGE=False
config.DEFAULT_SERVER='127.0.0.1'
config.DEFAULT_SERVER_PORT=int(os.environ['PGADMIN_INT_PORT'])
import pgAdmin4
from pgadmin.utils import load_database_servers
from pgadmin.utils.constants import INTERNAL
with pgAdmin4.app.test_request_context():
    load_database_servers(str(temp/'servers.json'),None,config.DESKTOP_USER,True,INTERNAL,replace=True)
pgAdmin4.main()
