"""People who use an Android app on a phone or an emulator, through adb and UI
Automator (the uiautomator2 package). Each device has one person at a time,
like a browser; everything they meet is looked over.

What the app shows is read the way a screen reader reads it: the text and
description of each control. Steps name controls the same way, so the same
plain steps as in a browser work here."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import socket
import subprocess
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

from .browser import BAD_TEXT
from .goals import choose
from .hands import Blocked, GaveUp
from .target import TargetError

KEYS = {'package', 'apk', 'activity', 'extras', 'devices', 'emulator', 'fresh', 'link'}
KEYCODES = {'enter': 66, 'back': 4, 'escape': 111, 'tab': 61, 'home': 3, 'delete': 67, 'backspace': 67, 'space': 62, 'search': 84, 'menu': 82}
BOUNDS = re.compile(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]')
PERMISSIONS = re.compile(r'permissioncontroller|packageinstaller')
ALLOW = re.compile(r'permission_allow(_foreground_only|_one_time)?_button$')
SYSTEM = ('com.android.systemui', 'android')


# -- The Android SDK ----------------------------------------------------------

def sdk() -> Path | None:
    for at in (os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT'), Path(os.environ.get('LOCALAPPDATA', '')) / 'Android' / 'Sdk',
               Path.home() / 'Library' / 'Android' / 'sdk', Path.home() / 'Android' / 'Sdk'):
        if at and (Path(at) / 'platform-tools').is_dir():
            return Path(at)
    return None


def tool(*parts: str) -> str | None:
    name = parts[-1] + ('.exe' if os.name == 'nt' else '')
    root = sdk()
    if root and (root.joinpath(*parts[:-1]) / name).is_file():
        return str(root.joinpath(*parts[:-1]) / name)
    return shutil.which(parts[-1])


def adb_path() -> str:
    found = tool('platform-tools', 'adb')
    if not found:
        raise TargetError('adb is missing: install the Android SDK platform tools (Android Studio does), or set ANDROID_HOME')
    return found


def adb(*args, serial: str | None = None, timeout: float = 60, binary: bool = False):
    """Runs adb; its output, or what went wrong."""
    command = [adb_path(), *(('-s', serial) if serial else ()), *map(str, args)]
    try:
        done = subprocess.run(command, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        raise TargetError(f'adb {" ".join(map(str, args))} did not end within {timeout} s') from e
    if binary:
        return done.stdout
    return (done.stdout + done.stderr).decode('utf-8', 'replace').replace('\r\n', '\n')


def ready_devices() -> list[str]:
    out = adb('devices')
    return [line.split('\t')[0] for line in out.splitlines()[1:] if line.endswith('\tdevice')]


def emulators() -> list[str]:
    found = tool('emulator', 'emulator')
    if not found:
        return []
    out = subprocess.run([found, '-list-avds'], capture_output=True, text=True, timeout=60).stdout
    return [x.strip() for x in out.splitlines() if x.strip() and not x.startswith(('INFO', 'WARNING', 'ERROR'))]


def free_emulator_port() -> int:
    used = {int(s.split('-')[1]) for s in ready_devices() if s.startswith('emulator-')}
    for port in range(5554, 5684, 2):
        if port in used:
            continue
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
            except OSError:
                continue
        return port
    raise TargetError('no free port for another emulator')


# -- One phone or emulator --------------------------------------------------

class Device:
    """A phone or emulator, used by one person at a time. Its methods block:
    `AndroidScreen.call` runs them on a thread."""

    def __init__(self, serial: str, package: str):
        self.serial, self.package = serial, package
        self.ui = None
        self.started: subprocess.Popen | None = None   # an emulator Passersby started
        self.component = ''
        self.density = 160
        self.name = serial

    def shell(self, command: str, timeout: float = 60) -> str:
        return adb('shell', command, serial=self.serial, timeout=timeout)

    def connect(self):
        os.environ.setdefault('ADBUTILS_ADB_PATH', adb_path())   # the SDK's adb, not a second one
        import uiautomator2
        self.ui = uiautomator2.connect(self.serial)
        m = re.findall(r'density: (\d+)', self.shell('wm density'))
        self.density = int(m[-1]) if m else 160   # an override comes last
        self.name = f'{self.shell("getprop ro.product.model").strip()} (Android {self.shell("getprop ro.build.version.release").strip()})'

    def find_start(self, activity: str | None):
        if activity:
            self.component = activity if '/' in activity else f'{self.package}/{activity}'
            return
        out = self.shell(f'cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {self.package}').strip().splitlines()
        if not out or '/' not in out[-1]:
            raise TargetError(f'{self.package} has nothing to start on {self.serial}: is it installed? Give apk, or activity')
        self.component = out[-1].strip()

    def start(self, extras: dict, *, cold: bool = False) -> float:
        """Starts the app, or brings it back to the front. Milliseconds."""
        if cold:
            self.shell(f'am force-stop {self.package}')
        given = ' '.join(f'--es {quote(k)} {quote(str(v))}' for k, v in extras.items())
        t = time.perf_counter()
        self.shell(f'am start -W -n {self.component} {given}', timeout=90)
        return (time.perf_counter() - t) * 1000

    def open_link(self, url: str) -> float:
        t = time.perf_counter()
        self.shell(f'am start -W -a android.intent.action.VIEW -d {quote(url)} {self.package}', timeout=90)
        return (time.perf_counter() - t) * 1000

    def clear(self):
        self.shell(f'pm clear {self.package}')

    def tree(self) -> ET.Element:
        return ET.fromstring(self.ui.dump_hierarchy(compressed=False))

    def tap(self, x: int, y: int):
        self.ui.click(x, y)

    def double_tap(self, x: int, y: int):
        self.ui.double_click(x, y, 0.08)

    def swipe(self, x: int, y1: int, y2: int, seconds: float = 0.25):
        self.ui.swipe(x, y1, x, y2, seconds)

    def type(self, text: str):
        """Into the field that has the focus, replacing what is there."""
        field = self.ui(focused=True)
        if field.exists:
            field.set_text(text)
        else:
            self.ui.send_keys(text, clear=True)

    def key(self, name: str):
        self.shell(f'input keyevent {KEYCODES.get(name.lower(), name)}')

    def turn(self, landscape: bool):
        self.shell(f'settings put system accelerometer_rotation 0; settings put system user_rotation {1 if landscape else 0}')

    def front(self) -> tuple[str, str]:
        now = self.ui.app_current()
        return now.get('package', ''), now.get('activity', '')

    def looks(self, box: tuple[int, int, int, int]) -> str:
        """A fingerprint of how a part of the screen looks, without the
        scroll bar at its right edge."""
        x1, y1, x2, y2 = box
        picture = self.ui.screenshot().crop((x1, y1, x2 - max(12, (x2 - x1) // 20), y2))
        return hashlib.md5(picture.tobytes()).hexdigest()

    def screenshot(self) -> bytes | None:
        try:
            png = adb('exec-out', 'screencap', '-p', serial=self.serial, timeout=20, binary=True)
            return png if png.startswith(b'\x89PNG') else None
        except TargetError:
            return None

    def clock(self) -> str:
        return self.shell("date '+%m-%d %H:%M:%S.000'").strip()

    def crashes(self, since: str) -> list[list[str]]:
        """Crashes of the app since then, each with its stack."""
        out = self.shell(f"logcat -d -b crash -v brief -T '{since}'")
        blocks, block = [], None
        for line in out.splitlines():
            if 'FATAL EXCEPTION' in line or 'Fatal signal' in line or line.startswith(('E/AndroidRuntime', 'F/libc', 'F/DEBUG')) and block is None:
                block = []
                blocks.append(block)
            if block is not None and line.strip():
                block.append(re.sub(r'^[EFW]/[\w.]+\s*\(\s*\d+\):\s?', '', line))
        return [b for b in blocks if any(f'Process: {self.package}' in x or self.package in x for x in b[:4])]

    def not_responding(self, since: str) -> list[str]:
        out = self.shell(f"logcat -d -b events -v brief -T '{since}' -s am_anr")
        return [x for x in out.splitlines() if self.package in x]

    def stop_emulator(self):
        if self.started:
            adb('emu', 'kill', serial=self.serial, timeout=30)
            try:
                self.started.wait(60)
            except subprocess.TimeoutExpired:
                self.started.kill()


def quote(text: str) -> str:
    """For the device's shell."""
    return "'" + str(text).replace("'", "'\\''") + "'"


async def prepare(world, say) -> list[Device]:
    """The devices for this run, ready: an emulator is started when none is
    there, the app installed, and the app's service reachable from them."""
    conf = world.target.android
    package = conf['package']
    wanted = conf.get('devices') or []
    there = await asyncio.to_thread(ready_devices)
    serials = [s for s in wanted if s in there] if wanted else there[:1]
    missing = [s for s in wanted if s not in there]
    if missing:
        raise TargetError(f'not connected: {", ".join(missing)}. Connected: {", ".join(there) or "nothing"}')
    devices = [Device(s, package) for s in serials]
    if not devices:
        avds = await asyncio.to_thread(emulators)
        avd = conf.get('emulator') or (avds[0] if avds else None)
        if not avd:
            raise TargetError('no phone or emulator is connected, and there is no emulator to start: make one in Android Studio, or give emulator')
        if avds and avd not in avds:
            raise TargetError(f'there is no emulator called {avd}; there are: {", ".join(avds)}')
        devices = [await start_emulator(avd, world.cfg.get('show_browsers'), say)]
    for d in devices:
        await asyncio.to_thread(set_up, d, world, conf, say)
    return devices


async def start_emulator(avd: str, show: bool, say) -> Device:
    port = free_emulator_port()
    serial = f'emulator-{port}'
    say(f'  starting the emulator {avd}' + ('' if show else ', without a window'))
    command = [tool('emulator', 'emulator'), '-avd', avd, '-port', str(port), '-no-audio', '-no-boot-anim', '-no-snapshot-save', *(() if show else ('-no-window',))]
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t = time.time()
    while time.time() - t < 300:
        if proc.poll() is not None:
            raise TargetError(f'the emulator {avd} ended with code {proc.returncode}')
        if serial in await asyncio.to_thread(ready_devices) and adb('shell', 'getprop sys.boot_completed', serial=serial, timeout=20).strip() == '1':
            d = Device(serial, '')
            d.started = proc
            say(f'  emulator ready after {time.time() - t:.0f} s')
            return d
        await asyncio.sleep(2)
    proc.kill()
    raise TargetError(f'the emulator {avd} did not start within 5 minutes')


def set_up(d: Device, world, conf: dict, say):
    d.package = conf['package']
    if conf.get('apk'):
        out = adb('install', '-r', '-t', '-g', conf['apk'], serial=d.serial, timeout=300)
        if 'Success' not in out:
            raise TargetError(f'installing {conf["apk"]} on {d.serial} failed: {out.strip()[-400:]}')
    if f'package:{d.package}' not in d.shell(f'pm list packages {d.package}'):
        raise TargetError(f'{d.package} is not installed on {d.serial}: give apk')
    d.find_start(conf.get('activity'))
    # The app reaches the service as 127.0.0.1:{port} on the device, too.
    if world.url and world.port and re.match(r'https?://(127\.0\.0\.1|localhost)', world.url):
        adb('reverse', f'tcp:{world.port}', f'tcp:{world.port}', serial=d.serial)
    d.connect()
    d.turn(False)
    say(f'  {d.name} ({d.serial}): {d.package}')


def finish(devices: list[Device]):
    for d in devices:
        try:
            d.turn(False)
            d.shell('settings put system accelerometer_rotation 1')
        except Exception:  # noqa: BLE001
            pass
        d.stop_emulator()


# -- Reading the screen -----------------------------------------------------

def bounds(e) -> tuple[int, int, int, int]:
    m = BOUNDS.match(e.get('bounds', ''))
    return tuple(map(int, m.groups())) if m else (0, 0, 0, 0)


def area(e) -> int:
    x1, y1, x2, y2 = bounds(e)
    return max(0, x2 - x1) * max(0, y2 - y1)


def middle(e) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds(e)
    return (x1 + x2) // 2, (y1 + y2) // 2


def flat(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text or '')).strip()


def is_field(e) -> bool:
    return e.get('editable') == 'true' or 'EditText' in e.get('class', '')


def own_text(e) -> str:
    """What a node says, without the hint an empty field shows."""
    text = flat(e.get('text'))
    return '' if is_field(e) and text and text == flat(e.get('hint')) else text


def name(e) -> str:
    """What a screen reader says for it. A field is named by its hint, not by
    what was typed into it."""
    if is_field(e):
        return (flat(e.get('hint')) or flat(e.get('content-desc')) or own_text(e))[:80]
    return (own_text(e) or flat(e.get('content-desc')) or flat(e.get('hint')))[:80]


def short(e) -> str:
    return e.get('class', '').rsplit('.', 1)[-1] or 'view'


class Screen:
    """One reading of what is on the screen, with the app's own nodes."""

    def __init__(self, root: ET.Element, package: str):
        self.root = root
        self.parent = {c: p for p in root.iter() for c in p}
        self.all = [e for e in root.iter('node')]
        self.mine = [e for e in self.all if e.get('package') == package and e.get('visible-to-user', 'true') == 'true' and area(e) > 0]

    def texts(self) -> str:
        return ' \n '.join(x for e in self.mine for x in (own_text(e), flat(e.get('content-desc'))) if x)

    def count(self, text: str) -> int:
        want = flat(text).lower()
        return flat(self.texts()).lower().count(want) if want else 1

    def signature(self) -> tuple:
        return tuple((e.get('class'), e.get('text'), e.get('content-desc'), e.get('bounds'), e.get('checked')) for e in self.mine)

    def subtree_text(self, e) -> str:
        return ' '.join(x for n in e.iter('node') for x in (own_text(n), flat(n.get('content-desc'))) if x)

    def tappable(self, e):
        """What takes a tap on this node: itself, or the nearest that can."""
        at = e
        while at is not None and at.tag == 'node':
            if at.get('clickable') == 'true' or at.get('checkable') == 'true' or is_field(at):
                return at
            at = self.parent.get(at)
        return e

    def near(self, hits: list, text: str) -> list:
        """The hits in the same row or card as the text, closest first."""
        want, scored = flat(text).lower(), []
        for e in hits:
            at = self.parent.get(e)
            while at is not None and at.tag == 'node':
                if want in self.subtree_text(at).lower():
                    scored.append((area(at), e))
                    break
                at = self.parent.get(at)
        return [e for _, e in sorted(scored, key=lambda x: x[0])]

    def control(self, wanted: str, near: str | None = None):
        w = flat(wanted)
        tests = (lambda e: own_text(e) == w or flat(e.get('content-desc')) == w,
                 lambda e: (own_text(e).lower() == w.lower() or flat(e.get('content-desc')).lower() == w.lower()),
                 lambda e: e.get('resource-id', '').endswith('/' + w),
                 lambda e: w.lower() in own_text(e).lower() or w.lower() in flat(e.get('content-desc')).lower())
        for test in tests:
            hits = [e for e in self.mine if test(e)]
            if near is not None:
                hits = self.near(hits, near)
            if hits:
                # A visible button over a text that says the same.
                hits.sort(key=lambda e: self.tappable(e).get('clickable') != 'true')
                return self.tappable(hits[0])
        return None

    def field(self, wanted: str, kind=is_field):
        w = flat(wanted).lower()
        fits = [e for e in self.mine if kind(e)]
        for test in (lambda e: flat(e.get('hint')).lower() == w or flat(e.get('content-desc')).lower() == w,
                     lambda e: e.get('resource-id', '').lower().endswith('/' + w),
                     lambda e: w in flat(e.get('hint')).lower() or w in flat(e.get('content-desc')).lower()):
            hits = [e for e in fits if test(e)]
            if hits:
                return hits[0]
        # A label, and the field after it.
        for n, e in enumerate(self.mine):
            if not kind(e) and own_text(e).lower() == w:
                after = next((f for f in self.mine[n + 1:] if kind(f)), None)
                if after is not None:
                    return after
        return None

    def list(self):
        """The biggest part of the screen that scrolls, if any."""
        scrolling = [e for e in self.mine if e.get('scrollable') == 'true' and 'Spinner' not in e.get('class', '')]
        return max(scrolling, key=area, default=None)

    def controls(self) -> list:
        return [e for e in self.mine if (e.get('clickable') == 'true' or e.get('checkable') == 'true' or is_field(e)) and e.get('enabled', 'true') == 'true']

    def popup(self) -> bool:
        """Whether a menu, a list to choose from or a small dialog of the app
        is open over the rest of it: then only that is read, and what is
        behind it cannot be seen."""
        if not self.mine:
            return False
        width = max((bounds(e)[2] for e in self.all), default=0)
        height = max((bounds(e)[3] for e in self.all), default=0)
        x1 = min(bounds(e)[0] for e in self.mine)
        y1 = min(bounds(e)[1] for e in self.mine)
        x2 = max(bounds(e)[2] for e in self.mine)
        y2 = max(bounds(e)[3] for e in self.mine)
        return width * height > 0 and (x2 - x1) * (y2 - y1) < 0.6 * width * height


# -- A person with the phone ------------------------------------------------

class AndroidScreen:
    """The app on a phone, with one person in front of it."""

    def __init__(self, s, device: Device):
        from .web import RISKY
        self.s, self.d = s, device
        self.rec, self.world = s.rec, s.world
        conf = self.world.target.android
        self.package, self.extras, self.link = conf['package'], dict(conf.get('extras', {})), conf.get('link')
        self.not_for_exploring = re.compile('|'.join([RISKY, *map(re.escape, self.world.target.app.get('leave_alone', []))]), re.I)
        self.where = 'start'
        self.since = ''
        self.slip: str | None = None
        self.checked: set = set()   # screens looked at for accessibility

    async def call(self, fn, *a, **kw):
        return await asyncio.to_thread(fn, *a, **kw)

    async def screen(self) -> Screen:
        return Screen(await self.call(self.d.tree), self.package)

    # -- Writing down -------------------------------------------------------

    def log(self, action: str, *, slip=None, ok=True, ms=0.0, **more):
        step = {'goal': self.s.goal, 'feature': f'app: {self.where}', 'action': action, 'slip': slip, 'ok': ok, 'ms': round(ms, 1), 'device': f'android {self.s.person.device}', **more}
        self.s.steps.append(step)
        self.rec.event(person=self.s.person.id, role=self.s.person.role, experience=self.s.person.experience, sitting=self.s.id, their_time=round(self.s.sim_seconds, 1), **step)

    async def problem(self, kind: str, title: str, *, expected='', actual='', severity=None, logs=None, screen: Screen | None = None):
        shot = await self.call(self.d.screenshot)
        self.s.trouble += 1
        self.s.issues.add(kind, f'app: {self.where}', title, expected=expected, actual=actual, person=self.s.person, session=self.s.id, steps=list(self.s.steps), severity=severity,
                          logs=logs or self.world.recent_log(), screenshot=shot,
                          extra={'device': self.d.name, 'screen': screen.texts()[:1500] if screen else None, 'activity': self.where})

    # -- The app ------------------------------------------------------------

    async def begin(self):
        """A clean app for this person, as if just installed."""
        self.since = await self.call(self.d.clock)
        if self.world.target.android.get('fresh', True):
            await self.call(self.d.clear)
        await self.call(self.d.turn, False)
        await self.open_app(cold=True, what='opening the app')

    async def open_app(self, cold: bool, what: str):
        ms = await self.call(self.d.start, self.extras, cold=cold)
        await self.settled(ms, what)

    async def settled(self, ms: float, what: str):
        ms += await self.settle()
        here = await self.where_now()
        self.rec.pages[here] += 1
        self.rec.timing(f'app: {here}', ms)
        self.log(what, ms=ms)
        if ms > self.s.cfg['slow_ms']['page']:
            await self.problem('performance', f'{what.capitalize()} is slow', expected=f'under {self.s.cfg["slow_ms"]["page"]} ms', actual=f'{ms:.0f} ms')
        await self.look_over(what)

    async def where_now(self) -> str:
        pkg, activity = await self.call(self.d.front)
        if pkg == self.package and activity:
            self.where = activity.rsplit('.', 1)[-1] if activity.startswith(self.package) else activity.lstrip('.')
        return self.where

    async def settle(self, seconds: float = 8.0) -> float:
        """Waits until the screen stops changing, as a person does."""
        t = time.perf_counter()
        await asyncio.sleep(0.25)
        before = None
        while time.perf_counter() - t < seconds:
            now = (await self.screen()).signature()
            if now == before:
                break
            before = now
            await asyncio.sleep(0.3)
        return (time.perf_counter() - t) * 1000

    async def look_over(self, after: str, screen: Screen | None = None):
        """Whether the app is all right after a step: still there, not
        crashed, not frozen, and nothing odd on the screen."""
        crashed = await self.call(self.d.crashes, self.since)
        frozen = await self.call(self.d.not_responding, self.since)
        if crashed or frozen:
            self.since = await self.call(self.d.clock)
            screen = await self.screen()
            if crashed:
                stack = crashed[0]
                cause = next((x for x in stack if re.search(r'(Exception|Error)\b', x) and 'FATAL' not in x), stack[0])
                await self.problem('crash', f'The app crashes after: {after}', expected='keeps running', actual=cause.strip()[:300], severity='critical', logs=stack[:30], screen=screen)
            else:
                await self.problem('crash', f'The app stops responding after: {after}', expected='answers within 5 s', actual=frozen[0][:300], severity='high', logs=frozen[:5], screen=screen)
            await self.recover()
            raise Blocked('the app crashed' if crashed else 'the app froze')
        screen = screen or await self.screen()
        pkg, _ = await self.call(self.d.front)
        if pkg != self.package:
            screen = await self.elsewhere(pkg, after)
        await self.where_now()
        m = BAD_TEXT.search(screen.texts())
        if m:
            text = screen.texts()
            await self.problem('user interface', f'The screen shows "{m.group(0)}"', actual=flat(text[max(0, m.start() - 60):m.end() + 40]), screen=screen)
        if self.where not in self.checked:
            self.checked.add(self.where)
            await self.check_accessibility(screen)
        return screen

    async def elsewhere(self, pkg: str, after: str) -> Screen:
        """Not in the app any more: a permission to give, or somewhere the
        person did not mean to go."""
        for _ in range(3):
            whole = Screen(await self.call(self.d.tree), pkg)
            allow = next((e for e in whole.mine if ALLOW.search(e.get('resource-id', ''))), None)
            if PERMISSIONS.search(pkg) and allow is not None:
                await self.call(self.d.tap, *middle(allow))
                self.log(f'allows what the app asks for: {name(allow)}')
            else:
                self.log(f'ends up in {pkg or "nothing"} after: {after}', ok=True)
                await self.call(self.d.key, 'back')
            await asyncio.sleep(0.6)
            pkg, _ = await self.call(self.d.front)
            if pkg == self.package:
                return await self.screen()
        await self.open_app(cold=False, what='opening the app again')
        return await self.screen()

    async def recover(self):
        """After a crash: closes what the system shows, and opens the app."""
        whole = Screen(await self.call(self.d.tree), 'android')
        close = next((e for e in whole.mine if re.fullmatch(r'(close app|close|ok|wait)', name(e), re.I)), None)
        if close is not None:
            await self.call(self.d.tap, *middle(close))
        try:
            await self.call(self.d.start, self.extras, cold=True)
            await self.settle()
            await self.where_now()
        except TargetError:
            pass

    async def check_accessibility(self, screen: Screen):
        per_dp = self.d.density / 160
        for e in screen.controls():
            if is_field(e):
                continue
            label = name(e) or screen.subtree_text(e)
            x1, y1, x2, y2 = bounds(e)
            if not label:
                await self.problem('accessibility', f'A button without a name: {short(e)}', expected='a name a screen reader can say', actual=e.get('resource-id') or e.get('bounds'))
            elif (x2 - x1) / per_dp < 40 and (y2 - y1) / per_dp < 40:
                await self.problem('accessibility', f'A button smaller than a fingertip: {label[:40]}', expected='at least 48 by 48 dp', actual=f'{(x2 - x1) / per_dp:.0f} by {(y2 - y1) / per_dp:.0f} dp')

    async def missing(self, what: str, screen: Screen):
        await self.problem('broken function', f'{what} on {self.where}', expected='there, and possible to use', actual=screen.texts()[:400], screen=screen)
        raise Blocked(what)

    async def find(self, look, seconds: float = 8):
        """Waits for something to appear, as a person looks for it: closes a
        menu that is in the way, looks once through what scrolls, then waits
        a while."""
        end = time.perf_counter() + seconds
        scrolled = closed = False
        while True:
            screen = await self.screen()
            found = look(screen)
            if found is not None:
                return found, screen
            if not closed and screen.popup():
                closed = True
                self.log('closes what is open over the app', ok=True)
                await self.call(self.d.key, 'back')
                await self.settle(3)
                continue
            if not scrolled and screen.list() is not None:
                scrolled = True
                async for sc in self.scroll_through():
                    found = look(sc)
                    if found is not None:
                        return found, sc
                continue
            if time.perf_counter() > end:
                return None, screen
            await asyncio.sleep(0.4)

    async def scroll(self, screen: Screen, down: bool) -> Screen | None:
        """Scrolls the list a page; None when it does not move any more."""
        part = screen.list()
        if part is None:
            return None
        x1, y1, x2, y2 = bounds(part)
        # A row taller than the list reads the same on every page, cut to
        # what is visible: then only how the list looks tells it moved.
        tall = any(e is not part and bounds(e)[1] <= y1 and bounds(e)[3] >= y2 for e in part.iter('node'))
        before = await self.call(self.d.looks, (x1, y1, x2, y2)) if tall else None
        top, bottom = y1 + (y2 - y1) // 5, y2 - (y2 - y1) // 5
        await self.call(self.d.swipe, (x1 + x2) // 2, bottom if down else top, top if down else bottom)
        await asyncio.sleep(0.35)
        after = await self.screen()
        if after.signature() != screen.signature():
            return after
        if before is None:
            return None
        return after if await self.call(self.d.looks, (x1, y1, x2, y2)) != before else None

    async def scroll_through(self, most: int = 40):
        """Every part of the list, from the top to the bottom; afterwards back
        at the top. Long notes or many rows take many pages, and a person
        looking for theirs goes on to the end."""
        screen = await self.screen()
        for _ in range(most):   # to the top
            moved = await self.scroll(screen, down=False)
            if moved is None:
                break
            screen = moved
        yield screen
        for _ in range(most):
            moved = await self.scroll(screen, down=True)
            if moved is None:
                break
            screen = moved
            yield screen
        for _ in range(most):
            moved = await self.scroll(screen, down=False)
            if moved is None:
                break
            screen = moved

    # -- Signing in, and what people do ---------------------------------------

    async def sign_in(self):
        entry, m, s = self.world.target.entry, self.s.memory, self.s
        from .web import Values
        if entry['sign_up']['android'] and not m.things.get('registered'):
            s.goal = 'signing up'
            await self.persist(entry['sign_up']['android'], None)
            m.things['registered'] = True
            self.world.registered += 1
        if not entry['sign_in']['android']:
            return
        s.goal = 'signing in'
        steps = entry['sign_in']['android']
        if entry['sign_in']['wrong'] and m.failed_sign_ins < 2 and s.slip('wrong_password', 'repeated_wrong_password', 'typo'):
            m.failed_sign_ins += 1
            values = Values(s)
            values['password'] = s.mistakes.typo(m.password) + 'x'
            typed = max((n for n, x in enumerate(steps) if '{password}' in x.text), default=0)
            submit = next((n for n, x in enumerate(steps) if n > typed and x.kind in ('click', 'press')), typed)
            self.slip = 'wrong_password'
            await self.perform([*steps[:submit + 1], *entry['sign_in']['wrong']], values, None, wander=False)
            self.slip = None
        await self.persist(steps, None)
        m.failed_sign_ins = 0

    def todo(self) -> dict:
        out = {self.explore: 2.0 + 2 * self.s.person.curiosity}
        if any(self.world.target.allowed(self.s.person, g) for g in self.world.target.goals.values()):
            out[self.a_goal] = 8.0
        return out

    async def a_goal(self):
        s = self.s
        await self.maybe_leave_for_a_while()
        g = choose(s, self.world.target)
        s.goal = 'in the app: ' + g.name
        try:
            s.made(g, await self.persist(self.world.target.android_steps(g), g.mistakes))
            s.memory.known[g.name] = s.memory.known.get(g.name, 0) + 1
            s.done.append(g.name)
        except Blocked:
            s.memory.disliked[g.name] = s.memory.disliked.get(g.name, 0) + 1
            raise
        await s.think()

    async def maybe_leave_for_a_while(self):
        """The phone rings, or another app is more interesting: the app goes
        to the background and must be as they left it when they come back."""
        if not self.s.slip('walk_away'):
            return
        before = await self.screen()
        await self.call(self.d.key, 'home')
        self.log('switches to another app', slip='walk_away')
        await self.s.pause(self.s.rng.uniform(30, 300))
        await self.open_app(cold=False, what='coming back to the app')
        after = await self.screen()
        lost = [x for x in (own_text(e) for e in before.mine if is_field(e)) if x and not after.count(x)]
        if lost:
            await self.problem('user interface', 'What was typed is gone after switching to another app and back', expected=lost[0], actual=after.texts()[:300], screen=after)

    async def persist(self, steps, mistakes):
        """Does the steps, from the start again when they lost their way."""
        from .web import Values
        for go in range(3):
            values = Values(self.s)
            if await self.perform(steps, values, mistakes, wander=go < 2):
                break
        return values

    async def perform(self, steps, values, mistakes, wander: bool = True) -> bool:
        """Does the steps like a person. False when they lost their way and
        have to start again."""
        s = self.s
        last, wrong, doubled, tapped = 'the start', None, False, False
        typed: list[tuple[str, str]] = []
        for n, step in enumerate(steps):
            # Before the first tap, turning the phone or pressing Back only
            # costs time; afterwards starting again would do things twice.
            lost = wander and n and not tapped and wrong is None and s.slip('refresh', 'accidental_cancel')
            if lost == 'refresh':
                if not await self.turn_the_phone(typed):
                    return False
            elif lost:
                await self.call(self.d.key, 'back')
                self.log('presses Back by accident', slip=lost)
                await self.settle()
                await self.look_over('pressing Back')
                if (await self.call(self.d.front))[0] != self.package:
                    await self.open_app(cold=False, what='opening the app again')
                return False
            await s.think(0.4)
            kind, a = step.kind, [x and values.fill(x) for x in step.parts]
            t = time.perf_counter()
            if kind == 'open':
                if self.link:
                    from urllib.parse import quote as q
                    ms = await self.call(self.d.open_link, self.link.replace('{path}', values.fill(step.parts[0], lambda x: q(x, safe=''))))
                else:
                    ms = await self.call(self.d.start, self.extras, cold=True)
                await self.settled(ms, f'opens {a[0]}')
                last = step.text
                continue
            if kind == 'reload':
                # The app is closed and opened again: what was saved is there.
                ms = await self.call(self.d.start, self.extras, cold=True)
                await self.settled(ms, 'closes the app and opens it again')
                last = step.text
                continue
            if kind == 'go back':
                await self.call(self.d.key, 'back')
            elif kind == 'wait':
                await asyncio.sleep(int(a[0]))
            elif kind == 'press':
                await self.call(self.d.key, a[0])
                tapped = True
            elif kind == 'type':
                f = await self.field(a[1])
                named = [m for m in mistakes or [] if m.get('field') == step.parts[1]]
                slip = wander and wrong is None and s.slip(*(() if mistakes is None else ('missing_field', 'wrong_value', 'bad_characters', 'too_long')), 'typo')
                if slip and slip != 'typo' and named:
                    m = s.rng.choice(named)
                    self.slip, wrong = slip, (slip, step.parts[1], a[0], m)
                    await self.type_into(f, values.fill(m['text']))
                elif slip == 'too_long' and '{' in step.text:
                    self.slip, wrong = slip, (slip, step.parts[1], a[0], None)
                    await self.type_into(f, s.mistakes.long_text(5000))
                else:
                    if slip == 'typo':
                        await self.type_into(f, s.mistakes.typo(a[0]))
                        self.log('mistypes and corrects it', slip='typo')
                    await self.type_into(f, a[0])
                    typed.append((step.parts[1], a[0]))
            elif kind == 'choose':
                f = await self.field(a[1], lambda e: e.get('clickable') == 'true' or 'Spinner' in e.get('class', ''))
                await self.call(self.d.tap, *middle(f))
                await self.settle(3)
                option, screen = await self.find(lambda sc: sc.control(a[0]))
                if option is None:
                    await self.missing(f'No "{a[0]}" to choose in "{a[1]}"', screen)
                await self.call(self.d.tap, *middle(option))
            elif kind in ('check', 'uncheck'):
                f = await self.field(a[0], lambda e: e.get('checkable') == 'true')
                if (f.get('checked') == 'true') != (kind == 'check'):
                    await self.call(self.d.tap, *middle(f))
            elif kind == 'click':
                doubled = await self.press(step, a, wander and s.slip('double_submit'))
                tapped = True
                if wrong:
                    slip, field_name, right, m = wrong
                    await self.settle()
                    if m is None:
                        self.log('types far too much', slip=slip)
                        await self.look_over('typing far too much')
                        self.slip = None
                        return False
                    screen = await self.look_over(f'a mistake in {field_name}')
                    told, screen = await self.find(lambda sc: sc.count(values.fill(m['see'])) or None, 6)
                    self.log(f'makes a mistake in "{step.text}"', slip=slip, ok=bool(told))
                    if not told:
                        await self.problem('validation', f'A mistake is not explained: "{m["text"]}" in {m["field"]}'.replace('"', ''), expected=m['see'], actual=screen.texts()[:400], screen=screen)
                        raise Blocked('the mistake was not explained')
                    self.slip, wrong = None, None
                    await s.think()
                    await self.type_into(await self.field(field_name), right)
                    await self.press(step, a, False)
            elif kind == 'upload':
                raise TargetError('upload is not possible on Android')
            else:
                await self.seen(step, a[0], last, doubled)
                self.log(step.text, ms=(time.perf_counter() - t) * 1000)
                continue
            ms = (time.perf_counter() - t) * 1000 + await self.settle()
            self.log(step.text, ms=ms, slip='double_submit' if doubled and kind == 'click' else None)
            if ms > self.s.cfg['slow_ms']['page'] and kind in ('click', 'press'):
                await self.problem('performance', f'The app takes long after: {step.text}', expected=f'under {self.s.cfg["slow_ms"]["page"]} ms', actual=f'{ms:.0f} ms')
            await self.look_over(step.text)
            last = step.text
        return True

    async def turn_the_phone(self, typed: list) -> bool:
        """Turns the phone and back. What was typed must still be there;
        False when it is not and they have to start again."""
        await self.call(self.d.turn, True)
        await self.settle()
        self.log('turns the phone sideways', slip='refresh')
        await self.look_over('turning the phone')
        await self.call(self.d.turn, False)
        screen = await self.screen()
        await self.settle()
        screen = await self.look_over('turning the phone back')
        gone = [(f, x) for f, x in typed if not screen.count(x)]
        if gone:
            await self.problem('user interface', f'What was typed into {gone[0][0]} is lost when the phone is turned', expected=gone[0][1], actual=screen.texts()[:300], screen=screen)
            return False
        return True

    async def field(self, wanted: str, kind=is_field):
        f, screen = await self.find(lambda sc: sc.field(wanted, kind))
        return f if f is not None else await self.missing(f'No field called "{wanted}"', screen)

    async def type_into(self, f, text: str):
        await self.call(self.d.tap, *middle(f))
        await self.s.typing(text)
        await self.call(self.d.type, text)

    async def press(self, step, a, double) -> bool:
        c, screen = await self.find(lambda sc: sc.control(a[0], a[1]))
        if c is None:
            await self.missing(f'Nothing called "{a[0]}" to tap' + (f' next to "{a[1]}"' if a[1] else ''), screen)
        if c.get('enabled') == 'false':
            await self.problem('broken function', f'"{step.parts[0]}" cannot be tapped: it is switched off', expected='it can be tapped', actual=c.get('bounds'), screen=screen)
            raise Blocked(f'{a[0]} is switched off')
        doubled = bool(double) and a[1] is None and c.get('checkable') != 'true'
        await self.call(self.d.double_tap if doubled else self.d.tap, *middle(c))
        return doubled

    async def bring_up(self, screen: Screen, text: str) -> Screen:
        """Drags what was found to near the top of the list, so what comes
        right after it, such as the same note added twice, is in view too."""
        part, want = screen.list(), flat(text).lower()
        found = next((e for e in screen.mine if e is not part and want in flat(f'{own_text(e)} {e.get("content-desc") or ""}').lower()), None)
        if part is None or found is None:
            return screen
        x1, y1, x2, y2 = bounds(part)
        at, to = bounds(found)[1], y1 + (y2 - y1) // 6
        if at - to < (y2 - y1) // 4:
            return screen
        await self.call(self.d.swipe, (x1 + x2) // 2, at, to, 0.9)   # slowly, so the list does not run on
        await asyncio.sleep(0.4)
        return await self.screen()

    async def seen(self, step, text: str, last: str, doubled: bool):
        want = step.kind != 'do not see'
        if want:
            found, screen = await self.find(lambda sc: True if sc.count(text) else None, 8)
        else:
            # Nowhere in the list, also not further down.
            end, found = time.perf_counter() + 8, False
            while not found:
                screens = [sc async for sc in self.scroll_through()]
                screen = screens[0]
                found = not any(sc.count(text) for sc in screens)
                if found or time.perf_counter() > end:
                    break
                await asyncio.sleep(0.4)
        note = ' (after a double tap)' if doubled else ''
        plain = (step.parts[0], last.replace('"', ''))
        if not found:
            await self.problem('broken function', f'{plain[0]} is {"not" if want else "still"} shown after: {plain[1]}{note}', expected=step.text, actual=f'looked for: {text}; the screen: {screen.texts()[:400]}', screen=screen)
            raise Blocked(f'{step.text} did not come true')
        if step.kind == 'see once':
            screen = await self.bring_up(screen, text)
        if step.kind == 'see once' and (n := screen.count(text)) > 1:
            await self.problem('wrong logic', f'{plain[0]} is there more than once after: {plain[1]}{note}', expected='once', actual=f'{n} times', severity='high', screen=screen)

    async def explore(self):
        """Tries what can be tapped and has not been tried yet. This person
        means no harm: what sounds like deleting, paying or sending is left
        alone, and fields get odd text."""
        s = self.s
        if s.slip('refresh'):
            await self.turn_the_phone([])
        for _ in range(s.rng.randrange(4, 10)):
            if (await self.call(self.d.front))[0] != self.package:
                await self.open_app(cold=False, what='opening the app again')
            screen = await self.screen()
            here = [c for c in screen.controls() if not self.not_for_exploring.search(f'{name(c)} {screen.subtree_text(c)} {c.get("resource-id", "")}')]
            if not here:
                break
            tried = self.rec.controls.setdefault(self.where, {})
            key = lambda c: f'{short(c)}: {name(c) or screen.subtree_text(c)[:40] or c.get("resource-id") or "without a name"}'  # noqa: E731
            for c in here:
                self.rec.controls_seen.setdefault(self.where, set()).add(key(c))
            fresh = [c for c in here if key(c) not in tried]
            c = s.rng.choice(fresh if fresh and s.rng.random() < 0.85 else here)
            tried[key(c)] = tried.get(key(c), 0) + 1
            before, where = screen.signature(), self.where
            self.slip = 'wrong_value'
            t = time.perf_counter()
            if is_field(c):
                await self.type_into(c, s.mistakes.odd_text())
            else:
                await self.call(self.d.tap, *middle(c))
            ms = (time.perf_counter() - t) * 1000 + await self.settle(4)
            self.log(f'tries {key(c).split(": ", 1)[1]!r}', ms=ms)
            if ms > s.cfg['slow_ms']['page']:
                await self.problem('performance', f'The app takes long after tapping {key(c)}', expected=f'under {s.cfg["slow_ms"]["page"]} ms', actual=f'{ms:.0f} ms')
            after = await self.look_over(f'trying {key(c)}')
            if not is_field(c) and c.get('checkable') != 'true' and after.signature() == before and self.where == where:
                self.rec.controls.setdefault('without effect', {}).setdefault(f'{where}: {key(c)}', 0)
                self.rec.controls['without effect'][f'{where}: {key(c)}'] += 1
            if self.where != where and s.rng.random() < 0.5:
                await self.call(self.d.key, 'back')
                await self.settle(3)
            await s.think(0.6)
        self.slip = None


async def use(world, device: Device, person, number: int):
    """One person's sitting with the app on a phone."""
    rec = world.rec
    s = world.sitting(person, number)
    outcome, why, started, reached = 'completed', '', time.time(), 0
    rec.session_started()
    screen = AndroidScreen(s, device)
    try:
        async with s:
            await s.before_browser()
            await screen.begin()
            await screen.sign_in()
            while time.time() - started < world.cfg['android_session_seconds']:
                todo = screen.todo()
                fn = s.rng.choices(list(todo), list(todo.values()))[0]
                name_ = fn.__name__.replace('_', ' ')
                s.goal = 'in the app: ' + name_
                try:
                    await fn()
                    rec.goal(s.goal, 'done')
                    reached += 1
                except (Blocked, GaveUp) as e:
                    why = str(e)
                    rec.goal(s.goal, 'blocked' if isinstance(e, Blocked) else 'abandoned')
                    if s.mood.fed_up:
                        outcome = 'failed' if isinstance(e, Blocked) else 'abandoned'
                        break
                    if (await screen.call(device.front))[0] != screen.package:
                        await screen.open_app(cold=False, what='opening the app again')
            await s.look_over_everything()
    except (GaveUp, Blocked) as e:
        outcome, why = ('abandoned' if isinstance(e, GaveUp) else 'failed'), str(e)
    except Exception as e:  # noqa: BLE001
        outcome, why = 'simulation error', f'{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ""}'
        world.errors.append({'sitting': s.id, 'goal': s.goal, 'error': str(e)[:800], 'trace': ''.join(traceback.format_tb(e.__traceback__)[-4:]), 'last': list(s.steps)[-2:]})
    finally:
        rec.session_ended({'id': s.id, 'person': person.id, 'role': person.role, 'experience': person.experience, 'how': f'android, {person.device}', 'outcome': outcome, 'why': why[:200], 'goals reached': reached,
                           'problems': s.trouble, 'slips': dict(s.mistakes.made), 'their minutes': round(s.sim_seconds / 60, 1), 'seconds': round(time.time() - started, 1), 'frustration': round(s.mood.frustration, 2)})


async def run(world, people):
    """Everyone with an Android phone, one at a time on each device."""
    queue: asyncio.Queue = asyncio.Queue()
    for p in people:
        queue.put_nowait(p)

    async def seat(device):
        while not queue.empty() and world.alive():
            await use(world, device, queue.get_nowait(), 1)
    await asyncio.gather(*(seat(d) for d in world.devices))
