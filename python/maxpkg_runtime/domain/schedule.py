"""When the Manager may ask the MaxPkg service (or GitHub) again, and how long it keeps their answers.

The service's database has a small monthly allowance, so nothing here polls: automatic checks run at most once per
interval, a failed one waits an hour before the next automatic try, and answers are kept for a while so going back to
something already seen sends nothing. What the user asks for by hand (Check Updates, Refresh) always asks at once.
"""

import datetime

STAMP = "%Y-%m-%dT%H:%M:%S"  # how settings.ini stores times (UTC), followed by ".0000000Z"
FAILED_RETRY_HOURS = 1.0  # after a failed automatic check, the next automatic try waits this long
RUNTIME_CHECK_HOURS = 24.0  # the Package Manager looks for a new version of itself once a day
CATALOG_SECONDS = 10 * 60  # a catalog page is shown again from memory for this long
COLLECTIONS_SECONDS = 30 * 60  # collections and categories
DETAILS_SECONDS = 24 * 60 * 60  # a package's details, kept on disk


def utc_now():
    """Now in UTC, without a time zone (as the stamps in settings.ini are read)."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def now_stamp(now=None):
    return (now or utc_now()).strftime(STAMP) + ".0000000Z"


def hours_since(stamp, now=None):
    """Hours from a settings time to `now`, or None when there is none or it cannot be read."""
    if not stamp:
        return None
    try:
        then = datetime.datetime.strptime(stamp[:19], STAMP)
    except ValueError:
        return None
    return ((now or utc_now()) - then).total_seconds() / 3600.0


def check_due(last_success, last_attempt, interval_hours, now=None):
    """True when an automatic check may run: the last successful one is `interval_hours` old (or there was none), and
    the last try, successful or not, is at least FAILED_RETRY_HOURS old. A time in the future (a changed clock)
    counts as old, so a wrong clock never stops the checks for good."""
    attempt = hours_since(last_attempt, now)
    if attempt is not None and 0 <= attempt < FAILED_RETRY_HOURS:
        return False
    success = hours_since(last_success, now)
    return success is None or success < 0 or success >= interval_hours


def fresh(saved_at, now, seconds):
    """True while something saved at `saved_at` (seconds, any clock) is younger than `seconds` at `now`."""
    return saved_at is not None and 0 <= now - saved_at < seconds
