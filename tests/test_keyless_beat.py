"""A beat with no API key and no audio generator (2026-10-27).

"make a beat" went to generate_sample and answered "No generation backend
configured" whether or not Stem could have built it: drums and a bassline on
Stem's own instruments need no key at all. Now the keyless path builds the
beat with Stem's tools (style-guide driven where a playbook exists), and a
request that is not a beat says plainly what is missing and what works.
"""
import pytest

from stem.agent.local_fallback import NO_GENERATOR_SAMPLE, handle_local_intent
from stem.agent.loop import ToolContext
from stem.bridge.mock import MockBridge
from stem.tools import registry

GEN_ENV = ("ACE_STEP_DIR", "SUNO_API_KEY", "ELEVENLABS_API_KEY")


@pytest.fixture(autouse=True)
def no_generator(monkeypatch):
    for k in GEN_ENV + ("ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def ask(message):
    ctx = ToolContext(bridge=MockBridge())
    calls = []
    reply = handle_local_intent(message, ctx, lambda kind, p: calls.append((kind, p)))
    tools = [p["name"] for kind, p in calls if kind == "tool_call"]
    results = [p["result"] for kind, p in calls if kind == "tool_result"]
    return ctx, reply, tools, results


def tracks(ctx):
    return {t.name: t for t in ctx.bridge.get_session_overview().tracks}


def notes(ctx, name):
    tid = next(t.track_id for t in ctx.bridge.get_session_overview().tracks if t.name == name)
    return ctx.bridge.get_midi_notes(tid)


def test_make_a_beat_without_a_key_builds_drums_and_bass_with_stems_tools():
    ctx, reply, tools, results = ask("make a beat")
    assert "generate_sample" not in tools      # the failed try is not shown
    assert not any(isinstance(r, dict) and r.get("error") for r in results), results
    assert {"Stem Drums", "Stem Bass"} <= set(tracks(ctx))
    assert len(notes(ctx, "Stem Drums")) > 16 and len(notes(ctx, "Stem Bass")) >= 4
    assert "No audio generator is set up" in reply and "Stem's own instruments" in reply
    assert "124 BPM" in reply and "4 bars" in reply
    assert ctx.bridge.get_session_overview().tempo == 124


def test_trap_beat_takes_the_style_tempo_and_bars_from_the_words():
    ctx, reply, tools, _ = ask("make me a trap beat at 150 bpm, 8 bars")
    i = tools.index("insert_drum_pattern")
    assert ctx.bridge.get_session_overview().tempo == 150
    assert "trap groove at 150 BPM" in reply and "8 bars" in reply
    drum_notes = notes(ctx, "Stem Drums")
    assert max(n.start_beat for n in drum_notes) > 28        # 8 bars of 4/4


def test_a_style_with_a_playbook_follows_get_style_guide():
    ctx, reply, tools, results = ask("make a moombahton beat")
    assert "get_style_guide" in tools
    assert ctx.bridge.get_session_overview().tempo == 104
    assert "moombahton groove at 104 BPM" in reply
    assert "an 808 glide bassline over Gm | Eb | Bb | F" in reply
    ctx, reply, tools, results = ask("make a deep house loop")
    assert ctx.bridge.get_session_overview().tempo == 122 and "deep house groove" in reply


def test_the_keyless_beat_is_undoable_step_by_step():
    ctx, reply, tools, _ = ask("make a beat")
    for _ in range(12):
        if not registry.execute("undo", {}, ctx).get("undone"):
            break
    assert not ({"Stem Drums", "Stem Bass"} & set(tracks(ctx)))


def test_a_non_beat_audio_request_without_a_generator_says_what_is_missing():
    ctx, reply, tools, _ = ask("generate a sample of rain on a window")
    assert reply == NO_GENERATOR_SAMPLE
    assert "generate_sample" not in tools and not tracks(ctx)


def test_with_a_generator_configured_a_beat_still_goes_to_audio_generation(monkeypatch):
    seen = {}
    real = registry.execute

    def fake(tool, args, ctx):
        if tool == "generate_sample":
            seen["args"] = args
            return {"file": "/tmp/beat.wav", "action_id": "x"}
        return real(tool, args, ctx)
    monkeypatch.setattr(registry, "execute", fake)
    ctx, reply, tools, _ = ask("make a beat")
    assert seen["args"]["prompt"] == "make a beat"
    assert "Generated instrumental audio" in reply


def test_the_no_generator_error_from_the_service_is_what_triggers_the_fallback():
    from stem.services.generation import generation_service
    with pytest.raises(Exception, match="No generation backend"):
        generation_service.generate_sample("a beat", 4.0)
