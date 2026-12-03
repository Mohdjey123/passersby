"""One sitting of one person at the app, over its API: signing in, acting,
thinking, getting annoyed, and checking that what came back is right."""
from __future__ import annotations

import asyncio
import json
import random
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import quote

import aiohttp

from .mistakes import Mistakes
from .people import Person
from .record import redact, redact_text
from .target import Unsafe

OK = (200, 201, 202, 204)
REFUSED = (400, 403, 404, 409, 413, 415, 422)
# Words only programmers understand, or that show the inside of the app.
TECHNICAL = ('traceback', 'stack trace', 'exception', 'sqlstate', 'syntax error', 'null pointer', 'undefined is not', 'is not a function', 'panicked', 'segmentation', 'os error', 'errno', 'econnrefused', '0x')


class GaveUp(Exception):
    """The person stopped in the middle, by choice."""


class Blocked(Exception):
    """The app did not let the person go on, although it should have."""


@dataclass
class Reply:
    status: int            # 0 when there was no answer
    data: object
    body: bytes
    ms: float
    headers: dict

    @property
    def message(self) -> str:
        """What the app says went wrong, wherever it puts it."""
        at = self.data
        for _ in range(3):
            if isinstance(at, str):
                return at
            if not isinstance(at, dict):
                return ''
            at = next((at[k] for k in ('error', 'message', 'detail', 'title', 'errors') if at.get(k)), '')
        return ''

    @property
    def error_id(self) -> str:
        error = self.data.get('error') if isinstance(self.data, dict) else None
        return str(error.get('id') or '') if isinstance(error, dict) else ''


class Mood:
    def __init__(self, person: Person):
        self.person = person
        self.frustration = 0.0   # 0..1
        self.tired = 0.0
        self.known = 0.0         # how well the person knows what they are doing now

    def annoy(self, by: float):
        self.frustration = min(1.0, self.frustration + by * (1.3 - self.person.patience))

    def please(self, by: float = 0.05):
        self.frustration = max(0.0, self.frustration - by)

    @property
    def fed_up(self) -> bool:
        return self.frustration > 0.35 + 0.6 * self.person.patience


class Sitting:
    """What a person does between sitting down and leaving."""

    def __init__(self, world, person: Person, number: int):
        self.world, self.person, self.memory = world, person, world.memories[person.number]
        self.cfg, self.rec, self.issues = world.cfg, world.rec, world.issues
        self.id = f'{person.id}-s{number}'
        self.number = number
        self.rng = random.Random(f'{world.seed}/sitting/{self.id}')
        self.mood = Mood(person)
        self.mistakes = Mistakes(person, self.cfg, self.rng)
        self.token: str | None = None
        self.http: aiohttp.ClientSession | None = None
        self.goal = 'signing in'
        self.steps: deque = deque(maxlen=40)
        self.sim_seconds = 0.0
        self.budget = person.session_minutes * 60 * self.rng.uniform(0.5, 1.5)
        self.trouble = 0         # problems the app caused
        self.done: list[str] = []

    # -- Time ---------------------------------------------------------------

    async def pause(self, seconds: float):
        """Passes `seconds` of the person's time, sped up."""
        self.sim_seconds += seconds
        self.mood.tired = min(1.0, self.sim_seconds / max(60.0, self.budget)) * (1.2 - self.person.attention)
        await asyncio.sleep(seconds * self.cfg['time_scale'])

    async def think(self, hard: float = 1.0):
        p = self.person
        base = self.rng.lognormvariate(0.9, 0.5) * (1.6 - p.skill) * (0.7 + 0.6 * p.caution) * (1 - 0.4 * self.mood.known)
        if self.rng.random() > p.attention and self.rng.random() < 0.06:
            base += self.rng.uniform(30, 240)  # the phone rang
        await self.pause(base * hard)

    async def typing(self, text: str):
        await self.pause(min(90.0, len(text) / self.person.typing_cpm * 60))

    # -- Requests -----------------------------------------------------------

    async def __aenter__(self):
        self.http = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(local_addr=(self.person.address, 0) if self.world.own_addresses else None, limit=6),
            cookie_jar=aiohttp.CookieJar(unsafe=True),
            timeout=aiohttp.ClientTimeout(total=self.cfg['request_timeout_seconds']),
            headers={'User-Agent': f'Passersby/{self.person.device}'})
        return self

    async def __aexit__(self, *_):
        await self.http.close()

    async def send(self, method: str, path: str, body=None, *, token='mine', headers=None, base=None, feature='other', cut_after: int | None = None) -> Reply:
        """Sends one request. `cut_after` breaks an upload off after that many
        bytes, as when the connection drops."""
        if base is None:
            no = self.world.why_not(method, path, body)
            if no:
                raise Unsafe(f'{method} {path}: {no}')
            url = f'{self.world.base}{self.world.prefix}{path}'
            self.rec.routes[self.world.inventory.match(method, path)] += 1
        else:
            url = base + path
            at = self.world.api_path(url)
            if at is not None:
                self.rec.routes[self.world.inventory.match(method, at)] += 1
        h = dict(headers or {})
        tok = self.token if token == 'mine' else token
        if tok and 'Authorization' not in h:
            h['Authorization'] = f'Bearer {tok}'
        kw: dict = {}
        if isinstance(body, (bytes, bytearray)):
            h.setdefault('Content-Type', 'application/octet-stream')
            if cut_after is not None:
                async def broken(data=bytes(body)):
                    yield data[:cut_after]
                    await asyncio.sleep(0.02)
                    raise ConnectionAbortedError('the connection dropped')
                kw['data'] = broken()
                h['Content-Length'] = str(len(body))
            else:
                kw['data'] = bytes(body)
        elif body is not None:
            kw['data'] = json.dumps(body)
            h.setdefault('Content-Type', 'application/json')
        self.rec.in_flight += 1
        self.rec.peak_in_flight = max(self.rec.peak_in_flight, self.rec.in_flight)
        start = time.perf_counter()
        try:
            async with self.http.request(method, self.yarl(url), headers=h, allow_redirects=False, **kw) as r:
                raw = await r.read()
                ms = (time.perf_counter() - start) * 1000
                try:
                    data = json.loads(raw) if raw and 'json' in r.headers.get('Content-Type', '') else None
                except ValueError:
                    data = None
                self.rec.timing(feature, ms)
                self.rec.statuses[r.status] += 1
                return Reply(r.status, data, raw, ms, dict(r.headers))
        except (aiohttp.ClientError, ConnectionError, TimeoutError, asyncio.TimeoutError, OSError) as e:
            ms = (time.perf_counter() - start) * 1000
            return Reply(0, None, f'{type(e).__name__}: {e}'.encode(), ms, {})
        finally:
            self.rec.in_flight -= 1

    @staticmethod
    def yarl(url: str):
        from yarl import URL
        return URL(url, encoded=True)

    async def do(self, feature: str, action: str, method: str, path: str, body=None, *, want=OK, slip: str | None = None, refuse: bool = False,
                 expected: str = '', token='mine', headers=None, base=None, checked: bool = True, stop: bool = True) -> Reply:
        """One action and whether the app did the right thing with it.

        `slip` names the mistake the person makes here; `refuse` says that it
        must be refused (with a reason), and nothing may change."""
        want = REFUSED if refuse else want
        expected = expected or ('refused, with a reason' if refuse else 'done')
        reply = await self.send(method, path, body, token=token, headers=headers, base=base, feature=feature)
        ok = reply.status in want
        self.note(feature, action, method, path, body, reply, slip=slip, ok=ok, expected=expected)
        if checked and base is None:
            self.judge(feature, action, method, path, body, reply, want, refuse, slip, expected)
        if ok:
            self.mood.please()
            if refuse or reply.status >= 400:
                self.mood.annoy(0.06)
        else:
            self.trouble += 1
            self.mood.annoy(0.25)
            if stop:
                raise Blocked(f'{action}: {reply.status} {reply.message}')
        return reply

    def note(self, feature, action, method, path, body, reply: Reply, *, slip=None, ok=True, expected=''):
        step = {
            'goal': self.goal, 'feature': feature, 'action': action, 'request': f'{method} {redact_text(path)}', 'input': redact(body), 'slip': slip,
            'expected': expected, 'status': reply.status, 'error': reply.error_id or None, 'message': redact_text(reply.message)[:200] or None,
            'ok': ok, 'ms': round(reply.ms, 1),
        }
        self.steps.append(step)
        self.rec.event(person=self.person.id, role=self.person.role, experience=self.person.experience, sitting=self.id,
                       their_time=round(self.sim_seconds, 1), **step)

    # -- Judging ------------------------------------------------------------

    def problem(self, kind: str, feature: str, title: str, *, expected='', actual='', reply: Reply | None = None, request=None, severity=None, extra=None):
        self.issues.add(kind, feature, title, expected=expected, actual=actual, person=self.person, session=self.id, steps=list(self.steps),
                        request=request, response=reply and {'status': reply.status, 'body': reply.data if reply.data is not None else reply.body[:600].decode('utf-8', 'replace'), 'ms': round(reply.ms)},
                        logs=self.world.recent_log(), severity=severity, extra=extra)

    def judge(self, feature, action, method, path, body, reply: Reply, want, refuse, slip, expected):
        route = self.world.inventory.match(method, path)
        request = {'method': method, 'path': path, 'body': body, 'slip': slip}
        what = f'{action}' + (f' ({slip.replace("_", " ")})' if slip else '')
        if reply.status == 0:
            kind = 'crash' if not self.world.alive() else 'performance' if reply.ms > self.cfg['request_timeout_seconds'] * 900 else 'unexpected'
            title = 'The service stopped' if kind == 'crash' else f'No answer within {self.cfg["request_timeout_seconds"]} s: {route}' if kind == 'performance' else f'Connection lost: {route}'
            self.problem(kind, feature, title, expected=expected, actual=reply.body.decode('utf-8', 'replace'), reply=reply, request=request)
            return
        if reply.status >= 500 and reply.status not in want:
            self.problem('api error', feature, f'{route} answered {reply.status}: {reply.message or reply.body[:80].decode("utf-8", "replace")}', expected=expected,
                         actual=f'{reply.status} {reply.message}', reply=reply, request=request)
        elif reply.status not in want:
            if refuse and reply.status < 400:
                self.problem('validation', feature, f'Accepted although it must be refused: {what}', expected=expected, actual=f'{reply.status}', reply=reply, request=request)
            elif reply.status == 401 and self.token:
                self.problem('authentication', feature, f'Signed out in the middle: {what}', expected=expected, actual=f'{reply.status} {reply.message}', reply=reply, request=request)
            else:
                self.problem('broken function', feature, f'{what} failed: {reply.status} {reply.message or reply.body[:80].decode("utf-8", "replace")}', expected=expected,
                             actual=f'{reply.status} {reply.message}', reply=reply, request=request)
        if reply.status >= 400:
            self.judge_error(feature, method, route, reply, request)
        limit = self.cfg['slow_ms'][self.kind_of(method, path)]
        if reply.ms > limit:
            self.problem('performance', feature, f'Slow: {route}', expected=f'under {limit} ms', actual=f'{reply.ms:.0f} ms with {self.rec.in_flight} requests under way and {self.rec.active} people using the app',
                         reply=None, request=request)

    def judge_error(self, feature: str, method: str, route: str, reply: Reply, request: dict):
        """Whether a person could understand this error."""
        text = reply.message or reply.body[:2000].decode('utf-8', 'replace')
        found = next((t for t in TECHNICAL if t in text.lower()), None)
        if found:
            self.problem('confusing', feature, f'A technical error message: {route} {reply.status}', expected='a sentence a person understands, without the inside of the app', actual=text[:300], reply=reply, request=request)

    def kind_of(self, method: str, path: str) -> str:
        """Which of the limits in `slow_ms` counts."""
        return 'read' if method == 'GET' else 'write'

    def expect(self, ok: bool, kind: str, feature: str, title: str, *, expected='', actual='', reply=None, stop=False):
        """The result is checked, not only the status."""
        if ok:
            return True
        self.trouble += 1
        self.problem(kind, feature, title, expected=str(expected), actual=str(actual), reply=reply)
        if stop:
            raise Blocked(title)
        return False

    # -- Small human things -------------------------------------------------

    def slip(self, *kinds) -> str | None:
        return self.mistakes.slip(kinds, self.mood)

    async def twice(self, *a, **kw) -> list[Reply]:
        """A double click: the same request two times at once. At least one
        must work, the other may be refused, and nothing may break."""
        feature, action, method, path = a[:4]
        body = a[4] if len(a) > 4 else None
        want = kw.get('want', OK)
        replies = await asyncio.gather(*[self.send(method, path, body, feature=feature) for _ in range(2)])
        good = [r for r in replies if r.status in want]
        for r in replies:
            fine = r.status in want or (bool(good) and r.status in REFUSED)
            self.note(feature, action, method, path, body, r, slip='double_submit', ok=fine, expected='done once or twice, never broken')
            self.judge(feature, action, method, path, body, r, tuple(want) + (REFUSED if good else ()), False, 'double_submit', 'done once or twice, never broken')
        if not good:
            self.trouble += 1
            self.mood.annoy(0.3)
            raise Blocked(f'{action}: neither click worked')
        return good

    async def maybe_wander(self):
        """Between steps: reload, go back, get distracted, or leave."""
        what = self.slip('refresh', 'go_back', 'walk_away', 'accidental_cancel')
        if what == 'refresh':
            await self.reload()
        elif what == 'go_back':
            await self.go_back()
            await self.think()
        elif what == 'walk_away':
            await self.pause(self.rng.uniform(60, 600))
            self.rec.event(person=self.person.id, role=self.person.role, experience=self.person.experience, sitting=self.id, goal=self.goal,
                           feature='other', action='was away for a while', slip='walk_away', ok=True)
            if self.rng.random() > self.person.persistence:
                raise GaveUp('walked away and forgot about it')
        elif what == 'accidental_cancel':
            self.rec.event(person=self.person.id, role=self.person.role, experience=self.person.experience, sitting=self.id, goal=self.goal,
                           feature='other', action='cancelled by accident', slip='accidental_cancel', ok=True)
            if self.rng.random() > 0.4 + 0.5 * self.person.persistence:
                raise GaveUp('cancelled by accident and left it at that')
            await self.think()
        if self.mood.fed_up:
            raise GaveUp('was fed up')

    # -- What each app does in its own way -----------------------------------

    async def sign_in(self):
        """Signs in, with the mistakes people make there."""

    async def sign_out(self):
        pass

    async def before_browser(self):
        """For people who use a browser: what is needed to check their work."""

    async def arrive(self):
        """What the app does once somebody is in."""

    async def work(self, goal):
        await goal.run(self)

    async def after_trouble(self):
        """Looks what is really there, after something went wrong."""

    async def look_over_everything(self):
        """Whether everything is as this person left it."""

    async def leave(self):
        pass

    async def reload(self):
        """What the app asks for when its page is loaded again."""

    async def go_back(self):
        pass


def q(text: str) -> str:
    return quote(str(text), safe='')
