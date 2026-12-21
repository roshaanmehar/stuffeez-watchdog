-- 005: the signed link YCloud puts on every photo, voice note, video and document.
-- It downloads the file without an API key (the signature is the permission), so
-- it is never sent to a browser: /api/media fetches it on the server.
alter table messages add column media_url text;
