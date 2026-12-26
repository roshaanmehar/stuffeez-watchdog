-- 012: the 10-second alert clock (chatwatch/fastclock.py).
--
-- The app writes down when the next alert is due; every 10 seconds pg_cron
-- reads that one row, and only when an alert is due does pg_net ask the app
-- to send (POST /api/cron/alerts). Vercel is called only when there is
-- something to send. Vercel's minute tick stays as the fallback.
--
-- The address and secret the database calls with live in Supabase Vault,
-- created once by hand outside the migrations (README, "The 10-second clock"):
--   select vault.create_secret('https://watch.stuffeez.pk/api/cron/alerts', 'chatwatch_alerts_url');
--   select vault.create_secret('<the ALERTS_POKE_SECRET value>', 'chatwatch_alerts_secret');
-- Until both exist the check runs and does nothing.
--
-- pg_cron and pg_net are Supabase extensions. A database without them (the
-- local Docker image) gets the table and functions but no schedule.

create table alert_clock (
    id         boolean     primary key default true check (id),  -- one row
    due_at     timestamptz,                                      -- next alert due; null: none
    poked_at   timestamptz,                                      -- when the database last asked the app
    updated_at timestamptz not null default now()
);
insert into alert_clock (id) values (true);
alter table alert_clock enable row level security;

-- Is an alert due that the app has not been asked about? Asked again after
-- 30 seconds if the time did not move (the call failed or Vercel was down).
create function chatwatch_alert_due() returns boolean
language sql stable set search_path = '' as $$
    select coalesce((
        select c.due_at <= now()
           and (c.poked_at is null or c.poked_at < c.due_at or c.poked_at < now() - interval '30 seconds')
        from public.alert_clock c where c.id
    ), false)
$$;

create function chatwatch_poke_alerts() returns void
language plpgsql set search_path = '' as $$
declare
    target text;
    secret text;
begin
    if not public.chatwatch_alert_due()
       or to_regclass('vault.decrypted_secrets') is null
       or to_regnamespace('net') is null then
        return;
    end if;
    select decrypted_secret into target from vault.decrypted_secrets where name = 'chatwatch_alerts_url';
    select decrypted_secret into secret from vault.decrypted_secrets where name = 'chatwatch_alerts_secret';
    if target is null or secret is null then
        return;
    end if;
    update public.alert_clock set poked_at = now() where id;
    -- Sent by pg_net's worker once this transaction commits.
    perform net.http_post(
        url := target,
        body := '{}'::jsonb,
        headers := jsonb_build_object('Content-Type', 'application/json', 'Authorization', 'Bearer ' || secret),
        timeout_milliseconds := 10000
    );
end
$$;

-- Not callable through Supabase's data API.
revoke all on function chatwatch_alert_due() from public;
revoke all on function chatwatch_poke_alerts() from public;
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        execute 'revoke all on function chatwatch_alert_due() from anon';
        execute 'revoke all on function chatwatch_poke_alerts() from anon';
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        execute 'revoke all on function chatwatch_alert_due() from authenticated';
        execute 'revoke all on function chatwatch_poke_alerts() from authenticated';
    end if;
end
$$;

-- The schedule, where the extensions exist. pg_cron keeps a row per run in
-- cron.job_run_details (8,640 a day here), so a second job prunes it daily.
do $$
begin
    if exists (select 1 from pg_available_extensions where name = 'pg_cron')
       and exists (select 1 from pg_available_extensions where name = 'pg_net') then
        create extension if not exists pg_net with schema extensions;
        create extension if not exists pg_cron;
        perform cron.schedule('chatwatch-alert-clock', '10 seconds', 'select public.chatwatch_poke_alerts()');
        perform cron.schedule('chatwatch-prune-cron-log', '17 3 * * *',
            $q$delete from cron.job_run_details where end_time < now() - interval '1 day'$q$);
    end if;
end
$$;
