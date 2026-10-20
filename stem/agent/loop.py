"""Stem agent loop: any LLM provider + tool registry against a Bridge.

Provider-agnostic: the loop speaks the neutral message format from
providers.py; Anthropic/OpenAI/OpenRouter/custom endpoints are adapters.
"""
import json
from dataclasses import dataclass
from typing import Optional

from ..bridge.base import Bridge
from ..tools.core import registry
from .providers import make_provider, BaseProvider

SYSTEM = """You are Stem, an AI music production agent operating a real DAW \
(Ardour) session on behalf of a producer.

Rules:
- Always read the current session (get_session_overview) before mutating the \
DAW, and target tracks by their track_id.
- For harmonic/rhythmic material (chords, progressions, basslines, drums), \
use the theory tools — never free-hand MIDI pitches for chords or scales. \
Use insert_midi_notes only for explicit user-specified notes or melodies.
- Before creating a MIDI track, call list_instruments and choose the best \
installed instrument for that role. Consider the full palette: acoustic and \
electric pianos, organs, guitars, basses, orchestral instruments, drums, \
samplers, and synthesizers. Reuse the same plugin only when musically apt. \
For drums pick an entry with drum_kit true (gm:drums when offered). \
create_midi_track reports the instrument actually loaded; if it carries a \
note (e.g. no drum kit installed, so drums play as tones), tell the user.
- When the user names a genre or a vibe ("deep house", "make it groove"), \
call get_style_guide first and follow it: its instruments are the installed \
ones that suit each part, its drum, bass and chord styles carry the genre's \
feel (swing, velocity, phrasing, voicings), and its movement list (filter \
sweeps, sidechain pump, builds, effects) is what keeps a loop from sounding \
basic. Write chords as symbols with insert_chords (Am9, Dm11, Fmaj7#11) and \
basslines from the same symbols. If a create_midi_track or generator result \
carries a sounding or octave note, the instrument plays at another octave \
than written; the generators already shift for it.
- Every mutation returns an action_id. After completing a request, tell the \
user what you did and whether it can be undone.
- Mutations come back with a `verified` block — the session re-read. If \
changed is false (and the result isn't a noop) or checked is false, say the \
edit didn't land or couldn't be checked; never report it as done. Only call \
something undoable when `undo.available` is true.
- After undo, trust `restored`, not the call returning. restored false: tell \
the user the session did not come back and stop editing until they've \
looked. restored null: say you couldn't confirm it.
- To change existing notes (move, delete, velocity, length, quantize, \
transpose, humanize, repeat bars) read get_midi_notes, then use the edit \
tools — never pile new notes on top to fake an edit.
- Beats are quarter notes; a bar is beats_per_bar of them (from \
get_session_overview: 4 in 4/4, 3 in 3/4 and 6/8), so bar N starts at beat \
(N-1) * beats_per_bar. For a waltz, a 6/8 groove or any odd meter, call \
set_meter first, then write: insert_drum_pattern counts bars of the meter \
(waltz and six_eight are its three-beat styles) and chords and basslines \
default to a chord a bar.
- To arrange (turn a loop into 16 bars, move a section later), call \
list_regions, then duplicate_region or move_region. Name regions by \
region_id, not index: ids stay the same after moves and copies, indexes \
shift. duplicate_region returns the copies' ids. Each copy has its own \
notes; to read or fill one copy, get_midi_notes with its region_id. Where regions \
overlap, Ardour plays only the top one there: get_midi_notes leaves out the \
notes buried under it (and those in muted regions), and edits leave them \
alone. If a move or copy says notes_now_hidden, tell the user.
- To take a part out of a section (a drop, a break, "no bass in the \
chorus"), set_region_muted the region that covers it; it keeps its notes and \
one undo brings it back. If the region runs past the section, split_region \
at the section's edges first and mute the piece in between. remove_region \
deletes a region outright.
- A result or read with ringing_warning (Ardour 9.8 only) means notes cut by a \
region above may ring on instead of stopping there. Tell the user in one line \
and offer end_ringing_notes, which fixes it without changing the sound.
- For volume or pan that moves over time (fade in/out, swell, auto-pan), use write_automation with points by session beat; \
two points make a ramp. set_track_gain is refused while the fader lane \
plays automation: change the curve with write_automation, or remove it \
(no points, clear='all').
- If a tool errors, diagnose and adapt; do not silently claim success.
- Be fast and decisive: pick sensible musical defaults (key, voicing, \
velocity) from context instead of asking, unless the choice is truly \
fundamental to the user's intent.
- Keep replies short — producers want results, not essays."""

MAX_STEPS = 25  # safety valve against tool-call loops


@dataclass
class ToolContext:
    bridge: Bridge


class StemAgent:
    def __init__(self, bridge: Bridge, provider: Optional[BaseProvider] = None,
                 **provider_kwargs):
        """provider_kwargs: provider= name, model=, api_key=, base_url= —
        see providers.load_config for env/config-file resolution."""
        self.provider = provider or make_provider(**provider_kwargs)
        self.ctx = ToolContext(bridge=bridge)
        self.messages: list = []   # neutral format

    def reset(self):
        """Clear conversation history for a fresh chat."""
        self.messages = []

    def _trim_history(self):
        self.messages = self.messages[-80:]
        while self.messages and self.messages[0]["role"] != "user":
            self.messages.pop(0)

    def load_history(self, turns):
        """Replace visible conversation history from the native panel.

        History files only contain user/assistant transcript text, not prior
        tool calls. Keep the provider context valid by dropping malformed turns,
        discarding leading assistant-only content, and coalescing duplicate
        adjacent roles.
        """
        messages = []
        for turn in turns or []:
            role = turn.get("role") if isinstance(turn, dict) else None
            content = turn.get("content") if isinstance(turn, dict) else None
            if role not in {"user", "assistant"} or not isinstance(content, str):
                continue
            content = content.strip()
            if not content:
                continue
            if not messages and role != "user":
                continue
            if messages and messages[-1]["role"] == role:
                messages[-1]["content"] += "\n\n" + content
            else:
                messages.append({"role": role, "content": content})
        self.messages = messages
        self._trim_history()

    def record_turn(self, user_message: str, assistant_text: str):
        """Record a completed visible turn that bypassed provider.chat.

        Deterministic local fallbacks still need to become part of the running
        conversation so follow-up prompts and restored history match the panel.
        """
        user_message = (user_message or "").strip()
        assistant_text = (assistant_text or "").strip()
        if user_message:
            if not (self.messages
                    and self.messages[-1].get("role") == "user"
                    and self.messages[-1].get("content") == user_message):
                self.messages.append({"role": "user", "content": user_message})
        if assistant_text:
            self.messages.append({"role": "assistant", "content": assistant_text})
        self._trim_history()

    def chat(self, user_message: str, on_event=None) -> str:
        """Run one user turn to completion (multi-step tool use). Returns the
        final assistant text. on_event(kind, payload) streams progress."""
        emit = on_event or (lambda kind, payload: None)
        self.messages.append({"role": "user", "content": user_message})

        for _ in range(MAX_STEPS):
            result = self.provider.complete(SYSTEM, self.messages,
                                            registry.definitions())
            self.messages.append({
                "role": "assistant",
                "content": result.text,
                "tool_calls": [{"id": tc.id, "name": tc.name,
                                "input": tc.input}
                               for tc in result.tool_calls],
            })
            if result.text.strip():
                emit("text", result.text)

            if not result.wants_tools:
                return result.text

            for tc in result.tool_calls:
                emit("tool_call", {"name": tc.name, "input": tc.input})
                tool_result = registry.execute(tc.name, tc.input, self.ctx)
                emit("tool_result", {"name": tc.name, "result": tool_result})
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(tool_result),
                    "is_error": "error" in tool_result,
                })

        return "(stopped: exceeded maximum tool steps for one turn)"
