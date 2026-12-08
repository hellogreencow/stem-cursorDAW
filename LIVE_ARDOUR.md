# Stem bridge against real Ardour (8.12 and 9.8)

Branch `tab/live-ardour-test` = PR #5 (`tab/lua-undo-wrapping`, itself on #2) with PR #6
(`tab/midi-editing-tools`, on #4) merged in. Everything below was run on 2026-09-24 against
stock Ardour, not the mock.

## How Ardour ran

- **Ardour 8.12**: Debian trixie package `ardour 1:8.12.0+ds-1`. **Ardour 9.8**: Debian forky package
  `ardour 1:9.8.0+ds-1`. Each was installed into its own minimal Debian chroot, because the box is Debian 12
  and its own `ardour` is 7.3. Forky's debootstrap stopped on an unconfigured `libonnxruntime1.23`
  (it was missing `libre2-11`). `apt-get -f install` inside the chroot fixed that.
- Both ran headless under Xvfb (1600x1000) on the **None (Dummy)** audio backend. Debian hides that backend
  until the rc option `hide-dummy-backend` is 0. The engine dialog was clicked through once with xdotool.
  A fresh `~/.config/ardour{8,9}` also needs an empty `.a8` / `.a9` file there, or Ardour opens its first-run
  wizard instead.
- **Bridge loading.** The bridge was loaded the way `stem_bridge.lua` is meant to be: as an EditorHook on
  `LuaSignal.LuaTimerDS`, registered in `~/.config/ardour{8,9}/ui_scripts`. That is the file Script Manager
  writes. It was written by hand here: the base64 of Ardour's own serialisation of the script plus the
  `string.dump` of `factory`, with the signal bitset (LuaTimerDS = bit 47 of 50 in 8.12, bit 49 of 52 in 9.8).
- **Test-only wrapper.** `~/.stem/bridge_impl.lua` was a small wrapper. It passes every request to the
  repo's `stem/bridge/bridge_impl.lua` unchanged, and adds a side channel that evaluates Lua inside Ardour.
  That channel was used for reading state and for making "user" edits.
- **Python side.** `ArdourBridge` ran from `stem/bridge/ardour.py` with `HOME` pointed at the same `~/.stem`,
  so it used the real file mailbox.

## Handler-by-handler

"Mock claim" is what the mock suite said before this branch: 309 passed. Every handler below was
covered and claimed to work, with undo restoring the prior state.

| Handler | Mock claim | Real 8.12 | Real 9.8 |
|---|---|---|---|
| create_midi_track | creates the track, journals it, undo removes it | Works. ACE Reasonable Synth. Undo removes the track. | **Before fix: Ardour crashed.** Kernel log: `ArdourGUI[41973]: segfault at 0 ip 00007f158199dbfc sp 00007ffc58f38670 error 4 in libardour.so.3.0.0`. After 1a8d4e3: works, undo removes it. |
| insert_midi_notes, notes inside a region | works, undo removes notes | Works on a region drawn by hand (see limits). Undo removes the notes and keeps the user's region. | Works. The bridge makes the region itself (`MidiTimeAxisView:add_region`, 120000 samples = `b9600`). Undo removes the notes and that region. |
| insert_midi_notes, no region on 8.x | refuses with an explanation | Refuses: `this Ardour has no MidiTimeAxisView Lua binding (added in Ardour 9; absent in 8.x). Creating an empty MIDI region from Lua is not possible on this build — upgrade to Ardour 9, or draw one empty MIDI region on the track by hand once and Stem will reuse and extend it.` Matches the mock. | n/a |
| insert_midi_notes, notes past region end | region grows to fit | **Before fix: region stayed 174087 samples (`b13927`).** A note at beat 16 was written outside it. After 11c32d8: 155637 -> 456000 (`b36480`). Undo -> 155637 exactly. | **Before fix: region stayed 120000 (`b9600`).** After: 120000 -> 456000 (`b36480`). Undo -> 120000. |
| replace_midi_notes (beats 0-2 -> one note) | one step, undo exact | removed 2, added 1. Undo gives back the exact three notes. | same |
| get_midi_notes | channel preserved | channels 0/3/9 read back exactly | same |
| set_tempo 90 | tempo-map write, not on Ardour's stack | 120 -> 90 (`via: tempomap`). Undo -> 120. | same |
| set_track_gain -6 dB | controllable write, undo restores | 1.0 -> 0.5012, read back immediately. Undo -> 1.0. | same |
| set_track_mute | same | 0 -> 1. Undo -> 0. | same |
| add_marker "Drop" at 4 s | location added, undo removes | at 192000 samples. Undo removes it. | same |
| import_audio (2 s 440 Hz wav, ffmpeg) | stock `Editor:do_import`, flagged UNVERIFIED on whether it is synchronous | **Synchronous.** Track "tone" with its 96000-sample region exists when the handler returns (`pending: false`). Undo removes the track. | same |
| import_audio, missing file | not covered | Returns `{"ok": true, "pending": true, "track_id": ""}` and no error. ArdourBridge turns this into `Ardour did not create an audio track`. **Not fixed.** | same |
| add_instrument journal=true, track already has one | no-op entry | `already: true`, no-op entry, undo is a no-op | same |
| add_instrument journal=true, track without one | adds, undo removes | Adds ACE Reasonable Synth. Undo removes it. The plugin identity check (`sameinstance`) works live. | same |
| open-command guard (`collected_undo_commands`) | a count > 0 means refuse | **Returns a boolean.** `type(...) == "boolean"`; false with nothing open or an empty open command, true once a diff is added. **Before fix, the guard never fired.** With a user command left open (holding a region mute), insert_midi_notes went ahead and the user's pending command was gone (collected went true -> false). After 3e82bce: refuses. | same |

### Undo cases (fixed bridge, both versions: all passed)

- **A user edit made first stays intact after Stem's undo.** The user drew a region (8.12). The user muted
  the region as an Ardour reversible command, committed. Stem then set gain -6 and Stem undid it. Gain went
  back to 1.0 and the region stayed muted. After Stem's actions, Ardour's own `Editor:undo(1)` still undid
  the user's latest command cleanly.
- **Undo refuses when the user changed the same thing since.**
  - Gain: Stem set -6 dB, then the user set 0.25. Undo returned
    `cannot undo 'gain on Keys': it has been changed since Stem set it; not undoing over your change`,
    and gain stayed 0.25.
  - Notes: Stem inserted two notes, then the user deleted one with an Ardour note-diff command. Undo returned
    `cannot undo 'insert notes': 1 of the 2 notes Stem wrote have been changed or deleted since; not undoing over your edit`.
  - Instrument: the user swapped Stem's instrument for a new instance. Undo returned
    `cannot undo 'add instrument on Keys': the instrument on that track has been changed since`.
- **A failing mutation leaves no open reversible command.** These failed with Ardour's command state clean
  (`collected_undo_commands() == false`), the journal depth unchanged and the session unchanged:
  - bad pitch 200: `insert_midi_notes: note 1 has bad pitch 200 (0-127)`
  - unknown track: `no such track: Nope`
  - negative length: `replace_midi_notes: note 1 has bad length_beats -1`
  - `set_tempo 0`: `bad bpm: 0`
  - gain on an unknown track
- **With a user command open and holding a change,** insert_midi_notes, replace_midi_notes, set_tempo and
  add_marker all refused with `Ardour has an unfinished edit open (a reversible command that already holds changes); finish or cancel it before Stem edits the session`.
  The user's command stayed open. When the user then committed it, their change was kept.

### Python ArdourBridge, end to end (real mailbox)

- **9.8, new track made through the tools:** quantize (grid 0.5), transpose (+3) and edit_midi_notes
  (repitch + revelocity one note, delete another). Each ran, each was one step, and each undo restored the
  exact notes.
- **8.12, on the user-drawn region:** the same three tools. Inserting at beats 8-10 grew the region through
  the fixed path (168000 -> 278400 samples).
- **Found while doing this:** the `insert_midi_notes` tool dropped the MIDI channel. It was sent channel 5
  and Ardour got 0. The tool's `NoteSpec` had no `channel` field. Fixed in 968ac3f. After the fix, channel 5
  survives the insert, quantize, transpose and edit.

## Fixes (commits on tab/live-ardour-test, author Oliver Morley)

| Commit | What |
|---|---|
| 3e82bce | Open-command guard reads Ardour's boolean. The mock now returns a boolean. |
| 11c32d8 | Region grow uses a beat-time length (`timecnt_t.from_ticks`) and errors if the resize does not take. Mock MIDI regions are beat-time and ignore audio-time `set_length`. |
| 1a8d4e3 | `new_midi_track` gets `ARDOUR.RouteGroup()` on 9.x and nil on 8.x. The mock raises where 9.8 segfaulted. |
| 968ac3f | The `insert_midi_notes` tool passes `channel` through. |

- **Pytest.** Before: 309 passed / 0 failed / 7 skipped. After: 317 passed / 0 failed / 7 skipped. The 7
  skipped tests need the private fork.
- **The mock catches the old bugs.** With the realistic mock, the pre-fix bridge fails 10 existing tests plus
  the new ones. Measured with `STEM_BRIDGE_IMPL_UNDER_TEST`.

## Confirmed, then fixed (2026-10-04, branch tab/next-*)

Re-run on fresh chroots of the same packages (Ardour 8.12 and 9.8, Dummy backend, Xvfb), with the bridge
on main and the fixed bridge swapped in through `~/.stem/reload`. Every result below was identical on 8.12
and 9.8. Raw logs: `live_9.json`, `live_8.json`, `live2_*.json` in the task directory (not in the repo).

- **Note times were source-relative.** Set-up: `one_note.mid` (one C4 at file tick 0) imported with
  `Editor:do_import` at 48000 samples, i.e. session beat 2 at 120 bpm. Ardour: region `pos=b3840 start=b0`,
  note at source tick 0, which `Region::source_beats_to_absolute_time` (region.cc:2342 in 9.8) puts at beat 2.
  - Bridge on main: `get_midi_notes` said beat **0**. `insert_midi_notes` at beat 3 stored source tick 5760,
    i.e. session beat **5**.
  - Fixed: `get_midi_notes` says beat 2. Insert at beat 3 stores source tick 1920 (session beat 3).
    `replace_midi_notes` over [3, 4) removed 1, added 1, and undo restored both notes exactly. A note at beat 9
    grew the region from its own position (`b9600` -> `b17280`), and undo brought it back to `b9600`.
    A note at beat 1, before the region, is refused with `note 1 starts at beat 1.0, before the MIDI region on
    NewOff begins (beat 2.0); move or extend that region to the left in Ardour first`.
    `collected_undo_commands()` is false afterwards.
  - Front-trimmed region (user trim as a reversible command: `pos=b6720 start=b2880`): the note now hidden
    in front of the region is no longer reported. A note inserted at beat 3.5 (the region's first beat)
    landed at source tick 2880, i.e. session beat 3.5.
- **import_audio on a missing file.** Fixed: `import_audio: no readable file at /home/user/ardtest/nope.wav`,
  raised before Ardour is asked, so nothing is journaled. `ArdourBridge.import_audio` raises
  `FileNotFoundError` before sending anything. A real 2 s WAV still imports (track `tone`).
- **Quantize count.** On 9.8 through the tool registry, 7 notes with 3 off the 0.5 grid gave
  `notes_changed: 3` and `verified.changes: ["Q: 3 of 7 notes changed in place"]`. 8.12 cannot create the
  region from Lua, so this one ran on 9.8 only. The mock test covers both counts.
- **Gain automation (was untested).** The fader's lane got one point at 0.25 and was set to Play.
  - Bridge on main: `set_track_gain -6` answered `ok: true` with an action id. The gain stayed **0.25**:
    Ardour's `AutomationControl::writable()` is false in Play, and `set_value` returns silently
    (automation_control.cc:88/:127). Stem had journaled a change that never happened.
  - Fixed: refused with `the fader on Keys follows its automation lane (mode: Play), so Ardour would ignore or
    overwrite a fixed value; set that lane to Manual first, or edit the automation itself`.
  - Touch is refused the same way. In Off (Manual) the write lands (0.5012), and undo restores 0.25.
  - The same guard covers `set_track_mute`. Stem still cannot write automation curves; that is not a
    feature yet.
- **Tick rounding.** 0.07 beats is stored as 134 ticks (0.0698). This is expected at 1920 PPQN.

## Arrangement tools, live (2026-10-04)

Same set-up as above. `Loop3` = `one_note.mid` imported at beat 0 (a 4-beat region) plus a note at beat 2.
Each step ran through the tool registry (`ArdourBridge`, real mailbox). Every result was identical on 8.12 and 9.8.

- **duplicate_region x3** gave copies at beats 4, 8 and 12. Ardour shows four regions, each with its notes at
  the right session beats (`60@4 64@6`, `60@8 64@10`, `60@12 64@14`). `verified`: `notes 2 -> 8`,
  `regions 1 -> 4`.
- **The copies are independent.** A fill at beat 15 went into the last copy only. That copy grew from
  `b7680` to `b8640`, and the other three were unchanged. Undoing the fill and then the duplicate gave
  `restored: true` both times and left one region with its two notes.
- **move_region 0 -> beat 8** moved the region to `b15360` and its notes to 8 and 10. Undo moved it back to `b0`.
- **quantize across two regions** (one off-grid note in the loop at 1.13, one in its copy at 5.13): each note
  moved within its own region, and the untouched notes stayed in their regions. Verification:
  `2 of 6 notes changed in place`. Undo restored both regions exactly.
- **Audio regions** (`tone`, the 2 s WAV): a move to beat 4, then a duplicate x2 to beats 8 and 12. Both undos
  gave `restored: true`, and `tone` ended back at `a0` alone.
- **8.12 can now arrange MIDI.** It still cannot create an empty MIDI region from Lua, but it can copy one,
  because copying needs no `MidiTimeAxisView`.
- `collected_undo_commands()` was false at the end of every run.

**What the live run caught that the mock had not:**
1. `Playlist:duplicate` placed every copy after the first on the same spot. Its position is a by-reference
   parameter, and from Lua it does not advance. The bridge now clones and adds each copy itself.
2. For a MIDI clone, the object passed to `Playlist:add_region` is not the region that lands on the playlist.
   It keeps its old position, and its id matches nothing on the playlist. The first version tracked that
   object, so it reported a false failure. Its rollback then could not find the copies and left them behind.
   Copies are now found by diffing the playlist before and after. The mock models this, and the old code
   fails 5 of the new tests against it.
3. RegionFactory's `fork = false` did not give linked (shared-note) MIDI copies. In both versions the copies
   came out independent anyway, so the `linked` option was dropped.
4. A quantize over stacked regions consolidated untouched notes into one region. `replace_midi_notes` now
   leaves a note that is removed and written back identical exactly where it was.
5. The `undo` tool's check could not see region changes: an audio move undo said `restored: false` while
   Ardour had restored it. The undo scope now includes the tracks whose regions the action changed.

## Automation curves, live (2026-10-04, second session)

`write_automation` / `get_automation` were run through the tool registry (verification on) against
Debian's 8.12 and 9.8, rebuilt the same way as above. Results were the same in both unless noted.

**What the Lua API gave, measured before writing the handler:**
- `route:gain_control():alist()` and `route:pan_azimuth_control():alist()` are live, with `size`, `events`,
  `add`, `clear_list`, `get_state` and `memento_command`. `route:pannable()`, `route:panner()`,
  `get_user_string` and `ARDOUR.value_as_string` are not bound, so pan direction is taken from Ardour's
  source (the panners print `L<100*(1-v)> R<100*v>`: azimuth 0 = hard left), not from a reading.
- The lists keep **audio time**. A point added at `timepos_t.from_ticks(16 beats)` reads back as
  `a2257920000` = 384000 samples at 120 BPM.
- `ControlList:clear(start, end)` is not a plain erase. On a 0 s / 8 s / 10 s list, `clear(1, 9 s)` left
  3 points: guard points at the range ends, and the 8 s point moved to 9 s. A point added in the middle of
  existing points also brings guard points with it (a user's one point became three). So the bridge never
  calls `clear(range)` and never adds into the middle. It computes the lane it wants and rebuilds it:
  `clear_list`, then `add` each point in time order. That adds exactly the points asked for.
- Gain lanes interpolate Exponential (`interpolation() == 4`), pan Linear (1). Halfway through a
  -90 dB -> 0 dB fade the fader sits at coefficient 0.159, which is the fader's own taper.

**Runs (scripts in the task's live/ dir, `scen_auto*.py`):**
- **Fade in over 4 bars** (`gain`, beat 0 at -90, beat 16 at 0): lane `0=0; 384000=1`, mode Play.
  `verified`: `gain automation 3 -> 3 points` (two old points in range replaced, one after it kept).
  After a locate to beat 8, the fader read 0.1587, the curve's value there.
- **set_track_gain while the lane plays** is refused, and the message now points at `write_automation`.
- **A dip at beats 8-10 to -6 dB** (`clear` = range): 5 points, `0.501187` at 192000 and 240000.
  Undo: back to the 3 points, `restored: true`.
- **Hats pan sweep -1 -> +1 over 16 beats**: lane `0=0; 384000=1`, mode Manual -> Play.
- **The user drew on the lane, then Stem undo**: refused, `the lane has been edited since Stem wrote it`,
  and the user's points stayed.
- **Remove the curve** (no points, `clear` = all): lane empty, mode back to Manual, `set_track_gain`
  works again. Undoing the removal brought back the points and Play.
- **Ardour's own Ctrl-Z** (`Editor:undo(1)`) right after a Stem write restored the lane, because the
  write is one MementoCommand on Ardour's history. Stem's undo then refused rather than act twice, and
  `Editor:redo(1)` put Stem's curve back.
- **At 90 BPM**, a fade at beats 16-32 landed at 512000 and 1024000 samples: points go through the tempo
  map, not a fixed BPM.
- **A whole loop flow on 9.8**: create a track, a 4-bar progression, duplicate it x3 to 16 bars, fade in
  over 4 bars, drop the part out for bar 9. Every step verified.
- `collected_undo_commands()` was false at the end of every run.

**What the live run caught:**
1. **The undo tool hid the reason for a refusal.** It said "unknown action_id, or nothing left". It now
   passes on the bridge's words.
2. **A refused undo jammed every later undo.** The bridge drops the refused entry from its journal, but
   ArdourBridge kept the id on top. Every later undo then named an id the bridge no longer had, and was
   refused. ArdourBridge now drops the id too, and the next undo reaches the action below it.
3. **Regions were one beat longer than the music.** New regions were sized to the notes' end plus one beat.
   A 4-bar progression made a 17-beat region, and duplicating it x3 put the copies on beats 17, 34 and 51,
   so "loop this to 16 bars" drifted off the grid. Sizes now round up to the next bar line. Live on 9.8:
   a 16-beat region, copies on 16, 32 and 48, and a note at 64.5 grew the last copy to beat 68.
4. **Ardour 8.12 and 9.8 differ on tempo changes.** Set the tempo to 90 after a pan point at 192000
   samples (beat 8 at 120). On **8.12** the point moved to 256000 and stayed on beat 8. On **9.8** it
   stayed at 192000, which is beat 6 at the new tempo. So on 9.x, a curve written before a tempo change
   keeps its time in seconds and slides off the bars. Not fixed: set the tempo first, or rewrite the curve.
   On 8.12 a Stem undo after the tempo change refuses, because the lane no longer holds the samples Stem
   wrote.

## Stacked MIDI regions, live (2026-10-05)

**Ardour's rule, from source.** `MidiPlaylist::render` (midi_playlist.cc:273 in 8.12, the same logic in 9.8)
with `Playlist::region_is_audible_at` (playlist.cc:1913 / :1931):
- Muted regions are skipped. They play nothing and hide nothing.
- With one region left, or every region above the bottom one transparent, or all regions on one layer,
  everything plays. MIDI adds up.
- Otherwise the top region plays as-is. A note of a lower region plays only if no opaque, unmuted region
  above it covers its note-on. A note-on under such a region is dropped, and its note-off with it. So the
  whole note is silent, even the part that sticks out past the region above.
- A lower note that is already sounding gets a note-off where an opaque region above it **starts**.
- Regions are opaque by default (`Region::_opaque` starts true). `Region:layer/opaque/muted` are bound in
  both versions. `region_is_audible_at` is not bound, so the bridge carries the rule itself (`audibility`,
  `note_heard`).

**Ground truth.** `Track:bounce_range(start, end, InterThreadInfo(), <null Processor>, false, name, false)`
bounces a MIDI track without processing. `MidiTrack::export_stuff` reads `MidiPlaylist::rendered()`, the same
buffer playback reads, so the new region's notes are what Ardour plays. Two details:
- Passing Lua `nil` as the endpoint **crashed 9.8**: the GUI died silently, with nothing in the log.
- A typed null from `track:nth_plugin(999)` works in both versions.

**Runs** (`scen_layers*.py` in the task's live/ dir; 8.12 and 9.8 matched unless noted):
- **Layout.** A 16-beat imported loop (36@0, 36@4, 60@6 for 4 beats, 36@8, 36@12). A 4-beat region is added
  on top at beat 8 (72@8, 72@10). Layers came out 0 and 1.
- **The bounce** was `36@0 36@4 60@6/2 36@12 72@8 72@10`. 36@8 is silent, and 60 is cut at 8.
  - The old bridge read 36@8 and 60@6/4.
  - The new `get_midi_notes` matched the bounce exactly: 60 has `audible_length_beats` 2 (its `length_beats`
    stays 4), and `hidden: 1`.
- **Lower to Bottom on the short region.** The loop now covers it, and Stem matched the bounce.
  - Old bridge: `insert_midi_notes` 84@9 went into the short region, because it starts last. **84 was
    missing from the bounce**: Stem said the note went in, but it was silent.
  - New bridge: the note went into the loop, and the bounce had it.
- **Clear beats 8-12** (`replace_midi_notes`, no notes) with the loop on top:
  - The old bridge deleted the buried 72@8 and 72@10 as well.
  - The new one removed only the loop's 36@8 and returned `hidden_left: 2`.
  - Undo restored everything.
- **Loop made transparent:** everything played, and Stem reported `hidden: 0`.
- **Loop muted:** only the short region played, and Stem matched.
  - An insert at beat 2, where only the muted loop is, was refused.
  - An insert at beat 9 went into the short region and was heard.
- **A note that starts under the region above and rings past its end** (48@11 for 3 beats, under a region
  ending at 12) was entirely missing from the bounce, as the source says. Stem lists it as hidden.
- **Stem's own copy and move:** `duplicate_region` at beat 2, onto the loop, then `move_region` of that copy
  to 13. The bounce matched Stem after each. Through the tool registry, the copy reported
  `notes_now_hidden: 1` and the move back clear reported `notes_now_audible: 1`.
- `collected_undo_commands()` was false at the end of every run.

**Ardour 9.8 drops the cut when the playlist has a third region.**
- **Layout:** the same loop and the region on top at 8, plus any third region elsewhere on the track
  (at 16 or 20, opaque or transparent).
- **9.8** bounces `60@6/10`: the note never gets its note-off and rings to the end of the bounced range
  (`60@6/22` over 28 beats).
- **8.12** gives `60@6/2` in the same layout, and 9.8 does too once the third region is removed.
- This looks like an Ardour 9.8 bug in the boundary note-off, not something Stem does. In that layout on 9.x,
  Stem's `audible_length_beats` is shorter than what 9.8 renders. Traced and worked around on 2026-10-08
  (next section but two, "Ardour 9.8 lost note-off").

## Stable region ids, live (2026-10-06)

**What a region id is.** `region_key` = `Region:to_stateful():id():to_s()`, Ardour's own `PBD::ID`. In both
versions `list_regions`' ids were exactly the ids read straight off the playlist, and the session file
(`Session:save_state`) carries every one of them as `id="…"`.

**Runs** (`scen_ids.py` and `scen_ids_ardour_undo.py` in the task's live/ dir; 8.12 and 9.8 gave the same
results). A 4-beat imported MIDI loop (36@0, 38@2), copied 3 times by id through the tool registry:
- The copies came back as `copy_region_ids` at beats 4, 8 and 12, matching the playlist.
- **The index hazard is real.** Moving copy 1 to beat 20 moved it from index 1 to index 3. The copy at beat 12
  went from index 3 to index 2, and index 3 then named copy 1. By id, the next move took the beat-12 copy
  (`region_index_before: 2`), and the playlist showed every region where it was sent.
- `get_midi_notes` with a copy's id read only that copy (36@8, 38@10). A fill note at 11.5 went into it, and
  the read then showed the three notes.
- Stem's undo of a move: same id, back at its beat.
- **Ardour's own undo/redo** (`Editor:undo(1)` / `Editor:redo(1)`; `Session:undo` is not bound in either):
  - Undo of a Stem move put the region back with the same id, and redo moved it again.
  - Undo of a Stem copy removed the copies. Redo brought them back **with the same ids**, and a
    `move_region` by one of those ids then worked.
- `collected_undo_commands()` was false at the end of every run.
- Not checked: closing and reopening the session. The ids are in the saved file, which is where Ardour reads
  them from on load.

## Pan direction and automation on audio tracks and buses, live (2026-10-06)

**Ground truth: an export.** `Session:simple_export()` (bound in 8.12 and 9.8) with `set_folder`,
`set_name`, `set_range(0, samples)` (plain numbers, not timepos), `check_outputs`, `run_export`. Its
default preset writes 16-bit 44.1 kHz stereo WAV and **normalises the peak**, so the exports say nothing
about absolute level. They do show L/R balance and level changes over time, compared by RMS per quarter
of the range. The source was a 4-second 1 kHz mono sine, imported as an audio track (a 1-in/2-out panner),
with every other route muted. 8.12 and 9.8 matched to 0.1 dB.

- **Pan direction, measured:** -1 is left. A flat -1 curve gave L -3.0 dB and R -87 dB (the noise floor).
  Centre gave L = R. A -1 -> +1 sweep over 8 beats gave (L, R) by quarter (-3.3, -15.3), (-4.8, -7.9),
  (-7.9, -4.8), (-15.3, -3.3).
- **Gain automation on an audio track:** a -40 -> 0 dB ramp rose -31.0, -19.6, -11.6, -5.4 dB by quarter.
- **A bus.** An audio bus was made with `Session:new_audio_route(2, 2, <route group>, 1, name, AudioBus, -1)`
  (on 8.12 `ARDOUR.RouteGroup()` cannot be called, so the group is `nil`), and the track's outputs were
  connected to its inputs. A 0 -> -40 dB fade on the bus fell -5.4, -11.5, -19.5, -30.9. Pan -1 on the bus
  (its panner is 2-in/2-out) put the centred track entirely on the left.

**Found and fixed:**
1. **Bus curves were checked against nothing.** Buses are not in the overview's track list, so verification
   never read their lanes. A bus fade that played verified as "nothing measurable changed", and its undo
   said `restored: false` with the "session did not come back" warning, although the lane came back. The
   system prompt tells the agent to report both as failures. Now each scoped id's lanes are read when the
   bridge knows the id. After the fix, live: `changed: true`, then `restored: true`.
2. **Undo left the value the curve had driven.** Stem's undo restored the lane's points and mode, but not the
   control's value. After undoing "pan the bus hard left", the lane was empty and Manual, but the bus still
   played hard left (the export was left-only). Undo now also puts the value back when the lane was Manual
   before. Live after the fix: the export after the undo was centred again (L = R).
3. **Removing a curve leaves the control where the curve had it at the playhead.** That is Ardour's own
   behaviour. After removing a -1 -> +1 sweep with the playhead at 0, the track stayed hard left. Stem keeps
   it, but now says so: the result carries `value_now` (live: -1, then 0 after a flat centre curve was
   removed) and a `value_note` for the agent.

## Tempo changes, live (2026-10-07)

**What a tempo change does to each thing, measured** (Stem's old bridge, 4e35044, writing the tempo
the stock way, `TempoMap.write_copy` / `set_tempo` / `update`):

| | 8.12 | 9.8 |
|---|---|---|
| MIDI regions and notes | keep their beats | keep their beats |
| audio regions | keep their samples (beat 4 at 120 is beat 3 at 90) | same |
| gain lane points | keep their samples | keep their samples |
| pan lane points | **keep their beats** (192000 -> 256000 at 90) | keep their samples |

So the 2026-10-04 note ("8.12 moved the point") was about a pan lane. Gain lanes slide off their bars
on both versions, and pan lanes do on 9.8. A fade over bars 1-4 written at 120 ended on beat 12 after
"set the tempo to 90".

**What the old bridge got wrong past a tempo change** (a user tempo change to 60 at beat 8, so beat 12 is
sample 384000; the old bridge converted at the first tempo, which puts beat 12 at 288000):
- `insert_midi_notes` at beat 12 on a 4-beat region: `Ardour did not resize the MIDI region (asked for
  384000 samples, it is still 576000)`. The resize had worked (16 beats is 576000 samples under that map);
  the check compared it with the constant-tempo number. And the region was **left at 16 beats** after the
  error, with no note in it.
- `move_region` of an audio region to beat 12: `Ardour did not move the region (asked for beat 12.0, it is
  at beat 10.0)`, and the region was left at beat 10.
- `duplicate_region x2` of a 2-second audio region at beat 4: `copy 2 is at beat 10.0 instead of 12.0`,
  copies removed. The bridge spaced the copies 4 beats apart, but after the change 2 seconds is 2 beats.
- On 8.12, after the user changed the tempo, Stem's undo of a pan curve refused ("the lane has been
  edited since"), because Ardour had moved the points.

**After** (`scen_tempo.py`, `scen_tempo3.py` in the task's live/ dir; 8.12 and 9.8 gave the same results
unless noted):
- **set_tempo 90 with a fade and a pan sweep written at 120:** every gain and pan point is on the beat it
  was written on (read back from Ardour as `when:beats()`). The result says what Stem moved
  (`automation_kept_on_beat`: gain on 8.12; gain and pan on 9.8) and what Ardour had already moved
  (`automation_followed_by_ardour`: the pan lanes on 8.12). Undoing the tempo put every point back on the
  same beats at 120, and the tempo back to 120.
- `audio_regions_off_beat` listed every audio region with its old and new beat (4 -> 3). They are not
  moved: audio is not stretched, so keeping its time is the honest default, and the agent tells the user.
- **Past a tempo change at beat 8:** a note at beat 12 went in, the region grew to exactly 16 beats, and a
  bounce of the track (what Ardour plays) was `36@0/1 38@2/1 72@12/1`. Undo put the region back to 4
  beats. An audio region moved to beat 12 landed on sample 384000. Two copies of the 2-second region at
  beat 4 landed on 192000 and 288000 (beats 8 and 10), end to end.
- The same with the tempo-change marker still in the map when set_tempo ran: the fade's last point went
  from 576000 to 640000 samples (8 beats at 90 plus 8 at 60) and back to 576000 on undo.
- **Undo of a curve after the user changed the tempo** in Ardour (to 100): on 8.12 the pan curve's undo now
  goes through, and both lanes came back empty. 9.8 the same.
- `collected_undo_commands()` was false at the end of every run.

**A failed check left its change behind.** `in_transaction` undid only the diffs it had recorded, and a
read-back check that fails comes between the change and its diff. So "Ardour did not resize the region"
left the region resized, and "did not move" left it moved. Now the open object's changes are taken as a
diff on the spot and undone. Checked live with a test copy of the bridge whose resize and move checks
always fail (`scen_rollback.py`): before, the region was left at 8 beats and then at beat 8; after, it
was back at 4 beats at beat 0 both times, with no open command, on 8.12 and 9.8.

**Not covered:** a tempo change the user makes in Ardour after Stem wrote a curve still slides gain lanes
(and pan on 9.x) off their beats; Stem only corrects the changes it makes itself. Plugin-parameter, mute
and send lanes are not realigned. Ramped tempos were not tried. There is no Lua way to list the tempo
map's points (`TempoMap:tempos` is not bound), so the overview still reports the tempo at the start.

## Ardour 9.8 lost note-off: cause and workaround, live (2026-10-08)

**Cause, read in Ardour's source** (tags 8.12, 9.7, 9.8 and master on GitHub):
- 9.8 added a poly-pressure pass to `MidiStateTracker::resolve_state` (`midi_state_tracker.cc:491`). Its test
  is inverted (`if (poly_pressure[chn][k] & 0x80)`): it writes an event for every key that has *no*
  pressure state, with data byte 0x80. That is 2032 invalid events per call. 9.7 has no such pass, and
  upstream fixed the test on 2026-09-11 (commit `c2fe477`, "fix typo in poly_pressure state resolution"),
  after 9.8, the newest release.
- `MidiPlaylist::render` processes regions top layer first (a stable sort by layer, playlist order breaking
  ties) and calls `resolve_state` for every lower region at the start of each opaque region above it. The
  region whose note is cut writes its note-off after the junk that any region processed before it wrote at
  the same instant.
- `RTMidiBuffer::read` stops the rest of the process cycle at the first event `MidiBuffer::push_back`
  refuses (`rt_midibuffer.cc:428`), and `push_back` refuses invalid events. So a note-off behind the junk is
  never played. The sort of simultaneous events is not a strict ordering (events on different channels
  compare equal), so where the note-off lands varies with the list.

**Runs** (`scen_noteoff.py` in the task's live/ dir). Imported MIDI files (opaque regions): a 16-beat loop with
60@6 for 4 beats, a 4-beat region on top at 8, and others as listed. Bounced as before.

| layout | 8.12 | 9.8 |
|---|---|---|
| loop + top at 8 | 60@6/2 | 60@6/2 |
| + third at 20 (after the loop in playlist order) | 60@6/2 | **60@6/18** (rings to the end) |
| loop at 4, top at 12, third at 0 (before the loop) | 60@10/2 | 60@10/2 |
| + regions at 20 and 28 | 60@6/2 | 60@6/2 |
| third at 20, note ends one tick before 8 | 60@6/1.99948 | 60@6/1.99948 |
| third at 20, note ends exactly on 8 | 60@6/2 | **60@6/18** |

The third-region-before-the-loop run rules out "three regions overflow a buffer": what matters is a region
processed between the loop and the region on top. With two such regions it played right, which fits the
unstable sort. A note ending exactly on the cut still rings: its own note-off is under the region above, so
the boundary resolves it, behind the junk.

**What Stem does now** (`ardour_98` / `may_ring_on` in `bridge_impl.lua`):
- On 9.8 (`ARDOUR.revision` starting `9.8`; live it reads `9.8.0~ds-1`, and `8.12.0~ds-1` on 8.12), a note cut
  by an opaque region above, with another unmuted region processed between them, is marked `may_ring_on` with
  `ring_safe_length_beats` (one tick before the cut). `get_midi_notes` adds `ringing_warning`;
  `list_regions` gives `ringing_notes` per region. It says "may": the two-region case above played right.
- Any change that leaves a new note at risk (a copy, a move, an insert) returns `notes_may_ring_on` and the
  warning, from the read-back check every mutation already does.
- `end_ringing_notes(track_id)` ends each such note one tick before its cut. One undo.

**Runs through the tools** (`scen_ringing.py`; the bridge at 4072eef):
- 9.8: the live layout read as `60@6, audible 2, may_ring_on`, `ringing 1`, the loop with `ringing_notes 1`.
  Bounce 60@6/18. `end_ringing_notes` changed 1 note (verified), the bounce was 60@6/1.99948 and the warning
  went away. Stem's undo restored length 4 (`restored: true`), and the bounce rang again.
- 9.8: with the loop and a user region at 20, Stem's `duplicate_region` of that region onto beat 8 returned
  `notes_may_ring_on: [60@6]` and the warning; the bounce rang (60@6/18).
- 8.12: same layouts, no flag, no warning, bounce 60@6/2, `end_ringing_notes` a no-op.
- **Regions Stem draws on 9.x are transparent.** `MidiTimeAxisView::add_region` makes a region opaque only if
  the session option `draw-opaque-midi-regions` is on, and it is off by default (read live: `false` on both).
  A Stem-made loop read `opaque=false`. Everything plays where transparent regions overlap, so a beat built
  only from Stem's own regions never hits this bug; imported, recorded or made-opaque regions can.

## Region ids across save and reopen, live (2026-10-08)

`scen_reopen.py`: after the runs above, `save_session`, then Ardour was killed and the session opened again
(both versions). `list_regions` gave exactly the same `region_id`s for all three tracks, matching the
playlist and the `id="…"` in the session file. `duplicate_region` with an id read before the reopen copied
the right region (to beat 32), and 9.8 still flagged the ringing note.

## First MIDI region on stock 8.12, live (2026-10-09)

**Problem.** On stock 8.x (what Debian 13 ships) `insert_midi_notes` on a new MIDI track refused, because 8.x has
no `MidiTimeAxisView` binding. The user had to draw an empty region with the mouse before Stem could write a note.
That was the first thing a new user would hit.

**Route found in the 8.12 source.** `Track:bounce_range` is bound (`luabindings.cc:1584`). With no endpoint
processor, `Session::write_one_track` (`session.cc:6188`) bounces the track's MIDI playlist into a new SMF source
and returns an unplaced whole-file MIDI region for any range with end > start, even when the range holds no events.
(Importing an empty SMF does not work: `import.cc` drops MIDI sources with no events.) The bridge bounces the empty
track over the bars it needs, clones the result (shared source) and adds the clone at 0 inside one reversible
command, "Stem: create MIDI region". The bounce itself writes no undo step. 9.x keeps `MidiTimeAxisView:add_region`.

**Run** (stock 8.12 and 9.8, fresh sessions, Dummy backend; `live/scen_first_region.py`, `scen_first_region2.py`):

| Step | 8.12 (bounce route) | 9.8 (editor route, unchanged) |
|---|---|---|
| `create_midi_track` | track with ACE Reasonable Synth | same |
| `insert_midi_notes`, 10 drum notes to beat 7.5, no region yet | one region at 0, 8 beats, beat time, all 10 notes; `regions 0 -> 1` verified | same (region `aBeat-2`, from add_region) |
| MIDI bounce of the track (what playback reads) | all 10 notes at their beats | same |
| `duplicate_region` x1, then bounce | 20 notes, copy at beat 8 | same |
| Stem undo x2 | copy gone, then region gone (`restored: true`), track empty | same |
| insert again, then Ardour's own undo x2 / redo x2 | undo removes notes then region (0 regions); redo brings both back | same |
| save, quit, reopen | both tracks' regions and notes read back unchanged | not run |
| after reopen: insert at beat 10 | region grows to 12 beats; bounce has all 9 notes | not run |
| `set_tempo 90`, new track, 7 notes | region 8 beats (256000 samples at 90); bounce has all 7 | not run |
| first insert while the transport rolls | region made, 4 notes, transport still rolling, no open command | not run |

**Measured side effects (8.12).** The placed region is transparent (`opaque=false`), like the regions Stem draws on
9.x. The first note write makes Ardour give the region its own new source, so the session's Regions list keeps one
empty whole-file region named after the track (tag `(bounce)`, source flagged Empty). It plays nothing and is not on
any playlist; Ardour's "Clean-up Unused Sources" removes it. Each new track left three 26-byte empty `.mid` files
in `interchange/<session>/midifiles`: two from creating the track (Ardour does that without Stem) and one from the
bounce.

**Mock.** `tests/lua/mock_ardour.lua` now models `Track:bounce_range` (an unplaced whole-file region, no undo
step, transparent) and a clone keeping its opacity. `tests/test_first_midi_region_on_stock_8.py` covers creation,
sizing to bars, undo, the refusal after a user edit, reuse without a second bounce, a short bounce, and 9.x never
bouncing. `test_bridge_undo.py` covers a failed bounce, no bounce at all, and a note diff failing after the bounce.

## Stereo audio tracks and tracks without a panner, live (2026-10-09)

Same export method as 2026-10-06 (`Session:simple_export`, peak-normalised, so only L/R balance and change over
time mean anything). Source: a 6 s 440 Hz sine with the same signal on both channels, imported as a stereo audio
track (2-in/2-out panner), every other route muted, 120 bpm, 4 s range (`live/scen_stereo.py`).

| Curve | 8.12 (L, R) by quarter | 9.8 |
|---|---|---|
| none (centre) | -3.0, -3.0 throughout | same |
| pan -1 flat | -3.0, -87 (noise floor) throughout | same |
| pan +1 flat | -87, -3.0 throughout | same |
| pan -1 -> +1 over 8 beats | (-3.0, -13.8) (-3.0, -5.4) (-5.4, -3.0) (-13.8, -3.0) | same |
| gain -40 -> 0 dB over 8 beats (pan left at +1) | R: -31.0, -19.6, -11.6, -5.4 | same |

So on a stereo track -1/+1 mean hard left/right and a sweep is symmetric, as on mono tracks. The gain ramp matches the
mono-track ramp of 2026-10-06 to 0.1 dB. Removing the pan curve left the track hard right, and Stem said so
(`value_now: 1` with its `value_note`), as designed on 2026-10-06. A first 8.12 run in a session left at 90 bpm
looked lopsided; that was the 8-beat curve running past the 4 s range, and it matched 9.8 exactly at 120 bpm.

**Track without a panner** (a 1-in/1-out audio track made with `Session:new_audio_track(1, 1, ...)`; on both
versions `pan_azimuth_control()` is null): `get_automation` gives the pan lane as `mode: none` with
"has no pan (its output is not panned) control" and still reads gain; `write_automation` on pan refuses with that
reason; a gain curve writes and verifies. No Ardour command was left open. Nothing needed fixing; the mock now models
pan-less routes and `tests/test_no_panner_tracks.py` keeps this behaviour.

## Drum tracks and the instrument list, live (2026-10-10)

**Problem.** Debian's `ardour` package (8.12 in trixie, 9.8 in forky) installs two instrument plugins: ACE Reasonable
Synth and ACE Fluid Synth, which is silent until a SoundFont is loaded (plus two Lua instruments, ACE DTMF Phone and
SinGen). There is no GMSynth and no AVL Drumkits. Stem's `list_instruments` still offered 128 "General MIDI"
instruments and a "General MIDI Drum Kit", because it unlocked them on seeing a-fluidsynth. But `create_midi_track`
plays `gm:` ids with GMSynth, and without it falls back to Reasonable Synth. So "make me a beat" made a drum track
that played the drum notes as pitched tones. The tool answered `instrument_id: gm:drums`, and the bridge's own
warning was dropped before it reached the agent.

**Run** (`live/scen_drums.py`, `scen_drums2.py`; fresh sessions, Dummy backend). Each run made a `gm:drums` track and
put a 2-bar house pattern on it with `insert_drum_pattern` (22 notes, channel 9). A second track got 20 hand-written
notes on channel 0, the `insert_midi_notes` default: a kick on every beat, snare on 2 and 4, and hats on the
off-beats. Each track was exported solo over 4 s with `Session:simple_export` (peak-normalised, 44.1 kHz) and
measured with numpy.

| | Stem before (aab1460), stock | Stem now, stock | Stem now, after `apt install avldrums.lv2` + restart |
|---|---|---|---|
| `list_instruments` | 133 entries, 129 of them `gm:`; drum kit credited to "ACE Fluid Synth" | 4 entries, no `gm:`; Fluid Synth marked silent | 14 entries; 5 stereo kits flagged `drum_kit`, `gm:drums` = Black Pearl Drumkit; Multi kits noted |
| `create_midi_track gm:drums` answers | `instrument_id: gm:drums`, no note | Reasonable Synth, with the "will play as pitched tones … avldrums.lv2" note | Black Pearl Drumkit, `drum_channel: any` |
| plugin on the track | ACE Reasonable Synth | ACE Reasonable Synth | Black Pearl Drumkit |
| pattern export: strongest frequency, energy above 2 kHz, loudest moment above 2 kHz vs peak | 64 Hz, 0.000 %, -54 dB | same | 44 Hz, 1.9 %, -10 dB |
| channel-0 notes export | | 66 Hz, 0.000 %, -52 dB | 42 Hz, 3.8 %, -11 dB |

The numbers were identical on 8.12 and 9.8. On Reasonable Synth the kick (note 36) is a 65 Hz tone and nothing
reaches 2 kHz, so hats and snare are tones too. With the kit, the high band rises to within 10 dB of the peak, which
is the hats and snare. Notes on channel 0 also play as drums, because the kit ignores the MIDI channel
(`avldrums.c`: `assign_channel (note)`).

Also checked live on both versions:
- `gm:33` with only the kit installed gets Reasonable Synth and the "no General MIDI synth" note, never the kit.
- Asking for a kit by its URI is flagged `drum_kit`.
- Stem's undo of a kit track removes it (`restored: true`).
- No Ardour command was left open.

avldrums.lv2 was 0.7.3 (trixie) and 0.7.6 (forky). Ardour only saw it after a restart.

**Not checked live:**
- The GMSynth route (`drum_channel: 9` and its note). GMSynth isn't packaged in Debian, so this is covered by the
  mock only.
- `list_instruments`' "no drum kit installed" note. It was added after the stock run and was checked against the
  same list in tests.
- Ardour's own downloads.
- Saving and reopening a session with a kit track (checked on 2026-10-11, below).
- Listening: as before, nothing was listened to.

## A whole beat by chat, end to end, live (2026-10-11)

**Run** (`live/scen_beat.py`, fresh session per version, Dummy backend, avldrums.lv2 installed as Stem advises). The
calls an agent makes for "make me a beat at 90": `set_tempo 90`; `create_midi_track Drums gm:drums` +
`insert_drum_pattern hip_hop`, 2 bars; `create_midi_track Bass` + `insert_bassline A i_VII_VI_V syncopated`;
`create_midi_track Keys` + `insert_chord_progression A i_VII_VI_V`; `duplicate_region` to 8 bars on all three; a gain
curve on Keys; `save_session`. Then a full-mix export and one solo export per track (8 bars + 1 s), measured with
numpy.

**What worked, identically on 8.12 and 9.8:**
- Drums loaded Black Pearl Drumkit; Bass and Keys got ACE Reasonable Synth. Every call verified its change.
- Regions landed on the bar grid: drums at beats 0/8/16/24, bass and keys at 0/16, 168/32/24 notes.
- The bass plays the right pitches (110, 98, 87.5, 82.5 Hz for A2 G2 F2 E2, by FFT at each note). The chords
  are Am G F E. Drum hits sit on the 90 bpm grid (onsets 2 ms after the beat).
- Every bar has sound through bar 8, and nothing rings past the end.
- Mix balance (solved from the mix and the solo exports, which are each peak-normalised): drums -21 dB RMS,
  bass -26 dB, keys -32 dB. The keys sit low (velocity 70 on Reasonable Synth) but are audible.

**What was wrong.** The bridge's `get_session_overview` sent only name, kind, gain and mute per track. So
on real Ardour:
- `get_mixer_state` said every track was centred, unsoloed and had no plugins, so it could not say which
  instrument a track plays.
- The overview said 4/4 and no markers, whatever the session held.
- `add_marker`'s change check answered "the tool reported success but nothing measurable changed".

The Python `MockBridge` reported all of these, so the mock suite never saw it.

**Fix (3dae482).** The overview now reads, each in its own pcall, `Route:soloed`, `Route:pan_azimuth_control`
(as -1..1, and `has_panner: false` when it is null), the plugin chain (`Route:nth_plugin` -> name, active, URI,
`get_info():is_instrument()`), `TempoMap:meter_at(0)` and `Locations:list` (marks and range markers with their
beat; the session range and xruns left out). `get_session_overview` and `get_mixer_state` name each track's
instrument.

**Checked live after the fix** (`live/scen_view.py`, `scen_undo.py`, `probe_end.py`; same on both):

| | Before | After |
|---|---|---|
| Bass panned to azimuth 0.25 in Ardour | pan 0.0 | pan -0.5 |
| Keys soloed in Ardour | soloed false | soloed true |
| Instrument on each track | plugins [] | Black Pearl Drumkit / ACE Reasonable Synth, flagged `instrument: true` |
| ACE Delay added after the bass synth and bypassed | not shown | listed with `active: false, instrument: false` |
| Meter set to 3/4 through the tempo map | "4/4" | "3/4" (and back to "4/4") |
| `add_marker` at 21.33 s, "Outro" | "nothing measurable changed" | "markers 1 -> 2 (+1)", beat 32; undo -> "markers 2 -> 1", restored |
| Range marker 2-4 s at 90 bpm | not shown | position 2, end 4, beat 3 |

Pan and gain curves, `set_tempo`, mute and note inserts still verify, and their undos still report
`restored: true`, now that pan and solo are part of the comparison.

**Save and reopen with a kit track** (`live/scen_save.py`). Saved through Stem, Ardour killed and restarted on the
session file. On both versions the overview, mixer (kit, pans, the bypassed delay), region ids and the Keys gain
curve read back identical, and the 8-bar export matched the one made before saving to within 0.0003 (dither).

**Drum presets** (6c21ca7, `live/scen_house*.py`). The `house` preset had the kick on every eighth note. It now
plays four on the floor, open hats on the off-beats and a clap on 2 and 4 (AVL plays note 39 as "Hand Clap",
per its midnam; a clap-only export is not silent). Closed hats between the eighths now play at velocity 70: on
the kit those hits came out 5.4 dB softer than the ones on the eighths.

**Not checked live:** `make_tracks_audible`'s change check (plugin swaps are now visible to it), and the empty
region the 8.x first-region bounce leaves in the Regions list (unchanged).

## A second beat with an edit round, live (2026-10-13)

**Run** (`live/scen_beat2.py`, then `scen_beat2_fix.py` in the same sessions; fresh session per version, Dummy
backend, avldrums.lv2 installed). A different beat from the 2026-10-11 one: `set_tempo 140`; `create_midi_track
Drums gm:drums` + `insert_drum_pattern trap`, 2 bars; `create_midi_track Bass` + `insert_bassline F vi_IV_I_V
bounce`; `create_midi_track Keys` + `insert_chord_progression F vi_IV_I_V` (default velocity 90); `duplicate_region`
to 8 bars. Then the edit round a user would type, "make the drums busier, mute the chords for bars 1-2 and turn
them up a bit", as an agent would do it: `insert_midi_notes` with 128 16th hi-hats over the 8 bars (velocity 85
on the 8ths, 65 between, channel 0, the tool's default); `edit_midi_notes` on Keys, beats 0-8, delete;
`set_track_gain Keys +4`. Exports (mix plus each track solo) before and after the edits, then three `undo`s.

**What worked, identically on 8.12 and 9.8:**
- Kit, regions on the bar grid (drums 0/8/16/24, bass and keys 0/16), 120/32/24 notes, every call verified.
- The hats went into all four drum copies in one step; one undo took them out of all four.
- The chords are silent in bars 1-2 (-96 dB) and play from bar 3; `notes 24 -> 18`.
- `set_track_gain +4` lifted the keys about 3.4 dB against the drums (from the solved mix).
- The three undos put every region back note for note (region dumps identical to before the edits).

**What was wrong.** 80 of the 128 new hats landed on hats the trap pattern already had: same pitch, same tick
(the pattern's on channel 9, the new ones on 0; the kit plays every channel alike). Ardour kept both notes, so the
drum track held 248 notes where 168 sound. On the kit a doubled hit is the same sample twice at once: at the
velocity-65 positions a doubled hat peaked at -11.5 dB and a single one at -17.6 to -19 dB, so "busier" came out as
stray accents on the old hat positions (velocity-65 hats spread over 8.8 dB). The tool answered `inserted: 128`
and `notes 120 -> 248`, nothing about it. Any "add a kick on 1", a second pattern on top, or a fill written over
a groove does the same.

**Fix (44a9164).** `insert_midi_notes` now treats a new note on the same pitch and tick as an existing one (any
channel) as replacing it: the old note is removed in the same note diff that adds the new one, so one undo puts
it back. Repeats inside one call are written once. The bridge returns `replaced_same_onset` and
`duplicates_in_call`; every insert tool (`insert_midi_notes`, `insert_drum_pattern`, `insert_bassline`,
`insert_chord`, `insert_chord_progression`) adds `replaced_existing` and a one-line note when it happened. The
Python mock follows the same rule. A note on another pitch is left alone; since 2026-10-15 a note up to
40 ticks away counts as the same hit (see the lo-fi run below).

**Checked live after the fix** (same sessions, back at the pre-edit state through the undos, bridge reloaded):

| | Before | After |
|---|---|---|
| Hats inserted over the trap pattern | `inserted: 128`, notes 120 -> 248 | `inserted: 128, replaced_existing: 80`, notes 120 -> 168 |
| Doubled onsets on the drum track | 80 | 0 |
| Velocity-65 hat peaks (32 positions clear of kick and snare) | -19.8 to -11.0 dB | -17.4 to -14.5 dB |
| A formerly doubled hat vs a single one (beats 1.75 / 1.25) | -11.5 / -17.6 dB | -15.2 / -14.6 dB |
| Undo of the hats | restored | restored, the 80 old hats back with their old velocity and channel |

**Still open from this run.** At the default chord velocity (90) the keys sit about 9 dB under the drums (drums
-19 dB, bass -26 dB, keys -28 dB RMS); at velocity 70 on 2026-10-11 it was 11 dB. Audible, but quiet for a
first mix.

## Default mix balance, live (2026-10-14)

**Run** (`live/scen_balance.py`, fresh session per version, Dummy backend, avldrums.lv2 installed). Both
earlier beats built with every tool at its defaults, as an agent would: hip-hop at 90 (A, `i_VII_VI_V`,
syncopated bass) and trap at 140 (F, `vi_IV_I_V`, bounce bass); kit drums, Reasonable Synth bass and chords
(default chord velocity 90), each 2 bars copied to 8. One mix export and one solo export per track per beat.
Simple export peak-normalises every file, so the level of each track in the mix was solved by least squares
(mix = sum of scaled solos; fit residual -85 dB). Loudness is K-weighted (the BS.1770 filter), relative to the
drums. Run once with the old bridge, then in fresh sessions with the new one.

| Relative to the drums (LU, K-weighted; RMS dB in brackets) | Bass before | Chords before | Bass after | Chords after |
|---|---|---|---|---|
| Hip-hop at 90 | -5.5 (-5.1) | -8.1 (-9.1) | -1.4 (-1.1) | -4.0 (-5.1) |
| Trap at 140 | -7.0 (-6.6) | -8.0 (-9.1) | -3.0 (-2.5) | -3.9 (-5.0) |

Identical on 8.12 and 9.8 to the 0.1 dB.

**Why.** AVL Drumkits' samples are recorded hot; Reasonable Synth at the velocities Stem writes is not. Stem
gave every new track a 0 dB fader, so the instrument decided the balance and the chords were buried.

**Fix (092aaca).** A track that loads a sampled kit (by `gm:drums` or by its id) starts with its fader at
-4 dB, set inside `create_midi_track` before its journal entry, so undo of the creation still removes the
whole track in one step. The result carries `starting_gain_db: -4` and the tool adds a `level_note` saying
why and that `set_track_gain` changes it. Turning the loud source down rather than the synths up keeps the
mix's headroom. GMSynth, Reasonable Synth and the no-kit fallback keep 0 dB. Read back live: the mixer
shows the kit tracks at -4.0 dB and the others at 0; every insert and copy in the run still verified.

**Not covered.** Velocities were left alone (chords 90, bass 100). Other instruments a user picks by id
(not the kit) start at 0 dB as before. Nothing was listened to; the balance is a loudness measure, not a
mix judgement.

## A third beat: lo-fi at 75 with swing, live (2026-10-15)

**Run** (`live/scen_lofi.py`, fresh session per version, Dummy backend, avldrums.lv2 installed). What an agent
does for "a lo-fi beat at 75, swung": `set_tempo 75`; `create_midi_track Drums gm:drums` + `insert_drum_pattern
hip_hop`, 2 bars; `quantize` grid 1/16, swing 0.33; `humanize` (0.02 beats, velocity 8, seed 7); Keys: four
`insert_chord` calls, Dm7 G7 Cmaj7 Am7, a bar each; Bass: roots on 1 and the and of 3 by `insert_midi_notes`;
`duplicate_region` to 8 bars on all three. Then the edit "put a kick on the one of every bar" (8 kicks on the
grid), an undo, and save. Exports (mix and each track solo, 12 bars) after the build and after the edit.

**What was wrong, identically on 8.12 and 9.8:**
- **A silent bar after every loop.** Swing moved the last 16th hat from 7.75 to 7.8325; its 0.2-beat tail
  ended at 8.0325, so the drum region grew a whole bar, 8 -> 12 beats (`quantize` reported only "1 region(s)
  moved or resized"). `duplicate_region` then put the copies on beats 12, 24 and 36. Drums solo, RMS per bar:
  -20.0 -20.3 **-62.9** -20.0 -20.3 **-62.9** ... through bar 12, while the chords and bass stopped after bar 8.
  So bars 3, 6 and 9 had no drums and the loop slid a bar against the chords with every copy.
- **Flams on the downbeats.** `humanize` had left kicks a few ticks off the grid (e.g. 4.00417). The 8 new
  kicks replaced the 3 that sat exactly on the grid and stacked on the other 5, 8 ticks (3 ms) apart. Where
  doubled, the downbeat came out about 1.9 dB louder than a single kick (RMS over 120 ms: -10.6 vs -12.5 dB
  on 8.12, -9.9 vs -11.7 on 9.8). The tool reported only the 3.

**Fix 1 (797e11c).** A tail that pokes past its region's end by less than a 16th note (0.25 beats) no longer
grows the region; the note is trimmed to end with the region, in the same note diff, so one undo restores its
length. A note that starts past the end, or a tail held longer than a 16th into the next bar, still grows the
region as before. Applies to inserts, replaces (so `quantize`, `humanize` and the other edit tools) and to a
new region made by the first insert. Notes written back unchanged by the edit tools are never trimmed. The
bridge returns `tails_trimmed`; the tools add it with a one-line `tail_note`. The Python mock's regions now
follow the same rule and whole-bar sizes.

**Fix 2 (5ac28d9).** An insert also replaces an existing note of the same pitch within 40 ticks (about 0.02
beats, the most `humanize` moves a note by default), counted apart as `replaced_near_onset`. Notes written in
one call are only merged when exactly identical, so a flam written on purpose in one call stays; the tool's
note says so. A note a 64th away is another note.

**Checked live after both fixes** (fresh sessions, `bridge_after_near.lua`, same on both versions except where
shown):

| | Before | After |
|---|---|---|
| Drum region after swing and humanize | 12 beats | 8 beats, `tails_trimmed: 1` each |
| `duplicate_region` x3 | copies at 12, 24, 36 | copies at 8, 16, 24 |
| Drums solo, RMS per bar 1-12 | -20.0 -20.3 -62.9, repeated through bar 12 | -20.0 -20.3 for bars 1-8 (8.12; 9.8 -19.4 -19.8), then decay and silence |
| Kicks on the one | `replaced_existing: 3`, 5 stacked 8 ticks apart | `replaced_existing: 8` (4 exact, 4 near), none stacked |
| Downbeat RMS, formerly doubled vs single | -10.6 vs -12.5 (8.12), -9.9 vs -11.7 (9.8) | -12.3 vs -12.5, -11.6 vs -11.7 |
| Undo of the kicks | | restored: drum regions dump identical to before the edit |

Keys and bass were unaffected throughout (regions 0/16, every bar sounding, nothing after bar 8). An earlier
pass with fix 1 only showed the region and copies fixed and the 4 flams still there (`explofi_afterA`).

**Not covered.** Swing was tried on 1/16 at 0.33 and humanize at its default; a much larger humanize (up to
0.25 beats) still escapes the 40-tick window. A flam added in a later call, on top of an existing stroke,
replaces that stroke (the tool says so). Bars are still assumed to be 4 beats.

## Meter-aware bars: a 3/4 waltz, live (2026-10-16)

**Run** (`live/scen_waltz.py`, fresh session per version and phase, Dummy backend, avldrums.lv2 installed).
What an agent does for "a waltz at 90": `set_tempo 90`, 3/4, `create_midi_track Drums gm:drums` +
`insert_drum_pattern waltz` 2 bars; Keys: `insert_chord_progression C I_V_vi_IV` at its default length; Bass:
`insert_bassline` pulse; then `duplicate_region` to 8 bars (drums x3, keys and bass x1); a locate to beat 6 and
`get_playhead`; exports (mix and each track solo, 10 bars of 3/4) and save. Before: the bridge as of 7437c18,
which has no `set_meter`, so the meter was set the way a user sets it in Ardour (TempoMap `write_copy` /
`set_meter (Meter (3, 4), 0)` / `update` from Lua). The Python tools were the new ones in both phases, so the
difference is the bridge's bar math alone.

**What was wrong, identically on 8.12 and 9.8.** The overview read 3/4 and `get_playhead` put beat 6 at bar 3,
but the bridge still sized regions in 4-beat bars: the 2-bar waltz (6 beats) got an 8-beat region and the
copies landed on beats 8, 16 and 24. Drums solo, 120 ms after each beat: silent on beats 6-7, 14-15 and 22-23;
per 3/4 bar the RMS read -18.8 -18.8 -20.5 -18.8 -23.7 -19.6 -18.8 -26.7 -18.8 -18.8, so the drums
stumbled two beats every two bars, drifted against the chords, and kept playing through bar 10 after the
chords stopped at bar 8. `duplicate_region` reported the copies' beats, nothing else.

**Fix (32094d6).** `set_meter` writes the meter at the session start through the same stock tempo-map path
as `set_tempo` (not on Ardour's undo stack; the bridge journal undoes it) and reads it back; a meter Ardour
does not take is put back and refused. A bar is the meter's length in quarter-note beats, read from
`TempoMap:meter_at (0)` on every sizing: region sizes, the minimum size of a new region, the growth of a
region and the swing tail rule all end on that bar line. The Python mock does the same. On the tools side:
chord progressions, basslines and `insert_chord` default to one bar of the meter; `insert_drum_pattern`
counts bars of the meter, has `waltz` (3/4) and `six_eight` (6/8) styles, cuts a 4/4 groove to the bar in a
three-beat meter (and says so), and refuses a three-beat style in 4/4 with the `set_meter` way out. The
overview reports `beats_per_bar`; `set_meter` lists regions that are not whole bars of the new meter.

**Checked live after the fix** (fresh sessions, `bridge_after.lua`, the same on both versions):

| | Before | After |
|---|---|---|
| `set_meter 6/8`, read back from the tempo map, then undo | (no `set_meter`) | 6/8, `beats_per_bar: 3`; undo -> 4/4, `restored: true` |
| Drum region for 2 bars of 3/4 | 8 beats | 6 beats |
| `duplicate_region` x3 | copies at 8, 16, 24 | copies at 6, 12, 18 |
| Drums solo, silent beats 0-29 | 6, 7, 14, 15, 22, 23 | 24-29 (after the end, with the chords) |
| Drums solo, RMS per bar 1-10 | -18.8 -18.8 -20.5 -18.8 -23.7 -19.6 -18.8 -26.7 -18.8 -18.8 | -18.8 for bars 1-8, then -84.9 -87.8 |
| Keys and bass | 4 chords of 3 beats (the tools' new default), copies at 12 | same |
| `get_playhead` at beat 6 | bar 3, beat 1 | bar 3, beat 1 |

The meter written through `Temporal.Meter (d, n)` and `TempoMap:set_meter` was read back as written on both
versions (3/4, 6/8, and 4/4 after undo). Save worked on both.

**Not covered.** One meter from the session start. A meter change later in the song is not followed (bars are
counted from beat 0 in the first meter), and `set_meter` only writes at the start. Regions made before a meter
change keep their length; `set_meter` lists them rather than resizing them. The waltz and six_eight patterns
were checked for timing, not musical feel. Nothing was listened to.

## Song sections: intro, verse, chorus, drop, fill, live (2026-10-17)

**Run** (`live/scen_struct.py`, fresh session per version and phase, Dummy backend, avldrums.lv2 installed).
What an agent does for "make it a song: a 4-bar intro with just keys, then verse and chorus, a 2-bar drop
with only drums, an outro, and a fill into the chorus", at 100 bpm in 4/4: `create_midi_track` Drums
(`gm:drums`), Bass, Keys; Keys `insert_chord_progression C I_V_vi_IV` from beat 0, `duplicate_region` x3;
Bass `insert_bassline ... start_beat 16` (in at bar 5), then `duplicate_region` x2 of that region; Drums
`insert_drum_pattern hip_hop bars 2 start_beat 16`, `duplicate_region` x5; the fill in bar 8 as
`edit_midi_notes` (delete beats 28-32) plus `insert_midi_notes` (snare 16ths, four toms, a crash on the
chorus downbeat); the drop as `write_automation` gain on Keys and Bass (0 dB, -90 dB from beat 48 to 56,
back to 0); `add_marker` Intro, Verse, Chorus, Drop, Outro at the section starts (seconds from the tempo);
then exports (mix and each track solo, 17 bars) and save. Before: the bridge as of 746aa67. After: the
new one (`bridge_after.lua`), plus a pickup (two bass notes on beats 15 and 15.5) and its undo, and a sixth
marker and its undo. The exports are peak-normalised, so each track's level in the mix was solved by least
squares from the mix and the solos (fit residual -66 dB), as on 2026-10-14.

**What was wrong, identically on 8.12 and 9.8.**
- **A part that comes in late started its region at beat 0.** The bassline from beat 16 got a region from
  0 to 32 (16 empty beats, then the notes), the 2-bar drum pattern from 16 a region from 0 to 24. Every
  `duplicate_region` copy carried that silence: bass copies at 32 and 64, drum copies at 24, 48, 72, ... The
  bass was silent through the whole chorus (bars 9-12), the drums played two bars in every six, the "drop"
  was dead silence, and the outro had no drums. The fill's `edit_midi_notes` found "no notes in that
  selection" (bar 8 had no drums). The tools reported the copies' beats (24, 48, ..., `end_beat 144`) and
  nothing else.
- **Markers 4 and 5 kept Ardour's default names.** `Location:id ()` reads back as junk on both versions (0,
  or the same value as another marker; read live), and `add_marker` used it to find the marker it had just
  added. Drop and Outro (8.12) or Outro (9.8) were added as "mark1"/"mark2", the tool answered "Ardour
  already has a marker at 28.800 s", and the marker could not be undone.

**Fix.** 4716652: a new MIDI region starts on the bar line at or before its first note and ends on a bar
line (the Ardour 9 editor's `add_region` at that position; on 8.x the bounce of the track's empty start,
placed there with `timepos_t.from_ticks`). Notes before every region on a track, such as a pickup before a
part that comes in later, get a region of their own in front, ending no later than the first region
starts; before, they were refused with "move or extend that region to the left in Ardour first". It is
the same undo step as the notes. The Python mock does the same. e6f2879: `add_marker` tells markers apart by
name, position and flags, counted, and undo finds the marker the same way.

**Checked live after the fix** (fresh sessions, the same on both versions to 0.1 dB). Level of each track in
the mix per section, dB RMS (below -50 is silence):

| Section (bars) | Before: drums / bass / keys | After: drums / bass / keys |
|---|---|---|
| Intro (1-4) | -93 / -104 / -26 | -90 / -104 / -26 |
| Verse (5-8) | -21, -21, **-59**, -18 / -22 / -27 | -22, -22, -22, -18 (fill) / -22 / -27 |
| Chorus (9-12) | -23, **-63**, -21, -21 / **-59, -104, -104, -104** / -27 | -19, -22, -22, -22 / -22 / -27 |
| Drop (13-14) | **-59, -93** / -76, -67 / -77, -97 | -22, -22 / -78, -67 / -77, -97 |
| Outro (15-16) | **-93** / -22 / -26 | -22 / -22 / -27 |

| | Before | After |
|---|---|---|
| Bass region from `insert_bassline start_beat 16` | 0-32 | 16-32 |
| Drum region from `insert_drum_pattern ... start_beat 16` | 0-24 | 16-24 |
| `duplicate_region` copies (bass x2 / drums x5) | 32, 64 / 24, 48, 72, 96, 120 | 32, 48 / 24, 32, 40, 48, 56 |
| Fill: `edit_midi_notes` delete beats 28-32 | "no notes in that selection" | 21 notes deleted, 13 written |
| Markers in the overview | Intro, Verse, Chorus, mark1, mark2 (8.12); ..., Drop, mark1 (9.8) | Intro, Verse, Chorus, Drop, Outro |
| Pickup on beats 15 and 15.5, then undo | (not run) | new region 12-16 with the 2 notes; undo: regions 4 -> 3, `restored: true` |
| Sixth marker, then undo | (not run) | markers 6 -> 5, `restored: true` |

Save worked on both.

**Not covered.** Only MIDI regions; an audio region starts where its file is imported, as before. On the
private fork the first region on an empty track still comes from its own helper when it starts at beat 0
(not run here). `add_marker` still takes seconds; the agent converted bars at one tempo, which was exact here,
but a marker at "bar 9" after a tempo change needs the conversion at the right tempo. The drop was made with
gain automation, as there was no tool to mute or remove a single region then (since 2026-10-18 there is,
below). Nothing was listened to.

## Drops and breaks with region tools, live (2026-10-18)

**Why.** On 2026-10-17 the song's 2-bar drop (keys and bass out for bars 13-14) had to be faked with -90 dB
gain curves on whole tracks, because no tool could mute or remove a single region. That leaves automation a
user did not ask for on two faders, and "do a drop", "no bass in the chorus" or "end on keys" are ordinary
asks. New tools, each one undoable step:
- `set_region_muted` (region by id or index, `muted` true/false): `Region:set_muted` in a reversible command,
  read back, refused if Ardour did not take it. It answers with the beats and bars it covers ("silent from
  beat 48 to 56 (bars 13-14)").
- `remove_region`: `Playlist:remove_region`. Undo puts the same Region object back with `add_region` at the
  same position, then lowers it to its old layer (`add_region` puts it on top), so the same id comes back
  and what was buried stays buried.
- `split_region` (`at_beat` strictly inside the region): `Playlist:split_region`, what the editor's split
  does. The two pieces get new ids and are returned in timeline order. Undo takes them off and puts the
  original back. A 2-bar drop inside a 4-bar loop copy is a split, then a mute of one piece.

A note written into a muted region was already refused; the message now names `set_region_muted`. The tool
fingerprint counts a mute change, so the result says "1 region(s) muted or unmuted". The agent's prompt now
says to mute regions for a drop, and no longer suggests gain automation for it.

**Measured live before writing it** (both versions the same): `split_region`, `add_region`, `remove_region`,
`set_muted`, `lower` and `lower_to_bottom` are bound. A split of a 0-8 region at 4 gives two new regions,
0-4 and 4-8, that read the same MIDI model. Pieces of a region lying under another stay on its layer. A copy
(`clone_region`) of a muted region is muted, and so are the pieces of a split muted region. `Region:lower`
moves a region down one layer. The Lua test mock now does all of these.

**Run** (`live/scen_drop.py`, fresh sessions `dropb8` / `dropb9`, Dummy backend, avldrums.lv2). The same
song as 2026-10-17 (100 bpm, keys from bar 1, bass and drums in at bar 5 and looped, a fill in bar 8, five
markers), with the drop done the new way: `list_regions` on Keys and Bass, `split_region` of the 48-64
region at beat 56, `set_region_muted` on the 48-56 piece. Then exports (mix and each track solo, 17 bars),
then an edit round: "no bass in the chorus" (`set_region_muted` on the 32-48 bass region, bass solo export,
undo, export again); "end without drums" (`remove_region` on the last drum copy, undo); and undo back through
the markers and the four drop actions.

**Results, identical on 8.12 and 9.8.** Level per bar from the exports, dB RMS (exports are peak-normalised;
-87 is digital silence):

| Bars | 1-4 | 5-8 | 9-12 | **13-14 (drop)** | 15-16 |
|---|---|---|---|---|---|
| Keys solo | -19 to -20 | -20 | -20 | **-87, -87** | -19, -20 |
| Bass solo | -87 | -8 | -8 | **-44.5\*, -87** | -8 |
| Drums solo | -87 | -22 to -18 (fill) | -22 to -20 | -22, -22 | -22 |
| Mix | -26 | -18 to -16 | -17 to -18 | -21.5, -21.4 | -18 |
| Bass solo, chorus muted | -87 | -8 | **-44.5\*, -87, -87, -87** | -87 | -8 |
| Bass solo, after its undo | -87 | -8 | -8 | -44.5\*, -87 | -8 |

\* only the first 50 ms of the bar: the release of the last bass note before it (it ends 0.1 beat before
the bar line). From 50 ms on the bar is at -87.

| Step | Result (both versions) |
|---|---|
| `split_region` Keys 48-64 at 56 / Bass 48-64 at 56 | regions 4 -> 5 / 3 -> 4; pieces 48-56 and 56-64 with new ids |
| `set_region_muted` on the 48-56 pieces | "silent from beat 48 to 56 (bars 13-14)"; Keys notes read 48 -> 42, Bass 48 -> 40 |
| Automation in the saved session | none: every lane Off, no events (the drop is no longer automation) |
| `set_region_muted` bass 32-48, then undo | silent bars 9-12, then back to -8 dB. The undo said `restored: false` only because the harness had muted the Drums and Keys tracks in between to solo the bass; the bass region itself came back |
| `remove_region` last drum copy (56-64), then undo | 42 notes removed, regions 6 -> 5; undo: same 6 region ids, notes 244 again, region dump identical, `restored: true` |
| 5 marker undos, then 4 drop undos | each `restored: true`; Keys and Bass region dumps identical to before the drop |

A second check per version on a new track (`live/probe_layers.py`, output beside it): a copy laid over the
original at beat 0 (layer 1); `remove_region` on the original (layer 0), then undo: it came back at layer 0
with the copy still on top. Muting the top copy and splitting it at beat 4 gave two muted pieces, both on
layer 1, and `get_midi_notes` read only the 8 notes below them. `split_region` at the region's end beat was
refused ("not inside that region").

**Not covered.** Only MIDI regions were run; the tools take audio regions too (the same Ardour calls),
untested. After a split, the two pieces read one shared MIDI model, as in Ardour's own split (edits after a
split: next section). A note that crosses a split point plays up to the split only. Nothing was listened to.

## Editing after a split, live (2026-10-19)

**Why.** The two pieces of a split read one MIDI source, each showing its own part of it. A drop is a split
and a mute, so the next thing a user says is often an edit right next to it ("end on keys, one last hit on
beat 5", "move that half to the outro"). Whether an edit in one piece leaks into the other had not been run.

**Probe** (`live/probe_halves.py`, fresh sessions `halves8` / `halves9`, track P with one note per beat 0-7,
pitches 60-67, split at beat 4). What plays was read as a MIDI bounce of the track (`Track:bounce_range` with
no processor), as well as with `get_midi_notes`. Results identical on 8.12 and 9.8:

| Step after the split | Before the fix |
|---|---|
| add a note at 1.5; transpose beats 0-4; delete beats 4-8 (each then undone) | stays in its half. No leak |
| mute the second half, add a note in the first | stays in the first half |
| **remove the second half, add one hit at beat 5** | the first half grew to beat 8 and the 4 deleted notes came back: "notes 4 -> 9" for 1 inserted |
| **move the second half to beat 12, add a note at beat 5** | the first half grew over the moved half's notes: 64-67 played at 4-7 **and** 12-15, and the new note played at 5 **and** 13 |
| copy the first half to beat 16 | the copy's own source holds all 8 notes (4 hidden), so growing it later brings back the other half's |

Edits inside a piece cannot leak, since a piece's notes are written at source times only it shows. The leak is
a piece **growing** over source it did not show. Also measured: `Region:source(0):to_stateful():id():to_s()`
reads the source id on both versions (both pieces give the same id, a copy a new one);
`MidiRegion:midi_source(0):to_stateful():id()` read 0 or garbage.

**Fix.** A region now grows only over source that holds no note start and that no other region with the same
source shows. Past that point the new notes get a region of their own (on 8.x the same blank bounce as a
first region), and a tail running into it is cut at the region's end. Tool results say `new_regions` /
`tails_cut` with a `region_note` saying why. Found while doing it: on 8.x that blank bounce read `[0, len)` of
the track, which is only blank on an empty track or before the first region. It now reads the range the new
region will cover. A plain region (nothing hidden past its end) still grows as before.

**Run with the fix** (`live/probe_halves_fixed.py`, sessions `fixa8` / `fixa9`; the same steps on the old
bridge in `befa8` / `befa9`). Identical on 8.12 and 9.8:

| Step | Plays (MIDI bounce) |
|---|---|
| remove second half, hit at 5 | 60-63 at 0-3, 84 at 5. Regions 0-4 and a new 4-8 holding only the hit. Undo: back to 0-4 |
| remove second half, 2-beat note from beat 3 | no growth; the note is cut to end at beat 4, where it stopped sounding anyway (before: the region grew and the 4 removed notes came back) |
| move second half to 12, note at 5 | 60-63 at 0-3, 84 at 5, 64-67 at 12-15 only. No echo at 13 |
| copy first half to 16, note at 21 | copy 60-63 at 16-19, 84 at 21. The hidden 64-67 stay hidden |
| plain region 16-24, note at 25; pickup at 15 | grows to 28; the pickup gets its own 12-16 region holding only it |
| undo everything back through the split | the original 0-8 region and its 8 notes |

From the exports (track solo, 120 bpm, dB RMS of the first 0.4 s of each beat, peak-normalised):

| Beat | 4 | 5 | 6 | 7 | 12-15 |
|---|---|---|---|---|---|
| remove + hit, before | -11 | -8.3 (two notes) | -11 | -11 | -90 |
| remove + hit, fixed | **-90** | -7.1 | **-90** | **-90** | -90 |
| move + note, before | -11 | -8.3 | -11 | -11 | -11, **-8.3**, -11, -11 |
| move + note, fixed | **-90** | -7.1 | **-90** | **-90** | -7.1 each |

At beat 13 of "move + note", the band around the new note's pitch (C6, 1047 Hz) was level with the F4
there before (63.3 vs 63.2 dB), and 16 dB under it after (51.8 vs 67.8; what is left is the F4's own third
harmonic, 1048 Hz). Mock tests in `tests/test_split_halves.py` (bridge under the Lua mock, which now gives
regions a source id and shifts bounced notes to the bounce's start; and the Python mock).

**Not covered.** A user's own trim in Ardour leaves hidden notes past a region's end too; Stem now stops at
them the same way, but that was only run through the mock. Growing to the left is not something Stem does.
Audio regions untested. Nothing was listened to.

## Deep house, live (2026-10-20)

Stock Ardour 9.8 (Debian forky chroot, headless, dummy backend), with
zynaddsubfx-lv2, setbfree, mda-lv2, calf-plugins, x42-plugins,
dragonfly-reverb-lv2, drumkv1-lv2 and hydrogen-drumkits installed, and the
two Stem house kits written by `python -m stem.kits install`.

**The proof track.** `examples/deep_house_track.py` is the run as tool
calls: 122 bpm, A minor, 80 bars (Intro 16, Groove 16, Breakdown 12, Build 4,
Drop 16, Outro 16, one marker each), 79 Stem calls (3 refused with a clear
reason and redone: two Dragonfly Hall ids I guessed wrong, and a fixed gain
on a track whose fader follows a curve). Measured from float exports, then
mastered with ffmpeg (high-pass 25 Hz, +6 dB into a peak limiter that touches
0.2 % of samples by more than 1 dB): 2:39, -13.1 LUFS, -1.9 dBTP, LRA 5.8,
no interior silence. Nobody has listened to it by ear.

| Stem LUFS | Intro | Groove | Break | Build | Drop | Outro |
|---|---|---|---|---|---|---|
| Drums | -22.0 | -20.8 | -23.1 | -26.9 | -20.0 | -22.0 |
| Bass | | -21.2 | -23.2 | | -20.9 | -20.8 |
| Keys | -25.9 | -27.3 | -21.8 | -23.9 | -26.4 | -26.7 |
| Organ | | | | | -27.6 | |
| Pad | | | -24.3 | -24.3 | | |
| Mix | -21.2 | -17.4 | -17.4 | -19.5 | -16.6 | -19.1 |

In the mix, 20-120 Hz carries the most energy in every section with drums
(2-3 dB under the total), 5-20 kHz sits 9-12 dB under it (hats not harsh),
and below 150 Hz L/R correlate at 1.00 once the bass is folded to mono (it
was 0.91: zyn's analog bass is slightly stereo).

**Found live.**
- `Session:simple_export()` uses the "CD (Red Book)" preset, which
  **normalizes every file to 0 dBFS**. Every solo stem came out peaking at
  1.0, so levels compared between exports were meaningless. Exports now use
  a preset on Ardour's "BWAV 32float Export" format (no normalize); balances
  measured from earlier harness exports should be read with that in mind.
- Presets that sound an octave off (measured by exporting one note and
  finding its fundamental): MDA JX10 basses -24, DX10 Sine Bass -24, synthv1
  default -24, zyn Soft Saw Bass -24, zyn Basic Thick Bass -12, setBfree
  default -12 (16' drawbar), Calf Organ Std Jimmy -12, Calf Monosynth Fat
  Bass +12. `stem/sounds.py` holds them; the generators write those sounds
  shifted and say so; `create_midi_track` reports it.
- drumkv1 presets load through `state:state` (the base64 kit XML) plus port
  values; DEF1_VELOCITY defaults to 0.2, which flattens ghost notes, so the
  Stem kits set 0.7 and turn note-offs off.
- A closed hat on the same 16th as an open hat (one choke group) cuts it
  dead; the grooves never put them together.
- The humanize bug from 2026-10-19 (an early downbeat kick made a 1-bar
  region and the loop copies lost it) is fixed: after humanizing bars 17-32
  with timing ±0.012 beats and the kick locked, the drum track is still one
  region, 256 kicks, all on the grid.
- Filter sweeps (Calf Filter "Frequency", log-spaced points) and the pump
  (x42 Stereo Balance "Trim/Gain [dB]" ducked on each kick) were checked
  earlier the same day: the sweep raised energy above 2 kHz by ~20 dB, the
  pump ducks ~9 dB per beat.

**Still basic or off.** The keys (MDA ePiano) have almost nothing above
2 kHz, warm but dull; the breakdown measures as loud as the groove; the
crash is an acoustic Black Pearl sample in an electronic kit; the riser is
one wind patch, not a designed sweep; there is no master bus processing in
Stem itself (the limiter is ffmpeg).

## Heavy drop, live (2026-10-20)

Stock Ardour 9.8 (Debian forky chroot, headless, dummy backend), the same
LV2s as "Deep house" plus `python -m stem.kits install` from this branch
(three kits now, with Stem's synthesized FX). Oli heard v1 and asked for "a
heavy drop inspired by Daft Punk". 8.12 was not run for these tools.

**The track.** `examples/deep_house_track.py` (v2), 119 Stem calls, 0 errors
on the final run (earlier runs: two set_track_gain refusals on faders the
riser automates, which led to add_riser's level arguments). 122 bpm, A
minor, 80 bars: Intro 16, Groove 16 (kept from v1), Breakdown 8, Build 8,
Drop 16, Outro 16. 2:39, 256k MP3 at /home/user/tab/files/stem_deep_house_v2.mp3;
no ffmpeg processing besides the encode (the limiter is Stem's).

| Mix LUFS (MP3) | Intro | Groove | Break | Build | Drop | Outro |
|---|---|---|---|---|---|---|
| final | -16.9 | -14.4 | -19.8 | -15.1 | -11.8 | -16.0 |
| before the master chain | -21.6 | -18.9 | -24.7 | -19.7 | -16.9 | -20.6 |

So the arrangement alone puts the breakdown 5.8 LU under the groove and the
drop 2.0 over; the limiter, driven 3.8 dB harder in the drop (automation on
its Input Gain), makes it 2.6. True peak -1.2 dBTP after the encode; the
pre-master mix peaks at -2.75 dBFS (no clipping before the limiter). Build
rises bar by bar (-22 to -15.5 dB RMS), the vacuum beat is -31.8, the drop's
first beat -11.8.

**Pump, measured from audio**: the music bus exported with the pump on and
with its gain plugin bypassed (master chain off for both); the ratio of the
two envelopes per 16th of a beat is the gain the pump applied: -9.6 dB on the
kick, -3.6 after a 16th... back to 0 by the second 8th (drop, depth set 10);
-6.0 in the groove (set 6). Measuring a pumped bus against itself alone
reads 17 dB in the groove: the rolling bass is off the kick anyway.

**Low end.** The riff (Calf Monosynth, two saws an octave apart, 24 dB
low-pass with an envelope, Calf Saturator heavy + ZynDistortion, Stereo
Balance mono) sounds at the written pitch (A2 peak at 110.8 Hz, the second
oscillator at 53 Hz) and is 1.00 correlated; the mix is 0.98 under 150 Hz.

**Found live.**
- `Session:new_audio_route` needs `ARDOUR.RouteGroup ()` on 9.8 like
  new_midi_track: a bare nil segfaulted Ardour twice.
- Ports have no `get_connections` in Lua; what an output feeds is read with
  `Port:connected_to` against every route's inputs. `IO:disconnect_all (nil)`
  then `Port:connect (name)` re-routes; a new bus auto-connects to the Master.
- A low-pass on the music bus does not take the riff out of the build (its
  fundamental is under the cutoff): the riff needs its own gain curve there.
- A -1.2 dB true-peak ceiling came out at -0.56 dBTP after 256k MP3; -2.0
  gave -1.2.
- A fresh Ardour home shows the first-run wizard and ignores `-N`; one run
  through it (or a copied config) fixes that. The float export preset names
  files by timespan, so the preset needs `timespan` enabled, not `label`.

Undo, live (`live/bustest.py`): create_bus with a track, a bus fader move,
then undo twice: the bus is gone and the track feeds the Master again;
route_to_bus and its undo the same.

**Not covered.** Only 9.8 was run (8.12 since 2026-10-21, below). Nothing
was listened to.

## Mixing tools on 8.12, and silent kits without lv2-dev, live (2026-10-21)

Fresh Debian chroots: stock Ardour 8.12 (trixie) and 9.8 (forky), headless,
Dummy backend, with the plugin packages from "Heavy drop" but **without
lv2-dev**, plus `python -m stem.kits install`. `examples/deep_house_track.py`
replayed in full on each (119 tool calls).

**Found, the same on both versions.**
- Without the LV2 spec bundles (Debian's `lv2-dev`, which yesterday's chroot
  happened to have), lilv reports every plugin's category as "Plugin", and
  drumkv1, which has an audio input, reads `is_instrument () == false`.
  Three things followed, each silent:
  - `list_instruments` hid drumkv1, so the style guides found no house kit
    (the replay stopped at a KeyError);
  - strict I/O left a drumkv1 MIDI track with 0 audio outputs: it fed nothing;
  - `Route:the_instrument ()` was nil, so the kit preset was skipped and the
    result said `preset: ""` with no error.
  Fixed in the bridge: drumkv1 counts as an instrument, its track is created
  with strict I/O off (two outputs, auto-connected to the Master), the
  instrument is found by its plugin, and a requested preset that did not load
  is reported. `Route:set_strict_io (false)` on an idle track works, but
  called right after the preset load it hung the GUI thread on both versions,
  so the bridge does not do that.
- Running the mixing tools end to end through the Lua mock showed that a plain
  `undo` after `add_master_chain` (12 bridge actions) took back only the last
  parameter and reported `restored: false`. `undo` without an id now takes
  back the whole last tool call.

**After the fixes**, both versions: 119 calls, 0 errors. Buses, routing and all
166 effect parameter values on the Music bus, the Master and the riff read
back identical on 8.12 and 9.8. Undo of `create_bus` and `route_to_bus`
(`live/bustest.py`) works on 8.12 as on 9.8. From the exports (default export,
which normalizes, so only differences are meaningful), relative to the groove:

| LU | Intro | Breakdown | Build | Drop | Outro |
|---|---|---|---|---|---|
| 8.12 | -2.5 | -5.3 | -0.7 | +2.7 | -1.5 |
| 9.8 | -2.6 | -5.4 | -0.7 | +2.5 | -1.6 |

The drums-only exports match to 0.1 dB on both versions and are not silent
(before the fix: -95 dBFS, digital silence). Nothing was listened to.

**House keys** (`live/keys_probe.py`, 9.8): one Am9 stab (A3-B4) four times
per candidate, exported solo; level of a band relative to the whole file.

| keys | 2-5 kHz | 5-12 kHz | lowest strong partial |
|---|---|---|---|
| MDA ePiano Default (the old pick) | -22.5 dB | -38.4 dB | 219 Hz |
| same, Treble Boost 1.0, Hardness 0.75 (the new pick) | -17.2 | -32.7 | 219 |
| zyn Rhodes: FM Rhodes 1 | -10.8 | -22.0 | 217 |
| zyn the_mysterious_bank_4: 80s rhodes | -10.3 | -19.1 | 217 |

The style guide now hands the ePiano pick those two settings. The zyn presets
are brighter but sustain like an FM piano; they stay alternatives.

## Vocoder robot lead, and replace dedupe, live (2026-10-22)

Fresh Debian chroots again: stock Ardour 8.12 (trixie) and 9.8 (forky),
headless, Dummy backend, the "Heavy drop" plugin packages, **no lv2-dev**,
`python -m stem.kits install`. Exports with a 32-bit float preset (no
normalising), so levels compare.

**Side-chain routing from Lua works on both versions.** Calf Vocoder has four
audio inputs: `in_l`/`in_r` (carrier) and `sidechain`/`sidechain2`
(modulator), the last two not flagged as side-chain pins, so Ardour maps only
the first two and the vocoder plays silence. What the bridge does:
- `Route:add_sidechain (proc)` gives the insert a one-port side-chain IO
  (`SC Carrier/Calf Vocoder 1/audio_in 1`); `PluginInsert:add_sidechain` is
  not bound.
- `ins:input_map (0)` / `ChanMapping:set (DataType ("audio"), pin, buffer)` /
  `ins:set_input_map (0, map)` map pins 2 and 3 to the side-chain buffer. That
  buffer comes after the channels the route delivers at the plugin
  (`ins:input_streams ()`): 2 after a stereo synth, but 1 on a mono audio
  track. `set_input_map` silently ignores a pin mapped to a buffer that does
  not exist. The first probe hit that: a mono carrier, pins mapped to 2, and
  the modulator meter read 0. With the right index it read 0.90.
- The modulator track's outputs are disconnected and connected to the
  side-chain port, so the dry voice is no longer heard on the Master.
- A raw probe (9.8, a 110 Hz saw carrier and a two-word voice) proved it:
  carrier alone through the vocoder was digital silence; with the voice on the
  side-chain, the output followed the voice's syllables and was silent where
  the saw kept playing without voice.

**The tools, live** (`live/voc_scen2.py`, 38 calls, 0 errors on each version):
- A Calf Monosynth carrier set with `VOCODER_CARRIER`, a 2-bar melody (A3-E4).
- `render_robot_voice("feel the mu-sic to-nite ...", follow_track=Carrier)`:
  12 syllables placed on the 12 note onsets.
- `add_vocoder`: pins read back `0,1,2,2`, the voice feeds only the
  side-chain, and the voice no longer feeds the Master.
- Measured on the exports, identical on 8.12 and 9.8 (difference -118 dB):

| check | robot | talkbox | choir |
|---|---|---|---|
| syllable spectrum matches the voice's (same / other syllable) | 0.44 / -0.08 | 0.24 / -0.05 | 0.23 / -0.05 |
| syllables at the written note's pitch | 11/12 | 10/12 | 11/12 |
| RMS / peak (dry carrier -11.9 dB) | -12.8 / -1.7 | -11.0 / +0.3 at Out 0.6 | -12.6 / -2.1 |

  The talkbox character's Out is now 0.5. "Spectrum matches" is the per-syllable
  correlation of (vocoded minus dry carrier) with the voice's own spectrum,
  both taken relative to their average over all syllables, in 16 log bands
  from 200 Hz to 8 kHz.
- **Register matters.** The same phrase an octave higher (A4-E5) matched only
  0.28 against -0.06, and the syllables spread over 20 dB instead of 12: the
  carrier's harmonics are too far apart for the first formant. So
  `add_vocoder` warns when the carrier's median note is above E4.
- Out at 1.0 ran 8 dB over the dry carrier with peaks at +7 dBFS. Each
  character now sets Out to bring the level back.
- Undo of `add_vocoder`: the vocoder is gone and the voice feeds the Master
  again; re-adding works. A MIDI track with no instrument is refused as a
  carrier (no audio to vocode); this was found in the mock, not run live.
- **Save:** the session file holds the side-chain IO with its connections to
  the voice and the input map (pins 2, 3 to buffer 2) on both versions.
  Reopening was verified on 2026-10-23 (below).

**v3 of the proof track** (`examples/deep_house_track.py`): 147 calls, 0
errors on both versions.
- The robot lead in the second half of the drop is now the vocoder: the
  motif an octave down on the carrier, saying "we can feel the music taking
  over now" four times, 44 syllables.
- Lead stem (9.8, voice unmuted): silent before beat 224. Its envelope
  follows the voice at 0.70 correlation (eighth-beat frames). Syllable
  spectrum match 0.53 against -0.05. 8.12 and 9.8 match to -118 dB.
- With the voice track muted, the lead stem was digital silence.
- MP3 at 256k (`/home/user/tab/files/stem_deep_house_v3.mp3`, 2:39):

| LUFS | Intro | Groove | Break | Build | Drop | Drop 2nd half | Outro |
|---|---|---|---|---|---|---|---|
| v3 | -16.8 | -14.3 | -19.6 | -15.0 | -11.6 | -11.3 | -15.8 |
| v2 | -16.9 | -14.4 | -19.8 | -15.1 | -11.8 | -11.8 | -16.0 |

  True peak -1.1 dBTP (v2 -1.2). The drop hits at 1:34 and the vocoder at
  1:50. Nothing was listened to.

**replace_midi_notes dedupe**, live on both versions (`live/dedupe_live.py`):
- Kicks at 0, 3.5 and a humanized 4.01. Replacing [3.25, 3.75) with a kick
  at 4.0 left 0 and 4.0, with `replaced_near_onset: 1`. Before, there were
  two kicks 19 ticks apart. Undo brought back all three.
- `edit_midi_notes` moving 3.5 onto 4.0 did the same and reported it.
- Two stacked identical notes, one edited to velocity 50: both stay.
- Found live only: each `note_list ()` walk hands out new NotePtr wrappers,
  so the first version, which keyed "notes this call mentions" by note object,
  deleted the kept copy. The Lua mock reuses its note tables and could not
  show it. Notes are now matched by value.

## Vocoder survives save, quit and reopen, live (2026-10-23)

**Reopening headless, no dialogs.** Yesterday's reopen stopped at the
first-run wizard and then the engine dialog. Three files in the Ardour
config dir (`~/.config/ardour8` or `ardour9`) skip every startup dialog when
a saved session is opened (`ardour9 <session dir>`):
- an empty `.a9` (`.a8`): Ardour's "been here before" mark, so no first-run wizard;
- `instant.xml` with `<no-memory-warning/>`: no memory-locking warning;
- `config` with `<Option name="try-autostart-engine" value="1"/>` and a saved
  Dummy state under `<Extra><AudioMIDISetup><EngineStates>`: the engine
  starts on its own. A new session (`-N`) still shows the engine dialog
  (one click on Start).
The harness had also written `config` as root, so Ardour could never save
its engine state there. The real-level export preset (id `c0ffee00-…-032`,
"BWAV 32float Export", no normalize) is a file in `export/` beside it.
Quitting goes through `Editor:access_action ("Common", "Quit")` after a save,
not a kill. Script: `live/seed_config.sh` in the task folder.

**The run** (`voc_save.py`, `voc_reopen2.py`, `voc_repair.py`), both versions:
a Monosynth carrier, a robot voice from `render_robot_voice`, `add_vocoder`,
an export, `save_session`, quit, reopen, then read Ardour and export again.

| after reopen | 8.12 | 9.8 |
|---|---|---|
| Calf Vocoder still on the carrier, active | yes | yes |
| side-chain IO, modulator pins | 1 port, pins 2,2 | 1 port, pins 2,2 |
| voice feeds the side-chain only (not the Master) | yes | yes |
| lead RMS before / after | -17.7 / -17.5 dB | -17.7 / -17.7 dB |
| eighth-note envelope vs before: correlation, worst bar | 0.997, 0.8 dB | 1.000, 0.002 dB |
| voice muted after reopen | digital silence | digital silence |
| vocoder bypassed (dry carrier) | -12.3 dB, envelope corr -0.16 | same |

So the wiring is not dropped and the reopened session renders the vocoded
lead. 9.8 matches sample for sample (residual -42 dB); 8.12 starts the
oscillators at a different phase after reopen, so only the envelope matches.
A second reopen after the repairs below rendered the same as the first.

**Bug found on the way: asking twice stacked a second vocoder.** A chat that
asks for the vocoder again (or after reopening) got a second Calf Vocoder in
series. The voice moved off the first one, which then played silence, and the
second vocoded that silence. `add_vocoder` now looks at the carrier first:
- already wired to this voice: nothing changes, no undo step ("already wired");
- wiring broken (no side-chain, pins off it, the voice unplugged or also going
  to a bus or the Master): repaired in place, one undo, settings kept;
- fed by another voice: refused with the name of that voice.
Live on both versions: asking again changed nothing; the voice sent to a
"Music" bus by `create_bus` and, separately, moved to the Master by hand were
both repaired, and undo put the bus routing back. Exports after each repair
match the reopened lead (envelope 0.995 on 8.12, 0.999 on 9.8, within 0.9 dB).

## Markers keep their beat across tempo changes, live (2026-10-23)

Ardour keeps every marker in audio time on both versions, even one added at a
beat-time position or moved with `Location:set_start` (`is_beats ()` reads
false). So a marker stayed on its second when the tempo changed: at 122 bpm a
marker on beat 16, after `set_tempo 100`, sat on beat 13.1 (7.87 s). And a chat
had to turn bars into seconds at whatever tempo it believed was current.
- `add_marker` takes `bar` or `beat` (seconds still work). The beat goes through
  Ardour's tempo map in the bridge.
- `set_tempo` moves markers and ranges back onto their beats, like curves, and
  its undo moves them back.
- Undo of a marker finds it by name plus its sample or its beat.

Live (`mark_live.py`), identical on 8.12 and 9.8: at 122 bpm `bar=7` landed on
beat 24 (11.803 s) and `beat=37.5` on 18.443 s. After `set_tempo 100` every
marker kept its beat (beat 24 at 14.4 s, beat 37.5 at 22.5 s), and `bar=11` added
at 100 landed on beat 40 (24.0 s). Undoing the marker, the tempo and the two
markers put back exactly the 122 bpm positions and then removed them.

## A custom saw stack for the chords, measured, not shipped (2026-10-23)

Candidate: MDA JX10 (polyphonic, two saws) with `OSC Tune` 0.5 (unison),
`OSC Fine` 0.56 (+12 cents), the filter wide open and no filter envelope. The same
Am9 (A3 C4 E4 G4 B4) and a held A3 were exported against zyn "Hard Saw" (`saw_render.py`).

| | JX10 stack | zyn Hard Saw |
|---|---|---|
| held A3: strongest peak | 219.6 Hz (written pitch) | 219-437 Hz |
| chord energy under 200 Hz (dB of total) | -31 | -67 to -75 |
| beating, 1-5 kHz envelope swing | 8.8 dB | 1.6-3.8 dB |
| L/R correlation | 1.00 (mono) | 0.41-0.63 |

The JX10 numbers matched to 0.1 dB on 8.12 and 9.8. Hard Saw's centroid and width
changed between runs (745 Hz on one run, 1375-1853 Hz on others), so brightness was
not compared. Calf Multi Chorus at its defaults widened the stack (L/R 0.60) but
took everything above 2 kHz down by more than 30 dB. So the stack has body and
movement but no width, and a mono chord bed for a French house drop is a worse
default without someone listening. **Hard Saw stays the default.** Still open:
widen the stack (two detuned copies panned apart, or chorus settings that keep
the top), then compare again.

## Moombahton / Diplo vibe, live (2026-10-23)

**Run** (`examples/diplo_vibe_track.py` through `live/replay_diplo.py`, fresh session `diplo9c`, stock
Ardour 9.8, Dummy backend, the Debian LV2s from "Heavy drop", `python -m stem.kits install`). 169 tool
calls. Three first-run calls failed and the script was fixed: `add_drive amount="light"` (the amounts are
warm, gritty, heavy and broken), Calf Filter Resonance 0.7 (it runs from 0.707), and `set_track_gain` on the
riser's Glide track, whose fader `add_riser` already automates. 8.12 was not run this time.

- **`get_style_guide("diplo")`** resolves to moombahton and picks the Stem Moombahton Kit, Calf Monosynth for
  the 808 and the pluck, zyn Hard Saw for the stabs, nothing missing.
- **808 slides (fingered legato, Calf "Legato Mode" 3).** Measured from the 808's own export: G1 (50 Hz) to
  G2 (97.5 Hz) on beat 2, and back down through 90 and 60 Hz to 50 Hz at beat 3, about 0.1 s each. Notes
  that do not overlap retrigger with no slide.
- **808 level.** At Volume 0.7 the 808 alone was -6.9 LUFS against -15.2 for the kit, and the whole verse sat
  -8.3 LUFS with nothing above 300 Hz. BASS_808 now uses Volume 0.35.
- **Vocal chops** import as stereo audio tracks at the first syllable's beat. In the drop the chop sits
  -18.5 LUFS on its own against -15.2 for the drums, with nearly all its energy at 300 Hz-3 kHz. The
  "hey!" (5 layers) shows in the 300 Hz-3 kHz band on beat 79, where the roll has stopped. The half beat
  of air before the drop is -38 dB in that band.
- **Final mix** (master chain on; the limiter's input gain is automated to 9 dB in the drops and 3.5 dB in
  the breakdown):

| Section | LUFS | sub <100 Hz | 300 Hz-3 kHz | 3-10 kHz | side/mid <150 Hz |
|---|---|---|---|---|---|
| Intro | -15.1 | -19.4 | -2.9 | -10.3 | -40 dB |
| Verse | -12.6 | -3.3 | -9.1 | -14.2 | -47 dB |
| Build | -15.9 | -14.9 | -6.3 | -10.9 | -47 dB |
| Drop | -10.5 | -4.1 | -6.6 | -14.8 | -48 dB |
| Breakdown | -14.8 | -4.8 | -5.9 | -13.2 | -65 dB |
| Drop 2 | -10.5 | -4.1 | -6.7 | -14.6 | -48 dB |
| Outro | -15.2 | -8.0 | -8.6 | -12.2 | -37 dB |

  The band columns are dB relative to each section's total. Before the master chain the mix peaks at
  -1.2 dBFS, so nothing clips. The 256k MP3 measures -12.2 LUFS integrated with a true peak of -1.18 dBTP,
  and audio-proof finds no silence over 0.4 s.
- **Weak spots:** above 3 kHz the drops are dark (-15 dB), because the formant voice stops at 9 kHz and the
  hats are moderate. The chop is a formant synth, not a singer. The stabs are a stock zyn preset.

## Moombahton on 8.12, top end, chop tone and a wide saw stack, live (2026-10-24)

Fresh chroots again: stock Ardour 8.12 (trixie) and 9.8 (forky), headless, Dummy backend, no
`lv2-dev`, `python -m stem.kits install`, dialogs skipped with the seeded config (a new session
needs one click on Start). Screenshots work with `ffmpeg -f x11grab` inside the chroot (no `xwd` there).

- **Moombahton on 8.12.** `examples/diplo_vibe_track.py` ran with 169 calls and 0 errors. Per-section
  LUFS matched the 9.8 table within 0.1 LU (drop -10.5, breakdown -14.8). In the 808's own export,
  G1 slides to G2 (49 to 98 Hz) in 0.12 s on beat 2. In the drums' own export, the air horn adds
  13.5 dB in 0.7-4 kHz on the drop's first beat compared with the same beat a bar later. The chop
  imports as stereo (L/R 0.63).
- **Chop tone** (offline, the same 12-note hook, `tone` soft vs buzz). 2-5 kHz against 0.3-2 kHz
  went from -9.5 to -15.6 dB. Spectral flatness at 2-8 kHz went from 0.056 to 0.174. Air at
  8-14 kHz went from -32.7 to -20.3 dB of the total. Above 3 kHz it was -15.9 before and -16.5 after.
  On a 5-layer "hey" the flatness went from 0.061 to 0.211.
- **Top end.** On 8.12 the Diplo drop measured 14.8 dB under its total from 3 to 10 kHz. These are
  master air shelves tried through `add_master_chain` (drop export, limiter drive 9; bands are dB of the total):

| shelf | 3-10 kHz | 2-5 kHz | 10-20 kHz | LUFS |
|---|---|---|---|---|
| none | -14.8 | -14.9 | -16.2 | -10.6 |
| 3 dB at 8 kHz | -14.3 | -14.9 | -14.2 | -10.7 |
| **4 dB at 6 kHz (default)** | -13.3 | -14.7 | -13.5 | -10.7 |
| 3 dB at 5 kHz | -13.4 | -14.5 | -14.2 | -10.7 |
| 6 dB at 8 kHz | -13.3 | -15.0 | -12.4 | -10.9 |

  In an on/off A/B of the default shelf in the same session, the French house drop (deep house
  replay on 8.12) went from -9.7 to -8.6 dB at 3-10 kHz and from -12.0 to -9.9 dB at 10-20 kHz.
  The Diplo drop on 9.8 went from -14.8 to -13.2 and from -15.8 to -13.1. 2-5 kHz moved 0.2 dB or
  less, and loudness moved 0.2 LU or less. A shelf cannot fix a dark source: the chop has the most
  midrange energy in the drop and the least above 3 kHz.
- **Ceiling.** With the shelf on, a -2.0 ceiling gave -1.9 dBTP in the WAV but -0.8 dBTP after 256k
  MP3. The default ceiling is now -2.5.
- **Undo bug (8.12 and 9.8).** A Processor has no `id()` in Lua; only `to_stateful():id()` exists.
  Plugin keys therefore fell back to the name. On a replayed session that already had a master
  chain, undoing a second `add_master_chain` by its id was refused ("the parameter has been
  changed since", read off the first, automated limiter). A plain undo reset the first compressor.
  Keys now come from the Stateful id; undo by id restores cleanly on both versions.
- **Wide saw stack** (`create_saw_stack`, 8.12). Two JX10 tracks, OSC Fine 0.56 and 0.63, Tuning
  0.48 and 0.52 (the copies measure -4 and +4 cents), filter open, panned ±0.85, on a bus.
  Measured on a held Am9 against zyn Hard Saw: L/R 0.35 vs 0.65; above 2 kHz -9.5 vs -12.1 dB;
  above 5 kHz -13.7 vs -18.9 dB; 1-5 kHz envelope swing 15 vs 7 dB; 2 dB lost in a mono sum
  vs 0.8. The stack is wider and brighter, but it has twice the beating. **Not the default**
  without someone listening.
- **Diplo v2 (9.8).** The same replay with the soft chop, the shelf, the -2.5 ceiling and drops
  driven to 10.2 dB: 169 calls, 0 errors.

| Section | LUFS | 3-10 kHz | 10-20 kHz |
|---|---|---|---|
| Verse | -12.8 | -12.7 | -12.4 |
| Drop | -11.0 | -13.4 | -13.4 |
| Breakdown | -14.8 | -11.6 | -9.8 |
| Drop 2 | -11.0 | -13.3 | -13.5 |

  The lows stay mono (side 35 dB under mid below 150 Hz). The 256k MP3 measures -12.5 LUFS
  integrated with a true peak of -1.38 dBTP. The drop is 0.5 LU quieter than v1: the drive buys
  little once the limiter is working (+0.7 dB of drive gave +0.15 LU).

## Limits

- Debian's builds, not the ardour.org binaries.
- Dummy backend and Xvfb: nothing was listened to, and no audio device was involved.
- The engine dialog of a new session was clicked through with xdotool (a reopened session needs no click since 2026-10-23). In runs before 2026-10-09 the one empty MIDI region on
  8.12 was drawn with the mouse; since then Stem makes it (see above).
- The other "user edits" were made through Ardour's Lua API as real reversible commands, not with the GUI.
- Automation was checked as lane contents and fader values, and since 2026-10-06 against exported audio
  (pan direction, fades on an audio track and a bus). Nothing was listened to.
- **Not tested:**
  - ramped tempos (one constant tempo change was tested, 2026-10-07)
  - whether the 8.x first-region bounce makes an audible dropout during playback: Ardour blocks processing
    for the length of a bounce, and the Dummy backend cannot show a glitch (it worked while rolling)
  - the fork-only helpers
  - fix_silent_instruments
  - repair_midi_region
  - delete_track
  - stacked audio regions (only MIDI layering is modelled)
  - layering after Ardour's own region drags in the GUI: the runs used `Playlist:add_region`,
    `Region:lower_to_bottom`, `set_opaque` and `set_muted` from Lua, plus Stem's copy and move
- The 9.8 lost note-off was checked by bounce (the same buffer playback reads), not by listening, and only
  with notes on MIDI channel 1 and layouts of up to four regions. Whether a flagged note actually rings
  depends on an unstable sort, so Stem warns rather than predicts. Events within one process cycle after
  such a boundary can also be dropped on 9.8 (the read stops there); that was not measured.
- The 9.8 crash was reproduced once, before the fix. After the fix, create_midi_track ran on 9.8 five
  times without a crash.


## Aux sends: reported and made, live (2026-10-25)

Until today Stem neither reported nor made sends: a track sending to a reverb bus looked like a track that
fed only the Master, and the only way to share an effect was `route_to_bus`, which moves the whole output.

**What Ardour's Lua gives (probed on stock 8.12 and 9.8, identical on both).**
- `Session:add_internal_sends (bus, ARDOUR.Placement.PostFader | PreFader, RouteListPtr)` is the path Ardour's
  own "Send Tracks to Bus" script (`send_to_bus.lua`) takes. PostFader puts the InternalSend right after the
  Fader, PreFader right before it (after the plugins). A new send's gain reads 0.0 (-inf), so Stem sets the
  level at once.
- A second send to the same bus, a send from a bus to itself and a send to the Master are not made, without an
  error (Route::add_aux_send / Session::add_internal_send). The bridge reads back what is there.
- `Route:nth_send (n)` lists sends only and `nth_plugin` plugins only (a send never shows up as a plugin).
  `to_internalsend ():target_route ()` names the bus; there is no `target_id ()` in Lua.
  `to_send ():gain_control ()` is the level (0..2). `send_enable_controllable` is a nil pointer outside Mixbus,
  so `active ()` is read instead. Pre/post is where the send sits against `Route:amp ()` in `nth_processor`.
- `Route:remove_processor (send, nil, true)` takes a send off (returns 0).
- No crash on either version. (A probe that called `new_audio_track` with a nil route group returned no
  track; the bridge never does that.)

**Fix (21b40c7, 8e39100).** The overview's tracks carry `sends` ([{bus_id, level_db (None = -inf), placement
pre|post, active}]) and `output`; `get_buses` and the overview's buses carry `sent_from` (who sends in, at what
level) and the bus's own `sends`. `add_send (tracks, bus_id, level_db, pre_fader?)` makes the sends, or sets the
level of the send a track already has (it keeps its place unless `pre_fader` says otherwise and then says it did
not move); refuses a track as target, the Master, a bus sending to itself, a send back into the bus that feeds
the sender, and levels above +6 dB. `remove_send` takes sends off. Each is one undo; undoing a removal puts the
send back at its level and place. Verification words a send change ("Keys: sends Reverb -6 dB post -> Reverb
-12 dB post"), and now copies track fields before comparing (the MockBridge changed its sends list in place,
so a level change verified as no change).

**Live run (`live/live_sends.py`, `live_sends_after.py`), both versions, through the registry tools:** an ACE
Reasonable Synth chord (2 beats) on Keys, an empty Reverb bus, real-level exports, RMS over the first second
against the send-less export:

| step | 8.12 | 9.8 |
|---|---|---|
| `add_send` 0 dB post (bus empty, so the send adds the dry signal again) | +6.02 dB | +6.02 dB |
| `add_send` again at -6 dB (expected 20·log10 1.5 = +3.52) | +3.53 dB | +3.53 dB |
| `undo` / `undo` | +6.02 / 0.00 dB, `restored: true` | same |
| new send pre-fader at -6 dB, Keys fader -60 dB | -5.98 dB (the send ignores the fader) | same |
| ACE Reverb on the bus | a tail after the note (-70.6 dB at 0.9 s, falling); none without the send | same |
| `remove_send`, then `undo` | tail gone, then back bit-identical | same |
| save, quit, reopen | send read back (Reverb, -6 dB, pre); export bit-identical to before | same |
| after reopen: level change and undo | -6 -> -12 -> -6, `restored: true` | same |

**Not covered.** External (port) sends and foldback sends are listed with `internal: false` or not at all;
Stem makes only aux sends. Send pan follows the track's panner (Ardour's default) and is not reported. Send
level automation is not a `write_automation` lane. The replay tracks do not use sends yet (no re-render).


## More than one meter: what Ardour's Lua allows, and what Stem does now (2026-10-25)

Probed on stock 8.12 and 9.8, identical on both (`live/` probes in the task folder):
- **Writing a change works.** `TempoMap.write_copy ()`, `set_meter (Temporal.Meter (3, 4),
  timepos_t.from_ticks (16 * 1920))`, `TempoMap.update`. Bars then follow it: `bbt_at` reads beat 16 as 5|1|0,
  beat 19 as 6|1|0 (a 3-beat bar 5). `meter_at` at the exact beat of the change still reads the OLD meter;
  half a beat later the new one.
- **Removing one does not.** `TempoMap:remove_meter` is not bound in either version (`attempt to call a nil
  value`). The only way back is writing the old meter at the same place, which leaves a redundant point
  (counts are right again: beat 19 -> 5|4|0, beat 20 -> 6|1|0). Ardour's own tempo-map undo command
  (TempoCommand) is not reachable from Lua either.
- **Listing them does not.** No `meters ()`, no `get_state ()` on the map; points can only be found by
  reading `meter_at` along the timeline.
- **BBT to beats has no inverse.** `quarters_at` takes a timepos only (a BBT argument is refused) and
  `Temporal.BBT_Time` is not constructible; `bbt_walk` works on BBT only. A bar's beat has to be found by
  walking.

**Why Stem still writes one meter.** Following a mid-song change means a bar map (bar -> beat) behind every
bar count: region sizing, loop copies, `insert_drum_pattern` bars, "a chord a bar", the swing tail rule,
`add_marker` by bar, and the Python tools that compute beats from `beats_per_bar`. That is a change across
most tools, and its undo could only overwrite (no `remove_meter`), so a `set_meter` at a bar would leave
points behind on every undo. Not built today.

**What changed (this commit).** The overview now reads meter changes that a user made in Ardour
(`meter_changes`: [{bar, beat, meter}], found by reading `meter_at` every half beat over the first 1024 beats,
with `bbt_at` for the bar; the read costs about as much as a ping) and `get_session_overview` adds a
`meter_warning` saying bar counts are off from that bar on and to place notes by beat there. Before, Stem
miscounted those bars without a word. Live on both versions, with 3/4 written at beat 16 and 6/8 at beat 25:
`[{bar 5, beat 16, 3/4}, {bar 8, beat 25, 6/8}]`, the warning, `beats_per_bar` still 4.

**The way to build it next:** a Lua `bar_map` handler (bar starts by walking `bbt_at`, cached per call) that
`beats_per_bar`, `bar_ceil_beats` and the Python bar math take instead of one number; `set_meter` with
`at_bar`, undone by writing the previous meter back and saying a redundant point stays.


## Brighter leads and chords: measured, no default changed (2026-10-25, 9.8 only)

`live/bright_render.py`: each candidate solo, 8 beats at 120, real-level export; band level relative to the
whole file (stabs: an Am9 add-B chord in five off-beat stabs; lead: an eighth-note motif around A4).

| sound | 1-2 kHz | 2-5 kHz | 5-10 kHz | 10-20 kHz |
|---|---|---|---|---|
| zyn Hard Saw (french/moombahton stabs pick) | -4.7 | -9.6 | -14.4 | -26.0 |
| zyn Fat Brass (second pick) | -8.7 | -10.6 | -15.3 | -20.7 |
| zyn Super Square | -9.4 | -13.7 | -22.0 | -34.8 |
| Calf Monosynth PLUCK_LEAD (moombahton lead pick) | -8.7 | -7.1 | -9.3 | -13.7 |
| same, Cutoff 1500, Env->Cutoff 9000, Resonance 1.4 | -8.0 | -9.3 | -12.0 | -13.1 |
| same, Cutoff 2500, Env->Cutoff 10000, Resonance 1.0 | -4.4 | -9.9 | -13.8 | -16.6 |

The picks are already the brightest installed choices: the pluck lead has most of its energy above 2 kHz and
Hard Saw is the brightest stab at 3-10 kHz. Fat Brass trades 5 dB more air for 4 dB less 1-2 kHz (it is
already listed second as "brightest, snappy"). The pluck has a small 2-5 kHz bump from its resonance (1.6 dB
over 1-2 kHz); the lower-resonance variant removes it but loses 2.7 dB at 5-10 kHz, so it is not clearly
better. No default changed. The "dark above 3 kHz" reading of the drops (about -13 dB of the total) is the
kick, 808 and bass carrying most of a bass-music mix's energy, not dull leads; the master air shelf (2026-10-24)
stays the lever. Not run on 8.12; nobody listened.


## Send-level automation, and a fresh install, live (2026-10-26)

Both versions headless in fresh `debootstrap` chroots (8.12 trixie, 9.8 forky),
stock Debian packages, no `lv2-dev`, dialog-free config from
`seed_config.sh`.

**Fresh install path.** With no `~/.stem/bridge_impl.lua`, the registered loader
logs `load: cannot open .../.stem/bridge_impl.lua` and answers nothing; before
today only `--ui` copied the file there, so `python -m stem.cli` fell back to the
mock session on a new machine. Now `stem.cli` (not `--mock`), the agent daemon
and the example scripts copy it on start (and drop `~/.stem/reload` when it
changed). Live on both versions, starting from that empty `~/.stem`:
`printf 'set the tempo to 90\nquit\n' | python -m stem.cli --ardour` installed
the file (byte-identical to the repo's), connected, and set the tempo 120 -> 90
(it set 120 before today: the local fallback did not read "to 90").
Harness note: `STEM_NO_BRIDGE_INSTALL=1` keeps the eval wrapper the live
harness puts at `~/.stem/bridge_impl.lua`.

**Send level.** A send's level is `Send:gain_control()`, a control with its own
AutomationList (`alist()`), on both versions. `write_automation(parameter="send",
bus_id=...)` writes it like the fader lane. Test: a chord hit on every beat for 8
beats at 120 on "Keys", an empty bus "Reverb" (a dry bus, so the send adds the
same signal again), a post-fader send at -40 dB, then a curve at -40 dB to beat
3.98 and 0 dB from beat 4. RMS against the export without a send, beats 0.2-3.8
and 4.2-7.8, identical on 8.12 and 9.8:

| export | first half | second half |
|---|---|---|
| curve written | +0.09 dB | +6.02 dB |
| send removed | 0.00 | 0.00 |
| undo of the remove | +0.09 | +6.02 |
| undo of the curve | +0.09 | +0.09 |

+0.09 dB is a -40 dB send (20 log10 1.01 = 0.086) and +6.02 a 0 dB one. The
curve read back as 4 points in Play; the overview marks the send
`level_automation: play`; `add_send` on that send is refused while the curve
plays (the value would be written and then ignored, the same rule as
`set_track_gain`); the remove's undo brought back the send, its level and its
4-point curve (`restored: true`).

**Tempo.** Ardour keeps send lanes in audio time on both versions, and a tempo
change rewrites their points a few samples off (beat 3.98 at 120 = 1.990104 s,
read back at 1.990278 s, 8 samples). `set_tempo`'s exact comparison read that as
"edited some other way" and left the curve where it was in seconds, so at 90 bpm
the step sat on beat 3. Lanes within 64 samples (1.3 ms) of where they were now
count as left in time and go back on their beats: after 120 -> 90 the points read
0, 3.98, 4, 8 on both versions, and the tempo's undo leaves them there.

**Send pan: not possible from Lua on stock Ardour.** Probed live on both: an aux
send's PannerShell is saved with `linked-to-route="1"` (the
`link-send-and-route-panner` option, on by default), so the send pans with the
track. `Delivery:panner_shell` is not bound (calling it on a send fails with "bad
self (Route expected)"), `PannerShell` has only `bypassed` / `set_bypassed` in
Lua (no `pannable`, `panner` or `set_linked_to_route`), the Send has no
`panner_linked_to_route`, and `Route:send_pan_azimuth_controllable(n)` returns
nil (a Mixbus control). `Session:controllable_by_id` exists and the send's own
pan control has an id in the session file, but while linked that control is not
used. So `write_automation(parameter="send_pan")` is refused with that reason and
a pointer to the track's pan lane. Note: on 8.12 `ARDOUR.AutomationType` reads
back no `PanAzimuthAutomation` entry from Lua.

**Audit of "nothing changed" and one-step undo (2026-10-26).** Every mutating
tool except the generators and the voice renders was run through the real
bridge over the Lua mock (fresh session each, then one `undo`): all reported a
change and came back with `restored: true` in one undo, except two, both fixed
and then checked live on 8.12 and 9.8:
- `make_tracks_audible` was not undoable: `bridge_impl.lua` journals the swap
  only when asked (`journal=true`) and the Python bridge never asked; its undo
  reason pointed at Ardour's own undo, which keeps no plugin changes. Live: the
  synth taken off "Keys" by hand, `make_tracks_audible` added ACE Reasonable
  Synth, one undo removed it (`restored: true`, plugins empty again). With
  nothing to fix it is now a no-op with no undo entry.
- Undo of an action that changed nothing ("set the tempo to 120" at 120, a
  fader to where it is) said `restored: false` and "probably never on the DAW's
  undo stack". Live on both: now `restored: true`, "that action changed
  nothing".


## Send curves and undo through save, quit and reopen, live (2026-10-27)

`live/live_reopen.py`, one Python process (Stem) kept up while Ardour was saved, quit
(`Editor:access_action ("Common", "Quit")`) and opened again on the same session
(no dialogs, `seed_config.sh`). "Keys" plays a 4-note chord on every beat for 8 beats
at 120; an empty bus "Reverb" (dry, so a send adds the same signal again); a post-fader
send at -40 dB with a curve -40 dB to beat 3.98 and 0 dB from beat 4. RMS against the
export without a send, beats 0.2-3.8 / 4.2-7.8, identical on 8.12 and 9.8:

| export | first half | second half |
|---|---|---|
| before saving | +0.09 dB | +6.02 dB |
| after quit + reopen | +0.09 | +6.02 (bit-identical to before) |
| new curve after reopen, 0 dB throughout | +6.02 | +6.02 |
| its undo | +0.09 | +6.02 (bit-identical to before) |
| `remove_send` | 0.00 | 0.00 (bit-identical to the send-less export) |
| its undo | +0.09 | +6.02 (bit-identical to before) |

The readback (`get_automation` send lane, the track's `sends` and `output`, the bus's
`sent_from`) was the same dict before saving and after the reopen. Ardour came back in
about 10 s and the bridge answered with no click.

**Bug found: undo after a reopen.** The bridge's undo journal is a Lua global inside
Ardour, so a restart empties it, and its ids started again at `stem-1`. Stem kept its old
ids. On the mock with a restart (`serve.lua` `restart`): a new action after the reopen got
`stem-1`, an id Stem already held; `undo stem-1` took the new action back and then walked
on into the dead `stem-1` and reported `undone: false` for an undo that had happened.
**Fix (65a4a79 and the next commit):** ids carry the Ardour run's token
(`stem-<token>-<n>`, the clock plus the journal table's address: `math.random` is
unseeded in Ardour's Lua and gave the same number on both versions on every start). A new
token drops the old run's ids from Stem's record; the bridge answers an id it never had
with `unknown`, and Stem then keeps only the ids the bridge still holds. Live on both
versions after the reopen: undo with nothing new said the action "was made before Ardour
was restarted or the session reopened" and touched nothing (readback unchanged), Stem's
record was empty, and the actions made after the reopen undid with `restored: true`.
Not tried live: the old bridge against a reopen (the collision was shown on the mock).


## Keyless "make a beat" and synth settings, live (2026-10-27)

**Keyless beat** (`live/live_beat.py`, no API key, no audio generator). Before today "make a
beat" went to audio generation and answered "No generation backend configured". Now the
local path builds it with Stem's own tools. On both versions, 0 tool errors:
- "make a beat": 124 BPM, Black Pearl Drumkit (`gm:drums`) four-on-the-floor, ACE
  Reasonable Synth bass (offbeat over Am | F | C | G), 4 bars. Export peak -7.4 dBFS,
  RMS -24.2 dB (identical on 8.12 and 9.8).
- "make a moombahton beat": tempo, groove, bass style and chords from `get_style_guide`
  (104 BPM, moombahton drums, Calf Monosynth set up as the 808, 808 glide over
  Gm | Eb | Bb | F). Peak -3.4 dBFS, RMS -19.9 dB.
- Five plain undos took each back to an empty session.

**Synth settings were invisible to verification.** `get_automation`'s `plugin_values`
(what the fingerprint compares for `set_plugin_parameter`) skipped instruments. So a synth
tweak verified as "nothing measurable changed", and so did the 13 JX10 settings of
`create_saw_stack`, and their undo could not be checked. It now includes an instrument's
first 128 parameters. Live, on a fresh start of both versions with the new bridge (run
tokens `6ae0bc7a65f0` / `6ae0bc7a8850`, from the journal table's address):
`create_saw_stack` made two MDA JX10 tracks (24 parameters each; OSC Fine 0.56, Tuning 0.48
on L) on a bus. `set_plugin_parameter` VCF Freq 0.4 verified "plugin setting changed:
0:VCF Freq", one undo put it back to 1 (`restored: true`), and one undo removed the whole
stack (`restored: true`, 3.5 s). Calf Monosynth reports 48 parameters; `get_automation` on
it returned 52 values in 0.1 s. The Lua mock now has MDA JX10 with the 24 ports, ranges
and defaults of Debian's `mda.lv2/JX10.ttl`, and `create_saw_stack` runs end to end over
it (`tests/test_saw_stack_lua.py`).


## Saving the session and snapshots, live (2026-10-28)

`save_session` (new tool) wraps `Session:save_state (name, false, false, false, false, false)`:
no name saves the current snapshot; a name writes `<name>.ardour` (and `.history`) beside it
**without switching** (Ardour's "Snapshot (& keep working on current version)").
`live/live_save.py`, the same on stock 8.12 and 9.8:

| step | result |
|---|---|
| plain save after create track, notes, tempo 124 | `save2.ardour` + `.history` written; tempo 124 in the file |
| snapshot "before drop" | `before drop.ardour` written; `Session:snap_name ()` still `save2` |
| same name again | refused ("already exists; pass overwrite=true"), nothing written |
| name `a:b` | refused by the tool; the bridge refuses `/ \ : ;` too |
| tempo 128, plain save | `save2.ardour` 128, `before drop.ardour` still 124 |
| overwrite "before drop" | now 128, `replaced: true` |
| undo, undo after those saves | 128 -> 124 -> 120, both `restored: true` |
| Stem's undo journal across saves | same 3 entries before and after |
| tempo 130, plain save, quit, open `before drop.ardour` | reopened as snapshot "before drop" at 128 (not 130), track and 12 notes there |

Facts found on the way:
- `Session:dirty ()` and `Session:undo_depth ()` are not bound in Lua on either version, so
  Stem cannot read whether the current version has unsaved changes or how deep Ardour's own
  undo stack is. A save adds no reversible command and does not touch Stem's journal.
- A snapshot does not save the current version. In a first run the last save before quitting
  was a snapshot; `Common/Quit` then did not finish within 60 s (Ardour waiting on its
  unsaved-changes question, headless). With a plain save last, Ardour quit at once.

## Deep house v4 (2026-10-29, stock 9.8)

The same replay with today's defaults: `add_master_chain`'s air shelf and -2.5 dBTP ceiling, and
one shared Reverb bus (Dragonfly Room, Dry Level 0, Decay 1.8, Low Cut 150) fed by post-fader
sends from Keys (-12 dB) and Pad (-10 dB) instead of a room on Keys and a hall on Pad. The Reverb
bus feeds the Music bus, so the build filter, the vacuum and the pump still act on the tails;
the riser keeps its own hall. 151 calls, 0 errors; `get_buses` read back Reverb fed by Keys -12
and Pad -10, post, feeding Music.

First pass with v3's limiter drive (4 dB, 7.8 in the drop): everything around the drop came out
1-1.6 LU louder (breakdown +2.3) and the drop 0.4 LU quieter, leaving the drop only 1.0 LU over
the groove (v3 2.5). The replay now drives the limiter 2.5 dB outside the drop and 8.3 in it, and
the pad send is -10. Second pass, measured on the 256k MP3 (bands are dB of the section's total,
mid channel):

| | Intro | Groove | Break | Build | Drop | Drop 2nd half | Outro |
|---|---|---|---|---|---|---|---|
| LUFS v3 | -16.8 | -14.3 | -19.6 | -15.0 | -11.8 | -11.3 | -15.8 |
| LUFS v4 | -16.7 | -14.4 | -18.8 | -15.8 | -12.0 | -11.6 | -16.0 |
| 2-5 kHz v3 / v4 | -13.8 / -14.0 | -14.0 / -14.1 | -8.6 / -10.1 | -11.8 / -12.0 | -10.7 / -10.8 | -12.2 / -12.1 | -15.3 / -15.4 |
| 3-10 kHz v3 / v4 | -9.9 / -8.3 | -10.4 / -8.8 | -5.6 / -5.5 | -12.6 / -11.4 | -9.3 / -8.3 | -10.3 / -9.1 | -11.4 / -9.7 |
| 10-20 kHz v3 / v4 | -11.6 / -8.7 | -12.8 / -9.7 | -9.2 / -7.5 | -20.5 / -17.3 | -11.6 / -10.1 | -12.3 / -10.6 | -13.1 / -10.0 |

(v3 re-measured from its MP3 with the same script, `live/ana_dh.py` in the task folder; its drop
reads -11.8 here against -11.6 in the table above.) True peak -1.5 dBTP after MP3 (v3 -1.1),
whole track -14.7 LUFS (v3 -14.5). Saved as `stem_deep_house_v4.mp3`. Nothing was listened to.

Found on the way: in a fresh chroot the Hydrogen kits were at `/srv/c9/usr/share/hydrogen/...`,
`python -m stem.kits install` said "not found", and the replay then died on `KeyError: 'drums'`.
`stem.kits install --hydrogen-dir` (or `STEM_HYDROGEN_DIRS`) reads kits from any folder, and both
replays now stop with the guide's missing parts and install hint before touching the session.


## Both proof replays on stock 8.12 with today's defaults (2026-10-30)

Fresh trixie chroot, stock Ardour 8.12, headless, Dummy backend, seeded config, `stem.kits install
--hydrogen-dir`. `examples/deep_house_track.py` (v4: air shelf, -2.5 ceiling, shared Reverb bus fed
by sends) ran with 151 calls and 0 errors, `examples/diplo_vibe_track.py` (v2) with 169 calls and 0
errors. Each mix was exported at real level, encoded to 256k MP3 the same way as the 9.8 files, and
measured with the same scripts as the 9.8 MP3s (`live/ana_dh.py`, `live/ana.py`). Nothing was
listened to.

Deep house, 8.12 / 9.8 (bands are dB of the section's total, mid channel):

| | Intro | Groove | Break | Build | Drop | Drop 2nd half | Outro |
|---|---|---|---|---|---|---|---|
| LUFS | -16.7 / -16.7 | -14.5 / -14.4 | -18.8 / -18.8 | -15.9 / -15.8 | -12.1 / -12.0 | -11.7 / -11.6 | -16.0 / -16.0 |
| 2-5 kHz | -14.0 / -14.0 | -14.0 / -14.1 | -10.1 / -10.1 | -11.9 / -12.0 | -10.7 / -10.8 | -12.3 / -12.1 | -15.3 / -15.4 |
| 3-10 kHz | -8.3 / -8.3 | -8.7 / -8.8 | -5.5 / -5.5 | -11.4 / -11.4 | -8.5 / -8.3 | -9.4 / -9.1 | -9.7 / -9.7 |
| 10-20 kHz | -8.7 / -8.7 | -9.6 / -9.7 | -7.5 / -7.5 | -17.3 / -17.3 | -10.1 / -10.1 | -10.6 / -10.6 | -10.0 / -10.0 |

Whole track -14.7 LUFS on both, true peak after MP3 -1.6 dBTP (9.8 -1.5).

Diplo vibe, 8.12 / 9.8:

| | Intro | Verse | Build | Drop | Break | Build 2 | Drop 2 | Outro |
|---|---|---|---|---|---|---|---|---|
| LUFS | -15.1 / -15.1 | -12.8 / -12.8 | -16.2 / -15.9 | -11.0 / -11.0 | -14.7 / -14.7 | -15.8 / -15.8 | -10.9 / -10.9 | -15.2 / -15.3 |
| 3-10 kHz | -9.0 / -9.1 | -12.7 / -12.6 | -9.0 / -9.2 | -13.3 / -13.4 | -11.5 / -11.5 | -9.1 / -9.1 | -13.3 / -13.3 | -10.3 / -10.3 |
| side/mid <150 Hz | -37 / -38 | -47 / -47 | -44 / -42 | -45 / -45 | -60 / -58 | -41 / -40 | -44 / -44 | -37 / -37 |

Whole track -12.5 LUFS on both, true peak after MP3 -1.5 dBTP (9.8 -1.4). Every section is within
0.3 LU of 9.8 (the largest gap is the first build, 0.3 LU; not investigated); bands within 0.3 dB.

Found on the way: the replays printed a "!!"/"ERROR" line per failed call and then only the call
count, so "0 errors" meant reading 150 lines, and run directly they exited 0 either way. A failed
robot voice also stopped the deep house replay on a `KeyError` before the mix was finished. Both
replays now end with "N tool calls, M errors" and the failed tools, exit 1 when run directly with
errors (a harness that imports them reads `ERRORS`), and a failed voice skips only the vocoder.


## Chop and stab top end: measured, opt-in only (2026-10-31, 9.8)

The two darker sources left open on 2026-10-24/25, tried through Stem's own tools on stock Ardour 9.8
(forky chroot, headless, Dummy backend, seeded config). `examples/diplo_vibe_track.py` was replayed
(135 calls in the first run; the voices failed to import because the host voice folder was not visible
inside the chroot, fixed with a `/srv/c9 -> /` link, then 0 errors), and each candidate was added with
`add_effect` + `set_plugin_parameter`, exported over the first drop (beats 80-144) as the whole mix, the
chop tracks alone and the stabs alone, then removed with one `undo` (each `restored: true`). Bands are dB
of the file's total on the mid channel (`live/exp.py`, `live/exp2.py`, measured with the same band
code as `live/ana.py`). Nobody listened.

Baseline drop: -11.0 LUFS, 3-10 kHz -13.3, 2-5 kHz -15.5, 10-20 kHz -13.5 (the 2026-10-30 table says
-11.0 and -13.4).

| candidate | chop alone 3-10 / 2-5 / 10-20 kHz | stabs alone 3-10 / 2-5 | drop 3-10 / 2-5 / 10-20 kHz | drop LUFS |
|---|---|---|---|---|
| none | -14.4 / -16.7 / -15.1 | -11.3 / -9.3 | -13.3 / -15.5 / -13.5 | -11.0 |
| chop: ACE EQ shelf +6 dB at 5 kHz | -10.0 / **-15.5** / -10.0 | | -12.9 / -15.6 / -12.9 | -10.9 |
| chop: shelf +6 dB at 8 kHz | -11.6 / -16.5 / -10.1 | | -13.1 / -15.6 / -12.9 | -10.9 |
| **chop: shelf +8 dB at 7 kHz** | -9.8 / -16.3 / -8.5 | | -12.8 / -15.5 / -12.6 | -10.9 |
| stabs: shelf +6 dB at 5 kHz | | -8.1 / -10.0 | -13.1 / **-15.2** / -13.4 | -10.9 |
| chop +6 at 5k and stabs +6 at 5k | -10.0 / -15.5 | -8.1 / -10.0 | -12.7 / -15.4 / -12.8 | -10.9 |
| chop 8k +6 and stabs 5k +6 | | | -12.9 / -15.3 / -12.9 | -10.9 |
| Calf Exciter, Amount 4, Scope 5 kHz (both) | | -5.9 / -11.0 (10-20 kHz -4.2) | -10.5 / -16.5 / **-8.7** | **-10.4** |
| Calf Exciter, Amount 1, Scope 6 kHz (both) | -13.8 / -16.9 / -7.4 | -11.7 / -10.1 | -13.3 / -15.8 / -12.2 | -10.9 |
| Calf Exciter, Amount 0.5, Scope 7 kHz (both) | -15.0 / -16.7 / -11.5 | -10.5 / -9.4 | -13.4 / -15.4 / -13.1 | -11.0 |

- **Chop.** A shelf is the right lever: the chop's top above 5 kHz is its breath, so a shelf lifts air
  without touching the voice's 2-5 kHz, as long as the corner stays at 7 kHz or higher (at 5 kHz the
  chop's own 2-5 kHz share rose 1.2 dB). +8 dB at 7 kHz gives the chop +4.6 dB at 3-10 kHz and +6.6 dB
  at 10-20 kHz with its 2-5 kHz share +0.4. In the whole drop that is only +0.5 dB at 3-10 kHz,
  2-5 kHz unmoved, +0.1 LU: the chop sits under the kick and 808, so its top barely moves the mix.
  Offline (the same 12-note hook, no Ardour), `breath` 0.06 -> 0.10 on `render_vocal_chop` gave the
  chop +3.3 dB at 3-10 kHz with 2-5 kHz +0.4, about what the shelf does, at the price of more noise.
- **Stabs.** The shelf brightens Hard Saw itself (+3.2 dB at 3-10 kHz, its 2-5 kHz share down 0.7)
  but Hard Saw carries a lot of 2-5 kHz, so in the drop the 2-5 kHz share went up 0.3 dB for 0.2 dB
  more 3-10 kHz. Not better.
- **Exciter.** Calf Exciter adds harmonics above 10 kHz, not 3-10 kHz: at Amount 4 it put the stabs'
  10-20 kHz at -4.2 dB of their total (fizz) and made the drop 0.6 LU louder; at 1 and 0.5 it only
  moved 10-20 kHz.
- **Decision.** Nothing is clearly better in the drop (the best is +0.5 dB at 3-10 kHz), so no default
  changed and no new mp3. The moombahton style guide now carries the chop shelf as an opt-in
  (`mix.chop_top`), with these numbers. The drop's darkness is the kick and 808 carrying a bass-music
  mix's energy, as concluded on 2026-10-25.
- **Seen on the way.** `render_vocal_chop` names the track after its file, and the file gets " 2" when
  a WAV of that name is already in the voice folder (left there by an earlier failed run), so the
  replay's "Chop" came in as "Chop 2". The replay uses the returned track ids, so nothing broke.
  Fixed 2026-11-01 (next section).

## Voice render names (2026-11-01, stock 9.8)

`render_vocal_chop` and `render_robot_voice` now always write `<voice dir>/<name>.wav`, replacing a
file of that name whole (written beside it, then renamed over it), instead of picking `<name> 2.wav`.
Checked live on stock Ardour 9.8 (chroot, Dummy backend, `live/probe.py`):
- A stale 0.5 s `Chop.wav` and `Robot Voice.wav` were put in the voice folder first. The chop render
  replaced `Chop.wav` (now 4.56 s, stereo) and the track came in as **Chop**; the robot voice replaced
  its file (2.35 s) and came in as **Robot Voice**. No numbered files were left in the folder.
- Why replacing is safe: Ardour's import copies the audio into the session. The Chop track's region
  reads `interchange/<session>/audiofiles/Chop%L.wav`, not the voice folder. A second render named
  "Chop" rewrote `Chop.wav`, and Ardour copied it as `Chop-2%L.wav`; the first track's source stayed
  `Chop%L.wav`.
- A name already in the session: Ardour names the new track **Chop.1**. Stem can't choose that, so
  the result now carries `name_note` saying so. One undo removed Chop.1 and left Chop as it was.
- The mock bridge now names imported tracks the same way (file name without `.wav`, then `.1`, `.2`).

## Brighter stab instrument (2026-11-01, stock 9.8): not a default

Tried a different stab patch instead of EQ: the Diplo replay was run whole (169 calls, 0 errors each
time) with the `saw_stabs` pick swapped, and the first drop (beats 80-144) exported as the whole mix and
with only the Stabs track playing (`live/stab_exp.py`, `live/stab_gain.py`). Bands are dB of each
file's total.

| Stabs patch | Stabs alone: LUFS / 2-5 kHz / 3-10 kHz / 10-20 kHz | Drop mix: LUFS / 2-5 kHz / 3-10 kHz / 10-20 kHz |
|---|---|---|
| Hard Saw (default) | -18.6 / -9.4 / -12.0 / -20.4 | -11.0 / -15.5 / -13.3 / -13.5 |
| Fat Brass | -19.1 / -10.5 / -9.9 / -12.8 | -11.0 / -15.7 / -13.3 / -13.2 |
| Synth Brazz 1 | -19.8 / -11.2 / -11.9 / -25.3 | -11.1 / -15.9 / -13.4 / -13.3 |
| Fat Brass, Stabs +3 dB | | -11.0 / -15.5 / -13.2 / -13.2 |
| Fat Brass, Stabs +6 dB | | -11.1 / -15.6 / -13.2 / -13.1 |

- Fat Brass is the brighter stab on its own (+2.1 dB at 3-10 kHz, +7.6 at 10-20 kHz, 2-5 kHz down 1.1),
  but the drop's 3-10 kHz share does not move, even with the stabs 6 dB louder (+0.1 dB). Synth Brazz 1
  is no brighter.
- Decision: no default changed, no new mp3. The stabs sit about 8 LU under the drop, so their patch
  can't change its top; the drop's top end is the lead, chops and drums. Fat Brass stays the second
  `saw_stabs` pick for anyone who wants a brassier stab.

## Drop top end through the lead and the hats (2026-11-02, stock 9.8): not a default

The last two sessions showed the stabs can't move the first drop's top end, so this one tried the
two sources left: the pluck lead and the drums' hats. The Diplo replay ran whole (169 calls, 0 errors,
both runs) and the first drop (beats 80-144) was exported as WAV after each change, with the change
taken off again by `undo` (every undo `restored: true`; the export after the undos matched the
baseline within 0.1 dB). Scripts: `live/top_exp.py`, `live/layer_exp.py` in the session's task folder.
Bands are dB of each file's total; "abs" is the band's own level, so a rise there is real energy.

| Change | Drop mix: LUFS / 2-5 kHz / 3-10 kHz / 10-20 kHz / abs 3-10 kHz |
|---|---|
| none (baseline) | -10.9 / -15.5 / -13.4 / -13.5 / 95.2 |
| Lead: Cutoff 700 -> 1400, Env->Cutoff 6500 -> 9000, EG1 Decay 210 -> 320 | -10.8 / -16.8 / -14.1 / -11.9 / 94.5 |
| Hats: closed hat (42) velocity +30 in the drop (`edit_midi_notes`) | -11.0 / -15.4 / -13.3 / -13.2 / 95.2 |
| Lead change + hats change | -10.9 / -16.9 / -14.0 / -11.8 / 94.5 |
| Hat layer: second kit track, hat lane only, -11 dB (hats about +3.5 dB) | -11.1 / -15.4 / -13.2 / -13.2 / 95.2 |
| Hat layer at -5 dB (hats about +6 dB) | -11.2 / -15.5 / -13.3 / -13.1 / 95.0 |
| Hat layer at +1 dB (hats about +9.5 dB) | -11.4 / -15.3 / -13.1 / -12.8 / 95.0 |

On their own (same exports with only that track playing):
- Lead alone, baseline vs the brighter setting: -14.0 vs -12.5 LUFS, 3-10 kHz -7.3 vs -10.5, 10-20 kHz
  -9.4 vs -6.5. Opening the filter further mostly adds body below 2 kHz and air above 10 kHz; the 3-10 kHz
  share of the lead falls, so the drop gets darker in that band, not brighter.
- Drums alone, hats +30 velocity: 3-10 kHz -11.8 -> -11.7. The closed hat (CHH_1) is an airy sample
  (alone: 2-5 kHz -12.6, 3-10 kHz -4.7, 10-20 kHz -1.9 of its total) and is quiet next to the snare and
  clap, so velocity barely moves the kit.
- The hat-only layer sits 6.7 dB under the mix at 3-10 kHz, yet adding it at up to +1 dB never raised the
  mix's own 3-10 kHz level (95.2 -> 95.0) while the drop got 0.5 LU quieter. My reading, not measured
  directly: the drop is held by the master limiter (-2.5 ceiling), so what is added on top is paid for
  by turning everything down. Brighter swaps measured offline (FX_Chh_01, Hard_CHH_01/02, PowR_HH_1) all
  carry 4-10 dB more 2-5 kHz than CHH_1, so a hat swap would raise the harsh band.

- Decision: no default changed, no new mp3. None of these moved the drop's 3-10 kHz share by the 1 dB
  asked for (best +0.3 dB, hat layer at +1 dB, at the cost of 0.5 LU of loudness).
- Baseline check: verse -12.8 LUFS, so the drop sits 1.9 LU above it in these WAV exports (2.2 in the
  Oct 30 mp3 table).
- What's left for the top end: the low end. The kick and 808 drive the limiter; trimming them
  (or the limiter's drive) in the drop would let the existing top come up without adding harsh 2-5 kHz.
  Not tried.


## Drop vs verse contrast: Diplo v3 (2026-11-03, stock 9.8)

The Nov 2 baseline had the drop only 1.8-1.9 LU over the verse: the limiter was driven 5 dB in the
intro, verse and builds and 10.2 dB in the drops, and once the limiter works more drive buys little.
So the contrast now comes from the verse. Each candidate below rewrote the master limiter's Input Gain
lane and the Music bus gain lane (`write_automation`, `clear="all"`) after one full replay (169 calls,
0 errors), then exported the verse (beats 32-64) and the first drop (80-144) as WAV. Bands are dB of
each file's total.

| Verse limiter drive / verse Music bus | Verse LUFS | Drop LUFS | Drop - verse | Drop TP | Drop 2-5 / 3-10 / 10-20 kHz |
|---|---|---|---|---|---|
| 5 / 0 dB (v2) | -12.7 | -10.9 | 1.8 | -2.4 | -15.6 / -13.4 / -13.4 |
| 3 / 0 dB | -13.9 | -10.9 | 3.0 | -2.4 | -15.5 / -13.4 / -13.4 |
| 1 / 0 dB | -15.1 | -10.9 | 4.2 | -2.4 | -15.5 / -13.4 / -13.4 |
| 3 / -2 dB | -14.1 | -11.0 | 3.1 | -2.4 | -15.5 / -13.4 / -13.4 |
| 5 / -3 dB | -13.3 | -10.9 | 2.4 | -2.4 | -15.4 / -13.3 / -13.4 |
| 2 / -2 dB | -14.7 | -10.9 | 3.8 | -2.4 | -15.5 / -13.3 / -13.4 |
| 2 / -2 dB, drop drive 9.5 | -14.7 | -11.1 | 3.6 | -2.4 | -15.5 / -13.3 / -13.3 |

- Limiter drive is the strong lever (about 0.6 LU per dB in the verse); the Music bus alone is weak
  (-3 dB moved the verse 0.6 LU) because the verse is mostly drums and 808. Easing the drop's drive
  only made the drop quieter, with no top-end gain. None of them touched the drop.
- Chosen: 2 dB of drive in the intro and verse, ramped linearly to 5 through the build (no step at
  its first beat), the verse's Music bus 2 dB down, drops at 10.2 as before. Baked into
  `examples/diplo_vibe_track.py` (`PRE_DROP_DRIVE`, `DROP_DRIVE`, `VERSE_MUSIC_DB`) with mock tests
  (`tests/test_diplo_contrast.py`); the moombahton guide carries it as `mix["contrast"]`.

Full replay with those settings, whole track exported, 256k MP3 (`stem_diplo_vibe_v3.mp3`, 2:38),
measured with the same script on v2 and v3's MP3s:

| | Intro | Verse | Build | Drop | Break | Build 2 | Drop 2 | Outro |
|---|---|---|---|---|---|---|---|---|
| LUFS v2 / v3 | -15.1 / -16.8 | -12.8 / -14.8 | -15.9 / -16.5 | -11.0 / -11.0 | -14.7 / -14.7 | -15.8 / -15.8 | -10.9 / -10.9 | -15.3 / -15.3 |
| 2-5 kHz | -16.3 / -16.3 | -15.6 / -16.4 | -10.1 / -10.0 | -15.5 / -15.3 | -15.4 / -15.3 | -10.0 / -9.9 | -15.4 / -15.2 | -12.2 / -12.2 |
| 3-10 kHz | -9.1 / -8.7 | -12.6 / -12.5 | -9.2 / -9.1 | -13.4 / -13.3 | -11.5 / -11.5 | -9.1 / -9.1 | -13.3 / -13.3 | -10.3 / -10.3 |
| True peak | -1.6 / -1.9 | -1.7 / -1.6 | -2.4 / -2.5 | -1.4 / -1.4 | -1.8 / -1.4 | -2.5 / -2.5 | -1.4 / -1.7 | -2.2 / -2.2 |

- Drop 3.8 LU over the verse (v2 1.8), drop 2 3.9 LU. Drop loudness unchanged; the drops' 2-5 kHz
  share moved +0.2 dB, about the run-to-run spread (the WAV exports above moved it 0.1 dB or less).
- Whole track -12.7 LUFS (v2 -12.5), true peak -1.4 dBTP. The drops still hit at 0:46 and 1:51:
  RMS -13 dB before, -29 dB in the half beat of silence, -9.8 dB on the one.
- Nothing was listened to by ear.

## Afro house, built live and screen-recorded (2026-11-03, stock 9.8)

`examples/afro_house_track.py` is a Keinemusic-style afro / deep house track
(121 bpm, F minor, 104 bars, 3:29). It is 91 tool calls with 0 errors on a fresh
stock 9.8 session, the whole replay taking 157 s. It's inspired by that sound,
not copied: Stem's own patterns, Hydrogen's GPL hand drums, and Stem's formant
voice for the chant.

**New parts:**
- `afro_house`, `afro_house_minimal`, `afro_house_tribal` and `afro_house_break`
  grooves (swing 57-58 on the 16ths, never the kick). The congas call on odd
  bars, the bongos answer on even bars, toms turn bar 4 and run down in bar 8,
  and the dunun bells sit on the GM agogo notes (67/68).
- `afro_roll` bass: a sub that never starts on a beat.
- **Stem Afro House Kit** (`stem.kits`): the electronic deep house kick, clap and
  hats over Hydrogen's `circAfrique v4` kit. Its real djembes (tone, slap,
  bass) are on the conga and bongo notes, the three dunun heads are the toms,
  and their bells are on 56/67/68. Hydrogen has no afro house kit, but this
  one has the hand drums the genre is made of.
- Mallet role: MDA DX10 "Log Drum". In the solo export's spectrum the written
  notes are the strongest pitches, with a body an octave under them, so no
  sounding offset is needed.
- Afro house playbook (`get_style_guide("afro house")`, also "keinemusic",
  "organic house"): roles, groove names, the breakdown rule (chant + pad +
  shaker), shared reverb and delay sends, and builds without a drop.
- `transport_play from_beat`: until now playback always restarted at 0, so an
  agent could not play the section it had just made. It now locates and then
  rolls from there.

**Balance:** each part was exported solo over bars 81-88 of a first run. The
first mix had the pad 3 LU over the kick and the log drum 14 LU under it. The
gains in the replay come from those numbers. A second thing the first run
caught: `set_track_gain` on the Pad and the Riser was refused (their faders
follow automation), so the Pad's level now lives in its gain curve.

**Measured from the mp3** (`ebur128`; band levels are dB of each section's
total):

| Section | Beats | LUFS | true peak | sub <120 Hz | side/mid <150 Hz |
|---|---|---|---|---|---|
| Intro | 0-64 | -15.4 | -2.4 | -1.4 | -34.8 |
| Groove | 64-128 | -13.6 | -2.3 | -2.5 | -31.6 |
| Groove 2 (chant) | 128-192 | -13.1 | -2.1 | -3.1 | -30.4 |
| Breakdown | 192-256 | -16.8 | -3.3 | -25.8 | -17.7 |
| Build | 256-288 | -17.4 | -2.3 | -20.6 | -17.8 |
| Peak | 288-384 | -12.9 | -2.1 | -3.3 | -32.8 |
| Outro | 384-416 | -17.3 | -2.5 | -0.5 | -44.5 |

- The whole track is -14.3 LUFS, with a true peak of -2.1 dBTP.
- The breakdown sits 3.7 LU under the second groove, and the peak is the
  loudest section.
- Where the sub plays, the lows are mono. In the breakdown and the build there
  is no sub, so the side/mid ratio there measures the pad and the reverb.

**Screen recording:** Ardour's GUI ran on Xvfb at 1920x1080 and was recorded by
ffmpeg x11grab at 6 fps inside the chroot, while the replay drove it.
- **Camera work, outside Stem:**
  - `Editor/fit_all_tracks` and `zoom-to-session` after each call that adds
    regions;
  - `Common/show-mixer` from the first `add_send` to the send automation, and
    again for the master chain.
- **Gotchas:**
  - `xwd` isn't installed in the chroot, so use x11grab for stills too.
  - Without a window manager, `xdotool windowsize` is how to fill the screen.
  - Instrument plugin windows still open when a track is created, even with
    `open_gui_after_adding_plugin` off; `xdotool windowunmap` hides them.
  - Stopping ffmpeg with SIGINT through sudo left the mkv unfinalized, with its
    last ~15 s lost. Record the playback clip separately with `-t`.
- **In the repo (2026-11-09):** `scripts/record_build.py record` / `cut` does all
  of the above (seeding, launch, camera work, pop-up hiding, both recordings, the
  captioned cut); NOTES.md "Build video: one script".


## Hum to track, live on Oli's memo (2026-11-04, stock Ardour 9.8)

Input: Oli's iPhone voice memo, 8.2 s, AAC 24 kHz, "cha cha cha cha pon pon pon"
sung (the pons whispered). `import_hum` / `analyze(mode="vocal")`:

- 30 syllables kept (2 breaths dropped as more than 20 dB under the loudest),
  13 "cha" (fricative attack: 59-93 % of the first 40 ms above 3 kHz) and 17
  "pon" (plosive/nasal: under 21 %). Tempo 94.75 bpm by a 16th-grid fit
  (librosa's beat tracker said 123; the pon spacing, ~0.30 s, is an 8th at 95).
- No pon held a steady pitch (pYIN voiced share under 0.4 on all but one), so
  the log-drum motif comes from each pon's brightness rank on F minor
  pentatonic: F3 Ab3 Eb3 Bb3 Bb3 Bb3 Eb3 C3 C3 Eb3 F3 Bb3 Ab3 F3 Bb3 Ab3 C3.

`track_from_idea(groove_path=memo)`: 88 Stem calls, 0 errors, 103 s live. The
chas play the Afro House Kit's shaker (82) and the pons its djembe bass (64) on
a "Beatbox" track (467 notes, his 4-bar phrase looped from beat 16); the pons
are the log-drum hook (229 notes); the chant sings his 30 syllables back in his
rhythm (300 sung notes over three takes); `import_audio_clip` lays the memo
itself, stretched 94.75 -> 121 bpm (x1.277, pitch kept), high-passed at
120 Hz, matched to -17 LUFS and held under -1 dBFS peak (it measured -19.7
LUFS), at beat 0 (intro) and quieter at beat 176 (breakdown) with reverb and
delay sends.

Measured from the 256k mp3 (2:34): whole -14.0 LUFS, true peak -1.6 dBTP;
intro -15.0, groove -13.7, hook -13.3, breakdown -14.9, build -16.7, peak
-13.0, outro -21.5; low end side 29.8 dB under mid below 150 Hz.
Sections: intro 0:00, groove 0:16, hook 0:48, breakdown 1:19, build 1:35,
peak 1:43, outro 2:15.

Accuracy on synthetic memos with ground truth (tests/test_hum.py; 50 ms onset
tolerance): sung percussion onset F1 1.0 and class accuracy 0.94-1.0 over 3
seeds, tempo within 1 bpm of 95; steady sung pons keep their pitch on
75-100 % of hits (never a wrong pitch, at worst none); hummed melody onset F1
1.0, pitch accuracy 1.0; beatbox (b / pf / ts) onset F1 0.97, part accuracy 1.0.
Nobody has listened by ear; every number is from the audio.

Gotcha: the new-session dialog's Start button sat at (1166, 714) on the
1920x1080 Xvfb this run, not the scripted (1188, 736); a screenshot before the
first tool call catches it (the bridge never answers while the dialog is up,
and get_style_guide then times out into "missing installed instruments").


## The hit, measured (2026-11-04, stock Ardour 9.8, Oli's memo)

`track_from_idea(groove_path=oli_beatbox_nov4.m4a, structure="hit")`: 139 tool calls in
146 s, 3 refused on the first run (a fixed `set_track_gain` on Bass, Beatbox and Riser, whose
faders follow gain automation: the half-beat gap and the riser's swell). Fixed in `build_hit`:
a gain-automated track carries its level in its lane. `auto_mix` on the first drop
(beats 80-144) took 187 s: score 27.2 -> 13.3 -> 1.8 (round 3 measured worse, taken back).
It ran with the afro_house balance before the "hit" balance existed; `listen(style="hit")`
on the result: score 1.44, one note left (stabs over the lead 1.1-1.4 kHz, +2.4 dB).

| Drop, round | Vocal vs kick | Lead vs kick | Stabs | Pad | Bass | Vocal masks lead |
|---|---|---|---|---|---|---|
| before | +4.8 LU | +0.1 | -1.3 | -1.3 | +1.3 | +4.4 dB |
| after | -2.7 | -2.7 | -6.9 | -8.6 | -1.5 | -0.3 |

Per section (LUFS, from the 256k mp3): intro -15.6, verse -16.1, build -14.4, drop -10.3,
breakdown -12.3, build 2 -14.2, drop 2 -10.2, outro -15.1; whole -12.1, true peak -1.7 dBTP.
Limiter drive 2 dB before the drops, 12 in them (13 measured +0.06 LU only: at a -2.5 ceiling
the drop is fully limited, so louder needs a higher ceiling, which the mp3 overshoot rules out).


## Surge XT, the Punch House Kit and reference ears (2026-11-04, Ardour 9.8)

Surge XT 1.3.4 from the official release .deb (GPL-3) in the 9.8 chroot: its LV2 (JUCE)
loads headless under Xvfb. Ardour lists it as category "Plugin" with is_instrument() false,
so the bridge names its URI in KNOWN_INSTRUMENT_URIS. The LV2 exposes one preset
(Program 0), so `python -m stem.surge install` writes LV2 presets with the factory patch as
the state (`<uri>:StateString`, JUCE base64 of the .fxp's patch chunk). Role audition
(same 8-note phrase / chord per role, solo export; centroid, band shares, RMS):

| role | pick | why (measured) |
|---|---|---|
| pluck lead | Nice Pluck 3 | centroid 2.2 kHz, 2-6 kHz -4 dB of total: the most presence |
| stabs | Smooth Stabs | short; little under 150 Hz (-25 dB) |
| pad | MKS-70 Warm Pad | widest (side -9.6 dB), warm |
| bass | Rubber Bass | body + mid bite (-20 dB at 0.5-2 kHz); ~14 dB hotter than the rest |
| keys | DX EP | most of it at 0.5-2 kHz |

Surge patches peak hot (up to +9.5 dBFS on a phrase); the faders start low
(ideas.HIT_GAINS_SURGE) and auto_mix finishes them. Memory: ~28 Surge instances plus
Ardour left ~1.4 GB free on the 3.9 GB box; the hit uses 6.

Drums (stem/drumsynth.py, measured on the one-shots): the punch kick has a click_db
(share of the first 15 ms above 2 kHz) of -23 dB vs -51 for EE_Kick_Hard_1, attack
1.0 vs 2.3 ms, 4.5 dB more RMS at the same peak; the clap is 3 bursts 10-11 ms apart
plus a 110 ms tail and a 300 ms room.

Reference target: the loudest 30 s of 10 CC-licensed house releases (Monofonicos netlabel
on the Internet Archive, 2014-2021): -9.9 LUFS (-12.6..-7.3), crest 10.9 dB, low side
-24.8 dB. Distance = RMS dB gap of the 1/3-octave curve (relative to total) over
40 Hz-16 kHz. Oli's hit v1 → v2 (mp3s, loudest 30 s): 7.31 → 5.25 dB; drop 1: 6.42 → 3.97.
v2 is still +5..9 dB bright at 1-4 kHz and 8-16 kHz: the master EQ is capped at -9 dB per
region, and auto_mix's hit balance keeps pushing the lead up (a third pass with
source EQs measured 5.48, i.e. no better). The reference mp3s roll off above ~16 kHz,
which inflates the top-band gap. The limiter (ceiling -1.8, drop drive 11.9 dB) reaches
-9.8/-9.5 LUFS in the drops with -1.5 dBTP after the 256k mp3; louder than ~-10.3 at a
-2.5 ceiling was not reachable (0.2 LU per 1.7 dB drive: the limiter was saturated).

## Dark drop, live (2026-11-07, stock Ardour 9.8, Oli's memo)

`scripts/memo_to_track.py --structure hit --mood dark --auto-mix --reference house_drop` end to end,
six runs on a fresh session each.

Surge audition (one 4-bar A/D bass line or Am9/Dm9 chord per patch, solo export, 123 bpm; share of
the patch's own total): Evilous below 120 Hz -0.4 dB, 1-6 kHz -15.5, centroid moving 376 Hz
(picked); Dist Bass 1 120-500 Hz -5.4, 1-6 kHz -16.6 (the drop-2 grit layer); Wide Bassline
-24.3 dB RMS and 1-6 kHz -8.9 (too quiet, brighter); Rumble / Behemoth almost pure sub at +7-8 dBFS
peaks. Soft Suitcase centroid 324 Hz (stabs), Moody Statement 359 Hz (pad).

| live failure | cause | fix |
|---|---|---|
| "needs Surge XT with Stem's presets" with 39 installed | `list_instruments` shows an instrument's first 30 presets without a query; "Stem sub: Sub 1" was cut off | `surge.installed_presets(S, role)` asks with a query per role; the hit's `surge_instruments` uses it too |
| add_filter_sweep refused (52 sweeps, max 32) | one sweep per bar of bass | the bass filter opens/closes over two bars each |
| drop +11 dB over the reference at 40 Hz, crest 8.3 | Sub 1 and Evilous sound an octave under the note (solo Sub peaked at 36.7 Hz for D2, Evilous at 27 Hz) | `DARK_BASS_OCTAVE = 1` |
| drums made the most 1-3 kHz in the drop | the kick's 1.1 kHz knock, the clap at 2.3 kHz | Deep Dark Kit knock 0.12, clap at 0.9 kHz, Drums bell 2.3 kHz -4 dB |
| calibrate printed a drive nobody measured | it moved after its 2nd render and stopped | up to 3 renders, the last move measured |
| engine dialog left open on `-N` | the launch clicks missed it | go_new.py clicks Start (1166, 715) |

Runs (drop 1 / drop 2, mp3): run 4 -9.8 / -9.3 LUFS, crest 9.2 / 9.1, TP -0.95 (ceiling -1.3: too
hot); run 5 (shipped, ceiling -1.6, sub notes 0.8 beats, bass "warm") -10.0 / -9.7, crest 9.1 /
9.2, TP -1.39; run 6 (bass notes 0.3 beats, bass 2.5 LU under the kick) -9.9 / -9.7, crest 9.0 /
9.2, drop 1's 1-6 kHz -16.2 (brighter than run 5's -16.9): not kept. The v4 lead-cut riddle: the
EQ readback is not stale (a set then an immediate read gives the new value, live); `_eq_cut` now
records why it did not merge (`merge`, `merge_error`) instead of swallowing it.


## Dark drop punch (2026-11-08, stock Ardour 9.8, Oli's memo)

The dark drops measured crest 9.1 / 9.2 dB (target 9.5). Why, measured: with the limiter holding
the peaks at its ceiling (the drop-1 WAV's sample peak was the -1.6 ceiling in every render below),
crest is the ceiling minus the drop's RMS, and at a fixed LUFS the RMS is set by the spectrum
(LUFS K-weights the lows down). 69% of drop 1's power was at 50-90 Hz; the kick (tuned A1), the
sub and the reese's fundamental all sat on 55 Hz, and the 50 Hz third-octave was +4.8 dB over the
house reference. So a clipper can only move crest a little; a cleaner low end moves it more.

Experiments on the 2026-11-07 session (drop 1 only, 64 beats, rendered by Ardour, encoded to a 256k
mp3, drive moved until the drop measured about -10 LUFS):

| change (cumulative unless noted) | drop 1 LUFS | crest dB | true peak |
|---|---|---|---|
| as shipped | -9.90 | 9.00 | -1.47 |
| Calf PsyClipper before comp + limiter, 3 dB under the mix's peak (alone) | -9.97 | 9.19 | -1.44 |
| same, 6 dB under (alone) | -9.26 | 8.42 | -1.54 |
| reese + grit: low shelf -10 dB at 100 Hz | -10.03 | 9.32 | -1.40 |
| + sub bell -2.5 dB at 60 Hz | -10.02 | 9.44 | -1.32 |
| + clipper 3 dB under | -9.90 | 9.21 | -1.41 |
| sub -4 dB instead (no clipper) | -10.08 | 9.51 | -1.38 |
| same, ceiling -1.45 | -9.96 | 9.47 | -1.25 |

At the same drive drop 2 (with the grit layer) measured 0.44 LU louder than drop 1 (-9.64 vs
-10.08), at ~0.5 LU per dB of drive in this range, so `DARK_DRIVE["drop2_offset"] = -0.8`.
Kept: `dark.DARK_PUNCH_EQ` / `dark.apply_punch` (run by memo_to_track after auto_mix, `--no-punch`
to skip) and the drop-2 offset; `add_master_chain(clip_db=...)` is an option, off in the dark
build (`DARK_CLIP_DB = None`). The PsyClipper's Ardour name is "Calf Psychoachoustic Clipper"
(Calf's typo). Not verified by ear.

The rebuild (one recorded run, fresh session, `memo_to_track ... --mood dark --auto-mix --reference
house_drop --drop-lufs -10.3 --ceiling -1.6`, punch on): track_from_idea 120 s, the whole command
~520 s; calibration 7.5 -> 6.73 dB drive (drop 1 -9.76 -> -10.14). Measured on the 256k mp3 (drop 1 /
drop 2; v1 = 2026-11-07 run 5): -10.12 / -9.85 LUFS (v1 -10.0 / -9.7), crest 9.62 / 9.65 dB (9.1 /
9.2), true peak -1.31 dBTP (-1.39); sections intro -17.5, verse -14.9, build -12.5, breakdown -18.7,
build 2 -12.8, outro -12.6, whole -11.6. The cost: 20-120 Hz share -1.6 / -2.5 dB (v1 -1.1 / -1.8),
1-6 kHz -15.3 / -14.9 (v1 -16.9 / -15.9), distance to house_drop 3.63 / 4.25 dB (v1 3.08 / 3.5); the
"sub" region is -2.5 dB under the reference (v1 -0.9). Punchier, lighter. A -2.5 dB sub cut (9.44 at
-10.0 on the old session) is the middle ground to try. The build video was recorded from this run
(x11grab 6 fps to MPEG-TS; its keyframes are 41 s apart, so it is re-encoded with -g 6 before any
cut; plugin pop-ups were unmapped by a watcher thread; sync from the editor/mixer switches).


## Warm palette, live (2026-11-09, stock Ardour 9.8, Oli's memo)

**What was the steel drum.** The dark song's solo renders (auto_mix's ears, drop 1, 31 s each),
one onset detector (a 6 dB rise in 21 ms frames) and a harmonic profile 30 ms after each onset:

| part | note starts / 31 s | median attack | median fall to -20 dB | what it is |
|---|---|---|---|---|
| Vocal Chops | 20 | 48 ms | 493 ms | memo syllables struck through a tuned comb at A4-D5; H3/H4 often over H1 (C5: H1 -15, H3 0 dB) |
| Chords (Soft Suitcase, gate 0.6) | 61 | 75 ms | 347 ms | struck Rhodes: falls 10.8 dB while held (audition) |
| Bass (Evilous) | 62 | 115 ms | 149 ms | 0.42-beat staccato notes |
| Drums | 63 | 16 ms | 981 ms | kick tuned to A1 + clap room |

The chops are the steel pan (pitched, struck, ringing octave/twelfth partials in the pan's
register); the stabs and the staccato bass make the rest of the drop plucked too.

**Audition** (`surge.ROLE_PATCHES` warm_*: a held note 3.5 beats, then a held chord / legato
line, 123 bpm, solo export through `set_instrument_preset` on one track per role; sustain =
level 3 beats into the held note vs its peak; inharm = amplitude-weighted distance of the partials
from the lowest one's harmonic series (a sub-octave layer inflates it); release = s to -30 dB
after the phrase; verdict = `deep.is_warm`):

| role | patch | centroid Hz | sustain dB | inharm | attack ms | release s | 1-6 kHz dB | verdict |
|---|---|---|---|---|---|---|---|---|
| warm_bass | Basses/Mellow | 76 | -21.3 | 0.038 | 20 | 0.05 | -68.7 | decays -21.3 dB while held (struck/plucked) |
| warm_bass | Basses/Smoothie | 78 | -1.2 | 0.0 | 20 | 0.03 | -89.1 | ok |
| warm_bass | Basses/Deep End | 53 | -0.8 | 0.024 | 10 | 0.04 | -76.4 | ok |
| warm_bass | Basses/Slow | 150 | -3.6 | 0.147 | 10 | 0.03 | -28.1 | inharmonic partials (0.147) |
| warm_bass | Basses/Sub 2 | 82 | -0.8 | 0.0 | 20 | 0.03 | -61.0 | ok |
| warm_bass | Basses/Sub 3 | 86 | -0.1 | 0.001 | 10 | 0.04 | -40.6 | ok |
| warm_bass | Basses/Plain | 82 | -0.4 | 0.036 | 220 | 0.03 | -53.3 | ok |
| warm_bass | Basses/Stable | 175 | -3.8 | 0.125 | 0 | 0.02 | -17.6 | inharmonic partials (0.125) |
| warm_bass | Basses/Fingered | 145 | -28.9 | 0.016 | 20 | 0.06 | -26.2 | decays -28.9 dB while held (struck/plucked) |
| warm_bass | Basses/Bass 2 | 81 | -0.1 | 0.0 | 370 | 0.03 | -51.4 | ok |
| warm_pad | Pads/MKS-70 Warm Pad | 199 | -1.7 | 0.015 | 610 | 1.29 | -26.6 | ok |
| warm_pad | Pads/Pad 1 | 858 | -1.6 | 0.013 | 1370 | 1.0 | -4.8 | ok |
| warm_pad | Pads/Pad 3 | 948 | -2.3 | 0.012 | 1350 | 1.13 | -3.6 | ok |
| warm_pad | Pads/Pad 5 | 458 | -4.0 | 0.113 | 90 | 1.98 | -12.8 | inharmonic partials (0.113) |
| warm_pad | Pads/Still | 507 | -1.2 | 0.008 | 320 | 0.83 | -14.1 | ok |
| warm_pad | Pads/Sunday | 775 | -2.9 | 0.028 | 1540 | 1.28 | -6.6 | ok |
| warm_pad | Pads/Safety | 356 | -1.5 | 0.036 | 760 | 1.45 | -16.4 | ok |
| warm_pad | Pads/Verb Pad | 470 | -4.1 | 0.003 | 1510 | None | -19.5 | ok |
| warm_pad | Pads/Moody Statement | 316 | -1.6 | 0.127 | 1480 | 1.87 | -21.8 | inharmonic partials (0.127) |
| warm_pad | Pads/Pad 2 MW | 383 | -1.7 | 0.067 | 1470 | 1.09 | -19.2 | inharmonic partials (0.067) |
| warm_pad | Pads/Ooh | 319 | -1.2 | 0.001 | 630 | 0.99 | -22.9 | ok |
| warm_pad | Keys/Organ 1 | 271 | -1.2 | 0.008 | 140 | 0.02 | -30.2 | ok |
| warm_pad | Keys/Organ 2 | 299 | -5.2 | 0.001 | 30 | 0.44 | -30.2 | ok |
| warm_pad | Keys/EP 1 | 290 | -23.6 | 0.0 | 10 | 0.48 | -31.4 | decays -23.6 dB while held (struck/plucked) |
| warm_hook | Leads/Butter | 282 | 0.0 | 0.001 | 10 | 0.02 | -33.7 | ok |
| warm_hook | Leads/Sine Lead | 277 | -0.1 | 0.0 | 190 | 0.44 | -59.7 | ok |
| warm_hook | Leads/Fluff | 1528 | -3.7 | 0.269 | 190 | 0.03 | -0.3 | inharmonic partials (0.269) |
| warm_hook | Leads/Smoothness World Cup | 279 | -1.2 | 0.0 | 30 | 0.52 | -48.5 | ok |
| warm_hook | Leads/Smoothy Hollow | 1229 | -2.0 | 0.252 | 180 | 0.18 | -2.5 | inharmonic partials (0.252) |
| warm_hook | Leads/In The Distance | 2237 | -1.6 | 0.06 | 10 | 1.46 | -0.1 | inharmonic partials (0.06) |
| warm_hook | Pads/Synth Choir MW O-Ah | 640 | -3.0 | 0.086 | 470 | 0.3 | -8.3 | inharmonic partials (0.086) |
| warm_hook | Leads/Light | 585 | -1.7 | 0.018 | 0 | 0.09 | -7.5 | ok |

Picked: Sub 3, MKS-70 Warm Pad (its ~110 Hz sub layer shelved -12 dB under 160 Hz), Sine Lead.
`is_warm` passes some that were not picked on other grounds (Pad 1 / Pad 3 / Sunday bright at
0.8-0.9 kHz with almost nothing under 120 Hz; Organ 1 has no release). The old parts on the same
test: Soft Suitcase sustain -10.8 dB, attack 0 ms, release 0.12 s; Evilous inharm 0.084.

**Runs.** Run 1 stopped on a live error: Dragonfly Room's Low Cut runs 0-200 Hz, the build asked
250 (fixed, tested). Run 2 (fresh session): track_from_idea 67 calls, auto_mix 17.55 -> 0.5 (targets
met; tonal 2.82 -> 2.77 dB: 60 Hz shelf -2.9, 500 Hz -1.1, 10 kHz shelf -2.4), calibration drive
7.0 -> 7.72 (drop 1 -10.70 -> -10.26). The same onset detector on run 2's auto_mix solos: Bass 1,
Chords 0, Hook 0 note starts in the drop window (Shaker 255, Drums 63). The mp3's numbers are in
NOTES.md "The warm palette". Not verified by ear.


## Warm palette v2, live (2026-11-10, stock Ardour 9.8, Oli's memo)

Hook audition (one Surge track, a held E4 then E4 D4 C4, 123 bpm, solo export; harmonics = H2..H8
summed against the sounding fundamental, held part of the note):

| patch | sounding f0 | H2 | harmonics | centroid | attack | release | verdict |
|---|---|---|---|---|---|---|---|
| Leads/Sine Lead | 329.6 | -28.3 | -28.2 | 277 | 190 ms | 0.44 s | whistle |
| Leads/Smoothness World Cup | 329.6 | -24.8 | -24.8 | 278 | 120 ms | 0.49 s | whistle |
| Sine Lead + Calf Saturator warm | 329.6 | -34.6 | -29.5 | | | | whistle |
| World Cup + Calf Saturator warm | 329.6 | -19.1 | -18.7 | | | | borderline |
| Leads/Butter | 329.6 | -22.9 | -21.8 | 282 | 10 ms | 0.02 s | no release |
| Leads/Owl | 164.8 (octave under) | -9.2 | -7 | 226 | 50 ms | 0.5 s | picked, written +1 octave |
| Leads/Fundament | 164.8 (octave under) | -8.7 | -5 | 223 | 0 ms | 0.03 s | no release |

(Moogy Saw, Koala 1, Classic Lead 1, Play Nice, Mundane: centroid 430-814 Hz or inharmonic or no
release.) Kits: `python -m stem.kits install` adds the Stem Deep Round Kit (restart Ardour).

Runs (fresh session each, the warm command, `calibrate_quiet` on):

| run | kick | pre-drive drop LUFS | drop drive | intro / verse / breakdown | drops LUFS | crest | TP | house_drop (30 s / d1 / d2) |
|---|---|---|---|---|---|---|---|---|
| v1 (Nov 9) | dark A1 | -10.7 | 7.72 | -22.0 / -16.2 / -22.5 | -10.3 / -10.4 | 9.50 / 9.64 | -1.47 | 2.76 / 2.76 / 3.01 |
| 1 | deep, 12 ms hold | -14.1 | 13.57 | -16.3 / -15.2 / -15.5 | -10.3 / -10.5 | 9.54 / 9.80 | -1.44 | 4.09 / 4.14 / 4.30 |
| 2 (shipped) | deep, 45 ms hold | -13.4 | 12.41 | -16.3 / -14.8 / -15.5 | -10.3 / -10.5 | 9.55 / 9.77 | -1.37 | 3.39 / 3.44 / 3.57 |
| 3 | run 2 + wider drums/shaker cuts | -13.7 | 12.92 | -16.3 / -15.0 / -15.5 | -10.3 / -10.4 | 9.49 / 9.59 | -1.41 | 3.42 / 3.44 / 3.64 |

`calibrate_quiet` on run 2: intro 4.0 -> 7.38 dB drive (-19.4 -> -16.3), verse 2.0 -> 4.31 (-16.8 ->
-15.1), breakdown 5.0 -> 7.28 (-17.8 -> -15.5); one move, one check, six short renders. Run 1's solo
renders of drop 1's first half: Drums 99% of 0.8-4 kHz, Shaker 59% of 4-16 kHz, Bass 71% under 120 Hz.

## Build video recording, live (2026-11-11)

`scripts/record_build.py record` against /srv/c9 (Ardour 9.8, Xvfb :91, home /home/user/ardtest/h9)
ran three times, exit 0 each, ~4.5 min per take (the deep build + auto_mix + calibrate_quiet). Peak
memory beside Ardour was ~2.7 GB used of 3.9; an analysis that decoded the 720p cut whole into
float32 (4 GB) took down the caller's Python, so frame checks stream one frame at a time. Fixes and
the video's facts: NOTES.md "Build video: the first live run".
