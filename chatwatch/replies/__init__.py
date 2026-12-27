"""AI replies to customers on WhatsApp (through Texnity) and Instagram.

The parts:

* ``settings``: the keys and models (environment) and the switches managers
  change in the app (trial or live per channel, the wait, the staff hold, the
  monthly limit, the shop rules).
* ``decide``: the rules, dependency-free so the suite drives them: when a
  turn is due, when a chat is with staff, what each kind of message gets,
  the fixed lines in each language.
* ``openai_api``, ``shopify_api``, ``send``: the three services, each a thin
  client that says what it cost and never logs a message.
* ``engine``: one run over the chats whose customer stopped typing.
* ``web``: the routes the app and the database clock call.
"""
