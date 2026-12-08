"""Effect plugins and the movement they make: filter sweeps and sidechain pump.

A deep house groove lives on movement more than on notes: chords that open
up through a low-pass filter over eight bars, a bass and pad that duck on
every kick and breathe back in between (the "pump"), a breakdown that closes
down to a muffled thud before the drop. In Ardour those are effect plugins
on the track and automation on their parameters, and these tools give the
agent both:

* ``list_effects`` / ``add_effect`` / ``get_plugins`` / ``set_plugin_parameter``
  load an installed effect (reverb, delay, filter, compressor...) on a track
  and set it, each one undoable step.
* ``write_automation`` (automation.py) draws a curve on any plugin parameter
  (``parameter="plugin"``), next to the fader and pan lanes.
* ``add_filter_sweep`` and ``add_sidechain_pump`` are the two producer moves
  built on those: they pick the plugin, add it if the track has none, and
  draw a musically shaped curve (log-spaced frequency, a kick-locked duck),
  so "filter the chords into the drop" or "make the bass pump" is one call.

Plugin parameters are named by their label as the plugin gives it
("Frequency", "Trim/Gain [dB]"), matched without case; values are in the
parameter's own units (Hz, dB, %), and its range comes back from add_effect
and get_plugins.
"""
import math
from typing import List, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator

from .arrange import _bridge_call
from .core import registry

#: filters, best first: Calf Filter (calf-plugins: 12/24/36 dB low- and
#: high-pass with resonance) then x42's fil4 EQ (whose own LPF/HPF sections
#: are parameters of a parametric EQ)
FILTER_PLUGINS = (
    ("http://calf.sourceforge.net/plugins/Filter", "Frequency", "Mode", "Resonance"),
)
#: Calf Filter's Mode values
CALF_MODES = {"lowpass": 1.0, "highpass": 4.0}
#: a plain gain stage to pump: x42's Stereo Balance Control (x42-plugins),
#: whose "Trim/Gain [dB]" runs -20..+20 dB and is smoothed by the plugin, so
#: a fast duck does not click
PUMP_PLUGINS = (("http://gareus.org/oss/lv2/balance", "Trim/Gain [dB]"),)
KICK_PITCHES = (35, 36)

#: what a producer asks for -> the words that find it in list_effects
EFFECT_ROLES = {
    "filter": ["Calf Filter", "x42-eq", "ACE EQ"],
    "reverb": ["Dragonfly Room Reverb", "Dragonfly Hall Reverb", "Dragonfly Plate Reverb", "ACE Reverb"],
    "delay": ["ACE Delay", "Calf Vintage Delay"],
    "chorus": ["Calf Multi Chorus"],
    "compressor": ["ACE Compressor", "Calf Compressor", "x42-comp"],
    "saturation": ["Calf Saturator", "Calf Tape Simulator"],
    "gain": ["Stereo Balance Control"],
    "eq": ["ACE EQ", "x42-eq", "Calf Equalizer 8 Band"],
}


def _effects(ctx) -> list:
    try:
        return ctx.bridge.list_effects()
    except NotImplementedError:
        return []


class EffectSearch(BaseModel):
    query: Optional[str] = Field(
        default=None,
        description="Filter by name, maker or kind, e.g. reverb, delay, filter, "
                    "compressor, chorus, eq")


@registry.register(
    "list_effects",
    "List installed effect plugins (reverb, delay, filter, compressor, chorus, "
    "EQ...) with their ids, for add_effect. Without a query you get the "
    "suggested pick per role plus the first 40; with one, every match.",
    EffectSearch)
def list_effects(args, ctx):
    effects = _effects(ctx)
    if not effects:
        return {"effects": [], "count": 0,
                "note": "this session reports no effect plugins"}
    names = {e.get("name"): e for e in effects}
    suggested = {}
    for role, wanted in EFFECT_ROLES.items():
        hit = next((names[w] for w in wanted if w in names), None)
        if hit:
            suggested[role] = {"id": hit["id"], "name": hit["name"]}
    if args.query:
        q = args.query.casefold()
        role_names = set(EFFECT_ROLES.get(q, []))
        hits = [e for e in effects
                if q in " ".join(str(e.get(k, "")) for k in
                                 ("name", "creator", "category")).casefold()
                or e.get("name") in role_names]
        return {"effects": hits, "count": len(hits), "suggested": suggested}
    return {"effects": effects[:40], "count": len(effects),
            "shown": min(40, len(effects)), "suggested": suggested,
            "note": "pass query (e.g. reverb) to see every match"}


class AddEffect(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    effect_id: str = Field(description="Effect id (or exact name) from list_effects")
    preset: Optional[str] = Field(default=None, description="Optional preset name")


@registry.register(
    "add_effect",
    "Insert an effect plugin on a track, after its other plugins and before "
    "the fader. Returns the plugin's index and its parameters (name, range, "
    "value) for set_plugin_parameter and write_automation. Undoable.",
    AddEffect, mutates=True)
def add_effect(args, ctx):
    result, err = _bridge_call(ctx.bridge.add_effect, args.track_id,
                               args.effect_id, args.preset)
    if err:
        return {"error": err}
    return {k: v for k, v in result.items() if v is not None and k != "ok"}


class PluginQuery(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    plugin: Optional[Union[int, str]] = Field(
        default=None,
        description="One plugin by index (0 is usually the instrument) or name, "
                    "with all its parameters; omit for the whole chain")


@registry.register(
    "get_plugins",
    "Read a track's plugin chain (instrument and effects, in order). With "
    "plugin set, that plugin's parameters: name, min, max, default, current "
    "value, and the choices of a mode switch.",
    PluginQuery)
def get_plugins(args, ctx):
    result, err = _bridge_call(ctx.bridge.get_plugins, args.track_id,
                               args.plugin, args.plugin is not None)
    if err:
        return {"error": err}
    return result


class SetPluginParameter(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    plugin: Union[int, str] = Field(description="Plugin index or name (get_plugins)")
    parameter: str = Field(description="Parameter name, e.g. 'Frequency'")
    value: float = Field(description="In the parameter's own units and range")


@registry.register(
    "set_plugin_parameter",
    "Set one plugin parameter to a fixed value (a reverb's size, a delay's "
    "mix, a filter's mode). Undoable. Refused while an automation curve "
    "plays on that parameter; change the curve with write_automation.",
    SetPluginParameter, mutates=True)
def set_plugin_parameter(args, ctx):
    result, err = _bridge_call(ctx.bridge.set_plugin_parameter, args.track_id,
                               args.plugin, args.parameter, args.value)
    if err:
        return {"error": err}
    return {k: v for k, v in result.items() if v is not None and k != "ok"}


class SetInstrumentPreset(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    preset: str = Field(description=(
        "The preset's label, or for Surge XT a factory patch Stem installed as a "
        "preset: 'Stem keys: EP 1', 'EP 1' or 'Keys/EP 1' all load it"))
    plugin: Optional[Union[int, str]] = Field(
        default=None, description="Plugin index or name; default the track's instrument")


def preset_query(preset: str) -> str:
    """'Keys/EP 1' (a Surge factory path) -> 'EP 1', the patch part Stem's
    preset labels carry ('Stem keys: EP 1'); anything else unchanged."""
    p = str(preset).strip()
    return p.rsplit("/", 1)[-1].strip() if "/" in p else p


SURGE_EXTRA_HINT = (
    "Any Surge XT factory patch can become a preset: python -m stem.surge install "
    "--extra role=Category/Patch, then restart Ardour so it lists it.")


@registry.register(
    "set_instrument_preset",
    "Swap the sound of a track's instrument live: load another preset on it "
    "(a Surge XT factory patch Stem installed as 'Stem <role>: <patch>', a "
    "drum kit, any plugin preset), keeping its notes, effects and fader. "
    "Undoable (undo loads the previous preset).",
    SetInstrumentPreset, mutates=True)
def set_instrument_preset(args, ctx):
    query = preset_query(args.preset)
    result, err = _bridge_call(ctx.bridge.set_instrument_preset, args.track_id,
                               query, args.plugin)
    if err:
        out = {"error": err}
        if "surge" in err.lower() and "no preset" in err.lower():
            out["hint"] = SURGE_EXTRA_HINT
        return out
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    if out.get("undoable") is False:
        out["note"] = "no preset was loaded before, so undo cannot bring the old sound back"
    return out


# ---------------------------------------------------------------- helpers

def _chain(ctx, track_id) -> list:
    return ctx.bridge.get_plugins(track_id).get("plugins") or []


def _ensure_plugin(ctx, track_id, candidates, actions: list):
    """(index, id, name) of the first candidate on the track, adding the
    first installed one when the track has none. None if none installed."""
    chain = _chain(ctx, track_id)
    for uri, *_ in candidates:
        for p in chain:
            if p.get("id") == uri:
                return p["index"], uri, p.get("name")
    installed = {e.get("id") for e in _effects(ctx)}
    for uri, *_ in candidates:
        if uri in installed:
            r = ctx.bridge.add_effect(track_id, uri)
            actions.append(r["action_id"])
            p = r.get("plugin") or {}
            return p.get("index"), uri, p.get("name")
    return None


def _lane(ctx, track_id, plugin_index, parameter) -> list:
    try:
        auto = ctx.bridge.get_automation(track_id)
    except Exception:
        return []
    for lane in auto.get("plugins") or []:
        if lane.get("plugin_index") == plugin_index and lane.get("parameter") == parameter:
            return [(float(p["beat"]), float(p["value"])) for p in lane.get("points") or []]
    return []


def _result(actions, **extra):
    out = {"action_id": actions[0] if actions else None, **extra}
    if len(actions) > 1:
        # undoing the first id takes back everything after it too
        out["action_ids"] = actions
    return out


def sweep_points(start_beat, end_beat, from_hz, to_hz, step=0.25,
                 curve="exponential"):
    """Points for a filter sweep, spaced so that it moves evenly to the ear:
    equal steps in log-frequency (an octave takes as long at 200 Hz as at
    8 kHz), or 'ease_in' to hang low and open fast at the end, as a build
    into a drop does."""
    n = max(2, int(round((end_beat - start_beat) / step)) + 1)
    a, b = math.log(from_hz), math.log(to_hz)
    pts = []
    for i in range(n):
        x = i / (n - 1)
        if curve == "ease_in":
            x = x ** 2
        elif curve == "linear":
            hz = from_hz + (to_hz - from_hz) * (i / (n - 1))
            pts.append((start_beat + (end_beat - start_beat) * i / (n - 1), hz))
            continue
        pts.append((start_beat + (end_beat - start_beat) * i / (n - 1),
                    math.exp(a + (b - a) * x)))
    return [(round(bt, 4), round(hz, 2)) for bt, hz in pts]


def pump_points(hits, depth_db, release_beats, attack_beats=0.02):
    """A volume duck at each hit and a recovery shaped like a compressor's
    release (fast first, then easing back to 0 dB). hits: sorted beats."""
    shape = ((0.0, 1.0), (0.18, 0.62), (0.4, 0.3), (0.7, 0.1), (1.0, 0.0))
    pts = {}
    for i, h in enumerate(hits):
        nxt = hits[i + 1] if i + 1 < len(hits) else None
        rel = release_beats
        if nxt is not None:
            rel = min(rel, max(0.05, nxt - h - attack_beats - 0.01))
        if h - attack_beats >= 0:
            pts.setdefault(round(h - attack_beats, 4), 0.0)
        for f, g in shape:
            pts[round(h + f * rel, 4)] = round(-depth_db * g, 3)
    return sorted(pts.items())


# ------------------------------------------------------------ filter sweep

class FilterSweep(BaseModel):
    start_beat: float = Field(ge=0)
    end_beat: float = Field(gt=0)
    from_hz: float = Field(ge=20, le=20000)
    to_hz: float = Field(ge=20, le=20000)

    @model_validator(mode="after")
    def _order(self):
        if self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        return self


class FilterSweepArgs(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    sweeps: List[FilterSweep] = Field(
        min_length=1, max_length=32,
        description="One or more moves. Between moves the filter holds where the "
                    "last one ended; before the first it is fully open. e.g. "
                    "breakdown: [{start 128, end 160, from 18000, to 350}, "
                    "{start 176, end 192, from 350, to 18000}]")
    kind: Literal["lowpass", "highpass"] = Field(default="lowpass")
    resonance: Optional[float] = Field(
        default=None, ge=0.707, le=8,
        description="Filter resonance (Q). 0.707 is flat; 1.5-3 gives the classic "
                    "vocal 'wow' of a house sweep. Omitted: left as it is")
    curve: Literal["exponential", "ease_in", "linear"] = Field(
        default="exponential",
        description="exponential moves evenly to the ear; ease_in hangs low and "
                    "opens fast at the end (a build into a drop)")


@registry.register(
    "add_filter_sweep",
    "Filter movement on a track: open or close a low-pass (or high-pass) "
    "filter over a stretch of beats, e.g. chords that open up over 8 bars, a "
    "breakdown that closes to a muffled thud then opens into the drop. Adds a "
    "filter plugin when the track has none, sets its mode and resonance, and "
    "draws the curve on its cutoff (evenly spaced to the ear). The filter is "
    "fully open outside the moves you give. Undoable (one undo of action_id "
    "takes back the whole call).",
    FilterSweepArgs, mutates=True)
def add_filter_sweep(args, ctx):
    actions = []
    try:
        found = _ensure_plugin(ctx, args.track_id, FILTER_PLUGINS, actions)
        if found is None:
            return {"error": "no filter plugin is installed. Calf Filter (Debian/"
                             "Ubuntu: apt install calf-plugins, then restart Ardour) "
                             "is the one Stem uses."}
        index, uri, name = found
        _, freq_name, mode_name, reso_name = next(c for c in FILTER_PLUGINS if c[0] == uri)
        current = {p.get("name"): p.get("value") for p in
                   (ctx.bridge.get_plugins(args.track_id, index, True)
                    .get("plugins") or [{}])[0].get("parameters") or []}
        if current.get(mode_name) != CALF_MODES[args.kind]:
            r = ctx.bridge.set_plugin_parameter(args.track_id, index, mode_name,
                                                CALF_MODES[args.kind])
            actions.append(r["action_id"])
        if args.resonance is not None and current.get(reso_name) != args.resonance:
            r = ctx.bridge.set_plugin_parameter(args.track_id, index, reso_name,
                                                args.resonance)
            actions.append(r["action_id"])
        open_hz = 20000.0 if args.kind == "lowpass" else 20.0
        sweeps = sorted(args.sweeps, key=lambda s: s.start_beat)
        for a, b in zip(sweeps, sweeps[1:]):
            if b.start_beat < a.end_beat:
                return _result(actions, error="sweeps overlap: "
                               f"{a.start_beat:g}-{a.end_beat:g} and {b.start_beat:g}-{b.end_beat:g}")
        new = []
        for s in sweeps:
            new += sweep_points(s.start_beat, s.end_beat, s.from_hz, s.to_hz,
                                curve=args.curve)
        old = _lane(ctx, args.track_id, index, freq_name)
        lo, hi = sweeps[0].start_beat, sweeps[-1].end_beat
        kept = [(b, v) for b, v in old if b < lo - 0.02 or b > hi + 1e-6]
        pts = dict(kept)
        # hold open up to the first move unless an earlier curve says otherwise
        if not any(b < lo - 0.02 for b, _ in kept):
            pts[0.0] = open_hz
            if lo - 0.02 > 0:
                pts[round(lo - 0.02, 4)] = open_hz
        pts.update(dict(new))
        points = [{"beat": b, "value": v} for b, v in sorted(pts.items())]
        r = ctx.bridge.write_automation(args.track_id, "plugin", points,
                                        clear="all", play=True, plugin=index,
                                        plugin_parameter=freq_name)
        actions.append(r["action_id"])
    except Exception as e:
        return _result(actions, error=str(e))
    return _result(actions, track_id=args.track_id, plugin=name,
                   plugin_index=index, kind=args.kind,
                   moves=[f"beats {s.start_beat:g}-{s.end_beat:g}: "
                          f"{s.from_hz:g} Hz -> {s.to_hz:g} Hz" for s in sweeps],
                   lane_points=len(points),
                   note=f"open ({open_hz:g} Hz) before beat {lo:g}; holds "
                        f"{sweeps[-1].to_hz:g} Hz after beat {hi:g}")


# --------------------------------------------------------- sidechain pump

class PumpArgs(BaseModel):
    track_id: str = Field(description="The track that ducks: bass, chords, pad")
    start_beat: float = Field(default=0.0, ge=0)
    end_beat: float = Field(gt=0, description="Where the pumping stops")
    depth_db: float = Field(default=6.0, ge=1, le=20,
                            description="How far it ducks on each kick; 3-5 dB is "
                                        "subtle glue, 6-9 dB a clear deep house "
                                        "breath, 12+ dB a French-house pump")
    release_beats: float = Field(default=0.6, gt=0.05, le=2,
                                 description="How long it takes to come back to "
                                             "full level")
    kick_track_id: Optional[str] = Field(
        default=None,
        description="Duck on the kicks actually on this track (notes 35/36), so "
                    "fills, drops and missing kicks are followed. Omitted: on "
                    "every beat")
    every_beats: float = Field(default=1.0, gt=0.1, le=4,
                               description="Grid when kick_track_id is omitted")

    @model_validator(mode="after")
    def _order(self):
        if self.end_beat <= self.start_beat:
            raise ValueError("end_beat must be after start_beat")
        return self


@registry.register(
    "add_sidechain_pump",
    "Sidechain-style pumping: the track ducks on every kick and breathes back "
    "in, the deep house 'pump' that makes bass and chords move with the drums "
    "and keeps the kick clear. Written as automation on a gain plugin after the "
    "instrument (added when missing), so the fader stays free for fades and "
    "drops. Follows the real kicks of kick_track_id, or a beat grid. Undoable.",
    PumpArgs, mutates=True)
def add_sidechain_pump(args, ctx):
    if args.kick_track_id:
        try:
            notes = ctx.bridge.get_midi_notes(args.kick_track_id)
        except Exception as e:
            return {"error": f"could not read kicks on {args.kick_track_id}: {e}"}
        hits = sorted({round(n.start_beat, 4) for n in notes
                       if n.pitch in KICK_PITCHES
                       and args.start_beat - 1e-6 <= n.start_beat < args.end_beat})
        if not hits:
            return {"error": f"no kicks (notes 35/36) on {args.kick_track_id} between "
                             f"beats {args.start_beat:g} and {args.end_beat:g}"}
        source = f"{len(hits)} kicks on {args.kick_track_id}"
    else:
        hits, b = [], args.start_beat
        while b < args.end_beat - 1e-6:
            hits.append(round(b, 4))
            b += args.every_beats
        source = f"every {args.every_beats:g} beat(s)"
    pts = pump_points(hits, args.depth_db, args.release_beats)
    pts = [(b, v) for b, v in pts if b <= args.end_beat + args.release_beats]
    # end on unity so nothing after the stretch stays ducked
    last = pts[-1][0]
    pts.append((round(max(last + 0.01, args.end_beat), 4), 0.0))
    actions = []
    try:
        found = _ensure_plugin(ctx, args.track_id, PUMP_PLUGINS, actions)
        if found is None:
            return {"error": "no gain plugin to pump: install x42-plugins (Stereo "
                             "Balance Control) and restart Ardour, or draw the duck "
                             "on the fader with write_automation"}
        index, uri, name = found
        param = next(c[1] for c in PUMP_PLUGINS if c[0] == uri)
        r = ctx.bridge.write_automation(
            args.track_id, "plugin", [{"beat": b, "value": v} for b, v in pts],
            clear="range", play=True, plugin=index, plugin_parameter=param)
        actions.append(r["action_id"])
    except Exception as e:
        return _result(actions, error=str(e))
    return _result(actions, track_id=args.track_id, plugin=name,
                   plugin_index=index, ducks=len(hits), following=source,
                   depth_db=args.depth_db, release_beats=args.release_beats,
                   lane_points=len(pts))
