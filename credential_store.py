"""Local encryption key, separate from SQLite and restricted to the OS user."""
import os
from pathlib import Path
from threading import Lock
from cryptography.fernet import Fernet

_key_lock=Lock()

def cipher():
    db=Path(os.getenv('AGENT_LIBRARY_DB', str(Path(__file__).parent/'data'/'library.sqlite3')))
    path=Path(os.getenv('CONNECTION_KEY_PATH',str(db.with_suffix('.key'))))
    path.parent.mkdir(parents=True,exist_ok=True)
    with _key_lock:
        if not path.exists():
            try:
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd,'wb') as output:
                    output.write(Fernet.generate_key())
        os.chmod(path,0o600)
        return Fernet(path.read_bytes())

def encrypt(value):
    return cipher().encrypt(value.encode()).decode() if value else ''

def decrypt(value):
    return cipher().decrypt(value.encode()).decode() if value else ''
