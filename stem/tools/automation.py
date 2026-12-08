"""Automation tools: read and write a track's volume and pan curves.

``set_track_gain`` sets one fixed fader value. A beat needs movement over
time: the pad fading in over the intro, the bass dropping out for a
breakdown bar, hats swept from left to right. Those are automation curves,
and this module writes them on Ardour's own fader (gain) and pan lanes, on
plugin parameters and on the level of aux sends, so they show in the editor
and play like any curve drawn by hand.

Positions are session beats, the same frame as get_midi_notes and
list_regions. Gain values are dB (-90 or lower means silence, +6 is the
fader's top); pan runs -1 (hard left) to +1 (hard right). Each write is one
undoable action that restores both the lane's points and its mode.
"""
from typing import List, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator

from ..bridge.base import GAIN_MAX_DB, GAIN_SILENCE_DB
from .arrange import _bridge_call
from .core import registry


#: why there is no send pan lane (live on stock 8.12 and 9.8, 2026-10-26)
SEND_PAN_REFUSAL = (
    "an aux send's pan can't be set or automated from Stem: in Ardour a send's "
    "panner follows the track's own pan (linked by default), and Ardour's "
    "scripting cannot unlink it or reach the send's pan control. Pan the track "
    "itself (parameter='pan'), or for a wider send put a stereo effect (e.g. a "
    "stereo reverb or ping-pong delay) on the bus.")


class TrackOnly(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")


class AutomationPoint(BaseModel):
    beat: float = Field(ge=0, description="Session beat (0 = start of the session)")
    value: float = Field(description=(
        f"gain: dB, {GAIN_SILENCE_DB:g} (silence) to +{GAIN_MAX_DB:g}; "
        "pan: -1 (left) to 1 (right)"))


class WriteAutomation(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    parameter: Literal["gain", "pan", "plugin", "send", "send_pan"] = Field(
        description="Which lane: the fader (gain), pan, a parameter of a plugin "
                    "on the track (plugin + plugin_parameter; values in its own "
                    "units, e.g. Hz for a filter's Frequency), or the level of the "
                    "track's aux send to a bus (send + bus_id; dB like gain), e.g. "
                    "more reverb on the last beat before the drop. send_pan is "
                    "refused: an aux send's pan follows the track's own pan in "
                    "Ardour, so pan the track instead")
    bus_id: Optional[str] = Field(
        default=None, description="send lanes: the bus the send goes to (add_send first)")
    plugin: Optional[Union[int, str]] = Field(
        default=None, description="plugin lanes: the plugin's index or name (get_plugins)")
    plugin_parameter: Optional[str] = Field(
        default=None, description="plugin lanes: the parameter's name, e.g. 'Frequency'")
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

    @model_validator(mode="after")
    def _plugin_lane(self):
        if self.parameter == "plugin" and (self.plugin is None or not self.plugin_parameter):
            raise ValueError("a plugin lane needs plugin (index or name) and "
                             "plugin_parameter (its name, from get_plugins)")
        if self.parameter == "send" and not self.bus_id:
            raise ValueError("a send lane needs bus_id: the bus the track sends to")
        return self


@registry.register(
    "get_automation",
    "Read a track's volume (gain, dB) and pan (-1 left .. 1 right) automation, "
    "each aux send's level ('send <bus>', dB) "
    "and any plugin-parameter curves: each lane's mode (manual/play/write/touch/"
    "latch) and its points by session beat.",
    TrackOnly)
def get_automation(args, ctx):
    result, err = _bridge_call(ctx.bridge.get_automation, args.track_id)
    if err:
        return {"error": err}
    return result


@registry.register(
    "write_automation",
    "Draw a volume, pan, plugin-parameter or send-level curve over time: fades, swells, "
    "drop-outs, auto-pan sweeps, a filter cutoff opening up (parameter='plugin'), "
    "a reverb or delay throw (parameter='send', bus_id). e.g. fade in over 4 bars = gain points (beat 0, -90) and "
    "(beat 16, 0). By default the new points replace the lane between the first "
    "and last beat, and the lane is set to Play so it is heard. One undo "
    "restores the lane exactly. While the fader lane plays, set_track_gain is "
    "refused; change the curve here instead, or remove it (no points, "
    "clear='all'). set_tempo keeps curves on their beats.",
    WriteAutomation, mutates=True)
def write_automation(args, ctx):
    if args.parameter == "send_pan":
        return {"error": SEND_PAN_REFUSAL}
    points = [{"beat": p.beat, "value": p.value} for p in args.points]
    kwargs = {}
    if args.parameter == "plugin":
        kwargs = {"plugin": args.plugin, "plugin_parameter": args.plugin_parameter}
    elif args.parameter == "send":
        kwargs = {"bus_id": args.bus_id}
    result, err = _bridge_call(ctx.bridge.write_automation, args.track_id,
                               args.parameter, points, clear=args.clear,
                               play=args.play, **kwargs)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    if out.get("value_now") is not None and out.get("points_written") == 0:
        v = out["value_now"]
        where = (f"{v:.1f} dB" if args.parameter in ("gain", "send") else
                 "centre" if abs(v) < 0.005 else
                 f"{abs(v) * 100:.0f}% {'left' if v < 0 else 'right'}")
        out["value_note"] = (
            f"the curve is gone and the {args.parameter} stays where it had it "
            f"at the playhead: {where}. To put it somewhere else, write a flat "
            "curve there (or set_track_gain for volume, add_send for a send).")
    return out
