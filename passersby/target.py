"""What an app under test tells Passersby about itself.

A `Target` describes the app: its goals, roles and areas. A `World` is the app
during one run: starting it, accounts, watching it, checks at the end. The
target in `web.py` does both for any web app from a small settings file. Apps
that need more write their own: a folder with a `target.py` that has a class
called `App`.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import random
import shutil
import sys
import time
from pathlib import Path

from .config import WORK
from .goals import Goals
from .issues import Issues
from .people import Person
from .record import Recorder

OWN = Path(__file__).resolve().parent.parent / 'targets'


class Unsafe(Exception):
    """A request that must not be sent."""


class TargetError(Exception):
    """The description of the app cannot be used."""


class Memory:
    """What a person remembers from one sitting to the next."""

    def __init__(self, password: str = ''):
        self.password = password
        self.failed_sign_ins = 0
        self.known: dict[str, int] = {}        # goal -> times it worked
        self.disliked: dict[str, int] = {}     # goal -> times it went wrong
        self.unfinished: list[str] = []
        self.things: dict = {}


class Target:
    name = 'the app'                 # what people read
    key = 'app'                      # for file names
    spec = ''                        # how to find it again, for a replay
    areas: tuple = ()                # parts of the app people care about
    interests: dict = {}             # kind of person -> {area: how strongly}
    settings: dict = {}              # its own settings and defaults, over config.json
    skilled_roles: tuple = ()        # roles newcomers seldom have
    fiddly_on_phones: tuple = ()     # areas people avoid on a phone
    android: dict | None = None      # the [android] settings, for apps on phones
    web = True                       # has pages for browsers

    def __init__(self):
        self.goals = Goals()

    def load(self) -> Goals:
        """All goals people can have."""
        return self.goals

    def check(self, cfg: dict):
        """Raises ConfigError when a setting makes no sense for this app."""

    def allowed(self, person: Person, goal) -> bool:
        return not goal.needs or person.role in goal.needs

    def android_steps(self, goal) -> list:
        """The steps of a goal for people with an Android phone."""
        return []

    def has_goals(self, person: Person) -> bool:
        return any(self.allowed(person, g) for g in self.goals.values())

    def shape_likes(self, role: str, likes: dict, rng: random.Random):
        """Changes how much a person likes the areas, by their role."""

    def limited(self, role: str, rng: random.Random) -> bool:
        """Whether a person may see only a part of the app."""
        return False

    def inventory(self):
        """What there is to test. Without a source to read: what was used."""
        return Inventory()

    def world(self, cfg, seed, people, rec, issues, name) -> World:
        raise NotImplementedError


class Inventory:
    """Addresses as they are met, with numbers and ids taken out."""

    def __init__(self):
        self.pages: list[str] = []

    @staticmethod
    def match(method: str, path: str) -> str:
        import re
        parts = path.split('?')[0].split('/')
        return f'{method} ' + '/'.join('{id}' if re.fullmatch(r'\d+|[0-9a-fA-F-]{8,}|(?=\w*\d)[\w-]{16,}', x) else x for x in parts)

    @staticmethod
    def left_out(path: str, method: str = '') -> str | None:
        return None

    def coverage(self, used: dict, goals: dict) -> list[dict]:
        return [{'feature': '', 'method': r.split(' ', 1)[0], 'path': r.split(' ', 1)[1], 'used': n, 'why not': None, 'goals': []} for r, n in sorted(used.items(), key=lambda x: x[0].split(' ', 1)[::-1])]

    def controls(self) -> dict[str, int]:
        """Page -> how many buttons and fields its source has, if that is known."""
        return {}


class World:
    """The app during one run."""

    prefix = ''          # what comes before every API path
    own_addresses = True  # everyone comes from a loopback address of their own

    def __init__(self, target: Target, cfg: dict, seed: int, people: list[Person], rec: Recorder, issues: Issues, name: str):
        self.target, self.cfg, self.seed, self.people, self.rec, self.issues = target, cfg, seed, people, rec, issues
        self.work = WORK / name                # this run's own folder, removed afterwards
        self.inventory = target.inventory()
        self.cast = people                     # those who get an account (fewer in a replay)
        self.errors: list[dict] = []           # mistakes of the simulation itself
        self.memories: dict[int, Memory] = {}
        self.registered = 0
        self.stopping = False
        self.process = None                    # psutil.Process of the app, when it is ours
        # Passwords are made up for every run and never written down.
        self.secret = random.SystemRandom().randrange(1 << 60)

    def password(self, p: Person) -> str:
        return f'Sim-{random.Random(f"{self.secret}/{p.number}").randrange(1 << 48):012x}-pw'

    # -- The app ------------------------------------------------------------

    @property
    def base(self) -> str:
        raise NotImplementedError

    async def start(self, say=print):
        """Starts the app if need be, makes accounts, fills `memories`."""
        raise NotImplementedError

    def alive(self) -> bool:
        return True

    def stop(self):
        self.stopping = True

    def clean_up(self):
        """Removes this run's folder, and only that."""
        if WORK.resolve() not in self.work.resolve().parents:
            raise Unsafe(f'{self.work} is not a folder of the simulation')
        for _ in range(10):
            shutil.rmtree(self.work, ignore_errors=True)
            if not self.work.exists():
                return
            time.sleep(0.5)

    # -- Safety -------------------------------------------------------------

    def why_not(self, method: str, path: str, body=None) -> str | None:
        """Why a request must not be sent, or None when it is fine."""
        return None

    def while_exploring(self, path: str) -> bool:
        """What may change while somebody just tries buttons: nothing of
        anyone's."""
        return False

    def own_request(self, url: str) -> bool:
        """Whether a browser may load this address."""
        return url.startswith(('http://127.0.0.1:', 'data:', 'blob:'))

    def api_path(self, url: str) -> str | None:
        """The API path in an address a browser asks for, or None when it is
        no API request."""
        return None

    # -- Watching -----------------------------------------------------------

    def recent_log(self) -> list[str]:
        return []

    def check_log(self):
        pass

    def stopped_by_itself(self):
        self.issues.add('crash', 'service', 'The service stopped by itself', expected='keeps running', actual='not running', logs=self.recent_log())
        self.check_log()

    async def watch(self, every: float = 2.0):
        """Samples the app's memory, processor time and handles, reads its
        log, and notices when it stops."""
        import psutil
        if self.process:
            self.process.cpu_percent()
        last = time.perf_counter()
        while not self.stopping:
            await asyncio.sleep(every)
            now = time.perf_counter()
            self.rec.lag.append(max(0.0, now - last - every) * 1000)
            last = now
            if not self.alive():
                self.stopped_by_itself()
                return
            sample = {'at': round(time.time() - self.rec.started, 1), 'active': self.rec.active, 'in_flight': self.rec.in_flight}
            if self.process:
                try:
                    family = [self.process, *self.process.children(recursive=True)]
                    with self.process.oneshot():
                        sample.update({
                            'memory_mb': round(sum(p.memory_info().rss for p in family) / 1e6, 1), 'cpu_percent': round(self.process.cpu_percent(), 1),
                            'threads': self.process.num_threads(), 'handles': self.process.num_handles() if os.name == 'nt' else self.process.num_fds()})
                except psutil.Error:
                    continue
            self.rec.samples.append(sample)
            self.check_log()

    # -- People -------------------------------------------------------------

    def sitting(self, person: Person, number: int):
        """One sitting of a person over the API: a `hands.Sitting`."""
        raise NotImplementedError

    def screen(self, sitting, page, base: str, relay):
        """The app in a browser: a `browser.Screen`."""
        raise NotImplementedError

    def relay_port(self) -> int | None:
        """The port browsers reach through a relay, so each person has an
        address of their own; None lets them connect directly."""
        return None

    # -- At the end ---------------------------------------------------------

    async def final_checks(self) -> dict:
        return {}


def short(at: Path) -> str:
    """The path without the name of this computer's user: it is kept with the
    results."""
    at = at.resolve()
    return str(Path('~') / at.relative_to(Path.home())) if Path.home() in at.parents else str(at)


def load(spec: str) -> Target:
    """The target called `spec`: a settings file, a folder with a `target.py`,
    or the name of a folder in `targets`."""
    at = Path(spec).expanduser()
    if at.suffix == '.toml':
        from .web import WebTarget
        if not at.is_file():
            raise TargetError(f'there is no file {at}')
        target = WebTarget(at)
        target.spec = short(at)
        return target
    folder = at if (at / 'target.py').is_file() else OWN / spec
    if not (folder / 'target.py').is_file():
        raise TargetError(f'{spec} is neither a .toml file nor a folder with a target.py')
    folder = folder.resolve()
    if str(folder.parent) not in sys.path:
        sys.path.insert(0, str(folder.parent))
    target = importlib.import_module(f'{folder.name}.target').App()
    target.spec = short(folder)
    return target
