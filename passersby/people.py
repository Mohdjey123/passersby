"""Who the simulated people are. The same seed always gives the same people."""
from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

FIRST = ('Amina Ben Carla Dev Elena Farid Grace Hiro Ines Jonas Kofi Lena Mateo Nora Omar Priya Quinn Rosa Sami Tara '
         'Umar Vera Wei Ximena Yusuf Zoe Anton Bea Chidi Dina Emil Fatou Goran Hana Igor Jade Kim Luca Mira Nils').split()
LAST = ('Abbas Berg Costa Diaz Evans Fischer Garcia Haddad Ito Jensen Khan Lopez Meyer Novak Okafor Patel Quist Rossi '
        'Silva Tran Ueda Varga Weber Xu Yilmaz Zeman').split()


@dataclass
class Person:
    number: int
    username: str
    name: str
    role: str
    experience: str          # newcomer, average or expert
    interests: list[str]
    skill: float             # 0 does not know computers, 1 knows them well
    patience: float          # how much trouble they take before giving up
    attention: float         # 0 gets distracted all the time
    curiosity: float         # tries things they have not used before
    caution: float           # reads before clicking, checks the result
    persistence: float       # tries again after a failure
    typing_cpm: int          # characters per minute
    error_rate: float        # chance of a slip at each step, before mood
    habits: dict             # weights of the kinds of slips this person makes
    likes: dict              # weights of the areas of the app
    navigation: str          # menu, links or search
    device: str              # phone, tablet, laptop or desktop
    theme: str
    sessions: int
    session_minutes: float
    arrives: float           # 0..1, when in the ramp-up they first turn up
    limited: bool            # sees only a part of the app
    browser: bool = False    # uses the app in a real browser
    android: bool = False    # uses the app on an Android phone
    friends: list[int] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f'p{self.number:05d}'

    @property
    def address(self) -> str:
        """An address of their own on the loopback network, so one person's
        wrong passwords do not lock out everyone else, as in real life."""
        n = self.number + 1
        return f'127.{10 + n // 62500}.{(n // 250) % 250 + 1}.{n % 250 + 2}'

    def to_dict(self) -> dict:
        return {'id': self.id, **asdict(self)}


def clamp(x: float, low=0.02, high=0.98) -> float:
    return max(low, min(high, x))


def pick(rng: random.Random, weights: dict) -> str:
    return rng.choices(list(weights), list(weights.values()))[0]


def make_person(number: int, cfg: dict, seed: int, target) -> Person:
    rng = random.Random(f'{seed}/person/{number}')
    experience = pick(rng, cfg['experience'])
    middle = {'newcomer': 0.22, 'average': 0.52, 'expert': 0.85}[experience]
    skill = clamp(rng.gauss(middle, 0.1))
    caution = clamp(rng.gauss(0.5, 0.22))
    attention = clamp(rng.gauss(0.55, 0.2))
    role = pick(rng, cfg['roles'])
    if role in target.skilled_roles and experience == 'newcomer' and rng.random() < 0.5:
        experience, skill = 'average', clamp(rng.gauss(0.5, 0.1))
    interests = rng.sample(list(target.interests), min(len(target.interests), rng.choice([1, 2, 2])))
    likes = {a: rng.uniform(0.3, 1.0) for a in target.areas}
    for i in interests:
        for area, w in target.interests[i].items():
            likes[area] += w
    target.shape_likes(role, likes, rng)
    # Everybody's own mix of slips, each kind more or less typical of them.
    habits = {k: round(w * rng.lognormvariate(0, 0.8), 3) for k, w in cfg['mistakes'].items()}
    first, last = rng.choice(FIRST), rng.choice(LAST)
    return Person(
        number=number,
        username=f'{first.lower()}.{last.lower()}.{number}',
        name=f'{first} {last}',
        role=role,
        experience=experience,
        interests=interests,
        skill=round(skill, 3),
        patience=round(clamp(rng.gauss(0.5 + 0.1 * (skill - 0.5), 0.2)), 3),
        attention=round(attention, 3),
        curiosity=round(clamp(rng.gauss(0.45, 0.2)), 3),
        caution=round(caution, 3),
        persistence=round(clamp(rng.gauss(0.55, 0.2)), 3),
        typing_cpm=int(max(40, rng.gauss(90 + 220 * skill, 40))),
        error_rate=round(clamp(0.30 - 0.20 * skill - 0.08 * caution - 0.05 * attention + rng.gauss(0, 0.03), 0.01, 0.45), 3),
        habits=habits,
        likes={k: round(v, 3) for k, v in likes.items()},
        navigation=rng.choices(['menu', 'links', 'search'], [3, 1 + skill, 0.5 + 2 * skill])[0],
        device=rng.choices(['phone', 'tablet', 'laptop', 'desktop'], [4, 1, 3, 2])[0],
        theme=rng.choice(['light', 'dark']),
        sessions=rng.randint(*cfg['sessions_per_person']),
        session_minutes=round(min(cfg['session_minutes'][1], max(cfg['session_minutes'][0], rng.lognormvariate(1.8, 0.6))), 1),
        arrives=rng.random(),
        limited=target.limited(role, rng),
    )


def make_people(cfg: dict, seed: int, target) -> list[Person]:
    people = [make_person(i, cfg, seed, target) for i in range(cfg['people'])]
    rng = random.Random(f'{seed}/circle')
    n = len(people)
    for p in people:
        p.friends = sorted(rng.sample([i for i in range(max(0, p.number - 10), min(n, p.number + 11)) if i != p.number], min(3, n - 1)))
    if cfg['browser_people'] and cfg['browsers'] and getattr(target, 'web', True):
        # Spread over roles and experience: a random sample does that.
        for i in rng.sample(range(n), min(n, cfg['browser_people'])):
            people[i].browser = True
    if cfg.get('android_people') and getattr(target, 'android', None):
        # Afterwards, so that the same seed gives the same people as before.
        rest = [p.number for p in people if not p.browser]
        for i in rng.sample(rest, min(len(rest), cfg['android_people'])):
            people[i].android = True
            if people[i].device not in ('phone', 'tablet'):
                people[i].device = 'phone'
    return people


def spread(people: list[Person]) -> dict:
    """What the crowd looks like, for the report."""
    def count(key):
        out: dict = {}
        for p in people:
            out[key(p)] = out.get(key(p), 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    def numbers(key):
        v = sorted(key(p) for p in people)
        return {'lowest': v[0], 'middle': v[len(v) // 2], 'highest': v[-1]}
    return {
        'people': len(people),
        'role': count(lambda p: p.role),
        'experience': count(lambda p: p.experience),
        'device': count(lambda p: p.device),
        'navigation': count(lambda p: p.navigation),
        'limited to a part of the app': sum(p.limited for p in people),
        'in a browser': sum(p.browser for p in people),
        'on Android': sum(p.android for p in people),
        'different personalities': len({(p.skill, p.patience, p.attention, p.typing_cpm, p.error_rate) for p in people}),
        'typing (characters a minute)': numbers(lambda p: p.typing_cpm),
        'chance of a slip per step': numbers(lambda p: p.error_rate),
        'patience': numbers(lambda p: p.patience),
    }
