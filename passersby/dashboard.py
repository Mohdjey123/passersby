"""The live dashboard: a small page on this computer only, reading what the
runs wrote. It works during a run and afterwards."""
from __future__ import annotations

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
        if at.path == '/data.json':
            run = parse_qs(at.query).get('run', [None])[0]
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
