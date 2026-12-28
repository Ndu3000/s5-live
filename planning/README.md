# Re-timing prototype

What if the S5 timetable were planned around the buses that are actually on the road? `retime.py` uses Google's
[OR-Tools](https://github.com/google/or-tools) (CP-SAT, Apache-2.0) to pick departure times from both terminals that keep
the gaps between buses short and even, with no more buses in service than the GPS log shows at each time of day.

It is a planning experiment. The app doesn't use it, and it is not a Gautrain timetable.

```
pip install -r requirements.txt
python retime.py                    # compare four scenarios (1 to 4 minutes)
python retime.py --buses -1 --plan  # one bus short, and print its departures
```

## First result

Average minutes waited at a terminal by someone who turns up at random, and departures in the peak (06:00-09:00 and
15:00-19:00). Weekdays, 26 October to 9 December 2026. Runs vary by a few tenths; each plan is within 2% of the best possible.

| | To Sandton, am | To Sandton, pm | To Montecasino, am | To Montecasino, pm | Peak departures |
|---|---|---|---|---|---|
| Today (GPS log) | 9.8 | 13.5 | 11.5 | 13.0 | 45 |
| Same buses, re-timed | 8.4 | 9.0 | 8.9 | 9.5 | 45 |
| Same buses, slow day | 10.2 | 10.3 | 9.5 | 11.1 | 40 |
| One bus fewer | 10.5 | 11.9 | 11.6 | 12.3 | 35 |
| One bus more | 6.9 | 7.8 | 7.5 | 7.6 | 54 |

With the same buses and as many trips as now, the gain comes from even spacing.

## What it assumes

- **The fleet is what GPS shows**: the median number of buses in service in each half hour (a trip, or up to 45 minutes
  between trips), half buses rounded up. Buses the log misses aren't counted. *Confirm this with the operator first:
  everything else rests on it.*
- Trips take the median time for their hour; "slow day" uses the 80th percentile. A real day mixes the two, so real
  gaps would be less even than planned.
- 4 minutes at each terminal between trips. A bus can join service at either terminal when the fleet grows.
- The log has a hole around 12:00, so 11:00 to 13:30 assumes the late-morning fleet and neighbouring hours' trip times.
- Left out: driver shifts and breaks, depot trips, train connections, passenger numbers, stops along the way.

`check()` replays every plan without the solver: a bus for each departure, and never more in use than available.

## Files

- `inputs.json`: fleet, trip times and today's waits over the last six weeks. Aggregates only: no bus numbers, people or places.
- `results.json`: the latest results, one row per plan.
- `../supabase/retime-inputs.sql`: the database function that works the inputs out from the departure log.
- `../.github/workflows/retime.yml`: refreshes both files every Saturday. If a plan could be more than 5% from the best
  one, the run fails and the last results stay.
