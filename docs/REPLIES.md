# AI replies (lane 3)

The AI answers customers on WhatsApp (through Texnity's API) and Instagram
(through Meta's API) on the shop's behalf, all day. Built on 2026-12-27/28 to
Roshaan's design. The code is `chatwatch/replies/`, the screens are
`chatwatch/static/ai-more.js`, and the tables are migration `031`. WhatsApp
reaches the watchdog through Texnity's webhook, which `030` and
`normalise/whatsapp_texnity.py` read.

## What a customer gets

1. The customer writes, maybe several messages in a row. Once they have been
   quiet for **30 seconds** (a setting), the AI looks at everything they wrote
   since the shop last wrote: the *turn*.
2. **gpt-5.4-nano** sorts the turn, for about $0.0001, into one of:
   - greeting
   - question
   - closing (thanks, ok, bye)
   - collaboration
   - complaint
   - human (asks for a person)
   - spam
3. What each kind gets:
   - **Greeting**: the fixed greeting in the customer's language. If the shop
     wrote in the last hour, a "hi?" is a nudge, so it gets a real reply.
   - **Question**: **gpt-5.4-mini** writes the reply, for about $0.002 to
     $0.003. It reads the whole recent chat, the shop rules, and the
     customer's orders found in Shopify under their WhatsApp number. It can
     search the live products and look up an order number. It still hands
     over when it is not sure.
   - **Closing**: one closing line ("Thank you for shopping with us…").
     After that, more "ok" or 👍 are left quiet: the wait is closed without
     a message. The chat ends on the shop's message and cannot loop.
   - **Collaboration, complaint, human, and a turn of only pictures or voice
     notes**: "Let me get a staff member for you", and the chat goes to staff.
     This line does not answer the wait, so the usual alerts ring.
   - **Spam**: nothing; staff see it as before.
4. **Language**: replies use the customer's language and script: English,
   Roman Urdu or Urdu. Replies never say they are automated (Roshaan,
   2026-12-27).

## With staff

A chat is *with staff*, and the AI stays out of it, after either:
- the AI hands it over, or
- a person replies from the phone or the app.

It stays that way until somebody taps **Done, back to the AI** (on the
Waiting tab's "With staff" list or in the chat), or until **8 hours** (a
setting) have passed.

## Trial and live

Each channel is **Off**, **Trial** or **Live**, under Settings, AI replies,
for managers. Going live asks for confirmation first.
- **Trial** writes what it would have sent, and staff are alerted as before.
  Managers read each reply in the chat or under "Latest AI decisions" and
  mark it **Good** or **Wrong**. The costs card shows what sending the
  WhatsApp trial replies would have cost.
- **Live** sends the reply.

A **monthly limit** ($40 by default, covering OpenAI and WhatsApp together)
stops the AI sending once it is reached; chats then wait for staff as before.

## Measured on 2026-12-27

- **Texnity's webhook**: its shape, unsigned, the Google Cloud Storage media
  links (`docs/TEXNITY.md`).
- **Texnity send**: 201 with `wamid`; a closed 24-hour window is a 403.
- **Instagram send**: `POST graph.facebook.com/v27.0/{IG account}/messages`
  with the system-user token reached Roshaan's personal account, which has
  no role on the Meta app, so no App Review is needed for the shop's own
  account. The send returns one mid and the echo carries another. The echo
  is matched to the AI's message by text and time (`ig_dedupe.settle`,
  `engine.record_sent`), so it is not mistaken for staff.
- **Shopify** (the watchdog's own read-only app):
  - it has `read_customers`, `read_inventory`, `read_orders` and
    `read_products`, plus protected customer data;
  - orders were refused with ACCESS_DENIED until that customer data access
    was turned on;
  - 919 orders in 30 days;
  - every web order carries a phone (48 of 48 in the last 100 orders).
- **Made-up chats through the real models**: 7 cases, $0.008 in total.
  Replies took 5 to 20 seconds with product lookups, and sorting about
  1 second.

## Monthly cost, estimated

Assume WhatsApp gets about as much as Instagram: about 30 customer turns a
day, measured on Instagram from 22 to 26 December. That makes about 900
WhatsApp replies a month:
- **Meta**: about **$13.50** at $0.015 each.
- **OpenAI**: about **$2 to $4**.
- **Instagram**: free.

That is about **$16 to $18 a month**, on top of Texnity's $20. If WhatsApp is
busier than that, the costs card shows the real pace within days.

## Going live

1. **Vercel settings to add** (Production and Preview): `OPENAI_API_KEY`,
   `TEXNITY_API_KEY`, `SHOPIFY_SHOP_DOMAIN` (the `….myshopify.com` handle),
   `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET`. In the main `.env` the
   Shopify ID is spelt `SHOPIFY_APP_CLINET_ID`; the code reads
   `SHOPIFY_CLIENT_ID`.
2. **Merge and deploy**: merge into `phase-1-watchdog`, push, and
   fast-forward `main`. Migrations `030` and `031` then run:
   - `030` turns the Texnity events already received into chats;
   - `031` adds the AI's tables and the reply clock, which uses the alert
     clock's Vault secrets and needs no new setup.
3. **Trial first**: Settings, AI replies, WhatsApp **Trial**, and Instagram
   **Trial**. Correct the shop rules (drafted from stuffeez.pk; the empty
   parts are listed in them). Read and mark the replies for a day.
4. **Live**, per channel.

## Not done, and why

- **AI disclosure**: none, by Roshaan's decision. The privacy page says
  that some replies are written with OpenAI.
- **Order status on Instagram**: Instagram gives no phone number, so an
  order looked up by number cannot be checked against the customer. The AI
  hands those over rather than describe someone else's order.
- **Numbers**: the response times will include the AI's answers once it is
  live, since nothing separates them yet (`messages.sent_via = 'api'` marks
  them, for lane 2).
- **Texnity delivery receipts** (`message.status_updated`, `message.failed`)
  are stored and not used. A failed AI send shows on its run as not sent.
