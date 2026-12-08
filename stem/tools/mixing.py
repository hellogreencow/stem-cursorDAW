"""Mixing moves a producer makes on groups of tracks: buses, drive,
compression, a master chain and a designed riser.

Deep house can live on track inserts. A heavy French house drop cannot: its
weight comes from processing EVERYTHING but the kick together (one filter
closing on the whole music bus in the build, one pump ducking it on every
kick, one saturator gluing it into a loud, slightly broken whole) and from a
master chain that makes the drop the loudest thing in the track without
clipping. These tools give the agent those moves as single calls:

* ``create_bus`` / ``route_to_bus``: a stereo bus fed by tracks you name
  (their outputs go to the bus instead of the Master). The bus is then a
  track id like any other for add_effect, add_filter_sweep,
  add_sidechain_pump, write_automation (gain) and set_track_gain; the
  Master is "Master".
* ``add_send`` / ``remove_send``: aux sends from tracks into a bus at a
  level (a shared reverb or delay bus), the tracks' own outputs untouched.
* ``add_drive``: saturation / distortion with a level-compensated output,
  in four amounts (warm, gritty, heavy, broken).
* ``add_compressor``: bus or drum compression in named characters (glue,
  punch, crush) with numbers you can override.
* ``add_master_chain``: glue compressor + true-peak limiter on the Master,
  with a drive into the limiter and a ceiling under -1 dBTP.
* ``add_riser``: a designed build sweep: a noise swell (high-pass opening,
  gain rising) and optionally a pitch rise (a gliding saw climbing), both
  cut dead on the drop.

Each call is undoable as one step from its first action id.
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from .arrange import _bridge_call
from .core import registry
from .plugins import (FilterSweep, FilterSweepArgs, _effects, _result,
                      add_filter_sweep)


# ------------------------------------------------------------------ helpers

def _chain(ctx, track_id) -> list:
    return ctx.bridge.get_plugins(track_id).get("plugins") or []


def _find_effect(ctx, names):
    """The first installed effect whose name is in names (in that order)."""
    by_name = {e.get("name"): e for e in _effects(ctx)}
    for n in names:
        if n in by_name:
            return by_name[n]
    return None


def _add(ctx, track_id, names, actions, reuse=True):
    """(index, name) of a plugin from names on the track; adds the first
    installed one unless one is already there (reuse). None if none is
    installed."""
    if reuse:
        for p in _chain(ctx, track_id):
            if p.get("name") in names:
                return p["index"], p["name"]
    e = _find_effect(ctx, names)
    if e is None:
        return None
    r = ctx.bridge.add_effect(track_id, e["id"])
    actions.append(r["action_id"])
    p = r.get("plugin") or {}
    return p.get("index"), p.get("name") or e["name"]


def _set(ctx, track_id, index, values: dict, actions, applied: dict):
    for name, value in values.items():
        r = ctx.bridge.set_plugin_parameter(track_id, index, name, float(value))
        actions.append(r["action_id"])
        applied[r.get("parameter", name)] = r.get("value", value)


def _pts(pairs):
    return [{"beat": round(float(bt), 4), "value": float(v)} for bt, v in pairs]


def _undo_all(ctx, actions):
    if actions:
        try:
            ctx.bridge.undo(actions[0])
        except Exception:
            pass


# --------------------------------------------------------------------- buses

class CreateBus(BaseModel):
    name: str = Field(description="Bus name, e.g. 'Music' (everything but the kick) or "
                                  "'Drums'. It becomes the bus's id")
    tracks: List[str] = Field(default_factory=list,
                              description="Track ids whose output should go to this bus "
                                          "instead of the Master")


@registry.register(
    "create_bus",
    "Create a stereo audio bus (feeding the Master) and route tracks into it, "
    "so one effect, filter sweep, pump or fader move works on all of them: the "
    "classic French house 'music bus' (bass, chords, leads; not the kick) that "
    "is filtered in the build and pumps on every kick in the drop. The bus id "
    "works with add_effect, add_filter_sweep, add_sidechain_pump, "
    "write_automation and set_track_gain. One undo removes the bus and routes "
    "the tracks back.",
    CreateBus, mutates=True)
def create_bus(args, ctx):
    result, err = _bridge_call(ctx.bridge.create_bus, args.name, args.tracks)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    out["note"] = (f"{args.name} is fed by {', '.join(args.tracks) or 'nothing yet'} and "
                   "feeds the Master; use its id like a track's for effects and automation")
    return out


class RouteToBus(BaseModel):
    tracks: List[str] = Field(min_length=1, description="Track (or bus) ids to re-route")
    bus_id: str = Field(description="Destination bus id, or 'Master' to send them back")


@registry.register(
    "route_to_bus",
    "Send tracks' outputs to a bus (or back to 'Master') instead of where they "
    "go now. One undoable step restoring the old connections.",
    RouteToBus, mutates=True)
def route_to_bus(args, ctx):
    result, err = _bridge_call(ctx.bridge.route_to_bus, args.tracks, args.bus_id)
    if err:
        return {"error": err}
    return {k: v for k, v in result.items() if v is not None and k != "ok"}


class AddSend(BaseModel):
    tracks: List[str] = Field(min_length=1, description="Track (or bus) ids that send")
    bus_id: str = Field(description="The bus they send to, e.g. a shared 'Reverb' bus "
                                    "made with create_bus (no tracks) and a 100% wet reverb")
    level_db: float = Field(default=-12.0, ge=-60.0, le=6.0,
                            description="Send level in dB (0 = unity). A reverb send is "
                                        "usually -18 to -8; the same call on a track that "
                                        "already sends to this bus just sets its level")
    pre_fader: Optional[bool] = Field(
        default=None,
        description="True: pre-fader, the send ignores the track's fader (a fade-out "
                    "leaves the reverb). A new send is post-fader unless this is true; "
                    "an existing send keeps its place")


@registry.register(
    "add_send",
    "Add an aux send from tracks to a bus at a level, keeping their own "
    "output where it is: the way to share ONE reverb or delay between many "
    "tracks (create_bus 'Reverb' with no tracks, add_effect a reverb on it at "
    "100% wet, then add_send each track at its own amount). A track that "
    "already sends to the bus gets its level set instead (Ardour keeps one "
    "send per bus). One undoable step. get_buses / get_session_overview show "
    "every send.",
    AddSend, mutates=True)
def add_send(args, ctx):
    result, err = _bridge_call(ctx.bridge.add_send, args.tracks, args.bus_id,
                               args.level_db, args.pre_fader)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    if any(s.get("added") for s in result.get("sends") or []):
        buses = {}
        try:
            buses = {b["bus_id"]: b for b in ctx.bridge.get_buses()}
        except Exception:
            pass
        bus = buses.get(args.bus_id)
        if bus is not None and not bus.get("plugins"):
            out["hint"] = (f"{args.bus_id} has no effect on it yet, so the sends add dry "
                           "signal; add_effect a reverb or delay on it (fully wet)")
    return out


class RemoveSend(BaseModel):
    tracks: List[str] = Field(min_length=1, description="Track (or bus) ids")
    bus_id: str = Field(description="The bus their sends go to")


@registry.register(
    "remove_send",
    "Remove tracks' aux sends to a bus. One undoable step that puts each "
    "send back at its level and place.",
    RemoveSend, mutates=True)
def remove_send(args, ctx):
    result, err = _bridge_call(ctx.bridge.remove_send, args.tracks, args.bus_id)
    if err:
        return {"error": err}
    return {k: v for k, v in result.items() if v is not None and k != "ok"}


class NoArgs(BaseModel):
    pass


@registry.register(
    "get_buses",
    "List the session's buses: which tracks feed each (inputs), which send "
    "to it and how loud (sent_from), its own sends, where it goes, its fader "
    "and plugins.",
    NoArgs)
def get_buses(args, ctx):
    try:
        buses = ctx.bridge.get_buses()
    except NotImplementedError:
        buses = []
    return {"buses": buses, "count": len(buses)}


# --------------------------------------------------------------------- drive

#: Calf Saturator settings per amount. Input Gain drives the tube stage,
#: Output Gain brings the level back (measured on a saw bass in Ardour 9.8,
#: 2026-10-20: within ~1.5 dB of the dry level), Blend tilts the harmonics
#: (positive = odd, the harder edge), Tone sets the post-drive brightness.
DRIVE = {
    "warm":   {"Input Gain": 1.6, "Saturation": 2.5, "Blend": 4.0, "Tone": 5000.0,
               "Output Gain": 0.7, "Mix": 1.0},
    "gritty": {"Input Gain": 3.0, "Saturation": 5.0, "Blend": 8.0, "Tone": 3500.0,
               "Output Gain": 0.42, "Mix": 1.0},
    "heavy":  {"Input Gain": 6.0, "Saturation": 8.0, "Blend": 10.0, "Tone": 3000.0,
               "Output Gain": 0.25, "Mix": 1.0},
    "broken": {"Input Gain": 12.0, "Saturation": 10.0, "Blend": 10.0, "Tone": 2500.0,
               "Output Gain": 0.14, "Mix": 1.0},
}
#: ZynDistortion on top for "heavy"/"broken" with distort=True: Drive and
#: Level are 0..127, Type 0 is its arctangent curve, the LPF tames fizz
ZYN_DIST = {"Drive": 70.0, "Level": 52.0, "Type": 0.0, "Low-Pass Filter": 88.0,
            "High-Pass Filter": 8.0, "L/R Cross": 0.0}
SATURATORS = ["Calf Saturator", "Calf Tape Simulator", "MDA Overdrive"]


class AddDrive(BaseModel):
    track_id: str = Field(description="Track or bus id")
    amount: Literal["warm", "gritty", "heavy", "broken"] = Field(
        default="gritty",
        description="warm: glue and harmonics; gritty: an audible edge (a French house "
                    "bus); heavy: a distorted saw bass; broken: fuzz")
    mix: Optional[float] = Field(default=None, ge=0, le=1,
                                 description="Wet/dry (parallel saturation); omitted: "
                                             "the amount's default (fully wet)")
    tone_hz: Optional[float] = Field(default=None, ge=80, le=8000,
                                     description="Post-drive brightness; lower is darker")
    distort: bool = Field(default=False,
                          description="Add ZynDistortion after the saturator for real "
                                      "grit (bass riffs)")


@registry.register(
    "add_drive",
    "Saturate or distort a track or bus with its level kept about the same: "
    "the grit of a French house bass (amount 'heavy', distort=True) or the "
    "loud, slightly broken glue of a whole music bus ('gritty'). Adds Calf "
    "Saturator (and ZynDistortion with distort=True) and sets it. Undoable.",
    AddDrive, mutates=True)
def add_drive(args, ctx):
    actions, applied = [], {}
    try:
        found = _add(ctx, args.track_id, SATURATORS, actions, reuse=False)
        if found is None:
            return {"error": "no saturation plugin is installed. Calf Saturator (Debian/"
                             "Ubuntu: apt install calf-plugins, then restart Ardour) is "
                             "the one Stem uses."}
        index, name = found
        if name == "Calf Saturator":
            values = dict(DRIVE[args.amount])
            if args.mix is not None:
                values["Mix"] = args.mix
            if args.tone_hz is not None:
                values["Tone"] = args.tone_hz
            _set(ctx, args.track_id, index, values, actions, applied)
        out = {"plugin": name, "plugin_index": index, "settings": applied}
        if args.distort:
            d = _add(ctx, args.track_id, ["ZynDistortion"], actions, reuse=False)
            if d is None:
                out["note"] = "ZynDistortion is not installed (apt install zynaddsubfx-lv2)"
            else:
                dist = {}
                _set(ctx, args.track_id, d[0], ZYN_DIST, actions, dist)
                out["distortion"] = {"plugin": d[1], "plugin_index": d[0], "settings": dist}
        return _result(actions, **out)
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"{type(e).__name__}: {e}"}


# --------------------------------------------------------------- compressor

COMP = {
    # glue: slow attack, moderate ratio: a bus that moves as one
    "glue":  {"Attack": 30.0, "Release": 150.0, "Knee": 4.0, "Ratio": 2.0,
              "Threshold": -16.0, "Makeup": 3.0},
    # punch: lets the transient through, then clamps: kick and clap that hit
    "punch": {"Attack": 12.0, "Release": 80.0, "Knee": 2.0, "Ratio": 4.0,
              "Threshold": -20.0, "Makeup": 5.0},
    # crush: fast and hard: the squashed, breathing clap / room sound
    "crush": {"Attack": 0.5, "Release": 60.0, "Knee": 0.0, "Ratio": 12.0,
              "Threshold": -30.0, "Makeup": 10.0},
}
COMPRESSORS = ["ACE Compressor (stereo)", "ACE Compressor"]


class AddCompressor(BaseModel):
    track_id: str = Field(description="Track or bus id ('Master' too)")
    character: Literal["glue", "punch", "crush"] = Field(default="glue")
    threshold_db: Optional[float] = Field(default=None, ge=-60, le=0)
    ratio: Optional[float] = Field(default=None, ge=1, le=20)
    makeup_db: Optional[float] = Field(default=None, ge=0, le=30)
    attack_ms: Optional[float] = Field(default=None, ge=0.1, le=100)
    release_ms: Optional[float] = Field(default=None, ge=1, le=2000)


@registry.register(
    "add_compressor",
    "Compress a track or bus in a named character: glue (a bus that moves as "
    "one), punch (drums that hit), crush (the squashed, breathing clap). "
    "Adds Ardour's own ACE Compressor and sets it; any number can be "
    "overridden. Undoable.",
    AddCompressor, mutates=True)
def add_compressor(args, ctx):
    actions, applied = [], {}
    values = dict(COMP[args.character])
    for field, name in (("threshold_db", "Threshold"), ("ratio", "Ratio"),
                        ("makeup_db", "Makeup"), ("attack_ms", "Attack"),
                        ("release_ms", "Release")):
        v = getattr(args, field)
        if v is not None:
            values[name] = v
    try:
        found = _add(ctx, args.track_id, COMPRESSORS, actions, reuse=False)
        if found is None:
            return {"error": "no compressor found (ACE Compressor ships with Ardour)"}
        index, name = found
        _set(ctx, args.track_id, index, values, actions, applied)
        return _result(actions, plugin=name, plugin_index=index, character=args.character,
                       settings=applied)
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"{type(e).__name__}: {e}"}


# ------------------------------------------------------------- master chain

LIMITERS = ["x42-dpl - Digital Peak Limiter Stereo", "Calf Limiter", "MDA Limiter"]
EQS = ["ACE EQ"]
#: soft clippers for add_master_chain(clip_db=...) (the name's typo is Calf's)
CLIPPERS = ["Calf Psychoachoustic Clipper"]
#: The master's air shelf. Measured 2026-10-24 on the Diplo drop (LIVE_ARDOUR.md
#: "Top end"), which sat 14.8 dB under its total from 3 to 10 kHz: 4 dB at
#: 6 kHz lifted 3-10 kHz by 1.5 dB and 10-20 kHz by 2.7 dB while 2-5 kHz (the
#: harsh band) moved 0.2 dB and the loudness 0.1 LU. A shelf cannot fix a dark
#: source; it is a sane default, not a cure.
AIR_DB = 4.0
AIR_HZ = 6000.0


class MasterChain(BaseModel):
    track_id: Literal["Master"] = Field(default="Master", description="Always the Master bus")
    drive_db: float = Field(default=4.0, ge=-10, le=30,
                            description="Gain into the limiter: how much louder the "
                                        "loudest parts get (and how hard they're limited)")
    ceiling_db: float = Field(default=-2.5, ge=-10, le=0,
                              description="Limiter ceiling, true-peak detection on. "
                                          "Measured: a -1.2 ceiling came out at -0.56 "
                                          "dBTP after 256k MP3 encoding (2026-10-20); "
                                          "with the air shelf on, a -2.0 ceiling came "
                                          "out at -0.8 dBTP (2026-10-24: the brighter "
                                          "top overshoots 1.1 dB in the encoder), so "
                                          "-2.5")
    glue: bool = Field(default=True, description="A gentle 2:1 compressor before the limiter")
    clip_db: Optional[float] = Field(default=None, ge=-24, le=0, description=(
        "A soft clipper (Calf PsyClipper, auto-level off, unity gain) at this level in dBFS "
        "after the air shelf, before the glue compressor and the limiter, so the "
        "limiter works less on the loudest transients. None = no clipper. Measured "
        "2026-11-08 on the dark drop at -10 LUFS: clipping 3 dB under the mix's peak "
        "bought +0.15 dB crest, 6 dB none (LIVE_ARDOUR.md 'Dark drop punch')"))
    glue_threshold_db: float = Field(default=-12.0, ge=-60, le=0)
    air_db: float = Field(default=AIR_DB, ge=0, le=8,
                          description="High shelf (ACE EQ) before the compressor: lifts "
                                      "the air band so a dense drop is not dark above "
                                      "3 kHz. 0 = no EQ. Measured default, see "
                                      "LIVE_ARDOUR.md 'Top end'")
    air_hz: float = Field(default=AIR_HZ, ge=2000, le=16000,
                          description="Shelf corner frequency")


@registry.register(
    "add_master_chain",
    "Master the session inside Ardour: an air shelf (ACE EQ high shelf, "
    "air_db at air_hz; 0 turns it off), an optional glue compressor and a "
    "true-peak limiter on the Master bus (clip_db adds a soft clipper before them), "
    "driven by drive_db with a ceiling "
    "under -1 dBTP, so the export is loud and never clips. Raise drive_db "
    "for a louder drop (measure the export: each dB of drive is ~1 LU on "
    "material that is already being limited, less on quiet parts, which is "
    "what keeps the breakdown quieter). Undoable.",
    MasterChain, mutates=True)
def add_master_chain(args, ctx):
    actions, out = [], {}
    try:
        if args.air_db > 0:
            applied = {}
            q = _add(ctx, "Master", EQS, actions, reuse=False)
            if q is not None:
                _set(ctx, "Master", q[0], {
                    "Filter L": 0, "Filter 1": 0, "Filter 2": 0, "Filter 3": 0,
                    "Filter 4": 0, "Filter H": 1, "Frequency H": args.air_hz,
                    "Gain H": args.air_db, "Enable": 1}, actions, applied)
                out["air"] = {"plugin": q[1], "plugin_index": q[0], "settings": applied}
            else:
                out["air"] = {"skipped": "ACE EQ not found"}
        if args.clip_db is not None:
            applied = {}
            k = _add(ctx, "Master", CLIPPERS, actions, reuse=False)
            if k is not None:
                _set(ctx, "Master", k[0], {"Auto-level": 0, "Input Gain": 1.0, "Output Gain": 1.0,
                                           "Clip Level": max(0.0625, 10 ** (args.clip_db / 20.0))},
                     actions, applied)
                out["clipper"] = {"plugin": k[1], "plugin_index": k[0], "clip_db": args.clip_db,
                                  "settings": applied}
            else:
                out["clipper"] = {"skipped": "no soft clipper installed (Calf PsyClipper: apt install calf-plugins)"}
        if args.glue:
            applied = {}
            c = _add(ctx, "Master", COMPRESSORS, actions, reuse=False)
            if c is not None:
                vals = dict(COMP["glue"])
                vals.update({"Threshold": args.glue_threshold_db, "Makeup": 1.0})
                _set(ctx, "Master", c[0], vals, actions, applied)
                out["compressor"] = {"plugin": c[1], "plugin_index": c[0], "settings": applied}
        lim = _add(ctx, "Master", LIMITERS, actions, reuse=False)
        if lim is None:
            _undo_all(ctx, actions)
            return {"error": "no limiter installed (x42-dpl: apt install x42-plugins)"}
        applied = {}
        if lim[1].startswith("x42-dpl"):
            _set(ctx, "Master", lim[0], {"Input Gain": args.drive_db,
                                         "Threshold": args.ceiling_db,
                                         "True Peak": 1.0, "Release Time": 0.06},
                 actions, applied)
        out["limiter"] = {"plugin": lim[1], "plugin_index": lim[0], "settings": applied}
        out["note"] = ("measure the export (LUFS per section, true peak) and move "
                       "drive_db with set_plugin_parameter 'Input Gain'")
        return _result(actions, **out)
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"{type(e).__name__}: {e}"}


# -------------------------------------------------------------------- riser

class AddRiser(BaseModel):
    track_id: str = Field(description="Noise track (an instrument that swells: zyn "
                                      "'Noises: 0006-Wind', or any noise patch)")
    start_beat: float = Field(ge=0)
    end_beat: float = Field(gt=0, description="The drop: everything stops here")
    noise_pitch: int = Field(default=60, ge=0, le=127)
    pitch_track_id: Optional[str] = Field(
        default=None,
        description="Optional second track for a pitch rise: a saw synth. Calf "
                    "Monosynth gets legato + portamento so it glides")
    from_pitch: int = Field(default=45, ge=0, le=127,
                            description="Pitch rise start (MIDI note)")
    rise_semitones: int = Field(default=24, ge=1, le=48)
    from_hz: float = Field(default=200, ge=20, le=20000,
                           description="Noise high-pass at the start")
    to_hz: float = Field(default=9000, ge=20, le=20000,
                         description="Noise high-pass at the end")
    from_db: float = Field(default=-24, ge=-60, le=0, description="Swell start level")
    noise_db: float = Field(default=0.0, ge=-40, le=6,
                            description="Noise level at the top of the swell (its fader "
                                        "follows the curve, so this IS its level)")
    pitch_db: float = Field(default=-8.0, ge=-40, le=6,
                            description="Pitch-rise level at the top")

    @model_validator(mode="after")
    def _order(self):
        if self.end_beat - self.start_beat < 2:
            raise ValueError("a riser needs at least 2 beats")
        return self


@registry.register(
    "add_riser",
    "A designed build sweep into a drop: a noise swell whose high-pass opens "
    "(from_hz to to_hz, ease-in) while its level climbs (from_db to 0 dB), "
    "plus optionally a saw that glides up rise_semitones on a second track "
    "with its low-pass opening. Both are cut dead on end_beat, so the drop "
    "hits into space. Writes notes, filter curves and gain curves; one undo "
    "of action_id takes it all back.",
    AddRiser, mutates=True)
def add_riser(args, ctx):
    from ..bridge.base import MidiNote
    actions, out = [], {}
    a, b = args.start_beat, args.end_beat
    span = b - a
    try:
        aid = ctx.bridge.insert_midi_notes(args.track_id, [MidiNote(
            pitch=args.noise_pitch, start_beat=a, length_beats=round(span - 0.02, 4),
            velocity=110, channel=0)])
        actions.append(aid)
        r = add_filter_sweep(FilterSweepArgs(
            track_id=args.track_id, kind="highpass", resonance=2.0, curve="ease_in",
            sweeps=[FilterSweep(start_beat=a, end_beat=b - 0.05,
                                from_hz=args.from_hz, to_hz=args.to_hz)]), ctx)
        if r.get("error"):
            raise RuntimeError(r["error"])
        actions.extend(r.get("action_ids") or [r["action_id"]])
        top = args.noise_db
        pts = [(a, args.from_db + top), (a + span * 0.5, args.from_db * 0.45 + top),
               (a + span * 0.85, args.from_db * 0.12 + top), (b - 0.03, top), (b, -90.0)]
        aid = ctx.bridge.write_automation(args.track_id, "gain", _pts(pts))
        actions.append(aid["action_id"] if isinstance(aid, dict) else aid)
        out["noise"] = {"track_id": args.track_id, "highpass": [args.from_hz, args.to_hz],
                        "gain_db": [args.from_db + top, top], "cut_at": b}
        if args.pitch_track_id:
            p = args.pitch_track_id
            chain = _chain(ctx, p)
            glide = False
            if chain and "Monosynth" in str(chain[0].get("name")):
                beat_ms = 60000.0 / max(40.0, float(ctx.bridge.get_session_overview().tempo))
                for name, value in (("Legato Mode", 1.0), ("Portamento", min(2000.0, beat_ms))):
                    rr = ctx.bridge.set_plugin_parameter(p, 0, name, value)
                    actions.append(rr["action_id"])
                glide = True
            # one overlapping note per beat, each a step higher: with legato
            # and portamento it is one continuous rise; without, a staircase
            steps = max(2, int(span))
            notes = []
            for i in range(steps):
                st = a + span * i / steps
                pitch = args.from_pitch + round(args.rise_semitones * (i + 1) / steps)
                ln = span / steps + (0.25 if i < steps - 1 else -0.05)
                notes.append(MidiNote(pitch=min(127, pitch), start_beat=round(st, 4),
                                      length_beats=round(ln, 4), velocity=100, channel=0))
            actions.append(ctx.bridge.insert_midi_notes(p, notes))
            r = add_filter_sweep(FilterSweepArgs(
                track_id=p, kind="lowpass", resonance=3.0, curve="ease_in",
                sweeps=[FilterSweep(start_beat=a, end_beat=b - 0.05, from_hz=300,
                                    to_hz=14000)]), ctx)
            if r.get("error"):
                raise RuntimeError(r["error"])
            actions.extend(r.get("action_ids") or [r["action_id"]])
            aid = ctx.bridge.write_automation(p, "gain", _pts([
                (a, args.from_db + args.pitch_db), (b - 0.03, args.pitch_db), (b, -90.0)]))
            actions.append(aid["action_id"] if isinstance(aid, dict) else aid)
            out["pitch"] = {"track_id": p, "from": args.from_pitch, "level_db": args.pitch_db,
                            "to": args.from_pitch + args.rise_semitones,
                            "glide": glide, "notes": len(notes), "cut_at": b}
        return _result(actions, **out)
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------- saw stack

JX10 = "http://drobilla.net/plugins/mda/JX10"
#: Measured 2026-10-24 on 8.12 (LIVE_ARDOUR.md "Wide saw stack"): two JX10
#: copies, each two saws +12 / +24 cents apart (OSC Fine), the copies tuned
#: -4 / +4 cents (Tuning 0.48 / 0.52), filter open, panned +-0.85: L/R
#: correlation 0.34 against 0.65 for zyn Hard Saw, +2.9 dB above 2 kHz and
#: +4.9 dB above 5 kHz, but twice the beating (14 vs 7 dB envelope swing) and
#: 2 dB lost in a mono sum. An option, not the default: nobody has listened.
SAW_STACK_BASE = {"OSC Mix": 0.5, "OSC Tune": 0.5, "Glide": 0.0, "Vibrato": 0.5,
                  "VCF Freq": 1.0, "VCF Reso": 0.15, "VCF Env": 0.3, "ENV Att": 0.0,
                  "ENV Dec": 0.5, "ENV Sus": 0.8, "ENV Rel": 0.3, "Octave": 0.5}
SAW_STACK_SIDES = (("L", {"OSC Fine": 0.56}, -1), ("R", {"OSC Fine": 0.63}, 1))


class SawStack(BaseModel):
    name: str = Field(default="Saw Stack", description="Base name: tracks '<name> L' and "
                                                       "'<name> R' feed a bus '<name>'")
    detune_cents: float = Field(default=4.0, ge=0, le=25,
                                description="Each copy's tuning off centre (one flat, "
                                            "one sharp); about 1 cent per 0.005 of JX10 "
                                            "Tuning, measured")
    width: float = Field(default=0.85, ge=0, le=1, description="Pan of each copy, 0-1")


@registry.register(
    "create_saw_stack",
    "A wide detuned saw stack for French house / big room chords: two MDA JX10 "
    "tracks ('<name> L' and '<name> R'), detuned against each other and panned "
    "apart, summed on a bus '<name>' (filter, pump and fader go on the bus). "
    "Write the SAME chords on both tracks (insert_chords twice). Measured wider "
    "and brighter than zyn Hard Saw, with more beating; an option, not the "
    "default. One undo of action_id removes it all.",
    SawStack, mutates=True)
def create_saw_stack(args, ctx):
    actions, tracks = [], []
    tune = args.detune_cents * 0.005
    try:
        for side, extra, sign in SAW_STACK_SIDES:
            name = f"{args.name} {side}"
            r = registry.execute("create_midi_track", {"name": name, "instrument_id": JX10}, ctx)
            if r.get("error"):
                raise RuntimeError(r["error"])
            actions.append(r["action_id"])
            tid = r["track_id"]
            tracks.append(tid)
            params = dict(SAW_STACK_BASE, **extra)
            params["Tuning"] = 0.5 + sign * tune
            for k, v in params.items():
                rr = ctx.bridge.set_plugin_parameter(tid, 0, k, float(v))
                actions.append(rr["action_id"])
            aid = ctx.bridge.write_automation(tid, "pan", _pts([(0, sign * args.width)]))
            actions.append(aid["action_id"] if isinstance(aid, dict) else aid)
        result, err = _bridge_call(ctx.bridge.create_bus, args.name, tracks)
        if err:
            raise RuntimeError(err)
        actions.append(result.get("action_id") if isinstance(result, dict) else result)
        bus = (result.get("bus_id") if isinstance(result, dict) else None) or args.name
        return _result([a for a in actions if a], track_ids=tracks, bus_id=bus,
                       detune_cents=args.detune_cents, width=args.width,
                       next="insert_chords on both tracks with the same chords; "
                            "filter / pump / gain on the bus")
    except Exception as e:
        _undo_all(ctx, actions)
        return {"error": f"{type(e).__name__}: {e}"}
