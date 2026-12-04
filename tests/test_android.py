"""Tests of the part for Android apps, without a phone: `python -m pytest -q`.
A run on a real emulator is in the README."""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from passersby import android, config, target as targets  # noqa: E402
from passersby.people import make_people  # noqa: E402

PHONE = '''
name = "Phone"
[android]
package = "com.example.notes"
[[goals]]
name = "write"
steps = ['type "{note}" into "Title"', 'click "Add"', 'see "{note}"']
'''


def app(tmp_path, text: str) -> targets.Target:
    (tmp_path / 'app.toml').write_text(text, encoding='utf-8')
    return targets.load(str(tmp_path / 'app.toml'))


# -- The settings file ------------------------------------------------------

def test_an_app_only_on_phones_needs_no_address(tmp_path):
    t = app(tmp_path, PHONE)
    g = t.goals['write']
    assert t.android['package'] == 'com.example.notes' and not t.web
    assert [s.kind for s in t.android_steps(g)] == ['type', 'click', 'see']
    assert t.allowed(SimpleNamespace(role='user', browser=False, android=True), g)
    assert not t.allowed(SimpleNamespace(role='user', browser=False, android=False), g)


def test_a_web_app_with_a_phone_app_has_steps_for_each(tmp_path):
    text = PHONE.replace('name = "Phone"', 'name = "Both"\nurl = "http://127.0.0.1:9"').replace("see \"{note}\"']", "see \"{note}\"']\nandroid = ['click \"New\"']")
    t = app(tmp_path, text)
    g = t.goals['write']
    assert [s.kind for s in g.steps] == ['type', 'click', 'see'] and [s.text for s in t.android_steps(g)] == ['click "New"']


@pytest.mark.parametrize('instead,says', [
    ('', 'package is missing'),
    ('package = "com.example.notes"\napk = "build/missing.apk"', 'there is no .*build it first'),
    ('package = "com.example.notes"\ncolour = "red"', 'unknown: colour'),
    ('package = "com.example.notes"\nextras = "on"', 'extras is a table'),
])
def test_mistakes_in_the_android_part_are_explained(tmp_path, instead, says):
    with pytest.raises(targets.TargetError, match=says):
        app(tmp_path, PHONE.replace('package = "com.example.notes"', instead))


def test_requests_and_files_are_refused_without_an_address(tmp_path):
    with pytest.raises(targets.TargetError, match='api steps need url'):
        app(tmp_path, PHONE + "api = ['GET /notes']\n")
    with pytest.raises(targets.TargetError, match='no such step'):
        app(tmp_path, PHONE.replace('\'click "Add"\'', '\'upload "a.txt" into "File"\''))
    with pytest.raises(targets.TargetError, match='start needs url'):
        app(tmp_path, 'start = ["x"]\n' + PHONE)


def test_the_example_is_valid():
    t = targets.load(str(ROOT / 'examples' / 'android-notes' / 'notes.toml')) if (ROOT / 'examples' / 'android-notes' / 'build' / 'notes.apk').exists() else None
    if t is None:
        pytest.skip('the example app is not built')
    assert t.android['extras'] == {'planted_bugs': 'on'} and len(t.goals) == 3


# -- Who has a phone --------------------------------------------------------

def test_phones_go_to_people_without_a_browser_and_change_nobody_else(tmp_path):
    t = app(tmp_path, PHONE.replace('name = "Phone"', 'name = "Both"\nurl = "http://127.0.0.1:9"'))
    cfg = config.load('small', target=t, changes={'people': 60, 'browser_people': 10, 'browsers': 2})
    before = make_people({**cfg, 'android_people': 0}, 3, t)
    after = make_people({**cfg, 'android_people': 8}, 3, t)
    assert [p.browser for p in before] == [p.browser for p in after]
    assert [(p.name, p.skill) for p in before] == [(p.name, p.skill) for p in after]
    phones = [p for p in after if p.android]
    assert len(phones) == 8 and not any(p.browser for p in phones) and all(p.device in ('phone', 'tablet') for p in phones)
    assert not any(p.android for p in make_people(cfg, 3, app(tmp_path, PHONE.replace('[android]\npackage = "com.example.notes"\n', 'url = "http://127.0.0.1:9"\n'))))


def test_nobody_uses_a_browser_where_there_are_no_pages(tmp_path):
    t = app(tmp_path, PHONE)
    people = make_people(config.load('small', target=t), 3, t)
    assert not any(p.browser for p in people) and sum(p.android for p in people) == 6


# -- Reading the screen -----------------------------------------------------

SCREEN = '''<hierarchy rotation="0">
<node class="android.widget.FrameLayout" package="com.android.systemui" text="12:00" bounds="[0,0][1080,80]" visible-to-user="true"/>
<node class="android.widget.LinearLayout" package="com.example.notes" text="" bounds="[0,100][1080,2000]" visible-to-user="true">
  <node class="android.widget.TextView" package="com.example.notes" text="Notes" bounds="[0,100][1080,180]" visible-to-user="true"/>
  <node class="android.widget.EditText" package="com.example.notes" text="Title" hint="Title" editable="true" clickable="true" bounds="[0,200][1080,300]" visible-to-user="true"/>
  <node class="android.widget.TextView" package="com.example.notes" text="Colour" bounds="[0,320][1080,380]" visible-to-user="true"/>
  <node class="android.widget.Spinner" package="com.example.notes" text="" content-desc="" clickable="true" bounds="[0,400][1080,500]" visible-to-user="true">
    <node class="android.widget.TextView" package="com.example.notes" text="Blue" bounds="[20,410][300,490]" visible-to-user="true"/>
  </node>
  <node class="android.widget.Button" package="com.example.notes" text="Add" clickable="true" bounds="[0,520][300,640]" visible-to-user="true"/>
  <node class="android.widget.ImageButton" package="com.example.notes" text="" content-desc="" clickable="true" bounds="[900,520][960,580]" visible-to-user="true"/>
  <node class="android.widget.ScrollView" package="com.example.notes" scrollable="true" bounds="[0,700][1080,2000]" visible-to-user="true">
    <node class="android.widget.LinearLayout" package="com.example.notes" bounds="[0,700][1080,800]" visible-to-user="true">
      <node class="android.widget.TextView" package="com.example.notes" text="Milk (Blue)" bounds="[0,700][700,800]" visible-to-user="true"/>
      <node class="android.widget.Button" package="com.example.notes" text="Delete" clickable="true" bounds="[800,700][1080,800]" visible-to-user="true"/>
    </node>
    <node class="android.widget.LinearLayout" package="com.example.notes" bounds="[0,800][1080,900]" visible-to-user="true">
      <node class="android.widget.TextView" package="com.example.notes" text="Bread   (Green)" bounds="[0,800][700,900]" visible-to-user="true"/>
      <node class="android.widget.Button" package="com.example.notes" text="Delete" clickable="true" bounds="[800,800][1080,900]" visible-to-user="true"/>
      <node class="android.widget.TextView" package="com.example.notes" text="Hidden" bounds="[0,0][0,0]" visible-to-user="true"/>
    </node>
  </node>
  <node class="android.widget.FrameLayout" package="com.example.notes" clickable="true" bounds="[0,1900][1080,2000]" visible-to-user="true">
    <node class="android.widget.TextView" package="com.example.notes" text="Settings" bounds="[20,1900][300,2000]" visible-to-user="true"/>
  </node>
</node>
<node class="android.widget.FrameLayout" package="com.google.android.inputmethod.latin" text="Add" bounds="[0,2000][1080,2400]" visible-to-user="true"/>
</hierarchy>'''


def screen() -> android.Screen:
    return android.Screen(ET.fromstring(SCREEN), 'com.example.notes')


def test_only_the_apps_own_visible_nodes_count():
    s = screen()
    assert s.count('12:00') == 0 and s.count('Hidden') == 0
    assert s.count('Title') == 0, 'the hint of an empty field is not something written there'
    assert s.count('bread (green)') == 1 and s.count('Delete') == 2 and s.count('Add') == 1


def test_controls_are_found_as_people_name_them():
    s = screen()
    assert s.control('Add').get('class') == 'android.widget.Button'
    assert android.middle(s.control('Delete', near='Bread (Green)')) == (940, 850)
    assert android.middle(s.control('Delete', near='Milk')) == (940, 750)
    assert s.control('Settings').get('class') == 'android.widget.FrameLayout', 'the text is tapped through what takes the tap'
    assert s.control('Nothing like it') is None


def test_fields_are_found_by_hint_or_by_the_label_before_them():
    s = screen()
    assert s.field('Title').get('class') == 'android.widget.EditText'
    assert s.field('Colour', lambda e: e.get('clickable') == 'true').get('class') == 'android.widget.Spinner'
    assert s.field('Nothing') is None
    assert android.name(s.field('Title')) == 'Title'


def test_the_list_that_scrolls_is_known():
    assert screen().list().get('class') == 'android.widget.ScrollView'


MENU = '''<hierarchy rotation="0">
<node class="android.widget.FrameLayout" package="com.android.systemui" bounds="[0,0][1080,142]" visible-to-user="true"/>
<node class="android.widget.FrameLayout" package="com.android.systemui" bounds="[0,2274][1080,2400]" visible-to-user="true"/>
<node class="android.widget.ListView" package="com.example.notes" bounds="[32,575][922,953]" visible-to-user="true">
  <node class="android.widget.CheckedTextView" package="com.example.notes" text="Blue" clickable="true" bounds="[32,575][922,701]" visible-to-user="true"/>
  <node class="android.widget.CheckedTextView" package="com.example.notes" text="Green" clickable="true" bounds="[32,701][922,827]" visible-to-user="true"/>
</node>
</hierarchy>'''


def test_a_menu_open_over_the_app_is_known():
    assert android.Screen(ET.fromstring(MENU), 'com.example.notes').popup()
    assert not screen().popup()


# -- Crashes in the log -----------------------------------------------------

LOG = '''--------- beginning of crash
E/AndroidRuntime( 5374): FATAL EXCEPTION: main
E/AndroidRuntime( 5374): Process: com.example.notes, PID: 5374
E/AndroidRuntime( 5374): java.lang.StringIndexOutOfBoundsException: index 0, length 0
E/AndroidRuntime( 5374): 	at com.example.notes.MainActivity.add(MainActivity.java:160)
E/AndroidRuntime( 6000): FATAL EXCEPTION: main
E/AndroidRuntime( 6000): Process: com.other.app, PID: 6000
E/AndroidRuntime( 6000): java.lang.NullPointerException
'''


def test_crashes_of_the_app_are_read_from_the_log_and_others_are_not(monkeypatch):
    d = android.Device('emulator-5554', 'com.example.notes')
    monkeypatch.setattr(d, 'shell', lambda command, timeout=60: LOG if '-b crash' in command else '')
    crashes = d.crashes('12-03 20:00:00.000')
    assert len(crashes) == 1
    assert crashes[0][1] == 'Process: com.example.notes, PID: 5374' and 'StringIndexOutOfBounds' in crashes[0][2]


def test_text_for_the_phones_shell_is_quoted():
    assert android.quote("it's; rm -rf /") == "'it'\\''s; rm -rf /'"
