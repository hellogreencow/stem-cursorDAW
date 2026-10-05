"""Arrangement tools: see a track's regions, move one, copy one.

This is the "arrange this loop into a full track structure" layer from
PLAN.md (``duplicate_region`` / ``move_region``). A region is addressed by
its index in ``list_regions`` (0 = the earliest on the timeline), because
that is what the agent just read; indexes shift after a move or a copy, so
read the list again before the next region edit.

All beats are session-absolute, the same frame as get_midi_notes. Each
mutation is one undoable action.
"""
from typing import Optional

from pydantic import BaseModel, Field

from .core import registry


class TrackOnly(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")


class MoveRegion(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    region_index: int = Field(ge=0, description="Index from list_regions (0 = earliest)")
    to_beat: float = Field(ge=0, description="Session beat the region should start on")


class DuplicateRegion(BaseModel):
    track_id: str = Field(description="Track id from get_session_overview")
    region_index: int = Field(ge=0, description="Index from list_regions (0 = earliest)")
    times: int = Field(default=1, ge=1, le=64,
                       description="How many copies, placed end to end")
    at_beat: Optional[float] = Field(
        default=None, ge=0,
        description="Where the first copy starts; default: right where the region ends")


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
    "List a track's regions in timeline order: index, position_beat, "
    "length_beats, end_beat, kind and how many MIDI notes each shows. Use the "
    "index with move_region and duplicate_region. For MIDI: layer (higher "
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
    "Region indexes can change afterwards; call list_regions again.",
    MoveRegion, mutates=True)
def move_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.move_region, args.track_id,
                               args.region_index, args.to_beat)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)


@registry.register(
    "duplicate_region",
    "Copy one region end to end, `times` times — e.g. a 4-bar loop times=3 "
    "fills 16 bars. One undo removes every copy. Each MIDI copy has its own "
    "notes, so a fill can go into just one of them.",
    DuplicateRegion, mutates=True)
def duplicate_region(args, ctx):
    before = _hidden_total(ctx, args.track_id)
    result, err = _bridge_call(ctx.bridge.duplicate_region, args.track_id,
                               args.region_index, times=args.times,
                               at_beat=args.at_beat)
    if err:
        return {"error": err}
    out = {k: v for k, v in result.items() if v is not None and k != "ok"}
    return _with_layering(ctx, args.track_id, before, out)
