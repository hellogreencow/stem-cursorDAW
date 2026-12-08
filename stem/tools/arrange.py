"""Arrangement tools: see a track's regions; move, copy, split, mute or remove one.

This is the "arrange this loop into a full track structure" layer from
PLAN.md (``duplicate_region`` / ``move_region``). A region is addressed by
its ``region_id`` from ``list_regions``: Ardour's own id for the region,
which stays the same through moves, copies and undo. Indexes (0 = the
earliest on the timeline) still work, but they shift whenever a move or a
copy changes the order, so a later "move the second copy" could hit the
wrong region; when both are given, the id wins. A copy's id comes back
from duplicate_region, so the next edit needs no re-read.

All beats are session-absolute, the same frame as get_midi_notes. Each
mutation is one undoable action.
"""
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from .core import registry


class TrackOnly(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")


_REGION_ID = ("region_id from list_regions (or from duplicate_region's "
              "copy_region_ids). Stays the same after moves and copies; "
              "prefer it over region_index")
_REGION_INDEX = ("Index from list_regions (0 = earliest). Shifts after a "
                 "move or copy; ignored when region_id is given")


class RegionRef(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    region_id: Optional[str] = Field(default=None, description=_REGION_ID)
    region_index: Optional[int] = Field(default=None, ge=0, description=_REGION_INDEX)

    @model_validator(mode="after")
    def _one_region(self):
        if self.region_id is None and self.region_index is None:
            raise ValueError("give region_id (from list_regions) or region_index")
        if self.region_id is not None:
            self.region_id = str(self.region_id).strip()
            if not self.region_id:
                raise ValueError("region_id is empty")
        return self


class MoveRegion(RegionRef):
    to_beat: float = Field(ge=0, description="Session beat the region should start on")


class DuplicateRegion(RegionRef):
    times: int = Field(default=1, ge=1, le=64,
                       description="How many copies, placed end to end")
    at_beat: Optional[float] = Field(
        default=None, ge=0,
        description="Where the first copy starts; default: right where the region ends")


class MuteRegion(RegionRef):
    muted: bool = Field(default=True, description="true mutes the region, false unmutes it")


class SplitRegion(RegionRef):
    at_beat: float = Field(gt=0, description="Session beat to split at; must be inside the region")


def _bridge_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs), None
    except NotImplementedError as e:
        return None, str(e) or "this bridge cannot do that"
    except (KeyError, ValueError, RuntimeError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
        return None, str(msg).replace("ardour bridge: ", "")


def _hidden_total(ctx, track_id):
    """How many notes on the track sit in a region but do not play (see
    get_midi_notes). None when the bridge cannot say."""
    try:
        regions = ctx.bridge.get_regions(track_id)
    except Exception:
        return None
    counts = [g.get("hidden_notes") for g in regions if isinstance(g, dict)]
    if not counts or any(c is None for c in counts):
        return None
    return sum(counts)


def _with_layering(ctx, track_id, before, out):
    """A move or copy can land a region over others. Ardour then plays only
    the top one where they overlap, so notes underneath go silent; say so."""
    after = _hidden_total(ctx, track_id)
    if before is None or after is None:
        return out
    if after > before:
        out["notes_now_hidden"] = after - before
        out["layering_note"] = (
            f"{after - before} note(s) on this track no longer play: the region now "
            "sits on top of another one, and Ardour plays only the top region where "
            "they overlap. Move it clear, or undo, if that wasn't the idea.")
    elif after < before:
        out["notes_now_audible"] = before - after
    return out


@registry.register(
    "list_regions",
    "List a track's regions in timeline order: region_id, index, "
    "position_beat, length_beats, end_beat, kind and how many MIDI notes each "
    "shows. Pass region_id to move_region and duplicate_region: it stays the "
    "same after moves and copies, where index shifts. For MIDI: layer (higher "
    "plays on top where regions overlap), muted, opaque and hidden_notes "
    "(notes in it that do not play).",
    TrackOnly)
def list_regions(args, ctx):
    regions, err = _bridge_call(ctx.bridge.get_regions, args.track_id)
    if err:
        return {"error": err}
    return {"track_id": args.track_id, "regions": regions}


@registry.register(
    "move_region",
    "Move one region (and the notes in it) so it starts on to_beat. Undoable. "
    "Name it by region_id. Other regions' indexes can change afterwards; "
    "their ids do not.",
    MoveRegion, mutates=True)
def move_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.move_region, args.track_id,
                               args.region_index, args.to_beat,
                               region_id=args.region_id)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)


@registry.register(
    "duplicate_region",
    "Copy one region end to end, `times` times — e.g. a 4-bar loop times=3 "
    "fills 16 bars. One undo removes every copy. Each MIDI copy has its own "
    "notes, so a fill can go into just one of them. Returns copy_region_ids "
    "(timeline order), so the next edit can name a copy straight away.",
    DuplicateRegion, mutates=True)
def duplicate_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.duplicate_region, args.track_id,
                               args.region_index, times=args.times,
                               at_beat=args.at_beat, region_id=args.region_id)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)


def _bar_span(ctx, a, b):
    """'bars 13-14' for the beats [a, b) when both are on bar lines of the
    session meter, else ''."""
    from .core import _parse_meter
    try:
        bpb = float(_parse_meter(ctx.bridge.get_session_overview().meter)[0]) or 4.0
    except Exception:
        bpb = 4.0
    first, last = a / bpb + 1, b / bpb
    if abs(first - round(first)) > 1e-6 or abs(last - round(last)) > 1e-6:
        return ""
    first, last = int(round(first)), int(round(last))
    return f"bar {first}" if first == last else f"bars {first}-{last}"


@registry.register(
    "set_region_muted",
    "Mute (or with muted=false unmute) one region: it stays where it is with "
    "its notes and plays nothing. The way to take a part out of a section: "
    "a drop, a break, \"no bass in the chorus\". Undoable. If the region is "
    "longer than the section, split_region it at the section's edges first "
    "and mute the piece. Returns the beats it covers (from_beat-to_beat).",
    MuteRegion, mutates=True)
def set_region_muted(args, ctx):
    result, err = _bridge_call(ctx.bridge.set_region_muted, args.track_id,
                               args.region_index, muted=args.muted,
                               region_id=args.region_id)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    a, b = out.get("from_beat"), out.get("to_beat")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        bars = _bar_span(ctx, a, b)
        out["span_note"] = (f"{'silent' if args.muted else 'playing again'} from beat "
                            f"{a:g} to {b:g}" + (f" ({bars})" if bars else ""))
    return out


@registry.register(
    "remove_region",
    "Delete one region and the notes in it from a track. Undo puts the same "
    "region back (same region_id). Prefer set_region_muted when the part "
    "should only be silent for a while; use this when it should be gone.",
    RegionRef, mutates=True)
def remove_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.remove_region, args.track_id,
                               args.region_index, region_id=args.region_id)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)


@registry.register(
    "split_region",
    "Split one region in two at at_beat (a session beat inside it), like "
    "Ardour's split. The region is replaced by two with new ids "
    "(new_region_ids, in timeline order; pieces gives each one's beats). A "
    "note crossing the split stops there. Undo puts the original back. Use "
    "it to mute or remove just part of a loop, e.g. a 2-bar drop inside a "
    "4-bar region: split at both edges, then set_region_muted the middle.",
    SplitRegion, mutates=True)
def split_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.split_region, args.track_id,
                               args.region_index, at_beat=args.at_beat,
                               region_id=args.region_id)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)
