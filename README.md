# Stem — AI Producer Agent for Ardour

The Cursor of music production: a sidecar AI agent that reads and edits a
real Ardour session — places notes, builds chord progressions, programs
drums, controls the mixer — with every action undoable.

## Status

Working today: the complete agent stack against an in-memory session emulator,
and the live bridge on **stock Ardour 8.12 and 9.8** (checked from exported
audio, headless; `LIVE_ARDOUR.md` has every run). Stem can make, arrange and
mix a whole track through its tools: drums, chords from symbols, basslines,
regions, automation, buses, sends, drive, compression, a master chain, a
vocoder and vocal chops. Every tool is listed in [`TOOLS.md`](TOOLS.md).
`examples/deep_house_track.py`, `examples/diplo_vibe_track.py` and
`examples/afro_house_track.py` are three whole tracks as tool calls.

## What's new on this branch

`tab/next-arrangement` adds a one-command "hum to track" path and the tools
around it. Each item below has one example; `NOTES.md` has the measurements
and `LIVE_ARDOUR.md` the live runs.

**`scripts/memo_to_track.py` moods.** `--structure hit` builds a whole song
from a voice memo (hook, chords, builds, drops at ~0:39 and ~1:41).
`--mood` picks the palette: `bright` (the pop hit), `dark` (A minor, kick +
rolling reese carry the drop, minor 9ths, the memo chopped as the hook;
`stem/dark.py`) or `deep` (the warm palette: five sustained parts, one legato
sub, one voice-led pad on Am9-Fmaj9-Dm9-Em11, one slow hook, the memo never
pitched; `stem/deep.py`).

```bash
python scripts/memo_to_track.py memo.m4a deep.mp3 --structure hit --mood deep \
    --auto-mix --reference house_drop --drop-lufs -10.2 --ceiling -1.6
```

**`--sub-cut-db` (dark mood).** The punch moves after `auto_mix` take the
sub down this many dB (default -4, the most punch; -2.5 keeps more low end;
0 leaves the sub alone; `--no-punch` skips the moves).

```bash
python scripts/memo_to_track.py memo.m4a dark.mp3 --structure hit --mood dark \
    --auto-mix --reference house_drop --drop-lufs -10.2 --sub-cut-db -2.5
```

**Memo pre-check (`--check`).** Prints what Stem fixes in a memo (DC offset,
rumble, bumps) and what it warns about (short, quiet, noisy) as JSON, then
exits. No Ardour needed.

```bash
python scripts/memo_to_track.py memo.m4a unused.mp3 --check
```

**Build video (`scripts/record_build.py`).** `record` launches Ardour on a
virtual screen, records it while `memo_to_track.py` builds the song, and
records the drop playing back; `cut` turns that into a captioned 720p video
that opens on the memo and ends on the drop with sound. `record --dry-run`
prints the plan without running anything.

```bash
python scripts/record_build.py record --workdir /tmp/bv --root /srv/c9 --home ~/h9 \
    --session ~/sess/rec -- memo.m4a /tmp/bv/song.mp3 --structure hit --mood deep \
    --auto-mix --reference house_drop
python scripts/record_build.py cut --workdir /tmp/bv --memo memo.m4a \
    --song /tmp/bv/song.mp3 --out build.mp4
```

## Setup

```bash
git clone https://github.com/hellogreencow/stem-cursorDAW.git
cd stem-cursorDAW
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
```

Checked with Python 3.11 (Debian 12).

## Providers

Stem works with any LLM provider. Pick one:

```bash
export ANTHROPIC_API_KEY=sk-ant-...                  # default (Claude)
# or
export STEM_PROVIDER=openai OPENAI_API_KEY=sk-...
# or
export STEM_PROVIDER=openrouter OPENROUTER_API_KEY=sk-or-... \
       STEM_MODEL=anthropic/claude-sonnet-4.6        # any OpenRouter model
# or any OpenAI-compatible endpoint (Ollama, Groq, vLLM...):
export STEM_PROVIDER=custom STEM_BASE_URL=http://localhost:11434/v1 \
       STEM_MODEL=llama3
```

Or persist it in `~/.stem/config.json`:
```json
{"provider": "openrouter", "model": "anthropic/claude-sonnet-4.6", "api_key": "sk-or-..."}
```

CLI flags override everything: `--provider`, `--model`, `--api-key`, `--base-url`.

## Run

```bash
./venv/bin/python -m stem.cli --mock     # try it now, no Ardour needed
./venv/bin/python -m stem.cli            # auto-detects live Ardour
./venv/bin/python -m stem.cli --ui       # command-launched Apple-inspired UI
./venv/bin/python -m stem.cli --mock --script examples/party_anthem.stem
```

Example session:
```
you> set the tempo to 90 and lay down a dreamy progression in F, then play it
  ⚙ get_session_overview({})
  ⚙ set_tempo({'bpm': 90})
  ⚙ create_midi_track({'name': 'Dream Chords'})
  ⚙ insert_chord_progression({'track_id': ..., 'key': 'F', 'progression': 'I_V_vi_IV'})
  ⚙ transport_play({})
stem> Done — F, C, Dm, Bb at 90bpm, playing now. Say "undo" to revert.
```

Without an API key the chat still handles plain requests ("set the tempo to
90", a StemScript) through local fallbacks; anything else needs a provider.

## Tools

[`TOOLS.md`](TOOLS.md) lists all of them by area, generated from the registry
(`python scripts/gen_tools_md.py`); a test fails if a tool is missing from it.

## StemScript

StemScript is the small production language that maps directly to undoable
Ardour actions:

```text
stem:
tempo 128
key D minor
duration 60s
chords Dm Bb C Dm
drums four_on_floor
bass driving
lead chant
```

The same script can be pasted into the native Stem panel, launched from the
CLI with `--script`, or run from the web command UI.

## Connecting to real Ardour

### Which Ardour you need

Stem's bridge calls three Lua helpers that **do not exist in any released
Ardour**: `ARDOUR.LuaAPI.ensure_midi_region`, `ARDOUR.LuaAPI.set_session_tempo`
and `ARDOUR.LuaAPI.import_audio_file`. They are additions in the private
`ardour-ai` fork. This was established by dumping the whole `ARDOUR.LuaAPI`
namespace in the 8.12 and 9.8 source trees — see `BRIDGE_AUDIT.md` for the
file:line evidence.

The bridge now tries each fork helper first and falls back to a documented
stock-Ardour path, so it is no longer fork-only. What that buys you, as of
2026-09-21:

| Build | Tempo | MIDI notes | Audio import | Markers, mixer, transport |
|---|---|---|---|---|
| `ardour-ai` fork | ✅ native helper | ✅ native helper | ✅ native helper | ✅ |
| Stock Ardour 9.x | ✅ TempoMap transaction | ✅ via `MidiTimeAxisView:add_region` | ✅ via `Editor:do_import` | ✅ |
| Stock Ardour 8.x | ✅ TempoMap transaction | ✅ via a bounce of the empty track (since 2026-10-09) | ✅ via `Editor:do_import` | ✅ |

8.x has no `MidiTimeAxisView` Lua binding, and `RegionFactory` exposes only
`region_by_id` / `regions` / `clone_region`, so Ardour 8 has no direct way to
make an empty MIDI region from Lua. Until 2026-10-09 that meant drawing one by
hand before Stem could write a note. Now, when a MIDI track has no region yet,
the bridge bounces the still-empty track (`Track:bounce_range` with no
processor, bound in 8.12 and 9.8). Ardour turns that into a new MIDI source and
an unplaced whole-file region of exactly the bars asked for, and Stem places a
copy of it at the start of the track as one undo step. 9.x keeps using
`MidiTimeAxisView:add_region`. Checked live on stock 8.12, including save and
reopen (LIVE_ARDOUR.md). Side effect: each such region leaves one empty
whole-file region named after the track in Ardour's Regions list; Ardour's
"Clean-up Unused Sources" removes it.

Moving and copying regions (`list_regions`, `move_region`, `duplicate_region`)
works on 8.x and 9.x alike: copying a region needs no `MidiTimeAxisView`, so on
8.x a whole arrangement can be built from the first region Stem makes. Regions are
named by Ardour's own region id, which stays the same through moves, copies and
undo, so "move the second copy" still means that copy after the order changes.

Volume and pan automation (`write_automation`, `get_automation`) works on 8.x
and 9.x alike: fades, swells, drop-outs and auto-pan sweeps, placed by beat
on Ardour's own fader and pan lanes. They work on audio tracks and buses too,
and -1 is left: checked against exported audio.

Plugin parameters can be automated too (`write_automation` with
`parameter="plugin"`), and effects added and set (`list_effects`,
`add_effect`, `get_plugins`, `set_plugin_parameter`, all undoable).
`add_filter_sweep` puts a Calf Filter on a track and draws log-spaced
low-pass or high-pass sweeps; `add_sidechain_pump` ducks a track on every
kick of another one (x42 Stereo Balance on the gain). Both proof tracks use
them and replay with 0 errors on 8.12 and 9.8.

Aux sends: `add_send` sends tracks to a bus (one shared reverb or delay) at a
level, pre- or post-fader, `remove_send` takes them away, and the overview and
`get_buses` show every send. `write_automation` with `parameter="send"` and a
`bus_id` draws the send's level over time (a reverb throw on the beat before
the drop), read back by `get_automation` as `send <bus>`. Each is one undo, and
undoing a removed send brings its curve back. A send's pan cannot be set: in
Ardour it follows the track's own pan, and Ardour's Lua cannot unlink it.
Checked by level arithmetic in exports on 8.12 and 9.8 (LIVE_ARDOUR.md).

Deep house and its cousins have their own tools. `get_style_guide("deep
house")` returns tempo, swing, progressions, the installed instruments and
presets to load for each part, the movement and an arrangement.
`insert_drum_pattern` has a `deep_house` family with swing, velocity
dynamics, 8-bar phrasing, `parts`/`exclude`, a breakdown style and a build
roll. `insert_chords` voices chord symbols (`Am9 | Dm9 | Fmaj7#11`)
rootless in the mid range with voice leading, as stabs, off-beat chops, pads
or pushed changes. `insert_bassline` takes the same symbols with `deep_house`,
`offbeat`, `rolling`, `octave` and `sub` lines that stay off the kick. Sounds
known to play an octave away from the written note (MDA JX10/DX10 basses,
setBfree) are written shifted. `python -m stem.kits install` writes two
electronic house kits for drumkv1 from `hydrogen-drumkits`, plus an afro house kit
with real djembes and dunun drums (Hydrogen's `circAfrique v4`).
`examples/deep_house_track.py` is the whole proof track as tool calls.

Tempo changes keep the music on its beats. `set_tempo` puts every volume and
pan curve back on its beats where Ardour leaves it in seconds (gain lanes on
8.x and 9.x, pan lanes on 9.x), and undo puts them back again. Notes, regions
and copies convert through Ardour's tempo map, so a song that changes tempo
part-way gets the right sample for every beat. Audio regions keep their time
in seconds, as Ardour keeps them, and `set_tempo` lists the ones that now
start on another beat.

Where MIDI regions overlap, Stem reads and edits what Ardour plays. The top
opaque region wins, muted regions are silent, and notes buried under another
region are reported as hidden and left alone by edits. Region ids also survive
saving and reopening the session.

Ardour 9.8 has a bug (fixed upstream after 9.8) that can leave a note ringing
when a region on top cuts it off. On 9.8 Stem marks those notes, warns after any
edit that causes one, and `end_ringing_notes` ends them just before the cut,
which sounds the same and plays right.

Drum tracks need a drum instrument. `create_midi_track` with `gm:drums` loads
AVL Drumkits (a sampled acoustic kit that plays GM drum notes on any MIDI
channel) when it is installed, else GMSynth (drums on channel 10 only). Ardour's
own downloads include both (not checked here). Debian and Ubuntu's `ardour`
package includes neither: drum notes then play as pitched tones on Reasonable
Synth, and Stem says so. `apt install avldrums.lv2` and a restart of Ardour
gives a real kit. `list_instruments` offers the 128 `gm:` instruments only when
GMSynth is installed, because GMSynth is what plays them.

The session overview and mixer read what Ardour really has: each track's pan,
solo, instrument and plugin chain (bypassed plugins marked), the meter and the
markers, so "what's on the bass?" or "pan it back to where it was" starts from
the truth. A whole chat-made beat (kit drums, bass, chords, arranged, saved and
exported) was checked end to end on 8.12 and 9.8 (LIVE_ARDOUR.md), and so was a
second one with an edit round ("busier drums, mute the chords for bars 1-2").

A note written where the same pitch already starts replaces that note instead
of doubling it, so "add hats" over a pattern that has some does not turn into
random accents. The tool says how many it replaced, and one undo brings them back.

A drum-kit track starts with its fader at -4 dB. The kit's samples play much
hotter than the synth Stem uses for bass and chords, so at 0 dB a default beat
buried the chords about 8 LU under the drums; now they sit about 4 LU under
(measured from exports on 8.12 and 9.8). The tool says so, and `set_track_gain`
changes it.

Swing and humanize keep a loop on the bar grid. A note whose tail ends less than
a 16th past its region's end is shortened to end with it instead of growing the
region a whole bar (which pushed every loop copy a bar late, with a silent bar
in between). An inserted note within about 0.02 beats of the same note replaces
it, so a kick on the grid over a humanized groove doesn't flam. A third beat,
lo-fi at 75 with swing, was checked end to end on 8.12 and 9.8 (LIVE_ARDOUR.md).

Bars follow the meter. `set_meter` sets a waltz (3/4), a 6/8 groove or any
other meter, undoably; from then on a bar is that many quarter-note beats (3 in
3/4 and 6/8), so regions end on real bar lines, loop copies land on them, a
chord progression or bassline gives a chord a bar, and `insert_drum_pattern`
counts bars of the meter (`waltz` and `six_eight` are written for three-beat
bars). The overview's `beats_per_bar` says where bar N starts. A 3/4 waltz was
checked end to end on 8.12 and 9.8 (LIVE_ARDOUR.md). One meter from the session
start is followed. A meter change made later in the song (by hand in Ardour)
is read back by the overview with a warning that bar numbers after it are off;
Ardour's Lua cannot list or remove meter points, so Stem does not write them.

A part can come in later in the song: notes written from bar 5 on an empty
track get a region that starts at bar 5, so its loop copies follow it with no
silence in front, and a pickup written just before it gets a small region of
its own. Section markers (Intro, Verse, Chorus, Drop, Outro) each keep their
name and undo. A song with those sections, a fill and a drums-only drop was
checked end to end on 8.12 and 9.8 (LIVE_ARDOUR.md).

A part can drop out of a section: `set_region_muted` silences one region and
keeps its notes, `split_region` cuts a region at a beat (so a 2-bar drop can sit
inside a 4-bar loop copy), and `remove_region` deletes one. Each is one undo; undo
of a remove or a split brings back the same region. A drums-only drop and "no
bass in the chorus" were checked from exported audio on 8.12 and 9.8
(LIVE_ARDOUR.md). Editing one half of a split leaves the other alone, also after
the other half is moved or removed: a region never grows over MIDI it hides, and
notes past that point get a region of their own.

`ping` reports the capabilities of whatever build you are on, so the agent can
tell you what it cannot do before it promises it.

> **This table has a date on it for a reason.** A patch adding those three
> functions to upstream Ardour is being prepared separately. If it is merged
> and released, stock Ardour from that release onward moves to the fork's row
> and the fork stops being necessary — update this table with the version
> number when that happens, and check `ping`'s `caps` output on the new build
> rather than assuming.

### Setup

1. Install Ardour — **9.x for the full stock experience**, 8.x with the MIDI
   caveat above, or build the `ardour-ai` fork. Start it once so it makes its
   settings folder.
2. On Debian or Ubuntu, add the instruments and effects Stem's style guides
   load (all free, all in the distribution), then the two house drum kits:
   ```bash
   sudo apt install avldrums.lv2 zynaddsubfx-lv2 setbfree mda-lv2 drumkv1-lv2 \
       hydrogen-drumkits calf-plugins x42-plugins
   ./venv/bin/python -m stem.kits install
   ```
   `get_style_guide` and `list_instruments` say what is missing, so this is
   optional; without `avldrums.lv2` drum notes play as pitched tones. Hydrogen
   kits somewhere else: `--hydrogen-dir /path/to/drumkits` (or
   `STEM_HYDROGEN_DIRS`).
3. Install the bridge:
   ```bash
   ./venv/bin/python -m stem.bridge.install      # add --ardour 9 (or 8) if Ardour never ran
   ```
   It copies the loader `stem_bridge.lua` into Ardour's scripts folder
   (`~/.config/ardour9/scripts` on Linux, `~/Library/Preferences/Ardour9/scripts`
   on macOS, same for 8) and the implementation `bridge_impl.lua` into
   `~/.stem`. `stem.cli`, the agent daemon and the example scripts refresh
   `~/.stem/bridge_impl.lua` on every start, so the bridge always matches the
   Python side.
4. In Ardour, register the loader once: Edit → Lua Scripts → Script Manager →
   Action Hooks → Add → "Stem Agent Bridge". Ardour remembers it.
5. Optional, for play/stop: Preferences → Control Surfaces → Open Sound
   Control (port 3819).
6. `./venv/bin/python -m stem.cli --ardour` — it fails loudly if the bridge does
   not answer, instead of falling back to the mock session.

The bridge speaks file-based JSON-RPC at `~/.stem/{request,response}.json`
(simple, dependency-free inside Ardour's Lua sandbox) plus OSC for transport.
`stem_bridge.lua` is a thin loader; the implementation is `bridge_impl.lua`,
which it compiles once and then runs on each `LuaTimerDS` tick.

## Audio generation

`generate_sample` uses ACE-Step (local) or Suno (API). Point it at the old
project's models to avoid re-downloading 9.4GB:

```bash
export ACE_STEP_DIR=~/Desktop/ai-music-daw   # has models/ + acestep-env/
# or: export SUNO_API_KEY=...
```

## Tests

```bash
./venv/bin/python -m pytest tests/ -q
```

1222 tests pass and 7 skip (2026-11-12), from a fresh venv with only
`requirements.txt`. The bridge tests do not need Ardour: `tests/lua/mock_ardour.lua`
provides the Ardour binding shapes and the suite executes the real
`bridge_impl.lua` against it, one dispatch tick per call, under stock-Ardour-8,
stock-Ardour-9 and fork capability profiles. Install `lua5.3` to run them
(`apt-get install lua5.3` / `brew install lua@5.3`); without a Lua interpreter
the behavioural tests skip and only their source-level counterparts run.

Seven tests assert on the private `ardour-ai` fork's own C++ sources and skip
unless a checkout is present — point `ARDOUR_AI_ROOT` at one to run them.

## Layout

```
stem/
  bridge/    base.py (protocol) · mock.py · ardour.py
             stem_bridge.lua (loader) · bridge_impl.lua (the API surface)
             install.py (puts both where Ardour runs them)
  theory/    deterministic music theory (ported from ai-music-daw)
  tools/     typed tool registry — the agent's hands (TOOLS.md lists them)
  styles.py  genre playbooks for get_style_guide
  kits.py    `python -m stem.kits install`: house kits for drumkv1
  voice.py   Stem's own formant voice (robot voice, vocal chops)
  agent/     Claude tool-use loop
  services/  ACE-Step / Suno generation
  cli.py     minimal chat shell
examples/    three whole tracks as tool calls, and a StemScript
tests/       vertical-slice + validation tests
  lua/       mock Ardour environment for the bridge tests
```

See PLAN.md for the roadmap, GAPS.md for known unknowns and LIVE_ARDOUR.md
for what was checked against real Ardour.
