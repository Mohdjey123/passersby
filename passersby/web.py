"""Any web app, described by a small settings file: see README.md for the steps
goals are made of."""
from __future__ import annotations

import asyncio
import html
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

import aiohttp
import psutil

from . import record
from .browser import DOUBLE, Screen, until
from .config import ConfigError
from .goals import Goal, choose
from .hands import REFUSED, Blocked, Reply, Sitting
from .mistakes import ODD_TEXT
from .target import Inventory, Memory, Target, TargetError, Unsafe, World

FINE = tuple(range(200, 400))
NO_ENTRY = REFUSED + (401, 410, 429)
WORDS = ('amber birch cedar copper coral delta ember fern flint harbour hazel indigo ivory juniper lantern lilac maple meadow '
         'mint moss nectar olive opal orchard pebble pine plum quartz quiet river saffron sage silver slate spruce sunny thistle velvet willow').split()

# -- Steps ------------------------------------------------------------------

T = r'"([^"]*)"'
SCREEN_STEPS = [(kind, re.compile(rx)) for kind, rx in [
    ('open', r'open (/\S*)'), ('click', f'click {T}(?: next to {T})?'), ('type', f'type {T} into {T}'), ('choose', f'choose {T} in {T}'),
    ('check', f'check {T}'), ('uncheck', f'uncheck {T}'), ('press', r'press (\w+)'), ('upload', f'upload {T} into {T}'),
    ('see once', f'see once {T}'), ('see', f'see {T}'), ('do not see', f'do not see {T}'), ('reload', 'reload'), ('go back', 'go back'), ('wait', r'wait (\d+)'),
]]
API_STEPS = [(kind, re.compile(rx, re.S)) for kind, rx in [
    ('request', r'(GET|POST|PUT|PATCH|DELETE) (/\S*)(?: (form))?(?: ([{\[].*[}\]]))?(?: expects (\d{3}(?: or \d{3})*))?'),
    ('has', f'answer has {T}'), ('has not', f'answer does not have {T}'), ('keep', r'keep ([\w.]+) as ([a-z]\w*)'),
]]
# On a phone there are no files to pick; `open` starts the app, or opens a link.
ANDROID_STEPS = [x for x in SCREEN_STEPS if x[0] != 'upload']
NAME = re.compile(r'\{([a-z][a-z0-9_]*)\}')
ABOUT_THE_PERSON = ('username', 'password', 'name', 'email')


@dataclass
class Step:
    kind: str
    parts: tuple
    text: str


def parse(lines, kinds, where: str) -> list[Step]:
    out = []
    if not isinstance(lines, list):
        raise TargetError(f'{where} must be a list of steps')
    for line in lines:
        hit = next(((kind, m) for kind, rx in kinds if (m := rx.fullmatch(str(line).strip()))), None)
        if not hit:
            raise TargetError(f'{where}: no such step: {line}\n  Steps here: ' + ', '.join(k if k != 'request' else 'GET/POST/PUT/PATCH/DELETE' for k, _ in kinds))
        out.append(Step(hit[0], hit[1].groups(), str(line).strip()))
    return out


class Values(dict):
    """What stands for the names in braces during one go at a goal. Names
    nobody knows are made-up texts, the same one each time."""

    def __init__(self, sitting, kept: dict | None = None):
        super().__init__(kept or {})
        p, m, self.s = sitting.person, sitting.memory, sitting
        self.update(username=m.things['username'], password=m.password, name=p.name, email=m.things.get('email', f'{p.number}@example.com'))

    def __missing__(self, name: str) -> str:
        rng = self.s.rng
        number = rng.randrange(10000, 1000000)
        if name.startswith('number'):
            made = str(number % 1000 + 1)
        elif name.startswith('word'):
            made = f'{rng.choice(WORDS)}{number}'
        elif name.startswith('email'):
            made = f'{rng.choice(WORDS)}.{number}@example.com'
        elif name.startswith('text'):
            made = ' '.join(rng.choice(WORDS) for _ in range(rng.randrange(20, 60))).capitalize() + f' {number}.'
        else:
            odd = self.s.slip('odd_text')
            made = f'{self.s.rng.choice(ODD_TEXT)} {number}' if odd else f'{rng.choice(WORDS).capitalize()} {rng.choice(WORDS)} {number}'
        self[name] = made
        return made

    def fill(self, text: str, how=str) -> str:
        return NAME.sub(lambda m: how(str(self[m[1]])), text)


def in_json(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)[1:-1]


def texts_in(data) -> list[str]:
    if isinstance(data, dict):
        return [x for k, v in data.items() for x in (str(k), *texts_in(v))]
    if isinstance(data, list):
        return [x for v in data for x in texts_in(v)]
    return [str(data)]


def squeeze(text: str) -> str:
    return re.sub(r'\s+', ' ', text).strip()


def has(reply: Reply, text: str) -> bool:
    if reply.data is not None:
        return any(text in t for t in texts_in(reply.data))
    body = reply.body.decode('utf-8', 'replace')
    return text in body or squeeze(text) in squeeze(html.unescape(body))


# -- The settings file ------------------------------------------------------

@dataclass
class WebGoal(Goal):
    steps: list = field(default_factory=list)
    api: list = field(default_factory=list)
    mistakes: list = field(default_factory=list)
    private: list = field(default_factory=list)
    at_the_end: list = field(default_factory=list)
    android: list = field(default_factory=list)


KEYS = {'name', 'url', 'api', 'start', 'folder', 'env', 'ready', 'ready_seconds', 'restart', 'also_load', 'leave_alone', 'explore_may_change', 'pages', 'roles', 'sign_in', 'sign_up', 'headers', 'accounts', 'goals', 'android'}
GOAL_KEYS = {'name', 'area', 'roles', 'weight', 'hard', 'steps', 'api', 'mistakes', 'private', 'at_the_end', 'android'}
# Never tried out of curiosity: they reach other people, cost money or cannot
# be taken back. A goal may still use them, because somebody wrote it down.
RISKY = (r'sign ?(out|off)|log ?(out|off)|full ?screen|print|delete|remove|erase|destroy|reset|wipe|clear all|deactivat|close (my )?account|cancel (my )?(plan|subscription)|unsubscribe|'
         r'pay|buy|purchase|order|checkout|check out|donate|subscribe|upgrade|withdraw|transfer|send|invite|share|post|publish|tweet|e-?mail|call|export|download')
# Browsers close connections all the time, after a double click for example.
HUNG_UP = re.compile(r'Connection(Aborted|Reset)Error|BrokenPipe|ECONNRESET|EPIPE|ECONNABORTED')
LOCAL = re.compile(r'localhost|127(\.\d+){3}|::1|.+\.localhost')


def only(data: dict, keys: set, where: str):
    if not isinstance(data, dict):
        raise TargetError(f'{where} must be a table')
    if set(data) - keys:
        raise TargetError(f'{where}: unknown: {", ".join(sorted(set(data) - keys))}. There are: {", ".join(sorted(keys))}')


class WebTarget(Target):
    def __init__(self, file: Path):
        super().__init__()
        try:
            self.app = app = tomllib.loads(file.read_text(encoding='utf-8'))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise TargetError(f'{file}: {e}') from e
        only(app, KEYS, str(file))
        for need in ('url', 'goals'):
            if not app.get(need) and not (need == 'url' and 'android' in app):
                raise TargetError(f'{file}: {need} is missing' + (' (or give [android])' if need == 'url' else ''))
        self.android = self.read_android(app.get('android'), file)
        if not app.get('url') and app.get('start'):
            raise TargetError(f'{file}: start needs url, the address where the started app answers')
        self.file = file
        self.web = bool(app.get('url'))   # pages for browsers
        self.name = app.get('name') or file.stem
        self.key = re.sub(r'[^a-z0-9]+', '-', self.name.lower()).strip('-') or 'app'
        self.settings = {'roles': app.get('roles') or {'user': 1.0}}
        self.entry = {}
        for part in ('sign_up', 'sign_in'):
            given = app.get(part, {})
            only(given, {'steps', 'api', 'wrong', 'wrong_api', 'android'}, part)
            self.entry[part] = {'steps': parse(given.get('steps', []), SCREEN_STEPS, f'{part}.steps'), 'api': parse(given.get('api', []), API_STEPS, f'{part}.api'),
                                'android': parse(given.get('android', given.get('steps', []) if not app.get('url') else []), ANDROID_STEPS, f'{part}.android'),
                                'wrong': parse([given['wrong']], SCREEN_STEPS, f'{part}.wrong') if 'wrong' in given else [], 'wrong_api': [int(x) for x in given.get('wrong_api', [])]}
        self.accounts = []
        for a in app.get('accounts', []):
            only(a, {'username', 'password', 'role', 'email'}, 'accounts')
            a = {k: os.environ.get(v[4:], '') if str(v).startswith('env:') else str(v) for k, v in a.items()}
            if not a.get('password') or not a.get('username'):
                raise TargetError('every account needs a username and a password (an env: name must be set)')
            if len(a['password']) > 3:
                record.hide(re.escape(a['password']))
            self.accounts.append(a)
        for g in app['goals']:
            self.add_goal(g)
        self.areas = tuple(sorted({g.area for g in self.goals.values()}))
        self.interests = {f'fond of {a}': {a: 4} for a in self.areas}
        for role in self.settings['roles']:
            if not any(not g.needs or role in g.needs for g in self.goals.values()):
                raise TargetError(f'there is no goal for the role {role}')
        if not app.get('url'):
            # Without an address there is nothing to send requests to.
            api = [part for part in ('sign_up', 'sign_in') if self.entry[part]['api'] or self.entry[part]['wrong_api']]
            api += [f'goal "{g.name}"' for g in self.goals.values() if g.api or g.private or g.at_the_end or any('send' in m for m in g.mistakes)]
            if api:
                raise TargetError(f'{file}: api steps need url, the address of the service. They are in: {", ".join(api)}')

    @staticmethod
    def read_android(conf, file: Path) -> dict | None:
        if conf is None:
            return None
        from . import android
        only(conf, android.KEYS, 'android')
        if not conf.get('package'):
            raise TargetError('android: package is missing, such as "com.example.notes"')
        conf = dict(conf)
        if conf.get('apk'):
            apk = (file.resolve().parent / conf['apk']).resolve()
            if not apk.is_file():
                raise TargetError(f'android: there is no {apk}' + (' (build it first)' if 'build' in conf['apk'] else ''))
            conf['apk'] = str(apk)
        if not isinstance(conf.get('extras', {}), dict) or not isinstance(conf.get('devices', []), list):
            raise TargetError('android: extras is a table, devices a list')
        return conf

    def android_steps(self, goal) -> list:
        """What people with an Android phone do for a goal: its own android
        steps, or its steps when there is no web page."""
        return goal.android or (goal.steps if not self.app.get('url') else [])

    def add_goal(self, g: dict):
        only(g, GOAL_KEYS, f'goal {g.get("name", "?") if isinstance(g, dict) else g}')
        name = g.get('name')
        if not name or name in self.goals:
            raise TargetError(f'every goal needs a name of its own: {name}')
        where = f'goal "{name}"'
        goal = WebGoal(name, g.get('area', 'everything'), None, set(g.get('roles', [])), float(g.get('weight', 1)), float(g.get('hard', 1)), ' ',
                       steps=parse(g.get('steps', []), SCREEN_STEPS, where), api=parse(g.get('api', []), API_STEPS, where), private=parse(g.get('private', []), API_STEPS, where),
                       at_the_end=parse(g.get('at_the_end', []), API_STEPS, where), android=parse(g.get('android', []), ANDROID_STEPS, f'{where}, android'))
        if g.get('steps') and not self.app.get('url'):
            goal.android, goal.steps = goal.android or parse(g['steps'], ANDROID_STEPS, where), []
        for m in g.get('mistakes', []):
            only(m, {'field', 'text', 'see', 'send'}, f'{where}, mistakes')
            if 'send' in m:
                goal.mistakes.append({'send': parse([m['send']], API_STEPS, where)[0]})
            elif {'field', 'text', 'see'} <= set(m):
                if not any(s.kind == 'type' and s.parts[1] == m['field'] for s in (*goal.steps, *goal.android)):
                    raise TargetError(f'{where}, mistakes: nothing is typed into "{m["field"]}"')
                goal.mistakes.append(m)
            else:
                raise TargetError(f'{where}, mistakes: give field, text and see, or send')
        if not goal.steps and not goal.api and not goal.android:
            raise TargetError(f'{where} has no steps')
        # A name in an address that nothing is kept as would ask for nonsense.
        kept = {s.parts[1] for s in (*goal.api, *self.entry['sign_in']['api'], *self.entry['sign_up']['api']) if s.kind == 'keep'} | set(ABOUT_THE_PERSON)
        for s in (*goal.api, *goal.private, *goal.at_the_end):
            for n in NAME.findall(s.parts[1]) if s.kind == 'request' else ():
                if n not in kept and not n.startswith(('word', 'number', 'text', 'email')) and not any('{%s}' % n in (x.text.split(' ', 2)[2] if x.kind == 'request' and x.text.count(' ') > 1 else x.text) for x in goal.api + goal.steps if x is not s):
                    raise TargetError(f'{where}: {s.text}\n  Nothing is kept as {n} before')
        goal.run = lambda s, g=goal: s.run_api(g)
        self.goals[name] = goal

    def allowed(self, person, goal) -> bool:
        steps = goal.steps if person.browser else self.android_steps(goal) if getattr(person, 'android', False) else goal.api
        return (not goal.needs or person.role in goal.needs) and bool(steps)

    def check(self, cfg: dict):
        phones = self.android and cfg['android_people']
        if not cfg['browsers'] and not phones and not any(g.api for g in self.goals.values()):
            raise ConfigError('no goal has api steps, and no browsers or phones are allowed: nobody can do anything')

    def world(self, *a) -> World:
        return WebWorld(self, *a)


# -- The app during a run ---------------------------------------------------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def can_bind_anywhere() -> bool:
    """Whether each person can have a loopback address of their own (Windows
    and Linux: yes; macOS: not without setting them up)."""
    try:
        with socket.socket() as s:
            s.bind(('127.10.1.2', 0))
        return True
    except OSError:
        return False


def origin(url: str) -> tuple:
    at = urlsplit(url)
    scheme = {'ws': 'http', 'wss': 'https'}.get(at.scheme, at.scheme)
    return scheme, (at.hostname or '').lower(), at.port or {'http': 80, 'https': 443}.get(scheme)


def check_host(url: str, allowed: list[str]):
    """Only this computer, or a test server somebody named on purpose."""
    at = urlsplit(url)
    if at.scheme not in ('http', 'https') or not at.hostname or at.username:
        raise Unsafe(f'{url} is not a plain http address')
    if not LOCAL.fullmatch(at.hostname) and at.hostname not in allowed:
        raise Unsafe(f'{at.hostname} is not this computer. If it is a test server that you may put under load and fill with made-up data, add --allow-host {at.hostname}')


class WebWorld(World):
    STATIC = re.compile(r'\.(js|mjs|css|map|png|jpe?g|gif|svg|ico|webp|avif|woff2?|ttf|otf|mp4|webm|mp3|wasm)$', re.I)

    def __init__(self, *a):
        super().__init__(*a)
        app = self.target.app
        self.port = free_port()
        # An app only on phones may have no address.
        self.url = (app.get('url') or '').replace('{port}', str(self.port)).rstrip('/')
        self.api = (app.get('api') or self.url).replace('{port}', str(self.port)).rstrip('/')
        for u in (self.url, self.api):
            if u:
                check_host(u, self.cfg['allow_hosts'])
        host = urlsplit(self.api).hostname or '127.0.0.1'
        self.own_addresses = bool(re.fullmatch(r'127(\.\d+){3}', host)) and can_bind_anywhere()
        self.mine = {origin(u) for u in (self.url, self.api) if u}
        self.devices: list = []   # phones and emulators
        self.also = {origin(u) for u in app.get('also_load', [])}
        self.proc: subprocess.Popen | None = None
        self.answers = True
        self.log_file, self.log_seen, self.log_tail = self.work / 'app.log', 0, []
        self.pages: dict[str, str] = dict.fromkeys(app.get('pages') or ['/'], '')
        self.page_kinds = {self.inventory.match('GET', p) for p in self.pages}
        self.shown_to_others: dict[str, list] = {}   # goal -> (person, values) of something private
        self.inventory.pages = list(self.pages)

    @property
    def base(self) -> str:
        return self.url

    # -- Starting and stopping ----------------------------------------------

    async def answering(self) -> bool:
        if not self.url:
            return True
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http, http.get(self.url + self.target.app.get('ready', '/'), allow_redirects=False) as r:
                return r.status < 500
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
            return False

    def launch(self):
        app = self.target.app
        data = self.work / 'data'
        data.mkdir(parents=True, exist_ok=True)

        def put(x):
            return str(x).replace('{port}', str(self.port)).replace('{data}', str(data)).replace('{python}', sys.executable)
        command = [put(x) for x in app['start']]
        # npm and friends are .cmd files on Windows, which need their full name.
        command[0] = shutil.which(command[0]) or command[0]
        folder = (self.target.file.resolve().parent / app.get('folder', '.')).resolve()
        with open(self.log_file, 'ab') as log:
            self.proc = subprocess.Popen(command, cwd=folder, env={**os.environ, 'PYTHONUNBUFFERED': '1', **{k: put(v) for k, v in app.get('env', {}).items()}},
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        self.process = psutil.Process(self.proc.pid)

    async def wait_ready(self) -> float:
        t = time.time()
        limit = self.target.app.get('ready_seconds', 60)
        while not await self.answering():
            if self.proc and self.proc.poll() is not None:
                raise TargetError(f'the app ended with code {self.proc.returncode}:\n' + self.log_text()[-2000:])
            if time.time() - t > limit:
                raise TargetError(f'{self.url} does not answer after {limit} s' + (':\n' + self.log_text()[-2000:] if self.proc else ' (is the app running?)'))
            await asyncio.sleep(0.3)
        return time.time() - t

    async def start(self, say=print):
        self.work.mkdir(parents=True, exist_ok=True)
        app, browsers = self.target.app, sum(p.browser for p in self.cast)
        if app.get('start'):
            if await self.answering():
                raise TargetError(f'something answers at {self.url} already. Use {{port}} in url and start, or stop it')
            say(f'starting {self.target.name}')
            self.launch()
        if self.url:
            say(f'  ready after {await self.wait_ready():.1f} s at {self.url}')
        phones = sum(getattr(p, 'android', False) for p in self.cast)
        if self.target.android and phones:
            from . import android
            self.devices = await android.prepare(self, say)
        if self.url and not LOCAL.fullmatch(urlsplit(self.url).hostname):
            say('  this is not on this computer: made-up data stays there, and its owner must know about the load')
        if not any(g.api for g in self.target.goals.values()):
            say(f'  no goal has api steps: only the {browsers + phones} people with a browser or phone can take part')
        elif not any(g.steps for g in self.target.goals.values()) and browsers:
            say('  no goal has screen steps: people in browsers only look around')
        for p in self.cast:
            self.memories[p.number] = self.remember(p)
        self.registered = 0 if app.get('sign_up') else len(self.target.accounts)
        if self.target.accounts and len(self.target.accounts) < len(self.cast) and not app.get('sign_up'):
            say(f'  {len(self.cast)} people share {len(self.target.accounts)} accounts')

    def remember(self, p) -> Memory:
        fitting = [a for a in self.target.accounts if a.get('role', p.role) == p.role]
        if fitting and not self.target.app.get('sign_up'):
            a = fitting[p.number % len(fitting)]
            m = Memory(a['password'])
            m.things.update(username=a['username'], **({'email': a['email']} if a.get('email') else {}))
            return m
        m = Memory(self.password(p))
        # An app that was there before may know these people from an earlier run.
        m.things['username'] = p.username.replace('.', '') + ('' if self.proc else f'x{self.secret % 100000}')
        m.things['email'] = f'{m.things["username"]}@example.com'
        return m

    def alive(self) -> bool:
        return self.answers and (self.proc is None or self.proc.poll() is None)

    async def watch(self, every: float = 2.0):
        async def ask():
            # Only without a process of our own: is the app still there?
            misses = 0
            while not self.stopping and not self.proc:
                misses = 0 if await self.answering() else misses + 1
                self.answers = misses < 4
                await asyncio.sleep(5)
        asking = asyncio.create_task(ask())
        try:
            await super().watch(every)
        finally:
            asking.cancel()

    def end_process(self):
        if not self.proc:
            return
        try:
            family = [*psutil.Process(self.proc.pid).children(recursive=True)]
        except psutil.Error:
            family = []
        for p in [*family, self.proc]:
            try:
                p.kill()
            except (psutil.Error, OSError):
                pass
        self.proc.wait(10)

    def stop(self):
        super().stop()
        self.end_process()
        if self.devices:
            from . import android
            android.finish(self.devices)
            self.devices = []

    # -- The log ------------------------------------------------------------

    def log_text(self) -> str:
        try:
            return re.sub(r'\x1b\[[0-9;]*m', '', self.log_file.read_text(encoding='utf-8', errors='replace'))
        except OSError:
            return ''

    def recent_log(self) -> list[str]:
        return self.log_tail[-12:]

    def check_log(self):
        try:
            with open(self.log_file, 'rb') as f:
                f.seek(self.log_seen)
                new = f.read()
        except OSError:
            return
        new = new[:new.rfind(b'\n') + 1]     # half a line is read next time
        self.log_seen += len(new)
        lines = [re.sub(r'\x1b\[[0-9;]*m', '', x) for x in new.decode('utf-8', 'replace').splitlines() if x.strip()]
        self.log_tail = (self.log_tail + lines)[-200:]
        traceback = False
        for n, line in enumerate(lines):
            if HUNG_UP.search(line):
                traceback = False
            elif line.startswith('Traceback (most recent'):
                traceback = True
            elif traceback and not line.startswith((' ', '\t')):
                traceback = False
                if n + 1 < len(lines) and lines[n + 1].startswith(('During handling of the above', 'The above exception was')):
                    continue   # the last of a chain is the one nobody caught
                self.issues.add('service log', 'service', f'An error nobody caught: {line[:200]}', expected='no such errors', actual=line, severity='high', logs=lines[max(0, n - 11):n + 1])
            elif re.search(r'\b(panicked|FATAL|Unhandled|UnhandledPromiseRejection\w*|Segmentation fault|Uncaught)\b', line):
                self.issues.add('service log', 'service', f'An error nobody caught: {line[:200]}', expected='no such errors', actual=line, severity='high', logs=lines[max(0, n - 4):n + 8])
            elif re.search(r'\bERROR\b', line):
                self.issues.add('service log', 'service', f'Error in the log: {re.sub(r"^.*?ERROR[^a-zA-Z]*", "", line)[:200]}', expected='no errors', actual=line)

    # -- Browsers -----------------------------------------------------------

    def own_request(self, url: str) -> bool:
        return url.startswith(('data:', 'blob:', 'about:')) or origin(url) in self.mine | self.also

    def api_path(self, url: str) -> str | None:
        if not url.startswith('http') or origin(url) not in self.mine:
            return None
        at = urlsplit(url)
        return None if self.STATIC.search(at.path) else at.path + (f'?{at.query}' if at.query else '')

    def while_exploring(self, path: str) -> bool:
        return bool(self.target.app.get('explore_may_change'))

    def sitting(self, person, number: int):
        return WebSitting(self, person, number)

    def screen(self, sitting, page, base, relay):
        return WebScreen(sitting, page, base, relay)

    # -- At the end ---------------------------------------------------------

    async def final_checks(self) -> dict:
        out: dict = {}
        if self.proc and self.target.app.get('restart', True):
            self.end_process()
            self.launch()
            try:
                out['starts again after a sudden stop (s)'] = round(await self.wait_ready(), 1)
            except TargetError as e:
                self.issues.add('crash', 'service', 'The app does not start again after a sudden stop', expected='starts', actual=str(e), logs=self.recent_log())
                out['starts again after a sudden stop (s)'] = 'never'
                return out
        else:
            out['still answers'] = await self.answering()
            if not out['still answers']:
                self.issues.add('crash', 'service', 'The app does not answer at the end', expected='answers', actual='no answer')
                return out
        # What people made must still be there, seen by the person who made it.
        todo = [(p, name, v) for p in self.cast for name, v in self.memories[p.number].things.get('lasting', [])]
        random.Random(self.seed).shuffle(todo)
        checked = gone = 0
        sittings: dict = {}
        try:
            for p, name, values in todo[:200]:
                s = sittings.get(p.number)
                if not s:
                    # Counted as their last sitting, so that can be replayed.
                    s = sittings[p.number] = WebSitting(self, p, 1 if p.browser or getattr(p, 'android', False) else p.sessions)
                    await s.__aenter__()
                    s.calm = True
                    await s.sign_in()
                s.goal = f'at the end: {name}'
                checked += 1
                gone += not await s.still_there(self.target.goals[name], values)
        except Blocked as e:
            out['checking what was made stopped early'] = str(e)
        finally:
            for s in sittings.values():
                await s.__aexit__()
        out['things people made, looked for at the end'] = checked
        out['of them gone or wrong'] = gone
        self.check_log()
        return out


# -- A person over the API --------------------------------------------------

class WebSitting(Sitting):
    calm = False   # makes no mistakes: only checks

    def slip(self, *kinds):
        return None if self.calm else super().slip(*kinds)

    @property
    def kept(self) -> dict:
        return self.memory.things.setdefault('kept', {})

    async def request(self, step: Step, values: Values, feature: str, *, want=None, slip=None, refuse=False, checked=True, twice=False, stop=True) -> Reply:
        method, path, form, body, expects = step.parts
        headers = {}
        for k, v in self.world.target.app.get('headers', {}).items():
            if all(n in values for n in NAME.findall(v)):
                headers[k] = values.fill(v)
        want = want or (tuple(int(x) for x in expects.split(' or ')) if expects else FINE)
        body = None if body is None else json.loads(values.fill(body, in_json))
        if form:
            from urllib.parse import urlencode
            body = urlencode(body).encode()
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        path = values.fill(path, lambda x: quote(x, safe=''))
        base, url = None, step.text.split(' expects ')[0]
        if twice:
            return (await self.twice(feature, url, method, path, body, want=want, headers=headers, token=None))[0]
        return await self.do(feature, url, method, path, body, want=want, slip=slip, refuse=refuse and not expects, headers=headers, token=None, base=base, checked=checked, stop=stop,
                             expected=f'{" or ".join(map(str, want))}' if expects else '')

    async def run_steps(self, steps: list[Step], values: Values, feature: str) -> Reply | None:
        reply = None
        for n, step in enumerate(steps):
            if step.kind == 'request':
                # Making something twice makes two, and the next steps would look
                # for one. `see once` finds that in the app.
                again = (step.parts[0] in ('PUT', 'PATCH', 'DELETE') or feature == 'sign up') and self.slip('double_submit', 'repeat')
                reply = await self.request(step, values, feature, twice=bool(again))
                await self.think(0.5)
                continue
            before = next((s.text for s in reversed(steps[:n]) if s.kind == 'request'), '')
            if reply is None:
                raise TargetError(f'"{step.text}" comes before any request')
            if step.kind == 'keep':
                at = reply.data
                for part in step.parts[0].split('.'):
                    at = at.get(part) if isinstance(at, dict) else at[int(part)] if isinstance(at, list) and part.isdigit() and int(part) < len(at) else None
                self.expect(at is not None, 'broken function', feature, f'{before}: the answer has no {step.parts[0]}', expected=step.parts[0], actual=reply.data if reply.data is not None else reply.body[:300], reply=reply, stop=True)
                values[step.parts[1]] = at
            else:
                text = values.fill(step.parts[0])
                ok = has(reply, text) == (step.kind == 'has')
                self.expect(ok, 'wrong logic', feature, f'{before}: the answer {"does not have" if step.kind == "has" else "has"} {step.parts[0]}'.replace('"', ''), expected=step.text, actual=f'looked for: {text}', reply=reply, stop=True)
        return reply

    async def run_api(self, goal: WebGoal):
        values = Values(self, self.kept)
        await self.maybe_wander()
        wrong = [m['send'] for m in goal.mistakes if 'send' in m]
        kind = wrong and self.slip('missing_field', 'wrong_value', 'bad_characters', 'typo', 'too_long')
        if kind:
            step = self.rng.choice(wrong)
            # Only names that are known by now: a mistake needs no more.
            await self.request(step, values, goal.area, slip=kind, refuse=True, want=tuple(int(x) for x in step.parts[4].split(' or ')) if step.parts[4] else NO_ENTRY, stop=False)
            await self.think()
        await self.run_steps(goal.api, values, goal.area)
        self.made(goal, values)
        await self.look_at_others(goal, values)

    def made(self, goal: WebGoal, values: Values):
        if goal.at_the_end:
            self.memory.things.setdefault('lasting', []).append((goal.name, {k: v for k, v in values.items() if k not in ABOUT_THE_PERSON}))

    async def look_at_others(self, goal: WebGoal, values: Values):
        """Tries to open what another person made and nobody else may see."""
        if not goal.private:
            return
        shown = self.world.shown_to_others
        mine = (self.memory.things['username'], self.person.role)
        for who, theirs in shown.get(goal.name, []):
            if who[0] != mine[0] and who[1] == mine[1]:
                # Their things, but my own session.
                for step in (x for x in goal.private if all(n in theirs for n in NAME.findall(x.text))):
                    r = await self.request(step, Values(self, {**theirs, **self.kept}), goal.area, want=FINE + NO_ENTRY, slip='wrong_place', stop=False)
                    self.expect(r.status not in FINE or r.status in (301, 302, 303, 307), 'security', goal.area, f'Anyone can do this with what is somebody else\'s: {step.text}', expected='refused', actual=r.status, reply=r)
                break
        shown[goal.name] = (shown.get(goal.name, []) + [(mine, {k: v for k, v in values.items() if k not in ABOUT_THE_PERSON and k not in self.kept})])[-5:]

    async def still_there(self, goal: WebGoal, theirs: dict) -> bool:
        values = Values(self, {**theirs, **self.kept})
        reply, fine, skip = None, True, False
        for step in goal.at_the_end:
            if step.kind == 'request':
                # Made in a browser, it has no id that the API once gave.
                skip = any(n not in values for n in NAME.findall(step.text))
                if skip:
                    continue
                reply = await self.request(step, values, goal.area, checked=False, stop=False)
                ok = reply.status in (tuple(int(x) for x in step.parts[4].split(' or ')) if step.parts[4] else FINE)
            elif step.kind == 'keep' or reply is None or skip:
                continue
            else:
                ok = has(reply, values.fill(step.parts[0])) == (step.kind == 'has')
            fine = fine and self.expect(ok, 'data loss', goal.area, f'At the end, what "{goal.name}" made is gone or wrong: {step.text.replace(chr(34), "")}', expected=step.text, actual=reply.status, reply=reply)
        return fine

    # -- Signing in ---------------------------------------------------------

    async def sign_in(self):
        entry, m = self.world.target.entry, self.memory
        if entry['sign_up']['api'] and not m.things.get('registered'):
            self.goal = 'signing up'
            values = Values(self)
            await self.run_steps(entry['sign_up']['api'], values, 'sign up')
            m.things['registered'] = True
            self.world.registered += 1
            self.remember(entry['sign_up']['api'], values)
        steps = entry['sign_in']['api']
        if not steps:
            return
        self.goal = 'signing in'
        wrong, at = entry['sign_in']['wrong_api'], next((s for s in steps if '{password}' in s.text), None)
        if wrong and at and m.failed_sign_ins < 2 and self.slip('wrong_password', 'repeated_wrong_password', 'typo'):
            values = Values(self)
            values['password'] = self.mistakes.typo(m.password) + 'x'
            r = await self.request(at, values, 'sign in', want=tuple(wrong), slip='wrong_password', stop=False)
            self.expect(r.status not in (200, 201, 204) or r.status in wrong, 'security', 'sign in', 'A wrong password is accepted', expected=wrong, actual=r.status, reply=r)
            m.failed_sign_ins += 1
        values = Values(self)
        await self.run_steps(steps, values, 'sign in')
        self.remember(steps, values)
        m.failed_sign_ins = 0

    def remember(self, steps, values):
        self.kept.update({s.parts[1]: values[s.parts[1]] for s in steps if s.kind == 'keep'})

    async def reload(self):
        await self.do('everything', 'loads the page again', 'GET', next(iter(self.world.pages)).split('#')[0], want=FINE + (401,), slip='refresh', token=None, base=self.world.url, stop=False)

    async def go_back(self):
        await self.reload()


# -- A person in front of the screen ----------------------------------------

# How often a text can be seen, in the page or in its fields.
COUNT = """t => {
  const flat = x => x.replace(/\\s+/g, ' ').trim().toLowerCase(), want = flat(t);
  const fields = [...document.querySelectorAll('input:not([type=password]):not([type=hidden]), textarea')].filter(e => e.getBoundingClientRect().width).map(e => e.value);
  const picked = [...document.querySelectorAll('select')].filter(e => e.getBoundingClientRect().width).map(e => e.selectedOptions[0]?.text || '');
  return want ? flat([document.body?.innerText || '', ...fields, ...picked].join(' \\n ')).split(want).length - 1 : 1;
}"""
LINKS = """() => [...document.querySelectorAll('a[href]')].filter(a => a.origin === location.origin && a.getBoundingClientRect().width && !a.hasAttribute('download') && a.target !== '_blank')
  .map(a => [a.pathname + a.search + (a.hash.startsWith('#/') ? a.hash : ''), a.innerText.trim().slice(0, 60)])"""


class WebScreen(Screen):
    def __init__(self, s, page, base, relay):
        super().__init__(s, page, base, relay)
        app = s.world.target.app
        self.pages = s.world.pages
        self.not_for_exploring = re.compile('|'.join([RISKY, *map(re.escape, app.get('leave_alone', []))]), re.I)
        self.changes = 0

    def asked(self, r):
        super().asked(r)
        self.changes += r.method not in ('GET', 'HEAD', 'OPTIONS')

    def answered(self, r):
        if r.status >= 400 and self.s.world.own_request(r.url) and self.s.world.api_path(r.url) is None and 'favicon' not in r.url:
            self.failed.append((r.status, r.request.method, urlsplit(r.url).path, 'part', asyncio.ensure_future(self.body(r))))
        super().answered(r)

    def where_now(self) -> str:
        return self.s.world.inventory.match('GET', self.address()).split(' ', 1)[1]

    async def judge_failed(self, status, method, path, slip, text, after):
        route = self.s.world.inventory.match(method, path)
        if slip == 'part':
            await self.problem('user interface', f'A part of the page is missing: {path.rsplit("/", 1)[-1]} {status}', expected='every picture, script and style loads', actual=path)
        elif status >= 500:
            await self.problem('api error', f'{route} answered {status} to the app', actual=text, response=text)
        elif slip or status == 401:
            pass
        elif status == 404:
            await self.problem('navigation', f'The app asks for something that is not there: {route}', expected='found', actual=f'after: {after}; {text[:200]}')
        else:
            await self.problem('user interface', f'The app sends something the service refuses: {route} {status}', expected='accepted', actual=f'after: {after}; {text[:200]}', severity='low')

    # -- Moving around ------------------------------------------------------

    async def back_to(self, page: str):
        await self.page.goto(self.base + page)

    async def go(self, page: str) -> bool:
        s, p = self.s, self.page
        t = time.perf_counter()
        self.slip = None
        link = p.locator(f'a[href={json.dumps(page)}]').first
        clicked = False
        if s.person.navigation != 'search' and await link.count() and await link.is_visible():
            try:
                await link.click(timeout=4000)
                clicked = True
            except Exception:  # noqa: BLE001
                pass  # covered by something: they type the address
        if not clicked:
            await self.back_to(page)
        await self.settle()
        ms = (time.perf_counter() - t) * 1000
        self.where = self.where_now()
        self.rec.pages[page] += 1
        self.rec.timing(f'app: {self.where}', ms)
        self.log(f'opens {page}', ms=ms)
        if ms > s.cfg['slow_ms']['page'] and not s.cfg.get('browser_slow_ms'):  # slowed down on purpose, to watch
            await self.problem('performance', f'Opening {self.where} is slow', expected=f'under {s.cfg["slow_ms"]["page"]} ms', actual=f'{ms:.0f} ms')
        await self.look_over(f'opening {self.where}')
        await self.discover()
        return True

    async def discover(self):
        """Remembers pages linked from here, one of each kind."""
        w = self.s.world
        for path, text in await self.page.evaluate(LINKS):
            kind = w.inventory.match('GET', path.split('?')[0] if '#/' not in path else path)
            if kind not in w.page_kinds and len(w.pages) < 60 and not self.not_for_exploring.search(text) and not self.not_for_exploring.search(re.sub(r'[-_/]', ' ', path)) and not w.STATIC.search(path):
                w.page_kinds.add(kind)
                w.pages[path] = text
                w.inventory.pages.append(path)

    async def sign_in(self):
        entry, m = self.s.world.target.entry, self.s.memory
        first = next(iter(self.pages))
        await self.back_to(first)
        await self.settle()
        self.where = self.where_now()
        self.rec.pages[first] += 1
        await self.look_over('opening the app')
        await self.discover()
        if entry['sign_up']['steps'] and not m.things.get('registered'):
            self.s.goal = 'signing up'
            await self.persist(entry['sign_up']['steps'], None)
            m.things['registered'] = True
            self.s.world.registered += 1
        if not entry['sign_in']['steps']:
            return
        self.s.goal = 'signing in'
        if entry['sign_in']['wrong'] and m.failed_sign_ins < 2 and self.s.slip('wrong_password', 'repeated_wrong_password', 'typo'):
            m.failed_sign_ins += 1
            values = Values(self.s)
            values['password'] = self.s.mistakes.typo(m.password) + 'x'
            typed = max((n for n, s in enumerate(entry['sign_in']['steps']) if '{password}' in s.text), default=0)
            submit = next((n for n, s in enumerate(entry['sign_in']['steps']) if n > typed and s.kind in ('click', 'press')), typed)
            self.slip = 'wrong_password'
            await self.perform([*entry['sign_in']['steps'][:submit + 1], *entry['sign_in']['wrong']], values, None, wander=False)
            self.slip = None
        await self.persist(entry['sign_in']['steps'], None)
        m.failed_sign_ins = 0

    # -- Goals --------------------------------------------------------------

    def todo(self) -> dict:
        out = super().todo()
        if any(self.s.world.target.allowed(self.s.person, g) for g in self.s.world.target.goals.values()):
            out[self.a_goal] = 8.0
        return out

    async def a_goal(self):
        s = self.s
        g = choose(s, s.world.target)
        s.goal = 'in the app: ' + g.name
        try:
            s.made(g, await self.persist(g.steps, g.mistakes))
            s.memory.known[g.name] = s.memory.known.get(g.name, 0) + 1
            s.done.append(g.name)
        except Blocked:
            s.memory.disliked[g.name] = s.memory.disliked.get(g.name, 0) + 1
            raise
        await s.think()

    async def persist(self, steps: list[Step], mistakes: list | None) -> Values:
        """Does the steps, from the start again when they lost their way."""
        for go in range(3):
            values = Values(self.s)
            if await self.perform(steps, values, mistakes, wander=go < 2):
                break
        return values

    async def find(self, options: list, seconds: float = 8):
        async def look():
            for o in options:
                for i in range(min(await o.count(), 8)):
                    if await o.nth(i).is_visible():
                        return o.nth(i)
        return await until(look, seconds, 0.2)

    async def control(self, name: str, near: str | None = None):
        at = self.page
        if near is not None:
            row = self.page.locator('li, tr, article, section, div, [role=row], [role=listitem]').filter(has_text=near)
            at = row.filter(has=self.page.get_by_role('button', name=name, exact=True).or_(self.page.get_by_role('link', name=name, exact=True)).or_(self.page.get_by_text(name, exact=True))).last
        roles = ('button', 'link', 'tab', 'menuitem', 'checkbox', 'switch', 'radio', 'option')
        found = await self.find([*(at.get_by_role(r, name=name, exact=True) for r in roles), *(at.get_by_role(r, name=name) for r in roles), at.get_by_text(name, exact=True)])
        return found or await self.missing(f'Nothing called "{name}" to click')

    async def field(self, name: str):
        p = self.page
        found = await self.find([p.get_by_label(name, exact=True), p.get_by_placeholder(name, exact=True), p.get_by_label(name), p.get_by_placeholder(name), p.locator(f'[name={json.dumps(name)}]')])
        return found or await self.missing(f'No field called "{name}"')

    async def missing(self, what: str):
        await self.problem('broken function', f'{what} on {self.where}', expected='there, and possible to use', actual=squeeze(await self.page.inner_text('body'))[:400])
        raise Blocked(what)

    async def perform(self, steps: list[Step], values: Values, mistakes: list | None, wander: bool = True) -> bool:
        """Does the steps like a person. False when they lost their way and
        have to start again. Without a list of mistakes (signing up and in),
        nothing wrong is sent: it would change who they are."""
        s, p = self.s, self.page
        sent, last, wrong, doubled = self.changes, 'the start', None, False
        for n, step in enumerate(steps):
            # Before anything is sent, a reload or a closed dialog only costs
            # time; afterwards starting again would do it twice.
            lost = wander and n and self.changes == sent and wrong is None and s.slip('refresh', 'accidental_cancel')
            if lost:
                await (p.reload() if lost == 'refresh' else p.keyboard.press('Escape'))
                self.log('reloads the page in the middle' if lost == 'refresh' else 'presses Escape by accident', slip=lost)
                await self.settle()
                await self.look_over('losing their way')
                return False
            await s.think(0.4)
            kind, a = step.kind, [x and values.fill(x) for x in step.parts]
            t = time.perf_counter()
            if kind == 'open':
                self.slip = None if wander else self.slip
                await p.goto(self.base + values.fill(step.parts[0], lambda x: quote(x, safe='')))
            elif kind == 'reload':
                await p.reload()
            elif kind == 'go back':
                await p.go_back()
            elif kind == 'wait':
                await p.wait_for_timeout(int(a[0]) * 1000)
            elif kind == 'type':
                f = await self.field(a[1])
                named = [m for m in mistakes or [] if m.get('field') == step.parts[1]]
                slip = wander and wrong is None and s.slip(*(() if mistakes is None else ('missing_field', 'wrong_value', 'bad_characters', 'too_long')), 'typo')
                if slip and slip != 'typo' and named:
                    m = s.rng.choice(named)
                    self.slip, wrong = slip, (slip, f, a[0], m)
                    await self.type_into(f, values.fill(m['text']))
                elif slip == 'too_long' and '{' in step.text:
                    self.slip, wrong = slip, (slip, f, a[0], None)
                    await self.type_into(f, s.mistakes.long_text(5000))
                else:
                    if slip == 'typo':
                        await self.type_into(f, s.mistakes.typo(a[0]))
                        self.log('mistypes and corrects it', slip='typo')
                    await self.type_into(f, a[0])
            elif kind == 'choose':
                f = await self.field(a[1])
                if await f.evaluate('e => e.tagName') == 'SELECT':
                    await f.select_option(label=a[0], timeout=8000)
                else:
                    await f.click(timeout=8000)
                    await (await self.control(a[0])).click(timeout=8000)
            elif kind in ('check', 'uncheck'):
                await (await self.field(a[0])).set_checked(kind == 'check', timeout=8000)
            elif kind == 'upload':
                await (await self.upload_field(a[1])).set_input_files({'name': a[0], 'mimeType': 'text/plain', 'buffer': values['text'].encode()}, timeout=8000)
            elif kind in ('click', 'press'):
                await self.submit(step, a, wander and s.slip('double_submit'))
                doubled = self.doubled
                if wrong:
                    slip, f, right, m = wrong
                    await self.settle()
                    if m is None:
                        self.log('types far too much', slip=slip)
                        await self.look_over('typing far too much')
                        self.slip = None
                        return False
                    told = await until(lambda: self.count(values.fill(m['see'])), 6)
                    self.log(f'makes a mistake in "{step.text}"', slip=slip, ok=bool(told))
                    if not told:
                        await self.problem('validation', f'A mistake is not explained: "{m["text"]}" in {m["field"]}'.replace('"', ''), expected=m['see'], actual=squeeze(await p.inner_text('body'))[:400])
                        raise Blocked('the mistake was not explained')
                    await self.look_over('a mistake')
                    self.failed.clear()
                    self.slip, wrong = None, None
                    await s.think()
                    await self.type_into(f, right)
                    await self.submit(step, a, False)
            else:
                await self.seen(step, a[0], last, doubled)
                self.log(step.text, ms=(time.perf_counter() - t) * 1000)
                continue
            await self.settle()
            self.where = self.where_now()
            self.log(step.text, ms=(time.perf_counter() - t) * 1000, slip='double_submit' if doubled and kind == 'click' else None)
            await self.look_over(step.text)
            last = step.text
        return True

    doubled = False

    async def submit(self, step: Step, a: list, double):
        self.doubled = False
        if step.kind == 'press':
            return await self.page.keyboard.press(a[0])
        c = await self.control(a[0], a[1])
        # Twice only where it is the same thing once more, not switching back
        # and not hitting what has moved under the pointer.
        self.doubled = bool(double) and a[1] is None and await c.evaluate("e => !!e.closest('button, input[type=submit], [role=button]') && !e.closest('[aria-pressed], [aria-expanded], [role=switch], [role=tab]')")
        try:
            await (c.dblclick(timeout=8000, delay=DOUBLE) if self.doubled else c.click(timeout=8000))
        except Exception as e:  # noqa: BLE001
            if 'Timeout' not in type(e).__name__:
                raise
            why = next((x.strip('- ').strip() for x in str(e).splitlines() if 'intercepts pointer' in x or 'not enabled' in x or 'not stable' in x), 'it cannot be clicked')
            await self.problem('broken function', f'"{step.parts[0]}" cannot be clicked on a {self.s.person.device}', expected='it can be clicked', actual=why)
            raise Blocked(f'{a[0]} cannot be clicked') from e

    async def upload_field(self, name: str):
        # File fields are often hidden behind a nicer button.
        for o in (self.page.get_by_label(name), self.page.locator(f'input[type=file][name={json.dumps(name)}]'), self.page.locator('input[type=file]')):
            if await o.count():
                return o.first
        return await self.missing(f'No field called "{name}" for files')

    async def count(self, text: str) -> int:
        try:
            return await self.page.evaluate(COUNT, text)
        except Exception as e:  # noqa: BLE001
            if 'context was destroyed' in str(e) or 'navigat' in str(e):
                return 0
            raise

    async def seen(self, step: Step, text: str, last: str, doubled: bool):
        if step.kind == 'do not see':
            async def fine():
                return not await self.count(text)
        else:
            async def fine():
                return await self.count(text)
        note = ' (after a double click)' if doubled else ''
        plain = (step.parts[0], last.replace('"', ''))
        if not await self.happens(fine):
            await self.problem('broken function', f'{plain[0]} is {"still" if step.kind == "do not see" else "not"} shown after: {plain[1]}{note}', expected=step.text, actual=f'looked for: {text}; the page: {squeeze(await self.page.inner_text("body"))[:400]}')
            raise Blocked(f'{step.text} did not come true')
        if step.kind == 'see once' and (n := await self.count(text)) > 1:
            await self.problem('wrong logic', f'{plain[0]} is there more than once after: {plain[1]}{note}', expected='once', actual=f'{n} times', severity='high')
