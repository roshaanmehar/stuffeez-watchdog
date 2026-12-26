# Texnity, measured

Texnity is the shop WhatsApp number's coexistence partner (Meta allows one
per number). Everything below was measured against the live API on
2026-12-27 (Pakistan time) unless it says "docs", which means Texnity's own
API page. Where the two disagree, the measurement wins.

## Where things are

- **The real docs** are at `https://app.texnity.com/api-doc`, behind the
  portal login (Settings, Developer: API documentation, API logs, Error logs,
  Webhooks, Failed messages). The public page `texnity.com/integration/rest-api`
  is marketing: its `POST api.texnity.com/v1/messages` answers 404, and the
  Node, Python and PHP SDKs it names are on none of PyPI, npm or Packagist.
- **The key** is `TEXNITY_API_KEY`. The shop's instance is id 366, "stuffeez",
  on the Lite plan (see `LANES.md`, costs); the key works on it, so Lite
  includes the API.

## The API

Base `https://api.texnity.com`, every call a `POST` with a JSON body.

| Path | Does |
|---|---|
| `/v2/whatsapp/templates/` | Lists the instance's templates, live from Meta |
| `/v2/template/creation` | Submits a template for Meta's review |
| `/v2/send/template` | Sends a template |
| `/v2/send/service-message` | Sends free text, buttons or media inside the 24-hour window |
| `/v2/chat/assign-agent` | Assigns a chat to an agent or department in Texnity's inbox |
| `/v2/call/initiate`, `accept`, `reject`, `hangup` | WhatsApp calls over WebRTC |

There is no endpoint that reads messages, chat history or delivery status.
Incoming messages and receipts arrive only by webhook (lane 1).

## Measured behaviour

1. **Put `api_key` in the body.** The docs say an `X-Api-Key` header also
   works; the templates endpoint ignores it ("API key is required"), the send
   endpoint reads it. The body works everywhere.
2. **Check `success`, never the HTTP status.** A wrong key on a send endpoint
   is `200 {"success":false,"message":"Invalid API key."}`. The templates
   endpoint answers a wrong key with `401 {"status":false}` instead, and its
   success flag is `status`, not `success`.
3. **Fields are validated before the key** on the send endpoints: missing
   fields are `422` with an `errors` object, whatever the key.
4. **The 24-hour window is enforced.** A service message to a number that has
   not written to the shop in 24 hours is
   `403 {"success":false,"message":"No active service window. Customer has not messaged within the last 24 hours."}`
   and nothing is sent. Measured on two numbers.
5. **A sent service message** is
   `201 {"success":true,"message_id":<Texnity id>,"wamid":"wamid...","sent_as":"text","type":null,"media_type":null,"attachments_stored":false}`.
   Three were sent on 2026-12-27 to Roshaan's own two numbers, after each had
   messaged the shop; the Pakistani one received its message and replied, and
   got a second message back. A Meta `wamid` is returned at once.
6. **Templates** come back as `template_name` (the docs say `name`) with
   `variables` as `[{"position": 1, "name": "..."}]` (the docs say a flat list
   of names). The response also carries `available_events` and `event`.
   The shop has five, all approved, utility, English, fired by Shopify:
   `order_confirmation`, `fulfilled`, `fulfilled_paid`, `order_cancelled`,
   `bank_transfer`.
7. **Debug mode is on in Texnity's production API.** A `GET` on a `POST`
   route returns Laravel's exception, the server path and 31 stack frames.
   Their problem, but it is why the key stays on our server only.

## Webhooks (docs, not yet measured)

Registered in Settings, Webhooks, each with a secret. Headers:
`X-Webhook-Event` (the event name) and
`X-Webhook-Signature: sha256=<hex HMAC-SHA256 of the raw body>`. Any 2xx is
success, anything else is retried; deliveries can arrive twice or out of
order. The docs show only the call events in full; the message events and
their payloads are lane 1's to capture and write down here.

## Still to find out

- Whether a message sent through the API shows in the WhatsApp Business app on
  the shop phone (Meta says coexistence mirrors both ways).
- What the three test messages cost: Meta's $0.015 per service message past
  the 1,000 free a month, and whether Texnity adds anything.
- Whether an API-sent message comes back as a webhook, so the watchdog can see
  that the AI answered and stop the alert.
