from cogs.typingwatch import Session


def feed(times):
    s = Session()
    for t in times:
        s.typing(t)
    return s


def test_one_long_burst_is_not_enough():
    s = feed(range(0, 120, 9))  # typing nonstop for 2 minutes, events every 9 s
    assert len(s.bursts) == 1 and not s.qualifies()


def test_fires_on_third_burst_after_a_minute():
    s = feed([0, 9, 40, 49])
    assert not s.qualifies()          # only two bursts
    s.typing(70)                      # third burst starts, 70 s after the first
    assert s.qualifies()


def test_three_quick_bursts_wait_for_the_minute():
    s = feed([0, 20, 40])
    assert len(s.bursts) == 3 and not s.qualifies()
    s.typing(50)                      # same burst continues
    assert not s.qualifies()
    s.typing(61)
    assert s.qualifies()


def test_old_activity_forgotten():
    s = feed([0, 30, 1000])
    assert len(s.bursts) == 1
