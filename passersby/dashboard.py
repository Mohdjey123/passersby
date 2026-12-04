"""The live dashboard: a small page on this computer only, reading what the
runs wrote. It works during a run and afterwards."""
from __future__ import annotations

import csv
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .config import OUT, RUNNING
from .report import PAGE

TYPES = {'.json': 'application/json', '.png': 'image/png', '.html': 'text/html; charset=utf-8', '.csv': 'text/csv; charset=utf-8', '.jsonl': 'text/plain; charset=utf-8'}


def newest(out: Path = OUT) -> Path | None:
    runs = [d for at in (out, RUNNING) if at.exists() for d in at.iterdir() if (d / 'live.json').exists()]
    return max(runs, key=lambda d: (d / 'live.json').stat().st_mtime, default=None)


ABOUT = ('name', 'username', 'role', 'experience', 'device', 'browser', 'android', 'navigation', 'interests', 'skill', 'patience', 'attention', 'curiosity', 'caution', 'persistence', 'typing_cpm', 'sessions', 'limited')
STEP = ('at', 'sitting', 'their_time', 'goal', 'feature', 'action', 'request', 'input', 'slip', 'expected', 'status', 'error', 'message', 'ok', 'ms', 'device')
MOST_STEPS = 3000  # of one person, the newest


class Crowd:
    """Who did what in one run: read from events.jsonl as it grows, so the
    dashboard can show each person during the run and after it."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.Lock()
        self.read_to = 0
        self.first = None
        self.people: dict[str, dict] = {}
        self.lines: dict[str, list[int]] = {}   # person -> where their lines start
        self.about: dict[str, dict] = {}
        self.ended_from_table = False

    def update(self):
        if not self.about and (self.folder / 'people.json').is_file():
            try:
                self.about = {p['id']: {k: p.get(k) for k in ABOUT} for p in json.loads((self.folder / 'people.json').read_text(encoding='utf-8'))}
            except (ValueError, OSError):
                pass
        f = self.folder / 'events.jsonl'
        if not f.is_file():
            return
        with open(f, 'rb') as h:
            h.seek(self.read_to)
            while True:
                start = h.tell()
                line = h.readline()
                if not line.endswith(b'\n'):
                    break  # still being written
                self.read_to = h.tell()
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict) or not e.get('person'):
                    continue
                self.seen(e, start)
        # Runs from before sittings were ended in the events file.
        if not self.ended_from_table and self.over() and (self.folder / 'sessions.csv').is_file():
            self.ended_from_table = True
            with open(self.folder / 'sessions.csv', encoding='utf-8-sig', newline='') as h:
                for row in csv.DictReader(h):
                    p = self.people.get(row.get('person'))
                    if p and row.get('id') not in p['ended']:
                        p['ended'][row['id']] = {'ended': row.get('outcome'), 'why': row.get('why')}

    def seen(self, e: dict, start: int):
        who = e['person']
        p = self.people.get(who)
        if p is None:
            p = self.people[who] = {'steps': 0, 'slips': 0, 'went wrong': 0, 'sittings': [], 'ended': {}, 'last': e.get('at'), 'doing': '', 'goal': ''}
            self.lines[who] = []
        if self.first is None:
            self.first = e.get('at')
        p['last'] = e.get('at') or p['last']
        sitting = e.get('sitting')
        if sitting and sitting not in p['sittings']:
            p['sittings'].append(sitting)
        self.lines[who].append(start)
        if 'ended' in e:
            p['ended'][sitting] = {'ended': e['ended'], 'why': e.get('why')}
            return
        p['steps'] += 1
        p['slips'] += bool(e.get('slip'))
        p['went wrong'] += e.get('ok') is False
        p['doing'], p['goal'] = e.get('action') or '', e.get('goal') or ''

    def everyone(self) -> dict:
        with self.lock:
            self.update()
            over = self.over()
            rows = []
            for who in sorted(set(self.about) | set(self.people)):
                a, p = self.about.get(who, {}), self.people.get(who)
                row = {'person': who, 'name': a.get('name'), 'experience': a.get('experience'), 'how': how(a)}
                if p is None:
                    rows.append(row | {'now': 'not here', 'sittings': 0, 'steps': 0, 'slips': 0, 'went wrong': 0})
                    continue
                end = p['ended'].get(p['sittings'][-1]) if p['sittings'] else None
                if not end and over:  # stopped early, or the checks at the end of older runs
                    end = next((p['ended'][s] for s in reversed(p['sittings']) if s in p['ended']), {'ended': 'run over'})
                rows.append(row | {'now': end['ended'] if end else 'using it', 'sittings': len(p['sittings']), 'steps': p['steps'], 'slips': p['slips'], 'went wrong': p['went wrong'],
                                   'goal': p['goal'], 'last step': p['doing'], 'last seen (s)': round((p['last'] or 0) - (self.first or 0))})
            return {'run': self.folder.name, 'people': rows}

    def one(self, who: str) -> dict | None:
        with self.lock:
            self.update()
            if who not in self.people and who not in self.about:
                return None
            p = self.people.get(who) or {'sittings': [], 'ended': {}}
            starts = self.lines.get(who, [])
            skipped = max(0, len(starts) - MOST_STEPS)
            steps = []
            if starts:
                with open(self.folder / 'events.jsonl', 'rb') as h:
                    for start in starts[skipped:]:
                        h.seek(start)
                        try:
                            e = json.loads(h.readline())
                        except ValueError:
                            continue
                        if 'ended' not in e:
                            steps.append({k: e[k] for k in STEP if e.get(k) not in (None, '')} | {'at': round((e.get('at') or 0) - (self.first or 0), 1)})
            return {'run': self.folder.name, 'person': who, 'about': self.about.get(who, {}),
                    'sittings': [{'sitting': s, **p['ended'].get(s, {'ended': 'run over' if self.over() else None})} for s in p['sittings']], 'steps': steps, 'left out': skipped}

    def over(self) -> bool:
        return (self.folder / 'summary.json').is_file()


def how(about: dict) -> str:
    return f'browser, {about.get("device")}' if about.get('browser') else f'Android {about.get("device")}' if about.get('android') else 'API'


CROWDS: dict[Path, Crowd] = {}
CROWDS_LOCK = threading.Lock()


def crowd(folder: Path) -> Crowd:
    with CROWDS_LOCK:
        for gone in [k for k in CROWDS if not k.exists()]:  # a run moved from running/ to out/
            del CROWDS[gone]
        if folder not in CROWDS:
            CROWDS[folder] = Crowd(folder)
        return CROWDS[folder]


class Handler(BaseHTTPRequestHandler):
    out = OUT

    def do_GET(self):
        # Only for this computer, also against pages that point their own
        # name at it.
        if self.headers.get('Host', '').rsplit(':', 1)[0] not in ('127.0.0.1', 'localhost'):
            return self.answer(403, b'', 'text/plain')
        at = urlsplit(self.path)
        if at.path == '/':
            return self.answer(200, PAGE.read_bytes(), TYPES['.html'])
        query = parse_qs(at.query)
        run = query.get('run', [None])[0]
        if at.path in ('/people.json', '/person.json'):
            folder = self.inside(run) if run else newest(self.out)
            if not folder or not folder.is_dir():
                return self.answer(404, b'No such run', 'text/plain')
            data = crowd(folder).everyone() if at.path == '/people.json' else crowd(folder).one(query.get('person', [''])[0])
            if data is None:
                return self.answer(404, b'No such person', 'text/plain')
            return self.answer(200, json.dumps(data, ensure_ascii=False, default=str).encode(), TYPES['.json'])
        if at.path == '/data.json':
            folder = self.inside(run) if run else newest(self.out)
            f = folder / 'live.json' if folder else None
        elif at.path.startswith('/runs/'):
            f = self.inside(unquote(at.path[6:]))
        else:
            f = None
        if f and f.is_file() and f.suffix in TYPES:
            for _ in range(5):
                try:
                    return self.answer(200, f.read_bytes(), TYPES[f.suffix])
                except PermissionError:  # being replaced just now
                    time.sleep(0.05)
            return self.answer(503, b'Try again', 'text/plain')
        return self.answer(404, b'Nothing here', 'text/plain')

    def inside(self, name: str) -> Path | None:
        for at in (self.out.resolve(), RUNNING.resolve()):
            f = (at / name).resolve()
            if at in f.parents and f.exists():
                return f
        return None

    def answer(self, status: int, body: bytes, kind: str):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def serve(port: int = 0, wait: bool = True, out: Path = OUT) -> ThreadingHTTPServer:
    handler = type('H', (Handler,), {'out': out})
    server = ThreadingHTTPServer(('127.0.0.1', port), handler)
    print(f'Dashboard: http://127.0.0.1:{server.server_address[1]}/', flush=True)
    if wait:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    else:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
