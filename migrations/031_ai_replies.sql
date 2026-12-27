-- 031: AI replies (chatwatch/replies/).
--
-- ai_runs: one row per customer turn the AI looked at (the burst of messages
-- that ended with turn_at), whether it sent anything or not: what kind of
-- message it was, what the AI did, the reply, and what it cost. Unique per
-- (chat, turn), which is also the claim that stops two runs answering the
-- same turn. Trial runs (nothing sent) are kept the same way, with a rating
-- a manager can give.
--
-- ai_chat_state: per chat, when the AI handed it to staff and when staff
-- marked it done (back to the AI). A chat is "with staff", and the AI stays
-- out of it, from a hand-over or a staff reply until it is marked done or the
-- staff hold (8 hours by default) runs out.
--
-- reply_clock: when the next AI reply is due (a customer stopped typing
-- 30 seconds ago). Like 012's alert clock, the database checks it every
-- 10 seconds and calls the app only when one is due (POST /api/cron/replies),
-- with the address and secret 012 keeps in Vault: the alert URL with
-- /api/cron/alerts replaced by /api/cron/replies, and the same secret. Until
-- those exist, Vercel's minute tick runs the replies (30 to 90 seconds).

create table ai_runs (
    id              bigint generated always as identity primary key,
    conversation_id bigint      not null references conversations (id) on delete cascade,
    channel         text        not null check (channel in ('whatsapp', 'instagram')),
    turn_at         timestamptz not null,  -- the customer's last message in the turn
    mode            text        not null check (mode in ('trial', 'live')),
    created_at      timestamptz not null default now(),
    finished_at     timestamptz,
    category        text,  -- greeting, question, closing, collaboration, complaint, human, media, spam
    language        text,  -- english, roman_urdu, urdu
    action          text,  -- reply, greet, close, handover, quiet, skip, superseded, budget, error
    reply_text      text,
    reason          text,
    send_status     text check (send_status in ('sent', 'trial', 'failed', 'none')),
    send_error      text,
    sent_external_id text,
    classify_model  text,
    reply_model     text,
    tokens_in       integer     not null default 0,
    tokens_cached   integer     not null default 0,
    tokens_out      integer     not null default 0,
    ai_usd          numeric(12, 6) not null default 0,
    send_usd        numeric(12, 6) not null default 0,
    rating          text check (rating in ('good', 'bad')),
    rated_by        text,
    rated_at        timestamptz,
    unique (conversation_id, turn_at)
);
create index ai_runs_created_idx on ai_runs (created_at);

create table ai_chat_state (
    conversation_id bigint primary key references conversations (id) on delete cascade,
    handover_at     timestamptz,  -- the AI handed the chat to staff
    done_at         timestamptz,  -- staff marked it done: back to the AI
    done_by         text,
    updated_at      timestamptz not null default now()
);

create table reply_clock (
    id         boolean     primary key default true check (id),  -- one row
    due_at     timestamptz,                                      -- next reply due; null: none
    poked_at   timestamptz,
    updated_at timestamptz not null default now()
);
insert into reply_clock (id) values (true);

alter table ai_runs enable row level security;
alter table ai_chat_state enable row level security;
alter table reply_clock enable row level security;

create function chatwatch_reply_due() returns boolean
language sql stable set search_path = '' as $$
    select coalesce((
        select c.due_at <= now()
           and (c.poked_at is null or c.poked_at < c.due_at or c.poked_at < now() - interval '30 seconds')
        from public.reply_clock c where c.id
    ), false)
$$;

create function chatwatch_poke_replies() returns void
language plpgsql set search_path = '' as $$
declare
    target text;
    secret text;
begin
    if not public.chatwatch_reply_due()
       or to_regclass('vault.decrypted_secrets') is null
       or to_regnamespace('net') is null then
        return;
    end if;
    select replace(decrypted_secret, '/api/cron/alerts', '/api/cron/replies') into target
      from vault.decrypted_secrets where name = 'chatwatch_alerts_url';
    select decrypted_secret into secret from vault.decrypted_secrets where name = 'chatwatch_alerts_secret';
    if target is null or secret is null or target not like '%/api/cron/replies' then
        return;
    end if;
    update public.reply_clock set poked_at = now() where id;
    perform net.http_post(
        url := target,
        body := '{}'::jsonb,
        headers := jsonb_build_object('Content-Type', 'application/json', 'Authorization', 'Bearer ' || secret),
        timeout_milliseconds := 25000
    );
end
$$;

revoke all on function chatwatch_reply_due() from public;
revoke all on function chatwatch_poke_replies() from public;
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        execute 'revoke all on function chatwatch_reply_due() from anon';
        execute 'revoke all on function chatwatch_poke_replies() from anon';
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        execute 'revoke all on function chatwatch_reply_due() from authenticated';
        execute 'revoke all on function chatwatch_poke_replies() from authenticated';
    end if;
end
$$;

do $$
begin
    if exists (select 1 from pg_extension where extname = 'pg_cron')
       and exists (select 1 from pg_extension where extname = 'pg_net') then
        perform cron.schedule('chatwatch-reply-clock', '10 seconds', 'select public.chatwatch_poke_replies()');
    end if;
end
$$;
