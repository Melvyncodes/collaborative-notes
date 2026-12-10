import argparse
import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

STATIC = Path(__file__).with_name('static')
ASSETS = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css')}
ROOM = re.compile(r'/api/notes/([A-Za-z0-9_-]{24})(/watch)?')
SESSION = re.compile(r'[a-z0-9]{32}')
MAX_NOTE = 24000
POLL_SECONDS = 12
PRESENCE_SECONDS = 30


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # Note URLs grant access, so keep them out of application logs.

    def send(self, status, payload, media='application/json'):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', media + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(data)

    def read_note(self, room):
        with closing(sqlite3.connect(self.server.db_path)) as db:
            row = db.execute('SELECT body, revision FROM notes WHERE id = ?', (room,)).fetchone()
        if row is not None:
            return {'body': row[0], 'revision': row[1]}
        return None

    def do_POST(self):
        if self.path != '/api/notes':
            return self.send(404, {'error': 'Page not found.'})
        if self.headers.get_content_type() != 'application/json':
            return self.send(415, {'error': 'Expected a JSON request.'})
        room = secrets.token_urlsafe(18)
        with closing(sqlite3.connect(self.server.db_path)) as db, db:
            db.execute("INSERT INTO notes VALUES (?, '', 0)", (room,))
        self.send(201, {'id': room, 'revision': 0, 'body': ''})

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path in ASSETS:
            name, media = ASSETS[parsed.path]
            return self.send(200, (STATIC / name).read_bytes(), media)
        match = ROOM.fullmatch(parsed.path)
        if match:
            room, watch = match.groups()
            if watch:
                return self.watch(room, parse_qs(parsed.query))
            if (note := self.read_note(room)) is not None:
                return self.send(200, note)
        self.send(404, {'error': 'Note not found.'})

    def do_PUT(self):
        match = ROOM.fullmatch(self.path)
        if not match or match[2]:
            return self.send(404, {'error': 'Note not found.'})
        if self.headers.get_content_type() != 'application/json':
            return self.send(415, {'error': 'Expected a JSON request.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 1 <= length <= MAX_NOTE * 12 + 1024:
                return self.send(413, {'error': 'Request size is out of range.'})
            data = json.loads(self.rfile.read(length))
            text, base = data['body'], data['revision']
            if (not isinstance(text, str) or len(text) > MAX_NOTE
                    or type(base) is not int or not 0 <= base < 2**63):
                raise ValueError
            text.encode('utf-8')
        except (ValueError, KeyError, TypeError):
            return self.send(400, {'error': 'Expected note text and a valid revision.'})

        room = match[1]
        with self.server.changed:
            with closing(sqlite3.connect(self.server.db_path)) as db, db:
                result = db.execute('''UPDATE notes SET body = ?, revision = revision + 1
                    WHERE id = ? AND revision = ? AND body != ?''', (text, room, base, text))
                updated = bool(result.rowcount)
            latest = self.read_note(room)
            if updated:
                self.server.changed.notify_all()
        if latest is None:
            return self.send(404, {'error': 'Note not found.'})
        self.send(200 if latest['body'] == text else 409, latest)

    def watch(self, room, query):
        session = query.get('session', [''])[0]
        name = query.get('name', [''])[0].strip()
        previous = query.get('cursor', [''])[0]
        if not SESSION.fullmatch(session) or not 1 <= len(name) <= 32:
            return self.send(400, {'error': 'A valid session and display name are required.'})
        with self.server.changed:
            note = self.read_note(room)
            if note is None:
                status, result = 404, {'error': 'Note not found.'}
            else:
                status, result = 200, self.wait_for_change(room, session, name, previous, note)
        self.send(status, result)

    def wait_for_change(self, room, session, name, previous, note):
        changed = self.server.changed
        presence = self.server.presence
        now = time.monotonic()
        for key, (_, expires) in list(presence.items()):
            if expires <= now:
                del presence[key]
        key = (room, session)
        old_name, _ = presence.get(key, ('', 0))
        presence[key] = (name, now + PRESENCE_SECONDS)
        if old_name != name:
            changed.notify_all()

        deadline = now + POLL_SECONDS
        while True:
            now = time.monotonic()
            peers = sorted((peer_id, display_name)
                           for (note_id, peer_id), (display_name, expires) in presence.items()
                           if note_id == room and peer_id != session and expires > now)
            state = json.dumps([note['revision'], peers], separators=(',', ':')).encode()
            cursor = hashlib.sha256(state).hexdigest()
            if cursor != previous or now >= deadline:
                return {**note, 'cursor': cursor, 'peers': [display_name for _, display_name in peers]}
            changed.wait(min(deadline - now, 2))
            note = self.read_note(room)


def create_server(db_path, address=('127.0.0.1', 0)):
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS notes (
            id TEXT PRIMARY KEY, body TEXT NOT NULL, revision INTEGER NOT NULL)''')
    server = ThreadingHTTPServer(address, Handler)
    server.db_path = db_path
    server.changed = threading.Condition()
    server.presence = {}
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run Margin Notes.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8001)
    parser.add_argument('--db', type=Path, default=Path('notes.sqlite3'))
    options = parser.parse_args()
    with create_server(options.db, (options.host, options.port)) as server:
        print(f'Margin Notes · http://{options.host}:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
