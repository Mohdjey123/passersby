"""Starting, replaying and looking at simulations: see README.md."""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

from . import config, dashboard, engine, report, target as targets
from .config import RUNNING, WORK
from .people import make_people


def stamp(kind: str) -> str:
    return f'{kind}-{dt.datetime.now():%Y%m%d-%H%M%S}'


def say(text: str):
    print(f'{dt.datetime.now():%H:%M:%S} {text}', flush=True)


def go(coro):
    return asyncio.run(coro)


def run(args) -> int:
    target = targets.load(args.app)
    cfg = config.load(args.profile, args.config, {
        'people': args.people, 'seed': args.seed, 'concurrent': args.concurrent, 'browsers': args.browsers, 'browser_people': args.browser_people, 'android_people': args.android_people,
        'mistake_scale': args.mistakes, 'time_scale': args.time_scale, 'minimum_minutes': args.minutes, 'keep_world': args.keep or None, 'allow_hosts': args.allow_host or None,
        **watching(args)}, target)
    cfg['app'] = target.spec
    name = stamp(f'{target.key}-{args.profile}')
    out = config.OUT / name
    if args.dashboard is not None:
        dashboard.serve(args.dashboard, wait=False)
    say(f'run {name}: {cfg["people"]} people, at most {cfg["concurrent"]} at once over the API, {cfg["browsers"] if target.web else 0} browsers'
        + (f', {cfg["android_people"]} on Android' if target.android else '') + f', seed {cfg["seed"]}')
    data = go(engine.simulate(target, cfg, out, name, say=say))
    print(report.text(data, out))
    if args.replay:
        replay_run(out, 3, show=watching(args))
    serious = sum(data['problems']['by severity'].get(s, 0) for s in ('critical', 'high'))
    return 2 if data['sittings']['simulation error'] else 1 if serious else 0


def watching(args) -> dict:
    """Browser windows on the screen, slowed down enough to follow, unless
    another speed is given."""
    slow = args.slow_ms if args.slow_ms is not None else 300 if args.show_browsers else None
    return {'show_browsers': args.show_browsers or None, 'browser_slow_ms': slow}


def find(run_name: str | None) -> Path:
    out = config.OUT / run_name if run_name else dashboard.newest()
    if not out or not (out / 'config.json').exists():
        raise SystemExit('no such run in ' + str(config.OUT))
    return out


def sitting(text: str) -> tuple[int, int]:
    m = re.fullmatch(r'p(\d+)-s(\d+)', text)
    if not m:
        raise SystemExit(f'{text} is not a sitting, such as p00042-s1')
    return int(m[1]), int(m[2])


def replay_one(out: Path, which: str, show: dict | None = None) -> dict:
    """The same person, making the same choices, alone in a fresh copy of the app
    (when Passersby can start one).
    Everything they did before that sitting is done again first."""
    cfg = json.loads((out / 'config.json').read_text(encoding='utf-8'))
    number, n = sitting(which)
    target = targets.load(cfg['app'])
    people = make_people(cfg, cfg['seed'], target)
    cfg = {**cfg, 'profile': 'replay', 'concurrent': 1, 'time_scale': min(cfg['time_scale'], 0.005), **{k: v for k, v in (show or {}).items() if v is not None}}
    if people[number].browser or people[number].android:
        cfg.update(browsers=1 if people[number].browser else 0)
        people = [p if p.number == number else _not_browser(p) for p in people]
        only = {(number, 0)}
    else:
        cfg.update(browsers=0)
        only = {(number, i) for i in range(1, n + 1)}
    name = stamp(f'{target.key}-replay-{which}')
    return go(engine.simulate(target, cfg, config.OUT / name, name, only=only, people=people, say=lambda _: None, live=False))


def _not_browser(p):
    p.browser = p.android = False
    return p


def replay_run(out: Path, most: int, which: list[str] | None = None, show: dict | None = None) -> int:
    """Plays sittings with problems again, and says which problems come back."""
    issues = json.loads((out / 'issues.json').read_text(encoding='utf-8'))
    results, back = [], 0
    todo: dict[str, set] = {}
    for i in issues:
        for s in ([x for x in which if x in i['sessions']] if which else i['sessions'][:1]):
            todo.setdefault(s, set()).add(i['id'])
    for s in which or []:
        todo.setdefault(s, set())
    titles = {i['id']: f'{i["feature"]}: {i["title"]}' for i in issues}
    for s, wanted in list(todo.items())[:most]:
        say(f'playing {s} again, alone')
        data = replay_one(out, s, show)
        found = {i['id'] for i in data['issues']}
        for w in sorted(wanted):
            again = w in found
            back += again
            results.append({'sitting': s, 'issue': w, 'title': titles[w], 'came back': again})
            print(f'  {"comes back " if again else "not alone  "} {w} {titles[w][:130]}')
        if not wanted:
            print(f'  {len(found)} problems: ' + '; '.join(i['title'][:80] for i in data['issues']))
    (out / 'replays.json').write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding='utf-8')
    print('What does not come back alone needs other people at the same time, or other timing.')
    return 1 if back else 0


def replay(args) -> int:
    return replay_run(find(args.run), args.most, args.sitting, watching(args))


def show(args) -> int:
    dashboard.serve(args.port)
    return 0


def inventory(args) -> int:
    target = targets.load(args.app)
    inv, by = target.inventory(), target.load().by_feature()
    rows = inv.coverage({}, by)
    out = config.OUT
    out.mkdir(parents=True, exist_ok=True)
    print(f'{target.name}: {len(rows)} API addresses, {len(inv.pages)} pages, {sum(inv.controls().values())} controls in their source, {len(target.goals)} goals')
    if not rows:
        for g in target.goals.values():
            print(f'  {g.area:18} {g.name}')
        return 0
    report.table(out / f'{target.key}-inventory.csv', [{**r, 'left out': inv.left_out(r['path'], r['method'])} for r in rows])
    for f in sorted({r['feature'] for r in rows}):
        n = [r for r in rows if r['feature'] == f]
        skipped = sum(1 for r in n if inv.left_out(r['path'], r['method']))
        print(f'  {f:18} {len(n):3} addresses' + (f', {skipped} left out' if skipped else '') + f'   {", ".join(by.get(f, [])) or "reached through browsers or not at all"}')
    print(f'Written to {out / f"{target.key}-inventory.csv"}')
    return 0


def clean(_args) -> int:
    """What a broken-off run left in the work folder, and nothing else. What such
    a run recorded is kept, with the other results."""
    for d in RUNNING.iterdir() if RUNNING.exists() else []:
        if not (config.OUT / d.name).exists():
            config.OUT.mkdir(parents=True, exist_ok=True)
            shutil.move(d, config.OUT / d.name)
            print(f'kept the results of {d.name}')
    for d in WORK.iterdir() if WORK.exists() else []:
        shutil.rmtree(d, ignore_errors=True)
        print(('removed ' if not d.exists() else 'still in use: ') + str(d))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8', errors='replace')
    a = argparse.ArgumentParser(prog='passersby', description='Simulated people who use your app.')
    sub = a.add_subparsers(dest='what', required=True)
    app = 'your .toml file, a folder with a target.py, or the name of one in targets/'
    r = sub.add_parser('run', help='let people use an app')
    r.add_argument('app', help=app)
    r.add_argument('--profile', default='full', choices=list(config.PROFILES))
    r.add_argument('--config', type=Path, help='a JSON file with other settings')
    r.add_argument('--people', type=int)
    r.add_argument('--concurrent', type=int, help='most people at once over the API')
    r.add_argument('--seed', type=int)
    r.add_argument('--browsers', type=int)
    r.add_argument('--browser-people', type=int)
    r.add_argument('--android-people', type=int, help='people with an Android phone, when the app has [android]')
    r.add_argument('--mistakes', type=float, help='0 = nobody makes mistakes, 1 = normal, 2 = twice as many')
    r.add_argument('--time-scale', type=float, help='1 = real time, 0.02 = fifty times faster')
    r.add_argument('--minutes', type=float, help='spread the sittings over at least this long')
    r.add_argument('--allow-host', action='append', metavar='HOST', help='a test server that is not on this computer, and that you may test')
    r.add_argument('--dashboard', type=int, nargs='?', const=47811, help='show the live dashboard on this port')
    r.add_argument('--replay', action='store_true', help='play sittings with problems again afterwards')
    r.add_argument('--keep', action='store_true', help='keep what the run made in its own folder')
    r.add_argument('--show-browsers', action='store_true', help='open the browsers on the screen, slowed down to follow')
    r.add_argument('--slow-ms', type=int, help='pause before each browser action, in ms (300 with --show-browsers)')
    r.set_defaults(fn=run)
    p = sub.add_parser('replay', help='play sittings of an earlier run again, alone')
    p.add_argument('sitting', nargs='*', help='such as p00042-s1; without any: those with problems')
    p.add_argument('--run', help='the newest one when left out')
    p.add_argument('--most', type=int, default=5)
    p.add_argument('--show-browsers', action='store_true', help='watch it in a browser on the screen')
    p.add_argument('--slow-ms', type=int, help='pause before each browser action, in ms (300 with --show-browsers)')
    p.set_defaults(fn=replay)
    d = sub.add_parser('dashboard', help='show the newest run, live or finished')
    d.add_argument('--port', type=int, default=47811)
    d.set_defaults(fn=show)
    i = sub.add_parser('inventory', help='what there is to test, and by which goals')
    i.add_argument('app', help=app)
    i.set_defaults(fn=inventory)
    sub.add_parser('clean', help='remove what broken-off runs left behind').set_defaults(fn=clean)
    args = a.parse_args(argv)
    try:
        return args.fn(args)
    except (config.ConfigError, targets.TargetError, targets.Unsafe) as e:
        raise SystemExit(f'{"Not safe" if isinstance(e, targets.Unsafe) else "Settings"}: {e}') from e
