from cogs.typingwatch import QUIET, Session


def feed(times):
    s = Session()
    for t in times:
        s.typing(t)
    return s


def test_one_long_burst_is_not_enough():
    s = feed(range(0, 120, 9))  # typing nonstop for 2 minutes, events every 9 s
    assert len(s.bursts) == 1 and not s.qualifies(120 + QUIET)


def test_on_and_off_typing_qualifies_after_quiet():
    s = feed([0, 9, 40, 49, 90, 99])  # three bursts over ~100 s
    assert len(s.bursts) == 3
    assert not s.qualifies(99 + 10)        # still might be typing
    assert s.qualifies(99 + QUIET)


def test_short_on_and_off_not_enough():
    s = feed([0, 20, 40])  # three bursts but only 40 s
    assert not s.qualifies(40 + QUIET) and not s.qualifies(40 + 200)


def test_old_activity_forgotten():
    s = feed([0, 30, 1000])
    assert len(s.bursts) == 1
