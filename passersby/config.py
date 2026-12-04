"""Settings of a simulation: `config.json`, changed by a profile, a file of
your own and command line options, in that order."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Where results go: `out` in the folder Passersby is started from.
OUT = Path(os.environ.get('PASSERSBY_OUT') or 'out').resolve()
# Where a run works. Not in the repository or the user's folders: backup and
# sync programs look after those, and would chase a thousand people's made-up
# files and a log that changes all the time.
WORK = Path(os.environ.get('PASSERSBY_WORK') or (r'C:\Users\Public\Passersby' if os.name == 'nt' else '/var/tmp/passersby'))
RUNNING = WORK / 'running'

# Ready-made sizes.
PROFILES = {
    'smoke': {'people': 12, 'concurrent': 6, 'sessions_per_person': [1, 1], 'ramp_up_seconds': 3, 'spikes': 0,
              'browsers': 1, 'browser_people': 2, 'browser_session_seconds': 40, 'android_people': 2, 'android_session_seconds': 60},
    'small': {'people': 100, 'concurrent': 40, 'sessions_per_person': [1, 2], 'ramp_up_seconds': 15, 'spikes': 1,
              'browsers': 2, 'browser_people': 10, 'android_people': 6},
    'full': {},
    'rush': {'people': 1000, 'concurrent': 1000, 'sessions_per_person': [1, 1], 'ramp_up_seconds': 30, 'spikes': 0,
             'browsers': 0, 'browser_people': 0, 'android_people': 0, 'time_scale': 0.1},
    'soak': {'people': 1000, 'concurrent': 120, 'minimum_minutes': 120, 'spikes': 8, 'time_scale': 0.1},
}


class ConfigError(Exception):
    pass


def load(profile: str = 'full', file: Path | None = None, changes: dict | None = None, target=None) -> dict:
    cfg = json.loads((HERE / 'config.json').read_text(encoding='utf-8'))
    cfg.update(copy.deepcopy(target.settings) if target else {})
    if profile not in PROFILES:
        raise ConfigError(f'no profile called {profile}; there are {", ".join(PROFILES)}')
    parts = [PROFILES[profile]]
    if file:
        parts.append(json.loads(Path(file).read_text(encoding='utf-8')))
    parts.append({k: v for k, v in (changes or {}).items() if v is not None})
    for part in parts:
        for key, value in part.items():
            if key not in cfg:
                raise ConfigError(f'unknown setting: {key}')
            if isinstance(cfg[key], dict):
                unknown = set(value) - set(cfg[key])
                if unknown:
                    raise ConfigError(f'unknown setting in {key}: {", ".join(sorted(unknown))}')
                cfg[key] = {**cfg[key], **value}
            else:
                cfg[key] = copy.deepcopy(value)
    cfg['profile'] = profile
    check(cfg)
    if target:
        target.check(cfg)
    return cfg


def check(cfg: dict):
    def need(ok, message):
        if not ok:
            raise ConfigError(message)
    need(isinstance(cfg['people'], int) and 1 <= cfg['people'] <= 20000, 'people must be a whole number from 1 to 20000')
    need(1 <= cfg['concurrent'] <= 5000, 'concurrent must be from 1 to 5000')
    need(0 <= cfg['browsers'] <= 16, 'browsers must be from 0 to 16')
    need(isinstance(cfg['android_people'], int) and 0 <= cfg['android_people'] <= 1000, 'android_people must be a whole number from 0 to 1000')
    need(isinstance(cfg['browser_slow_ms'], int) and 0 <= cfg['browser_slow_ms'] <= 5000, 'browser_slow_ms must be a whole number from 0 to 5000')
    need(0 < cfg['time_scale'] <= 10, 'time_scale must be above 0 and at most 10')
    need(cfg['mistake_scale'] >= 0, 'mistake_scale cannot be negative')
    for key in ('roles', 'experience'):
        need(abs(sum(cfg[key].values()) - 1) < 0.001, f'the shares in {key} must add up to 1')
    low, high = cfg['sessions_per_person']
    need(1 <= low <= high, 'sessions_per_person is [fewest, most]')
