-- 004: shop settings managers edit in the app, and "On it".
--
-- shop_settings: one row per setting (alert timings, opening hours, holidays,
-- whether notifications carry the message text). Environment variables are
-- the defaults; a row here overrides one. Read by chatwatch/shop_settings.py.
create table shop_settings (
    key        text primary key,
    value      jsonb       not null,
    updated_by text,
    updated_at timestamptz not null default now()
);

-- Somebody tapped "On it" for a waiting chat: the repeating alerts for that
-- wait stop for everybody, and the app shows who took it. An acknowledgement
-- counts for the wait that was open when it was made (acked_at >= the wait's
-- start), so a new question from the same customer alerts again.
create table acknowledgements (
    id              bigint generated always as identity primary key,
    conversation_id bigint      not null references conversations (id) on delete cascade,
    clerk_user_id   text        not null,
    acked_at        timestamptz not null default now()
);
create index acknowledgements_conversation_idx on acknowledgements (conversation_id, acked_at);

alter table shop_settings enable row level security;
alter table acknowledgements enable row level security;
