"""Automation tools: read and write a track's volume and pan curves.

``set_track_gain`` sets one fixed fader value. A beat needs movement over
time: the pad fading in over the intro, the bass dropping out for a
breakdown bar, hats swept from left to right. Those are automation curves,
and this module writes them on Ardour's own fader (gain) and pan lanes, so
they show in the editor and play like any curve drawn by hand.

Positions are session beats, the same frame as get_midi_notes and
list_regions. Gain values are dB (-90 or lower means silence, +6 is the
fader's top); pan runs -1 (hard left) to +1 (hard right). Each write is one
undoable action that restores both the lane's points and its mode.
"""
from typing import List, Literal

from pydantic import BaseModel, Field

from ..bridge.base import GAIN_MAX_DB, GAIN_SILENCE_DB
from .arrange import _bridge_call
from .core import registry


class TrackOnly(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")


class AutomationPoint(BaseModel):
    beat: float = Field(ge=0, description="Session beat (0 = start of the session)")
    value: float = Field(description=(
        f"gain: dB, {GAIN_SILENCE_DB:g} (silence) to +{GAIN_MAX_DB:g}; "
        "pan: -1 (left) to 1 (right)"))


class WriteAutomation(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    parameter: Literal["gain", "pan"] = Field(description="Which lane: the fader (gain) or pan")
    points: List[AutomationPoint] = Field(
        default_factory=list, max_length=512,
        description="The curve. Ardour draws a straight line between points, so "
                    "two points make a fade or a sweep.")
    clear: Literal["range", "all", "none"] = Field(
        default="range",
        description="range: the new points replace whatever the lane had between "
                    "the first and last new beat; all: replace the whole lane "
                    "(no points + all removes the curve); none: add on top")
    play: bool = Field(
        default=True,
        description="Put the lane in Play so the curve is heard (a removed curve "
                    "puts it back to Manual)")


@registry.register(
    "get_automation",
    "Read a track's volume (gain, dB) and pan (-1 left .. 1 right) automation: "
    "each lane's mode (manual/play/write/touch/latch) and its points by session "
    "beat.",
    TrackOnly)
def get_automation(args, ctx):
    result, err = _bridge_call(ctx.bridge.get_automation, args.track_id)
    if err:
        return {"error": err}
    return result


@registry.register(
    "write_automation",
    "Draw a volume or pan curve over time: fades, swells, drop-outs, auto-pan "
    "sweeps. e.g. fade in over 4 bars = gain points (beat 0, -90) and "
    "(beat 16, 0). By default the new points replace the lane between the first "
    "and last beat, and the lane is set to Play so it is heard. One undo "
    "restores the lane exactly. While the fader lane plays, set_track_gain is "
    "refused; change the curve here instead, or remove it (no points, "
    "clear='all'). Set the tempo before writing curves: on Ardour 9 a later "
    "tempo change leaves them where they were in seconds.",
    WriteAutomation, mutates=True)
def write_automation(args, ctx):
    points = [{"beat": p.beat, "value": p.value} for p in args.points]
    result, err = _bridge_call(ctx.bridge.write_automation, args.track_id,
                               args.parameter, points, clear=args.clear,
                               play=args.play)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    if out.get("value_now") is not None and out.get("points_written") == 0:
        v = out["value_now"]
        where = (f"{v:.1f} dB" if args.parameter == "gain" else
                 "centre" if abs(v) < 0.005 else
                 f"{abs(v) * 100:.0f}% {'left' if v < 0 else 'right'}")
        out["value_note"] = (
            f"the curve is gone and the {args.parameter} stays where it had it "
            f"at the playhead: {where}. To put it somewhere else, write a flat "
            "curve there (or set_track_gain for volume).")
    return out
