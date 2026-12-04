"""Numbers for the dashboard while a run goes on, and the reports after it:
JSON, CSV, one HTML page, and a history over all runs."""
from __future__ import annotations

import csv
import json
import sqlite3
import time
from collections import Counter
from pathlib import Path

from .config import OUT
from .record import percentile, redact

PAGE = Path(__file__).resolve().parent / 'page.html'


def times(values) -> dict:
    return {'count': len(values), 'average': round(sum(values) / len(values), 1) if values else 0, 'p95': round(percentile(values, 0.95), 1), 'p99': round(percentile(values, 0.99), 1), 'slowest': round(max(values), 1) if values else 0}


def collect(world, run: str, people, *, full: bool = False) -> dict:
    rec, issues = world.rec, world.issues
    outcomes = Counter(s['outcome'] for s in rec.sessions)
    done = [s for s in rec.sessions]
    goal_rows = []
    for name, c in rec.goals.items():
        n = sum(c.values())
        good = c['done'] + c['returned and done']
        goal_rows.append({'goal': name, 'tried': n, 'done': good, 'abandoned': c['abandoned'], 'blocked': c['blocked'], 'done after coming back': c['returned and done'], 'done %': round(100 * good / n)})
    data = {
        'app': world.target.name, 'run': run, 'phase': rec.phase, 'seconds': round(time.time() - rec.started), 'people seconds': round(rec.people_seconds), 'profile': world.cfg['profile'], 'seed': world.seed,
        'people': {
            'simulated population': len(people), 'registered accounts': world.registered, 'took part': len({s['person'] for s in done}),
            'using it now': rec.active, 'most at the same time': rec.peak_active, 'most requests under way at once': rec.peak_in_flight, 'allowed at the same time': world.cfg['concurrent'] + world.cfg['browsers'],
            'in real browsers': sum(p.browser for p in world.cast) if world.cfg['browsers'] else 0,
            'on Android': sum(p.android for p in world.cast) if getattr(world, 'devices', None) else 0,
        },
        'sittings': {'planned': rec.planned, 'over': len(done), **{k: outcomes.get(k, 0) for k in ('completed', 'abandoned', 'failed', 'simulation error')}},
        'workflows': {'tried': sum(g['tried'] for g in goal_rows), 'successful': sum(g['done'] for g in goal_rows), 'abandoned': sum(g['abandoned'] for g in goal_rows), 'blocked': sum(g['blocked'] for g in goal_rows)},
        'actions': rec.actions, 'requests': rec.requests,
        'problems': {'different': len(issues.by_id), 'times': sum(i['times'] for i in issues.by_id.values()), 'by severity': issues.count('severity'), 'by kind': issues.count('kind'), 'by feature': issues.count('feature')},
        'response times (ms)': times(rec.ms_all),
        'slips': [{'slip': k.replace('_', ' '), 'made': n, 'handled properly': rec.slip_handled[k]} for k, n in rec.slips.most_common()],
        'goals': sorted(goal_rows, key=lambda g: (g['done %'], -g['tried'])),
        'issues': [{k: i[k] for k in ('id', 'severity', 'kind', 'feature', 'title', 'times', 'expected', 'actual', 'experience', 'roles', 'evidence', 'sessions') if k in i}
                   | {'people': len(i['people']), 'share of people %': round(100 * len(i['people']) / max(1, len(people)), 1), 'sessions': i['sessions'][:3]} for i in issues.sorted()][:None if full else 60],
        'feed': list(rec.feed)[-25:][::-1],
        'samples': rec.samples[:: max(1, len(rec.samples) // 240)],
        'simulation errors': len(world.errors),
    }
    if full:
        data['features'] = [{'feature': f, **times(v)} for f, v in sorted(rec.ms.items(), key=lambda kv: -percentile(kv[1], 0.95))]
        data['statuses'] = {str(k): v for k, v in sorted(rec.statuses.items())}
        by_goal = world.target.load().by_feature()
        cover = world.inventory.coverage(rec.routes, by_goal)
        data['coverage'] = cover
        on_purpose = [c for c in cover if not c['used'] and c['why not'] != 'no simulated person got here']
        data['coverage totals'] = {'API addresses': len(cover), 'used': sum(1 for c in cover if c['used']), 'left out on purpose': len(on_purpose), 'not reached': sum(1 for c in cover if not c['used']) - len(on_purpose)}
        controls = world.inventory.controls()
        data['pages'] = [{'page': p, 'opened': rec.pages.get(p, 0), 'controls in the source': controls.get(p, 0), 'controls seen': len(rec.controls_seen.get(p, ())),
                          'controls tried': len(rec.controls.get(p, ()))} for p in world.inventory.pages]
        data['buttons without visible effect'] = dict(rec.controls.get('without effect', {}))
        data['machine'] = {'simulation behind schedule, p95 (ms)': round(percentile(rec.lag, 0.95), 1), 'most memory of the service (MB)': max((s.get('memory_mb', 0) for s in rec.samples), default=0),
                           'requests stopped by the safety rules': rec.stopped, 'browser memory at the end of a sitting, most (MB)': max(rec.browser_memory, default=0),
                           **({'addresses elsewhere that browsers were kept from': dict(rec.outside.most_common(10))} if rec.outside else {})}
        groups = {}
        for s in done:
            g = groups.setdefault(s['experience'], Counter())
            g['sittings'] += 1
            g[s['outcome']] += 1
            g['slips'] += sum(s['slips'].values())
            g['goals reached'] += s['goals reached']
        data['by experience'] = [{'experience': k, **{x: v[x] for x in ('sittings', 'completed', 'abandoned', 'failed', 'goals reached', 'slips')}} for k, v in groups.items()]
    return data


def write_live(world, out: Path, run: str, people):
    tmp = out / 'live.tmp'
    tmp.write_text(json.dumps(collect(world, run, people), ensure_ascii=False, default=str), encoding='utf-8')
    try:
        tmp.replace(out / 'live.json')
    except PermissionError:
        pass  # Windows: somebody is reading it just now. The next one works.


def memory_check(world):
    """Whether the service's memory keeps growing while the same number of
    people use it."""
    s = world.rec.samples
    busy = [x for x in s if 'memory_mb' in x and x['active'] >= 0.5 * max(1, world.rec.peak_active)]
    if len(busy) < 60:
        return
    middle = lambda v: sorted(v)[len(v) // 2]
    quarter = len(busy) // 4
    early, late = middle([x['memory_mb'] for x in busy[quarter:2 * quarter]]), middle([x['memory_mb'] for x in busy[-quarter:]])
    if late > early * 1.5 and late - early > 150:
        world.issues.add('memory', 'service', 'The service uses more and more memory under steady use', expected=f'about {early} MB', actual=f'{late} MB')


def table(path: Path, rows: list[dict]):
    if not rows:
        return
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, list(rows[0]), extrasaction='ignore')
        w.writeheader()
        for r in rows:
            # A leading = or @ would be run as a formula by a spreadsheet.
            w.writerow({k: ("'" + v if isinstance(v, str) and v.startswith(('=', '+', '-', '@')) else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})


def history(out: Path, run: str, data: dict, db: Path) -> dict:
    """Adds the run to the history; which problems are new, known or gone."""
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db)
    c.execute('CREATE TABLE IF NOT EXISTS runs(run TEXT PRIMARY KEY, at REAL, profile TEXT, seed TEXT, people INT, most_at_once INT, requests INT, problems INT, p95 REAL, ended TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS issues(id TEXT, run TEXT, severity TEXT, kind TEXT, feature TEXT, title TEXT, times INT, people INT, PRIMARY KEY(id, run))')
    last = c.execute('SELECT run FROM runs WHERE run != ? AND profile = ? ORDER BY at DESC LIMIT 1', (run, data['profile'])).fetchone()
    before = {r[0] for r in c.execute('SELECT DISTINCT id FROM issues WHERE run != ?', (run,))}
    last_ids = dict(c.execute('SELECT id, title FROM issues WHERE run = ?', (last[0],)).fetchall()) if last else {}
    now = {i['id'] for i in data['issues']}
    for i in data['issues']:
        i['status'] = 'seen before' if i['id'] in before else 'new'
        c.execute('INSERT OR REPLACE INTO issues VALUES(?,?,?,?,?,?,?,?)', (i['id'], run, i['severity'], i['kind'], i['feature'], i['title'], i['times'], i['people']))
    c.execute('INSERT OR REPLACE INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)', (run, time.time(), data['profile'], str(data['seed']), data['people']['simulated population'], data['people']['most at the same time'],
                                                                         data['requests'], len(now), data['response times (ms)']['p95'], data['ended']))
    c.commit()
    runs = [dict(zip(('run', 'profile', 'people', 'most at once', 'requests', 'problems', 'p95 ms', 'ended'), r)) for r in
            c.execute('SELECT run, profile, people, most_at_once, requests, problems, p95, ended FROM runs ORDER BY at DESC LIMIT 20')]
    c.close()
    return {'compared with': last[0] if last else None, 'not seen this time': [t for i, t in last_ids.items() if i not in now], 'runs': runs}


def html(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False, default=str).replace('<', '\\u003c')
    return PAGE.read_text(encoding='utf-8').replace('/*DATA*/null', text)


def write(world, out: Path, run: str, people, crowd: dict, checks: dict, ended: str, seconds: float) -> dict:
    data = collect(world, run, people, full=True)
    data.update({'ended': ended, 'seconds': round(seconds), 'crowd': crowd, 'final checks': checks})
    data['history'] = history(out, run, data, OUT / f'{world.target.key}.db')
    (out / 'summary.json').write_text(json.dumps({k: v for k, v in data.items() if k not in ('issues', 'feed', 'samples', 'coverage')}, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    (out / 'issues.json').write_text(json.dumps(data['issues'], indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    (out / 'simulation-errors.json').write_text(json.dumps([redact(e, 3000) for e in world.errors], indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    table(out / 'issues.csv', data['issues'])
    table(out / 'sessions.csv', world.rec.sessions)
    table(out / 'workflows.csv', data['goals'])
    table(out / 'coverage.csv', data['coverage'])
    table(out / 'features.csv', data['features'])
    (out / 'report.html').write_text(html(data), encoding='utf-8')
    (out / 'live.json').write_text(json.dumps(data, ensure_ascii=False, default=str), encoding='utf-8')
    return data


def text(data: dict, out: Path) -> str:
    """The short version for the terminal."""
    p, s, w, t = data['people'], data['sittings'], data['workflows'], data['response times (ms)']
    lines = [
        '', f'{p["simulated population"]} simulated people, {p["registered accounts"]} accounts, {p["took part"]} took part; at most {p["most at the same time"]} at the same time, {p["most requests under way at once"]} requests at once',
        f'{s["over"]} of {s["planned"]} sittings: {s["completed"]} completed, {s["abandoned"]} abandoned, {s["failed"]} failed, {s["simulation error"]} simulation errors',
        f'{w["successful"]} of {w["tried"]} workflows done, {w["abandoned"]} abandoned, {w["blocked"]} blocked; {data["requests"]} requests, average {t["average"]} ms, p95 {t["p95"]}, p99 {t["p99"]}',
        f'API addresses: {data["coverage totals"]}', f'At the end: {data["final checks"]}', f'{data["problems"]["different"]} different problems: {data["problems"]["by severity"]}',
    ]
    for i in data['issues'][:40]:
        lines.append(f'  [{i["severity"]:8}] {i["times"]:5}x {i["people"]:4} people  {i["id"]}  {i["feature"]}: {i["title"][:150]}')
    lines.append(f'Report: {out / "report.html"}')
    return '\n'.join(lines)
