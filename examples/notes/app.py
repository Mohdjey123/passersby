"""A small notes app with twelve bugs planted on purpose, for trying Passersby.
`--fixed` runs it without them. Only for this computer, and not an example of
how to write an app."""
import argparse
import hashlib
import html
import json
import re
import secrets
import sqlite3
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

a = argparse.ArgumentParser()
a.add_argument('--port', type=int, default=8123)
a.add_argument('--data', type=Path, default=Path('.'))
a.add_argument('--fixed', action='store_true')
args = a.parse_args()
BUGS = not args.fixed

lock = threading.Lock()
db = sqlite3.connect(args.data / 'notes.db', check_same_thread=False)
db.executescript('''CREATE TABLE IF NOT EXISTS people(name TEXT PRIMARY KEY, password TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT, title TEXT, colour TEXT, form TEXT, deleted INT DEFAULT 0, UNIQUE(owner, form));''')
colours = {}   # bug 1: colours are only kept in memory, and gone after a restart


def ask(sql, *values):
    with lock:
        rows = db.execute(sql, values).fetchall()
        db.commit()
        return rows


def hashed(name, password):
    return hashlib.sha256(f'{name}/{password}'.encode()).hexdigest()


class Refused(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def add(owner, title, colour, form=None):
    if not title.strip() and not (BUGS and form is None):         # bug 2: the API takes empty titles
        raise Refused(400, 'Please enter a title')
    if len(title) > 200:
        if BUGS:                                                  # bug 3: long titles break it
            raise ValueError('value too long for column title')
        raise Refused(400, 'A title has at most 200 characters')
    if BUGS:                                                      # bug 4: a double click makes two notes
        form = None
    with lock:
        db.execute('INSERT OR IGNORE INTO notes(owner, title, colour, form) VALUES(?,?,?,?)', (owner, title, '' if BUGS else colour, form))
        new = db.execute('SELECT max(id) FROM notes WHERE owner = ?', (owner,)).fetchone()[0]
        db.commit()
    colours[new] = colour
    return new


def note(row):
    return {'id': row[0], 'title': row[1], 'colour': colours.get(row[0], '') if BUGS else row[2]}


def notes(owner, search=''):
    # bug 5: the search still finds what was deleted
    gone = '' if BUGS and search else 'AND deleted = 0'
    return [note(r) for r in ask(f'SELECT id, title, colour FROM notes WHERE owner = ? {gone} ORDER BY id DESC', owner) if search.lower() in r[1].lower()]


def page(title, body, who):
    menu = f'<nav><a href="/">Notes</a> <a href="/settings">Settings</a> <a href="/help">Help</a> <span>{html.escape(who)}</span> <form method="post" action="/logout"><button>Sign out</button></form></nav>' if who else ''
    wide = '<div style="width:700px">Tip: press and hold a note to see more.</div>' if BUGS else ''     # bug 6: too wide for a phone
    icon = '<button onclick="document.body.classList.toggle(\'big\')"><svg width="12" height="12"><circle cx="6" cy="6" r="5"/></svg></button>' if BUGS and who else ''   # bug 7: a button without a name
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{title}</title>
<style>body {{ font: 16px sans-serif; margin: 16px; overflow-wrap: anywhere }} .big {{ font-size: 20px }} form {{ display: inline }}</style></head><body>{menu}{icon}<h1>{title}</h1>{body}{wide}</body></html>'''


SIGN = '''<p>{message}</p><form method="post" action="/{where}"><label>Name <input name="name"></label> <label>Password <input name="password" type="password"></label> <button>{button}</button></form> <a href="{other}">{link}</a>'''


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *_):
        pass

    def answer(self, status, body, kind='text/html; charset=utf-8', **headers):
        data = body.encode()
        self.send_response(status)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(data)), **headers}.items():
            self.send_header(k.replace('_', '-'), v)
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, data):
        self.answer(status, json.dumps(data), 'application/json')

    def to(self, where, **headers):
        self.answer(303, '', Location=where, **headers)

    def handle_all(self):
        size = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(size)
        at = urlsplit(self.path)
        self.api = at.path.startswith('/api/')
        try:
            token = SimpleCookie(self.headers.get('Cookie', '')).get('session')
            who = ask('SELECT name FROM sessions WHERE token = ?', token.value) if token else []
            self.route(self.command, at.path, {k: v[0] for k, v in parse_qs(at.query).items()}, raw, who[0][0] if who else '')
        except Refused as e:
            if self.api:
                self.json(e.status, {'error': e.message})
            else:
                self.answer(e.status, page('Notes', f'<p>{html.escape(e.message)}</p><a href="/">Back</a>', ''))
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            text = f'Traceback: {type(e).__name__} in {Path(__file__).name}: {e}' if BUGS else 'Something went wrong. Please try again.'   # bug 8: errors show the inside of the app
            self.json(500, {'error': text}) if self.api else self.answer(500, text)

    do_GET = do_POST = do_DELETE = handle_all

    def route(self, method, path, query, raw, who):
        text = raw.decode()
        form = {k: v[0] for k, v in parse_qs(text, keep_blank_values=True).items()} if text and not self.api else {}
        if self.api and text:
            try:
                form = json.loads(text)
            except ValueError as e:
                raise Refused(400, 'This is not JSON') from e
        if method == 'POST' and path in ('/signup', '/login', '/api/signup', '/api/login'):
            name, password = str(form.get('name', '')), str(form.get('password', ''))
            if path.endswith('signup'):
                if not name or len(password) < 8:
                    raise Refused(400, 'A name, and a password of at least 8 characters, are needed')
                ask('INSERT OR IGNORE INTO people VALUES(?,?)', name, hashed(name, password))
                # Twice by the same person is a double click, not a taken name.
                if not ask('SELECT 1 FROM people WHERE name = ? AND password = ?', name, hashed(name, password)):
                    raise Refused(409, 'This name is taken')
            elif not ask('SELECT 1 FROM people WHERE name = ? AND password = ?', name, hashed(name, password)):
                if self.api:
                    raise Refused(401, 'Wrong name or password')
                return self.answer(401, page('Sign in', SIGN.format(message='Wrong name or password', where='login', button='Sign in', other='/signup', link='New here?'), ''))
            token = secrets.token_hex(16)
            ask('INSERT INTO sessions VALUES(?,?)', token, name)
            cookie = f'session={token}; HttpOnly; SameSite=Lax; Path=/'
            if not self.api:
                return self.to('/', Set_Cookie=cookie)
            return self.answer(200, '{"ok": true}', 'application/json', Set_Cookie=cookie)
        if path == '/signup':
            return self.answer(200, page('Sign up', SIGN.format(message='Welcome', where='signup', button='Sign up', other='/login', link='Sign in instead'), ''))
        if path == '/login':
            return self.answer(200, page('Sign in', SIGN.format(message='', where='login', button='Sign in', other='/signup', link='New here?'), ''))
        if not who:
            if self.api:
                raise Refused(401, 'Please sign in')
            return self.to('/login')

        if path == '/logout' and method == 'POST':
            ask('DELETE FROM sessions WHERE name = ?', who)
            return self.to('/login')
        if path == '/api/notes' and method == 'GET':
            return self.json(200, notes(who, query.get('search', '')))
        if path == '/api/notes' and method == 'POST':
            return self.json(201, {'id': add(who, str(form.get('title', '')), str(form.get('colour', '')))})
        if m := re.fullmatch(r'/api/notes/(\d+)', path):
            row = ask('SELECT id, title, colour, owner FROM notes WHERE id = ? AND deleted = 0', int(m[1]))
            if not row or (row[0][3] != who and not (BUGS and method == 'GET')):   # bug 9: anyone can read anyone's notes
                raise Refused(404, 'There is no such note')
            if method == 'DELETE':
                ask('UPDATE notes SET deleted = 1 WHERE id = ?', int(m[1]))
                return self.json(200, {'ok': True})
            return self.json(200, note(row[0]))
        if path == '/notes' and method == 'POST':
            try:
                add(who, form.get('title', ''), form.get('colour', ''), form.get('form', ''))
            except Refused as e:
                return self.answer(400, self.home(who, e.message))
            if form.get('title', '').strip():
                time.sleep(0.25)   # a little slow, so people have time to click twice
            return self.to('/')
        if path == '/delete' and method == 'POST':
            ask('UPDATE notes SET deleted = 1 WHERE id = ? AND owner = ?', form.get('id'), who)
            return self.to('/')
        if path == '/':
            return self.answer(200, self.home(who))
        if path == '/search':
            found = ''.join(f'<li>{html.escape(n["title"])}</li>' for n in notes(who, query.get('for', '')))
            return self.answer(200, page('Search', f'<p>{html.escape(query.get("for", ""))[:200]}</p><ul>{found or "<li>Nothing found</li>"}</ul>', who))
        if path == '/settings':
            script = '<script>showTheme()</script>' if BUGS else ''               # bug 10: a script that does not exist
            return self.answer(200, page('Settings', f'<label>Theme <select><option>Light</option><option>Dark</option></select></label>{script}', who))
        if path == '/help' and not BUGS:                                          # bug 11: the menu leads to a missing page
            return self.answer(200, page('Help', '<p>Write a title and press Add.</p>', who))
        raise Refused(404, 'There is no such page')

    def home(self, who, message=''):
        show = (lambda t: t) if BUGS else html.escape                             # bug 12: titles are put into the page as they are
        rows = ''.join(f'<li>{show(n["title"])} <small>{html.escape(n["colour"])}</small> <form method="post" action="/delete"><input type="hidden" name="id" value="{n["id"]}"><button>Delete</button></form></li>' for n in notes(who)[:60])
        return page('Notes', f'''<p role="alert">{html.escape(message)}</p><form method="post" action="/notes"><input type="hidden" name="form" value="{secrets.token_hex(8)}">
<label>Title <input name="title"></label> <label>Colour <select name="colour"><option>Blue</option><option>Green</option></select></label> <button>Add</button></form>
<form action="/search"><label>Search <input name="for"></label> <button>Find</button></form><ul>{rows}</ul>''', who)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256


print(f'Notes at http://127.0.0.1:{args.port}/', flush=True)
Server(('127.0.0.1', args.port), Handler).serve_forever()
