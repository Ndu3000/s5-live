-- Inputs for the re-timing prototype (planning/retime.py), from the last six weeks of weekdays in the departure log.
-- Called every Saturday by .github/workflows/retime.yml with the public key. Totals and medians only: no bus numbers,
-- rides, people or places.
-- fleet: median buses in service per half hour (minutes after midnight). run: [median, 80th percentile] trip minutes by
-- hour. today: [average wait in minutes, departures per day] in each peak.
create or replace function public.s5_retime_inputs() returns jsonb
language sql stable security definer set search_path = public as $$
with t as (
  select day, dir, bus_id, departed_at as dep, departed_at at time zone 'Africa/Johannesburg' as local_dep,
    coalesce(sandton_at, monte_arrived_at, departed_at + interval '40 minutes') as arr
  from public.s5_departure_history
  where departed_at is not null and day >= current_date - 42 and day < current_date and extract(isodow from day) < 6
), g as (
  select *, case when dep - lag(arr) over (partition by day, bus_id order by dep) <= interval '45 minutes' then 0 else 1 end as fresh from t
), s as (select *, sum(fresh) over (partition by day, bus_id order by dep) as spell from g
), spells as (select day, bus_id, min(dep) as a, max(arr) as b from s group by day, bus_id, spell
), days as (select distinct day from t
), fleet as (
  select m, percentile_cont(0.5) within group (order by n) as med from (
    select d.day, m, count(sp.bus_id) as n from days d cross join generate_series(300, 1230, 30) m
    left join spells sp on sp.day = d.day and ((d.day + make_interval(mins => m + 15)) at time zone 'Africa/Johannesburg') between sp.a and sp.b
    group by d.day, m) x group by m
), run as (
  select dir, extract(hour from local_dep)::int as h, count(*) as n,
    round(percentile_cont(0.5) within group (order by extract(epoch from arr - dep) / 60)::numeric) as med,
    round(percentile_cont(0.8) within group (order by extract(epoch from arr - dep) / 60)::numeric) as p80
  from t where arr - dep between interval '12 minutes' and interval '100 minutes' group by 1, 2 having count(*) >= 10
), gaps as (
  select dir, extract(hour from local_dep)::int as h, extract(epoch from dep - lag(dep) over (partition by day, dir order by dep)) / 60 as gap from t
), wait as (
  select dir, case when h between 6 and 8 then 'am' else 'pm' end as peak, round((sum(gap * gap) / (2 * sum(gap)))::numeric, 1) as wait
  from gaps where gap < 90 and (h between 6 and 8 or h between 15 and 18) group by 1, 2
), trips as (
  select dir, case when extract(hour from local_dep) between 6 and 8 then 'am' else 'pm' end as peak, round(count(*)::numeric / (select count(*) from days), 1) as trips
  from t where extract(hour from local_dep) between 6 and 8 or extract(hour from local_dep) between 15 and 18 group by 1, 2
)
select jsonb_build_object(
  'period', (select 'weekdays, ' || to_char(min(day), 'FMDD FMMonth') || ' to ' || to_char(max(day), 'FMDD FMMonth YYYY') from days),
  'days', (select count(*) from days),
  'fleet', (select jsonb_object_agg(m, med) from fleet),
  'run', (select jsonb_object_agg(dir, x) from (select dir, jsonb_object_agg(h, jsonb_build_array(med, p80)) x from run group by dir) r),
  'today', (select jsonb_object_agg(dir || ' ' || peak, jsonb_build_array(wait, trips)) from wait join trips using (dir, peak)))
$$;
revoke all on function public.s5_retime_inputs() from public;
grant execute on function public.s5_retime_inputs() to anon, authenticated;
