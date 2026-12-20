-- 002: who may use the staff app, where their notifications go, and closing
-- the tables to Supabase's Data API.

-- People who signed in to the staff app with their Clerk account (the same
-- account as the retail system). A first sign-in creates a 'pending' row;
-- a manager approves it in the app. The role here is the watchdog's own:
-- the retail system keeps roles in its database, not in Clerk.
create table staff (
    clerk_user_id text primary key,
    display_name  text,
    role          text        not null default 'staff' check (role in ('staff', 'manager')),
    status        text        not null default 'pending' check (status in ('pending', 'active', 'removed')),
    alerts        boolean     not null default true,
    first_seen_at timestamptz not null default now(),
    approved_by   text,
    approved_at   timestamptz
);

-- A browser's Web Push subscription. One person can have several phones.
-- A subscription the push service reports gone (404/410) is deleted.
create table push_subscriptions (
    id              bigint generated always as identity primary key,
    clerk_user_id   text        not null references staff (clerk_user_id) on delete cascade,
    endpoint        text        not null unique,
    p256dh          text        not null,
    auth            text        not null,
    user_agent      text,
    created_at      timestamptz not null default now(),
    last_success_at timestamptz,
    failures        integer     not null default 0
);
create index push_subscriptions_staff_idx on push_subscriptions (clerk_user_id);

-- Supabase publishes the public schema through its Data API to the `anon`
-- and `authenticated` roles, which anyone holding the project's publishable
-- key can use. Nothing here is meant for that API: the server connects as the
-- owner and the staff app talks only to the server. So every table has row
-- level security with no policies (no rows for those roles), and the grants
-- are revoked as well, now and for tables created later.
do $$
declare t record;
begin
    for t in select tablename from pg_tables where schemaname = 'public' loop
        execute format('alter table public.%I enable row level security', t.tablename);
    end loop;
end $$;

do $$
begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        execute 'revoke all on all tables in schema public from anon';
        execute 'revoke all on all sequences in schema public from anon';
        execute 'alter default privileges in schema public revoke all on tables from anon';
        execute 'alter default privileges in schema public revoke all on sequences from anon';
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        execute 'revoke all on all tables in schema public from authenticated';
        execute 'revoke all on all sequences in schema public from authenticated';
        execute 'alter default privileges in schema public revoke all on tables from authenticated';
        execute 'alter default privileges in schema public revoke all on sequences from authenticated';
    end if;
end $$;
