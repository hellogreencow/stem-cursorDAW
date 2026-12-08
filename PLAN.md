# Stem — The Cursor of Music Production

**One-line vision:** What Cursor did to VS Code, Stem does to Ardour — a pro-grade,
plugin-hosting DAW with a native AI agent that can do anything a producer can do,
faster: place notes, find chords, design sounds, dig samples, generate audio, mix.

**Core strategic inversion vs. the old plan:** the old plan rewrote the UI first
(Phases 1–3) and added AI last (Phase 4). That's backwards. The agent is the
product; the UI is polish. Cursor shipped on stock VS Code chrome. We ship the
agent against stock Ardour first, prove the magic, then earn the right to touch UI.

---

## Architecture

```
┌────────────────────────────────────────────────────────────┐
│  Agent Sidecar (Python or TypeScript, separate process)    │
│  • Claude API (agent loop, streaming, tool use)            │
│  • Tool registry (typed, validated, undoable)              │
│  • Music-theory engine (ported from ai-music-daw)          │
│  • Sample-library indexer (embeddings + audio features)    │
│  • Generation services (ACE-Step local, Suno API)          │
├────────────────────────────────────────────────────────────┤
│  Bridge Layer                                              │
│  • Ardour Lua API  — session read/write, MIDI, plugins     │
│  • OSC             — transport, mixer, real-time control   │
│  • Session XML     — offline deep reads (.ardour files)    │
├────────────────────────────────────────────────────────────┤
│  Ardour (stock at first; fork patches only when forced)    │
│  • Battle-tested engine, VST3/AU/LV2/LADSPA hosting        │
│  • Recording, automation, routing, export — all free       │
└────────────────────────────────────────────────────────────┘
```

**Why sidecar, not embedded:** iterate on the agent in Python/TS at AI-speed
without touching C++ or rebuilding Ardour; survive Ardour upgrades; swap models
freely; the same agent core later embeds into a chat panel when we fork.

---

## The Agent's Toolbox (the actual product)

Every tool is: typed schema → validation → execute via bridge → verify →
**undoable** (single most important trust feature; map every mutation to
Ardour's undo stack or snapshot before acting).

**Read (context = the "codebase" the agent sees):**
- `get_session_overview` — tempo, key, tracks, regions, markers, plugin chains
- `get_midi_region(region_id)` — notes as structured data
- `get_mixer_state` — levels, pans, sends, routing
- `analyze_audio(region_id)` — key/BPM/transient/spectral analysis
- `get_playhead / get_selection` — what the user is looking at *right now*

**Write (MIDI & arrangement):**
- `insert_midi_notes(track, notes[])` / `edit_midi_notes` / `quantize`
- `create_track(type, name)` / `duplicate_region` / `move_region`
- `set_tempo / set_meter / add_marker`

**Music intelligence (deterministic — the theory engine, so no hallucinated notes):**
- `suggest_chords(key, genre, mood)` → real voicings placed as MIDI
- `generate_pattern(style, role)` — drums/bass/melody (port from ai-music-daw)
- `detect_key / detect_chords` from existing material

**Sound & samples:**
- `search_samples(query)` — semantic search over the user's own library
  (CLAP-style audio embeddings + text; "find me a darker snare like this one")
- `generate_sample(prompt)` — ACE-Step locally, drop result on a track
- `load_plugin(track, plugin)` / `set_plugin_param` / `save_preset`

**Mix:**
- `set_volume/pan/send`, `add_eq_move`, `match_loudness(reference)`

---

## Phases

### Phase 0 — Bridge proof (days)
Stock Ardour + Lua/OSC. One end-to-end demo: agent reads session, places a
chord progression in key on a new MIDI track, user hits play. **This is the
"hello world" that validates everything.** Kill criterion: if Lua/OSC can't
do round-trip session manipulation reliably, pivot to fork-with-IPC immediately.

### Phase 1 — Agent MVP (weeks 1–3)
- Agent loop (Claude API, streaming, multi-step tool use)
- Read tools + MIDI write tools + theory engine port
- Undo integration for every mutation
- Interface: floating chat window (Tauri/Electron sidecar) alongside Ardour
- Dogfood target: produce one full beat using only chat commands

### Phase 2 — Sound superpowers (weeks 4–7)
- Sample library indexing + semantic search
- ACE-Step generation-to-track pipeline
- Plugin loading + parameter control (this is where "any plugin they need" pays off)
- Voice input (the Cursor-Tab equivalent: producer keeps hands on keys, talks)

### Phase 3 — Embed (weeks 8–12) — *first time we touch Ardour C++*
- Fork: dockable agent panel inside Ardour (extend existing GTK2 UI; do NOT
  rewrite to GTK4 — zero user value, infinite cost)
- In-context actions: right-click region → "Ask Stem", selection-aware prompts
- Inline diff-style preview: agent proposes notes ghosted in the piano roll,
  user accepts/rejects (the Cursor diff-review experience, for music)

### Phase 4 — The moat (months 3–6)
- Project memory: agent learns the producer's taste, sample picks, mix habits
- Multi-step autonomous tasks: "rough-mix this session", "arrange this loop
  into a full track structure"
- Mix/master analysis vs. reference tracks
- Preset/sound-pack marketplace hooks; collaboration

---

## What we salvage from prior work
- `ai-music-daw/backend/midi/` — scales, chords, progressions, pattern makers → agent tools
- `ai-music-daw/backend/services/` — ACE-Step + Suno wrappers → generation tools
- `gtk4_ardour/` — **archive it.** 311 lines, hello-world window; the GTK4
  direction is explicitly abandoned (Phase 3 extends GTK2 instead)
- The old README's IPC/command-registry/undo concepts — kept, but in the sidecar

## Honest risks
| Risk | Mitigation |
|---|---|
| Ardour Lua API gaps (some ops UI-only) | Phase 0 kill criterion; fork patches expose missing ops via Lua, upstream them |
| Latency: chat feels slow vs. just doing it | Streaming, fast model for small ops, deterministic tools do the heavy lifting |
| GPL (Ardour is GPL2+) | Fork stays GPL/open; sidecar agent is a separate process/product — same split Cursor uses conceptually |
| "Pros won't trust AI in their session" | Undo-everything + preview-before-apply; agent never destructively edits |
| ACE-Step quality vs. Suno | Both wired; local-first, API for quality |

## Success metric per phase
- P0: chord progression placed via chat, playable, undoable
- P1: full beat produced via chat only
- P2: "find me a sound like X" returns the right sample in <5s
- P3: a producer who has never seen it says "wait, do that again"

---

## Implementation status (sprint of 2026-06-11)

Phase 0/1 build lives in this repo (~/Desktop/stem), agent-first as planned:
- ✅ Bridge protocol + MockBridge (full emulator) + ArdourBridge (OSC + Lua RPC)
- ✅ 18 typed tools: session read/write, MIDI, theory (progressions/chords/
  scales/drums/basslines), transport, undo, generation
- ✅ Claude agent loop + CLI chat shell
- ✅ 8-test suite incl. the Phase 0 milestone end-to-end (mock)
- ⏳ Live Ardour verification blocked: Ardour not installed (see GAPS.md)
- ⏳ Phase 2 (sample search, plugin control): interfaces designed, not built
- 🗄 gtk4_ardour hello-world: archived/ignored per plan
- ✅ (2026-10-04) Arrangement: `list_regions`, `move_region`, `duplicate_region`;
  note tools work across multi-region tracks; verified live on Ardour 8.12 and 9.8
  (LIVE_ARDOUR.md)
- ✅ (2026-10-04) Automation curves: `write_automation` / `get_automation` for
  volume and pan, placed by beat, one undo each. Stem-made MIDI regions are
  sized to whole bars, so loops copy onto the bar grid. Verified live on 8.12
  and 9.8 (LIVE_ARDOUR.md)
- ✅ (2026-10-05) Stacked MIDI regions: note reads and writes follow what Ardour
  plays (top opaque region wins, muted regions are silent), checked against a
  bounce of the track on 8.12 and 9.8 (LIVE_ARDOUR.md)
- ✅ (2026-10-06) Stable region ids: `list_regions` gives each region Ardour's
  own id; move/copy/note reads take it, and copies return theirs. Ids held
  through moves, copies, Stem's undo and Ardour's own undo/redo on 8.12 and 9.8.
  Pan direction and automation on audio tracks and buses measured from exported
  audio; two bus/undo bugs found and fixed (LIVE_ARDOUR.md)
- ✅ (2026-10-07) Tempo changes: beats and samples convert through Ardour's tempo
  map everywhere (notes, region sizes, moves, copies), and `set_tempo` keeps
  volume/pan curves on their beats and lists audio regions that kept their
  time. A failed read-back check now takes back the change it was checking.
  Verified live on 8.12 and 9.8 (LIVE_ARDOUR.md)
- ✅ (2026-10-08) Ardour 9.8 lost note-off traced to a 9.8 bug (fixed upstream after
  9.8): Stem flags notes 9.8 may leave ringing, warns after any change that
  causes one, and `end_ringing_notes` fixes them without changing the sound.
  Region ids confirmed across save and reopen. Verified live on 8.12 and 9.8
  (LIVE_ARDOUR.md)
- ✅ (2026-10-09) Stock Ardour 8.x makes a track's first MIDI region itself (a
  bounce of the empty track, placed as one undo step), so "make me a beat" works
  on a new track without drawing a region by hand first. Verified live on 8.12
  (insert, copy, Stem and Ardour undo/redo, save and reopen, a 90 bpm session);
  9.8 unchanged (LIVE_ARDOUR.md)
- ✅ (2026-10-09) Automation on stereo audio tracks measured from exports (same as
  mono: -1 left, +1 right, symmetric sweeps) and tracks without a panner checked
  (pan reported as unavailable, gain works) on 8.12 and 9.8 (LIVE_ARDOUR.md)
- ✅ (2026-10-10) Drum tracks get a real drum kit: `gm:drums` loads AVL Drumkits
  when installed (any MIDI channel), else GMSynth (channel 10), else says the
  drums will play as tones and how to fix it. `list_instruments` stopped
  offering 129 GM instruments that stock Debian Ardour plays as one synth tone,
  and `create_midi_track` reports the instrument actually loaded. Verified live
  on 8.12 and 9.8 from exported audio, before and after installing
  avldrums.lv2 (LIVE_ARDOUR.md)
- ✅ (2026-10-11) A whole beat by chat (drums on a kit, bass, chords, arranged
  to 8 bars, curve, saved, exported) checked end to end on 8.12 and 9.8 from
  the exports: right pitches, on the grid, every bar sounding. The session
  overview and mixer now report pan, solo, each track's instrument and plugin
  chain, the meter and markers from real Ardour (before, they always said
  centred, unsoloed, no plugins, 4/4, no markers). A kit track survives save
  and reopen. The house preset's kick is on the beat (LIVE_ARDOUR.md)
- ✅ (2026-10-13) A second beat (trap at 140) with an edit round ("busier
  drums, mute the chords for bars 1-2, turn them up") on 8.12 and 9.8. Fixed
  what it found: notes inserted on top of identical ones (same pitch and
  beat) were doubled, so added hats played 6-7 dB louder where the pattern
  already had one. An insert now replaces such a note in the same undo step
  and says how many (LIVE_ARDOUR.md)
- ✅ (2026-10-14) Default balance: a drum-kit track starts its fader at -4 dB
  (the kit is far hotter than Stem's synth). Measured from exports of both
  default beats on 8.12 and 9.8, K-weighted: chords 8 LU under the drums
  before, 4 LU after; bass 5.5-7 LU under before, 1.4-3 after (LIVE_ARDOUR.md)
- ✅ (2026-10-15) A third beat (lo-fi at 75, swung and humanized, 7th chords)
  on 8.12 and 9.8. Fixed what it found: swing grew the 2-bar drum region a bar,
  so loop copies landed on bars 4, 7, 10 with a silent bar after each (a tail
  under a 16th past the region end is now trimmed instead); and grid kicks
  over humanized ones flammed (an insert now replaces the same note within
  40 ticks). Still open: bars assume 4 beats, sends unreported (LIVE_ARDOUR.md)
- ✅ (2026-10-16) Meter-aware bars. `set_meter` (undoable) sets 3/4, 6/8 or any
  meter; region sizes, loop copies, the swing tail rule, "a chord a bar" and
  `insert_drum_pattern`'s bars all follow it, with `waltz` and `six_eight`
  styles. A 3/4 waltz on 8.12 and 9.8: before, copies of a 2-bar loop landed on
  beats 8, 16, 24 with two silent beats after each; after, on 6, 12, 18 and
  every bar sounds (LIVE_ARDOUR.md). Still open: one meter from the start only
  (a meter change mid-song is not followed); sends unreported
- ✅ (2026-10-17) Song sections. A song built by chat (keys intro, bass and drums
  in at bar 5, a fill into the chorus, a drums-only drop, five section markers)
  on 8.12 and 9.8: a part that came in late got a region from beat 0, so every
  loop copy carried the silence in front of it (no bass in the chorus, a silent
  drop, no drums in the outro), and markers 4 and 5 kept Ardour's default names.
  A new region now starts on the bar of its first note, a pickup before a part
  gets its own region, and markers are told apart by name and position
  (LIVE_ARDOUR.md). Still open: no tool to mute or remove one region; add_marker
  takes seconds; one meter from the start; sends unreported
- ✅ (2026-10-18) Drops and breaks: `set_region_muted`, `remove_region` and
  `split_region`, one undo each (undo of a remove or a split puts the same region
  back, same id and layer). The song's drop on 8.12 and 9.8 is now a split and a
  mute instead of gain curves: keys and bass silent in bars 13-14 from the
  exports, nothing else changed; "no bass in the chorus" and its undo, and
  removing the last drum copy and its undo, checked too (LIVE_ARDOUR.md). Still
  open: add_marker takes seconds; one meter from the start; sends unreported
- ✅ (2026-10-19) Editing after a split. Edits inside either half stay in it on
  8.12 and 9.8, but a half that grew to fit a note showed the other half's notes
  again (the halves share one MIDI source): a removed half came back, a moved
  half played twice and a new note echoed in it. A region now grows only over
  source nothing else shows; past that point new notes get their own region. On
  8.x a new region's blank bounce now reads the range it covers (LIVE_ARDOUR.md).
  Still open: add_marker takes seconds; one meter from the start; sends
  unreported; replace_midi_notes doesn't de-duplicate
- ✅ (2026-10-22) A real vocoder. `render_robot_voice` renders a robot voice from
  words with Stem's own formant synth, timed to a lead's notes. `add_vocoder`
  puts Calf Vocoder on a carrier synth and feeds the voice into its side-chain
  from Lua: `Route:add_sidechain`, then the modulator pins mapped to the
  side-chain buffer. Checked on 8.12 and 9.8 from exports: the output takes
  the carrier's pitch and the voice's syllables, and the words come out
  clearer with the carrier an octave lower (A3-E4). The proof track's drop
  now has a vocoder lead (v3). replace_midi_notes now replaces a note just
  outside its range that a new note lands on, as inserts do, and keeps notes
  written back unchanged (stacked copies). The live run found that note
  objects can't be matched by identity (LIVE_ARDOUR.md). Still open: reopening
  a saved vocoder session not verified headless; add_marker takes seconds; one
  meter from the start; sends unreported; chords still use the stock zyn Hard
  Saw
- ✅ (2026-10-23) A saved vocoder session reopens intact on 8.12 and 9.8: the
  side-chain, pin map and voice connection come back and the reopened session
  renders the same vocoded lead (envelope match from exports; voice muted =
  silence). Headless reopen needs no clicks (three seeded config files,
  LIVE_ARDOUR.md). `add_vocoder` asked again no longer stacks a second
  vocoder that silenced the lead: already wired = no change, broken wiring =
  repaired in place (one undo), another voice = refused. Markers: Ardour
  keeps them in audio time, so they slid off their bars on a tempo change;
  `set_tempo` now keeps them on their beats, and `add_marker` takes a bar or
  beat. A JX10 detuned saw stack for the chords was measured: it plays the
  written pitch with more body and beating than Hard Saw, but it is mono, so
  Hard Saw stays the default (LIVE_ARDOUR.md). The wide stack followed on
  2026-10-24 (below)
- ✅ (2026-10-23) Moombahton, for "match Diplo's vibe": `get_style_guide` answers
  "diplo", "major lazer", "jack u", "moombahton" and "dembow" with a moombahton
  playbook. New grooves: `moombahton` (four on the floor under the dembow,
  with tom turnarounds and fills), `dembow` and `moombahton_break` (half time).
  New bass styles `808_glide` (slides written as overlaps) and `808_sub`. A
  Stem Moombahton Kit with tuned synthesized toms and an air horn. The
  `render_vocal_chop` tool: Stem's formant voice sings a hook in pitched,
  gated syllables with scoops and falls, doubled wide (no samples). Proof:
  `examples/diplo_vibe_track.py`, rendered on 9.8, with measurements in
  LIVE_ARDOUR.md. The 8.12 run followed on 2026-10-24.
- ✅ (2026-10-24) Top end and chop tone. The moombahton replay runs on stock 8.12
  too (169 calls, 0 errors, within 0.1 LU of 9.8; the 808 slides and the air horn were
  checked in the exports). `render_vocal_chop` now sings with a softer source by default (`tone`:
  soft or buzz): 6 dB less 2-5 kHz harshness, 3x flatter 2-8 kHz, +12 dB air.
  `add_master_chain` adds an air shelf (ACE EQ, 4 dB at 6 kHz) and its ceiling
  is -2.5 (the brighter top overshot in the MP3 encoder). `create_saw_stack`:
  two detuned JX10s panned apart on a bus (L/R 0.35, brighter than Hard Saw,
  twice the beating), an option, not the default. Fixed: undo mixed up two
  plugins with the same name on one track. Proof: the v2 Diplo render from the same
  replay. Still open: the darkness is mostly in the sources
  (chop, stabs); someone listening to the chop and the saw stack; one meter
  from the start; sends unreported
- ✅ (2026-10-25) Aux sends. Tracks report their sends (bus, level, pre/post) and
  buses who sends to them (`sent_from`), in `get_session_overview` and `get_buses`.
  `add_send` makes post- or pre-fader sends to a bus at a level (or sets the level
  of an existing one) and `remove_send` takes them off, each one undo. The deep
  house guide now shares one reverb bus through sends. Verified live on 8.12 and
  9.8 by level arithmetic in real-level exports (+6.02 dB at a 0 dB send into an
  empty bus, +3.53 at -6), a reverb tail only with the send, pre-fader ignoring
  the fader, and save/quit/reopen (LIVE_ARDOUR.md). Still open: send pan and send
  automation; the darkness is mostly in the sources
- ✅ (2026-10-25) Meter changes read back, not yet followed. Ardour's Lua can write
  a meter mid-song but cannot remove or list one (no `remove_meter`, no `meters`),
  and has no BBT-to-beats call. The overview now finds a user's meter changes
  (`meter_changes`) and warns that Stem's bars are off from there. Still open:
  a bar map behind every bar count, and `set_meter` at a bar (LIVE_ARDOUR.md)
- (2026-10-25) Brighter leads/chords measured on 9.8: the current picks (pluck lead,
  Hard Saw) are already the brightest installed; no default changed (LIVE_ARDOUR.md)
- ✅ (2026-10-26) Merge readiness. Every live entry point installs
  `~/.stem/bridge_impl.lua` (only `--ui` did, so a fresh `stem.cli` never reached
  Ardour), `python -m stem.bridge.install` puts the loader in Ardour's scripts
  folder, README setup is the steps a new user runs, and `TOOLS.md` lists all 68
  tools (generated, checked by a test). "set the tempo to 90" set 120 in the
  no-key fallback; fixed.
- ✅ (2026-10-26) Send-level automation: `write_automation(parameter="send",
  bus_id)`, one undo, verified live on 8.12 and 9.8 by level arithmetic; a removed
  send's undo brings its curve back; tempo changes keep send curves on their beats.
  Send pan is not reachable from Lua on stock Ardour (the send pans with its
  track; no binding unlinks it), so it is refused with that reason (LIVE_ARDOUR.md)
- ✅ (2026-10-28) `save_session`: save the session, or keep a named snapshot without
  switching to it; refuses Ardour's illegal names and an existing snapshot unless
  `overwrite`; no undo step and Stem's journal untouched, so undo works across saves.
  Verified live on 8.12 and 9.8, including reopening a snapshot. Ardour's Lua has no
  `dirty ()` or `undo_depth ()`, so unsaved changes cannot be reported (LIVE_ARDOUR.md)
- ✅ (2026-10-30) Both proof replays on stock 8.12 with today's defaults: deep house v4
  (151 calls) and Diplo v2 (169 calls), 0 errors, every section within 0.3 LU of the
  9.8 renders and bands within 0.3 dB (LIVE_ARDOUR.md). The replays now end with
  "N tool calls, M errors", exit 1 when run directly with errors, and a failed robot
  voice skips only the vocoder instead of stopping the deep house replay
- ✅ (2026-10-31) The darker sources, measured (9.8). Shelves and Calf Exciter on the
  Diplo chop and stabs, drop exports: a chop shelf at 7 kHz (+8 dB) lifts the chop's
  own 3-10 kHz 4.6 dB without its 2-5 kHz, but the whole drop only 0.5 dB; a stab
  shelf adds 2-5 kHz to the drop; the exciter only adds fizz above 10 kHz. No default
  changed; the moombahton guide offers the chop shelf as an opt-in (`mix.chop_top`).
  Still open: someone listening; a brighter stab patch would need a new instrument,
  not an EQ
- ✅ (2026-11-01) Voice renders keep their name: `render_vocal_chop` and
  `render_robot_voice` replace a stale `<name>.wav` in the voice folder instead of
  writing `<name> 2.wav`, so the track comes in as "Chop", not "Chop 2"; a name already
  in the session (Ardour makes it "Chop.1") is reported as `name_note`. Live on 9.8
- ✅ (2026-11-01) A brighter stab patch, tried (9.8): Fat Brass is 2.1 dB brighter at
  3-10 kHz on its own, but the drop's 3-10 kHz share doesn't move, even 6 dB louder; the
  stabs sit about 8 LU under the drop. No default changed (LIVE_ARDOUR.md)
- ✅ (2026-11-02) The drop's top end through the lead and the hats, tried (9.8): a
  brighter pluck-lead filter makes the drop darker at 3-10 kHz (-0.7 dB; it adds body
  and air instead); hat velocity +30 moves it +0.1 dB and a hat layer up to about
  +9.5 dB only +0.3 dB while the drop loses 0.5 LU to the limiter. No default changed
  (LIVE_ARDOUR.md). Still open: trimming the kick/808 (or the limiter's drive) in the
  drop, so the existing top can come up
- ✅ (2026-11-09) A new memo, made safe: `hum.condition` (in `load_audio`) removes a DC
  offset, handling rumble and short bumps (a tap on the phone took a sung beatbox from
  17 syllables to 1; now F1 0.97-1.0) and warns short / quiet / noisy; memo_to_track
  prints the check, has `--check`, refuses a memo with no sound. Oli's memo unchanged
  (bit-identical). Mock only (NOTES.md "A new memo"). Still open: a real second memo
  from someone else, live; a denoiser if a real memo needs one (white noise at 10 dB
  SNR didn't)
- ✅ (2026-11-09) Build video from the repo: `scripts/record_build.py record` / `cut`
  (NOTES.md "Build video: one script"). `cut` checked on the 11-08 run's trace; `record`
  not yet run live since the port
- ✅ (2026-11-09) Dark punch's sub cut is a flag: `--sub-cut-db` (default -4, -2.5 the
  middle ground). Not rendered
