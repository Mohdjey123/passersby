"""Tests of the part that uses any web app: `python -m pytest -q`."""
from __future__ import annotations

import asyncio
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from passersby import config, engine, target as targets, web  # noqa: E402
from passersby.hands import Reply  # noqa: E402
from passersby.record import redact  # noqa: E402

NOTES = ROOT / 'examples' / 'notes' / 'notes.toml'
SMALL = '''
name = "Tiny"
url = "http://127.0.0.1:9"
[[goals]]
name = "look"
api = ['GET /']
'''


def app(tmp_path, text: str) -> targets.Target:
    (tmp_path / 'app.toml').write_text(text, encoding='utf-8')
    return targets.load(str(tmp_path / 'app.toml'))


# -- The settings file ------------------------------------------------------

def test_the_steps_people_write_are_understood():
    kinds = {s.kind for s in web.parse(['open /a', 'click "Save"', 'click "Delete" next to "{note}"', 'type "{x}" into "Title"', 'see once "{x}"', 'do not see "y"', 'press Enter', 'reload', 'wait 2'], web.SCREEN_STEPS, 'x')}
    assert kinds == {'open', 'click', 'type', 'see once', 'do not see', 'press', 'reload', 'wait'}
    s = web.parse(['POST /login form {"a": "{b}"} expects 200 or 303'], web.API_STEPS, 'x')[0]
    assert s.parts == ('POST', '/login', 'form', '{"a": "{b}"}', '200 or 303')
    assert web.parse(['GET /x'], web.API_STEPS, 'x')[0].parts == ('GET', '/x', None, None, None)


@pytest.mark.parametrize('change,says', [
    ('steps = ["clik \\"Save\\""]', 'no such step'), ('api = ["GET /x/{id}"]', 'Nothing is kept as id'), ('colour = "red"', 'unknown: colour'), ('steps = "click"', 'list of steps'),
    ('mistakes = [{ field = "Name", text = "", see = "x" }]', 'nothing is typed into'), ('mistakes = [{ field = "Name" }]', 'give field'),
])
def test_mistakes_in_the_file_are_explained(tmp_path, change, says):
    with pytest.raises(targets.TargetError, match=says):
        app(tmp_path, SMALL.replace("api = ['GET /']\n", "api = ['GET /']\n" * (not change.startswith('api')) + change + '\n'))


def test_a_file_without_goals_and_a_missing_one_are_refused(tmp_path):
    for text in ('url = "http://127.0.0.1:9"', SMALL.replace('url', 'ulr'), 'not toml'):
        with pytest.raises(targets.TargetError):
            app(tmp_path, text)
    with pytest.raises(targets.TargetError):
        targets.load('nowhere.toml')
    with pytest.raises(targets.TargetError):
        targets.load('no-such-app')


def test_people_only_get_goals_they_can_do(tmp_path):
    t = app(tmp_path, SMALL + '[[goals]]\nname = "click"\nsteps = [\'open /\']\nroles = ["admin"]\n[roles]\nuser = 0.5\nadmin = 0.5\n')
    at = lambda role, browser: [g.name for g in t.goals.values() if t.allowed(SimpleNamespace(role=role, browser=browser), g)]
    assert at('user', False) == at('admin', False) == ['look'] and at('admin', True) == ['click'] and at('user', True) == []


def test_the_example_in_the_readme_is_valid(tmp_path, monkeypatch):
    monkeypatch.setenv('SHOP_TEST_PASSWORD', 'a test password')
    t = app(tmp_path, (ROOT / 'README.md').read_text(encoding='utf-8').split('```toml')[1].split('```')[0])
    assert t.name == 'Shop' and len(t.goals) == 2 and t.accounts


# -- Safety -----------------------------------------------------------------

@pytest.mark.parametrize('url', ['http://example.com', 'https://127.0.0.1.example.com', 'http://localhost.example.com', 'http://192.168.1.5', 'http://user:pw@127.0.0.1', 'file:///etc/passwd', 'http://evil.com#127.0.0.1'])
def test_other_computers_are_refused(url):
    with pytest.raises(targets.Unsafe):
        web.check_host(url, [])


def test_this_computer_and_named_test_servers_are_fine():
    for url in ('http://localhost:3000', 'http://127.0.0.1:1', 'http://[::1]:5173', 'http://app.localhost'):
        web.check_host(url, [])
    web.check_host('https://staging.example.com', ['staging.example.com'])
    with pytest.raises(targets.Unsafe):
        web.check_host('https://example.com', ['staging.example.com'])


def make_world(tmp_path, text, monkeypatch=None, **cfg):
    t = app(tmp_path, text)
    return web.WebWorld(t, {**config.load('smoke', target=t), **cfg}, 1, [], None, None, 'test')


def test_browsers_stay_with_the_app(tmp_path):
    w = make_world(tmp_path, 'also_load = ["https://fonts.example.com"]\n' + SMALL)
    assert all(w.own_request(u) for u in ('http://127.0.0.1:9/a', 'ws://127.0.0.1:9/live', 'data:,x', 'https://fonts.example.com/a.css'))
    assert not any(w.own_request(u) for u in ('http://127.0.0.1:99/a', 'https://example.com/', 'https://fonts.example.com.evil.com/a', 'http://127.0.0.1:9@evil.com/', 'https://pay.example.com/'))
    assert w.api_path('http://127.0.0.1:9/api/x?y=1') == '/api/x?y=1' and w.api_path('http://127.0.0.1:9/a.css') is None and w.api_path('https://fonts.example.com/a') is None


@pytest.mark.parametrize('name', ['Delete', 'Remove note', 'Buy now', 'Pay €5', 'Place order', 'Send', 'Invite people', 'Sign out', 'Log off', 'Reset', 'Publish', 'Export all', 'Very special'])
def test_risky_buttons_are_not_tried_out_of_curiosity(name, tmp_path):
    import re
    w = make_world(tmp_path, 'leave_alone = ["very special"]\n' + SMALL)
    assert re.search('|'.join([web.RISKY, *map(re.escape, w.target.app['leave_alone'])]), name, re.I)
    assert not w.while_exploring('/anything')


def test_the_passwords_of_accounts_are_not_written_down(tmp_path, monkeypatch):
    monkeypatch.setenv('SHOP_PASSWORD', 'open-sesame-77')
    t = app(tmp_path, SMALL + '[[accounts]]\nusername = "amy"\npassword = "env:SHOP_PASSWORD"\n')
    assert t.accounts[0]['password'] == 'open-sesame-77'
    assert 'sesame' not in json.dumps(redact({'sent': 'x=open-sesame-77&y', 'list': ['open-sesame-77']}))
    monkeypatch.delenv('SHOP_PASSWORD')
    with pytest.raises(targets.TargetError):
        app(tmp_path, SMALL + '[[accounts]]\nusername = "amy"\npassword = "env:SHOP_PASSWORD"\n')


def test_where_the_file_is_does_not_name_the_user():
    at = Path.home() / 'some' / 'app.toml'
    assert targets.short(at).startswith('~') and Path(targets.short(at)).expanduser() == at


def test_only_errors_nobody_caught_are_taken_from_the_log(tmp_path):
    w = make_world(tmp_path, SMALL)
    w.log_file, found = tmp_path / 'app.log', []
    w.issues = SimpleNamespace(add=lambda kind, feature, title, **_: found.append(title))
    start = 'Traceback (most recent call last):\n  File "a.py"\n'
    w.log_file.write_text(f'ready\n{start}ValueError: one\n\nDuring handling of the above exception, another exception occurred:\n\n{start}ConnectionAbortedError: gone\n'
                          f'{start}KeyError: two\nERROR disk is nearly full\nError: read ECONNRESET\nUnhandled rejection: three\nhalf a li', encoding='utf-8')
    w.check_log()
    assert found == ['An error nobody caught: KeyError: two', 'Error in the log: disk is nearly full', 'An error nobody caught: Unhandled rejection: three']


# -- Values and answers -----------------------------------------------------

def someone(odd=False):
    return SimpleNamespace(person=SimpleNamespace(username='amy', name='Amy Berg', number=1), memory=SimpleNamespace(things={'username': 'amy'}, password='pw'), rng=random.Random(1), slip=lambda *_: 'odd_text' if odd else None)


def test_made_up_values_stay_the_same_within_one_go():
    v = web.Values(someone())
    assert v.fill('{note}') == v.fill('{note}') != v.fill('{other}')
    assert v.fill('{number}').isdigit() and v.fill('{word}').isalnum() and v.fill('{email}').endswith('@example.com') and v.fill('{username}/{password}') == 'amy/pw'


def test_odd_values_stay_inside_their_json():
    for seed in range(60):
        s = someone(odd=True)
        s.rng.seed(seed)
        v = web.Values(s)
        assert json.loads(v.fill('{"a": "{note}"}', web.in_json)) == {'a': v['note']}


def test_answers_are_searched_as_people_read_them():
    say = lambda data, body=b'': Reply(200, data, body, 1.0, {})
    assert web.has(say({'a': [{'b': 'say "hi"'}]}), 'say "hi"') and web.has(say({'id': 12}), '12') and not web.has(say({'a': 'b'}), 'c')
    assert web.has(say(None, '<li>Tom &amp; Ann\n  Ltd</li>'.encode()), 'Tom & Ann Ltd')


def test_addresses_are_grouped():
    m = targets.Inventory.match
    assert m('GET', '/notes/12?x=1') == m('GET', '/notes/9999') == 'GET /notes/{id}'
    assert m('GET', '/a/0199aa00-1111-4222-8333-444455556666') == 'GET /a/{id}' and m('GET', '/settings/profile') == 'GET /settings/profile'


# -- All of it --------------------------------------------------------------

def use_notes(tmp_path, monkeypatch, *more):
    """Eight people use the example over its API, without browsers."""
    from passersby import report
    for module, name in ((engine, 'RUNNING'), (targets, 'WORK')):
        monkeypatch.setattr(module, name, tmp_path / 'work' / name)
    monkeypatch.setattr(report, 'OUT', tmp_path / 'out')
    t = targets.load(str(NOTES))
    t.app['start'] += more
    cfg = config.load('smoke', changes={'people': 8, 'browsers': 0, 'browser_people': 0, 'mistake_scale': 2.0, 'seed': 5, 'session_minutes': [1, 6]}, target=t)
    data = asyncio.run(engine.simulate(t, cfg, tmp_path / 'out' / 'run', 'run', say=lambda _: None))
    assert data['ended'] == 'finished' and data['sittings']['simulation error'] == 0 and data['people']['took part'] == 8
    assert not (tmp_path / 'work' / 'WORK' / 'run').exists()
    return data


def test_the_bugs_of_the_example_are_found(tmp_path, monkeypatch):
    data = use_notes(tmp_path, monkeypatch)
    found = {(i['kind'], i['title']) for i in data['issues']}
    for kind, words in [('security', 'somebody else'), ('data loss', 'answer has Green'), ('wrong logic', 'search={note}: the answer has'), ('validation', 'Accepted although'), ('api error', 'answered 500'), ('confusing', 'technical')]:
        assert any(k == kind and words.lower() in title.lower() for k, title in found), (kind, words, found)
    text = (tmp_path / 'out' / 'run' / 'events.jsonl').read_text(encoding='utf-8')
    assert '-pw' not in text and Path.home().name not in text


def test_nothing_is_found_where_nothing_is_wrong(tmp_path, monkeypatch):
    data = use_notes(tmp_path, monkeypatch, '--fixed')
    assert [i['title'] for i in data['issues']] == []
    assert data['final checks']['things people made, looked for at the end'] > 5
