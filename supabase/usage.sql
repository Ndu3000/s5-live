-- How many people use the app, counted without cookies or stored identifiers (as Plausible and Umami do).
--
-- Each request to public.s5_hit turns the visitor's network address and browser into a code with a random value that
-- changes every day, and counts the event under that code. The address is never stored; the day's random value is
-- deleted the next night, after which a code can't be traced back or linked to another day. So the counts say how
-- many different devices used the app on a day, and what they used, never who, and nothing across days.
-- A device its owner has marked as theirs (#me=1 once on the page) is flagged `me`, so the owner's own use can be
-- told apart. The app skips counting when the browser asks not to be tracked or Settings turns it off.
-- Owner-only report: select * from public.s5_usage_report();

create table if not exists public.s5_usage_salt (day date primary key, salt text not null);
create table if not exists public.s5_usage (
  day date not null,
  visitor text not null,          -- 16 hex characters from the day's random value, address and browser
  event text not null,            -- open, view_route, view_timetable, view_plan, ride_start, ride_confirm, alert_set
  n int not null default 1,
  platform text,                  -- iPhone, Android, computer, other
  browser text,                   -- Safari, Chrome, Firefox, Edge, Samsung, other
  me boolean not null default false,
  first_at timestamptz not null default now(),
  last_at timestamptz not null default now(),
  primary key (day, visitor, event)
);
alter table public.s5_usage_salt enable row level security;
alter table public.s5_usage enable row level security;
revoke all on public.s5_usage_salt, public.s5_usage from anon, authenticated;

create or replace function public.s5_hit(p_event text, p_me boolean default false)
returns void
language plpgsql security definer set search_path = public as $$
declare
  h json := coalesce(nullif(current_setting('request.headers', true), '')::json, '{}'::json);
  d date := (now() at time zone 'Africa/Johannesburg')::date;
  ip text := coalesce(h ->> 'cf-connecting-ip', h ->> 'x-real-ip', btrim(split_part(coalesce(h ->> 'x-forwarded-for', ''), ',', 1)), '');
  ua text := left(coalesce(h ->> 'user-agent', ''), 400);
  s text; v text;
begin
  if p_event is null or p_event !~ '^[a-z_]{1,32}$' then return; end if;
  insert into public.s5_usage_salt (day, salt) values (d, gen_random_uuid()::text || gen_random_uuid()::text) on conflict (day) do nothing;
  select salt into s from public.s5_usage_salt where day = d;
  v := left(md5(s || '|' || ip || '|' || ua), 16);
  insert into public.s5_usage (day, visitor, event, platform, browser, me)
  values (d, v, p_event,
    case when ua ~ 'iPhone|iPad' then 'iPhone' when ua ~ 'Android' then 'Android' when ua ~ 'Windows|Macintosh|X11|CrOS' then 'computer' else 'other' end,
    case when ua ~ 'CriOS' then 'Chrome' when ua ~ 'FxiOS|Firefox' then 'Firefox' when ua ~ 'EdgiOS|Edg/' then 'Edge'
         when ua ~ 'SamsungBrowser' then 'Samsung' when ua ~ 'Chrome' then 'Chrome' when ua ~ 'Safari' then 'Safari' else 'other' end,
    coalesce(p_me, false))
  on conflict (day, visitor, event) do update
    set n = least(public.s5_usage.n + 1, 10000), last_at = now(), me = public.s5_usage.me or excluded.me;
end $$;
revoke all on function public.s5_hit(text, boolean) from public;
grant execute on function public.s5_hit(text, boolean) to anon, authenticated;

-- Per day: devices other than the owner's, the owner's, and what the others used. Owner only.
create or replace function public.s5_usage_report(days int default 28)
returns table (day date, other_devices bigint, my_devices bigint, opens bigint, route_views bigint, timetable_views bigint,
  plan_views bigint, rides_started bigint, rides_confirmed bigint, alerts_set bigint, platforms text)
language sql stable security definer set search_path = public as $$
  with v as (
    select day, visitor, bool_or(me) as me, max(platform) as platform, max(browser) as browser from public.s5_usage
    where day > (now() at time zone 'Africa/Johannesburg')::date - least(greatest(days, 1), 400) group by day, visitor
  ), e as (
    select u.day, u.event, count(distinct u.visitor) as devices from public.s5_usage u
    join v on v.day = u.day and v.visitor = u.visitor and not v.me group by u.day, u.event
  )
  select v.day, count(*) filter (where not v.me), count(*) filter (where v.me),
    coalesce(max(e.devices) filter (where e.event = 'open'), 0), coalesce(max(e.devices) filter (where e.event = 'view_route'), 0),
    coalesce(max(e.devices) filter (where e.event = 'view_timetable'), 0), coalesce(max(e.devices) filter (where e.event = 'view_plan'), 0),
    coalesce(max(e.devices) filter (where e.event = 'ride_start'), 0), coalesce(max(e.devices) filter (where e.event = 'ride_confirm'), 0),
    coalesce(max(e.devices) filter (where e.event = 'alert_set'), 0),
    (select string_agg(x.k || ' ' || x.c, ', ' order by x.c desc) from (select platform || ' ' || browser as k, count(*) as c from v w
       where w.day = v.day and not w.me group by 1) x)
  from v left join e on e.day = v.day group by v.day order by v.day desc
$$;
revoke all on function public.s5_usage_report(int) from public, anon, authenticated;

-- Every night: the day's random value goes, so the day's codes can't be traced back; counts older than 13 months go.
create or replace function public.s5_usage_nightly() returns void
language plpgsql security definer set search_path = public as $$
begin
  delete from public.s5_usage_salt where day < (now() at time zone 'Africa/Johannesburg')::date;
  delete from public.s5_usage where day < (now() at time zone 'Africa/Johannesburg')::date - 400;
end $$;
revoke all on function public.s5_usage_nightly() from public, anon, authenticated;
select cron.schedule('s5-usage-nightly', '5 22 * * *', 'select public.s5_usage_nightly()');  -- 00:05 SAST
