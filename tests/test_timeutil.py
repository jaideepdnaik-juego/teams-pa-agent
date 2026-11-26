from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pa_agent.timeutil import aware_to_naive_utc, fmt_local, to_local, to_naive_utc

IST = ZoneInfo("Asia/Kolkata")


def test_round_trip():
    utc = datetime(2026, 11, 26, 11, 30)
    local = to_local(utc, IST)
    assert (local.hour, local.minute) == (17, 0)
    assert to_naive_utc(local, IST) == utc
    assert to_naive_utc(datetime(2026, 11, 26, 17, 0), IST) == utc  # naive = local


def test_aware_to_naive_utc():
    assert aware_to_naive_utc(None) is None
    assert aware_to_naive_utc(datetime(2026, 1, 1, 5, tzinfo=UTC)) == datetime(2026, 1, 1, 5)
    assert aware_to_naive_utc(datetime(2026, 1, 1, 5)) == datetime(2026, 1, 1, 5)


def test_fmt_local():
    now = datetime(2026, 11, 26, 8, 30)  # Thu 14:00 IST
    assert fmt_local(datetime(2026, 11, 26, 11, 30), IST, now) == "today 5:00 PM"
    assert fmt_local(datetime(2026, 11, 27, 5, 30), IST, now) == "tomorrow 11:00 AM"
    assert fmt_local(datetime(2026, 11, 30, 13, 0), IST, now) == "Mon 30 Nov 6:30 PM"
    assert fmt_local(datetime(2026, 11, 30, 13, 0), IST) == "Mon 30 Nov 6:30 PM"
