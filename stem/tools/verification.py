"""Post-execution verification and the undo journal.

Every mutating tool is measured, not trusted. The registry fingerprints the
session immediately before and after a mutating handler runs, records the pair
in a journal keyed by the action_id the tool returned, and attaches a
``verified`` block to the tool result saying what actually changed in the DAW.

Why this exists: an ``action_id`` only promises that *something* can be undone.
It does not prove the mutation landed, and it does not prove the bridge's undo
stack will put the session back. Both of those have failed in this project
before (see TOOLBOX_AUDIT.md), and a mutation that silently did not happen —
or an undo that silently reverts the wrong thing — is exactly the failure that
loses a producer's work. Fingerprints turn both into visible facts.

Cost: one ``get_session_overview`` call, plus one ``get_midi_notes``, one
``get_regions`` and one ``get_automation`` call per track named in the tool's
own arguments, on each side of a mutation. Against MockBridge that is free;
against a live Ardour it is two to eight RPC round trips. Set ``STEM_VERIFY=0`` to turn it off.
"""
import copy
import hashlib
import os
import weakref
from typing import Optional

#: fields of TrackInfo that are cheap to read and worth watching
TRACK_FIELDS = ("name", "kind", "muted", "soloed", "gain_db", "pan", "output",
                "sends")


def verification_enabled() -> bool:
    """Verification is on unless STEM_VERIFY says otherwise."""
    return os.environ.get("STEM_VERIFY", "1").strip().lower() not in (
        "0", "false", "no", "off")


def scope_from_input(raw_input) -> list:
    """Track ids this tool call talks about, so note reads stay bounded.

    Empty means "overview only" — cheap, and still catches tempo, meter,
    marker, mute, gain and track-count changes.
    """
    if not isinstance(raw_input, dict):
        return []
    ids = []
    for key in ("track_id", "target_track_id", "source_track_id", "bus_id",
                "kick_track_id", "pitch_track_id"):
        value = raw_input.get(key)
        if isinstance(value, str) and value:
            ids.append(value)
    for key in ("track_ids", "tracks"):
        extra = raw_input.get(key)
        if isinstance(extra, (list, tuple)):
            ids.extend(t for t in extra if isinstance(t, str) and t)
    seen = set()
    return [t for t in ids if not (t in seen or seen.add(t))]


# Ardour 9.8 drops some cut note-offs (bridge_impl.lua, ardour_98)
RINGING_WARNING = (
    "Ardour 9.8 bug: {n} note(s) here (may_ring_on) are cut where a region "
    "above starts, and 9.8 can drop that note-off, so the note keeps ringing "
    "until it is played again or playback stops. Fixed in Ardour after 9.8. "
    "end_ringing_notes ends each one just before the cut: it sounds the same, "
    "plays right on 9.8, and is one undo.")


def _ringing(notes) -> list:
    """(start, pitch) of the notes Ardour 9.8 may leave ringing."""
    return sorted((round(float(n.start_beat), 6), int(n.pitch))
                  for n in notes if getattr(n, "may_ring_on", None))


def ringing_added(before: Optional[dict], after: Optional[dict]) -> list:
    """Notes a mutation left at risk of ringing on (Ardour 9.8) that were
    not at risk before it."""
    if not before or not after:
        return []
    out = []
    b_all, a_all = before.get("ringing", {}), after.get("ringing", {})
    for track_id in sorted(a_all):
        had = set(map(tuple, b_all.get(track_id, [])))
        for start, pitch in a_all[track_id]:
            if (start, pitch) not in had:
                out.append({"track_id": track_id, "pitch": pitch,
                            "start_beat": start})
    return out


def _note_digest(notes) -> dict:
    """Order-independent digest of a track's notes."""
    rows = sorted(
        (round(float(n.start_beat), 6), int(n.pitch),
         round(float(n.length_beats), 6), int(n.velocity),
         int(getattr(n, "channel", 0)))
        for n in notes)
    h = hashlib.sha1(repr(rows).encode()).hexdigest()[:16]
    # rows ride along so diff() can say HOW MANY notes changed, not just
    # that the digest moved (live Ardour: quantize reported "7 notes changed
    # in place" when 3 of the 7 had moved).
    return {"count": len(rows), "digest": h, "rows": rows}


def _notes_changed(b_notes: dict, a_notes: dict) -> int:
    """How many of the notes before are not among the notes after
    (multiset difference), i.e. how many were moved or edited in place."""
    from collections import Counter
    b_rows = Counter(tuple(r) for r in b_notes.get("rows", []))
    a_rows = Counter(tuple(r) for r in a_notes.get("rows", []))
    return sum((b_rows - a_rows).values())


def fingerprint(bridge, track_ids=None) -> dict:
    """Read what the session looks like right now.

    Never raises: a bridge that cannot answer produces a fingerprint marked
    ``partial``, and verification then reports "could not check" instead of
    inventing a verdict.
    """
    fp = {"tracks": {}, "notes": {}, "partial": False, "unreadable": []}
    try:
        overview = bridge.get_session_overview()
    except Exception as e:                       # live bridge may be down
        fp["partial"] = True
        fp["unreadable"].append(f"session overview: {e}")
        return fp
    fp["tempo"] = getattr(overview, "tempo", None)
    fp["meter"] = getattr(overview, "meter", None)
    fp["playhead_seconds"] = getattr(overview, "playhead_seconds", None)
    fp["markers"] = [dict(m) if isinstance(m, dict) else {"name": str(m)}
                     for m in (getattr(overview, "markers", None) or [])]
    for t in getattr(overview, "tracks", None) or []:
        # copies: a bridge that hands out its live objects (the MockBridge's
        # sends list) would otherwise change the "before" side in place
        fp["tracks"][t.track_id] = {f: copy.deepcopy(getattr(t, f, None))
                                    for f in TRACK_FIELDS}
        fp["tracks"][t.track_id]["plugins"] = list(getattr(t, "plugins", []) or [])
    # buses are routes too: their fader, plugins and what feeds them change
    # with create_bus, route_to_bus, add_effect / add_drive on a bus
    for b in getattr(overview, "buses", None) or []:
        if not isinstance(b, dict) or not b.get("bus_id"):
            continue
        fp["tracks"][b["bus_id"]] = {
            "name": b.get("name"), "kind": "bus", "muted": b.get("muted"),
            "soloed": None, "gain_db": b.get("gain_db"), "pan": None,
            "output": list(b.get("feeds") or []) or None,
            "plugins": list(b.get("plugins") or []),
            "inputs": sorted(b.get("inputs") or []),
            "sends": copy.deepcopy(list(b.get("sends") or [])) or None}
    if "Master" in (track_ids or []) and "Master" not in fp["tracks"]:
        try:
            chain = bridge.get_plugins("Master").get("plugins") or []
            fp["tracks"]["Master"] = {"name": "Master", "kind": "bus", "muted": None,
                                      "soloed": None, "gain_db": None, "pan": None,
                                      "output": None, "plugins": list(chain)}
        except Exception:
            pass
    for track_id in (track_ids or []):
        if track_id not in fp["tracks"]:
            continue                              # unknown id: nothing to read
        if fp["tracks"][track_id].get("kind") != "midi":
            continue
        try:
            notes = bridge.get_midi_notes(track_id)
            fp["notes"][track_id] = _note_digest(notes)
            ringing = _ringing(notes)
            if ringing:
                fp.setdefault("ringing", {})[track_id] = ringing
        except Exception as e:
            fp["partial"] = True
            fp["unreadable"].append(f"notes on {track_id}: {e}")
    # region layout of the tracks in scope, where the bridge can list it:
    # moving or copying a region is a change even when no note digest moves
    get_regions = getattr(bridge, "get_regions", None)
    for track_id in (track_ids or []):
        if track_id not in fp["tracks"] or get_regions is None:
            continue
        if fp["tracks"][track_id].get("kind") == "bus":
            continue                              # a bus holds no regions
        try:
            regs = get_regions(track_id)
        except NotImplementedError:
            continue
        except Exception as e:
            fp["partial"] = True
            fp["unreadable"].append(f"regions on {track_id}: {e}")
            continue
        fp.setdefault("regions", {})[track_id] = [
            (round(float(r.get("position_beat", 0)), 6),
             round(float(r.get("length_beats", 0)), 6),
             bool(r.get("muted"))) for r in regs]
    # automation lanes of the tracks in scope: a written curve changes no
    # note, region or fader value, and without this a write_automation that
    # landed would verify as "nothing measurable changed"
    #
    # LIVE FIX (2026-10-06, 8.12 and 9.8): buses are not in the overview's
    # track list, so a bus's lanes were never read. A fade written on a bus
    # (it played: the export faded) verified as "nothing measurable changed",
    # and undoing it said restored: false although the lane came back, which
    # tells the agent to stop and alarm the user. So the lanes of every id in
    # scope are read; an id the bridge does not know is skipped as before.
    get_automation = getattr(bridge, "get_automation", None)
    for track_id in (track_ids or []):
        if get_automation is None:
            continue
        known = track_id in fp["tracks"]
        try:
            auto = get_automation(track_id)
        except NotImplementedError:
            continue
        except Exception as e:
            if not known:
                continue                          # unknown id: nothing to read
            fp["partial"] = True
            fp["unreadable"].append(f"automation on {track_id}: {e}")
            continue
        if not isinstance(auto, dict) or (not known and auto.get("error")):
            continue
        lanes = {}
        for name, lane in sorted((auto or {}).items()):
            if not isinstance(lane, dict) or "points" not in lane:
                continue
            lanes[name] = {
                "mode": lane.get("mode"),
                "points": [(round(float(p.get("beat", 0)), 4),
                            round(float(p.get("value", 0)), 3))
                           for p in lane.get("points") or []],
            }
        # plugin parameter lanes (a filter sweep, a pump) and the current
        # value of every effect parameter (set_plugin_parameter moves no lane)
        for lane in (auto or {}).get("plugins") or []:
            if not isinstance(lane, dict):
                continue
            name = f"plugin {lane.get('plugin_index')} {lane.get('plugin')} {lane.get('parameter')}"
            lanes[name] = {
                "mode": lane.get("mode"),
                "points": [(round(float(p.get("beat", 0)), 4),
                            round(float(p.get("value", 0)), 3))
                           for p in lane.get("points") or []],
            }
        values = (auto or {}).get("plugin_values")
        if isinstance(values, list) and values:
            fp.setdefault("plugin_values", {})[track_id] = sorted(map(str, values))
        fp.setdefault("automation", {})[track_id] = lanes
    return fp


def _plugin_words(plugins) -> str:
    """A plugin chain as names (the Ardour bridge's entries carry name and
    active; the mock's carry an id), e.g. "ACE Reasonable Synth, ACE Delay
    (bypassed)"."""
    words = []
    for p in plugins or []:
        if isinstance(p, dict):
            w = str(p.get("name") or p.get("id") or "?")
            if p.get("preset"):                   # a swapped preset reads as one
                w += f" [{p['preset']}]"
            if p.get("active") is False:
                w += " (bypassed)"
        else:
            w = str(p)
        words.append(w)
    return ", ".join(words) if words else "none"


def _send_words(sends) -> str:
    """[{bus_id: Reverb, level_db: -14, placement: post}] -> 'Reverb -14 dB post'"""
    if not sends:
        return "none"
    words = []
    for s in sends:
        if not isinstance(s, dict):
            words.append(str(s))
            continue
        lvl = s.get("level_db")
        lvl = "-inf" if lvl is None else f"{lvl:g}"
        words.append(f"{s.get('bus_id') or s.get('name') or '?'} {lvl} dB"
                     + (f" {s['placement']}" if s.get("placement") else ""))
    return ", ".join(words)


def diff(before: Optional[dict], after: Optional[dict]) -> dict:
    """What changed between two fingerprints, in words a producer would use."""
    out = {"changed": False, "details": []}
    if not before or not after:
        out["checked"] = False
        return out
    out["checked"] = not (before.get("partial") or after.get("partial"))

    if before.get("tempo") != after.get("tempo"):
        out["details"].append(
            f"tempo {before.get('tempo')} -> {after.get('tempo')}")
    if before.get("meter") != after.get("meter"):
        out["details"].append(
            f"meter {before.get('meter')} -> {after.get('meter')}")

    b_marks = [m.get("name") for m in before.get("markers", [])]
    a_marks = [m.get("name") for m in after.get("markers", [])]
    if b_marks != a_marks:
        added = len(a_marks) - len(b_marks)
        out["details"].append(
            f"markers {len(b_marks)} -> {len(a_marks)}"
            + (f" (+{added})" if added > 0 else ""))

    b_tracks, a_tracks = before.get("tracks", {}), after.get("tracks", {})
    for track_id in sorted(set(a_tracks) - set(b_tracks)):
        word = "bus" if a_tracks[track_id].get("kind") == "bus" else "track"
        out["details"].append(
            f"{word} added: {a_tracks[track_id].get('name')} ({track_id})")
    for track_id in sorted(set(b_tracks) - set(a_tracks)):
        word = "bus" if b_tracks[track_id].get("kind") == "bus" else "track"
        out["details"].append(
            f"{word} removed: {b_tracks[track_id].get('name')} ({track_id})")
    for track_id in sorted(set(b_tracks) & set(a_tracks)):
        for field in TRACK_FIELDS + ("plugins", "inputs"):
            b_val, a_val = b_tracks[track_id].get(field), a_tracks[track_id].get(field)
            if b_val != a_val:
                if field == "plugins":
                    out["details"].append(
                        f"{track_id}: plugins {_plugin_words(b_val)} -> "
                        f"{_plugin_words(a_val)}")
                elif field == "sends":
                    out["details"].append(
                        f"{track_id}: sends {_send_words(b_val)} -> "
                        f"{_send_words(a_val)}")
                else:
                    out["details"].append(
                        f"{track_id}.{field} {b_val!r} -> {a_val!r}")

    for track_id in sorted(set(before.get("notes", {})) | set(after.get("notes", {}))):
        b_notes = before.get("notes", {}).get(track_id)
        a_notes = after.get("notes", {}).get(track_id)
        if b_notes == a_notes:
            continue
        b_count = b_notes["count"] if b_notes else "?"
        a_count = a_notes["count"] if a_notes else "?"
        if b_notes and a_notes and b_count == a_count:
            if "rows" in b_notes and "rows" in a_notes:
                k = _notes_changed(b_notes, a_notes)
                out["details"].append(
                    f"{track_id}: {k} of {a_count} notes changed in place")
            else:
                out["details"].append(f"{track_id}: notes changed in place ({a_count} total)")
        else:
            out["details"].append(f"{track_id}: notes {b_count} -> {a_count}")

    b_regs, a_regs = before.get("regions", {}), after.get("regions", {})
    for track_id in sorted(set(b_regs) & set(a_regs)):
        b_list, a_list = b_regs[track_id], a_regs[track_id]
        if b_list == a_list:
            continue
        if len(b_list) != len(a_list):
            out["details"].append(f"{track_id}: regions {len(b_list)} -> {len(a_list)}")
        else:
            moved = sum(1 for x, y in zip(b_list, a_list) if x[:2] != y[:2])
            muted = sum(1 for x, y in zip(b_list, a_list) if x[:2] == y[:2] and x[2:] != y[2:])
            if moved:
                out["details"].append(f"{track_id}: {moved} region(s) moved or resized")
            if muted:
                out["details"].append(f"{track_id}: {muted} region(s) muted or unmuted")

    b_auto, a_auto = before.get("automation", {}), after.get("automation", {})
    for track_id in sorted(set(b_auto) & set(a_auto)):
        for lane in sorted(set(b_auto[track_id]) | set(a_auto[track_id])):
            b_lane = b_auto[track_id].get(lane) or {"mode": None, "points": []}
            a_lane = a_auto[track_id].get(lane) or {"mode": None, "points": []}
            if b_lane == a_lane:
                continue
            bits = []
            if b_lane["points"] != a_lane["points"]:
                bits.append(f"{len(b_lane['points'])} -> {len(a_lane['points'])} points")
            if b_lane["mode"] != a_lane["mode"]:
                bits.append(f"mode {b_lane['mode']} -> {a_lane['mode']}")
            out["details"].append(f"{track_id}: {lane} automation " + ", ".join(bits))

    b_vals, a_vals = before.get("plugin_values", {}), after.get("plugin_values", {})
    for track_id in sorted(set(b_vals) | set(a_vals)):
        b_set, a_set = set(b_vals.get(track_id, [])), set(a_vals.get(track_id, []))
        if b_set != a_set and track_id in b_tracks and track_id in a_tracks:
            moved = sorted(x.split("=")[0] for x in a_set - b_set)
            if moved and len(b_set) == len(a_set):
                out["details"].append(f"{track_id}: plugin setting changed: "
                                      + ", ".join(moved[:6]))
    out["changed"] = bool(out["details"])
    return out


def same(before: Optional[dict], after: Optional[dict]) -> bool:
    """True when two fingerprints describe the same session state."""
    return bool(before) and bool(after) and not diff(before, after)["changed"]


class JournalEntry:
    def __init__(self, action_id, tool, before, after, changes):
        self.action_id = action_id
        self.tool = tool
        self.before = before
        self.after = after
        self.changes = changes


class MutationJournal:
    """Ordered record of this session's mutations, per bridge.

    Kept in the tools layer on purpose: it works the same against MockBridge,
    ArdourBridge, or anything added later, and it is what lets ``undo`` say
    whether the session actually came back.
    """

    def __init__(self):
        self.entries: list = []

    def record(self, action_id, tool, before, after, changes) -> JournalEntry:
        entry = JournalEntry(action_id, tool, before, after, changes)
        self.entries.append(entry)
        return entry

    def get(self, action_id) -> Optional[JournalEntry]:
        if action_id is None:
            return self.entries[-1] if self.entries else None
        for entry in reversed(self.entries):
            if entry.action_id == action_id:
                return entry
        return None

    def forget_from(self, entry: JournalEntry) -> None:
        """Drop that entry and everything after it — undo went back past them."""
        if entry in self.entries:
            self.entries = self.entries[:self.entries.index(entry)]


_JOURNALS: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_FALLBACK: dict = {}


def journal_for(bridge) -> MutationJournal:
    """The journal for this bridge instance (one session, one journal)."""
    try:
        journal = _JOURNALS.get(bridge)
        if journal is None:
            journal = MutationJournal()
            _JOURNALS[bridge] = journal
        return journal
    except TypeError:                             # not weak-referenceable
        return _FALLBACK.setdefault(id(bridge), MutationJournal())
