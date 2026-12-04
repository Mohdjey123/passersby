"""Writes down everything the simulated people do, without secrets."""
from __future__ import annotations

import json
import platform
import re
import time
from collections import Counter, deque
from pathlib import Path

SECRET_KEYS = re.compile(r'password|passwd|secret|token|^code$|recovery|ticket|authorization|access_key|credential|^uri$|^link$|link_path|^urls$|^url$', re.I)
SECRET_TEXT = [
    (re.compile(r'Sim-[0-9a-f]{12}-pw', re.I), '[hidden]'),  # made-up passwords, see target.py
    (re.compile(r'(ticket=)[^&\s"\']+'), r'\1[hidden]'),
    (re.compile(r'("(?:recovery_codes?|recovery_key|password|token|secret|ticket|local_token|uri)"[: ]+)(\[[^\]]*\]?|"[^"]*"?)'), r'\1"[hidden]"'),
    (re.compile(r'(Bearer|Basic)\s+[\w.~+/=-]+', re.I), r'\1 [hidden]'),
    (re.compile(r'\b[0-9a-f]{64}\b'), '[hidden 64 hex]'),
]
HOME = str(Path.home())
HOME_TEXT = re.compile('|'.join({re.escape(HOME), re.escape(HOME.replace('\\', '/')), re.escape(HOME.replace('\\', '\\\\'))}), re.I)
COMPUTER = re.compile(f'(?<![A-Za-z0-9]){re.escape(platform.node())}(?![A-Za-z0-9])', re.I) if len(platform.node()) > 3 and platform.node().lower() != 'localhost' else None


def hide(pattern: str, put: str = '[hidden]'):
    """More that must never be written down, such as the app's own tokens."""
    SECRET_TEXT.append((re.compile(pattern), put))


def redact_text(text: str) -> str:
    for pattern, put in SECRET_TEXT:
        text = pattern.sub(put, text)
    text = HOME_TEXT.sub('~', text)
    return COMPUTER.sub('this-computer', text) if COMPUTER else text


def redact(value, limit: int = 400):
    """The same value without passwords, tokens or the name of this
    computer's user, and cut short."""
    if isinstance(value, dict):
        return {k: '[hidden]' if SECRET_KEYS.search(str(k)) and not (k == 'code' and isinstance(v, str) and re.fullmatch('[a-z_]+', v)) and v not in (None, '', [], {}) and not isinstance(v, (bool, int)) else redact(v, limit)
                for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return [redact(v, limit) for v in value[:8]] + ([f'… {len(value) - 8} more'] if len(value) > 8 else [])
    if isinstance(value, (bytes, bytearray)):
        return f'[{len(value)} bytes]'
    if isinstance(value, str):
        text = redact_text(value)
        return text if len(text) <= limit else f'{text[:limit]}… ({len(text)} characters)'
    return value


def percentile(values, share: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, int(len(v) * share))]


class Recorder:
    """The log of one run (`events.jsonl`) and its running totals."""

    def __init__(self, folder: Path, run: str):
        self.run = run
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.file = open(folder / 'events.jsonl', 'a', encoding='utf-8', buffering=1 << 16)
        self.started = time.time()
        self.flushed = self.started
        self.feed: deque = deque(maxlen=60)
        self.ms: dict[str, list[float]] = {}          # by feature
        self.ms_all: list[float] = []
        self.statuses: Counter = Counter()
        self.slips: Counter = Counter()               # intended mistakes, by kind
        self.slip_handled: Counter = Counter()        # … that the app dealt with properly
        self.goals: dict[str, Counter] = {}           # goal -> outcome -> times
        self.routes: Counter = Counter()              # "GET /files/{id}" -> times
        self.pages: Counter = Counter()
        self.controls: dict[str, Counter] = {}        # page -> control -> clicks
        self.controls_seen: dict[str, set] = {}
        self.sessions: list[dict] = []
        self.actions = 0
        self.requests = 0
        self.active = 0
        self.peak_active = 0
        self.in_flight = 0
        self.peak_in_flight = 0
        self.samples: list[dict] = []                 # the service's memory, CPU, …
        self.lag: list[float] = []                    # how late this program itself runs
        self.phase = 'starting'
        self.planned = 0                              # sittings
        self.people_seconds = 0.0
        self.stopped = 0                              # requests the safety rules stopped in browsers
        self.browser_memory: list[float] = []
        self.outside: Counter = Counter()             # addresses elsewhere that browsers were kept from

    def event(self, **fields):
        fields = {'at': round(time.time(), 3), 'run': self.run, **fields}
        self.actions += 1
        if fields.get('slip'):
            self.slips[fields['slip']] += 1
            if fields.get('ok'):
                self.slip_handled[fields['slip']] += 1
        self.write(fields)
        self.feed.append({k: fields.get(k) for k in ('at', 'person', 'role', 'experience', 'feature', 'action', 'slip', 'status', 'ok', 'ms')})

    def write(self, fields: dict):
        self.file.write(json.dumps(fields, ensure_ascii=False, default=str) + '\n')
        # The dashboard follows each person in this file, so it must not
        # wait long in the buffer.
        if time.time() - self.flushed > 1:
            self.file.flush()
            self.flushed = time.time()

    def timing(self, feature: str, ms: float):
        self.ms.setdefault(feature, []).append(ms)
        self.ms_all.append(ms)
        self.requests += 1

    def goal(self, name: str, outcome: str):
        self.goals.setdefault(name, Counter())[outcome] += 1

    def session_started(self):
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)

    def session_ended(self, info: dict):
        self.active -= 1
        self.sessions.append(info)
        # Not an action: how the sitting ended, for the view of each person.
        self.write({'at': round(time.time(), 3), 'run': self.run, 'person': info['person'], 'sitting': info['id'], 'ended': info['outcome'], 'why': redact_text(info.get('why') or '')[:200],
                    'goals reached': info.get('goals reached'), 'problems': info.get('problems')})

    def close(self):
        self.file.close()
