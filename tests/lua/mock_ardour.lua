-- tests/lua/mock_ardour.lua
--
-- A mock of the Ardour Lua environment, shaped to match the real bindings
-- (isnil(), iter(), the cast chain), used by tests/test_bridge_regressions.py,
-- tests/test_bridge_impl_contract.py and tests/test_bridge_undo.py to execute
-- stem/bridge/bridge_impl.lua for real instead of grepping it.
--
-- Derived from the verification harness written during the Ardour 8.12 / 9.8
-- source audit; every shape here is justified in BRIDGE_AUDIT.md.
--
-- STATEFUL (added for the undo work). The mock now models, from Ardour source:
--   * the session's undo HISTORY with Ardour's exact transaction semantics:
--     begin while a command is open aborts BOTH and returns (8.12
--     session_state.cc:3382, 9.8 history_owner.cc:68); commit with nothing
--     open is ignored; an empty commit is discarded; add_command with nothing
--     open is ignored (history_owner.cc:35-47). Editor:undo(n) pops the top n
--     transactions whatever they are (PublicEditor::undo).
--   * StatefulDiffCommand on regions and playlists (clear_changes snapshot vs
--     current state), with a working :undo().
--   * a per-region MidiModel with NoteDiffCommand add/remove, applied through
--     apply_diff_command_as_commit = begin + apply + commit (midi_model.cc:104).
--   * controllables with real values (gain coefficient, mute 0/1) and NO
--     history, as in AutomationControl::set_value.
--   * routes that can be created and removed (not undoable, as in Ardour),
--     processors, Locations with add_location_mark semantics (its own
--     "add marker" command; silently no-op if a mark already sits there,
--     editor_ops.cc:1978 in 9.8), and a tempo map with write_copy/update.
--   * USER EDITS (USER.*) made the way the GUI makes them, so tests can put a
--     user's edit on the stack and check Stem's undo never touches it.
--
-- The profile is chosen by environment variables so pytest can drive it:
--
--   STEM_MOCK_ARDOUR     "8" | "9"  (default "9")
--                        8 = no MidiTimeAxisView binding, as in real 8.12
--   STEM_MOCK_REVISION   string     ARDOUR.revision (default "9.8.0~ds-1" / "8.12.0~ds-1")
--   STEM_MOCK_FORK       "1"        expose the three ardour-ai fork helpers
--   STEM_MOCK_NO_EDITOR  "1"        no global Editor (session-script context)
--   STEM_MOCK_BPM        number     what the tempo map reports (default 120)
--   STEM_MOCK_QPM_FAILS  "1"        TempoMap:quarters_per_minute_at() errors
--   STEM_MOCK_TEMPO_AT_OK "1"       tempo_at():to_tempo() works (fallback path)
--   STEM_MOCK_MARKER_FAILS "1"      Editor:mouse_add_new_marker() raises
--   STEM_MOCK_SR         number     sample rate (default 48000)
--   STEM_MOCK_RT_QUEUE   "1"        controllable writes are queued (the RT
--                        path of AutomationControl::check_rt): get_value keeps
--                        the old value until the next dispatch tick
--   STEM_MOCK_SET_TEMPO_FAILS "1"   TempoMap:set_tempo raises (write fails)
--   STEM_MOCK_DIFF_APPLY_FAILS "1"  apply_diff_command_as_commit raises
--                        BEFORE touching anything (and so does apply_command)
--   STEM_MOCK_NO_BOUNCE  "1"        no ARDOUR.InterThreadInfo, so no track can be
--                        bounced (no build measured lacks it; tests the reason)
--   STEM_MOCK_BOUNCE_FAILS "1"      Track:bounce_range returns a null region
--                        (what write_one_track gives for end <= start)
--   STEM_MOCK_BOUNCE_SHORT "1"      the bounced region comes back one beat short
--   STEM_MOCK_ADD_FAILS_AFTER n     an automation list's add() raises once the
--                        list holds n points (a lane rewrite failing half-way)
--   STEM_MOCK_PLUGINS    uri[,uri]  the LV2 instruments installed (default
--                        none, as before). Names follow the real plugins; a
--                        GMSynth program change is recorded as "program N".
--
-- By default `tempo_at` RAISES. That is not laziness: Ardour's own binding
-- source carries a FIXME saying parent-class Temporal::Tempo access through a
-- TempoPoint does not work, and the old bridge read tempo exactly that way.

local function env(n) return os.getenv(n) end
local function envnum(n, d) local v = tonumber(os.getenv(n) or "") return v or d end

local ARDOUR_MAJOR   = env("STEM_MOCK_ARDOUR") or "9"
local HAVE_FORK      = env("STEM_MOCK_FORK") == "1"
local NO_EDITOR      = env("STEM_MOCK_NO_EDITOR") == "1"
local BPM            = envnum("STEM_MOCK_BPM", 120.0)
local QPM_FAILS      = env("STEM_MOCK_QPM_FAILS") == "1"
local TEMPO_AT_OK    = env("STEM_MOCK_TEMPO_AT_OK") == "1"
local MARKER_FAILS   = env("STEM_MOCK_MARKER_FAILS") == "1"
local SR             = envnum("STEM_MOCK_SR", 48000)
local RT_QUEUE       = env("STEM_MOCK_RT_QUEUE") == "1"
local SET_TEMPO_FAILS= env("STEM_MOCK_SET_TEMPO_FAILS") == "1"
DIFF_APPLY_FAILS     = env("STEM_MOCK_DIFF_APPLY_FAILS") == "1"
local ADD_FAILS_AFTER = tonumber(os.getenv("STEM_MOCK_ADD_FAILS_AFTER") or "")
-- STEM_MOCK_TEMPO_CHANGES "beat:bpm[,beat:bpm...]": tempo changes after the
-- first tempo (BPM, from beat 0). Positions convert through the whole map,
-- the way timepos_t does in Ardour.
TEMPO_CHANGES = {}
for b, v in string.gmatch(os.getenv("STEM_MOCK_TEMPO_CHANGES") or "", "([%d%.]+):([%d%.]+)") do
  TEMPO_CHANGES[#TEMPO_CHANGES+1] = { t = math.floor(tonumber(b) * 1920 + 0.5), bpm = tonumber(v) }
end
-- STEM_MOCK_LANES_FOLLOW_TEMPO "1": a tempo write moves automation points so
-- they keep their beat, as 8.12 did live. Unset: they keep their sample, as
-- 9.8 did live (LIVE_ARDOUR.md, 2026-10-04).
local LANES_FOLLOW_TEMPO = env("STEM_MOCK_LANES_FOLLOW_TEMPO") == "1"
-- STEM_MOCK_RESIZE_WRONG / STEM_MOCK_MOVE_WRONG "1": Ardour takes a resize or
-- a move but lands a beat away from what was asked (what the constant-tempo
-- bridge met live past a tempo change), so the bridge's read-back check fails
-- after the change was made.
local RESIZE_WRONG = env("STEM_MOCK_RESIZE_WRONG") == "1"
local MOVE_WRONG = env("STEM_MOCK_MOVE_WRONG") == "1"
local NO_BOUNCE = env("STEM_MOCK_NO_BOUNCE") == "1"
local BOUNCE_FAILS = env("STEM_MOCK_BOUNCE_FAILS") == "1"
-- Route::add_aux_send failing (an IO it cannot make): no send appears
SEND_ADD_FAILS = env("STEM_MOCK_SEND_ADD_FAILS") == "1"
local BOUNCE_SHORT = env("STEM_MOCK_BOUNCE_SHORT") == "1"
-- Installed instruments, by URI (STEM_MOCK_PLUGINS). Names as the real
-- plugins report them (read live on Debian 8.12 and 9.8, 2026-10-10).
local PLUGIN_NAMES = {
  ["http://gareus.org/oss/lv2/gmsynth"] = "General MIDI Synth",
  ["https://community.ardour.org/node/7596"] = "ACE Reasonable Synth",
  ["urn:ardour:a-fluidsynth"] = "ACE Fluid Synth",
  ["http://gareus.org/oss/lv2/avldrums#BlackPearl"] = "Black Pearl Drumkit",
  ["http://gareus.org/oss/lv2/avldrums#BlackPearlMulti"] = "Black Pearl Drumkit Multi",
  ["http://gareus.org/oss/lv2/avldrums#RedZeppelin"] = "Red Zeppelin Drumkit",
  ["http://drumkv1.sourceforge.net/lv2"] = "drumkv1",
  ["http://drobilla.net/plugins/mda/JX10"] = "MDA JX10",
}
-- Instruments Ardour does not flag as instruments when the LV2 spec bundles
-- (lv2-dev) are missing: category "Plugin", is_instrument () false, and an
-- audio input, so strict I/O leaves their track with no audio outputs (live
-- 8.12 and 9.8, 2026-10-21). Their presets as `python -m stem.kits install`
-- writes them.
UNFLAGGED = { ["http://drumkv1.sourceforge.net/lv2"] = { "Stem Classic House Kit",
              "Stem Deep House Kit", "Stem French House Kit" } }
INSTALLED = {}
for uri in string.gmatch(os.getenv("STEM_MOCK_PLUGINS") or "", "[^,]+") do
  local presets = UNFLAGGED[uri] or {}
  INSTALLED[#INSTALLED+1] = { unique_id = uri, name = PLUGIN_NAMES[uri] or uri,
      creator = "mock", category = UNFLAGGED[uri] and "Plugin" or "Instrument", type = 1,
      is_instrument = function() return UNFLAGGED[uri] == nil end, isnil = function() return false end,
      get_presets = function() return { iter = function()
          local i = 0
          return function() i = i + 1 if presets[i] then return { label = presets[i] } end end
      end } end }
end

EDITOR_HAS_MIDI_TAV = (ARDOUR_MAJOR == "9")

local function nilptr() return { isnil = function() return true end,
                                 sameinstance = function() return false end } end

local function mklist(items)
  local snap = {}
  for i, v in ipairs(items) do snap[i] = v end
  return { iter = function()
      local i = 0
      return function() i = i + 1 return snap[i] end
  end }
end

-- Every Ardour-side call the bridge makes, in order. The undo-balance test
-- reads this list; nothing else may reorder it. Transactions opened by
-- Ardour's own code (the editor, MidiModel) are recorded as "ARDOUR_BEGIN:"
-- so "BEGIN:" keeps meaning "the bridge itself called begin_reversible_command".
CALLS = {}
local function rec(n) CALLS[#CALLS+1] = n end

local NEXT_ID = 0
local function mkid() NEXT_ID = NEXT_ID + 1 local s = "id" .. NEXT_ID
  return { to_s = function() return s end } end

-- ---------- undo history (Ardour's semantics) ----------
HISTORY = { undo = {}, redo = {}, cur = nil, warnings = {} }

local function hist_begin(name, who)
  rec((who or "BEGIN:") .. tostring(name))
  if HISTORY.cur then
    -- session_state.cc:3384 / history_owner.cc:70: abort both, return
    HISTORY.warnings[#HISTORY.warnings+1] =
      "nested begin '" .. tostring(name) .. "' aborted '" .. HISTORY.cur.name .. "'"
    rec("NESTED_BEGIN_ABORTED_BOTH")
    HISTORY.cur = nil
    return
  end
  HISTORY.cur = { name = tostring(name), cmds = {} }
end

local function hist_add(cmd)
  if not HISTORY.cur then
    HISTORY.warnings[#HISTORY.warnings+1] = "add_command without a transaction: " .. tostring(cmd.name)
    rec("ADD_COMMAND_WITHOUT_TRANSACTION")
    return
  end
  local c = HISTORY.cur.cmds
  c[#c+1] = cmd
end

local function hist_commit(cmd, who)
  rec(who or "COMMIT")
  if not HISTORY.cur then
    HISTORY.warnings[#HISTORY.warnings+1] = "commit without a transaction"
    return
  end
  if cmd then hist_add(cmd) end
  local t = HISTORY.cur
  HISTORY.cur = nil
  if #t.cmds == 0 then return end
  HISTORY.undo[#HISTORY.undo+1] = t
  HISTORY.redo = {}
end

local function hist_abort(who)
  rec(who or "ABORT")
  HISTORY.cur = nil
end

local function editor_undo(n)
  for _ = 1, n do
    local t = table.remove(HISTORY.undo)
    if not t then return end
    for i = #t.cmds, 1, -1 do t.cmds[i].undo() end
    HISTORY.redo[#HISTORY.redo+1] = t
  end
end

local function editor_redo(n)
  for _ = 1, n do
    local t = table.remove(HISTORY.redo)
    if not t then return end
    for i = 1, #t.cmds do t.cmds[i].redo() end
    HISTORY.undo[#HISTORY.undo+1] = t
  end
end

-- ---------- Stateful objects ----------
-- obj._get_state() -> snapshot, obj._set_state(snapshot)
local function make_stateful(obj)
  obj._id = obj._id or mkid()
  obj.id = function() return obj._id end
  obj.to_stateful = function() return {
      id = function() return obj._id end,
      clear_changes = function() obj._before = obj._get_state() end } end
  obj.to_statefuldestructible = function() return obj end
  obj.sameinstance = function(self, other) return other == obj end
  return obj
end

local function stateful_diff(obj)
  local before = obj._before or obj._get_state()
  local after = obj._get_state()
  obj._before = nil
  local cmd
  cmd = {
    name = "StatefulDiffCommand",
    undo = function() obj._set_state(before) end,
    redo = function() obj._set_state(after) end,
  }
  -- the Lua-visible wrapper
  cmd.lua = { undo = function() cmd.undo() end,
              empty = function() return false end }
  return cmd
end

-- ---------- Temporal ----------
-- the tempo map: BPM from 0, then each of TEMPO_CHANGES (constant segments)
local function segments()
  local segs = { { t = 0, bpm = BPM } }
  local ch = {}
  for _, c in ipairs(TEMPO_CHANGES) do ch[#ch+1] = c end
  table.sort(ch, function(a, b) return a.t < b.t end)
  for _, c in ipairs(ch) do if c.t > 0 then segs[#segs+1] = c end end
  return segs
end
-- ticks -> samples (session-absolute), exact through the map
function map_t2s(ticks)
  local segs, sec = segments(), 0.0
  for i, g in ipairs(segs) do
    local nxt = segs[i+1]
    local hi = (nxt and nxt.t < ticks) and nxt.t or ticks
    if hi > g.t then sec = sec + (hi - g.t) / 1920 * 60.0 / g.bpm end
    if not nxt or ticks <= nxt.t then break end
  end
  return math.floor(sec * SR + 0.5)
end
function map_s2t(s)
  local segs, t = segments(), 0.0
  for i, g in ipairs(segs) do
    local nxt = segs[i+1]
    local seg_s0 = map_t2s(g.t)
    local seg_s1 = nxt and map_t2s(nxt.t) or math.huge
    if s <= seg_s1 or not nxt then
      return math.floor(g.t + (s - seg_s0) / SR * g.bpm / 60.0 * 1920 + 0.5)
    end
  end
  return 0
end

local Beats = {}
Beats.__index = Beats
local function mkbeats_ticks(t) return setmetatable({ticks=t}, Beats) end
function Beats:to_ticks() return self.ticks end

local tpos = {} ; tpos.__index = tpos
-- timepos_t:beats() is bound in both (luabindings.cc:698 in 8.12, :737 in
-- 9.8). A position made from samples converts through the mock's tempo map.
function tpos:beats()
  if self.ticks then return mkbeats_ticks(self.ticks) end
  return mkbeats_ticks(map_s2t(self.s))
end
-- a beat-time position's sample is where the map puts it NOW
function tpos:samples() if self.ticks then return map_t2s(self.ticks) end return self.s end
local function mktpos(s, ticks) return setmetatable({s=s, ticks=ticks},tpos) end
local tcnt = {} ; tcnt.__index = tcnt
function tcnt:samples()
  if self.ticks and self.pos_ticks then return map_t2s(self.pos_ticks + self.ticks) - map_t2s(self.pos_ticks) end
  return self.s
end
-- domain: 0 = AudioTime, 1 = BeatTime (the values real 8.12 / 9.8 report for
-- Temporal.TimeDomain.AudioTime / .BeatTime)
function tcnt:time_domain() return self.domain or 0 end
-- timecnt_t:beats() (luabindings.cc:773 in 9.8): through the map, from its position
function tcnt:beats()
  if self.ticks then return mkbeats_ticks(self.ticks) end
  local p = self.pos_s or 0
  return mkbeats_ticks(map_s2t(p + self.s) - map_s2t(p))
end
function tcnt:str() return (self.domain == 1 and "b" or "a") .. tostring(self.ticks or self.s) end
local function mktcnt(s, domain, ticks) return setmetatable({s=s, domain=domain, ticks=ticks},tcnt) end

METER = { 4, 4 }
-- meter changes later in the song, made by hand in Ardour: { {beat=, d=, n=} }
-- in order. Live 8.12/9.8 (2026-10-25): a meter set at beat 16 reads back from
-- meter_at (16.0) as the OLD meter and from 16.5 on as the new one, and
-- bbt_at counts bars in each meter
METER_CHANGES = {}
-- STEM_MOCK_METER_CHANGES="16:3/4,25:6/8": the session opens with them
for b, d, n in string.gmatch(env("STEM_MOCK_METER_CHANGES") or "", "([%d%.]+):(%d+)/(%d+)") do
  METER_CHANGES[#METER_CHANGES+1] = { beat = tonumber(b), d = tonumber(d), n = tonumber(n) }
end
local function pos_ticks(pos)
  local ok, t = pcall(function() return pos:beats():to_ticks() end)
  return ok and t or 0
end
local function meter_for_beat(b, inclusive)
  local d, n = METER[1], METER[2]
  for _, c in ipairs(METER_CHANGES) do
    if b > c.beat or (inclusive and b >= c.beat) then d, n = c.d, c.n end
  end
  return d, n
end
local function mk_tempomap(get_bpm, set_bpm, set_meter_cb)
  return {
    -- TempoMap:meter_at(pos) -> MeterPoint (divisions_per_bar, note_value)
    meter_at = function(self, pos)
        local d, n = meter_for_beat(pos_ticks(pos) / 1920, false)
        return { divisions_per_bar = function() return d end,
                 note_value = function() return n end }
    end,
    -- TempoMap:bbt_at(pos):str () -> "bar|beat|ticks", beats of the meter's note value
    bbt_at = function(self, pos)
        local b = pos_ticks(pos) / 1920
        local bar, start = 1, 0
        local seg = { { beat = 0, d = METER[1], n = METER[2] } }
        for _, c in ipairs(METER_CHANGES) do seg[#seg+1] = c end
        for i, s in ipairs(seg) do
          local nxt = seg[i + 1]
          local len = s.d * 4 / s.n
          local stop = (nxt and nxt.beat < b) and nxt.beat or b
          if s.beat <= b then
            local whole = math.floor((stop - s.beat) / len + 1e-9)
            if nxt and nxt.beat < b then bar = bar + math.ceil((nxt.beat - s.beat) / len - 1e-9)
            else
              bar = bar + whole
              local rem = (b - s.beat) - whole * len
              local q = rem * s.n / 4
              local beat = math.floor(q + 1e-9)
              local ticks = math.floor((q - beat) * 1920 + 0.5)
              return { str = function() return string.format("%d|%d|%d", bar, beat + 1, ticks) end }
            end
          end
        end
        return { str = function() return "1|1|0" end }
    end,
    quarters_per_minute_at = function(self,pos)
        if QPM_FAILS then error("quarters_per_minute_at unavailable on this build") end
        rec("TempoMap:quarters_per_minute_at")
        return get_bpm()
    end,
    tempo_at = function(self,pos)
        if not TEMPO_AT_OK then
          -- The real failure: Ardour's luabindings.cc carries a FIXME above
          -- TempoPoint saying parent-class Tempo access through it fails.
          error("TempoPoint: no member named 'quarter_notes_per_minute' (the FIXME)")
        end
        rec("TempoMap:tempo_at")
        local b = get_bpm()
        return { to_tempo = function() return {
            quarter_notes_per_minute = function() return b end } end }
    end,
    set_tempo = function(self,tempo,pos)
        if SET_TEMPO_FAILS then error("TempoMap::set_tempo: bad tempo") end
        rec("TempoMap:set_tempo="..tempo.npm) set_bpm(tempo.npm)
    end,
    -- TempoMap:set_meter (Meter const&, timepos_t const&): staged on the
    -- write copy, applied by TempoMap.update (bar lines move; beats do not)
    set_meter = function(self,meter,pos)
        if not set_meter_cb then error("set_meter on the live (read-only) map") end
        rec("TempoMap:set_meter="..meter.d.."/"..meter.n) set_meter_cb(meter.d, meter.n)
    end,
  }
end

-- a change to the tempo map; with LANES_FOLLOW_TEMPO every automation point
-- keeps its beat (8.12), otherwise its sample (9.8)
-- send level lanes are kept in audio time on both versions, and a tempo
-- change rewrites their points a few samples off (live 2026-10-26: up to 8)
local function jitter_send_lanes()
  for _, r in ipairs(ROUTES or {}) do
    if r._sends then
      for _, snd in ipairs(r:_sends()) do
        for _, e in ipairs(snd._gain._al._ev) do e.s = e.s + 8 end
      end
    end
  end
end
function retime(fn)
  if not LANES_FOLLOW_TEMPO or not ROUTES then fn() jitter_send_lanes() return end
  local saved = {}
  for _, r in ipairs(ROUTES) do
    for _, c in ipairs({ r._gain, r._pan or r._gain }) do
      for _, e in ipairs(c._al._ev) do saved[#saved+1] = { e = e, t = map_s2t(e.s) } end
    end
  end
  fn()
  for _, x in ipairs(saved) do x.e.s = map_t2s(x.t) end
  jitter_send_lanes()
end

local live_map = mk_tempomap(function() return BPM end, function(v) BPM = v end)
local WRITE_COPY = nil
local function tempo_now() return BPM end

Temporal = {
  ticks_per_beat = 1920,
  Beats = setmetatable({}, {__call=function(_,w,t)
      assert(math.type(w) == "integer" and math.type(t) == "integer",
             "Temporal.Beats(int32, int32): got " .. tostring(w) .. ", " .. tostring(t))
      return mkbeats_ticks(w*1920 + t) end}),
  timepos_t = setmetatable({
      -- a beat-time position (timepos_t::from_ticks, bound in both)
      from_ticks = function(ticks)
          assert(math.type(ticks) == "integer", "timepos_t.from_ticks(int64): got " .. tostring(ticks))
          return mktpos(map_t2s(ticks), ticks)
      end,
    }, {__call=function(_,s) return mktpos(s) end}),
  timecnt_t = setmetatable({
      -- a beat-time count (bound in both 8.12 and 9.8)
      from_ticks = function(ticks, pos)
          assert(math.type(ticks) == "integer", "timecnt_t.from_ticks(int64): got " .. tostring(ticks))
          local p = 0
          if pos then p = pos.ticks or map_s2t(pos.s) end
          local c = mktcnt(map_t2s(p + ticks) - map_t2s(p), 1, ticks)
          c.pos_ticks = p
          return c
      end,
    }, {__call=function(_,s) return mktcnt(s, 0) end}),
  TimeDomain = { AudioTime = 0, BeatTime = 1 },
  Tempo = setmetatable({}, {__call=function(_,npm,enpm,nt) return {npm=npm} end}),
  -- Temporal.Meter (double divisions_per_bar, int8_t note_value)
  Meter = setmetatable({}, {__call=function(_,d,n) return {d=d, n=n} end}),
  TempoMap = {
    read = function() return live_map end,
    write_copy = function()
        rec("TempoMap.write_copy")
        local copy = { bpm = BPM }
        WRITE_COPY = copy
        return mk_tempomap(function() return copy.bpm end, function(v) copy.bpm = v end,
                           function(d, n) copy.meter = { d, n } end), copy
    end,
    update = function(tm)
        rec("TempoMap.update")
        if WRITE_COPY then local v = WRITE_COPY.bpm retime(function() BPM = v end) end
        if WRITE_COPY and WRITE_COPY.meter then METER = WRITE_COPY.meter end
        WRITE_COPY = nil
    end,
    abort_update = function() rec("TempoMap.abort_update") WRITE_COPY = nil end,
  },
}

-- ---------- notes / model ----------
local function mknote(ch, st, len, pitch, vel)
  return { note=function() return pitch end, velocity=function() return vel end,
           time=function() return st end, length=function() return len end,
           channel=function() return ch end }
end

local function note_eq_value(a, b)
  return a:note() == b:note() and a:channel() == b:channel() and a:velocity() == b:velocity()
     and a:time():to_ticks() == b:time():to_ticks() and a:length():to_ticks() == b:length():to_ticks()
end

MODEL_SOURCE_IDS = 0
local function mkmodel()
  MODEL_SOURCE_IDS = MODEL_SOURCE_IDS + 1
  -- one model per MIDI source: the id stands for the source's
  local m = { notes = {}, _src_id = "src" .. MODEL_SOURCE_IDS }
  local function remove_note(n)
    for i, x in ipairs(m.notes) do if x == n then table.remove(m.notes, i) return true end end
    for i, x in ipairs(m.notes) do if note_eq_value(x, n) then table.remove(m.notes, i) return true end end
    return false
  end
  m.isnil = function() return false end
  m.new_note_diff_command = function(self, name)
     rec("new_note_diff_command:"..name)
     return { name = name, adds = {}, removes = {},
              add = function(self,n) self.adds[#self.adds+1]=n end,
              remove = function(self,n) self.removes[#self.removes+1]=n end }
  end
  local function apply(cmd)
     for _, n in ipairs(cmd.removes) do remove_note(n) end
     for _, n in ipairs(cmd.adds) do m.notes[#m.notes+1] = n end
  end
  local function as_command(cmd)
     return { name = cmd.name,
              undo = function()
                 for _, n in ipairs(cmd.adds) do remove_note(n) end
                 for _, n in ipairs(cmd.removes) do m.notes[#m.notes+1] = n end
              end,
              redo = function() apply(cmd) end }
  end
  -- midi_model.cc:104-110: begin (its own), apply, commit
  m.apply_diff_command_as_commit = function(self, sess, cmd)
     if DIFF_APPLY_FAILS then error("apply_diff_command_as_commit: injected failure") end
     rec("apply_diff_command_as_commit")
     hist_begin(cmd.name, "ARDOUR_BEGIN:")
     apply(cmd)
     hist_commit(as_command(cmd), "ARDOUR_COMMIT")
  end
  m.apply_command = function(self, sess, cmd)
     if DIFF_APPLY_FAILS then error("apply_command: injected failure") end
     rec("apply_command(DEPRECATED)")
     hist_begin(cmd.name, "ARDOUR_BEGIN:")
     apply(cmd)
     hist_commit(as_command(cmd), "ARDOUR_COMMIT")
  end
  -- used by USER edits (the GUI applies diffs the same way)
  m._apply_as_commit = m.apply_diff_command_as_commit
  return m
end

-- ---------- regions / playlist ----------
-- pos_ticks / start_ticks: where the region sits on the timeline and how far
-- into its source it starts (Region::position / Region::start, both bound,
-- luabindings.cc:1627-1628 in 8.12, :1671-1672 in 9.8). The model's note
-- times are SOURCE-relative, as in real Ardour: a note at source tick t plays
-- at timeline tick pos_ticks - start_ticks + t. Measured live on 8.12: a
-- hand-drawn region at b492 played Stem's "beat 0" note 0.26 beats late.
local function ticks_to_samples(t) return map_t2s(t) end
-- len_samples: the region's length in samples at its position (converted to
-- beats once, through the map); len_ticks, when given, is the length itself.
local function mkregion(len_samples, pos_ticks, start_ticks, len_ticks)
  local r
  local mdl = mkmodel()
  pos_ticks = pos_ticks or 0
  if not len_ticks then len_ticks = map_s2t(map_t2s(pos_ticks) + len_samples) - pos_ticks end
  r = {
    name=function() return "Stem Region" end,
    position=function() return mktpos(ticks_to_samples(r._pos), r._pos) end,
    start=function() return mktpos(ticks_to_samples(r._start), r._start) end,
    _pos = pos_ticks or 0,
    _start = start_ticks or 0,
    -- MIDI regions keep their length in BEAT time. Measured in real Ardour
    -- 8.12 and 9.8: length():str() is "b<ticks>@b0" and set_length() with an
    -- AUDIO-time count is accepted without error and changes nothing. Only a
    -- beat-time count (timecnt_t.from_ticks) resizes the region.
    -- The length is kept in ticks (_lt); its samples are where the map puts
    -- the region's end now.
    length=function()
        local c = mktcnt(map_t2s(r._pos + r._lt) - map_t2s(r._pos), 1, r._lt)
        c.pos_ticks = r._pos
        return c
    end,
    set_length=function(self,c)
        if (c.domain or 0) ~= 1 then
            rec("region:set_length IGNORED (audio-time count on a beat-time region)="..tostring(c.s))
            return
        end
        r._lt = c.ticks + (RESIZE_WRONG and 1920 or 0)
        rec("region:set_length="..tostring(r.length():samples()))
    end,
    to_midiregion=function() return r end,
    isnil=function() return false end,
    model=function() return mdl end,
    midi_source=function() return { model=function() return mdl end } end,
    -- Region:source(0):to_stateful():id():to_s() is the source's id (live
    -- 8.12 and 9.8: the two pieces of a split give the same id, a copy a
    -- new one)
    source=function(self, i)
      local id = r._model._src_id
      return { to_stateful=function() return { id=function() return { to_s=function() return id end } end } end,
               isnil=function() return false end }
    end,
    _lt = len_ticks,
    _model = mdl,
  }
  r._len_samples = function() return map_t2s(r._pos + r._lt) - map_t2s(r._pos) end
  r._get_state = function() return { lt = r._lt, pos = r._pos, muted = r._muted } end
  r._set_state = function(s) r._lt = s.lt; r._pos = s.pos; if s.muted ~= nil then r._muted = s.muted end end
  -- Region::set_position (bound in both). Beat-time positions keep ticks.
  r.set_position = function(self, tp)
    rec("region:set_position")
    r._pos = (tp.ticks or map_s2t(tp.s)) + (MOVE_WRONG and 1920 or 0)
  end
  -- Layering, as Playlist::relayer does it (playlist.cc, the same in 8.12
  -- and 9.8): regions are taken in layering-index order (the order they were
  -- added; Lower to Bottom / Raise to Top move a region to either end) and
  -- each goes on the layer just above the highest layer that already holds
  -- a region it overlaps. A region is opaque unless made transparent
  -- (Region::_opaque defaults to true) and unmuted unless muted.
  r.layer = function()
    if r._in_pl then r._in_pl._relayer() end
    return r._layer or 0
  end
  r._opaque = true
  r._muted = false
  r.opaque = function() return r._opaque end
  r.muted = function() return r._muted end
  r.set_opaque = function(self, yn) r._opaque = yn and true or false end
  r.set_muted = function(self, yn) r._muted = yn and true or false end
  r.lower_to_bottom = function() if r._in_pl then r._in_pl._to_end(r, -1) end end
  r.raise_to_top = function() if r._in_pl then r._in_pl._to_end(r, 1) end end
  -- Region::lower: one layer down, under the region(s) it overlaps on the
  -- layer below (measured live 8.12 and 9.8: a top region at layer 1 over a
  -- split pair went to 0 and the pair to 1)
  r.lower = function()
    if not r._in_pl then return end
    local me = r:layer()
    if me == 0 then return end
    local lo
    for _, o in ipairs(r._in_pl.regions) do
      if o ~= r and o:layer() == me - 1 and o._pos < r._pos + r._lt and r._pos < o._pos + o._lt then
        lo = math.min(lo or o._li, o._li)
      end
    end
    if lo then r._li = lo - 0.5 end
  end
  r._clone = function(fork)
    local c = mkregion(nil, r._pos, r._start, r._lt)
    c._cloned = true
    c._opaque = r._opaque   -- region properties travel with a copy
    c._muted = r._muted     -- measured live (8.12, 9.8): a copy of a muted region is muted
    if fork then
      for _, n in ipairs(r._model.notes) do
        c._model.notes[#c._model.notes+1] = mknote(n:channel(), n:time(), n:length(), n:note(), n:velocity())
      end
    else
      -- not forked: the copy shares the source, so it shares the model
      c._model = r._model
      c.model = function() return r._model end
      c.midi_source = function() return { model=function() return r._model end } end
    end
    return c
  end
  return make_stateful(r)
end

function mkaudioregion(pos_samples, len_samples)
  local r
  r = {
    _audio = true, _ps = pos_samples, _ls = len_samples,
    name=function() return "loop" end,
    position=function() return mktpos(r._ps) end,
    start=function() return mktpos(0) end,
    length=function() local c = mktcnt(r._ls, 0) c.pos_s = r._ps return c end,
    set_length=function(self, c) r._ls = c:samples() end,
    to_midiregion=function() return nilptr() end,
    isnil=function() return false end,
    layer=function() return 0 end,
    opaque=function() return true end,
    muted=function() return false end,
  }
  r.set_position = function(self, tp) rec("region:set_position") r._ps = tp:samples() end
  r._get_state = function() return { ps = r._ps, ls = r._ls } end
  r._set_state = function(s) r._ps = s.ps; r._ls = s.ls end
  r._clone = function(fork) local c = mkaudioregion(r._ps, r._ls) c._cloned = true return c end
  return make_stateful(r)
end

local function mkplaylist()
  local pl = { regions = {} }
  -- Ardour keeps a playlist's regions sorted by position (RegionSortByPosition
  -- in Playlist::add_region_internal, and re-sorted when one moves); live on
  -- 8.12 and 9.8 region_list() came back in timeline order. Equal positions
  -- keep the order they were added in.
  pl.region_list = function()
    local idx, sorted = {}, {}
    for i, r in ipairs(pl.regions) do idx[r] = i; sorted[i] = r end
    table.sort(sorted, function(a, b)
      if a._pos ~= b._pos then return a._pos < b._pos end
      return idx[a] < idx[b]
    end)
    return mklist(sorted)
  end
  -- Playlist::add_region (region, timepos_t const&, float times, bool auto_partition)
  -- Measured live (8.12 and 9.8): for a MIDI clone, the region that lands on
  -- the playlist is NOT the object passed in. The passed object keeps its old
  -- position and its id matches nothing on the playlist.
  pl._li = 0
  pl.add_region = function(self, r, pos, times, auto_partition)
    if r._cloned then
      local placed = r._clone(true)
      placed._cloned = nil
      r = placed
    end
    if pos ~= nil then r:set_position(pos) end
    pl._li = pl._li + 1
    r._li = pl._li
    r._in_pl = pl
    pl.regions[#pl.regions+1] = r
  end
  local function len_ticks(r) return r._lt end
  pl._relayer = function()
    local order = {}
    for _, r in ipairs(pl.regions) do order[#order+1] = r end
    table.sort(order, function(a, b) return (a._li or 0) < (b._li or 0) end)
    local layers = {}
    for _, r in ipairs(order) do
      local a0, a1 = r._pos, r._pos + len_ticks(r)
      local j = #layers
      while j > 0 do
        local overlap = false
        for _, o in ipairs(layers[j]) do
          if a0 < o._pos + len_ticks(o) and o._pos < a1 then overlap = true break end
        end
        if overlap then break end
        j = j - 1
      end
      -- j = the highest layer (1-based) holding an overlapping region; go above it
      local k = j + 1
      layers[k] = layers[k] or {}
      table.insert(layers[k], r)
      r._layer = k - 1
    end
  end
  pl._to_end = function(r, dir)
    local lo, hi = 0, 0
    for _, o in ipairs(pl.regions) do
      lo = math.min(lo, o._li or 0); hi = math.max(hi, o._li or 0)
    end
    r._li = (dir < 0) and (lo - 1) or (hi + 1)
  end
  -- Playlist::split_region (region, timepos_t): the region is replaced by
  -- two new ones (new ids) sharing its source, on its layer, its properties
  -- copied. Measured live on 8.12 and 9.8: pieces 0-4 / 4-8 of a 0-8
  -- region, both reading the same model; a split under a region on top
  -- stays under it; a split of a muted region gives muted pieces.
  pl.split_region = function(self, r, tp)
    rec("playlist:split_region")
    local at = tp.ticks or map_s2t(tp.s)
    if at <= r._pos or at >= r._pos + r._lt then return end
    local function piece(pos, start, lt)
      local c = r._clone(false)
      c._cloned = nil
      c._pos, c._start, c._lt = pos, start, lt
      c._muted = r._muted
      c._li = r._li
      c._in_pl = pl
      return c
    end
    local left = piece(r._pos, r._start, at - r._pos)
    local right = piece(at, r._start + (at - r._pos), r._pos + r._lt - at)
    for i, x in ipairs(pl.regions) do if x == r then table.remove(pl.regions, i) break end end
    r._in_pl = nil
    pl.regions[#pl.regions+1] = left
    pl.regions[#pl.regions+1] = right
  end
  pl.remove_region = function(self, r)
     rec("playlist:remove_region")
     for i, x in ipairs(pl.regions) do if x == r then table.remove(pl.regions, i) r._in_pl = nil return end end
  end
  pl._get_state = function() local c = {} for i,v in ipairs(pl.regions) do c[i]=v end return c end
  pl._set_state = function(s) local c = {} for i,v in ipairs(s) do c[i]=v; v._in_pl = pl end pl.regions = c end
  return make_stateful(pl)
end

-- ---------- controllables ----------
-- AutomationControl::set_value: no history. RT_QUEUE models check_rt: the
-- value lands on the next dispatch tick.
PENDING_CONTROLS = {}
-- AUTOMATION: AutomationControl::writable() is false while the control's
-- automation state is Play (automation_control.cc:88 in 9.8), and set_value
-- then returns without doing anything and without an error (:127). In Touch
-- and Latch, playback overrides the value whenever the control is not being
-- touched (AutomationList::automation_playback, automation_list.h:91).
local AUTO = { Off=0, Write=1, Touch=2, Play=4, Latch=8 }

-- AutomationList (Evoral::ControlList), the parts the bridge uses, with the
-- behaviour measured in real 8.12 / 9.8 (LIVE_ARDOUR.md, 2026-10-04): points
-- are kept in audio time (a beat position is converted on the way in),
-- add(when, v, false, false) on a point already there replaces it, events()
-- iterates in time order, get_state / memento_command give a Command whose
-- undo / redo put the list's XML back.
local function mkalist(label)
  local al = { _ev = {} }
  local function sort() table.sort(al._ev, function(a, b) return a.s < b.s end) end
  local function snapshot()
    local copy = {}
    for i, e in ipairs(al._ev) do copy[i] = { s = e.s, v = e.v } end
    return copy
  end
  local function restore(snap)
    al._ev = {}
    for i, e in ipairs(snap) do al._ev[i] = { s = e.s, v = e.v } end
  end
  al.size = function() return #al._ev end
  al.interpolation = function() return label == "gain" and 4 or 1 end
  al.events = function()
    return { iter = function()
      local i = 0
      return function()
        i = i + 1
        local e = al._ev[i]
        if not e then return nil end
        return { when = setmetatable({ s = e.s }, { __index = { samples = function(self) return self.s end } }),
                 value = e.v }
      end
    end }
  end
  al.add = function(self, when, v, guards, initial)
    if ADD_FAILS_AFTER and #al._ev >= ADD_FAILS_AFTER then error("ControlList::add failed (mock)") end
    rec(label .. " alist add")
    local smp = when:samples()
    for _, e in ipairs(al._ev) do
      if e.s == smp then e.v = v return end
    end
    al._ev[#al._ev + 1] = { s = smp, v = v }
    sort()
  end
  al.clear_list = function() rec(label .. " alist clear_list") al._ev = {} end
  al.get_state = function() return snapshot() end
  al.memento_command = function(self, before, after)
    return { name = label .. " automation memento",
             undo = function() restore(before) end,
             redo = function() restore(after) end }
  end
  -- what a user's pencil click does (no guard points in the mock)
  al._user_add = function(smp, v) al._ev[#al._ev + 1] = { s = smp, v = v } sort() end
  al._points = function()
    local out = {}
    for i, e in ipairs(al._ev) do out[i] = { s = e.s, v = e.v } end
    return out
  end
  return al
end

local function mkcontrol(label, initial)
  local c = { _v = initial, _auto = AUTO.Off }
  c._al = mkalist(label)
  c.alist = function() return c._al end
  c.isnil = function() return false end
  c.set_automation_state = function(self, st) rec(label .. " automation_state=" .. tostring(st)) c._auto = st end
  c.get_value = function() return c._v end
  c.automation_state = function() return c._auto end
  c.set_value = function(self, v, gcd)
     if c._auto == AUTO.Play then
       rec(label .. " set IGNORED (automation Play)")
       return
     end
     rec(label .. " set")
     if RT_QUEUE then PENDING_CONTROLS[#PENDING_CONTROLS+1] = { c = c, v = v }
     else c._v = v end
  end
  return c
end
function flush_rt_queue()
  for _, p in ipairs(PENDING_CONTROLS) do p.c._v = p.v end
  PENDING_CONTROLS = {}
end

-- ---------- processors ----------
-- instrument=false: an effect (a delay after the synth). Processor names and
-- the instrument flag as real 8.12 / 9.8 report them (read live 2026-10-11:
-- Processor:display_name, PluginInsert:plugin(0):get_info():is_instrument()).
-- Instruments with parameters (2026-10-27): the synth create_saw_stack sets
-- up. Port names, ranges and defaults from mda-lv2's JX10.ttl as Debian
-- trixie / forky ship it (/usr/lib/lv2/mda.lv2/JX10.ttl, 24 control ports,
-- every one 0..1). Built as an effect-style insert (parameters, automation
-- controls, a Stateful) that is an instrument.
local mkfxproc   -- defined with the effects below
INSTRUMENT_SPECS = {
  ["http://drobilla.net/plugins/mda/JX10"] = { uri = "http://drobilla.net/plugins/mda/JX10",
    name = "MDA JX10", instrument = true, audio_in = 0, params = {
      { "OSC Mix", 0.0, 1.0, 1.0 },
      { "OSC Tune", 0.0, 1.0, 0.37 },
      { "OSC Fine", 0.0, 1.0, 0.25 },
      { "Glide", 0.0, 1.0, 0.3 },
      { "Gld Rate", 0.0, 1.0, 0.32 },
      { "Gld Bend", 0.0, 1.0, 0.5 },
      { "VCF Freq", 0.0, 1.0, 0.9 },
      { "VCF Reso", 0.0, 1.0, 0.6 },
      { "VCF Env", 0.0, 1.0, 0.12 },
      { "VCF LFO", 0.0, 1.0, 0.0 },
      { "VCF Vel", 0.0, 1.0, 0.5 },
      { "VCF Att", 0.0, 1.0, 0.9 },
      { "VCF Dec", 0.0, 1.0, 0.89 },
      { "VCF Sus", 0.0, 1.0, 0.9 },
      { "VCF Rel", 0.0, 1.0, 0.73 },
      { "ENV Att", 0.0, 1.0, 0.0 },
      { "ENV Dec", 0.0, 1.0, 0.5 },
      { "ENV Sus", 0.0, 1.0, 1.0 },
      { "ENV Rel", 0.0, 1.0, 0.71 },
      { "LFO Rate", 0.0, 1.0, 0.81 },
      { "Vibrato", 0.0, 1.0, 0.65 },
      { "Noise", 0.0, 1.0, 0.0 },
      { "Octave", 0.0, 1.0, 0.5 },
      { "Tuning", 0.0, 1.0, 0.5 },
  } },
}

local function mkproc(uri, instrument, pname)
  if INSTRUMENT_SPECS[uri] and mkfxproc then return mkfxproc(INSTRUMENT_SPECS[uri]) end
  local p
  local is_inst = instrument ~= false
  local nm = pname or PLUGIN_NAMES[uri] or uri
  p = { _uri = uri, _active = true, isnil=function() return false end }
  p.active = function() return p._active end
  p.display_name = function() return nm end
  p.to_plugininsert = function() return {
      isnil=function() return false end,
      write_immediate_event=function(self, t, size, buf)
          rec("program " .. tostring(buf and buf[2])) return true end,
      plugin=function() return { isnil=function() return false end,
                                 name=function() return nm end,
                                 get_info=function() return { is_instrument=function() return is_inst end,
                                     get_presets=function() return { iter=function()
                                         local i, ps = 0, UNFLAGGED[uri] or {}
                                         return function() i = i + 1 if ps[i] then return { label = ps[i] } end end
                                     end } end } end,
                                 unique_id=function() return uri end,
                                 preset_by_label=function(self, label)
                                    for _, l in ipairs(UNFLAGGED[uri] or {}) do
                                       if l == label then return { valid = true, label = label } end
                                    end
                                    return { valid = false } end,
                                 load_preset=function(self, pr) rec("load_preset " .. tostring(pr.label)) p._preset = pr return true end,
                                 last_preset=function() return p._preset or { valid = false } end } end } end
  p.to_insert = function() return p.to_plugininsert() end
  p.sameinstance = function(self, o) return o == p end
  return p
end


-- ---------- ports / IO (buses, 2026-10-21) ----------
-- What the bus handlers use, as live 8.12 and 9.8 have it (LIVE_ARDOUR.md
-- "Heavy drop"): Route:input () / output () -> IO; IO:n_ports ():n_audio (),
-- IO:audio (i) -> Port, IO:disconnect_all (nil); Port:name () ("Bass/audio_out 1"),
-- Port:connect (name) -> 0, Port:connected_to (name). Ports have no
-- get_connections in Lua. A MIDI track has no audio inputs. New tracks and
-- buses come up connected to the Master (auto-connect).
CONN = {}   -- output port name -> { [input port name] = true }
local function mkport(owner, dir, i)
  local p = { _owner = owner, _dir = dir, _i = i }
  p.name = function() return owner:name() .. "/audio_" .. dir .. " " .. (i + 1) end
  p.connect = function(self, other)
    rec("Port:connect " .. p.name() .. " -> " .. tostring(other))
    CONN[p.name()] = CONN[p.name()] or {}
    CONN[p.name()][other] = true
    return 0
  end
  p.connected_to = function(self, other)
    return (CONN[p.name()] or {})[other] == true
  end
  -- Port:connected (): anything connected to it, either direction
  p.connected = function()
    if next(CONN[p.name()] or {}) then return true end
    for _, ins in pairs(CONN) do if ins[p.name()] then return true end end
    return false
  end
  return p
end
local function mkio(owner, dir, n)
  local ports = {}
  for i = 0, n - 1 do ports[i] = mkport(owner, dir, i) end
  return {
    n_ports = function() return { n_audio = function() return n end } end,
    audio = function(self, i) return ports[i] end,
    disconnect_all = function(self, src)
      rec("IO:disconnect_all " .. owner:name() .. " " .. dir)
      for i = 0, n - 1 do CONN[ports[i].name()] = nil end
      return 0
    end,
    physically_connected = function() return true end,
    isnil = function() return false end,
    name = function() return owner:name() end,
  }
end
-- the input port names a route's outputs feed, by route name
function route_feeds(r)
  local out, seen = {}, {}
  local o = r:output()
  for i = 0, o:n_ports():n_audio() - 1 do
    for name in pairs(CONN[o:audio(i):name()] or {}) do
      local rn = name:match("^(.*)/[^/]*$")
      if rn and not seen[rn] then seen[rn] = true out[#out+1] = rn end
    end
  end
  table.sort(out)
  return out
end
local function connect_to_master(r)
  if not MASTER then return end
  local o, inp = r:output(), MASTER:input()
  for i = 0, o:n_ports():n_audio() - 1 do o:audio(i):connect(inp:audio(i % 2):name()) end
end

-- ---------- effect plugins with parameters (2026-10-21) ----------
-- STEM_MOCK_EFFECTS=1 installs the effects Stem's mixing tools look for, with
-- the parameter labels and ranges live 9.8 reported through get_plugins
-- (2026-10-21; calf-plugins 0.90.9, x42-plugins 20260908, Ardour's a-comp).
-- Only the parameters Stem sets or reads are listed. The binding shapes are
-- Ardour's: Processor:to_insert () -> PluginInsert; :plugin (0) -> Plugin;
-- Plugin:nth_parameter (n, ok) -> (cid, {_, found}); parameter_is_input,
-- parameter_label, get_parameter_descriptor (cid, pd) -> (_, {_, pd});
-- PluginInsert:to_automatable ():automation_control (Evoral.Parameter) ->
-- AutomationControl.
EFFECT_SPECS = {}
local ALL_EFFECTS = {
  { uri = "http://calf.sourceforge.net/plugins/Filter", name = "Calf Filter", params = {
      { "Frequency", 10, 20000, 2000, log=true },
      { "Resonance", 0.707, 32, 0.707 },
      { "Mode", 0, 12, 0, int=true },
      { "Inertia", 5, 100, 20, log=true },
      { "Bypass", 0, 1, 0, toggle=true },
      { "Input Gain", 0.015625, 64, 1 },
      { "Output Gain", 0.015625, 64, 1 },
  } },
  -- read live on 9.8, 2026-11-08 (the name's typo is Calf's)
  { uri = "http://calf.sourceforge.net/plugins/PsyClipper", name = "Calf Psychoachoustic Clipper", params = {
      { "Bypass", 0, 1, 0, toggle=true },
      { "Input Gain", 0.015625, 64, 1 },
      { "Output Gain", 0.015625, 64, 1 },
      { "Clip Level", 0.0625, 1, 1 },
      { "Hear Difference", 0, 1, 0, toggle=true },
      { "Adaptive Distortion", 0, 1, 0.5 },
      { "Iterations", 0, 20, 10, int=true },
      { "Auto-level", 0, 1, 1, toggle=true },
  } },
  { uri = "http://calf.sourceforge.net/plugins/Saturator", name = "Calf Saturator", params = {
      { "Bypass", 0, 1, 0, toggle=true },
      { "Input Gain", 0.015625, 64, 1 },
      { "Output Gain", 0.015625, 64, 1 },
      { "Mix", 0, 1, 1 },
      { "Saturation", 0.1, 10, 5 },
      { "Blend", -10, 10, 10 },
      { "Lowpass", 10, 20000, 20000, log=true },
      { "Highpass", 10, 20000, 10, log=true },
      { "Lowpass", 10, 20000, 20000, log=true },
      { "Highpass", 10, 20000, 10, log=true },
      { "Tone", 80, 8000, 2000, log=true },
      { "Amount", 0.0625, 16, 1 },
      { "Gradient", 0.1, 10, 1, log=true },
      { "Activate Pre", 0, 1, 0, toggle=true },
      { "Activate Post", 0, 1, 0, toggle=true },
  } },
  { uri = "urn:ardour:a-eq", name = "ACE EQ", params = {   -- read live on 8.12, 2026-10-24
      { "Frequency L", 20, 20000, 160, log=true }, { "Gain L", -20, 20, 0 },
      { "Frequency 1", 20, 20000, 300, log=true }, { "Gain 1", -20, 20, 0 },
      { "Bandwidth 1", 0.1, 4, 1, log=true },
      { "Frequency 2", 20, 20000, 1000, log=true }, { "Gain 2", -20, 20, 0 },
      { "Bandwidth 2", 0.1, 4, 1, log=true },
      { "Frequency 3", 20, 20000, 2500, log=true }, { "Gain 3", -20, 20, 0 },
      { "Bandwidth 3", 0.1, 4, 1, log=true },
      { "Frequency 4", 20, 20000, 6000, log=true }, { "Gain 4", -20, 20, 0 },
      { "Bandwidth 4", 0.1, 4, 1, log=true },
      { "Frequency H", 20, 20000, 9000, log=true }, { "Gain H", -20, 20, 0 },
      { "Master Gain", -20, 20, 0 },
      { "Filter L", 0, 1, 1, toggle=true, int=true }, { "Filter 1", 0, 1, 1, toggle=true, int=true },
      { "Filter 2", 0, 1, 1, toggle=true, int=true }, { "Filter 3", 0, 1, 1, toggle=true, int=true },
      { "Filter 4", 0, 1, 1, toggle=true, int=true }, { "Filter H", 0, 1, 1, toggle=true, int=true },
      { "Enable", 0, 1, 1, toggle=true, int=true },
  } },
  { uri = "urn:ardour:a-comp#stereo", name = "ACE Compressor (stereo)", params = {
      { "Attack", 0.1, 100, 10 },
      { "Release", 1, 2000, 80 },
      { "Knee", 0, 8, 0 },
      { "Ratio", 1, 20, 4, log=true },
      { "Threshold", -60, 0, 0 },
      { "Makeup", 0, 30, 0 },
      { "Sidechain", 0, 1, 0, toggle=true, int=true },
      { "Enable", 0, 1, 1, toggle=true, int=true },
  } },
  { uri = "http://gareus.org/oss/lv2/balance", name = "Stereo Balance Control", params = {
      { "Trim/Gain [dB]", -20, 20, 0 },
      { "Phase Invert Left", 0, 1, 0, toggle=true },
      { "Phase Invert Right", 0, 1, 0, toggle=true },
      { "Balance L/R", -1, 1, 0 },
      { "Gain Mode", 0, 2, 0, int=true },
      { "Delay Left [samples]", 0, 2000, 0, int=true },
      { "Delay Right [samples]", 0, 2000, 0, int=true },
      { "Channel Assignment", 0, 4, 0, int=true },
  } },
  { uri = "http://gareus.org/oss/lv2/dpl#stereo", name = "x42-dpl - Digital Peak Limiter Stereo", params = {
      { "Enable", 0, 1, 1, toggle=true, int=true },
      { "Input Gain", -10, 30, 0 },
      { "Threshold", -10, 0, -1 },
      { "Release Time", 0.001, 1, 0.01, log=true },
      { "True Peak", 0, 1, 0, toggle=true, int=true },
  } },
  -- four audio inputs: in_l/in_r (carrier), sidechain/sidechain2 (modulator),
  -- the last two not flagged as side-chain pins (calf-plugins 0.90.9, read
  -- live 2026-10-22), so Ardour leaves them unmapped until Stem maps them
  { uri = "http://calf.sourceforge.net/plugins/Vocoder", name = "Calf Vocoder", audio_in = 4, params = {
      { "Bypass", 0, 1, 0, toggle=true },
      { "Carrier In", 0.015625, 64, 1 },
      { "Modulator In", 0.015625, 64, 1 },
      { "Out", 0.015625, 64, 1 },
      { "Carrier", 0, 16, 0 },
      { "Modulator", 0, 16, 0 },
      { "Processed", 1.5849e-05, 16, 1 },
      { "Isolation", 2, 9, 4 },
      { "Bands", 0, 4, 2, int=true },
      { "High-Q", 0, 1, 0, toggle=true },
      { "Attack", 0.1, 500, 5, log=true },
      { "Release", 0.1, 5000, 50, log=true },
  } },
  { uri = "http://zynaddsubfx.sourceforge.net/fx#Distortion", name = "ZynDistortion", params = {
      { "L/R Cross", 0, 127, 35, int=true },
      { "Drive", 0, 127, 56, int=true },
      { "Level", 0, 127, 70, int=true },
      { "Type", 0, 13, 0, int=true },
      { "Negate", 0, 1, 0, toggle=true, int=true },
      { "Low-Pass Filter", 0, 127, 96, int=true },
      { "High-Pass Filter", 0, 127, 0, int=true },
      { "Stereo", 0, 1, 0, toggle=true, int=true },
      { "Pre-Filtering", 0, 1, 0, toggle=true, int=true },
  } },
}
EFFECT_BY_URI = {}
if env("STEM_MOCK_EFFECTS") == "1" then
  for _, spec in ipairs(ALL_EFFECTS) do
    EFFECT_SPECS[#EFFECT_SPECS+1] = spec
    EFFECT_BY_URI[spec.uri] = spec
    INSTALLED[#INSTALLED+1] = { unique_id = spec.uri, name = spec.name, creator = "mock",
        category = "Plugin", type = 1, isnil = function() return false end,
        is_instrument = function() return false end,
        get_presets = function() return { iter = function() return function() return nil end end } end }
  end
end

mkfxproc = function(spec)
  local p = { _uri = spec.uri, _active = true, _effect = not spec.instrument, _params = {} }
  for i, d in ipairs(spec.params) do
    local cid = i * 2 + 1   -- port ids skip the audio ports, as real LV2s do
    p._params[i] = { label = d[1], cid = cid, lower = d[2], upper = d[3], normal = d[4],
                     logarithmic = d.log or false, toggled = d.toggle or false,
                     integer_step = d.int or false, ctrl = mkcontrol(spec.name .. ":" .. d[1], d[4]) }
  end
  local function by_cid(cid) for _, q in ipairs(p._params) do if q.cid == cid then return q end end end
  local pl = { isnil = function() return false end,
    name = function() return spec.name end,
    unique_id = function() return spec.uri end,
    get_info = function() return { is_instrument = function() return spec.instrument == true end } end,
    last_preset = function() return { valid = false } end,
    preset_by_label = function() return { valid = false } end,
    load_preset = function() return false end,
    nth_parameter = function(self, n, ok)
      local q = p._params[n + 1]
      if not q then return 0, { n, false } end
      return q.cid, { n, true }
    end,
    parameter_is_input = function(self, cid) return by_cid(cid) ~= nil end,
    parameter_label = function(self, cid) return by_cid(cid).label end,
    get_parameter_descriptor = function(self, cid, pd)
      local q = by_cid(cid)
      return 0, { cid, { lower = q.lower, upper = q.upper, normal = q.normal,
                         logarithmic = q.logarithmic, toggled = q.toggled,
                         integer_step = q.integer_step, enumeration = false } }
    end }
  local INVALID = 4294967295
  local pin_map = {}   -- plugin input pin -> buffer index
  local pi = { isnil = function() return false end,
    plugin = function() return pl end,
    write_immediate_event = function(self, t, size, buf)
        rec("program " .. tostring(buf and buf[2])) return true end,
    -- what live 8.12/9.8 have for a 4-input plugin (2026-10-22): the
    -- channels the route delivers at the plugin, its side-chain IO
    -- (Route:add_sidechain), and a ChanMapping per instance; set_input_map
    -- quietly ignores a pin mapped to a buffer that does not exist
    input_streams = function()
      local n = p._route and p._route._channels() or 2
      return { n_audio = function() return n end }
    end,
    sidechain_input = function() return p._sc or nilptr() end,
    input_map = function(self, inst)
      local m = {}
      for k, v in pairs(pin_map) do m[k] = v end
      return { get = function(_, dt, i) return m[i] or INVALID end,
               set = function(_, dt, i, b) m[i] = b end, _m = m }
    end,
    set_input_map = function(self, inst, cm)
      rec("PluginInsert:set_input_map")
      local n = (p._route and p._route._channels() or 2)
                + (p._sc and p._sc:n_ports():n_audio() or 0)
      for k, v in pairs(cm._m) do
        if v ~= INVALID and v >= n then return end
      end
      pin_map = cm._m
    end,
    to_automatable = function() return {
      automation_control = function(self, param, create)
        local q = by_cid(param.cid)
        return q and q.ctrl or nilptr()
      end } end }
  p.isnil = function() return false end
  p.active = function() return p._active end
  p.display_name = function() return spec.name end
  p.to_insert = function() return pi end
  p.to_plugininsert = function() return pi end
  p.sameinstance = function(self, o) return o == p end
  p._init_map = function(nch)
    for i = 0, math.min(nch, spec.audio_in or 2) - 1 do pin_map[i] = i end
  end
  make_stateful(p)
  -- live 8.12/9.8 (2026-10-24): a Processor has no id () of its own, only
  -- through to_stateful (), and it does have name (); keep the mock honest
  p.id = nil
  p.name = function() return spec.name end
  return p
end

-- ---------- routes / tracks ----------
local function mkroute(name, kind, instrument_uri, no_panner, strict_io)
  local midi_track
  local route
  local is_bus = (kind == "bus" or kind == "master")
  local pl = mkplaylist()
  local gain = mkcontrol("gain", 1.0)
  local mute = mkcontrol("mute", 0)
  -- A route whose output is one channel has no panner, and
  -- pan_azimuth_control() returns a null shared_ptr (measured live on 8.12
  -- and 9.8, 2026-10-09: a 1-in/1-out audio track).
  local pan = (not no_panner) and mkcontrol("pan", 0.5) or nil
  local solo = mkcontrol("solo", 0)
  local fx = {}   -- effects after the instrument (USER.add_effect)
  -- aux sends (InternalSend), in chain order; s._pre: before the Fader
  local sends = {}
  local amp = { isnil = function() return false end,
                display_name = function() return "Fader" end }
  amp.sameinstance = function(self, o) return o == amp end
  local inst = instrument_uri and mkproc(instrument_uri, UNFLAGGED[instrument_uri] == nil) or nil
  local strict = (kind == "midi") and strict_io ~= false
  midi_track = { isnil=function() return kind~="midi" end, playlist=function() return pl end }
  route = {
    name=function() return name end,
    muted=function() return mute._v ~= 0 end,
    soloed=function() return solo._v ~= 0 end,
    solo_control=function() return solo end,
    gain_control=function() return gain end,
    pan_azimuth_control=function() return pan or nilptr() end,
    mute_control=function() return mute end,
    -- Ardour goes by the instrument flag: an unflagged one (drumkv1 without
    -- lv2-dev) is not "the instrument" (live 2026-10-21)
    the_instrument=function() if inst and not UNFLAGGED[inst._uri] then return inst end return nilptr() end,
    isnil=function() return false end,
    to_track=function() if is_bus then return nilptr() end return route end,
    is_master=function() return kind == "master" end,
    is_monitor=function() return false end,
    input=function() return route._in end,
    output=function() return route._out end,
    to_midi_track=function() return midi_track end,
    playlist=function() return pl end,
    active=function() return true end,
    -- an effect (Processor:_effect) goes after the plugins already there
    -- (index -1, as the bridge's add_effect asks); an instrument replaces the slot
    add_processor_by_index=function(self, p, idx, err, act)
       rec("add_processor")
       if p._effect then
         fx[#fx+1] = p
         p._route = route
         if p._init_map then p._init_map(route._channels()) end
       else inst = p end
       return 0 end,
    -- Route::add_sidechain (proc): a one-port side-chain IO named like live
    -- ("SC Carrier/Calf Vocoder 1/audio_in 1")
    add_sidechain=function(self, p)
       rec("Route:add_sidechain")
       if not p._effect then return false end
       local owner = { name = function() return "SC " .. name .. "/" .. p.display_name() .. " 1" end }
       p._sc = mkio(owner, "in", 1)
       return true end,
    remove_sidechain=function(self, p)
       rec("Route:remove_sidechain")
       if not p._sc then return false end
       p._sc = nil
       return true end,
    remove_processor=function(self, p, err, lock)
       rec("remove_processor")
       if inst == p then inst = nil return 0 end
       for i, f in ipairs(fx) do if f == p then table.remove(fx, i) return 0 end end
       for i, s in ipairs(sends) do if s == p then table.remove(sends, i) return 0 end end
       return -1 end,
    -- live 8.12/9.8 (2026-10-25): Route:amp () is the Fader processor;
    -- nth_processor lists the chain (Recorder, latcomp, Player, TriggerBox,
    -- Polarity, plugins, [pre sends], Fader, [post sends], Meter, main outs);
    -- nth_send lists the sends only, nth_plugin the plugins only
    amp=function() return amp end,
    nth_send=function(self, n) return sends[n + 1] or nilptr() end,
    nth_processor=function(self, n)
       local chain = {}
       if inst then chain[#chain+1] = inst end
       for _, f in ipairs(fx) do chain[#chain+1] = f end
       for _, s in ipairs(sends) do if s._pre then chain[#chain+1] = s end end
       chain[#chain+1] = amp
       for _, s in ipairs(sends) do if not s._pre then chain[#chain+1] = s end end
       return chain[n + 1] or nilptr()
    end,
    -- Route::add_aux_send: a second send to the same target is not made;
    -- a new InternalSend's gain is 0.0 (-inf), measured live
    _add_send=function(self, dest, pre)
       for _, s in ipairs(sends) do if s._dest == dest then return 0 end end
       if SEND_ADD_FAILS then return -1 end
       local gain = mkcontrol("send " .. dest:name(), 0.0)
       local s = { _dest = dest, _pre = pre, _gain = gain }
       s.isnil = function() return false end
       s.display_name = function() return dest:name() end
       s.name = function() return dest:name() end
       s.active = function() return true end
       s.sameinstance = function(_, o) return o == s end
       s.gain_control = function() return gain end
       s.to_send = function() return s end
       s.to_internalsend = function() return { isnil = function() return false end,
                                               target_route = function() return dest end } end
       sends[#sends+1] = s
       rec("add_aux_send " .. name .. " -> " .. dest:name() .. (pre and " pre" or " post"))
       return 0
    end,
    _drop_sends_to=function(self, dest)
       for i = #sends, 1, -1 do if sends[i]._dest == dest then table.remove(sends, i) end end
    end,
    _sends=function() return sends end,
    replace_processor=function(self, old, new, err)
       rec("replace_processor") if inst == old then inst = new return 0 end return -1 end,
    -- Route::nth_plugin(n): the n-th plugin insert in the chain, null past the end
    nth_plugin=function(self, n)
       local chain = {}
       if inst then chain[#chain+1] = inst end
       for _, f in ipairs(fx) do chain[#chain+1] = f end
       return chain[n + 1] or nilptr()
    end,
    -- Track::bounce_range (start, end, itt, endpoint, include_endpoint, name,
    -- prefix_track_name), bound in 8.12 and 9.8. Session::write_one_track
    -- (session.cc:6188 in 8.12): with no endpoint a MIDI track bounces its
    -- MIDI playlist into a new source and returns an UNPLACED whole-file
    -- region of end - start samples, even when the range holds no events.
    -- It writes no undo step. Measured live on 8.12 (2026-10-09): an empty
    -- track bounced over 16 beats gave a 30720-tick beat-time MIDI region,
    -- and its clone landed on the playlist transparent (opaque=false).
    bounce_range=function(self, s, e, itt, endpoint, include, sname, prefix)
       rec(string.format("Track:bounce_range %d..%d endpoint=%s name=%s", s, e,
           (endpoint and endpoint.isnil and endpoint:isnil()) and "none" or "set", tostring(sname)))
       if BOUNCE_FAILS or e <= s then return nilptr() end
       local len = e - s
       if BOUNCE_SHORT then len = len - math.floor(SR / 2) end  -- one beat at 120
       local w = mkregion(len, 0, 0)
       -- the bounce carries what the playlist plays in [s, e): live 8.12
       -- (2026-10-17), a bounce of [0, 4 beats) on a track whose only region
       -- starts at beat 16 came back empty
       local s_t, e_t = map_s2t(s), map_s2t(e)
       for _, x in ipairs(pl.regions) do
         for _, n in ipairs(x._model.notes) do
           local abs = x._pos + (n:time():to_ticks() - (x._start or 0))
           -- only what the region shows, moved to the bounce's own start
           local inwin = n:time():to_ticks() >= (x._start or 0) and n:time():to_ticks() < (x._start or 0) + x._lt
           if inwin and abs >= s_t and abs < e_t then
             w._model.notes[#w._model.notes+1] = mknote(n:channel(), mkbeats_ticks(abs - s_t), n:length(), n:note(), n:velocity())
           end
         end
       end
       w._opaque = false
       w._whole_file = true
       return w
    end,
    _kind = kind, _pl = pl, _gain = gain, _mute = mute, _pan = pan, _solo = solo, _fx = fx,
  }
  route._get_state = function() return {} end
  route._set_state = function() end
  route._instrument = function() return inst or nilptr() end
  -- audio channels at the end of the chain: the instrument's (2) on a MIDI
  -- track, else the track's inputs
  route._channels = function()
    if kind == "midi" then return inst and 2 or 0 end
    return route._in:n_ports():n_audio()
  end
  make_stateful(route)
  route._in = mkio(route, "in", (kind == "midi") and 0 or 2)
  -- strict I/O: an unflagged instrument (audio inputs) on a MIDI track gets
  -- as many audio outputs as the track has audio inputs: none
  local function silent() return strict and inst ~= nil and UNFLAGGED[inst._uri] ~= nil end
  route._out = mkio(route, "out", silent() and 0 or ((kind == "audio" and no_panner) and 1 or 2))
  if kind ~= "master" and not silent() then connect_to_master(route) end
  route.strict_io = function() return strict end
  route.set_strict_io = function(self, b)
    rec("set_strict_io " .. tostring(b))
    strict = b
    if not silent() and route._out:n_ports():n_audio() == 0 then
      route._out = mkio(route, "out", 2)
      connect_to_master(route)
    end
  end
  return route
end
-- The Master is a route like the others (Session:get_routes lists it, as in
-- real Ardour) with no track behind it; mock_state_json reports it apart.
MASTER = mkroute("Master", "master")
ROUTES = { MASTER, mkroute("Chords","midi"), mkroute("Drums","midi") }
local function remove_route(r)
  for i, x in ipairs(ROUTES) do
    if x == r then
      table.remove(ROUTES, i)
      -- Session::remove_routes drops every aux send to the removed route
      for _, o in ipairs(ROUTES) do o:_drop_sends_to(r) end
      -- Ardour drops every connection to and from a removed route's ports
      local o = r:output()
      for k = 0, o:n_ports():n_audio() - 1 do CONN[o:audio(k):name()] = nil end
      local prefix = r:name() .. "/"
      for _, set in pairs(CONN) do
        for n in pairs(set) do if n:sub(1, #prefix) == prefix then set[n] = nil end end
      end
      return true
    end
  end
  return false
end

-- ---------- Locations ----------
MARKS = {}
-- kind: "mark" (default), "range" (a range marker), "session" (the session
-- range 9.8 lists from the start), "xrun"
local function mklocation(name, pos, kind, end_pos)
  local l
  kind = kind or "mark"
  l = { _name = name, _pos = pos, _kind = kind, _end_pos = end_pos }
  l.is_mark = function() return kind == "mark" or kind == "xrun" end
  l.is_range_marker = function() return kind == "range" end
  l.is_session_range = function() return kind == "session" end
  l.is_xrun = function() return kind == "xrun" end
  l.start = function() return mktpos(l._pos) end
  l._end = function() return mktpos(l._end_pos or l._pos) end
  l.name = function() return l._name end
  l.set_name = function(self, n) rec("marker renamed: "..n) l._name = n end
  -- Location::set (start, end): a mark's end follows its start
  l.set = function(self, s, e)
    rec("Location:set " .. l._name)
    l._pos = s:samples()
    if kind == "range" then l._end_pos = e:samples() end
  end
  make_stateful(l)
  -- Measured live (8.12 and 9.8, 2026-10-17): Location:id () reads back as
  -- garbage, 0 or a value another marker also has, so it tells nothing apart.
  local junk = { to_s = function() return "0" end }
  l.id = function() return junk end
  return l
end
local locations = {
  list = function() return mklist(MARKS) end,
  remove = function(self, l)
     rec("locations:remove")
     for i, x in ipairs(MARKS) do if x == l then table.remove(MARKS, i) return end end
  end,
}
local function marks_snapshot() local c = {} for i,v in ipairs(MARKS) do c[i]=v end return c end
-- editor_ops.cc:1972 add_location_mark_with_flag: silent no-op if a mark is
-- already there; otherwise begin "add marker", add, MementoCommand, commit.
local function add_location_mark(pos_samples)
  for _, l in ipairs(MARKS) do if l._pos == pos_samples then return end end
  local name = "mark" .. (#MARKS + 1)
  hist_begin("add marker", "ARDOUR_BEGIN:")
  local before = marks_snapshot()
  MARKS[#MARKS+1] = mklocation(name, pos_samples)
  local after = marks_snapshot()
  hist_commit({ name = "MementoCommand<Locations>",
                undo = function() MARKS = {} for i,v in ipairs(before) do MARKS[i]=v end end,
                redo = function() MARKS = {} for i,v in ipairs(after) do MARKS[i]=v end end },
              "ARDOUR_COMMIT")
end

-- ---------- Session ----------
MOCK_SESSION_DIR = (os.getenv("HOME") or "/tmp") .. "/session/"
Session = {
  name=function() return "MockSession" end,
  nominal_sample_rate=function() return SR end,
  sample_rate=function() return SR end,
  transport_sample=function() return 0 end,
  transport_rolling=function() return false end,
  get_routes=function() return mklist(ROUTES) end,
  -- Session::add_internal_sends -> add_internal_send: no send from or to a
  -- singleton (the Master), none from a route to itself (session.cc)
  add_internal_sends=function(self, dest, placement, rl)
     rec("add_internal_sends -> " .. dest:name())
     for r in rl:iter() do
       if r ~= dest and not r:is_master() and not dest:is_master() then
         r:_add_send(dest, placement == ARDOUR.Placement.PreFader)
       end
     end
  end,
  route_by_name=function(self, n) for _, r in ipairs(ROUTES) do if r:name()==n then return r end end return nilptr() end,
  remove_route=function(self,r) rec("remove_route") remove_route(r) end,
  request_locate=function() rec("request_locate") end,
  request_roll=function() rec("request_roll") end,
  request_stop=function() rec("request_stop") end,
  goto_start=function() rec("goto_start") end,
  -- Session::save_state (snapshot, pending, switch_to_snapshot, ...) -> int,
  -- 0 on success. Writes <snapshot or current>.ardour into Session:path ()
  -- (with a trailing slash, as live). The undo history is NOT touched: a save
  -- leaves Ardour's undo stack as it was (live 2026-10-28, 8.12 + 9.8).
  -- STEM_MOCK_SAVE_FAILS: returns -1; STEM_MOCK_SAVE_NO_FILE: returns 0 but
  -- writes nothing.
  save_state=function(self, snap, pending, switch)
     snap = (snap ~= nil and snap ~= "") and snap or "MockSession"
     rec("save_state " .. snap .. (switch and " switch" or ""))
     if os.getenv("STEM_MOCK_SAVE_FAILS") then return -1 end
     if os.getenv("STEM_MOCK_SAVE_NO_FILE") then return 0 end
     os.execute("mkdir -p '" .. MOCK_SESSION_DIR .. "'")
     local f = assert(io.open(MOCK_SESSION_DIR .. snap .. ".ardour", "w"))
     f:write("<Session name=\"MockSession\" snapshot=\"" .. snap .. "\"/>\n")
     f:close()
     return 0
  end,
  path=function() return MOCK_SESSION_DIR end,
  snap_name=function() return "MockSession" end,
  begin_reversible_command=function(self,n) hist_begin(n, "BEGIN:") end,
  commit_reversible_command=function(self, cmd) hist_commit(cmd, "COMMIT") end,
  abort_reversible_command=function() hist_abort("ABORT") end,
  abort_empty_reversible_command=function()
     rec("ABORT_EMPTY")
     if not HISTORY.cur or #HISTORY.cur.cmds == 0 then HISTORY.cur = nil return true end
     return false
  end,
  -- A BOOLEAN, not a count (session.h: `bool collected_undo_commands () const`).
  -- Measured in real Ardour 8.12 and 9.8: false with nothing open or an open
  -- but empty command, true once the open command holds a change.
  collected_undo_commands=function() return HISTORY.cur ~= nil and #HISTORY.cur.cmds > 0 end,
  add_command=function(self, cmd) hist_add(cmd) end,
  add_stateful_diff_command=function(self, obj)
     rec("add_stateful_diff_command")
     local cmd = stateful_diff(obj)
     hist_add(cmd)
     return cmd.lua
  end,
  engine=function() return {running=function() return true end,
        current_backend_name=function() return "Dummy" end, get_dsp_load=function() return 3.2 end} end,
  master_out=function() return MASTER end,
  locations=function() return locations end,
  -- Session::new_audio_route (in, out, route_group, how_many, name_template,
  -- flags, order): a bus with AudioBus. The route-group argument has the same
  -- 8.x / 9.x shapes as new_midi_track's (live 2026-10-20 on 9.8: a bare nil
  -- segfaults); a bus comes up connected to the Master.
  new_audio_route=function(self, ci, co, grp, howmany, name, flags, order)
     if ARDOUR_MAJOR == "9" and grp == nil then
        error("SIMULATED CRASH: Ardour 9 segfaults on a nil shared_ptr<RouteGroup> in new_audio_route")
     end
     if ARDOUR_MAJOR ~= "9" and grp ~= nil then
        error("new_audio_route: argument 3 must be RouteGroup* (nil) on Ardour 8")
     end
     rec(string.format("new_audio_route name=%s in=%s out=%s flags=%s", tostring(name),
         tostring(ci), tostring(co), tostring(flags)))
     local b = mkroute(name, "bus")
     ROUTES[#ROUTES+1] = b
     return mklist({b})
  end,
  new_midi_track=function(self, ci, co, strict, inst, pset, grp, howmany, name, order, mode, autoconn)
     -- The route-group parameter is RouteGroup* in 8.x (nil = no group) and
     -- shared_ptr<RouteGroup> in 9.x, where a bare nil made real Ardour 9.8
     -- segfault ("segfault at 0 ... in libardour.so"). A mock cannot crash the
     -- host, so it raises instead; 9.x wants ARDOUR.RouteGroup ().
     if ARDOUR_MAJOR == "9" and grp == nil then
        error("SIMULATED CRASH: Ardour 9 segfaults on a nil shared_ptr<RouteGroup> in new_midi_track")
     end
     if ARDOUR_MAJOR ~= "9" and grp ~= nil then
        error("new_midi_track: argument 6 must be RouteGroup* (nil) on Ardour 8")
     end
     rec(string.format("new_midi_track name=%s howmany=%s strict=%s",
         tostring(name), tostring(howmany), tostring(strict)))
     local uri = (inst ~= nil and not inst:isnil()) and inst.unique_id or nil
     -- STEM_MOCK_FORCE_STRICT_IO: a build that keeps strict I/O whatever it is asked
     if env("STEM_MOCK_FORCE_STRICT_IO") == "1" then strict = true end
     local t = mkroute(name,"midi",uri,nil,strict)
     ROUTES[#ROUTES+1] = t
     return mklist({t})
  end,
}

-- ---------- Editor ----------
Editor = {
  access_action=function() rec("access_action") end,
  undo=function(self,n) rec("Editor:undo("..n..")") editor_undo(n) end,
  redo=function(self,n) rec("Editor:redo("..n..")") editor_redo(n) end,
  rtav_from_route=function(self,r)
     return { to_timeaxisview=function()
         local tav = {}
         if EDITOR_HAS_MIDI_TAV then
            tav.to_midi_time_axis_view=function()
               return { add_region=function(self,pos,len,commit)
                   -- the length is what the tempo read decides; the tempo
                   -- regression test asserts on exactly this number
                   rec("MidiTimeAxisView:add_region len="..tostring(len.s))
                   -- midi_time_axis.cc:1677: begin (if commit), clear_changes,
                   -- add_region, StatefulDiffCommand(playlist), commit
                   local pl = r._pl
                   if commit then hist_begin("create region", "ARDOUR_BEGIN:") end
                   pl.to_stateful().clear_changes()
                   -- the region starts at pos (midi_time_axis.cc add_region
                   -- places it there; live 9.8, 2026-10-17)
                   local p = pos and (pos.ticks or map_s2t(pos.s)) or 0
                   pl:add_region(mkregion(len.s, p))
                   hist_add(stateful_diff(pl))
                   if commit then hist_commit(nil, "ARDOUR_COMMIT") end
               end }
            end
         end
         return tav
     end }
  end,
  mouse_add_new_marker=function(self,pos,flags,cue)
     if MARKER_FAILS then
        -- what the OLD bridge hit on every single call: a nil method. The
        -- point of the test is what state Ardour is left in when this throws.
        -- Real Lua errors carry "file:line:" and often a traceback, i.e. they
        -- contain NEWLINES and TABS. That is precisely what broke the old
        -- string.format("%q") encoder, so the mock reproduces it faithfully.
        error("attempt to call a nil value (method 'mouse_add_new_marker')\n"
              .. "stack traceback:\n\t[C]: in ?")
     end
     rec("mouse_add_new_marker")
     add_location_mark(pos:samples())
  end,
  -- Measured live (8.12 and 9.8): a missing file raises nothing from Lua and
  -- creates no track (Ardour reports it in its own GUI log).
  do_import=function(self, files, ...)
      rec("do_import")
      local path = files and files._items and files._items[1]
      local f = path and io.open(path, "rb")
      if not f then rec("do_import: no such file") return end
      f:close()
      ROUTES[#ROUTES+1]=mkroute("imported.wav","audio")
  end,
}
Editor.add_location_mark = Editor.mouse_add_new_marker
if NO_EDITOR then Editor = nil end

-- ---------- ARDOUR / misc ----------
local AUDIBLE = { ["http://gareus.org/oss/lv2/gmsynth"] = true,
                  ["https://community.ardour.org/node/7596"] = true,
                  ["http://drumkv1.sourceforge.net/lv2"] = true }
ARDOUR = {
  -- ARDOUR.revision as the Debian packages report it (live: "8.12.0~ds-1",
  -- "9.8.0~ds-1"); STEM_MOCK_REVISION overrides it
  revision = env("STEM_MOCK_REVISION") or (ARDOUR_MAJOR == "9" and "9.8.0~ds-1" or "8.12.0~ds-1"),
  DSP = { accurate_coefficient_to_dB=function(c)
              if c <= 0 then return -math.huge end
              return 20 * math.log(c, 10) end,
          dB_to_coefficient=function(d) return 10 ^ (d / 20) end },
  ChanCount=function() return {} end, DataType=function() return {} end,
  PluginInfo=function() return nilptr() end,
  -- 9.x: ARDOUR.RouteGroup () is the bound nil-shared_ptr constructor (9.8's
  -- share/scripts/add_audio_track.lua passes it). 8.x: not callable
  -- ("attempt to call a table value (field 'RouteGroup')", measured on 8.12).
  RouteGroup=(ARDOUR_MAJOR == "9")
      and setmetatable({}, {__call=function() return nilptr() end})
      or {},
  Track=function() return nilptr() end,
  InterThreadInfo=(not NO_BOUNCE) and function() return {} end or nil,
  PluginType={ LV2=1, name=function(t,short) return "LV2" end },
  PresentationInfo={ max_order=4294967295, Flag={ AudioTrack=1, MidiTrack=2, AudioBus=4 } },
  TrackMode={ Normal=0 },
  Placement={ PreFader=0, PostFader=1 },
  RouteListPtr=function()
    local items = {}
    return { push_back=function(self, r) items[#items+1] = r end,
             size=function() return #items end,
             iter=function() return mklist(items):iter() end }
  end,
  TransportRequestSource={ TRS_UI=0 },
  LocateTransportDisposition={ MustRoll=0, MustStop=1 },
  AutoState=AUTO,
  -- RegionFactory::create (region, announce, fork) as bound (luabindings.cc:
  -- 3154 in 8.12, :3286 in 9.8). fork=false: the copy shares the MIDI source.
  RegionFactory={ clone_region=function(r, announce, fork) rec("clone_region fork=" .. tostring(fork)) return r._clone(fork) end },
  LocationFlags={ IsMark=1 },
  SrcQuality={SrcBest=0}, MidiTrackNameSource={SMFFileAndTrackName=0},
  MidiTempoMapDisposition={SMFTempoIgnore=0},
  RawMidiParser=function()
      local bytes = {}
      return { process_byte=function(self, b) bytes[#bytes+1] = b return #bytes == 2 end,
               buffer_size=function() return #bytes end,
               midi_buffer=function() return bytes end } end,
  LuaAPI = {
    list_plugins=function() return mklist(INSTALLED) end,
    new_plugin_info=function(uri, t)
        for _, i in ipairs(INSTALLED) do if i.unique_id == uri then return i end end
        return nilptr() end,
    new_plugin=function(sess, uri, t, preset)
        if AUDIBLE[uri] or INSTRUMENT_SPECS[uri] then return mkproc(uri, UNFLAGGED[uri] == nil) end
        if EFFECT_BY_URI[uri] then return mkfxproc(EFFECT_BY_URI[uri]) end
        return nilptr() end,
    new_noteptr=function(ch, st, len, pitch, vel) return mknote(ch, st, len, pitch, vel) end,
    note_list=function(mm) return mklist(mm.notes) end,
    -- ensure_midi_region / set_session_tempo / import_audio_file are ABSENT
    -- unless STEM_MOCK_FORK=1. That absence IS stock Ardour 8.12 and 9.8:
    -- the whole ARDOUR.LuaAPI namespace was dumped in both trees during the
    -- audit and neither carries them. See BRIDGE_AUDIT.md.
  },
}

if HAVE_FORK then
  -- the shapes of the ardour-patches PR (ardour-patches/ardour-lua-api.patch):
  -- each commits its own reversible command.
  ARDOUR.LuaAPI.ensure_midi_region = function(sess, mt, beats)
      rec("fork:ensure_midi_region")
      local pl = mt:playlist()
      local r = mkregion(nil, 0, 0, math.floor(beats * 1920 + 0.5))
      hist_begin("create MIDI region", "ARDOUR_BEGIN:")
      pl.to_stateful().clear_changes()
      pl:add_region(r)
      hist_add(stateful_diff(pl))
      hist_commit(nil, "ARDOUR_COMMIT")
      return r
  end
  ARDOUR.LuaAPI.set_session_tempo = function(sess, bpm)
      rec("fork:set_session_tempo="..bpm)
      local before = BPM
      hist_begin("Set Tempo", "ARDOUR_BEGIN:")
      retime(function() BPM = bpm end)
      hist_commit({ name = "TempoCommand",
                    undo = function() BPM = before end,
                    redo = function() BPM = bpm end }, "ARDOUR_COMMIT")
      return true
  end
  ARDOUR.LuaAPI.import_audio_file = function(sess, path, pos)
      rec("fork:import_audio_file")
      ROUTES[#ROUTES+1] = mkroute("imported.wav","audio")
      return "imported.wav"
  end
end

Evoral = { EventType={MIDI_EVENT=1},
           Parameter=function(t, chan, cid) return { type = t, cid = cid } end }
ARDOUR.AutomationType = { PluginAutomation = 6 }
ARDOUR.ParameterDescriptor = function() return {} end
PBD = { GroupControlDisposition={NoGroup=0} }
Editing = { ImportDistinctFiles=0, ImportAsTrack=1 }
C = { StringVector=function() local v = { _items = {} } v.push_back=function(self, x) v._items[#v._items+1] = x end return v end }

-- ======================================================================
-- USER edits: what a person does in Ardour's GUI, done the GUI's way
-- ======================================================================
local function find(name) for _, r in ipairs(ROUTES) do if r:name() == name then return r end end end
local function beats_ticks(b) return math.floor(b * 1920 + 0.5) end

USER = {}
-- draw a region by hand (MidiTimeAxisView::add_region with commit)
function USER.draw_region(a)
  local r = find(a.track)
  hist_begin("create region", "ARDOUR_BEGIN:")
  r._pl.to_stateful().clear_changes()
  r._pl:add_region(mkregion(a.samples or 480000, beats_ticks(a.position_beats or 0),
                            beats_ticks(a.start_beats or 0)))
  hist_add(stateful_diff(r._pl))
  hist_commit(nil, "ARDOUR_COMMIT")
end
-- add a note with the pencil (a NoteDiffCommand committed on its own)
function USER.add_note(a)
  local r = find(a.track)
  local region = r._pl.regions[1]
  local m = region._model
  local cmd = m:new_note_diff_command("add note")
  -- the pencil clicks at a TIMELINE beat; the model stores source time
  local src = beats_ticks(a.start_beat) - (region._pos - region._start)
  cmd:add(mknote(a.channel or 0, mkbeats_ticks(src),
                 mkbeats_ticks(beats_ticks(a.length_beats or 1)), a.pitch, a.velocity or 100))
  local save = DIFF_APPLY_FAILS
  DIFF_APPLY_FAILS = false
  m:apply_diff_command_as_commit(Session, cmd)
  DIFF_APPLY_FAILS = save
end
-- delete a note (by pitch/start)
function USER.delete_note(a)
  local r = find(a.track)
  local region = r._pl.regions[1]
  local m = region._model
  local src = beats_ticks(a.start_beat) - (region._pos - region._start)
  for _, n in ipairs(m.notes) do
    if n:note() == a.pitch and n:time():to_ticks() == src then
      local cmd = m:new_note_diff_command("delete note")
      cmd:remove(n)
      local save = DIFF_APPLY_FAILS
      DIFF_APPLY_FAILS = false
      m:apply_diff_command_as_commit(Session, cmd)
      DIFF_APPLY_FAILS = save
      return
    end
  end
  error("USER.delete_note: no such note")
end
function USER.add_marker(a) add_location_mark(a.samples) end
function USER.set_gain(a) find(a.track)._gain._v = a.value end
-- the transport plays over a lane in Play: Ardour moves the control's value
-- to the curve's (no command; this is what playback does)
function USER.playback_drives(a) find(a.track)["_" .. a.parameter]._v = a.value end
-- drag the first region to a new beat (a region move, as its own command)
function USER.move_region(a)
  local region = find(a.track)._pl.regions[1]
  hist_begin("move region", "ARDOUR_BEGIN:")
  region.to_stateful().clear_changes()
  region._pos = beats_ticks(a.to_beat)
  hist_add(stateful_diff(region))
  hist_commit(nil, "ARDOUR_COMMIT")
end
-- the automation-mode button on the fader: "Off" (Manual), "Play", ...
function USER.set_gain_automation(a) find(a.track)._gain._auto = AUTO[a.state] end
-- the user draws one point on a lane with the pencil (no Stem involved)
function USER.draw_automation(a)
  local r = find(a.track)
  local c = (a.parameter == "pan") and r._pan or r._gain
  c._al._user_add(a.samples, a.value)
end
function USER.set_mute(a) find(a.track)._mute._v = a.value end
-- mixer moves made in Ardour by hand (2026-10-11)
function USER.set_pan(a) find(a.track)._pan._v = a.azimuth end
function USER.set_solo(a) find(a.track)._solo._v = a.value end
function USER.add_effect(a)
  local f = mkproc(a.uri or "urn:ardour:a-delay", false, a.name or "ACE Delay")
  if a.active == false then f._active = false end
  local fx = find(a.track)._fx
  fx[#fx+1] = f
end
function USER.set_meter(a) METER = { a.divisions, a.note_value } end
function USER.add_meter_change(a)
  METER_CHANGES[#METER_CHANGES+1] = { beat = a.beat, d = a.divisions, n = a.note_value }
end
function USER.add_location(a)
  MARKS[#MARKS+1] = mklocation(a.name, a.samples, a.kind, a.end_samples)
end
function USER.set_tempo(a) retime(function() BPM = a.bpm end) end   -- tempo dialog without undo, as the snippet does
-- panner=false: a 1-in/1-out track, which has no panner
function USER.add_audio_track(a) ROUTES[#ROUTES+1] = mkroute(a.name, "audio", nil, a.panner == false) end
-- a tempo change later in the song (the tempo marker a user adds in the ruler)
function USER.add_tempo(a)
  retime(function()
    TEMPO_CHANGES[#TEMPO_CHANGES+1] = { t = beats_ticks(a.beat), bpm = a.bpm }
  end)
end
-- an audio region (a dropped-in loop): kept in AUDIO time, position and
-- length in samples, as Ardour keeps audio regions
function USER.add_audio_region(a)
  local r = find(a.track)
  hist_begin("add region", "ARDOUR_BEGIN:")
  r._pl.to_stateful().clear_changes()
  local pos = a.position_samples or map_t2s(beats_ticks(a.position_beats or 0))
  r._pl:add_region(mkaudioregion(pos, a.length_samples))
  hist_add(stateful_diff(r._pl))
  hist_commit(nil, "ARDOUR_COMMIT")
end
function USER.resize_region(a)
  local region = find(a.track)._pl.regions[1]
  hist_begin("trim region", "ARDOUR_BEGIN:")
  region.to_stateful().clear_changes()
  region._lt = map_s2t(map_t2s(region._pos) + a.samples) - region._pos
  hist_add(stateful_diff(region))
  hist_commit(nil, "ARDOUR_COMMIT")
end
function USER.ctrl_z() editor_undo(1) end
-- the user puts another region on the track (drawn, pasted or dragged in):
-- it is added last, so Ardour layers it on top of anything it overlaps.
-- notes = { {pitch, start_beat (session), length_beats}, ... }
function USER.stack_region(a)
  local r = find(a.track)
  hist_begin("add region", "ARDOUR_BEGIN:")
  r._pl.to_stateful().clear_changes()
  local reg = mkregion(nil, beats_ticks(a.position_beats or 0), 0, beats_ticks(a.length_beats or 4))
  for _, n in ipairs(a.notes or {}) do
    reg._model.notes[#reg._model.notes+1] = mknote(0, mkbeats_ticks(beats_ticks(n[2]) - reg._pos),
        mkbeats_ticks(beats_ticks(n[3] or 1)), n[1], 100)
  end
  r._pl:add_region(reg)
  hist_add(stateful_diff(r._pl))
  hist_commit(nil, "ARDOUR_COMMIT")
end
-- region context menu on the region starting at position_beats (the
-- top-most one there when several do): Mute, Opaque, Lower to Bottom,
-- Raise to Top
local function region_at_beat(track, b)
  local hit
  for _, g in ipairs(find(track)._pl.regions) do
    if g._pos == beats_ticks(b) and (hit == nil or g:layer() >= hit:layer()) then hit = g end
  end
  if not hit then error("no region starts at beat " .. tostring(b)) end
  return hit
end
function USER.region_set(a)
  local g = region_at_beat(a.track, a.position_beats)
  if a.muted ~= nil then g:set_muted(a.muted) end
  if a.opaque ~= nil then g:set_opaque(a.opaque) end
  if a.lower_to_bottom then g:lower_to_bottom() end
  if a.raise_to_top then g:raise_to_top() end
end
-- something else (a plugin GUI, another script) left a command open with
-- work already in it
function USER.open_dangling_command()
  hist_begin("dangling (another script)", "ARDOUR_BEGIN:")
  hist_add({ name = "their pending work", undo = function() end, redo = function() end })
end

-- ======================================================================
-- state snapshot for tests (JSON)
-- ======================================================================
local function jq(s) return '"' .. tostring(s):gsub('[%c"\\]', function(c)
  return string.format('\\u%04x', string.byte(c)) end) .. '"' end
local function jenc(v)
  local t = type(v)
  if t == "table" then
    if #v > 0 or next(v) == nil and getmetatable(v) == nil and v.__obj == nil then
      local p = {} for _, x in ipairs(v) do p[#p+1] = jenc(x) end
      return "[" .. table.concat(p, ",") .. "]"
    end
    local keys = {} for k in pairs(v) do keys[#keys+1] = tostring(k) end
    table.sort(keys)
    local p = {} for _, k in ipairs(keys) do p[#p+1] = jq(k) .. ":" .. jenc(v[k]) end
    return "{" .. table.concat(p, ",") .. "}"
  elseif t == "string" then return jq(v)
  elseif t == "number" then
    if v ~= v or v == math.huge or v == -math.huge then return "null" end
    if math.type(v) == "integer" then return tostring(v) end
    return string.format("%.12g", v)
  elseif t == "boolean" then return tostring(v)
  else return "null" end
end

-- the effects after the instrument, with every parameter's value and lane
function fx_state(r)
  local out = {}
  for _, f in ipairs(r._fx) do
    local params = {}
    for _, p in ipairs(f._params or {}) do
      params[p.label] = { value = p.ctrl._v, auto = p.ctrl._auto, points = p.ctrl._al._points() }
    end
    out[#out+1] = { name = f.display_name(), uri = f._uri, params = params }
  end
  return out
end

function send_state(r)
  local out = {}
  for _, s in ipairs(r:_sends()) do
    out[#out+1] = { bus = s._dest:name(), gain = s._gain._v, pre = s._pre,
                    auto = { state = s._gain._auto, points = s._gain._al._points() } }
  end
  return out
end

function mock_state_json()
  local routes = {}
  local master
  for _, r in ipairs(ROUTES) do
    if r == MASTER then goto next_route end
    local regions = {}
    for _, g in ipairs(r._pl.regions) do
      local notes = {}
      if g._audio then
        regions[#regions+1] = { audio = true, pos_samples = g._ps, length_samples = g._ls }
        goto next_region
      end
      for _, n in ipairs(g._model.notes) do
        notes[#notes+1] = { pitch = n:note(), start = n:time():to_ticks(),
                            length = n:length():to_ticks(), velocity = n:velocity(),
                            channel = n:channel() }
      end
      table.sort(notes, function(a, b)
        if a.start ~= b.start then return a.start < b.start end
        if a.pitch ~= b.pitch then return a.pitch < b.pitch end
        return a.velocity < b.velocity end)
      regions[#regions+1] = { length = g._len_samples(), length_ticks = g._lt, notes = notes, pos = g._pos, start = g._start,
                              layer = g:layer(), muted = g._muted, opaque = g._opaque }
      ::next_region::
    end
    local inst = r._instrument()
    local function lane(c) return { state = c._auto, points = c._al._points() } end
    routes[#routes+1] = { name = r:name(), gain = r._gain._v, pan = r._pan and r._pan._v or "none", mute = r._mute._v,
                          gain_auto = lane(r._gain), pan_auto = r._pan and lane(r._pan) or "none",
                          instrument = (not inst:isnil()) and inst._uri or "", regions = regions,
                          kind = r._kind, feeds = route_feeds(r), effects = fx_state(r),
                          sends = send_state(r) }
    ::next_route::
  end
  master = { gain = MASTER._gain._v, gain_auto = { state = MASTER._gain._auto, points = MASTER._gain._al._points() },
             effects = fx_state(MASTER) }
  local marks = {}
  for _, l in ipairs(MARKS) do marks[#marks+1] = { name = l._name, pos = l._pos } end
  local undo, redo = {}, {}
  for _, t in ipairs(HISTORY.undo) do undo[#undo+1] = t.name end
  for _, t in ipairs(HISTORY.redo) do redo[#redo+1] = t.name end
  return jenc({ routes = routes, master = master, tempo = BPM, markers = marks,
                history = { undo = undo, redo = redo,
                            open = HISTORY.cur and HISTORY.cur.name or "",
                            warnings = HISTORY.warnings },
                journal_depth = (type(STEM_UNDO_JOURNAL) == "table") and #STEM_UNDO_JOURNAL.entries or -1 })
end


-- Stem's undo journal as a fresh Ardour start would leave it, with a fixed
-- run token so action ids are the same from one mock run to the next
-- ("stem-mock-1"); tests take ids from one run and use them in another.
-- serve.lua's "restart" drops it, and the bridge then makes a real token.
_G.STEM_UNDO_JOURNAL = { version = 1, seq = 0, entries = {},
                         epoch = os.getenv("STEM_MOCK_EPOCH") or "mock" }
