-- 011: how fast each alert reached each phone.
--
-- One row per phone per alert (alert_deliveries), written by the push sender
-- with what the push service said and how long it took; and what the phone
-- reported back (alert_receipts): when the notification was shown, and when
-- somebody tapped it. The two are joined by a random key the notification
-- carries, signed, so a receipt needs no sign-in and cannot be made up.
--
-- Receipts are their own insert-only table, with no foreign key, because a
-- phone can answer before the tick that sent the alert has committed its
-- delivery rows: an update or a key check would miss or wait for them.
-- Both go with the alerts they measure, after MESSAGE_RETENTION_DAYS.

create table alert_deliveries (
    id              bigint generated always as identity primary key,
    delivery_key    text        not null unique,
    kind            text        not null,   -- staff, manager, summary, silence, account, test
    conversation_id bigint,                 -- the chat an alert was about (none for a summary)
    clerk_user_id   text        not null,
    subscription_id bigint      references push_subscriptions (id) on delete set null,
    device          text,                   -- "Android, Chrome": from the browser, for the Speed view
    sent_at         timestamptz not null,   -- the server's clock when the push request went out
    push_ms         integer,                -- how long the push service took to take it
    push_status     integer,                -- its HTTP status (201 = accepted)
    error           text                    -- why it was not accepted, if it was not
);
create index alert_deliveries_conversation_idx on alert_deliveries (conversation_id, sent_at);
create index alert_deliveries_sent_idx on alert_deliveries (sent_at);

create table alert_receipts (
    id           bigint generated always as identity primary key,
    delivery_key text        not null,
    -- shown; not_shown (it reached the phone, which refused to show it:
    -- notifications are off for the site); tapped
    event        text        not null check (event in ('shown', 'not_shown', 'tapped')),
    action       text,                      -- tapped: ack (On it), open (Show chat) or the alert itself
    phone_at     timestamptz,               -- the phone's own clock, which may be off
    received_at  timestamptz not null default now(),  -- ours: the timings use this one
    unique (delivery_key, event)
);

alter table alert_deliveries enable row level security;
alter table alert_receipts enable row level security;
