-- 010: keep Texnity's webhooks, unprocessed, until their shape is known.
--
-- Texnity (the shop number's WhatsApp coexistence partner) sends
-- message.received, message.sent, message.status_updated, message.failed and
-- chat.opened, but publishes neither the payload nor how it signs one. Until
-- real requests have been seen, chatwatch/texnity.py stores each one as a raw
-- event with status 'captured': the exact bytes (body_text), the parsed body
-- when it is JSON, the header names and any signature-like header values.
-- process_next only takes 'pending', so nothing captured is processed or
-- alerts; once a normaliser exists the captured rows can be set to 'pending'
-- and replayed. The retention sweep removes them with the other raw events.

alter table raw_events drop constraint raw_events_status_check;
alter table raw_events add constraint raw_events_status_check
    check (status in ('pending', 'done', 'failed', 'quarantined', 'captured'));

-- The event's own name (message.received ...), read from the body on arrival
-- so managers can see what is coming in without anybody reading a message.
alter table raw_events add column event_name text;

create index raw_events_captured_idx on raw_events (provider, received_at) where status = 'captured';
