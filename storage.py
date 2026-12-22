import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


class BatchStore:
    def __init__(self, directory, folder, files):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'sessions.sqlite3'
        manifest = [(p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in files]
        self.batch = hashlib.sha256(json.dumps([str(folder), manifest]).encode()).hexdigest()
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS sessions(batch TEXT PRIMARY KEY, version INTEGER, state TEXT)')
            db.execute('INSERT OR IGNORE INTO sessions VALUES (?, 0, ?)', (self.batch, '{}'))
            db.execute('CREATE TABLE IF NOT EXISTS exports(id TEXT PRIMARY KEY, batch TEXT, frame INTEGER, box TEXT, partial INTEGER)')

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def load(self):
        with self.connection() as db:
            version, state = db.execute('SELECT version,state FROM sessions WHERE batch=?', (self.batch,)).fetchone()
            return dict(batch=self.batch, version=version, state=json.loads(state))

    def save(self, version, state):
        with self.connection() as db:
            return db.execute('UPDATE sessions SET version=version+1,state=? WHERE batch=? AND version=?',
                              (json.dumps(state), self.batch, version)).rowcount == 1

    def add_export(self, key, frame, box, partial):
        with self.connection() as db:
            db.execute('INSERT INTO exports VALUES (?,?,?,?,?)', (key,self.batch,frame,json.dumps(box),partial))

    def export(self,key):
        with self.connection() as db:
            item = db.execute('SELECT frame,box,partial FROM exports WHERE id=? AND batch=?',(key,self.batch)).fetchone()
            if item:
                return item[0], json.loads(item[1]), bool(item[2])
