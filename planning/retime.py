"""Prototype: re-time S5 departures for the buses actually seen on the road, with Google OR-Tools (CP-SAT).

Picks departure times from both terminals that keep the gaps between buses short and even, using no more buses than
the GPS log shows in service at each time of day. See README.md for what it assumes and leaves out.

    pip install -r requirements.txt
    python retime.py                    # compare the four scenarios (1 to 4 minutes)
    python retime.py --buses -1 --plan  # one bus short, and print its departures
"""
import argparse, datetime, json, math, pathlib
from ortools.sat.python import cp_model

STEP = 2                             # minutes between possible departure times
TIMES = range(300, 1241, STEP)       # 05:00 to 20:40, in minutes after midnight
TURNAROUND = 4                       # minutes at a terminal between trips
MIN_GAP, MAX_GAP = 6, 60             # minutes between buses in one direction
PEAKS = {'am': (360, 540), 'pm': (900, 1140)}
DIRS = {'toSandton': 'toMontecasino', 'toMontecasino': 'toSandton'}  # a trip, and the trip its bus can run next
MIDDAY = range(660, 811, 30)         # the GPS log has a hole around 12:00; assume the late-morning level instead

COLUMNS = ['plan', 'sandton_am', 'sandton_pm', 'monte_am', 'monte_pm', 'departures', 'gap_pct']  # in the --json file

DATA = json.loads((pathlib.Path(__file__).parent / 'inputs.json').read_text())


def fleet_at(t, extra):
    slot = t - t % 30
    seen = DATA['fleet'][str(slot)]
    return max(1, math.ceil(max(seen, DATA['fleet']['600']) if slot in MIDDAY else seen) + extra)


def busy_minutes(dir_, t, slow):
    """How long a trip keeps its bus: driving time for that hour plus the turnaround."""
    run = DATA['run'][dir_]
    hour = t // 60 if t // 60 not in (11, 12) else 10 if t < 720 else 13  # 11:00 has outliers, 12:00 no data
    hour = min(run, key=lambda h: abs(int(h) - hour))                      # the nearest hour with enough trips
    return math.ceil((run[hour][1 if slow else 0] + TURNAROUND) / STEP) * STEP


def solve(extra=0, slow=False, seconds=60):
    m = cp_model.CpModel()
    dep = {d: {t: m.new_bool_var(f'{d}@{t}') for t in TIMES} for d in DIRS}
    cost = []
    for d in DIRS:  # each direction's departures form one chain; a gap of g minutes costs g squared (total waiting)
        into, out = {t: [] for t in TIMES}, {t: [] for t in TIMES}
        for t in TIMES:
            for g in range(MIN_GAP, MAX_GAP + 1, STEP):
                if t + g in dep[d]:
                    link = m.new_bool_var('')
                    out[t].append(link); into[t + g].append(link); cost.append(g * g * link)
        first = {t: m.new_bool_var('') for t in TIMES if t <= 390}
        last = {t: m.new_bool_var('') for t in TIMES if t >= 1180}
        m.add_exactly_one(first.values()); m.add_exactly_one(last.values())
        for t in TIMES:
            m.add(sum(into[t]) + first.get(t, 0) == dep[d][t])
            m.add(sum(out[t]) + last.get(t, 0) == dep[d][t])

    # Buses can't jump between terminals: a trip needs a bus that has arrived there, or one joining service. Joining
    # is only possible as often as the number of buses seen goes up, so a bus that leaves can't reappear elsewhere.
    ready = {(d, t): [] for d in DIRS for t in TIMES}
    for d, back in DIRS.items():
        for t in TIMES:
            if t + busy_minutes(d, t, slow) in dep[d]: ready[back, t + busy_minutes(d, t, slow)].append(dep[d][t])
    idle = {(d, t): m.new_int_var(0, 12, '') for d in DIRS for t in TIMES}
    join = {(d, t): m.new_int_var(0, 12, '') for d in DIRS for t in TIMES}
    leave = {(d, t): m.new_int_var(0, 12, '') for d in DIRS for t in TIMES}
    in_service = {t: m.new_int_var(0, fleet_at(t, extra), '') for t in TIMES}  # driving or waiting at a terminal
    unused = {t: m.new_int_var(0, 40, '') for t in TIMES}                      # rises in the fleet not yet used to join
    for t in TIMES:
        first_step, before = t == TIMES[0], t - STEP
        rise = max(0, fleet_at(t, extra) - (0 if first_step else fleet_at(before, extra)))
        joined, left = sum(join[d, t] for d in DIRS), sum(leave[d, t] for d in DIRS)
        m.add(in_service[t] == (0 if first_step else in_service[before]) + joined - left)
        m.add(unused[t] == (0 if first_step else unused[before]) + rise - joined)
        for d in DIRS:
            m.add(idle[d, t] == (0 if first_step else idle[d, before]) + sum(ready[d, t]) + join[d, t] - leave[d, t] - dep[d][t])

    m.minimize(sum(cost))
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = seconds
    s.parameters.num_workers = 8  # with fewer, CP-SAT drops the workers that prove how good a plan is
    s.parameters.relative_gap_limit = 0.02
    s.parameters.random_seed = 5
    status = s.solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise SystemExit(f'No plan found in {seconds} s ({s.status_name(status)}); try --seconds {seconds * 3}')
    plan = {d: [t for t in TIMES if s.value(dep[d][t])] for d in DIRS}
    check(plan, extra, slow)
    return plan, 1 - s.best_objective_bound / s.objective_value


def check(plan, extra, slow):
    """Replay the plan bus by bus, without the solver: enough buses at every departure, never too many in use."""
    trips = sorted((t, d) for d in DIRS for t in plan[d])
    waiting, used = {d: [] for d in DIRS}, 0
    for t, d in trips:
        here = [a for a in waiting[d] if a <= t]
        if here: waiting[d].remove(min(here))
        else: used += 1
        waiting[DIRS[d]].append(t + busy_minutes(d, t, slow))
        out = sum(u <= t < u + busy_minutes(e, u, slow) for u, e in trips)
        assert out <= fleet_at(t, extra), f'{out} buses out at {clock(t)}, {fleet_at(t, extra)} available'
    rises = sum(max(0, fleet_at(t, extra) - (fleet_at(t - STEP, extra) if t > TIMES[0] else 0)) for t in TIMES)
    assert used <= rises, f'{used} buses had to join service, {rises} did'


def peak(times, lo, hi):
    """Average wait for someone who turns up at random, and the number of departures."""
    gaps = [b - a for a, b in zip(times, times[1:]) if lo <= b < hi]
    return sum(g * g for g in gaps) / (2 * sum(gaps)), sum(lo <= t < hi for t in times)


def clock(t): return f'{t // 60:02d}:{t % 60:02d}'


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--buses', type=int, help='buses more or fewer than seen, e.g. -1 (default: compare scenarios)')
    p.add_argument('--slow-day', action='store_true', help='plan for a slow day: 4 trips in 5 are at least this fast')
    p.add_argument('--seconds', type=int, default=60, help='time limit for each scenario')
    p.add_argument('--plan', action='store_true', help='print the departure times')
    p.add_argument('--json', help='also save the results to this file; stops if a plan is not reliable')
    a = p.parse_args()
    if a.buses is None and not a.slow_day:
        runs = [('Same buses', 0, False), ('Same buses, slow day', 0, True), ('One bus fewer', -1, False), ('One bus more', 1, False)]
    else:
        runs = [(f'{a.buses or 0:+d} buses' + (', slow day' if a.slow_day else ''), a.buses or 0, a.slow_day)]

    cols = [(d, k) for d in DIRS for k in PEAKS]
    print(f'Average wait in minutes (departures), {DATA["period"]}. "gap" is how far the plan could be from the best one.\n')
    print(f'{"":21}' + ''.join(f'{d + " " + k:>20}' for d, k in cols) + f'{"both peaks":>12}{"gap":>7}')
    today = [DATA['today'][f'{d} {k}'] for d, k in cols]
    print(f'{"Today":21}' + ''.join(f'{f"{w:.1f} ({n:.1f})":>20}' for w, n in today) + f'{sum(n for _, n in today):>12.1f}')
    rows = [dict(zip(COLUMNS, ['Actual', *(w for w, _ in today), round(sum(n for _, n in today)), None]))]
    for name, extra, slow in runs:
        plan, gap = solve(extra, slow, a.seconds)
        got = [peak(plan[d], *PEAKS[k]) for d, k in cols]
        print(f'{name:21}' + ''.join(f'{f"{w:.1f} ({n})":>20}' for w, n in got) + f'{sum(n for _, n in got):>12}{gap:>7.1%}' + ('  not reliable: raise --seconds' if gap > 0.05 else ''), flush=True)
        rows.append(dict(zip(COLUMNS, [name, *(round(w, 1) for w, _ in got), sum(n for _, n in got), round(100 * gap, 1)])))
        if a.json and gap > 0.05: raise SystemExit(f'{name}: could be {gap:.0%} from the best plan, so nothing was saved; raise --seconds')
        if a.plan:
            for d in DIRS: print(f'  {d}: ' + ' '.join(map(clock, plan[d])))
    if a.json:
        out = {'ran': datetime.date.today().isoformat(), 'period': DATA['period'], 'days': DATA['days'], 'rows': rows}
        pathlib.Path(a.json).write_text(json.dumps(out, indent=1) + '\n')


if __name__ == '__main__':
    main()
