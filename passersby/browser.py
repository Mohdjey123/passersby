"""People who use the real app in a real browser (through Playwright). A few
browsers take turns, and every page they meet is looked over."""
from __future__ import annotations

import asyncio
import collections
import os
import re
import time
import traceback

from .hands import Blocked, GaveUp, Sitting

SIZES = {'phone': (390, 844), 'tablet': (820, 1180), 'laptop': (1366, 768), 'desktop': (1920, 1080)}
BAD_TEXT = re.compile(r'\b(undefined|NaN|\[object Object\]|Infinity)\b|null null')
DOUBLE = 45   # milliseconds a finger stays down: two clicks come about a tenth of a second apart
STOPPED = 'Passersby does not do this'   # in the answer to a request that was stopped
# Whether the page is still loading, as far as anyone can see.
BUSY = "() => document.readyState !== 'complete' || [...document.querySelectorAll('[aria-busy=true], [role=progressbar], .animate-spin, .spinner, .loading')].some(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden' })"

# What can be seen and used, with the name a screen reader would say.
CONTROLS = """() => {
  const top = [...document.querySelectorAll('[role=dialog]')].pop() || document.body;
  const name = e => (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.innerText || e.getAttribute('title') || e.getAttribute('placeholder') || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
  return [...top.querySelectorAll('button, a[href], select, input, textarea, summary, [role=tab], [role=switch], [role=button]')].filter(e => {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 3 && r.height > 3 && s.visibility !== 'hidden' && s.display !== 'none' && !e.disabled && !(e.href && !String(e.href).startsWith(location.origin)) && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth;
  }).map((e, i) => { e.setAttribute('data-sim', String(i)); return {
    i, tag: e.tagName.toLowerCase(), type: e.type || '', name: name(e), selected: e.getAttribute('aria-selected') === 'true' || e.getAttribute('aria-current') !== null || e.getAttribute('aria-pressed') === 'true',
    dialog: top !== document.body }; });
}"""

# Things that keep people who use a screen reader or keyboard out.
ACCESSIBILITY = """() => {
  const out = [], seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
  const where = e => e.outerHTML.replace(/ data-sim="[0-9]+"/, '').slice(0, 200), kind = e => e.tagName.toLowerCase() + (e.tagName === 'INPUT' ? ` (${e.type})` : '');
  for (const e of document.querySelectorAll('button, a[href], [role=button], [role=tab]')) if (seen(e) && !(e.innerText.trim() || e.getAttribute('aria-label') || e.getAttribute('title') || e.querySelector('img[alt]:not([alt=""])'))) out.push([`A button without a name: ${(e.querySelector('svg')?.getAttribute('class') || '').match(/lucide-[a-z0-9-]+/)?.[0] || kind(e)}`, where(e)]);
  for (const e of document.querySelectorAll('input:not([type=hidden]):not([hidden]), select, textarea')) if (seen(e) && !((e.labels && e.labels.length) || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby') || e.getAttribute('title') || e.getAttribute('placeholder'))) out.push([`A field without a name: ${kind(e)}`, where(e)]);
  for (const e of document.querySelectorAll('img:not([alt])')) if (seen(e)) out.push(['A picture without a description', where(e)]);
  const ids = {}; for (const e of document.querySelectorAll('[id]')) { if (ids[e.id]) out.push(['Two things with the same id', e.id]); ids[e.id] = 1; }
  for (const e of document.querySelectorAll('[role=dialog]')) if (!(e.getAttribute('aria-label') || e.getAttribute('aria-labelledby'))) out.push(['A dialog without a name', where(e)]);
  if (!document.documentElement.lang) out.push(['The page does not say its language', '']);
  if (!document.title) out.push(['The page has no title', '']);
  return out.slice(0, 12);
}"""


class Relay:
    """Passes a browser's connections on from the person's own address, and
    can drop them, as a bad network would."""

    def __init__(self, port: int, address: str):
        self.to, self.address = port, address
        self.down = False
        self.open: set = set()

    async def start(self) -> int:
        self.server = await asyncio.start_server(self.handle, '127.0.0.1', 0)
        return self.server.sockets[0].getsockname()[1]

    async def handle(self, r, w):
        if self.down:
            w.close()
            return
        try:
            r2, w2 = await asyncio.open_connection('127.0.0.1', self.to, local_addr=(self.address, 0))
        except OSError:
            w.close()
            return
        pair = (w, w2)
        self.open.add(pair)

        async def pump(a, b):
            try:
                while data := await a.read(65536):
                    b.write(data)
                    await b.drain()
            except (OSError, asyncio.CancelledError):
                pass
            finally:
                b.close()
        try:
            await asyncio.gather(pump(r, w2), pump(r2, w))
        finally:
            self.open.discard(pair)

    async def drop(self, seconds: float):
        self.down = True
        for pair in list(self.open):
            for w in pair:
                w.transport.abort()
        await asyncio.sleep(seconds)
        self.down = False

    async def stop(self):
        self.server.close()
        for pair in list(self.open):
            for w in pair:
                w.transport.abort()


async def until(what, seconds: float, every: float = 0.4):
    """Waits for an async check to say something true."""
    end = time.perf_counter() + seconds
    while True:
        got = await what()
        if got or time.perf_counter() > end:
            return got
        await asyncio.sleep(every)


class Screen:
    """The app in a browser, with one person in front of it."""

    # What each app does in its own way.
    pages: dict = {}                       # page -> what its menu entry says
    busy = BUSY
    blank = "() => !document.body || !(document.body.innerText.trim() || document.body.querySelector('img, canvas, svg, video, input, button'))"
    # Left alone: signs the person out, or leaves the page for the whole computer.
    not_for_exploring = re.compile(r'sign ?(out|off)|log ?(out|off)|full ?screen|print', re.I)

    def __init__(self, s: Sitting, page, base: str, relay: Relay):
        self.s, self.page, self.base, self.relay = s, page, base, relay
        self.rec = s.rec
        self.where = 'start'
        self.errors: list[str] = []
        self.failed: list[tuple] = []
        self.requests = 0
        # What the page asked for lately, for the evidence of a problem.
        self.sent: collections.deque = collections.deque(maxlen=25)
        self.changing: set = set()   # changes the app waits for
        self.slip: str | None = None
        self.offline = False
        self.exploring = False
        self.wandering = False
        page.on('pageerror', lambda e: self.errors.append(f'page error: {e}'))
        page.on('console', lambda m: m.type == 'error' and 'Failed to load resource' not in m.text and 'WebSocket' not in m.text and self.errors.append(f'console: {m.text[:300]}'))
        page.on('response', self.answered)
        page.on('request', self.asked)
        page.on('requestfinished', lambda r: self.changing.discard(r))
        page.on('requestfailed', self.not_answered)
        page.on('dialog', lambda d: asyncio.ensure_future(d.dismiss()))
        page.on('popup', lambda p: asyncio.ensure_future(p.close()))
        page.on('crash', lambda _: self.errors.append('the page crashed'))

    def todo(self) -> dict:
        """What this person may do now, and how likely each is."""
        return {self.tour: 2.0, self.explore: 2.0 + 2 * self.s.person.curiosity}

    async def sign_in(self):
        raise NotImplementedError

    async def go(self, page: str) -> bool:
        """Opens a page; False when this person has no way there."""
        raise NotImplementedError

    async def back_to(self, page: str):
        """Opens a page by its address, after ending up somewhere else."""
        raise NotImplementedError

    def where_now(self) -> str:
        from urllib.parse import urlsplit
        return urlsplit(self.page.url).path or '/'

    def address(self) -> str:
        """Where the person is, without the part that changes each run."""
        from urllib.parse import urlsplit
        at = urlsplit(self.page.url)
        return at.path + (f'?{at.query}' if at.query else '') + (f'#{at.fragment}' if at.fragment else '')

    async def judge_failed(self, status: int, method: str, path: str, slip, text: str, after: str):
        """A request of the page was answered with an error."""
        if status >= 500:
            await self.problem('api error', f'{self.s.world.inventory.match(method, path)} answered {status} to the app', actual=text, response=text)

    # -- Listening ----------------------------------------------------------

    def asked(self, r):
        self.requests += 1
        path = self.s.world.api_path(r.url)
        if path is not None:
            self.sent.append([round(time.time(), 2), r.method, path[:160], 'sent'])
            if r.method != 'GET':
                self.changing.add(r)

    def not_answered(self, r):
        self.changing.discard(r)
        path = self.s.world.api_path(r.url)
        if path is not None:
            self.sent.append([round(time.time(), 2), r.method, path[:160], f'no answer: {r.failure}'])

    def answered(self, r):
        path = self.s.world.api_path(r.url)
        if path is None:
            return
        self.rec.routes[self.s.world.inventory.match(r.request.method, path)] += 1
        self.rec.statuses[r.status] += 1
        self.rec.requests += 1
        self.sent.append([round(time.time(), 2), r.request.method, path[:160], r.status])
        if r.status >= 400:
            self.failed.append((r.status, r.request.method, path, self.slip, asyncio.ensure_future(self.body(r))))

    @staticmethod
    async def body(r) -> str:
        try:
            return (await r.text())[:400]
        except Exception:  # noqa: BLE001
            return ''

    # -- Doing --------------------------------------------------------------

    def log(self, action: str, *, slip=None, ok=True, ms=0.0, **more):
        step = {'goal': self.s.goal, 'feature': f'app: {self.where}', 'action': action, 'slip': slip, 'ok': ok, 'ms': round(ms, 1), 'device': self.s.person.device, **more}
        self.s.steps.append(step)
        self.rec.event(person=self.s.person.id, role=self.s.person.role, experience=self.s.person.experience, sitting=self.s.id, their_time=round(self.s.sim_seconds, 1), **step)

    async def problem(self, kind: str, title: str, *, expected='', actual='', severity=None, response=None):
        try:
            shot = await self.page.screenshot(timeout=5000)
        except Exception:  # noqa: BLE001
            shot = None
        self.s.trouble += 1
        self.s.issues.add(kind, f'app: {self.where}', title, expected=expected, actual=actual, person=self.s.person, session=self.s.id, steps=list(self.s.steps), severity=severity, response=response,
                          logs=self.s.world.recent_log(), screenshot=shot, extra={'browser errors': self.errors[-5:], 'failed requests': [f[:3] for f in self.failed[-5:]], 'page requests': [x for x in self.sent if x[1] != 'GET'][-8:], 'address': self.address(), 'window': self.page.viewport_size})

    async def settle(self, seconds: float = 8.0) -> float:
        """Waits until the page has stopped loading, as a person does."""
        t = time.perf_counter()
        await self.page.wait_for_timeout(120)
        while time.perf_counter() - t < seconds:
            try:
                if not await self.page.evaluate(self.busy):
                    break
            except Exception as e:  # noqa: BLE001
                if 'navigat' not in str(e) and 'context was destroyed' not in str(e):
                    raise
            await self.page.wait_for_timeout(100)
        return (time.perf_counter() - t) * 1000

    async def look_over(self, after: str):
        """Whether the page is all right after a step."""
        failed, self.failed = self.failed, []
        errors, self.errors = self.errors, []
        texts = [await f[4] for f in failed]
        if self.offline or any(STOPPED in x for x in texts):
            return  # what follows from that is not the app's doing
        for e in errors:
            await self.problem('crash' if 'crashed' in e else 'user interface', f'Error in the browser: {e[:160]}', expected='none', actual=f'after: {after}', severity='high' if 'page error' in e else None)
        for (status, method, path, slip, _), text in zip(failed, texts):
            await self.judge_failed(status, method, path, slip, text, after)
        blank = await self.page.evaluate(self.blank)
        state = await self.page.evaluate("() => ({ text: document.body?.innerText || '', wide: document.documentElement.scrollWidth })")
        # Phones zoom out on a page that is too wide, so its own idea of the
        # window does not count.
        state['wide'] -= self.page.viewport_size['width']
        if blank:
            await self.problem('crash', f'The page is blank after: {after}', severity='high')
        if BAD_TEXT.search(state['text']):
            m = BAD_TEXT.search(state['text'])
            await self.problem('user interface', f'The page shows "{m.group(0)}"', actual=state['text'][max(0, m.start() - 60):m.end() + 40])
        if state['wide'] > 1:
            await self.problem('user interface', f'The page scrolls sideways on a {self.s.person.device}', expected='fits', actual=f'{state["wide"]} px too wide')

    async def check_accessibility(self):
        for title, where in await self.page.evaluate(ACCESSIBILITY):
            await self.problem('accessibility', title, expected='usable with a screen reader', actual=where)

    async def type_into(self, field, text: str):
        await self.s.typing(text)
        await field.fill(text, timeout=8000)

    async def press(self, locator, action: str, *, slip=None, double=False):
        """Clicks, sometimes twice."""
        self.slip = slip
        if double:
            await locator.dblclick(timeout=8000, delay=DOUBLE)
        else:
            await locator.click(timeout=8000)
        self.log(action, slip='double_submit' if double else slip)
        await self.settle()

    async def happens(self, what):
        """Waits for the result of a change. A service that is still busy with
        it is slow, not broken."""
        t = time.perf_counter()
        got = await until(what, 8)
        if got or not self.changing:
            return got
        while self.changing and time.perf_counter() - t < 120:
            await self.page.wait_for_timeout(250)
        got = await until(what, 8)
        if got:
            await self.problem('performance', 'A change made in the app takes longer than people wait', expected='under 8 s', actual=f'{time.perf_counter() - t:.0f} s')
        return got

    async def sees(self, text: str, seconds: float = 6) -> bool:
        try:
            await self.page.get_by_text(text, exact=True).first.wait_for(timeout=seconds * 1000)
            return True
        except Exception:  # noqa: BLE001
            return False

    async def tour(self):
        s = self.s
        seen = s.memory.things.setdefault('app pages', set())
        for _ in range(s.rng.randrange(3, 7)):
            pages = list(self.pages)
            new = [x for x in pages if x not in seen]
            page = s.rng.choice(new or pages)
            seen.add(page)
            if await self.go(page):
                await self.check_accessibility()
                await s.think()
                await self.wander()

    async def wander(self):
        s, p = self.s, self.page
        k = s.slip('refresh', 'go_back', 'wrong_button')
        if k in ('refresh', 'go_back'):
            # A browser may send a form again now, which nobody meant to send.
            stopped, self.wandering = self.rec.stopped, True
            try:
                await (p.reload() if k == 'refresh' else p.go_back())
            finally:
                self.wandering = False
            self.log('reloads the page' if k == 'refresh' else 'goes back', slip=k)
            if self.rec.stopped > stopped:
                await self.settle()
                await self.back_to(next(iter(self.pages)))
            if not p.url.startswith(self.base):  # there was nothing before
                await self.back_to(next(iter(self.pages)))
        elif k == 'wrong_button':
            # Whatever is there by chance: nothing may be changed by it.
            x, y, was = s.rng.randrange(20, 350), s.rng.randrange(80, 500), self.exploring
            name = await p.evaluate('([x, y]) => { const e = document.elementFromPoint(x, y)?.closest("a, button, input, label, [role=button]"); return e ? e.innerText || e.value || e.getAttribute("aria-label") || "" : "" }', [x, y])
            if self.not_for_exploring.search(name):
                return
            self.exploring = True
            try:
                await p.mouse.dblclick(x, y)
                self.log('double-clicks somewhere', slip=k)
                await p.keyboard.press('Escape')
                await self.settle()
            finally:
                self.exploring = was
        else:
            return
        await self.settle()
        self.where = self.where_now()
        await self.look_over({'refresh': 'reloading', 'go_back': 'going back', 'wrong_button': 'a double click somewhere'}[k])

    async def explore(self):
        """Tries buttons, tabs and fields they have not used yet. This person
        means no harm, so what asks for something is cancelled or filled in
        badly, not completed."""
        s, p = self.s, self.page
        page = s.rng.choice(list(self.pages))
        if not await self.go(page):
            return
        tried = self.rec.controls.setdefault(page, {})
        for _ in range(s.rng.randrange(4, 10)):
            if not p.url.startswith(self.base):
                await self.back_to(page)
            found = [c for c in await p.evaluate(CONTROLS) if c['name'] and not self.not_for_exploring.search(c['name']) and c['type'] != 'file']
            here = [c for c in found if c['name'] not in self.pages.values()]
            for c in here:
                self.rec.controls_seen.setdefault(page, set()).add(f'{c["tag"]}: {c["name"]}')
            fresh = [c for c in here if f'{c["tag"]}: {c["name"]}' not in tried]
            if not here:
                break
            c = s.rng.choice(fresh if fresh and s.rng.random() < 0.85 else here)
            key = f'{c["tag"]}: {c["name"]}'
            tried[key] = tried.get(key, 0) + 1
            el = p.locator(f'[data-sim="{c["i"]}"]').first
            before = (self.requests, p.url, await p.evaluate("() => document.body.innerHTML.replace(/ data-sim=\"\\d+\"/g, '').length + document.body.innerText"))
            self.slip = 'wrong_value'
            t = time.perf_counter()
            try:
                if c['tag'] == 'select':
                    n = await el.evaluate('e => e.options.length')
                    await el.select_option(index=s.rng.randrange(n), timeout=4000)
                elif c['tag'] in ('input', 'textarea') and c['type'] not in ('checkbox', 'radio', 'range', 'color', 'submit', 'button'):
                    text = '42' if c['type'] == 'number' else s.mistakes.odd_text() if c['type'] in ('text', 'search', 'textarea', '') else 'a@b'
                    await el.fill(text, timeout=4000)
                else:
                    await el.click(timeout=4000)
            except Exception as e:  # noqa: BLE001
                # Covered by something, or gone before the click: try another.
                self.log(f'cannot click {c["name"]!r}', ok=True, note=str(e).splitlines()[0][:120])
                await p.keyboard.press('Escape')
                continue
            self.log(f'tries {c["name"]!r}', ms=(time.perf_counter() - t) * 1000)
            await self.settle(4)
            await self.look_over(f'using {c["name"]!r}')
            after = (self.requests, p.url, await p.evaluate("() => document.body.innerHTML.replace(/ data-sim=\"\\d+\"/g, '').length + document.body.innerText"))
            if c['tag'] == 'button' and not c['selected'] and before == after:
                self.rec.controls.setdefault('without effect', {}).setdefault(f'{page}: {c["name"]}', 0)
                self.rec.controls['without effect'][f'{page}: {c["name"]}'] += 1
            if c['dialog'] and s.rng.random() < 0.5:
                await p.keyboard.press('Escape')
            await s.think(0.6)
        await p.keyboard.press('Escape')
        await p.keyboard.press('Escape')
        self.slip = None


async def guard(world, box: dict, route):
    """Nothing leaves this computer (or the test server somebody allowed), and
    nothing forbidden is sent."""
    r, screen = route.request, box.get('screen')
    path = world.api_path(r.url)
    if not world.own_request(r.url) or path is None and r.method not in ('GET', 'HEAD', 'OPTIONS'):
        world.rec.outside[r.url.split('?')[0][:120]] += 1
        await route.abort()
        return
    if path is not None and r.method not in ('GET', 'HEAD'):
        try:
            body = r.post_data if len(r.post_data_buffer or b'') < 100_000 else None
        except Exception:  # noqa: BLE001
            body = None
        if world.why_not(r.method, path.split('?')[0], body) or screen is not None and (screen.exploring and not world.while_exploring(path.split('?')[0]) or screen.wandering and r.is_navigation_request()):
            world.rec.stopped += 1
            await route.fulfill(status=403, content_type='application/json', body=f'{{"error":{{"code":"simulation","message":"{STOPPED}"}}}}')
            return
    await route.continue_()


async def use(world, browser, person, number: int):
    """One person's sitting at the app in a browser."""
    rec = world.rec
    s = world.sitting(person, number)
    outcome, why, started, reached = 'completed', '', time.time(), 0
    rec.session_started()
    relay, base, port = None, world.base, world.relay_port()
    if port:
        relay = Relay(port, person.address)
        base = f'http://127.0.0.1:{await relay.start()}'
    w, h = SIZES[person.device]
    touch = person.device in ('phone', 'tablet')
    ctx = await browser.new_context(viewport={'width': w, 'height': h}, color_scheme=person.theme, is_mobile=touch, has_touch=touch, service_workers='block')
    try:
        box: dict = {}
        await ctx.route('**/*', lambda r: guard(world, box, r))
        async with s:
            await s.before_browser()
            page = await ctx.new_page()
            box['screen'] = screen = world.screen(s, page, base, relay)
            await screen.sign_in()
            while time.time() - started < world.cfg['browser_session_seconds']:
                todo = screen.todo()
                fn = s.rng.choices(list(todo), list(todo.values()))[0]
                name = getattr(fn, 'goal', None) or fn.__name__.replace('_', ' ')
                s.goal = 'in the app: ' + name
                screen.exploring = fn == screen.explore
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
                except Exception as e:  # noqa: BLE001
                    if 'Timeout' not in type(e).__name__:
                        raise
                    # Something a person would expect to be there was not.
                    why = str(e).splitlines()[0]
                    rec.goal(s.goal, 'blocked')
                    waited = next((x.strip() for x in str(e).splitlines() if 'waiting for' in x), why)
                    await screen.problem('broken function', f'Cannot go on with "{name}" on a {person.device}: {waited}', expected='the control can be used', actual=str(e)[:600], severity='medium')
                    await page.keyboard.press('Escape')
                    await page.keyboard.press('Escape')
            screen.exploring = False
            memory_mb = await page.evaluate('() => performance.memory ? performance.memory.usedJSHeapSize / 1e6 : 0')
            rec.browser_memory.append(round(memory_mb, 1))
            await s.look_over_everything()
    except (GaveUp, Blocked) as e:
        outcome, why = ('abandoned' if isinstance(e, GaveUp) else 'failed'), str(e)
    except Exception as e:  # noqa: BLE001
        outcome, why = 'simulation error', f'{type(e).__name__}: {str(e).splitlines()[0] if str(e) else ""}'
        world.errors.append({'sitting': s.id, 'goal': s.goal, 'error': str(e)[:800], 'trace': ''.join(traceback.format_tb(e.__traceback__)[-4:]), 'last': list(s.steps)[-2:]})
    finally:
        try:
            await ctx.close()
        except Exception:  # noqa: BLE001
            pass
        if relay:
            await relay.stop()
        rec.session_ended({'id': s.id, 'person': person.id, 'role': person.role, 'experience': person.experience, 'how': f'browser, {person.device}', 'outcome': outcome, 'why': why[:200], 'goals reached': reached,
                           'problems': s.trouble, 'slips': dict(s.mistakes.made), 'their minutes': round(s.sim_seconds / 60, 1), 'seconds': round(time.time() - started, 1), 'frustration': round(s.mood.frustration, 2)})


async def run(world, people):
    from playwright.async_api import async_playwright
    queue: asyncio.Queue = asyncio.Queue()
    for p in people:
        queue.put_nowait(p)
    chosen = world.cfg['browser'] or ('msedge' if os.name == 'nt' else 'chromium')
    async with async_playwright() as pw:
        async def seat():
            # Windows on the screen, and a pause before each action, to watch them.
            browser = await pw.chromium.launch(channel=None if chosen == 'chromium' else chosen, headless=not world.cfg.get('show_browsers'), slow_mo=world.cfg.get('browser_slow_ms', 0))
            try:
                while not queue.empty() and world.alive():
                    await use(world, browser, queue.get_nowait(), 1)
            finally:
                await browser.close()
        await asyncio.gather(*(seat() for _ in range(world.cfg['browsers'])))
