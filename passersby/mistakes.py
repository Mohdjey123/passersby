"""The slips people make. Every slip is drawn from the person's own habits and
their mood, and is written down as intended, so it is never taken for a
defect by itself."""
from __future__ import annotations

import random

from .people import Person

NEAR = {row[i]: row[i + 1 if i + 1 < len(row) else i - 1] for row in ('qwertyuiop', 'asdfghjkl', 'zxcvbnm') for i in range(len(row))}

# Names the app has to refuse. (Name, why.)
REFUSED_NAMES = ['', '   ', '.', '..', 'a/b.txt', 'a\\b.txt', 'what?.txt', 'a:b.txt', 'star*.txt', 'CON', 'nul.txt', 'ends with dot.', 'tab\there.txt', 'quote".txt', '<angle>.txt']
# Text it has to keep exactly as it is.
ODD_TEXT = ['Grüße aus Köln', 'عائلة', '家族の写真', 'party 🎉🎈', "O'Brien & Söhne", '100% done #1 +more', '[v2] (final) {really}', 'a  b   c', '%20 %2F', "Robert'); DROP TABLE files;--",
            '<b>bold</b>', '${HOME} $(whoami)', 'ﷺ', 'é́́́', '-starts-with-dash', '=1+1']


class Mistakes:
    def __init__(self, person: Person, cfg: dict, rng: random.Random):
        self.person, self.cfg, self.rng = person, cfg, rng
        self.made: dict[str, int] = {}

    def chance(self, frustration: float = 0.0, tired: float = 0.0, known: float = 0.0) -> float:
        """How likely a slip is at this step: more when annoyed or tired, less
        with something done often before."""
        p = self.person.error_rate * self.cfg['mistake_scale']
        return min(0.9, p * (1 + 0.8 * frustration + 0.5 * tired) * (1 - 0.5 * known))

    def slip(self, kinds, mood) -> str | None:
        """One of `kinds`, or None when nothing goes wrong this time."""
        if self.rng.random() >= self.chance(mood.frustration, mood.tired, mood.known):
            return None
        # A step that offers few ways to go wrong goes wrong less often.
        weights = [self.person.habits.get(k, 0.0) for k in kinds]
        if sum(weights) <= 0:
            return None
        chosen = self.rng.choices(list(kinds), weights)[0]
        self.made[chosen] = self.made.get(chosen, 0) + 1
        return chosen

    # -- What the hands type ------------------------------------------------

    def typo(self, text: str) -> str:
        if len(text) < 2:
            return text + 'x'
        i = self.rng.randrange(len(text) - 1)
        return self.rng.choice([
            text[:i] + text[i + 1:],                                   # left one out
            text[:i] + text[i] + text[i:],                             # pressed twice
            text[:i] + text[i + 1] + text[i] + text[i + 2:],           # swapped two
            text[:i] + NEAR.get(text[i].lower(), 'e') + text[i + 1:],  # the key next to it
        ])

    def refused_name(self) -> str:
        return self.rng.choice(REFUSED_NAMES)

    def long_text(self, limit: int) -> str:
        return 'really long ' * (limit // 12 + 2)

    def odd_text(self) -> str:
        return self.rng.choice(ODD_TEXT)

    def odd_name(self) -> str:
        """Odd text that is a fine name for a file."""
        return self.rng.choice([t for t in ODD_TEXT if not set(t) & set(r'<>:"/\|?*')])

    def typo_name(self, name: str) -> str:
        return self.typo(name).rstrip(' .').strip() or name
