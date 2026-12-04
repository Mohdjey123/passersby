"""Tests of Passersby itself: `python -m pytest -q`."""
from __future__ import annotations

import asyncio
import json
import platform
import random
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from passersby import cli, config, dashboard, engine, goals, report  # noqa: E402
from passersby import target as targets  # noqa: E402
from passersby.issues import Issues, fingerprint  # noqa: E402
from passersby.mistakes import ODD_TEXT, Mistakes  # noqa: E402
from passersby.people import make_people as people_of  # noqa: E402
from passersby.people import spread  # noqa: E402
from passersby.record import Recorder, percentile, redact  # noqa: E402


class Shop(targets.Target):
    """An app that only exists for these tests."""
    areas = ('buying', 'reading', 'running the shop')
    interests = {'buyer': {'buying': 4}, 'reader': {'reading': 4}, 'both': {'buying': 2, 'reading': 2}}
    settings = {'roles': {'customer': 0.8, 'visitor': 0.15, 'owner': 0.05}, 'currency': 'EUR'}
    skilled_roles = ('owner',)

    def __init__(self):
        super().__init__()
        self.goals.goal('buy', 'buying', needs=('customer', 'owner'))(lambda s: None)
        self.goals.goal('read', 'reading')(lambda s: None)
        self.goals.goal('change prices', 'running the shop', needs=('owner',), weight=3)(lambda s: None)


SHOP = Shop()
CFG = config.load('full', target=SHOP)


def make_people(cfg, seed):
    return people_of(cfg, seed, SHOP)


CALM = SimpleNamespace(frustration=0.0, tired=0.0, known=0.0)


# -- People -----------------------------------------------------------------

def test_the_same_seed_gives_the_same_people():
    assert [p.to_dict() for p in make_people(CFG, 7)] == [p.to_dict() for p in make_people(CFG, 7)]
    assert [p.to_dict() for p in make_people(CFG, 7)] != [p.to_dict() for p in make_people(CFG, 8)]


def test_a_thousand_different_people():
    people = make_people(CFG, 1)
    assert len(people) >= 1000
    assert len({p.username for p in people}) == len(people)
    assert len({p.address for p in people}) == len(people)
    assert all(p.address.startswith('127.') and all(0 <= int(x) <= 255 for x in p.address.split('.')) for p in people)
    personalities = {(p.skill, p.patience, p.attention, p.curiosity, p.caution, p.typing_cpm, p.error_rate) for p in people}
    assert len(personalities) == len(people)
    s = spread(people)
    assert set(s['role']) == set(CFG['roles']) and set(s['experience']) == set(CFG['experience'])
    for role, share in CFG['roles'].items():
        assert abs(s['role'][role] / len(people) - share) < 0.05


def test_newcomers_make_more_mistakes_and_type_slower():
    people = make_people(CFG, 3)
    by = {e: [p for p in people if p.experience == e] for e in CFG['experience']}
    mean = lambda v: sum(v) / len(v)
    assert mean([p.error_rate for p in by['newcomer']]) > mean([p.error_rate for p in by['average']]) > mean([p.error_rate for p in by['expert']])
    assert mean([p.typing_cpm for p in by['newcomer']]) < mean([p.typing_cpm for p in by['expert']])


def test_nobody_is_their_own_friend():
    for p in make_people({**CFG, 'people': 30}, 1):
        assert p.number not in p.friends and len(set(p.friends)) == 3
    assert make_people({**CFG, 'people': 1}, 1)[0].friends == []


# -- Mistakes ---------------------------------------------------------------

def slips(person, cfg, mood=CALM, n=3000):
    m = Mistakes(person, cfg, random.Random(1))
    for _ in range(n):
        m.slip(list(cfg['mistakes']), mood)
    return m.made


def test_how_often_people_slip_can_be_set():
    p = make_people(CFG, 1)[0]
    normal, none, more = (sum(slips(p, {**CFG, 'mistake_scale': x}).values()) for x in (1.0, 0.0, 2.0))
    assert none == 0 < normal < more
    assert abs(normal / 3000 - p.error_rate) < 0.05


def test_annoyed_people_slip_more():
    p = make_people(CFG, 1)[0]
    angry = SimpleNamespace(frustration=1.0, tired=1.0, known=0.0)
    assert sum(slips(p, CFG, angry).values()) > sum(slips(p, CFG).values())


def test_people_have_their_own_kinds_of_slips():
    a, b = (slips(p, CFG) for p in make_people(CFG, 1)[:2])
    assert a != b and len(a) > 5


def test_a_typo_changes_the_text_a_little():
    m = Mistakes(make_people(CFG, 1)[0], CFG, random.Random(4))
    for _ in range(300):
        t = m.typo('holiday plan.txt')
        assert abs(len(t) - 16) <= 1
    # Swapping two equal letters is the only slip nobody notices.
    assert sum(m.typo('abcdefgh') == 'abcdefgh' for _ in range(300)) == 0


def test_names_meant_to_be_fine_are_fine():
    m = Mistakes(make_people(CFG, 1)[0], CFG, random.Random(4))
    assert all(not set(m.odd_name()) & set('<>:"/\\|?*') for _ in range(100))
    assert any('<' in t for t in ODD_TEXT)


# -- Goals ------------------------------------------------------------------

def test_people_choose_by_who_they_are():
    people = make_people(CFG, 1)

    def chosen(p, n=300):
        s = SimpleNamespace(person=p, memory=SimpleNamespace(unfinished=[], known={}, disliked={}), rng=random.Random(1), done=[], resumed=False)
        return Counter(goals.choose(s, SHOP).name for _ in range(n))
    visitor = next(p for p in people if p.role == 'visitor')
    assert chosen(visitor)['buy'] == chosen(visitor)['change prices'] == 0
    assert chosen(next(p for p in people if p.role == 'owner'))['change prices'] > 30
    buyer = next(p for p in people if p.interests == ['buyer'] and p.role == 'customer')
    assert chosen(buyer)['buy'] > chosen(buyer)['read']


def test_people_go_back_to_what_they_left_unfinished():
    p = make_people(CFG, 1)[0]
    name = 'read'
    s = SimpleNamespace(person=p, memory=SimpleNamespace(unfinished=[], known={}, disliked={}), rng=random.Random(1), done=[], resumed=False)
    back = 0
    for _ in range(200):
        s.memory.unfinished = [name]
        g = goals.choose(s, SHOP)
        back += s.resumed and g.name == name
    assert 40 < back < 160


def test_the_timetable_is_repeatable_and_complete():
    people = make_people({**CFG, 'people': 50}, 2)
    a, b = engine.timetable(people, CFG, 2), engine.timetable(people, CFG, 2)
    assert [(x, p.number, n) for x, p, n in a] == [(x, p.number, n) for x, p, n in b]
    assert len(a) == sum(p.sessions for p in people)
    for p in people:
        times = [x for x, q, _ in sorted(a, key=lambda v: v[2]) if q is p]
        assert times == sorted(times)


def fake_world(tmp_path, n=3):
    people = make_people({**CFG, 'people': n}, 1)
    rec = Recorder(tmp_path, 'x')
    return people, SimpleNamespace(rec=rec, cfg={**CFG, 'concurrent': 2, 'browsers': 0}, seed=1, errors=[], memories={p.number: None for p in people}, alive=lambda: True, target=SHOP)


def test_one_mistake_of_the_simulation_does_not_end_the_run(tmp_path):
    people, world = fake_world(tmp_path)

    class Broken:
        def __init__(self, person, number):
            self.id, self.goal, self.steps, self.trouble, self.sim_seconds = f'{person.id}-s{number}', 'x', [], 0, 0
            self.mistakes, self.mood = SimpleNamespace(made={}), CALM

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def sign_in(self):
            await asyncio.sleep(0.02)
            raise targets.Unsafe('POST /everything')
    world.sitting = Broken
    asyncio.run(engine.run_people(world, people, [(0, p, 1) for p in people]))
    assert [s['outcome'] for s in world.rec.sessions] == ['simulation error'] * 3 and len(world.errors) == 3
    assert world.rec.peak_active == 2 and world.rec.active == 0


# -- Recording --------------------------------------------------------------

def test_secrets_are_not_written_down():
    text = json.dumps(redact({
        'password': 'hunter2', 'nested': {'local_token': 'tok-abc', 'code': '123456'}, 'header': 'Bearer abc.def-123', 'url': 'http://127.0.0.1/u/secret', 'path': '/files/x/content?ticket=tk-9',
        'list': ['Sim-0123456789ab-pw', 'f' * 64], 'where': str(Path.home() / 'x'), 'log': f'ready device={platform.node()} now', 'error': {'code': 'not_found'},
    }))
    for secret in ('hunter2', 'tok-abc', '123456', 'abc.def', 'u/secret', 'tk-9', '0123456789ab', 'f' * 64, Path.home().name + '\\\\x'):
        assert secret not in text
    assert 'not_found' in text
    assert platform.node() not in text or platform.node() == 'localhost'


def test_what_is_empty_is_still_seen_as_empty():
    assert 'ab1cd' not in redact('POST answered 200: {"recovery_codes":["ab1cd-ef2gh","ij') and 'pw1' not in redact('{"password": "pw1", "x": 1}')
    assert redact({'password': '', 'has_password': True}) == {'password': '', 'has_password': True}


def test_the_events_file_keeps_no_secrets(tmp_path):
    r = Recorder(tmp_path, 'x')
    r.event(person='p00001', slip='typo', ok=True, feature='files', action='renames')
    r.event(person='p00001', slip='typo', ok=False, feature='files', action='renames')
    r.close()
    rows = [json.loads(x) for x in (tmp_path / 'events.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(rows) == 2 and r.slips['typo'] == 2 and r.slip_handled['typo'] == 1


def test_percentiles():
    assert percentile([], 0.95) == 0
    assert percentile(list(range(1, 101)), 0.95) == 96
    assert percentile([5], 0.99) == 5


# -- Problems ---------------------------------------------------------------

def test_the_same_problem_is_counted_once(tmp_path):
    i, people = Issues(tmp_path, 'x'), make_people({**CFG, 'people': 5}, 1)
    for p in people:
        for n in range(2):
            i.add('api error', 'files', f'GET /files/{{id}} answered 500: no row 0{p.number}{n} "{p.name}"', person=p, session=f'{p.id}-s1', actual='x')
    i.add('api error', 'files', 'GET /trash answered 500')
    i.add('api error', 'search', 'GET /trash answered 500')
    assert sorted(x['times'] for x in i.by_id.values()) == [1, 1, 10]
    big = i.sorted()[0]
    assert big['times'] == 10 and len(big['people']) == 5 and len(big['evidence']) == 3
    assert sum(big['experience'].values()) == 5
    assert json.loads((tmp_path / big['evidence'][0]).read_text(encoding='utf-8'))['person']['id'] == people[0].id


def test_fingerprints_stay_the_same_between_runs():
    assert fingerprint('crash', 'a', 'x 12 "b"') == fingerprint('crash', 'a', 'X 99 "other"') != fingerprint('crash', 'b', 'x 12 "b"')


def test_the_most_serious_problems_come_first(tmp_path):
    i = Issues(tmp_path, 'x')
    for kind in ('accessibility', 'data loss', 'performance', 'api error'):
        i.add(kind, 'files', kind)
    assert [x['severity'] for x in i.sorted()] == ['critical', 'high', 'medium', 'low']


# -- Settings ---------------------------------------------------------------

def test_every_profile_is_valid():
    for name in config.PROFILES:
        config.load(name)
    assert config.load('full')['people'] >= 1000
    assert config.load('rush')['concurrent'] >= 1000


def test_wrong_settings_are_refused(tmp_path):
    for changes in ({'people': 0}, {'people': 1.5}, {'time_scale': 0}, {'roles': {'customer': 2}}, {'no_such': 1}, {'mistakes': {'no_such': 1}}):
        with pytest.raises(config.ConfigError):
            config.load('full', changes=changes, target=SHOP)
    with pytest.raises(config.ConfigError):
        config.load('full', changes={'currency': 'USD'})  # only this shop's own setting
    assert config.load('full', changes={'currency': 'USD'}, target=SHOP)['currency'] == 'USD'
    f = tmp_path / 'mine.json'
    f.write_text('{"people": 42, "mistakes": {"typo": 0}}')
    mine = config.load('smoke', f, {'seed': 9, 'browsers': None})
    assert mine['people'] == 42 and mine['seed'] == 9 and mine['browsers'] == 1
    assert mine['mistakes']['typo'] == 0 and mine['mistakes']['repeat'] == CFG['mistakes']['repeat']


# -- Reports and dashboard --------------------------------------------------

def test_the_live_numbers_survive_a_reader(tmp_path, monkeypatch):
    monkeypatch.setattr(report, 'collect', lambda *a, **k: {'n': 1})
    (tmp_path / 'live.json').write_text('{}')
    with open(tmp_path / 'live.json', encoding='utf-8'):
        report.write_live(None, tmp_path, 'x', [])
    report.write_live(None, tmp_path, 'x', [])
    assert json.loads((tmp_path / 'live.json').read_text(encoding='utf-8')) == {'n': 1}


def test_tables_cannot_run_formulas(tmp_path):
    report.table(tmp_path / 'a.csv', [{'a': '=1+1', 'b': [1], 'c': ''}])
    assert (tmp_path / 'a.csv').read_text(encoding='utf-8-sig').splitlines()[1] == "'=1+1,[1],"


def test_the_report_cannot_be_broken_out_of():
    page = report.html({'run': '</script><script>alert(1)</script>'})
    assert '</script><script>alert' not in page


def fake(ids):
    return {'issues': [{'id': i, 'severity': 'low', 'kind': 'k', 'feature': 'f', 'title': i, 'times': 1, 'people': 1} for i in ids], 'profile': 'p', 'seed': 1, 'requests': 1, 'ended': 'finished',
            'people': {'simulated population': 1, 'most at the same time': 1}, 'response times (ms)': {'p95': 1}}


def test_the_history_knows_what_is_new_and_what_is_gone(tmp_path):
    db = tmp_path / 'deeper' / 'h.db'
    report.history(tmp_path, 'one', fake(['a', 'b']), db)
    second = fake(['b', 'c'])
    h = report.history(tmp_path, 'two', second, db)
    assert h['compared with'] == 'one' and h['not seen this time'] == ['a']
    assert {i['id']: i['status'] for i in second['issues']} == {'b': 'seen before', 'c': 'new'}


def test_the_dashboard_shows_only_runs(tmp_path, monkeypatch):
    out, running = tmp_path / 'out', tmp_path / 'running'
    monkeypatch.setattr(dashboard, 'RUNNING', running)
    for d in (out / 'a', running / 'b'):
        d.mkdir(parents=True)
        (d / 'live.json').write_text('{"run": "%s"}' % d.name)
    (tmp_path / 'private.json').write_text('{}')
    server = dashboard.serve(0, wait=False, out=out)
    base = f'http://127.0.0.1:{server.server_address[1]}'

    def get(path, **headers):
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, headers=headers), timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b''
    try:
        assert get('/')[0] == 200
        assert json.loads(get('/data.json')[1])['run'] in 'ab'
        assert json.loads(get('/data.json?run=a')[1])['run'] == 'a' and json.loads(get('/data.json?run=b')[1])['run'] == 'b'
        assert get('/runs/b/live.json')[0] == 200
        assert json.loads(get('/people.json?run=a')[1]) == {'run': 'a', 'people': []}
        for path in ('/runs/../private.json', '/runs/..%2Fprivate.json', '/runs/a/../../private.json', '/data.json?run=..', '/private.json', '/runs/',
                     '/people.json?run=..', '/person.json?run=..&person=p00001', '/person.json?run=a&person=p00001'):
            assert get(path)[0] == 404, path
        assert get('/data.json', Host='evil.example')[0] == 403
        assert get('/people.json', Host='evil.example')[0] == 403
    finally:
        threading.Thread(target=server.shutdown).start()


def test_each_person_is_followed_while_the_run_goes_on(tmp_path):
    (tmp_path / 'people.json').write_text(json.dumps([{'id': 'p00001', 'name': 'Ada Lind', 'experience': 'newcomer', 'browser': False, 'patience': 0.5},
                                                      {'id': 'p00002', 'name': 'Ben Okoro', 'browser': True, 'device': 'phone'}]), encoding='utf-8')
    r = Recorder(tmp_path, 'x')
    crowd = dashboard.Crowd(tmp_path)
    r.event(person='p00001', sitting='p00001-s1', goal='write', action='click "Save"', ok=True, ms=12)
    r.file.flush()
    rows = {p['person']: p for p in crowd.everyone()['people']}
    assert rows['p00001']['now'] == 'using it' and rows['p00001']['last step'] == 'click "Save"' and rows['p00002']['now'] == 'not here'
    assert rows['p00002']['how'] == 'browser, phone'
    r.event(person='p00001', sitting='p00001-s1', goal='write', action='see "Saved"', slip='typo', ok=False)
    r.session_ended({'id': 'p00001-s1', 'person': 'p00001', 'outcome': 'failed', 'why': 'see "Saved": not there', 'goals reached': 0, 'problems': 1})
    r.file.flush()
    with open(tmp_path / 'events.jsonl', 'a', encoding='utf-8') as f:
        f.write('{"person": "p00001", "sitt')  # still being written
    one = crowd.one('p00001')
    assert [s['action'] for s in one['steps']] == ['click "Save"', 'see "Saved"'] and one['steps'][1]['ok'] is False
    assert one['sittings'] == [{'sitting': 'p00001-s1', 'ended': 'failed', 'why': 'see "Saved": not there'}] and one['about']['name'] == 'Ada Lind'
    row = {p['person']: p for p in crowd.everyone()['people']}['p00001']
    assert (row['now'], row['steps'], row['slips'], row['went wrong']) == ('failed', 2, 1, 1)
    assert r.actions == 2  # how a sitting ended is not an action
    assert crowd.one('p00009') is None
    r.close()


# -- Replays ----------------------------------------------------------------

def test_sittings_are_read_properly():
    assert cli.sitting('p00042-s3') == (42, 3)
    with pytest.raises(SystemExit):
        cli.sitting('42')


