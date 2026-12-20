from datetime import datetime, timedelta, timezone

from chatwatch.waits import INBOUND, OUTBOUND, TimelineMessage, derive_waits

T0 = datetime(2026, 12, 21, 6, 0, tzinfo=timezone.utc)


def msg(mid, direction, minutes, msg_type="text", origin="live", seconds=0):
    return TimelineMessage(mid, direction, T0 + timedelta(minutes=minutes, seconds=seconds), msg_type, origin)


def test_no_messages_no_waits():
    assert derive_waits([]) == []


def test_single_unanswered_message_is_an_open_wait():
    (w,) = derive_waits([msg("a", INBOUND, 0)])
    assert w.is_open and w.started_at == T0 and w.inbound_count == 1 and w.response_seconds is None


def test_reply_closes_wait_and_records_response_time():
    (w,) = derive_waits([msg("a", INBOUND, 0), msg("r", OUTBOUND, 3)])
    assert not w.is_open
    assert w.response_seconds == 180
    assert w.answer_message_id == "r"


def test_several_customer_messages_in_a_row_are_one_wait_from_the_first():
    (w,) = derive_waits([msg("a", INBOUND, 0), msg("b", INBOUND, 1), msg("c", INBOUND, 2), msg("r", OUTBOUND, 5)])
    assert w.started_at == T0
    assert w.inbound_count == 3
    assert w.response_seconds == 300


def test_staff_replying_in_several_messages_counts_the_first():
    waits = derive_waits([msg("a", INBOUND, 0), msg("r1", OUTBOUND, 2), msg("r2", OUTBOUND, 3), msg("r3", OUTBOUND, 4)])
    assert len(waits) == 1
    assert waits[0].answer_message_id == "r1"


def test_customer_message_after_reply_starts_new_wait():
    waits = derive_waits([msg("a", INBOUND, 0), msg("r", OUTBOUND, 2), msg("b", INBOUND, 10)])
    assert [w.is_open for w in waits] == [False, True]
    assert waits[1].started_at == T0 + timedelta(minutes=10)


def test_out_of_order_arrival_gives_the_same_answer():
    ordered = [msg("a", INBOUND, 0), msg("r", OUTBOUND, 2), msg("b", INBOUND, 5)]
    # The echo of the reply arrives last, after the customer's next message.
    shuffled = [ordered[0], ordered[2], ordered[1]]
    assert derive_waits(shuffled) == derive_waits(ordered)
    assert [w.is_open for w in derive_waits(shuffled)] == [False, True]


def test_late_echo_splits_what_looked_like_one_wait():
    # Arrival order would have said "a and b waiting since 0"; timestamps say
    # a was answered at 2 and b has waited since 5.
    waits = derive_waits([msg("a", INBOUND, 0), msg("b", INBOUND, 5), msg("r", OUTBOUND, 2)])
    assert waits[0].response_seconds == 120 and waits[0].inbound_count == 1
    assert waits[1].is_open and waits[1].first_message_id == "b"


def test_staff_message_with_nobody_waiting_is_ignored():
    waits = derive_waits([msg("hello", OUTBOUND, 0), msg("a", INBOUND, 5), msg("r", OUTBOUND, 6)])
    assert len(waits) == 1 and waits[0].response_seconds == 60


def test_reactions_neither_open_nor_close():
    assert derive_waits([msg("x", INBOUND, 0, "reaction")]) == []
    (w,) = derive_waits([msg("a", INBOUND, 0), msg("x", OUTBOUND, 1, "reaction")])
    assert w.is_open


def test_same_second_reply_answers_the_question():
    (w,) = derive_waits([msg("r", OUTBOUND, 0), msg("a", INBOUND, 0)])
    assert w.response_seconds == 0


def test_origin_comes_from_the_first_inbound():
    (w,) = derive_waits([msg("a", INBOUND, 0, origin="history"), msg("b", INBOUND, 1)])
    assert w.origin == "history"


def test_duplicates_in_input_are_harmless_when_ids_repeat():
    # The store de-duplicates on message id; even if it did not, a repeated
    # inbound only bumps the count and never opens a second wait.
    waits = derive_waits([msg("a", INBOUND, 0), msg("a", INBOUND, 0), msg("r", OUTBOUND, 1)])
    assert len(waits) == 1
