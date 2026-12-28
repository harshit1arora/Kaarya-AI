from datetime import datetime, timedelta, timezone

from app.service import iso


def test_audit_timestamp_is_independent_of_session_timezone():
    utc = datetime(2026, 12, 28, 20, 15, 12, 345678, tzinfo=timezone.utc)
    # A database session in India sees the next calendar day.
    india = utc.astimezone(timezone(timedelta(hours=5, minutes=30)))
    west = utc.astimezone(timezone(timedelta(hours=-7)))
    sqlite = utc.replace(tzinfo=None)
    assert iso(india) == iso(west) == iso(sqlite) == iso(utc) == utc.isoformat()
    assert iso(utc + timedelta(microseconds=1)) != iso(utc)
    assert iso(None) is None
