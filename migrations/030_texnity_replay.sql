-- 030: read the Texnity message events kept before their shape was known.
--
-- Until 2026-12-27 every Texnity webhook was stored 'captured' and left alone
-- (010). The four message events are now normalised
-- (chatwatch/normalise/whatsapp_texnity.py), so the ones already kept are
-- queued like a webhook that just arrived; the next tick processes them.
-- Anything else Texnity sends stays captured.

update raw_events
   set status = 'pending', available_at = now()
 where provider = 'texnity'
   and status = 'captured'
   and body is not null
   and jsonb_typeof(body) = 'object'
   and event_name in ('message.received', 'message.sent', 'message.status_updated', 'message.failed');
