from stem.ears import loudness as L


def test_worst_case_over_the_drops():
    w = L.worst({"d1": {"lufs": -10.4, "crest": 10.5, "tp": -1.3}, "d2": {"lufs": -10.8, "crest": 10.7, "tp": -1.1}})
    assert w == {"lufs": -10.8, "crest": 10.5, "tp": -1.1}


def test_pick_the_loudest_that_keeps_the_punch_and_the_ceiling():
    h = [{"drive": 8.5, "lufs": -10.8, "crest": 10.8, "tp": -1.2},
         {"drive": 9.5, "lufs": -10.3, "crest": 10.35, "tp": -1.15},
         {"drive": 10.5, "lufs": -9.9, "crest": 10.0, "tp": -1.1},
         {"drive": 9.8, "lufs": -10.2, "crest": 10.4, "tp": -0.9}]
    assert L.pick_drive(h)["drive"] == 9.5
    assert L.pick_drive(h, min_crest=11) is None


def test_next_drive_moves_toward_the_target_and_backs_off_under_the_floor():
    h = [{"drive": 8.5, "lufs": -10.8, "crest": 10.8, "tp": -1.2}]
    n = L.next_drive(h)
    assert 8.5 < n <= 8.5 + 0.5 + 1e-9
    h.append({"drive": n, "lufs": -10.6, "crest": 10.6, "tp": -1.2})
    n2 = L.next_drive(h)
    assert n2 > n and n2 - n <= 1.5
    h.append({"drive": n2, "lufs": -10.0, "crest": 10.0, "tp": -1.2})
    n3 = L.next_drive(h)
    assert n3 < n2                                   # under the crest floor: back off
    assert L.next_drive([{"drive": 9, "lufs": -10.15, "crest": 10.5, "tp": -1.2}]) is None   # there


def test_next_drive_never_repeats_a_measured_drive():
    h = [{"drive": 9.0, "lufs": -10.5, "crest": 10.2, "tp": -1.2},
         {"drive": 8.75, "lufs": -10.6, "crest": 10.35, "tp": -1.2}]
    assert L.next_drive(h) in (None,) or all(abs(L.next_drive(h) - x["drive"]) >= 0.1 for x in h)
