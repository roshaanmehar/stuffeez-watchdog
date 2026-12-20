# Research findings (checked 2026-12-20)

What was verified before building, with sources. **Contradictions with the brief
are marked ⚠.** Meta's developer pages now live under
`developers.facebook.com/documentation/...`; adding `.md` to any of those URLs
returns clean markdown, which is how the JSON below was copied. Below, `WA` =
`https://developers.facebook.com/documentation/business-messaging/whatsapp`.

## Summary of what changes the brief

| # | Brief said | Finding |
|---|---|---|
| 1 | YCloud echo/history forwarding UNVERIFIED | **Confirmed on the Free plan**: `whatsapp.smb.message.echoes`, `whatsapp.smb.history`, disconnect events, signed webhooks. Contact sync is **not** subscribable (legacy only). → YCloud becomes the first choice; 360dialog the fallback. |
| 2 | Phase 3: WhatsApp Calling API, "confirm whether coexistence numbers support it" | ⚠ **Not supported on coexistence numbers** (Meta's coexistence feature table and 360dialog both say so). The Calling API needs a number used with the Cloud API *instead of* the Business app. Calls answered on the phone produce no webhook, so **missed calls are invisible** to this system. |
| 3 | Instagram: Standard Access, no App Review for our own account | ⚠ **Probably not enough for DMs from the public.** Meta's pages contradict each other; field reports in 2025–26 say webhooks only arrive from people with a role on the app until Advanced Access for `instagram_business_manage_messages` is granted (App Review + Business Verification). Business Verification is required to publish the app at all. Plan for both; a Conversations API poll is built in as a safety net. |
| 4 | Echoes = "answered" | Echoes are documented only for `text, image, video, document, revoke, edit`. Voice notes and stickers from staff may produce **no echo** → a false "unanswered". Built: a **Handled** button on the dashboard. Staff replies from **WhatsApp for Windows** are never echoed (Windows is not a supported companion). |
| 5 | Customers keyed by phone number | ⚠ Since WhatsApp usernames, every coexistence webhook carries a business-scoped user id (BSUID, `user_id`), and **the phone number is left out** when the user has a username and hasn't exchanged messages with you in 30 days. Built: an identity table linking BSUID and number. |
| 6 | `account_update` (PARTNER_REMOVED) reaches us | It **cannot be overridden to our URL**; it goes to the provider's app. YCloud forwards it as `whatsapp.business_account.updated`; 360dialog's forwarding is UNKNOWN. Built: a **silence alarm** (no events for N open hours) as the backstop. |
| 7 | Pricing note (service messages charged from 1 Oct 2026, PK ≈ $0.015, 1,000 free) | **Confirmed.** Utility messages inside the service window became chargeable the same day. App-sent replies stay free; echoes are not billed. |
| 8 | Instagram API with Instagram Login | Still works, but Meta now labels it for "existing integrations" and recommends the new **Instagram API with Unified Login** (system-user token, business portfolio) for new ones; "new features are released only for this setup". No deprecation date found. |

## 1. YCloud

Source docs: `docs.ycloud.com` (pages dated 2026-09/10), `ycloud.com/pricing` (compare view).

- **Free plan**: $0, 1 team member, 2 channels (each WABA counts as one), API and
  webhooks included, "WhatsApp Business App Coexistence" ticked on every plan,
  no markup on Meta fees, up to 20 webhook endpoints. CONFIRMED.
  [pricing](https://www.ycloud.com/pricing?showCompare=true),
  [coexistence onboarding](https://docs.ycloud.com/en/documentation/channels/whatsapp-accounts-management/coexistence/onboard-whatsapp-business-app.md)
- **Events** (from the `enabledEvents` enum of
  [Create a webhook endpoint](https://docs.ycloud.com/api-reference/webhook-endpoints/create-a-webhook-endpoint.md)):
  `whatsapp.inbound_message.received`, `whatsapp.smb.message.echoes`
  (also `whatsapp.smb.message.created`, "route separately"; dedupe on wamid),
  `whatsapp.smb.history`, `whatsapp.business_account.updated`
  (`updateEvent` = `PARTNER_REMOVED`…), `whatsapp.phone_number.quality_updated`
  (`ACCOUNT_OFFBOARDED` / `ACCOUNT_RECONNECTED`). `whatsapp.smb.app.state.sync`
  (contacts) exists only as a **legacy** payload: "do not add it to `enabledEvents`".
- **Format**: one event per POST; direction from the object carried
  (`whatsappInboundMessage` = customer, `whatsappMessage` = business); RFC 3339
  times; E.164 numbers with "+"; BSUIDs in `fromUserId` / `toUserId`. History
  arrives one message per event plus progress-only events (`progress` 0–100).
  [examples](https://docs.ycloud.com/en/api-reference/guides/examples/webhook-examples/webhook-payload-examples.md)
- **Configuration**: console Developers → Webhooks → Add endpoint, or
  `POST https://api.ycloud.com/v2/webhookEndpoints` with `X-API-Key` and
  `{url, enabledEvents[], description, status}`. A failing endpoint goes
  `pending` and stops receiving — monitor it.
  [configure webhooks](https://docs.ycloud.com/en/api-reference/guides/api-fundamentals/configure-webhooks.md)
- **Signature**: `YCloud-Signature: t=<unix>,s=<hex>`, HMAC-SHA256 of
  `"{t}." + raw body` with the endpoint secret (`whsec_…`). Respond within 6 s;
  retries at 10 s, 30 s, 5 m, 30 m, 1 h, 2 h, 2 h. Source IPs 8.219.65.77 and
  47.236.160.49.
  [webhook receiver](https://docs.ycloud.com/en/api-reference/guides/api-fundamentals/implement-a-webhook-receiver.md)
- **History sync**: automatic once the business taps *Share chats*; **subscribe
  to `whatsapp.smb.history` before onboarding** — YCloud has no replay. Media
  older than 14 days is not synced. The 24-hour window is not mentioned by YCloud
  (Meta's rule applies; INFERRED that YCloud meets it).
  [coexistence FAQ](https://docs.ycloud.com/en/documentation/channels/whatsapp-accounts-management/coexistence/coexistence-faq.md)

## 2. 360dialog

- **Onboarding (direct client)**: Client Hub → Add channel → "Yes, Business
  App" → Meta pop-up → QR scan in the app → optionally share history/contacts.
  Prerequisites beyond Meta's: app active ≥ 7 days (30 recommended), app opened
  at least every 13 days afterwards, no Business AI / Meta Business Suite inbox
  on the number. Pakistan not excluded (INFERRED).
  [coexistence onboarding](https://docs.360dialog.com/docs/hub/embedded-signup/coexistence-onboarding)
- **Webhook**: `POST https://waba-v2.360dialog.io/v1/configs/webhook`, header
  `D360-API-KEY`, body `{"url": "...", "headers": {"X-Chatwatch-Token": "..."}}` —
  custom headers are sent with every delivery. Generating a new API key revokes
  the old ones (re-check the webhook with `GET` afterwards).
  [webhooks API](https://docs.360dialog.com/docs/messaging-api/api-reference/webhooks)
- **Payload**: Meta's raw Cloud API envelope. The client reference shows history
  and contacts in the old partner envelope `{id, event, data}` — both shapes are
  parsed. Sandbox payloads drop `entry`/`metadata` — also parsed.
- **Coexistence events**: `smb_message_echoes`, `history`, `smb_app_state_sync`
  forwarded to the number's webhook. CONFIRMED. `account_update`: UNKNOWN.
  The sync **starts when the number's webhook is saved** (or Hub → API settings →
  *Sync now*) and must happen **within 24 h** of onboarding; Meta allows one sync
  per onboarding and 360dialog keeps no copy.
- **Signing**: `x-360dialog-signature` = HMAC-SHA256 of the raw body (hex), keyed
  with the platform secret; direct clients use their client account's secret,
  but **where a direct client finds it is UNKNOWN**. The watchdog therefore
  accepts the custom-header token, and checks the signature too when
  `WA_SIGNING_SECRET` is set. Answer within **5 s**.
  [signature validation](https://docs.360dialog.com/partner/onboarding/webhook-events-and-setup/signature-validation)
- **Pricing**: Regular €49 / $59 per number per month (Premium €99), Meta fees
  passed through, no free API tier. **Sandbox**: message +551146733492 with
  "START" to get a key; inbound `messages` webhooks only (no echoes/coexistence) —
  good enough to test the plumbing.
  [pricing](https://docs.360dialog.com/docs/get-started/pricing),
  [sandbox](https://docs.360dialog.com/docs/get-started/sandbox)
- From **2027-01-12** 360dialog stops sending `history`/`smb_app_state_sync` to
  partner webhooks; the number's own webhook must be set within 7 days.

## 3. Telnyx (not chosen)

Coexistence supported; app-sent messages arrive as `message.echo`
(`origin: whatsapp_business_app`); `whatsapp.account.update` for disconnects.
**History and contacts are consumed internally and never forwarded** — no
baseline. $0.004 per *sent* message, no monthly fee; inbound billing not stated
(INFERRED free). [coexistence webhooks](https://developers.telnyx.com/docs/messaging/whatsapp/coexistence/webhooks.md)

## 4. Meta: coexistence

Source: [WA/embedded-signup/onboarding-business-app-users](https://developers.facebook.com/documentation/business-messaging/whatsapp/embedded-signup/onboarding-business-app-users),
WA/webhooks/reference/{smb_message_echoes,history,smb_app_state_sync,account_update}.

**What stops working in the phone app itself** (CONFIRMED): new broadcast lists
(existing ones become read-only); disappearing messages, view-once and live
location in 1:1 chats.

**Unchanged in the app, just not available through the API**: group chats,
**voice/video calls**, **catalogue/orders**, status, labels, quick replies,
greeting/away messages, business profile, channels. Meta Verified still shows.
So the business keeps calls and the catalogue on the phone. Edits and deletes
now arrive as webhooks (`revoke`, `edit`).

**Linked devices**: all unlinked at onboarding; up to 4 can be re-linked; Mac
and web are fine, **WhatsApp for Windows and WearOS are not** — messages from
them produce no echo, and a customer writing from an unsupported companion
produces an `unsupported` webhook (error 131060) instead of the message.

**Prerequisites**: Business app ≥ 2.24.17; two-step verification off; enough
activity on the number; not on Meta Business Suite inbox, paid business
broadcasts or Meta Business Agent; the business owns its portfolio. Throughput
fixed at 20 mps. Pakistan: no exclusion listed (INFERRED supported).
**Disconnects**: `PARTNER_REMOVED` with `disconnection_info.reason`, e.g.
`PRIMARY_INACTIVITY` (~14 days without opening the app — the Help Center says
20), `COMPANION_INACTIVITY` (~30 days), `CHANGE_NUMBER`, `USER_RE_REGISTERED`.
Offboarding: app → Settings → Account → Business Platform (newer builds:
"Business apps and services") → Disconnect; wait 15 minutes before reconnecting.

**History**: `POST /<PHONE_NUMBER_ID>/smb_app_data` with `sync_type`
`smb_app_state_sync` then `history`, by the partner, **once**, within **24 h**
of onboarding. 180 days, groups excluded. One webhook can be up to **3 MB**;
chunks can arrive out of order (`chunk_order`); completion is `progress: 100`.
Media appears first as `media_placeholder`, its content follows as a separate
`history` webhook shaped like live traffic, only for media < 14 days old.
Declined sharing → error 2593109.

**Delivery**: `X-Hub-Signature-256` over the raw body; retries for up to
**7 days** to every subscribed app; may be delayed, duplicated, out of order;
up to 1,000 updates per POST. Order by `timestamp`, dedupe on message id.

**Changes in 2026 that matter**: BSUIDs / usernames (above); WABA →
"WhatsApp account" model rollout (webhook `phone_number_id` unchanged for now);
Graph API v21.0 expires 2027-01-21 (docs use v27.0); Embedded Signup v2/v3
deprecated 2026-10-15.

### Pricing (Pakistan, rate card effective 2026-10-01) — CONFIRMED

| Category | USD per message |
|---|---|
| Service (free-form reply in the 24 h window) | 0.015 after 1,000 free per number per month |
| Utility | 0.015 (now charged inside the window too) |
| Authentication | 0.015 |
| Marketing | 0.0473 |

Messages typed in the Business app: free. Webhooks and echoes: free.
**Phase 1 Meta cost: $0.** [WA/pricing](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)

### AI policy — CONFIRMED text

The Meta Terms for WhatsApp Business Platform (last modified 2026-09-23) bar
"AI Providers" when AI is the *primary* functionality (since 2026-01-15); a
retailer's support bot is allowed — Meta's pricing page says service messages
"can be powered by a 3rd-party AI solution or people". **§4.7: platform data may
not be used to create, develop, train or improve AI models**, except fine-tuning
a model for your exclusive use. The Business Messaging Policy requires a clear
escalation path to a human. [terms](https://www.facebook.com/legal/Meta-Terms-for-WhatsApp-Business-Platform)

## 5. Instagram API with Instagram Login

Sources: developers.facebook.com/documentation/instagram-platform/…
(create-an-instagram-app, webhooks/setup, webhooks/examples, app-review,
overview), community threads linked inline.

- **Setup**: Meta app with use case "Manage messaging and content on
  Instagram" (or Other → Business), add Instagram → "API setup with Instagram
  login", permissions `instagram_business_basic` +
  `instagram_business_manage_messages`, **Generate access tokens → Add account**.
  Business or Creator account; **no Facebook Page needed**. In the Instagram
  app: Settings → Messages and story replies → Message controls → Connected
  tools → **Allow access to messages** (documented for the Page route; reported
  as required here too).
- **Tokens**: Instagram User token; dashboard tokens are long-lived (60 days).
  Refresh with `GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token`
  once ≥ 24 h old; a token not refreshed within 60 days is dead. Whether the
  webhook subscription lapses with the token: UNKNOWN; the Messenger rules say an
  endpoint failing for 1 h gets **unsubscribed**, and re-subscribing needs a
  token. Built: weekly refresh, stored in the database.
- **Webhooks**: dashboard callback URL + verify token, fields `messages`,
  `message_echoes` (docs disagree whether echoes come under `messages` — subscribe
  to both), `message_reactions`, `messaging_seen`, `messaging_postbacks`; then per
  account `POST https://graph.instagram.com/v27.0/<IG_ID>/subscribed_apps?subscribed_fields=messages,...`.
  `<IG_ID>` is `user_id` from `GET /me?fields=user_id,username` and equals
  `entry.id`. Must be **Live** to receive notifications for app users.
- **Signature**: `X-Hub-Signature-256`. Which secret is not stated; 2026 reports
  ([ig-harness-oss #23](https://github.com/Shudesu/ig-harness-oss/issues/23))
  show the **Instagram app secret** works and the App-settings secret does not.
  Built: accept either (`IG_APP_SECRETS`).
- **Payload**: `object: "instagram"`, `entry[].messaging[]` with `sender`,
  `recipient`, `timestamp` (ms), `message` (`mid`, `text`, `attachments`,
  `is_echo`, `is_deleted`, `is_unsupported`, `is_self`), `reaction`, `read`.
  Echo: sender = business, recipient = customer. Our own reactions produce no echo.
- ⚠ **Standard Access**: the App Review page says Standard Access suffices for
  an account you own; the webhook requirements table says Advanced Access; the
  overview says Standard Access is for people with roles on the app. Reports
  ([Meta forum](https://developers.facebook.com/community/threads/2029428894384878/),
  [n8n](https://community.n8n.io/t/instagram-dms-webhooks-work-only-in-test-mode/176851))
  say public DMs produced no webhook while the **Conversations API still returned
  them**. Verdict: test with a non-role account; budget for App Review.
- **Blind spots**: GIF/sticker webhooks contradictory (test); group chats not
  supported; unsends arrive as `is_deleted`; reading via API does not mark read;
  Requests-folder conversations idle > 30 days are not returned by the API.
- **Windows**: 24 h standard; `HUMAN_AGENT` tag gives 7 days for *human* replies
  only. Automated chats must disclose where the law requires and reply within 30 s.

## 6. Future phases: sentiment and AI replies

- **Approach**: an LLM over the batch API, producing JSON per conversation
  (intent, sentiment at start/end, urgency, outcome incl. lost sale, products,
  order numbers). Published evidence: Urdu-script sentiment — GPT-4-Turbo
  few-shot 94.9 macro-F1 vs fine-tuned XLM-R-large 92.9
  ([arXiv 2407.04459](https://arxiv.org/html/2407.04459v3)); Roman Urdu — LoRA
  fine-tuning 0.93 F1 vs zero-shot 0.56 on older models
  ([arXiv 2608.18142](https://arxiv.org/abs/2608.18142)); a public XLM-R Roman
  Urdu model reports ~84–85 % accuracy
  ([HF](https://huggingface.co/Khubaib01/roman-urdu-sentiment-xlm-r)). No 2026
  head-to-head on Roman Urdu found → **hand-label 300–500 of our own
  conversations first** and measure.
- **Cost**: Claude Haiku 5.5 (`claude-haiku-5-5`) is $0.10 / $0.50 per million
  input/output tokens, half that through the Batch API; Claude Sonnet 5.5
  (`claude-sonnet-5-5`) $2 / $10; Claude Opus 5.5 (`claude-opus-5-5`) $4 / $20.
  At ~40k conversations × ~1.5k tokens the whole back catalogue is a few dollars
  on Haiku and tens of dollars on Opus — cost will not decide it; accuracy on our
  evaluation set will.
- **Voice notes**: Whisper-large ~18 % WER on conversational Urdu, small models
  unusable ([arXiv 2409.11252](https://arxiv.org/html/2409.11252v3)). WhatsApp
  media URLs expire in **5 minutes** — to transcribe later, phase 2 must download
  media on arrival.
- **Privacy**: Pakistan's Personal Data Protection Bill was **not enacted** as of
  Oct 2026 ([Chambers 2026](https://chambers.com/practice-guides/guides/data-protection-privacy-2026/pakistan/law-and-practice));
  Meta's terms are the binding constraint. Redact numbers/CNIC/IBAN (Presidio +
  custom recognisers) before sending text out; use an LLM vendor that does not
  train on API data (§4.7).
- **AI replies**: draft-and-approve first. A draft can be sent **from the phone
  for free** with a click-to-chat link `https://wa.me/<number>?text=<draft>` —
  staff tap Send in the Business app ([WhatsApp FAQ](https://faq.whatsapp.com/5913398998672934/)).
  API-sent replies cost $0.015 each after 1,000/month. Meta's own in-app "Business
  AI" exists but cannot be on the number during coexistence onboarding.
