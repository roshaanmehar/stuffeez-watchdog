-- 003: keep, rather than refuse, a WhatsApp webhook whose signature does not
-- verify, while WA_SIGNATURE_MODE=quarantine.
--
-- Why: the history import is sent once. Until a real YCloud request has been
-- seen to verify, a mismatch in how the signature is computed would refuse the
-- import and YCloud would give up after a few hours. A quarantined event is
-- stored with its exact bytes and signature header and is never processed; once
-- the check is fixed it can be verified again and set to 'pending'.

alter table raw_events drop constraint raw_events_status_check;
alter table raw_events add constraint raw_events_status_check
    check (status in ('pending', 'done', 'failed', 'quarantined'));

-- The body exactly as received and the signature-bearing headers. Only kept for
-- quarantined events (a parsed jsonb body cannot be re-verified: the HMAC is
-- over the bytes). Cleared by the retention sweep with the rest of the row.
alter table raw_events add column body_text text;
alter table raw_events add column signature_headers jsonb;
