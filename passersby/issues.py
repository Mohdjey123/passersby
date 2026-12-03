"""Problems found, with the same problem counted once and evidence kept.

Only things the app did wrong become issues. A mistake a simulated person
makes on purpose is written down as a slip; it becomes an issue only when
the app handles it wrongly (accepts what it must refuse, loses data,
fails, or answers with something a person cannot understand).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from .record import redact

# How serious each kind of problem is, unless the check says otherwise.
KINDS = {
    'crash': 'critical',
    'data loss': 'critical',
    'data corruption': 'critical',
    'security': 'critical',
    'database': 'critical',
    'authentication': 'high',
    'broken function': 'high',
    'wrong logic': 'high',
    'api error': 'high',
    'validation': 'medium',
    'navigation': 'medium',
    'user interface': 'medium',
    'performance': 'medium',
    'memory': 'medium',
    'unexpected': 'medium',
    'accessibility': 'low',
    'confusing': 'low',
    'service log': 'low',
}
SEVERITIES = ['critical', 'high', 'medium', 'low']
KEEP = 3  # pieces of evidence per issue


def normal(text: str) -> str:
    """The text without what differs from one time to the next."""
    text = re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', '{id}', str(text), flags=re.I)
    text = re.sub(r'"[^"]*"|\'[^\']*\'|“[^”]*”', '"…"', text)
    text = re.sub(r'\d+', '#', text)
    return re.sub(r'\s+', ' ', text).strip().lower()


def fingerprint(kind: str, feature: str, title: str) -> str:
    return hashlib.sha256(f'{kind}|{feature}|{normal(title)}'.encode()).hexdigest()[:12]


class Issues:
    def __init__(self, folder: Path, run: str):
        self.folder = folder
        self.run = run
        self.evidence = folder / 'evidence'
        self.by_id: dict[str, dict] = {}

    def add(self, kind: str, feature: str, title: str, *, expected: str = '', actual: str = '', person=None, session: str = '',
            steps: list | None = None, request: dict | None = None, response=None, logs: list | None = None, severity: str | None = None,
            extra: dict | None = None, screenshot: bytes | None = None) -> str:
        severity = severity or KINDS[kind]
        key = fingerprint(kind, feature, title)
        now = round(time.time(), 1)
        it = self.by_id.get(key)
        if it is None:
            it = self.by_id[key] = {
                'id': key, 'kind': kind, 'severity': severity, 'feature': feature, 'title': redact(title, 240),
                'expected': redact(expected), 'actual': redact(actual), 'times': 0, 'people': [], 'experience': {}, 'roles': {},
                'sessions': [], 'first': now, 'last': now, 'evidence': [],
            }
        it['times'] += 1
        it['last'] = now
        if SEVERITIES.index(severity) < SEVERITIES.index(it['severity']):
            it['severity'] = severity
        if person is not None and person.id not in it['people']:
            it['people'].append(person.id)
            it['experience'][person.experience] = it['experience'].get(person.experience, 0) + 1
            it['roles'][person.role] = it['roles'].get(person.role, 0) + 1
        if session and session not in it['sessions'] and len(it['sessions']) < 50:
            it['sessions'].append(session)
        if len(it['evidence']) < KEEP:
            proof = {
                'at': now, 'person': person.to_dict() if person is not None else None, 'session': session,
                'expected': redact(expected), 'actual': redact(actual),
                'steps to reproduce': [redact(s, 300) for s in (steps or [])[-25:]],
                'request': redact(request), 'response': redact(response, 1500), 'service log': [redact(x) for x in (logs or [])[-12:]],
                **({k: redact(v, 1500) for k, v in extra.items()} if extra else {}),
            }
            self.evidence.mkdir(parents=True, exist_ok=True)
            name = f'{key}-{len(it["evidence"]) + 1}'
            if screenshot:
                (self.evidence / f'{name}.png').write_bytes(screenshot)
                proof['screenshot'] = f'evidence/{name}.png'
            (self.evidence / f'{name}.json').write_text(json.dumps(proof, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
            it['evidence'].append(f'evidence/{name}.json')
        return key

    def sorted(self) -> list[dict]:
        return sorted(self.by_id.values(), key=lambda i: (SEVERITIES.index(i['severity']), -i['times']))

    def count(self, what: str) -> dict:
        out: dict = {}
        for i in self.by_id.values():
            out[i[what]] = out.get(i[what], 0) + 1
        if what == 'severity':
            return {s: out[s] for s in SEVERITIES if s in out}
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))
