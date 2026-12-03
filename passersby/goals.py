"""The goals people have, and how they choose the next one."""
from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from typing import Callable


@dataclass
class Goal:
    name: str
    area: str
    run: Callable
    needs: object = None   # who may have it; what that means is up to the target
    weight: float = 1.0
    hard: float = 1.0      # how much thinking it takes
    source: str = ''       # for goals that are not Python code


class Goals(dict):
    """Goals by name."""

    def goal(self, name: str, area: str, needs=None, weight: float = 1.0, hard: float = 1.0):
        def add(fn):
            self[name] = Goal(name, area, fn, needs, weight, hard)
            return fn
        return add

    def by_feature(self) -> dict[str, list[str]]:
        """Which goals lead to a part of the app, read from the goals' own code."""
        out: dict[str, list[str]] = {}
        for g in self.values():
            for feature in set(re.findall(r"s\.(?:do|twice)\('([^']+)'", g.source or inspect.getsource(g.run))):
                out.setdefault(feature, []).append(g.name)
            out.setdefault(g.area, []).append(g.name)
        return {k: sorted(set(v)) for k, v in out.items()}


def choose(sitting, target) -> Goal:
    """The next thing a person wants to do: what they like and know, what they
    left unfinished, and something new now and then."""
    goals = target.goals
    p, m, rng = sitting.person, sitting.memory, sitting.rng
    if m.unfinished and rng.random() < 0.3 + 0.4 * p.persistence:
        name = m.unfinished.pop(0)
        if name in goals and target.allowed(p, goals[name]):
            sitting.resumed = True
            return goals[name]
    sitting.resumed = False
    options = [g for g in goals.values() if target.allowed(p, g)]
    weights = []
    for g in options:
        w = p.likes[g.area] * g.weight
        times = m.known.get(g.name, 0)
        w *= (0.4 + 1.6 * p.curiosity) if times == 0 else (1.0 + 0.3 * p.caution) / (1 + 0.5 * sitting.done.count(g.name) * 2)
        w *= 0.35 ** m.disliked.get(g.name, 0)                 # it went wrong before
        if g.hard > 1.2 and times == 0:
            w *= 0.3 + p.skill                                 # looks difficult
        if p.device == 'phone' and g.area in target.fiddly_on_phones:
            w *= 0.5
        weights.append(w)
    return rng.choices(options, weights)[0]
