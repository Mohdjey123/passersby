"""Runs the simulation: who comes when, how many at once, and what each person
does between signing in and leaving."""
from __future__ import annotations

import asyncio
import json
import random
import shutil
import time
import traceback
from pathlib import Path

from . import android, browser, goals, report
from .config import RUNNING
from .hands import Blocked, GaveUp
from .issues import Issues
from .people import Person, make_people, spread
from .record import Recorder
from .target import Target, World


async def sit_down(world: World, person: Person, number: int) -> dict:
    """One sitting over the API, from signing in to leaving."""
    rec, memory = world.rec, world.memories[person.number]
    s = world.sitting(person, number)
    outcome, why, started = 'completed', '', time.time()
    reached = 0
    rec.session_started()
    try:
        async with s:
            await s.sign_in()
            await s.arrive()
            try:
                while s.sim_seconds < s.budget:
                    g = goals.choose(s, world.target)
                    s.goal = g.name
                    s.mood.known = min(1.0, memory.known.get(g.name, 0) / 4)
                    try:
                        await s.think(g.hard)
                        await s.work(g)
                        rec.goal(g.name, 'returned and done' if s.resumed else 'done')
                        memory.known[g.name] = memory.known.get(g.name, 0) + 1
                        s.done.append(g.name)
                        reached += 1
                        s.mood.please(0.15)
                    except GaveUp as e:
                        rec.goal(g.name, 'abandoned')
                        memory.unfinished = (memory.unfinished + [g.name])[-3:]
                        why = str(e)
                        if s.mood.fed_up or s.rng.random() < 0.3:
                            outcome = 'abandoned'
                            break
                    except Blocked as e:
                        rec.goal(g.name, 'blocked')
                        memory.disliked[g.name] = memory.disliked.get(g.name, 0) + 1
                        why = str(e)
                        if world.alive():
                            await s.after_trouble()
                        if s.rng.random() > person.persistence or not world.alive():
                            outcome = 'failed'
                            break
                # Before leaving, careful people look whether all is there.
                # The simulation looks always.
                s.goal = 'looking over everything'
                if world.alive():
                    await s.look_over_everything()
                if s.rng.random() < 0.3 + 0.4 * person.caution:
                    await s.sign_out()
            finally:
                await s.leave()
    except GaveUp as e:
        outcome, why = 'abandoned', str(e)
    except Blocked as e:
        outcome, why = 'failed', str(e)
    except Exception as e:  # noqa: BLE001
        # A mistake in the simulation, not in the app: shown separately.
        # A request the safety rules refuse (it was not sent) is one, too.
        outcome, why = 'simulation error', f'{type(e).__name__}: {e}'
        world.errors.append({'sitting': s.id, 'goal': s.goal, 'error': why, 'trace': ''.join(traceback.format_tb(e.__traceback__)[-3:]), 'last': list(s.steps)[-2:]})
    info = {
        'id': s.id, 'person': person.id, 'role': person.role, 'experience': person.experience, 'how': 'api', 'outcome': outcome, 'why': why[:200], 'goals reached': reached,
        'problems': s.trouble, 'slips': dict(s.mistakes.made), 'their minutes': round(s.sim_seconds / 60, 1), 'seconds': round(time.time() - started, 1), 'frustration': round(s.mood.frustration, 2),
    }
    rec.session_ended(info)
    return info


def timetable(people: list[Person], cfg: dict, seed: int) -> list[tuple[float, Person, int]]:
    """When everyone sits down: most within the ramp-up, later sittings
    spread out, and a share of people all at once at the rush hours."""
    rng = random.Random(f'{seed}/timetable')
    ramp = max(1.0, cfg['ramp_up_seconds'])
    span = max(ramp * 3, cfg['minimum_minutes'] * 60)
    rushes = [span * (i + 1) / (cfg['spikes'] + 1) for i in range(cfg['spikes'])]
    plan = []
    for p in people:
        at = p.arrives * ramp
        for n in range(1, p.sessions + 1):
            if n > 1:
                at += rng.uniform(1, span / max(1, p.sessions))
                if rushes and rng.random() < cfg['spike_share'] * 2:
                    at = max(at, rng.choice(rushes))
            plan.append((at, p, n))
    return sorted(plan, key=lambda x: (x[0], x[1].number, x[2]))


async def run_people(world: World, people: list[Person], plan=None):
    cfg, rec = world.cfg, world.rec
    gate = asyncio.Semaphore(cfg['concurrent'])
    locks = {p.number: asyncio.Lock() for p in people}
    plan = plan if plan is not None else timetable([p for p in people if not p.browser and not p.android and world.target.has_goals(p)], cfg, world.seed)
    start = time.time()

    async def visit(at, p, n):
        await asyncio.sleep(max(0, start + at - time.time()))
        # A person sits down again only after leaving.
        async with locks[p.number], gate:
            if world.alive():
                await sit_down(world, p, n)
    rec.phase = 'people are using the app'
    phones = [p for p in people if p.android] if getattr(world, 'devices', None) else []
    rec.planned = len(plan) + sum(p.browser for p in people) + len(phones)
    jobs = [asyncio.create_task(visit(*x)) for x in plan]
    if cfg['browsers'] and any(p.browser for p in people):
        jobs.append(asyncio.create_task(browser.run(world, [p for p in people if p.browser])))
    if phones:
        jobs.append(asyncio.create_task(android.run(world, phones)))
    try:
        await asyncio.gather(*jobs)
    except BaseException:
        for j in jobs:
            j.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        raise


async def simulate(target: Target, cfg: dict, final: Path, run: str, only: set[tuple[int, int]] | None = None, people: list[Person] | None = None, say=print, live=None) -> dict:
    """A whole run. `only` limits it to some sittings (a replay). The results
    are moved to `final` when it is over."""
    out = RUNNING / run
    out.mkdir(parents=True, exist_ok=True)
    seed = cfg['seed']
    target.load()
    everyone = people or make_people(cfg, seed, target)
    rec, issues = Recorder(out, run), Issues(out, run)
    world = target.world(cfg, seed, everyone, rec, issues, run)
    if only is not None:
        # Somebody with a phone sits at the phone only, not over the API as well.
        plan = sorted(((0.0, p, n) for p in everyone for (i, n) in only if i == p.number and not p.android), key=lambda x: (x[1].number, x[2]))
        # Accounts for those people and their friends are enough.
        needed = {i for i, _ in only} | {f for p in everyone for i, _ in only if i == p.number for f in p.friends}
        world.cast = [p for p in everyone if p.number in needed]
    else:
        plan, world.cast = None, everyone
    (out / 'people.json').write_text(json.dumps([p.to_dict() for p in everyone], ensure_ascii=False), encoding='utf-8')
    (out / 'config.json').write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    started = time.time()
    # Windows: asyncio complains about connections that were broken off on
    # purpose. Anything else is still shown.
    asyncio.get_running_loop().set_exception_handler(lambda loop, c: None if isinstance(c.get('exception'), ConnectionError) else loop.default_exception_handler(c))
    writer = asyncio.create_task(keep_writing(world, out, run, everyone)) if live is not False else None
    watcher = None
    ended = 'finished'
    try:
        await world.start(say)
        rec.started_people = time.time()
        watcher = asyncio.create_task(world.watch())
        say(f'{len(plan) if plan is not None else "everyone\'s"} sittings begin')
        t = time.time()
        progress = asyncio.create_task(tell(world, say))
        try:
            await run_people(world, [p for p in world.cast if only is None or any(i == p.number for i, _ in only)], plan)
        finally:
            progress.cancel()
            rec.people_seconds = time.time() - t
        rec.phase = 'checking what is left behind'
        say('checking what is left behind')
        await asyncio.sleep(3)
        report.memory_check(world)
        world.stopping = True
        await watcher
        checks = await world.final_checks()
    except (KeyboardInterrupt, asyncio.CancelledError):
        ended, checks = 'stopped early', {}
        say('stopped early: writing the report of what there is')
    except Exception as e:  # noqa: BLE001
        if not rec.planned:
            raise  # nobody came that far
        ended, checks = f'broke off: {type(e).__name__}: {e}', {}
        world.errors.append({'sitting': '', 'goal': 'the run itself', 'error': ended, 'trace': ''.join(traceback.format_tb(e.__traceback__)[-5:])})
        say(ended)
    finally:
        world.stop()
        if watcher:
            watcher.cancel()
        if writer:
            writer.cancel()
        rec.phase = 'done'
        if not cfg['keep_world']:
            world.clean_up()
    result = report.write(world, out, run, everyone, spread(everyone), checks, ended, time.time() - started)
    rec.close()
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(out, final, dirs_exist_ok=True)
    shutil.rmtree(out, ignore_errors=True)  # the dashboard may still read a file
    return result


async def keep_writing(world: World, out: Path, run: str, everyone):
    """The numbers the dashboard shows while the run is going."""
    while True:
        try:
            report.write_live(world, out, run, everyone)
        except Exception as e:  # noqa: BLE001
            world.errors.append({'sitting': '', 'goal': 'writing the live numbers', 'error': f'{type(e).__name__}: {e}', 'trace': ''})
        await asyncio.sleep(2)


async def tell(world: World, say):
    rec = world.rec
    while True:
        await asyncio.sleep(15)
        say(f'  {len(rec.sessions)}/{rec.planned} sittings over, {rec.active} people in the app, {rec.requests} requests, {len(world.issues.by_id)} different problems'
            + (f', {len(world.errors)} simulation errors' if world.errors else ''))
