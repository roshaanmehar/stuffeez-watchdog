"""Wait episodes: when a customer started waiting, and the reply that ended it.

A conversation's waits are *derived from its whole timeline* every time a
message is added, rather than kept up to date one webhook at a time. Webhooks
arrive twice, late and out of order (an echo from the phone can land after the
customer's next message), and a running state machine fed in arrival order gets
those cases wrong; sorting by the message's own timestamp and replaying does not.

Rules, in timestamp order:

* An inbound message when nobody is waiting starts a wait at its timestamp.
* Further inbound messages join the open wait (``inbound_count`` goes up).
* The first staff message after that ends the wait; it is the response.
  Later staff messages in the same burst answer nothing.
* A staff message when nobody is waiting (a follow-up, a broadcast) is ignored.
* Reactions never start or end a wait — a thumbs-up from either side is not a
  question and not an answer. Nor do the other types in NON_WAITING_TYPES.
* On a tie in the same second, the customer's message sorts first, so a reply
  stamped in the same second as the question answers it.

Dependency-free so the suite drives the real rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

INBOUND = "in"
OUTBOUND = "out"

# Message types that neither open nor close a wait.
NON_WAITING_TYPES = frozenset(
    {
        "reaction",  # a thumbs-up is not a question or an answer
        "request_welcome",  # WhatsApp: the user opened the chat, sent nothing
        "system",  # WhatsApp: number changed and similar notices
        "ephemeral",
        "deleted",  # a customer unsending a message withdraws the question
        "seen",
        "revoke",  # WhatsApp: a message deleted afterwards is not a new message
        "edit",  # WhatsApp: an edit of an earlier message is not a new message
        "automated",  # Texnity's order confirmations and flows: nobody answered anything
        "ai_handover",  # the AI's "let me get a staff member": the customer still waits for one
    }
)

# A wait closed from the dashboard ("handled elsewhere": a phone call, a voice
# note the provider did not echo). It ends the wait like a reply, but the
# metrics leave it out of response times because nobody measured a reply.
DISMISSED = "dismissed"


@dataclass(frozen=True)
class TimelineMessage:
    external_id: str
    direction: str  # INBOUND | OUTBOUND
    sent_at: datetime
    msg_type: str
    origin: str = "live"  # live | history


@dataclass(frozen=True)
class Wait:
    started_at: datetime
    first_message_id: str
    origin: str  # origin of the message that started the wait
    inbound_count: int
    answered_at: datetime | None = None
    answer_message_id: str | None = None
    answer_type: str | None = None  # msg_type of the answering message; DISMISSED from the dashboard

    @property
    def is_open(self) -> bool:
        return self.answered_at is None

    @property
    def response_seconds(self) -> int | None:
        if self.answered_at is None:
            return None
        return int((self.answered_at - self.started_at).total_seconds())


def counts_toward_wait(msg_type: str) -> bool:
    return msg_type not in NON_WAITING_TYPES


def _sort_key(m: TimelineMessage):
    return (m.sent_at, 0 if m.direction == INBOUND else 1, m.external_id)


def derive_waits(messages: Iterable[TimelineMessage]) -> list[Wait]:
    """All wait episodes in a conversation, oldest first. At most the last is open."""
    out: list[Wait] = []
    started: TimelineMessage | None = None
    count = 0
    for m in sorted(messages, key=_sort_key):
        if not counts_toward_wait(m.msg_type):
            continue
        if m.direction == INBOUND:
            if started is None:
                started, count = m, 1
            else:
                count += 1
        elif m.direction == OUTBOUND:
            if started is not None:
                out.append(
                    Wait(
                        started_at=started.sent_at,
                        first_message_id=started.external_id,
                        origin=started.origin,
                        inbound_count=count,
                        answered_at=m.sent_at,
                        answer_message_id=m.external_id,
                        answer_type=m.msg_type,
                    )
                )
                started, count = None, 0
        else:
            raise ValueError(f"unknown direction {m.direction!r}")
    if started is not None:
        out.append(
            Wait(
                started_at=started.sent_at,
                first_message_id=started.external_id,
                origin=started.origin,
                inbound_count=count,
            )
        )
    return out
