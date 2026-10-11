"""Drum presets a beat is built from (found making a beat by chat, 2026-10-11)."""
from stem.theory.pattern_maker import DrumPattern

KICK, SNARE, CLAP, HAT, OPEN = 36, 38, 39, 42, 46


def hits(style, pitch, bars=1, bpm=120):
    spb = 60.0 / bpm
    return [(round(n.start_time / spb, 3), n.velocity)
            for n in DrumPattern.from_preset(style, bpm).to_midi_notes(bars)
            if n.midi_note == pitch]


def test_house_kick_is_four_on_the_floor_with_offbeat_open_hats():
    # it used to put the kick on every eighth note
    assert [b for b, _ in hits("house", KICK)] == [0, 1, 2, 3]
    assert [b for b, _ in hits("house", OPEN)] == [0.5, 1.5, 2.5, 3.5]
    assert [b for b, _ in hits("house", CLAP)] == [1, 3]


def test_sixteenth_hats_are_softer_between_the_eighths():
    h = hits("hip_hop", HAT)
    assert len(h) == 16
    assert {v for b, v in h if (b * 2) == int(b * 2)} == {100}
    assert {v for b, v in h if (b * 2) != int(b * 2)} == {70}
    assert {v for _, v in hits("hip_hop", KICK) + hits("hip_hop", SNARE)} == {100}


def test_every_preset_keeps_its_hits_on_the_grid_across_bars():
    for style in DrumPattern.PATTERNS:
        one = hits(style, KICK, bars=1, bpm=90)
        two = hits(style, KICK, bars=2, bpm=90)
        assert two[:len(one)] == one
        assert [(round(b - 4, 3), v) for b, v in two[len(one):]] == one
