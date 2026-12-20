-- 001_init: the watchdog's whole schema as first built.
--
-- Applied once by `python -m chatwatch.migrate` and recorded in
-- schema_migrations. Never edit this file after it has run anywhere that
-- matters; a correction is a new numbered file.

-- Every webhook body exactly as it arrived (parsed to jsonb), and the job queue
-- the worker drains. The web process only ever inserts here and answers 200;
-- everything slow happens in the worker. `body` is emptied by the retention
-- sweep after RAW_EVENT_RETENTION_DAYS because it holds message text.
create table raw_events (
    id            bigint generated always as identity primary key,
    channel       text        not null check (channel in ('whatsapp', 'instagram')),
    provider      text        not null,
    received_at   timestamptz not null default now(),
    body          jsonb,
    status        text        not null default 'pending' check (status in ('pending', 'done', 'failed')),
    attempts      integer     not null default 0,
    available_at  timestamptz not null default now(),
    last_error    text,
    processed_at  timestamptz,
    summary       jsonb
);
create index raw_events_queue_idx on raw_events (available_at, id) where status = 'pending';
create index raw_events_received_idx on raw_events (received_at);

-- One row per customer per inbox. `state`, `waiting_since` and the last_* columns
-- are a cache of what `waits` says, rewritten by the worker after every change.
create table conversations (
    id               bigint generated always as identity primary key,
    channel          text        not null check (channel in ('whatsapp', 'instagram')),
    business_id      text        not null,
    customer_id      text        not null,
    customer_name    text,
    customer_phone   text,
    state            text        not null default 'idle' check (state in ('idle', 'waiting', 'answered')),
    waiting_since    timestamptz,
    waiting_origin   text,
    last_inbound_at  timestamptz,
    last_outbound_at timestamptz,
    last_message_at  timestamptz,
    created_at       timestamptz not null default now(),
    updated_at       timestamptz not null default now(),
    unique (channel, business_id, customer_id),
    check ((state = 'waiting') = (waiting_since is not null))
);
create index conversations_waiting_idx on conversations (waiting_since) where state = 'waiting';

-- Every message either side sent. The unique key is what makes a webhook
-- delivered twice, or a message seen both live and in the history import,
-- count once. `text` is null when STORE_MESSAGE_TEXT is off and is emptied
-- after MESSAGE_TEXT_RETENTION_DAYS.
create table messages (
    id              bigint generated always as identity primary key,
    conversation_id bigint      not null references conversations (id) on delete cascade,
    channel         text        not null,
    external_id     text        not null,
    direction       text        not null check (direction in ('in', 'out')),
    sent_at         timestamptz not null,
    msg_type        text        not null,
    text            text,
    -- Kept for the later phases (voice-note transcription, sentiment by
    -- thread): the provider's media id and type, and the message replied to.
    -- The media itself is not downloaded in phase 1.
    media_id        text,
    media_mime      text,
    reply_to_id     text,
    -- 'app' for staff replies seen as echoes; 'api' is reserved for phase 2.
    sent_via        text        check (sent_via in ('app', 'api')),
    origin          text        not null check (origin in ('live', 'history')),
    raw_event_id    bigint      references raw_events (id) on delete set null,
    received_at     timestamptz not null default now(),
    unique (channel, external_id)
);
create index messages_conversation_idx on messages (conversation_id, sent_at);
create index messages_raw_event_idx on messages (raw_event_id);
create index messages_sent_idx on messages (sent_at);

-- Wait episodes, derived from `messages` by chatwatch.waits.derive_waits and
-- rewritten whole for a conversation whenever one of its messages arrives.
-- Never edited by hand: rebuild with `python -m chatwatch.recompute`.
create table waits (
    id                        bigint generated always as identity primary key,
    conversation_id           bigint      not null references conversations (id) on delete cascade,
    channel                   text        not null,
    started_at                timestamptz not null,
    first_message_id          text        not null,
    origin                    text        not null,
    inbound_count             integer     not null,
    answered_at               timestamptz,
    answer_message_id         text,
    answer_type               text,
    response_seconds          integer,
    business_response_seconds integer,
    out_of_hours              boolean     not null,
    unique (conversation_id, first_message_id)
);
create index waits_started_idx on waits (started_at);
create index waits_open_idx on waits (conversation_id) where answered_at is null;

-- Names the shop saved in the phone's address book (WhatsApp contact sync) and
-- Instagram usernames looked up once. Preferred over profile names in alerts,
-- because it is the name staff will search for in the app.
create table contacts (
    channel      text        not null,
    customer_id  text        not null,
    display_name text,
    phone        text,
    source       text        not null,
    updated_at   timestamptz not null default now(),
    primary key (channel, customer_id)
);

-- Every name a WhatsApp customer has been seen under, pointing at the one key
-- their conversation uses. Coexistence payloads carry a business-scoped user
-- id (BSUID, "u:US.1349...") and usually the phone number, but Meta leaves the
-- number out once a customer adopts a username; without this a customer's
-- messages would split across two conversations and every one of their
-- replies would look like an unanswered chat.
create table identity_links (
    channel     text        not null,
    alias       text        not null,
    customer_id text        not null,
    seen_at     timestamptz not null default now(),
    primary key (channel, alias)
);

-- Small values the worker must keep between restarts: the refreshed
-- Instagram token, the Instagram poller's high-water mark.
create table kv (
    key        text primary key,
    value      text not null,
    updated_at timestamptz not null default now()
);

-- Alerts that were delivered. Staff and manager alerts are de-duplicated in
-- code by (conversation, kind, sent after the wait began) — see chatwatch.sla;
-- the summary, silence and account alerts by `dedupe_key`.
create table alerts (
    id              bigint generated always as identity primary key,
    kind            text        not null check (kind in ('staff', 'manager', 'summary', 'silence', 'account')),
    conversation_id bigint      references conversations (id) on delete cascade,
    wait_started_at timestamptz,
    dedupe_key      text        unique,
    sent_at         timestamptz not null default now(),
    recipients      integer     not null default 0
);
create index alerts_conversation_idx on alerts (conversation_id, kind, sent_at);

-- Lifecycle events: the number disconnected from the API, history sync
-- progress or refusal. Urgent ones are sent to the manager once.
create table account_events (
    id           bigint generated always as identity primary key,
    channel      text        not null,
    business_id  text,
    kind         text        not null,
    urgent       boolean     not null default false,
    detail       jsonb       not null default '{}'::jsonb,
    occurred_at  timestamptz,
    received_at  timestamptz not null default now(),
    raw_event_id bigint      references raw_events (id) on delete set null
);
create index account_events_raw_event_idx on account_events (raw_event_id);
create index account_events_received_idx on account_events (received_at);

-- The worker writes here every loop; /healthz reads it.
create table worker_heartbeat (
    name    text primary key,
    beat_at timestamptz not null
);
