-- Stem bridge implementation (bridge_impl.lua)
--
-- Audited call-by-call against the real Ardour Lua bindings:
--   Ardour 8.12  (git tag 8.12, commit 10517bff2b2c7b882b453296a939cf5d03174831)
--   Ardour 9.8   (git tag 9.8,  commit 22ed8656c2533e325322ff11831448e5123e0d4b)
-- See BRIDGE_AUDIT.md for the file:line citation behind every verdict.
--
-- STRUCTURE CHANGE: everything except dispatch() now runs at CHUNK level, i.e.
-- once per load, not once per 100 ms tick. The chunk still returns a function,
-- so the old loader keeps working (just at the old cost); the new loader caches
-- the returned function and calls it per tick.
--
-- PORTABILITY: three helpers this bridge used to call unconditionally —
--   ARDOUR.LuaAPI.ensure_midi_region, ARDOUR.LuaAPI.set_session_tempo,
--   ARDOUR.LuaAPI.import_audio_file
-- do not exist in upstream Ardour 8.12 or 9.8 (whole LuaAPI namespace dumped;
-- the namespace opens at libs/ardour/luabindings.cc:3183 in 8.12 and :3318 in 9.8). They are
-- additions in the private ardour-ai fork. Each is now tried first and falls
-- back to a stock-Ardour path, so this file runs on the fork AND on stock
-- Ardour 9.x, and fails with a clear message rather than silently on 8.x.

-- ======================================================================
-- one-time setup (chunk level)
-- ======================================================================

local home = os.getenv ("HOME")
local dir  = home .. "/.stem"
-- NEVER os.execute() here: this used to be hot-reloaded every tick -> a
-- per-tick subprocess wedges the GUI thread and leaks memory. ~/.stem exists.
local req_path  = dir .. "/request.json"
local resp_path = dir .. "/response.json"

-- Temporal.ticks_per_beat is a bound constant (luabindings.cc:640 in 8.12,
-- :679 in 9.8) and equals 1920 (libs/temporal/temporal/types.h:65). Read it
-- rather than hard-coding, so a future PPQN change does not silently halve
-- every note length.
local TPB = 1920
do
    local ok, v = pcall (function () return Temporal.ticks_per_beat end)
    if ok and type (v) == "number" and v > 0 then TPB = v end
end

-- ----------------------------------------------------------------------
-- minimal JSON
-- ----------------------------------------------------------------------
-- FIX: the previous encoder used string.format("%q", s) for strings. Lua's %q
-- is Lua-source-literal quoting, NOT JSON: a newline is emitted as a backslash
-- followed by a REAL newline, and control bytes come out as \ddd. Any string
-- with a newline produced invalid JSON — and the error path is exactly where
-- newlines live (pcall messages carry "file:line: message" plus tracebacks),
-- so every interesting failure came back unparseable on the Python side.
-- utf8.char is Lua 5.3+ (Ardour bundles 5.3/5.4); the manual encoder keeps this
-- file loadable on an older interpreter rather than erroring at chunk level.
local utf8_char
if utf8 and utf8.char then
    utf8_char = utf8.char
else
    utf8_char = function (cp)
        if cp < 0x80 then return string.char (cp) end
        if cp < 0x800 then
            return string.char (0xC0 + math.floor (cp / 0x40), 0x80 + cp % 0x40)
        end
        if cp < 0x10000 then
            return string.char (0xE0 + math.floor (cp / 0x1000),
                                0x80 + math.floor (cp / 0x40) % 0x40,
                                0x80 + cp % 0x40)
        end
        return string.char (0xF0 + math.floor (cp / 0x40000),
                            0x80 + math.floor (cp / 0x1000) % 0x40,
                            0x80 + math.floor (cp / 0x40) % 0x40,
                            0x80 + cp % 0x40)
    end
end

local json = {}

local JSON_ESC = {
    ['"']  = '\\"',  ['\\'] = '\\\\', ['\b'] = '\\b',
    ['\f'] = '\\f',  ['\n'] = '\\n',  ['\r'] = '\\r', ['\t'] = '\\t',
}

local function json_quote (s)
    local out = s:gsub ('[%c"\\]', function (c)
        return JSON_ESC[c] or string.format ('\\u%04x', string.byte (c))
    end)
    return '"' .. out .. '"'
end

function json.encode (v)
    local t = type (v)
    if t == "table" then
        if #v > 0 or next (v) == nil then
            local parts = {}
            for _, item in ipairs (v) do parts[#parts+1] = json.encode (item) end
            return "[" .. table.concat (parts, ",") .. "]"
        else
            local parts = {}
            for k, val in pairs (v) do
                parts[#parts+1] = json_quote (tostring (k)) .. ":" .. json.encode (val)
            end
            return "{" .. table.concat (parts, ",") .. "}"
        end
    elseif t == "string" then return json_quote (v)
    elseif t == "number" then
        -- guard inf/nan: they are not valid JSON and Ardour reads have
        -- produced both (see the tempo notes below).
        if v ~= v or v == math.huge or v == -math.huge then return "0" end
        if v == math.floor (v) and math.abs (v) < 2^53 then
            return string.format ("%d", v)
        end
        return string.format ("%.10g", v)
    elseif t == "boolean" then return tostring (v)
    else return "null" end
end

function json.decode (s)
    local pos = 1
    local function skip ()
        while pos <= #s and s:sub (pos, pos):match ("[ \t\r\n]") do pos = pos + 1 end
    end
    local parse_value
    local function parse_string ()
        pos = pos + 1
        local out = {}
        while pos <= #s do
            local c = s:sub (pos, pos)
            if c == '"' then pos = pos + 1 return table.concat (out) end
            if c == "\\" then
                local n = s:sub (pos+1, pos+1)
                if n == "n" then out[#out+1] = "\n"
                elseif n == "t" then out[#out+1] = "\t"
                elseif n == "r" then out[#out+1] = "\r"
                elseif n == "b" then out[#out+1] = "\b"
                elseif n == "f" then out[#out+1] = "\f"
                elseif n == "u" then
                    -- FIX: this used to emit a literal "?" and skip the digits,
                    -- so every \uXXXX escape was destroyed. Python's json.dumps
                    -- defaults to ensure_ascii=True, which means EVERY non-ASCII
                    -- character the agent sends arrives escaped: a track named
                    -- "Cafe\u0301" or a marker "Drop \ud83c\udfb5" reached Ardour
                    -- as "Caf?" / "Drop ?". Decode it properly, surrogate pairs
                    -- included.
                    local hex = s:sub (pos+2, pos+5)
                    local cp  = tonumber (hex, 16)
                    pos = pos + 4
                    if cp and cp >= 0xD800 and cp <= 0xDBFF
                       and s:sub (pos+2, pos+3) == "\\u" then
                        local lo = tonumber (s:sub (pos+4, pos+7), 16)
                        if lo and lo >= 0xDC00 and lo <= 0xDFFF then
                            cp = 0x10000 + (cp - 0xD800) * 0x400 + (lo - 0xDC00)
                            pos = pos + 6
                        end
                    end
                    out[#out+1] = cp and utf8_char (cp) or "?"
                else out[#out+1] = n end
                pos = pos + 2
            else
                out[#out+1] = c
                pos = pos + 1
            end
        end
        return nil
    end
    local function parse_number ()
        local start = pos
        while pos <= #s and s:sub (pos, pos):match ("[%d%.%-%+eE]") do pos = pos + 1 end
        return tonumber (s:sub (start, pos-1))
    end
    parse_value = function ()
        skip ()
        local c = s:sub (pos, pos)
        if c == '"' then return parse_string () end
        if c == "{" then
            pos = pos + 1
            local obj = {}
            skip ()
            if s:sub (pos, pos) == "}" then pos = pos + 1 return obj end
            while true do
                skip ()
                local k = parse_string ()
                skip ()
                pos = pos + 1
                obj[k] = parse_value ()
                skip ()
                local d = s:sub (pos, pos)
                pos = pos + 1
                if d == "}" then return obj end
                if d ~= "," then return nil end
            end
        end
        if c == "[" then
            pos = pos + 1
            local arr = {}
            skip ()
            if s:sub (pos, pos) == "]" then pos = pos + 1 return arr end
            while true do
                arr[#arr+1] = parse_value ()
                skip ()
                local d = s:sub (pos, pos)
                pos = pos + 1
                if d == "]" then return arr end
                if d ~= "," then return nil end
            end
        end
        if s:sub (pos, pos+3) == "true"  then pos = pos + 4 return true  end
        if s:sub (pos, pos+4) == "false" then pos = pos + 5 return false end
        if s:sub (pos, pos+3) == "null"  then pos = pos + 4 return nil   end
        return parse_number ()
    end
    local ok, v = pcall (parse_value)
    if ok then return v end
    return nil
end

local function read_file (p)
    local f = io.open (p, "r"); if not f then return nil end
    local c = f:read ("*a"); f:close (); return c
end
local function write_file (p, c)
    local f = io.open (p, "w"); if not f then return false end
    f:write (c); f:close (); return true
end

-- ----------------------------------------------------------------------
-- capability probe (once per load)
-- ----------------------------------------------------------------------
-- Which of the fork-only helpers and which of the Ardour-9-only editor
-- bindings this build actually has. Reported by handlers.ping so the Python
-- side can tell the user WHY something is unavailable instead of guessing.
local caps = {}
do
    local L = ARDOUR and ARDOUR.LuaAPI or nil
    caps.fork_ensure_midi_region = (L ~= nil and type (L.ensure_midi_region)  == "function")
    caps.fork_set_session_tempo  = (L ~= nil and type (L.set_session_tempo)   == "function")
    caps.fork_import_audio_file  = (L ~= nil and type (L.import_audio_file)   == "function")
    caps.editor                  = (Editor ~= nil)
    -- MidiTimeAxisView:add_region is bound in Ardour 9 (gtk2_ardour/luainstance.cc:840,849)
    -- and NOT in 8.12 (no MidiTimeAxisView binding at all there).
    caps.editor_add_region = false
    if Editor then
        local ok = pcall (function ()
            local rl = Session:get_routes ()
            for r in rl:iter () do
                local rtav = Editor:rtav_from_route (r)
                if rtav then
                    local tav = rtav:to_timeaxisview ()
                    if tav and tav.to_midi_time_axis_view then caps.editor_add_region = true end
                    break
                end
            end
        end)
        if not ok then caps.editor_add_region = false end
    end
    -- Track:bounce_range is bound in 8.12 and 9.8 (luabindings.cc:1584 in
    -- 8.12); bouncing also needs a constructible InterThreadInfo. This is the
    -- route that makes the first MIDI region on stock 8.x.
    caps.bounce_region = (ARDOUR ~= nil and ARDOUR.InterThreadInfo ~= nil)
    caps.tempo_write_copy = (Temporal ~= nil and Temporal.TempoMap ~= nil
                             and type (Temporal.TempoMap.write_copy) == "function")
end

-- ----------------------------------------------------------------------
-- session helpers
-- ----------------------------------------------------------------------

-- Sample rate. Session:nominal_sample_rate() is bound in both versions
-- (luabindings.cc:3045 / :3184) and returns samplecnt_t (int64). The author
-- recorded it once reading as int64-max on his build; the binding source does
-- not explain that, so the value is sanity-checked rather than trusted.
local function sample_rate ()
    local ok, s = pcall (function () return Session:nominal_sample_rate () end)
    if ok and type (s) == "number" and s > 1000 and s < 1000000 then return s end
    local ok2, s2 = pcall (function () return Session:sample_rate () end)
    if ok2 and type (s2) == "number" and s2 > 1000 and s2 < 1000000 then return s2 end
    return 48000
end

-- Tempo. FIX: the old code did
--     Temporal.TempoMap.read():tempo_at(pos):quarter_notes_per_minute()
-- which calls a Temporal::Tempo method on a Temporal::TempoPoint userdata.
-- luabindings.cc carries an explicit FIXME immediately above that class
-- (8.12:803, 9.8:842): "direct access to parent class Temporal::Tempo fails
-- here". That is the reported `inf`. Ardour's own snippet
-- share/scripts/s_tempo_map.lua:8 reads BPM as
--     tm:quarters_per_minute_at (pos)
-- which returns a plain double with no cast involved
-- (libs/temporal/temporal/tempo.h:934). Fallback keeps the old path via the
-- explicit :to_tempo() downcast that s_tempo_map.lua:39 uses when it does go
-- through a TempoPoint.
local function tempo_bpm_read ()
    local pos_ok, pos = pcall (function () return Temporal.timepos_t (0) end)
    if not pos_ok then return nil end

    local ok, v = pcall (function ()
        return Temporal.TempoMap.read ():quarters_per_minute_at (pos)
    end)
    if ok and type (v) == "number" and v == v and v ~= math.huge and v > 0 then
        return v
    end

    local ok2, v2 = pcall (function ()
        return Temporal.TempoMap.read ():tempo_at (pos):to_tempo ():quarter_notes_per_minute ()
    end)
    if ok2 and type (v2) == "number" and v2 == v2 and v2 ~= math.huge and v2 > 0 then
        return v2
    end

    return nil
end

-- For lengths and reports a default is tolerable; for an undo inverse it is
-- not (set_tempo uses tempo_bpm_read and refuses when it cannot read).
local function tempo_bpm ()
    return tempo_bpm_read () or 120.0
end

local function find_route (name)
    for r in Session:get_routes ():iter () do
        if r:name () == name then return r end
    end
    return nil
end

local function find_track (name)
    local r = find_route (name)
    if not r then return nil end
    return r:to_track ()
end

-- ======================================================================
-- UNDO: what Ardour can and cannot do, and what this bridge does about it
-- ======================================================================
--
-- Facts from Ardour source (8.12 = tag 8.12, 9.8 = tag 9.8):
--
--  * Lua cannot see Ardour's undo history. The only history calls bound are
--    begin/commit/abort_reversible_command, abort_empty_reversible_command,
--    collected_undo_commands, add_command, add_stateful_diff_command
--    (8.12 libs/ardour/luabindings.cc:3118-3124 on Session; 9.8
--    luabindings.cc:532-539 on PBD::HistoryOwner). There is no undo_depth,
--    no next_undo, no way to ask "is the top of the stack mine?".
--  * Editor:undo(n) (gtk2_ardour/luainstance.cc:907 in 8.12, :972 in 9.8)
--    pops whatever is on top. The old handlers.undo called it blindly, and
--    most Stem mutations put NOTHING on the stack, so it popped the user's
--    own previous edit.
--  * Reversible commands do not nest: begin_reversible_command while one is
--    open aborts BOTH and returns (8.12 session_state.cc:3382-3393, 9.8
--    libs/pbd/history_owner.cc:68-79). So the bridge may never open a command
--    around a call that opens its own (apply_diff_command_as_commit,
--    MidiTimeAxisView:add_region(..., true), Editor:add_location_mark, the
--    fork's set_session_tempo).
--  * Controllable writes (gain, mute, solo, pan) never touch undo history:
--    AutomationControl::set_value (9.8 automation_control.cc:125) has no
--    history call, and gain_control.cc / mute_control.cc / solo_control.cc /
--    gtk2_ardour/gain_meter.cc contain none. Route creation and removal are
--    not undoable in Ardour either (Session::new_midi_track, session.cc:2813
--    in 9.8; the GUI's remove-track prompt says "This action cannot be
--    undone", editor_ops.cc:8018 in 9.8 / :8517 in 8.12). Processor add /
--    replace / remove are not undoable (route.cc adds history only for
--    automation mementos; processor_box.cc has no history call).
--
-- So the design is:
--
--  1. Every Stem mutation that Ardour CAN record is recorded, as a named
--     reversible command, balanced, never nested, with nothing that can fail
--     between begin and commit (in_transaction below; failure -> the diffs
--     already applied are undone and the command is aborted).
--  2. Every Stem mutation ALSO pushes exactly one entry on the bridge's own
--     journal, carrying the exact inverse, computed at mutation time from
--     the state it replaced. handlers.undo pops the top entry and applies
--     that inverse. It never calls Editor:undo, so it can never pop an edit
--     the user made.
--  3. Before applying an inverse, the entry checks the object is still the
--     way Stem left it. If the user has since changed that same object, undo
--     refuses (and says why) rather than silently clobbering their edit.
--  4. A mutation that fails raises (dispatch-level error) BEFORE anything is
--     journaled. That matters on the Python side: ArdourBridge._call raises
--     on a dispatch error, so no action id is recorded there either, and the
--     Python action sequence and this journal stay one-to-one. (A handler
--     that returned {error=...} as a VALUE was silently recorded as an
--     action by ArdourBridge, which would misalign every later undo.)
--
-- Where the inverse is applied through a MidiModel diff or a playlist /
-- region diff, it is itself committed as a named reversible command
-- ("Stem: undo ..."), so Ardour's own history stays truthful: the user's
-- Ctrl-Z after a Stem undo re-applies the Stem change, exactly as reverting
-- a commit works.
--
-- The journal lives in a global so the loader's periodic reload of this
-- chunk (stem_bridge.lua reloads every 10 s) does not wipe it. It does not
-- survive an Ardour restart; undo then says there is nothing to undo.

-- Plain _G indexing, NOT rawget/rawset: Ardour's Lua sandbox sets rawget and
-- rawset to nil (libs/lua/luastate.cc:99 in 9.8), and a nil call here would
-- stop the whole chunk from loading.
--
-- Each journal carries a run token (epoch) that is part of every action id.
-- Before 2026-10-27 ids were "stem-1", "stem-2"... and started again at
-- stem-1 after Ardour was quit and reopened, while Stem (the agent daemon,
-- the web UI) still held the old ones: "undo stem-1" then undid the new
-- action and went on into the dead one, and reported a refusal for an undo
-- that had happened.
local J = _G.STEM_UNDO_JOURNAL
if type (J) ~= "table" or J.version ~= 1 then
    J = { version = 1, seq = 0, entries = {} }
    _G.STEM_UNDO_JOURNAL = J
end
if type (J.epoch) ~= "string" then
    -- the clock plus this table's address: math.random is unseeded in
    -- Ardour's Lua (it gave the same value on every start, live 8.12/9.8)
    local clock = (os and os.time and os.time ()) or 0
    local addr = tostring (J):match ("0x(%x+)") or tostring (J):match ("(%x+)$") or "0"
    J.epoch = string.format ("%x%s", clock, addr:sub (-4))
end

-- Handlers raise on failure (see 4. above). error(msg, 0) keeps the message
-- free of a "file:line:" prefix so the user-facing text stays readable.
local function fail (msg) error (msg, 0) end

local function object_key (obj)
    local ok, k = pcall (function () return obj:id ():to_s () end)
    if ok and k then return k end
    -- A Processor (a plugin insert) has no id () in Ardour's Lua bindings
    -- (8.12 and 9.8, checked 2026-10-24), but its Stateful does. Falling
    -- through to the name made two plugins of the same name on one track
    -- (a second ACE Compressor, a second master chain) the same key, so
    -- undoing a parameter on the second checked and reset the first.
    local ok1, k1 = pcall (function () return obj:to_stateful ():id ():to_s () end)
    if ok1 and k1 then return k1 end
    local ok2, n = pcall (function () return obj:name () end)
    if ok2 and n then return "name:" .. n end
    return tostring (obj)
end

local function route_by_key (key)
    for r in Session:get_routes ():iter () do
        if object_key (r) == key then return r end
    end
    return nil
end

local function journal_push (label, entry)
    J.seq = J.seq + 1
    local id = string.format ("stem-%s-%d", J.epoch, J.seq)
    entry.id      = id
    entry.label   = label
    entry.session = Session:name ()
    J.entries[#J.entries + 1] = entry
    return id
end

-- An action Ardour could record and a no-op both still get an entry: the
-- Python side records one action per successful call, and the two sequences
-- must stay one-to-one.
local function journal_noop (label)
    return journal_push (label, {
        check   = function () return true end,
        inverse = function () end,
        noop    = true,
    })
end

-- Ardour aborts BOTH commands if one is begun while another is open
-- (history_owner.cc:68). If something (a plugin GUI, another script) has left
-- a command open with work in it, refuse up front rather than destroy that
-- work. collected_undo_commands is bound in both (8.12 luabindings.cc:3121,
-- 9.8 :536).
--
-- LIVE FIX: it returns a BOOLEAN (true = an open command holds changes), not
-- a count. Measured in real Ardour 8.12 and 9.8: `type(...)` is "boolean",
-- false with nothing open and for an open-but-empty command, true once a diff
-- is added. The old `type (n) == "number" and n > 0` test was therefore never
-- true, the guard never fired, and a Stem edit went ahead over the user's
-- open command (which did not survive: collected went true -> false). A
-- number is still accepted, in case a build ever returns a count.
local function assert_no_open_command ()
    local ok, n = pcall (function () return Session:collected_undo_commands () end)
    if not ok then return end
    if n == true or (type (n) == "number" and n > 0) then
        fail ("Ardour has an unfinished edit open (a reversible command that already "
              .. "holds changes); finish or cancel it before Stem edits the session")
    end
end

local function near (a, b)
    return type (a) == "number" and type (b) == "number" and math.abs (a - b) <= 1e-6
end

-- One named reversible command around fn, for changes made through
-- StatefulDiffCommands (region / playlist properties). fn gets tx with
-- tx.before(obj) / tx.after(obj) bracketing each change (clear_changes, then
-- add_stateful_diff_command — the pattern of Ardour's own
-- share/scripts/_insert_region_gaps.lua:39-51, identical in 8.12 and 9.8).
-- If fn throws, every diff already recorded is undone (StatefulDiffCommand:undo
-- is bound, luabindings.cc:542 / :578) and the command is aborted, so a
-- failure leaves neither an open command nor a half-applied change.
--
-- LIVE FIX (2026-10-07, 8.12 and 9.8): a check that fails between before()
-- and after() (the region did not land where it was sent, the resize did not
-- take) had no diff recorded yet, so nothing was undone: insert_midi_notes
-- reported "Ardour did not resize the MIDI region" and left the region grown
-- to 16 beats with no note in it. Such an object's changes are now taken as a
-- diff on the spot and undone too.
local function in_transaction (name, fn)
    local diffs = {}
    local open = {}
    local tx = {}
    function tx.before (obj)
        obj:to_stateful ():clear_changes ()
        open[#open + 1] = obj
    end
    function tx.after (obj)
        diffs[#diffs + 1] = Session:add_stateful_diff_command (obj:to_statefuldestructible ())
        for i = #open, 1, -1 do
            if open[i] == obj then table.remove (open, i) break end
        end
    end
    assert_no_open_command ()
    Session:begin_reversible_command (name)
    local ok, err = pcall (fn, tx)
    if not ok then
        for i = #open, 1, -1 do
            local obj = open[i]
            pcall (function ()
                diffs[#diffs + 1] = Session:add_stateful_diff_command (obj:to_statefuldestructible ())
            end)
        end
        for i = #diffs, 1, -1 do
            local d = diffs[i]
            pcall (function () d:undo () end)
        end
        pcall (function () Session:abort_reversible_command () end)
        error (err, 0)
    end
    if not Session:abort_empty_reversible_command () then
        Session:commit_reversible_command (nil)
    end
end

-- ----------------------------------------------------------------------
-- notes: validation, ticks, value identity
-- ----------------------------------------------------------------------

local function to_int (v)
    if math.tointeger then return math.tointeger (v) or v end
    return v
end

local function beats_to_ticks (b)
    return math.floor (b * TPB + 0.5)
end

-- ----------------------------------------------------------------------
-- beats <-> samples through Ardour's tempo map
-- ----------------------------------------------------------------------
-- Positions are session-absolute. timepos_t converts with the session's
-- whole tempo map (timepos_t.from_ticks(..):samples() and
-- timepos_t(samples):beats(), bound in 8.12 and 9.8), so a song with a tempo
-- change gets the right sample for every beat. The old code multiplied by
-- the tempo at the session start, which is only right before the first
-- tempo change. The constant-tempo formula stays as the fallback for a build
-- where those calls fail.
local function tick_to_sample (ticks)
    local t = math.floor (ticks + 0.5)
    local ok, v = pcall (function () return Temporal.timepos_t.from_ticks (to_int (t)):samples () end)
    if ok and type (v) == "number" then return v end
    return math.floor (t / TPB * (60.0 / tempo_bpm ()) * sample_rate () + 0.5)
end

local function sample_to_tick (samples)
    local x = math.floor (samples + 0.5)
    local ok, v = pcall (function () return Temporal.timepos_t (to_int (x)):beats ():to_ticks () end)
    if ok and type (v) == "number" then return v end
    return math.floor (x * tempo_bpm () * TPB / (60.0 * sample_rate ()) + 0.5)
end

local function ticks_to_beats_obj (t)
    local whole = math.floor (t / TPB)
    return Temporal.Beats (to_int (whole), to_int (t - whole * TPB))
end

local function finite (x) return type (x) == "number" and x == x and x ~= math.huge and x ~= -math.huge end

-- Validate EVERYTHING before any mutation. Same note shape insert_midi_notes
-- has always taken: {pitch, start_beat, length_beats, velocity=100, channel=0}.
local function validate_notes (notes, what)
    if notes == nil then return {} end
    if type (notes) ~= "table" then fail (what .. ": notes must be a list") end
    local out = {}
    for i, n in ipairs (notes) do
        if type (n) ~= "table" then fail (string.format ("%s: note %d is not an object", what, i)) end
        local pitch = tonumber (n.pitch)
        local st    = tonumber (n.start_beat)
        local len   = tonumber (n.length_beats)
        local vel   = (n.velocity == nil) and 100 or tonumber (n.velocity)
        local ch    = (n.channel  == nil) and 0   or tonumber (n.channel)
        if not finite (pitch) or pitch ~= math.floor (pitch) or pitch < 0 or pitch > 127 then
            fail (string.format ("%s: note %d has bad pitch %s (0-127)", what, i, tostring (n.pitch)))
        end
        if not finite (st) or st < 0 then
            fail (string.format ("%s: note %d has bad start_beat %s", what, i, tostring (n.start_beat)))
        end
        if not finite (len) or len <= 0 then
            fail (string.format ("%s: note %d has bad length_beats %s", what, i, tostring (n.length_beats)))
        end
        if not finite (vel) or vel ~= math.floor (vel) or vel < 0 or vel > 127 then
            fail (string.format ("%s: note %d has bad velocity %s (0-127)", what, i, tostring (n.velocity)))
        end
        if not finite (ch) or ch ~= math.floor (ch) or ch < 0 or ch > 15 then
            fail (string.format ("%s: note %d has bad channel %s (0-15)", what, i, tostring (n.channel)))
        end
        local lt = beats_to_ticks (len)
        if lt < 1 then lt = 1 end
        out[#out + 1] = { pitch = to_int (pitch), start = beats_to_ticks (st), length = lt,
                          velocity = to_int (vel), channel = to_int (ch) }
    end
    return out
end

local function new_note (v)
    return ARDOUR.LuaAPI.new_noteptr (v.channel, ticks_to_beats_obj (v.start),
                                      ticks_to_beats_obj (v.length), v.pitch, v.velocity)
end

local function note_value (note)
    return { pitch = note:note (), start = note:time ():to_ticks (),
             length = note:length ():to_ticks (), velocity = note:velocity (),
             channel = note:channel () }
end

local function value_key (v)
    return string.format ("%d:%d:%d:%d:%d", v.pitch, v.start, v.length, v.velocity, v.channel)
end

-- For each wanted value, the model's own NotePtr carrying it (each model note
-- used once). Returns the list, or nil + how many are missing.
local function find_model_notes (mm, values)
    local pool = {}
    for note in ARDOUR.LuaAPI.note_list (mm):iter () do
        local k = value_key (note_value (note))
        pool[k] = pool[k] or {}
        table.insert (pool[k], note)
    end
    local found, missing = {}, 0
    for _, v in ipairs (values) do
        local bucket = pool[value_key (v)]
        if bucket and #bucket > 0 then
            found[#found + 1] = table.remove (bucket)
        else
            missing = missing + 1
        end
    end
    if missing > 0 then return nil, missing end
    return found
end

-- Apply a MidiModel note diff as ONE reversible command. The model opens and
-- commits its own command (9.8 midi_model.cc:104-110, 8.12 :95-101), so no
-- command may be open here. apply_command is the deprecated alias of the
-- same function (luabindings.cc:1809 / :1853), kept as a fallback.
local function apply_note_diff (mm, cmd)
    local applied = pcall (function () mm:apply_diff_command_as_commit (Session, cmd) end)
    if not applied then
        mm:apply_command (Session, cmd)
    end
end

-- MidiRegion:model() IS bound in both versions
-- (luabindings.cc:1698 in 8.12, :1740 in 9.8, the non-const overload), so the
-- GAPS.md note "use midi_region:midi_source(0):model(), not :model()" is not
-- true of stock Ardour. Both routes are kept, :model() first.
local function region_model (mr)
    local ok, mm = pcall (function () return mr:model () end)
    if ok and mm and not mm:isnil () then return mm end
    local ok2, mm2 = pcall (function () return mr:midi_source (0):model () end)
    if ok2 and mm2 and not mm2:isnil () then return mm2 end
    return nil
end

-- ----------------------------------------------------------------------
-- MIDI regions
-- ----------------------------------------------------------------------

-- Where a region's notes sit on the session timeline.
--
-- LIVE FIX: a MidiModel's note times are SOURCE-relative. Measured in real
-- Ardour 8.12: on a hand-drawn region at b492 (0.26 beats in), a note Stem
-- wrote at "beat 0" played 0.26 beats late, and get_midi_notes read it back
-- as beat 0. Stem's beats are session-absolute (the frame the agent, the
-- theory tools and the timeline all use), so every read and write converts:
--
--     timeline_ticks = source_ticks + offset,  offset = position - start
--
-- Region::position and Region::start are bound in both (luabindings.cc:1627-
-- 1628 in 8.12, :1671-1672 in 9.8), timepos_t:beats() too (:698 / :737).
-- A region Stem made itself sits at 0 with start 0, so offset is 0 there.
-- If the position cannot be read, offset 0 is assumed and ok = false says so.
-- start/len (source ticks) bound the part of the source the region shows: a
-- note outside it is hidden and silent in Ardour, so reads skip it (when the
-- length cannot be read, nothing is skipped).
local function region_frame (region)
    local ok, pos, start = pcall (function ()
        return region:position ():beats ():to_ticks (), region:start ():beats ():to_ticks ()
    end)
    if ok and type (pos) == "number" and type (start) == "number" then
        local okl, len = pcall (function () return region:length ():beats ():to_ticks () end)
        return { pos = pos, offset = pos - start, start = start,
                 len = (okl and type (len) == "number") and len or nil, ok = true }
    end
    return { pos = 0, offset = 0, ok = false }
end

local function in_frame (frame, src_ticks)
    if not frame.len then return true end
    return src_ticks >= frame.start and src_ticks < frame.start + frame.len
end

local NO_REGION_FRAME = { pos = 0, offset = 0, ok = true }

-- Session-absolute note values -> the region's source frame. Notes that would
-- start before the region begins cannot be written into it (they would be
-- outside the region: silent and invisible), so that is an error, raised
-- before anything changes.
local function to_source_frame (values, frame, track_id, what)
    local out = {}
    for i, v in ipairs (values) do
        if v.start < frame.pos then
            fail (string.format ("%s: note %d starts at beat %s, before the MIDI region on %s "
                .. "begins (beat %s); move or extend that region to the left in Ardour first",
                what, i, tostring (v.start / TPB), tostring (track_id), tostring (frame.pos / TPB)))
        end
        out[i] = { pitch = v.pitch, start = v.start - frame.offset, length = v.length,
                   velocity = v.velocity, channel = v.channel }
    end
    return out
end

local function first_midi_region (mt)
    for r in mt:playlist ():region_list ():iter () do
        local mr = r:to_midiregion ()
        if not mr:isnil () then return r, mr end
    end
    return nil
end

-- Region sizes Stem picks end on a bar line. LIVE FIX (2026-10-04, 9.8):
-- sizes used to be "the notes' end + 1 beat", so a 4-bar progression made a
-- 17-beat region and duplicate_region x3 put the copies on beats 17, 34 and
-- 51: "loop this to 16 bars" drifted one beat further off the grid with every
-- copy.
--
-- A bar is the session meter's length in quarter-note beats (the beats every
-- note tool counts in): 4 in 4/4, 3 in 3/4 and in 6/8, 2.5 in 5/8. Until
-- 2026-10-16 it was a constant 4, so in 3/4 a 2-bar loop (6 beats) got an
-- 8-beat region and every copy landed 2 beats further off the bar lines.
-- Read from the tempo map's meter at the session start (TempoMap:meter_at ->
-- divisions_per_bar/note_value, live on 8.12 and 9.8). Bars count from beat 0
-- under that one meter; a later meter change is not followed.
local function beats_per_bar ()
    local ok, q = pcall (function ()
        local m = Temporal.TempoMap.read ():meter_at (Temporal.timepos_t (0))
        return m:divisions_per_bar () * 4 / m:note_value ()
    end)
    if ok and type (q) == "number" and q == q and q > 0 and q < 64 then return q end
    return 4
end

local function bar_ceil_beats (beats)
    local bpb = beats_per_bar ()
    return math.max (bpb, math.ceil (beats / bpb - 1e-9) * bpb)
end

-- a region length that ends on a bar line, in ticks
local function bar_ticks_for_beats (beats)
    return beats_to_ticks (bar_ceil_beats (beats))
end

-- A region's length in ticks. MIDI regions keep their length in beat time
-- (live 8.12 and 9.8: region:length():str() reads "b9600@b0"), so this is
-- exact for them; anything else is converted through the tempo map at the
-- region's own position.
local function region_len_ticks (region)
    local ok, t = pcall (function () return region:length ():beats ():to_ticks () end)
    local beat_domain = false
    pcall (function ()
        beat_domain = region:length ():time_domain () == Temporal.TimeDomain.BeatTime
    end)
    if ok and type (t) == "number" and beat_domain then return t end
    local pos = region:position ():samples ()
    return sample_to_tick (pos + region:length ():samples ()) - sample_to_tick (pos)
end

-- A length for region:set_length in the REGION'S OWN time domain.
--
-- LIVE FIX: MIDI regions keep their length in beat time (real Ardour 8.12 and
-- 9.8: region:length():str() reads "b9600@b0", time_domain() == BeatTime).
-- set_length with an audio-time timecnt_t (Temporal.timecnt_t (samples)) is
-- accepted without error and silently does nothing on such a region, so
-- "growing" the region to fit notes past its end left it at its old length and
-- those notes were written outside it: invisible and inaudible. A beat-time
-- count (Temporal.timecnt_t.from_ticks, bound in both) is honoured.
--
-- Lengths are asked for in ticks. They used to be samples converted at the
-- tempo of the session start, and the read-back compared samples, so on a
-- song with a tempo change before the region's end the region grew to the
-- wrong length, or the check refused a resize that had worked.
local function length_for_region (region, ticks)
    local beat_domain = false
    pcall (function ()
        beat_domain = region:length ():time_domain () == Temporal.TimeDomain.BeatTime
    end)
    if beat_domain then
        return Temporal.timecnt_t.from_ticks (to_int (ticks), region:position ())
    end
    local p = sample_to_tick (region:position ():samples ())
    return Temporal.timecnt_t (to_int (tick_to_sample (p + ticks) - tick_to_sample (p)))
end

-- Grow (or shrink back) a region as its own reversible command (region length
-- is a Stateful property; StatefulDiffCommand is Ardour's record for it).
-- Returns the old length and the length actually reached, both in ticks.
-- A set_length that does not take is an error, never a silent no-op: the
-- transaction then rolls back and the caller writes nothing.
local function extend_region (region, ticks, label)
    local old = region_len_ticks (region)
    in_transaction (label, function (tx)
        tx.before (region)
        region:set_length (length_for_region (region, ticks))
        local now = region_len_ticks (region)
        if math.abs (now - ticks) > 1 then
            error (string.format ("Ardour did not resize the MIDI region (asked for %s beats, "
                .. "it is %s)", tostring (ticks / TPB), tostring (now / TPB)), 0)
        end
        tx.after (region)
    end)
    return old, region_len_ticks (region)
end

local function remove_region_reversibly (mt, region, label)
    local pl = mt:playlist ()
    in_transaction (label, function (tx)
        tx.before (pl)
        pl:remove_region (region)
        tx.after (pl)
    end)
end

local function region_note_count (mr)
    local mm = region_model (mr)
    if not mm then return 0 end
    local n = 0
    for _ in ARDOUR.LuaAPI.note_list (mm):iter () do n = n + 1 end
    return n
end

local function region_still_on (mt, region)
    local key = object_key (region)
    for r in mt:playlist ():region_list ():iter () do
        if object_key (r) == key then return true end
    end
    return false
end

-- ======================================================================
-- command implementations
-- ======================================================================
local handlers = {}

function handlers.ping (args)
    return {
        pong    = true,
        ardour  = Session:name (),
        -- what this build can actually do, so the agent never promises a
        -- capability this Ardour does not have.
        caps = {
            fork_ensure_midi_region = caps.fork_ensure_midi_region,
            fork_set_session_tempo  = caps.fork_set_session_tempo,
            fork_import_audio_file  = caps.fork_import_audio_file,
            editor                  = caps.editor,
            editor_add_region       = caps.editor_add_region,
            bounce_region           = caps.bounce_region,
            -- whether insert_midi_notes can make a track's first MIDI region
            -- itself (fork helper, Ardour 9 editor, or a bounce on 8.x)
            create_midi_region      = (caps.fork_ensure_midi_region or caps.editor_add_region
                                       or caps.bounce_region) and true or false,
            tempo_write_copy        = caps.tempo_write_copy,
        },
        -- how undo works on this bridge: every mutation carries an action_id
        -- and handlers.undo applies its recorded inverse (never Editor:undo).
        undo_model = "bridge-journal",
        undo_depth = #J.entries,
    }
end

function handlers.open_stem_window (args)
    -- "Window"/"toggle-stem-assistant" is an action registered by the ardour-ai
    -- fork's Stem panel. Editor:access_action is bound in both upstream versions
    -- (luainstance.cc:1056 / :1107); the ACTION is fork-only, hence the pcall.
    local ok, err = pcall (function ()
        Editor:access_action ("Window", "toggle-stem-assistant")
    end)
    return { ok = ok, err = ok and nil or tostring (err) }
end

-- What the overview reports per track beyond name/gain/mute. Before
-- 2026-10-11 it sent none of this, so on real Ardour get_mixer_state showed
-- every track centred, unsoloed and with no plugins, the session as 4/4 and
-- no markers, whatever the session held (the Python mock reported them, so
-- the mock suite never saw it), and the change checks behind add_marker and
-- make_tracks_audible answered "nothing measurable changed". Every read is
-- in a pcall: a binding a build lacks leaves that field out instead of
-- failing the whole overview. Bindings used, all checked live on 8.12 and
-- 9.8: Route:soloed, Route:pan_azimuth_control (null without a panner),
-- Route:nth_plugin -> Processor:display_name/active, PluginInsert:plugin(0)
-- -> Plugin:unique_id/get_info():is_instrument, TempoMap:meter_at ->
-- divisions_per_bar/note_value, Locations:list -> Location:is_mark/
-- is_range_marker/name/start.
local function try (fn, ...)
    local ok, v = pcall (fn, ...)
    if ok then return v end
    return nil
end

-- Instruments Ardour does not flag as instruments. PluginInfo::is_instrument
-- reads the LV2 class ("Instrument") or, failing that, "MIDI in, audio out,
-- no audio in". lilv only knows the class names when the LV2 spec bundles
-- (lv2core.lv2, Debian's lv2-dev) are installed, and stock Debian ardour
-- does not pull them in: live 2026-10-21 on fresh 8.12 and 9.8 chroots
-- without lv2-dev every plugin's category read "Plugin", and drumkv1 (which
-- has a stereo audio input) came back is_instrument () == false, so
-- list_instruments hid it and the Stem house kits with it.
local KNOWN_INSTRUMENT_URIS = {
    ["http://drumkv1.sourceforge.net/lv2"] = true,
    -- Surge XT 1.3.4's LV2 (JUCE) is an lv2:InstrumentPlugin with a MIDI in,
    -- but Ardour 9.8 lists it as category "Plugin" and is_instrument() is
    -- false (checked 2026-11-04), so it is named here
    ["https://surge-synthesizer.github.io/lv2/surge-xt"] = true,
}

local function info_is_instrument (info)
    if not info then return false end
    local ok, v = pcall (function () return info:is_instrument () end)
    if ok and v then return true end
    local okid, id = pcall (function () return info.unique_id end)
    return okid and KNOWN_INSTRUMENT_URIS[id] == true
end

local function plugin_is_instrument (pl)
    local ok, info = pcall (function () return pl:get_info () end)
    if ok and info and info_is_instrument (info) then return true end
    local okid, id = pcall (function () return pl:unique_id () end)
    return okid and KNOWN_INSTRUMENT_URIS[id] == true
end

-- The track's instrument. Route:the_instrument () goes by Ardour's flag, so
-- for an unflagged one (drumkv1 without lv2-dev) it is a nil pointer: live
-- 2026-10-21 that made create_midi_track skip the kit preset without a word
-- (a silent drumkv1, preset "" in the result) and would have made
-- make_tracks_audible add a synth beside the kit. Falls back to the first
-- plugin that info_is_instrument accepts; returns the nil pointer otherwise.
local function route_instrument (route)
    local inst = route:the_instrument ()
    if not inst:isnil () then return inst end
    for i = 0, 15 do
        local p = try (function () return route:nth_plugin (i) end)
        if not p or try (function () return p:isnil () end) ~= false then break end
        local pl = try (function () return p:to_insert ():plugin (0) end)
        if pl and try (function () return pl:isnil () end) == false and plugin_is_instrument (pl) then
            return p
        end
    end
    return inst
end

local function round4 (x) return math.floor (x * 10000 + 0.5) / 10000 end

local function route_pan (r)
    local c = try (function () return r:pan_azimuth_control () end)
    if not c or try (function () return c:isnil () end) ~= false then return nil end
    local v = try (function () return c:get_value () end)
    if not finite (v) then return nil end
    -- azimuth 0 = hard left, 1 = hard right; Stem's pan is -1..1
    return round4 (v * 2 - 1)
end

local function route_plugins (r)
    local out = {}
    for i = 0, 63 do
        local p = try (function () return r:nth_plugin (i) end)
        if not p or try (function () return p:isnil () end) ~= false then break end
        local e = {
            name   = try (function () return p:display_name () end),
            active = try (function () return p:active () end),
        }
        local pl = try (function () return p:to_plugininsert ():plugin (0) end)
        if pl and try (function () return pl:isnil () end) == false then
            e.id = try (function () return pl:unique_id () end)
            e.instrument = plugin_is_instrument (pl)
            e.name = e.name or try (function () return pl:name () end)
            -- the preset last loaded (Stem knows how some presets sound
            -- against the written pitch: stem/sounds.py)
            local lp = try (function () return pl:last_preset () end)
            if lp and lp.valid and lp.label and lp.label ~= "" then e.preset = lp.label end
        end
        out[#out+1] = e
    end
    return out
end

local function session_meter ()
    local m = try (function () return Temporal.TempoMap.read ():meter_at (Temporal.timepos_t (0)) end)
    if not m then return nil end
    local d = try (function () return m:divisions_per_bar () end)
    local n = try (function () return m:note_value () end)
    if not finite (d) or not finite (n) or d <= 0 or n <= 0 then return nil end
    return string.format ("%d/%d", math.floor (d + 0.5), math.floor (n + 0.5))
end

local function session_markers (sr)
    local out = {}
    local list = try (function () return Session:locations ():list () end)
    if not list then return out end
    for l in list:iter () do
        local mark  = try (function () return l:is_mark () end) == true
        local range = try (function () return l:is_range_marker () end) == true
        local xrun  = try (function () return l:is_xrun () end) == true
        if (mark or range) and not xrun then
            local s = try (function () return l:start ():samples () end)
            if finite (s) then
                local e = { name = try (function () return l:name () end) or "",
                            kind = mark and "mark" or "range",
                            position = s / sr }
                local t = try (sample_to_tick, s)
                if finite (t) then e.beat = round4 (t / TPB) end
                if range then
                    local en = try (function () return l:_end ():samples () end)
                    if finite (en) then e.end_position = en / sr end
                end
                out[#out+1] = e
            end
        end
    end
    table.sort (out, function (a, b) return a.position < b.position end)
    return out
end

-- ======================================================================
-- Buses: group tracks so one insert (a filter, a pump, a compressor, a
-- saturator) works on all of them at once, the way a producer builds a
-- "music bus" with everything but the kick on it.
--
-- LIVE (2026-10-20, 9.8): Session:new_audio_route takes the same route
-- group argument as new_midi_track, and a bare nil there segfaults 9.8 like
-- it did for tracks (no_route_group () above). Ports have no
-- get_connections in Lua, so what an output feeds is read with
-- Port:connected_to against every route's audio inputs. A new bus comes up
-- connected to the Master (auto-connect).

local function port_targets (p)
    local cs = {}
    for r in Session:get_routes ():iter () do
        local inp = r:input ()
        for i = 0, inp:n_ports ():n_audio () - 1 do
            local q = inp:audio (i)
            if p:connected_to (q:name ()) then cs[#cs + 1] = q:name () end
        end
    end
    return cs
end

local function output_targets (route)
    local saved = {}
    local o = route:output ()
    for i = 0, o:n_ports ():n_audio () - 1 do
        saved[i] = port_targets (o:audio (i))
    end
    return saved
end

local function restore_outputs (route, saved)
    local o = route:output ()
    o:disconnect_all (nil)
    for i = 0, o:n_ports ():n_audio () - 1 do
        for _, name in ipairs (saved[i] or {}) do o:audio (i):connect (name) end
    end
end

-- the routes a route's audio output feeds, by name ("Master", "Music")
local function feeds (route)
    local names, seen = {}, {}
    local o = route:output ()
    for i = 0, o:n_ports ():n_audio () - 1 do
        for _, pn in ipairs (port_targets (o:audio (i))) do
            local rn = pn:match ("^(.*)/[^/]*$") or pn
            if not seen[rn] then seen[rn] = true; names[#names + 1] = rn end
        end
    end
    return names
end

local function connect_into (route, dest)
    local o, inp = route:output (), dest:input ()
    local n_in = inp:n_ports ():n_audio ()
    if n_in == 0 then fail (dest:name () .. " has no audio inputs") end
    o:disconnect_all (nil)
    for i = 0, o:n_ports ():n_audio () - 1 do
        local rv = o:audio (i):connect (inp:audio (i % n_in):name ())
        if rv ~= 0 then fail ("Ardour refused to connect " .. route:name () .. " to " .. dest:name ()) end
    end
end

local function is_bus (r)
    return r and not r:isnil () and r:to_track ():isnil () and not r:is_master ()
           and not try (function () return r:is_monitor () end)
end

local function routes_for (ids, what)
    local out = {}
    for _, id in ipairs (ids or {}) do
        local r = find_route (id)
        if not r or r:isnil () then fail ("no such track or bus: " .. tostring (id)) end
        if r:is_master () then fail ("the Master cannot be " .. what) end
        out[#out + 1] = r
    end
    return out
end

-- ======================================================================
-- aux sends: route_sends / add_send / remove_send
-- ======================================================================
--
-- Measured live on stock 8.12 and 9.8 (2026-10-25): Session:add_internal_sends
-- (bus, ARDOUR.Placement.PostFader | PreFader, RouteListPtr) is the path
-- Ardour's own "Send Tracks to Bus" script takes; it adds an InternalSend
-- right after (PostFader) or right before (PreFader) the Fader, makes the
-- bus's internal return if needed, and re-sorts the graph. A second send to
-- the same bus, a send from a bus to itself and a send to the Master are
-- quietly not made (Route::add_aux_send / Session::add_internal_send), so the
-- bridge reads back what is there instead of trusting the call. A new send's
-- level is -inf (gain_control () reads 0.0), so it is set right away.
-- Route:nth_send (n) lists sends only (no plugins); nth_plugin lists plugins
-- only. InternalSend has target_route () but no target_id () in Lua; a
-- Processor has no id () of its own, its Stateful does.

local SEND_FLOOR = 1e-9   -- a coefficient at or under this is -inf dB

local function send_level_db (s)
    local v = try (function () return s:to_send ():gain_control ():get_value () end)
    if not finite (v) or v <= SEND_FLOOR then return nil end
    return math.floor (ARDOUR.DSP.accurate_coefficient_to_dB (v) * 100 + 0.5) / 100
end

local function send_target (s)
    local is = try (function () return s:to_internalsend () end)
    if not is or try (function () return is:isnil () end) ~= false then return nil end
    local t = try (function () return is:target_route () end)
    if not t or try (function () return t:isnil () end) ~= false then return nil end
    return t
end

-- "pre" when the send sits before the route's Fader, "post" after it
local function send_placement (r, s)
    local amp = try (function () return r:amp () end)
    local seen_amp = false
    for i = 0, 127 do
        local p = try (function () return r:nth_processor (i) end)
        if not p or try (function () return p:isnil () end) ~= false then break end
        if amp and try (function () return p:sameinstance (amp) end) then seen_amp = true end
        if try (function () return p:sameinstance (s) end) then
            return seen_amp and "post" or "pre"
        end
    end
    return nil
end

local function each_send (r, fn)
    for i = 0, 63 do
        local s = try (function () return r:nth_send (i) end)
        if not s or try (function () return s:isnil () end) ~= false then break end
        if fn (s, i) then return s end
    end
    return nil
end

-- the route's aux send to dest (one at most: Ardour makes no second one)
local function send_to (r, dest)
    return each_send (r, function (s)
        local t = send_target (s)
        return t ~= nil and t:sameinstance (dest)
    end)
end

local function route_sends (r)
    local out = {}
    each_send (r, function (s)
        local t = send_target (s)
        local lvl = send_level_db (s)
        out[#out + 1] = {
            bus_id    = t and t:name () or nil,
            name      = try (function () return s:display_name () end),
            level_db  = lvl,
            silent    = (lvl == nil),
            active    = try (function () return s:active () end),
            placement = send_placement (r, s),
            internal  = (t ~= nil),
        }
        local c = try (function () return s:to_send ():gain_control () end)
        local st = c and try (function () return c:automation_state () end)
        if st and st ~= ARDOUR.AutoState.Off and (try (function () return c:alist ():size () end) or 0) > 0 then
            out[#out].level_automation = (st == ARDOUR.AutoState.Play) and "play" or tostring (st)
        end
        return false
    end)
    return out
end

-- who sends to bus, at what level: [{track_id, level_db, placement}]
local function sends_into (bus)
    local out = {}
    for r in Session:get_routes ():iter () do
        if not r:sameinstance (bus) then
            local s = send_to (r, bus)
            if s then
                out[#out + 1] = { track_id = r:name (), level_db = send_level_db (s),
                                  placement = send_placement (r, s) }
            end
        end
    end
    return out
end

local function set_send_coef (s, coef)
    local c = s:to_send ():gain_control ()
    c:set_value (coef, PBD.GroupControlDisposition.NoGroup)
    return c:get_value ()
end

local function send_coef (s)
    return try (function () return s:to_send ():gain_control ():get_value () end) or 0
end

-- a send's level lane (its points and mode), so removing a send and undoing
-- that brings the curve back too, and add_send can see a curve that plays
local SL = {}   -- one local: the main chunk is at Lua's 200-local limit
function SL.lane (s)
    local c = try (function () return s:to_send ():gain_control () end)
    if not c then return nil end
    local ev = {}
    for e in c:alist ():events ():iter () do ev[#ev + 1] = { s = e.when:samples (), v = e.value } end
    table.sort (ev, function (a, b) return a.s < b.s end)
    return { events = ev, state = c:automation_state () }
end

function SL.put (s, lane)
    if not lane or #lane.events == 0 then return end
    local c = s:to_send ():gain_control ()
    local al = c:alist ()
    al:clear_list ()
    for _, e in ipairs (lane.events) do al:add (Temporal.timepos_t (to_int (e.s)), e.v, false, false) end
    if c:automation_state () ~= lane.state then c:set_automation_state (lane.state) end
end

function SL.plays (s)
    local lane = SL.lane (s)
    return lane ~= nil and #lane.events > 0 and lane.state == ARDOUR.AutoState.Play
end

local function add_one_send (r, dest, pre)
    local rl = ARDOUR.RouteListPtr ()
    rl:push_back (r)
    Session:add_internal_sends (dest, pre and ARDOUR.Placement.PreFader or ARDOUR.Placement.PostFader, rl)
    return send_to (r, dest)
end

local function send_dest (bus_id)
    local dest = find_route (bus_id or "")
    if not dest or dest:isnil () then fail ("no such bus: " .. tostring (bus_id)) end
    if dest:is_master () then fail ("the Master is not a send target; route_to_bus sends a track's output there") end
    if not dest:to_track ():isnil () then fail (tostring (bus_id) .. " is a track, not a bus; sends go to buses") end
    return dest
end

function handlers.add_send (args)
    local dest = send_dest (args.bus_id)
    local members = routes_for (args.tracks, "a send source")
    if #members == 0 then fail ("no tracks to send from") end
    local db = tonumber (args.level_db)
    if not finite (db) then fail ("bad level_db: " .. tostring (args.level_db)) end
    if db > 6 then fail ("a send level above +6 dB is refused (got " .. tostring (db) .. ")") end
    local want = ARDOUR.DSP.dB_to_coefficient (db)
    -- pre_fader absent: a new send goes post-fader, an existing one stays put
    local pre = args.pre_fader == true
    local asked = (args.pre_fader ~= nil)
    local dest_feeds = {}
    for _, n in ipairs (feeds (dest)) do dest_feeds[n] = true end
    for _, r in ipairs (members) do
        if r:sameinstance (dest) then fail ("a bus cannot send to itself") end
        if dest_feeds[r:name ()] then
            fail (dest:name () .. " feeds " .. r:name () .. "; a send back would loop")
        end
        local cur = send_to (r, dest)
        if cur and SL.plays (cur) then
            -- under Play the curve sets the level and a new value would be
            -- written and then ignored (the same rule as set_track_gain)
            fail (r:name () .. "'s send to " .. dest:name () .. " has a level curve playing; "
                  .. "change it with write_automation (parameter send), or remove the curve "
                  .. "(no points, clear all) first")
        end
    end
    assert_no_open_command ()
    local dest_key = object_key (dest)
    local done, rows = {}, {}
    local ok, err = pcall (function ()
        for _, r in ipairs (members) do
            local s = send_to (r, dest)
            local rec = { key = object_key (r), new = (s == nil) }
            if s then
                rec.prior = send_coef (s)
                rec.placement = send_placement (r, s)
            else
                s = add_one_send (r, dest, pre)
                if not s then fail ("Ardour did not add a send from " .. r:name () .. " to " .. dest:name ()) end
                rec.placement = send_placement (r, s)
            end
            done[#done + 1] = rec
            set_send_coef (s, want)
            local row = { track_id = r:name (), level_db = send_level_db (s), added = rec.new,
                          placement = rec.placement }
            if not rec.new then
                row.previous_level_db = (rec.prior > SEND_FLOOR)
                    and math.floor (ARDOUR.DSP.accurate_coefficient_to_dB (rec.prior) * 100 + 0.5) / 100 or nil
                if asked and pre ~= (rec.placement == "pre") then
                    row.note = "the send was already there " .. tostring (rec.placement)
                               .. "-fader; its level changed, its place did not"
                end
            end
            rows[#rows + 1] = row
        end
    end)
    local function revert ()
        local d = route_by_key (dest_key)
        for i = #done, 1, -1 do
            local rec = done[i]
            local r = route_by_key (rec.key)
            local s = (r and d) and send_to (r, d) or nil
            if s then
                if rec.new then r:remove_processor (s, nil, true)
                else set_send_coef (s, rec.prior) end
            end
        end
    end
    if not ok then revert (); fail (tostring (err)) end
    local names = {}
    for _, r in ipairs (members) do names[#names + 1] = r:name () end
    local action_id = journal_push ("send " .. table.concat (names, ", ") .. " to " .. dest:name (), {
        check = function ()
            local d = route_by_key (dest_key)
            if not d then return false, "the bus is gone" end
            for _, rec in ipairs (done) do
                local r = route_by_key (rec.key)
                if not r then return false, "a sending track is gone" end
                if not send_to (r, d) then return false, "a send was already removed" end
            end
            return true
        end,
        inverse = revert,
    })
    return { ok = true, action_id = action_id, undoable = true, bus_id = dest:name (),
             sends = rows, sent_from = sends_into (dest) }
end

function handlers.remove_send (args)
    local dest = send_dest (args.bus_id)
    local members = routes_for (args.tracks, "a send source")
    if #members == 0 then fail ("no tracks named") end
    local found = {}
    for _, r in ipairs (members) do
        local s = send_to (r, dest)
        if not s then fail (r:name () .. " has no send to " .. dest:name ()) end
        found[#found + 1] = { r = r, s = s, key = object_key (r), coef = send_coef (s),
                              pre = (send_placement (r, s) == "pre"), lane = SL.lane (s),
                              active = try (function () return s:active () end) }
    end
    assert_no_open_command ()
    local dest_key = object_key (dest)
    local removed = {}
    for _, f in ipairs (found) do
        local rv = f.r:remove_processor (f.s, nil, true)
        if rv ~= 0 or send_to (f.r, dest) then
            -- put back what was taken so far
            for _, g in ipairs (removed) do
                local s = add_one_send (g.r, dest, g.pre)
                if s then set_send_coef (s, g.coef); SL.put (s, g.lane) end
            end
            fail ("Ardour did not remove the send from " .. f.r:name ())
        end
        removed[#removed + 1] = f
    end
    local names = {}
    for _, f in ipairs (found) do names[#names + 1] = f.r:name () end
    local action_id = journal_push ("remove send " .. table.concat (names, ", ") .. " to " .. dest:name (), {
        check = function ()
            local d = route_by_key (dest_key)
            if not d then return false, "the bus is gone" end
            for _, f in ipairs (found) do
                local r = route_by_key (f.key)
                if not r then return false, "a track is gone" end
                if send_to (r, d) then return false, "a send to the bus is there again" end
            end
            return true
        end,
        inverse = function ()
            local d = route_by_key (dest_key)
            for _, f in ipairs (found) do
                local r = route_by_key (f.key)
                local s = (r and d) and add_one_send (r, d, f.pre) or nil
                if s then set_send_coef (s, f.coef); SL.put (s, f.lane) end
            end
        end,
    })
    return { ok = true, action_id = action_id, undoable = true, bus_id = dest:name (), tracks = names }
end

local function bus_list ()
    local out = {}
    for r in Session:get_routes ():iter () do
        if is_bus (r) then
            local fed = {}
            for t in Session:get_routes ():iter () do
                if not t:sameinstance (r) then
                    for _, n in ipairs (feeds (t)) do
                        if n == r:name () then fed[#fed + 1] = t:name () end
                    end
                end
            end
            out[#out + 1] = {
                bus_id  = r:name (), name = r:name (),
                muted   = r:muted (),
                gain_db = ARDOUR.DSP.accurate_coefficient_to_dB (r:gain_control ():get_value ()),
                plugins = route_plugins (r),
                inputs  = fed,
                feeds   = feeds (r),
                sends   = try (route_sends, r),
                sent_from = try (sends_into, r),
            }
        end
    end
    return out
end

function handlers.get_buses (args)
    return { buses = bus_list () }
end

function handlers.create_bus (args)
    local name = tostring (args.name or "")
    if name == "" then fail ("a bus needs a name") end
    if find_route (name) then fail ("a track or bus named \"" .. name .. "\" already exists") end
    local members = routes_for (args.tracks, "routed into a bus")
    assert_no_open_command ()
    local okg, grp = pcall (function () return ARDOUR.RouteGroup () end)
    if not okg then grp = nil end
    local rl = Session:new_audio_route (2, 2, grp, 1, name,
                                        ARDOUR.PresentationInfo.Flag.AudioBus,
                                        ARDOUR.PresentationInfo.max_order)
    local bus
    for r in rl:iter () do bus = r end
    if not bus or bus:isnil () then fail ("Ardour did not create the bus") end
    local saved = {}
    local ok, err = pcall (function ()
        for _, r in ipairs (members) do
            saved[#saved + 1] = { key = object_key (r), out = output_targets (r) }
            connect_into (r, bus)
        end
    end)
    if not ok then
        for _, s in ipairs (saved) do
            local r = route_by_key (s.key); if r then restore_outputs (r, s.out) end
        end
        Session:remove_route (bus)
        fail (tostring (err))
    end
    local key = object_key (bus)
    local action_id = journal_push ("create bus " .. name, {
        check = function ()
            if not route_by_key (key) then return false, "the bus is gone" end
            return true
        end,
        inverse = function ()
            for _, s in ipairs (saved) do
                local r = route_by_key (s.key); if r then restore_outputs (r, s.out) end
            end
            local b = route_by_key (key)
            if b then Session:remove_route (b) end
        end,
    })
    local names = {}
    for _, r in ipairs (members) do names[#names + 1] = r:name () end
    return { ok = true, action_id = action_id, undoable = true, bus_id = bus:name (),
             tracks = names, feeds = feeds (bus) }
end

function handlers.route_to_bus (args)
    local dest = find_route (args.bus_id or "")
    if not dest or dest:isnil () then fail ("no such bus: " .. tostring (args.bus_id)) end
    if not dest:to_track ():isnil () then fail (tostring (args.bus_id) .. " is a track, not a bus") end
    local members = routes_for (args.tracks, "routed")
    if #members == 0 then fail ("no tracks to route") end
    for _, r in ipairs (members) do
        if r:sameinstance (dest) then fail ("a bus cannot feed itself") end
    end
    assert_no_open_command ()
    local saved = {}
    local ok, err = pcall (function ()
        for _, r in ipairs (members) do
            saved[#saved + 1] = { key = object_key (r), out = output_targets (r) }
            connect_into (r, dest)
        end
    end)
    if not ok then
        for _, s in ipairs (saved) do
            local r = route_by_key (s.key); if r then restore_outputs (r, s.out) end
        end
        fail (tostring (err))
    end
    local names = {}
    for _, r in ipairs (members) do names[#names + 1] = r:name () end
    local action_id = journal_push ("route " .. table.concat (names, ", ") .. " to " .. dest:name (), {
        check = function ()
            for _, s in ipairs (saved) do
                if not route_by_key (s.key) then return false, "a routed track is gone" end
            end
            return true
        end,
        inverse = function ()
            for _, s in ipairs (saved) do
                local r = route_by_key (s.key); if r then restore_outputs (r, s.out) end
            end
        end,
    })
    return { ok = true, action_id = action_id, undoable = true, bus_id = dest:name (), tracks = names }
end

-- Meter changes later in the song (2026-10-25). Stem writes one meter, at the
-- start, and counts every bar in it. A meter change a user makes in Ardour
-- later in the song would make Stem's bar numbers wrong from there on, without
-- a word. Live 8.12/9.8: the tempo map has no list of its meter points in Lua
-- (no meters (), no get_state ()), so they are found by reading meter_at every
-- half beat; at the exact beat of a change meter_at still reads the old meter,
-- and bbt_at counts bars in each meter, so the bar a change opens is read
-- from bbt_at.
local function meter_changes (max_beats)
    local out = {}
    pcall (function ()
        local m = Temporal.TempoMap.read ()
        local function pos (b) return Temporal.timepos_t.from_ticks (math.floor (b * TPB + 0.5)) end
        local function at (b)
            local x = m:meter_at (pos (b))
            return math.floor (x:divisions_per_bar () + 0.5), math.floor (x:note_value () + 0.5)
        end
        local pd, pn = at (0)
        local b = 0.5
        while b <= max_beats do
            local d, n = at (b)
            if d ~= pd or n ~= pn then
                local s = m:bbt_at (pos (b)):str ()
                local bar, beat, ticks = string.match (s, "^(%d+)|(%d+)|(%d+)$")
                bar, beat, ticks = tonumber (bar), tonumber (beat), tonumber (ticks)
                local start = b - ((beat - 1) + ticks / TPB) * 4 / n
                out[#out + 1] = { bar = bar, beat = math.floor (start * 1000 + 0.5) / 1000,
                                  meter = string.format ("%d/%d", d, n) }
                pd, pn = d, n
            end
            b = b + 0.5
        end
    end)
    return out
end

function handlers.get_session_overview (args)
    local tracks = {}
    for r in Session:get_routes ():iter () do
        local tr = r:to_track ()
        if not tr:isnil () then
            local plugins = route_plugins (r)
            local instrument
            for _, p in ipairs (plugins) do
                if p.instrument then instrument = p.name break end
            end
            tracks[#tracks+1] = {
                track_id   = r:name (),
                name       = r:name (),
                kind       = (not tr:to_midi_track ():isnil ()) and "midi" or "audio",
                muted      = r:muted (),
                soloed     = try (function () return r:soloed () end),
                gain_db    = ARDOUR.DSP.accurate_coefficient_to_dB (r:gain_control ():get_value ()),
                pan        = route_pan (r),
                has_panner = route_pan (r) ~= nil,
                plugins    = plugins,
                instrument = instrument,
                output     = try (function () return feeds (r) end),
                sends      = try (route_sends, r),
            }
        end
    end
    local sr = sample_rate ()
    return {
        name             = Session:name (),
        tempo            = tempo_bpm (),
        meter            = session_meter (),
        sample_rate      = sr,
        playhead_seconds = Session:transport_sample () / sr,
        tracks           = tracks,
        buses            = try (bus_list),
        markers          = session_markers (sr),
        -- 1024 beats: 256 bars of 4/4 (each read is one meter_at call)
        meter_changes    = meter_changes (tonumber (args.meter_scan_beats) or 1024),
    }
end

-- Instruments Stem knows by URI.
local GMSYNTH_URI = "http://gareus.org/oss/lv2/gmsynth"   -- GM synth, embedded SoundFont
local FLUID_URI   = "urn:ardour:a-fluidsynth"             -- silent until an .sf2 is loaded

-- AVL Drumkits (x42, avldrums.lv2): sampled acoustic kits. Ardour's own
-- binaries bundle them; on Debian/Ubuntu they are the separate avldrums.lv2
-- package. They map notes by GM drum number and ignore the MIDI channel
-- (avldrums.c: assign_channel (note) for every note on/off; program change,
-- pitch bend and pressure are dropped), so drum notes sound on channel 0 as
-- well as on GM's channel 10. The *Multi variants have one output per drum and
-- are left out: on a stereo track they would need routing. Order = preference.
local AVL_PREFIX = "http://gareus.org/oss/lv2/avldrums#"
local DRUM_KITS = {
    AVL_PREFIX .. "BlackPearl",
    AVL_PREFIX .. "RedZeppelin",
    AVL_PREFIX .. "BlondeBop",
    AVL_PREFIX .. "BlondeBopHR",
    AVL_PREFIX .. "BuskmansHoliday",
}

-- drumkv1 plays whatever samples a preset loads; "Stem ... Kit" presets
-- (written by `python -m stem.kits install` from Hydrogen's drum kits) map
-- them to General MIDI drum notes, so they are drum kits like AVL's
local DRUMKV1_URI = "http://drumkv1.sourceforge.net/lv2"
local function is_stem_kit_preset (uri, preset)
    return uri == DRUMKV1_URI and type (preset) == "string"
        and string.sub (preset, 1, 5) == "Stem " and string.sub (preset, -4) == " Kit"
end

local function is_drum_kit_uri (uri)
    for _, k in ipairs (DRUM_KITS) do
        if uri == k then return true end
    end
    return false
end

local function lv2_info (uri)
    local info = ARDOUR.LuaAPI.new_plugin_info (uri, ARDOUR.PluginType.LV2)
    if info and not info:isnil () then return info end
    return nil
end

local function drum_kit_info ()
    for _, uri in ipairs (DRUM_KITS) do
        local info = lv2_info (uri)
        if info then return info end
    end
    return nil
end

local function instrument_catalog ()
    local out, seen = {}, {}
    for info in ARDOUR.LuaAPI.list_plugins ():iter () do
        if info_is_instrument (info) then
            -- PluginManager::plugin_type_name(PluginType, bool short_name = true)
            -- (plugin_manager.h:123), bound as ARDOUR.PluginType.name
            -- (luabindings.cc:2418). LuaBridge's Stack<bool>::get on a MISSING
            -- argument returns lua_toboolean(none) == false, so calling it with
            -- one argument silently asked for the LONG name. Pass it explicitly.
            local plugin_type = ARDOUR.PluginType.name (info.type, true)
            local key = plugin_type .. ":" .. info.unique_id
            if not seen[key] then
                seen[key] = true
                local presets = {}
                local ok_presets, available = pcall (function () return info:get_presets () end)
                if ok_presets and available then
                    for preset in available:iter () do
                        presets[#presets + 1] = preset.label
                    end
                end
                local entry = {
                    id       = info.unique_id,
                    name     = info.name,
                    creator  = info.creator,
                    category = info.category,
                    type     = plugin_type,
                    presets  = presets,
                }
                if is_drum_kit_uri (info.unique_id) then
                    entry.drum_kit = true
                    entry.note = "Drum kit: GM drum notes (36 kick, 38 snare, 42 hat) "
                        .. "on any MIDI channel."
                elseif string.sub (info.unique_id, 1, #AVL_PREFIX) == AVL_PREFIX
                       and string.sub (info.unique_id, -5) == "Multi" then
                    entry.note = "Multi-output drum kit (one output per drum, for "
                        .. "mixing drums separately); pick the stereo version for a "
                        .. "normal drum track."
                elseif info.unique_id == DRUMKV1_URI then
                    local kits = {}
                    for _, p in ipairs (presets) do
                        if is_stem_kit_preset (DRUMKV1_URI, p) then kits[#kits + 1] = p end
                    end
                    if #kits > 0 then
                        entry.drum_kit_presets = kits
                        entry.note = "Sample player. Its \"Stem ... Kit\" presets are electronic "
                            .. "drum kits on GM drum notes (36 kick, 39 clap, 42/46 hats, 82 "
                            .. "shaker, congas, bongos): pick one as the preset for house, "
                            .. "techno and other electronic grooves. Silent with no preset."
                    else
                        entry.note = "Sample player: silent until samples are loaded. "
                            .. "`python -m stem.kits install` (with hydrogen-drumkits "
                            .. "installed) adds electronic drum kit presets."
                    end
                elseif info.unique_id == FLUID_URI then
                    entry.note = "Loads no sound by itself: it is silent until a "
                        .. "SoundFont (.sf2) is loaded in its window. Not a good pick."
                end
                out[#out + 1] = entry
            end
        end
    end
    table.sort (out, function (a, b) return string.lower (a.name) < string.lower (b.name) end)
    return out
end

-- What actually plays the "gm:<program>" and "gm:drums" ids
-- create_midi_track accepts, so the Python side only offers them when
-- something will play them (live 2026-10-10: stock Debian Ardour has
-- a-fluidsynth but no GMSynth, and every gm: id came out as Reasonable Synth).
local function general_midi_support ()
    local gm   = lv2_info (GMSYNTH_URI)
    local kit  = drum_kit_info ()
    local drums = nil
    if kit then
        drums = { id = kit.unique_id, name = kit.name, any_channel = true }
    elseif gm then
        drums = { id = gm.unique_id, name = gm.name, any_channel = false, channel = 9 }
    end
    return {
        programs = gm and { id = gm.unique_id, name = gm.name } or nil,
        drums    = drums,
    }
end

function handlers.list_instruments (args)
    return { instruments = instrument_catalog (), general_midi = general_midi_support () }
end

local function find_instrument (instrument_id)
    if not instrument_id or instrument_id == "" then return nil end
    for info in ARDOUR.LuaAPI.list_plugins ():iter () do
        if info_is_instrument (info) and
           (info.unique_id == instrument_id or info.name == instrument_id) then
            return info
        end
    end
    return nil
end

-- Default instrument order, matching Ardour's own (InstrumentSelector /
-- share/scripts/_route_template_generic_midi.lua:55-58): GMSynth first, then
-- Reasonable Synth.
--
-- a-fluidsynth is DELIBERATELY excluded as a default. It instantiates with NO
-- soundfont loaded and emits silence until the user drags in an .sf2.
local AUDIBLE_DEFAULTS = {
    GMSYNTH_URI,                               -- GMSynth: GM + embedded SF
    "https://community.ardour.org/node/7596",  -- Reasonable Synth: built-in
}

local function audible_default_info ()
    for _, uri in ipairs (AUDIBLE_DEFAULTS) do
        local info = ARDOUR.LuaAPI.new_plugin_info (uri, ARDOUR.PluginType.LV2)
        if info and not info:isnil () then return info end
    end
    return nil
end

-- "No route group" for Session:new_midi_track. The parameter is RouteGroup*
-- in 8.x, where nil is the null pointer (8.12's own share/scripts/
-- add_audio_track.lua passes nil) and ARDOUR.RouteGroup is not callable
-- ("attempt to call a table value (field 'RouteGroup')"). In 9.x it is
-- shared_ptr<RouteGroup>: a bare nil there made real Ardour 9.8 segfault
-- ("ArdourGUI: segfault at 0 ... in libardour.so.3.0.0"), and 9.8's own
-- scripts pass ARDOUR.RouteGroup (), the bound nil-shared_ptr constructor.
-- A MIDI track whose instrument Ardour does not flag as one gets NO audio
-- outputs: strict I/O keeps a plugin's outputs to the track's inputs unless
-- the plugin is an instrument, and a MIDI track has no audio inputs. Live
-- 2026-10-21 on stock 8.12 and 9.8 without the LV2 spec bundles (Debian's
-- lv2-dev), drumkv1 is such a plugin: the Stem house kit tracks came up with
-- 0 audio outputs, fed nothing, and played silence while every tool call
-- reported success. So such a track is created with strict I/O off, which
-- gives it the plugin's two outputs, auto-connected to the Master. (Turning
-- strict I/O off afterwards with Route:set_strict_io works from an idle
-- session, but straight after the preset load it hung the GUI thread of both
-- 8.12 and 9.8, so it is not done here.)
local function wants_loose_io (info)
    if not info then return false end
    local ok, flagged = pcall (function () return info:is_instrument () end)
    return not (ok and flagged) and info_is_instrument (info)
end

local function audio_output_count (route)
    return try (function () return route:output ():n_ports ():n_audio () end)
end

local function no_route_group ()
    local ok, g = pcall (function () return ARDOUR.RouteGroup () end)
    if ok and g ~= nil then return g end
    return nil
end

-- Starting fader for a track that loads a sampled drum kit, in dB.
-- AVL Drumkits' samples are recorded hot, Stem's synths are not: in the two
-- default beats measured from exports on 8.12 and 9.8 (LIVE_ARDOUR.md,
-- 2026-10-14), with every fader at 0 dB the chords sat 8 LU under the kit
-- (K-weighted) and the bass 5.5-7 LU under. Turning the loud source down,
-- rather than the quiet ones up, keeps the mix's headroom: at -4 dB the kit
-- leads, bass sits 1.4-3 LU under and chords 4 LU under
-- (measured the same way after the change).
local KIT_START_GAIN_DB = -4

function handlers.create_midi_track (args)
    local name         = args.name or "Stem MIDI"
    local requested_id = args.instrument_id or ""
    local gm_program   = tonumber (string.match (requested_id, "^gm:(%d+)$"))
    local gm_drums     = requested_id == "gm:drums"
    local instrument   = nil
    local is_gm_synth  = false

    if requested_id ~= "" and not gm_program and not gm_drums then
        instrument = find_instrument (requested_id)
    end

    -- "gm:drums": a sampled drum kit first (it plays drum notes on any
    -- channel), then GMSynth (drums only on channel 10 = 9 here), then the
    -- default below, which plays drum notes as pitched tones.
    if gm_drums then
        instrument = drum_kit_info ()
    end

    if (not instrument or instrument:isnil ()) and (gm_program or gm_drums) then
        local gm = lv2_info (GMSYNTH_URI)
        if gm then
            instrument  = gm
            is_gm_synth = true
        end
    end

    if not instrument or instrument:isnil () then
        instrument  = audible_default_info ()
        is_gm_synth = instrument and not instrument:isnil ()
            and instrument.unique_id == GMSYNTH_URI
    end

    local has_instrument = instrument and not instrument:isnil ()
    if not has_instrument then
        -- ARDOUR.PluginInfo() is the bound nil-shared_ptr constructor
        -- (luabindings.cc:1147-1148, .addNilPtrConstructor()) and is exactly how
        -- share/scripts/_route_template_generic_midi.lua:68 expresses
        -- "no instrument".
        instrument = ARDOUR.PluginInfo ()
    end

    -- Session::new_midi_track — VERIFIED. session.h:744 (8.12) / :808 (9.8):
    --   (ChanCount in, ChanCount out, bool strict_io, shared_ptr<PluginInfo>,
    --    Plugin::PresetRecord*, RouteGroup*, uint32_t how_many,
    --    string name_template, PresentationInfo::order_t, TrackMode,
    --    bool input_auto_connect, bool trigger_visibility = false)
    -- Argument order and types below match share/scripts/_rgh_midi_track_trick.lua:61
    -- and _route_template_generic_midi.lua:71 exactly. The 12th parameter is
    -- omitted; LuaBridge's Stack<bool>::get on a missing index is
    -- lua_toboolean(none) == false (libs/lua/LuaBridge/detail/Stack.h:607), which
    -- is the C++ default. The 6th parameter changed C++ type between 8 and 9
    -- (RouteGroup* -> shared_ptr<RouteGroup>): see no_route_group() — a bare
    -- nil there segfaults real Ardour 9.8.
    local loose_io = has_instrument and wants_loose_io (instrument)
    local tl = Session:new_midi_track (
        ARDOUR.ChanCount (ARDOUR.DataType ("midi"), 1),
        ARDOUR.ChanCount (ARDOUR.DataType ("audio"), 2),
        not loose_io, instrument, nil,
        no_route_group (), 1, name, ARDOUR.PresentationInfo.max_order,
        ARDOUR.TrackMode.Normal, true)

    for t in tl:iter () do
        local preset_loaded  = false
        local program_loaded = false
        -- program / preset setup can throw; the track already exists by
        -- then, so a failure removes it again (no half-made track, no entry)
        local setup_ok, setup_err = pcall (function ()
            if has_instrument and is_gm_synth and gm_program then
                -- to_plugininsert is the current cast name; to_insert is marked
                -- deprecated in both versions (luabindings.cc:1868 / :1912).
                local insert = route_instrument (t):to_plugininsert ()
                if not insert:isnil () then
                    local parser = ARDOUR.RawMidiParser ()
                    parser:process_byte (0xC0)
                    if parser:process_byte (gm_program) then
                        program_loaded = insert:write_immediate_event (
                            Evoral.EventType.MIDI_EVENT,
                            parser:buffer_size (), parser:midi_buffer ())
                    end
                end
            end
            if has_instrument and args.preset and args.preset ~= "" then
                local insert = route_instrument (t):to_plugininsert ()
                if not insert:isnil () then
                    local plugin = insert:plugin (0)
                    if not plugin:isnil () then
                        local preset = plugin:preset_by_label (args.preset)
                        if preset and preset.valid then
                            plugin:load_preset (preset)
                            preset_loaded = true
                        end
                    end
                end
            end
        end)
        if not setup_ok then
            pcall (function () Session:remove_route (t) end)
            fail ("track setup failed, track removed again: " .. tostring (setup_err))
        end
        if has_instrument then
            if audio_output_count (t) == 0 then
                pcall (function () Session:remove_route (t) end)
                fail (instrument.name .. " gave the track no audio output, so it would be "
                      .. "silent; track removed again")
            end
        end
        local is_kit = has_instrument and (is_drum_kit_uri (instrument.unique_id)
                       or (preset_loaded and is_stem_kit_preset (instrument.unique_id, args.preset)))
        local gm_downgraded = (gm_program or gm_drums) and not is_gm_synth and not is_kit
        -- A sampled kit starts its fader lower (KIT_START_GAIN_DB, why there).
        -- Set before the journal entry: undo of the creation removes the
        -- track, so the starting level needs no step of its own.
        local starting_gain_db = nil
        if is_kit then
            local ok = pcall (function ()
                t:gain_control ():set_value (ARDOUR.DSP.dB_to_coefficient (KIT_START_GAIN_DB),
                                             PBD.GroupControlDisposition.NoGroup)
            end)
            if ok then starting_gain_db = KIT_START_GAIN_DB end
        end
        -- Journal: Ardour cannot undo track creation (see UNDO above), so the
        -- inverse is removing the route again — refused if the track has
        -- since gained content, because then removing it would destroy work
        -- that is not Stem's (Stem's own later edits on it are undone first:
        -- the journal is last-in, first-out).
        local key, tname = object_key (t), t:name ()
        local action_id = journal_push ("create track " .. tname, {
            check = function ()
                local r = route_by_key (key)
                if not r then return true end   -- already gone: nothing to do
                local tr = r:to_track ()
                if not tr:isnil () then
                    for _ in tr:playlist ():region_list ():iter () do
                        return false, "track '" .. r:name () .. "' now has regions on it that Stem "
                            .. "did not put there; not deleting it"
                    end
                end
                return true
            end,
            inverse = function ()
                local r = route_by_key (key)
                if r then Session:remove_route (r) end
            end,
        })
        local note = nil
        local drum_channel = nil
        if is_kit then
            drum_channel = "any"
        elseif gm_drums and is_gm_synth then
            drum_channel = 9
            note = instrument.name .. " plays drums only on MIDI channel 10: give "
                .. "every drum note channel 9 (insert_drum_pattern does). Notes on "
                .. "other channels play as piano."
        elseif gm_drums and has_instrument then
            note = "No drum instrument is installed (AVL Drumkits or a General MIDI "
                .. "synth), so this track uses " .. instrument.name .. ": the drum "
                .. "notes will play as pitched tones, not drums. Installing AVL "
                .. "Drumkits (on Debian/Ubuntu: apt install avldrums.lv2) and restarting "
                .. "Ardour gives a real kit."
        elseif gm_downgraded and has_instrument then
            note = "No General MIDI synth is installed, so this track uses "
                .. instrument.name .. ". It is audible but plays one generic "
                .. "tone rather than the requested instrument."
        elseif (gm_program or gm_drums) and not has_instrument then
            note = "No instrument is installed, so this track is silent."
        end
        return {
            track_id        = tname,
            instrument      = has_instrument,
            instrument_id   = has_instrument and instrument.unique_id or "",
            instrument_name = has_instrument and instrument.name or "",
            requested_id    = requested_id ~= "" and requested_id or nil,
            preset          = preset_loaded and args.preset or "",
            gm_program      = program_loaded and gm_program or nil,
            drum_kit        = is_kit or nil,
            drum_channel    = drum_channel,
            starting_gain_db = starting_gain_db,
            strict_io_off   = loose_io or nil,
            preset_not_loaded = (has_instrument and args.preset and args.preset ~= ""
                                 and not preset_loaded) and args.preset or nil,
            action_id       = action_id,
            undoable        = true,
            note            = note,
        }
    end
    fail ("track creation returned empty list")
end


function handlers.delete_track (args)
    local route = find_route (args.track_id)
    if not route then
        fail ("track not found: " .. tostring (args.track_id))
    end
    -- Not journaled and not undoable: Ardour itself cannot undo a route
    -- removal (the GUI's prompt says so, editor_ops.cc:8018 in 9.8), and the
    -- Python side records no action for it, so the journals stay aligned.
    Session:remove_route (route)
    return { ok = true, track_id = args.track_id, undoable = false }
end

local function new_audible_proc ()
    for _, uri in ipairs (AUDIBLE_DEFAULTS) do
        local proc = ARDOUR.LuaAPI.new_plugin (Session, uri, ARDOUR.PluginType.LV2, "")
        if proc and not proc:isnil () then return proc, uri end
    end
    return nil, nil
end

local function instrument_is_silent_fluid (route)
    local cur = route_instrument (route)
    if cur:isnil () then return false, cur end
    local pi = cur:to_plugininsert ()
    if pi:isnil () then return false, cur end
    local pl = pi:plugin (0)
    if pl:isnil () then return false, cur end
    return pl:unique_id () == FLUID_URI, cur
end

function handlers.add_instrument (args)
    local route = find_route (args.track_id)
    if not route then fail ("track not found: " .. tostring (args.track_id)) end
    -- Processor changes never reach Ardour's undo history (see UNDO above).
    -- This handler journals an inverse ONLY when the caller asks for it
    -- (args.journal == true): ArdourBridge records no action for
    -- add_instrument today, and an entry it does not know about would make
    -- its next undo pop the wrong thing.
    local want_journal = (args.journal == true)
    local silent, cur = instrument_is_silent_fluid (route)
    if not cur:isnil () and not silent then
        local out = { track_id = args.track_id, instrument = true, already = true, undoable = want_journal }
        if want_journal then out.action_id = journal_noop ("add instrument (none needed)") end
        return out
    end
    local proc, uri = new_audible_proc ()
    if not proc then fail ("no audible instrument plugin available") end
    local key = object_key (route)
    if silent then
        local rv = route:replace_processor (cur, proc, nil)
        if rv ~= 0 then fail ("replace_processor failed (" .. tostring (rv) .. ")") end
        local out = { track_id = args.track_id, instrument = true, replaced = true,
                      instrument_id = uri, undoable = want_journal }
        if want_journal then
            out.action_id = journal_push ("replace instrument on " .. args.track_id, {
                check = function ()
                    local r = route_by_key (key)
                    if not r then return false, "the track is gone" end
                    local now = route_instrument (r)
                    if now:isnil () or not now:sameinstance (proc) then
                        return false, "the instrument on that track has been changed since"
                    end
                    return true
                end,
                inverse = function ()
                    local r = route_by_key (key)
                    local rv2 = r:replace_processor (proc, cur, nil)
                    if rv2 ~= 0 then fail ("could not put the previous instrument back (" .. tostring (rv2) .. ")") end
                end,
            })
        end
        return out
    end
    route:add_processor_by_index (proc, 0, nil, true)
    local out = { track_id = args.track_id, instrument = true, added = true,
                  instrument_id = uri, undoable = want_journal }
    if want_journal then
        out.action_id = journal_push ("add instrument on " .. args.track_id, {
            check = function ()
                local r = route_by_key (key)
                if not r then return false, "the track is gone" end
                local now = route_instrument (r)
                if now:isnil () or not now:sameinstance (proc) then
                    return false, "the instrument on that track has been changed since"
                end
                return true
            end,
            inverse = function ()
                local r = route_by_key (key)
                local rv2 = r:remove_processor (proc, nil, true)
                if rv2 ~= 0 then fail ("could not remove the instrument (" .. tostring (rv2) .. ")") end
            end,
        })
    end
    return out
end

function handlers.fix_silent_instruments (args)
    -- Same undo story as add_instrument: journaled only on args.journal == true.
    local want_journal = (args.journal == true)
    local fixed, undo_steps = {}, {}
    for r in Session:get_routes ():iter () do
        local tr = r:to_track ()
        if not tr:isnil () and not tr:to_midi_track ():isnil () then
            local silent, cur = instrument_is_silent_fluid (r)
            local key = object_key (r)
            if cur:isnil () then
                local proc, uri = new_audible_proc ()
                if proc then
                    r:add_processor_by_index (proc, 0, nil, true)
                    fixed[#fixed + 1] = { track_id = r:name (), action = "added", instrument_id = uri }
                    undo_steps[#undo_steps + 1] = { key = key, proc = proc }
                end
            elseif silent then
                local proc, uri = new_audible_proc ()
                if proc and r:replace_processor (cur, proc, nil) == 0 then
                    fixed[#fixed + 1] = { track_id = r:name (), action = "replaced", instrument_id = uri }
                    undo_steps[#undo_steps + 1] = { key = key, proc = proc, old = cur }
                end
            end
        end
    end
    -- nothing fixed: nothing to journal (an entry would be an undo that
    -- does nothing)
    local out = { ok = true, fixed = fixed, count = #fixed, undoable = want_journal and #fixed > 0 }
    if want_journal and #fixed > 0 then
        out.action_id = journal_push ("fix silent instruments (" .. #fixed .. ")", {
            check = function ()
                for _, s in ipairs (undo_steps) do
                    local r = route_by_key (s.key)
                    local now = r and route_instrument (r)
                    if not r or now:isnil () or not now:sameinstance (s.proc) then
                        return false, "an instrument Stem added has been changed since"
                    end
                end
                return true
            end,
            inverse = function ()
                for i = #undo_steps, 1, -1 do
                    local s = undo_steps[i]
                    local r = route_by_key (s.key)
                    if s.old then r:replace_processor (s.proc, s.old, nil)
                    else r:remove_processor (s.proc, nil, true) end
                end
            end,
        })
    end
    return out
end

function handlers.diagnose_audio (args)
    local d = {}
    d.sample_rate = sample_rate ()
    local eng = Session:engine ()
    if eng then
        d.engine_running = eng:running ()
        d.backend        = eng:current_backend_name ()
        d.dsp_load       = eng:get_dsp_load ()
    end
    d.transport_rolling = Session:transport_rolling ()
    d.transport_sample  = Session:transport_sample ()
    local master = Session:master_out ()
    if master and not master:isnil () then
        d.master        = master:name ()
        d.master_active = master:active ()
        local o = master:output ()
        d.master_out_ports          = o:n_ports ():n_audio ()
        d.master_out_connected_to_hw = o:physically_connected ()
    else
        d.master = "NONE"
    end
    local r = find_route (args.track_id or "Chords")
    if r then
        d.track        = r:name ()
        d.track_active = r:active ()
        local inst = route_instrument (r)
        d.track_has_instrument = not inst:isnil ()
        if not inst:isnil () then d.instrument_active = inst:active () end
    end
    return d
end

function handlers.get_track_content (args)
    local route = find_route (args.track_id)
    if not route then return { error = "no such track" } end
    local track = route:to_track ()
    if track:isnil () then return { error = "route is not a track" } end
    local regions = {}
    for region in track:playlist ():region_list ():iter () do
        local item = {
            name             = region:name (),
            position_samples = region:position ():samples (),
            length_samples   = region:length ():samples (),
            midi_notes       = 0,
        }
        local mr = region:to_midiregion ()
        if not mr:isnil () then
            local mm = region_model (mr)
            if mm then
                for _ in ARDOUR.LuaAPI.note_list (mm):iter () do
                    item.midi_notes = item.midi_notes + 1
                end
            end
        end
        regions[#regions + 1] = item
    end
    return { track_id = args.track_id, regions = regions }
end

-- ======================================================================
-- Arrangement: list, move and duplicate regions
-- ======================================================================
-- Region identity: Region has no id() of its own in Lua (live 8.12/9.8:
-- "attempt to call a nil value (method 'id')"); its Stateful base does.
local function region_key (r)
    local ok, k = pcall (function () return r:to_stateful ():id ():to_s () end)
    if ok and k then return k end
    return object_key (r)
end

local function is_midi_region (r)
    local ok, mr = pcall (function () return r:to_midiregion () end)
    return ok and mr and not mr:isnil ()
end

-- every region on a track's playlist, sorted by position (index 0 first)
local function track_regions (track)
    local out = {}
    for r in track:playlist ():region_list ():iter () do
        out[#out + 1] = { region = r, pos = r:position ():samples (), key = region_key (r) }
    end
    table.sort (out, function (a, b)
        if a.pos ~= b.pos then return a.pos < b.pos end
        return a.key < b.key
    end)
    return out
end

-- a session-absolute sample position as a beat
local function samples_to_beats (s)
    return sample_to_tick (s) / TPB
end

local function region_info (r, index)
    local frame = region_frame (r)
    local midi = is_midi_region (r)
    local pos_beat = frame.ok and (frame.pos / TPB) or samples_to_beats (r:position ():samples ())
    local len_beats
    if frame.len then len_beats = frame.len / TPB else len_beats = region_len_ticks (r) / TPB end
    local notes = 0
    if midi then
        local mm = region_model (r:to_midiregion ())
        if mm then
            for n in ARDOUR.LuaAPI.note_list (mm):iter () do
                if in_frame (frame, n:time ():to_ticks ()) then notes = notes + 1 end
            end
        end
    end
    return {
        index            = index,
        region_id        = region_key (r),
        name             = r:name (),
        kind             = midi and "midi" or "audio",
        position_beat    = pos_beat,
        length_beats     = len_beats,
        end_beat         = pos_beat + len_beats,
        position_samples = r:position ():samples (),
        length_samples   = r:length ():samples (),
        midi_notes       = notes,
    }
end

local function track_or_fail (track_id)
    local route = find_route (track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (track_id)) end
    local track = route:to_track ()
    if track:isnil () then fail ("not a track: " .. tostring (track_id)) end
    return track
end

local function region_at_index (track, index, what)
    local idx = tonumber (index)
    if idx == nil or idx ~= math.floor (idx) or idx < 0 then
        fail (string.format ("%s: region_index must be a whole number >= 0, got %s", what, tostring (index)))
    end
    local regs = track_regions (track)
    if #regs == 0 then fail (what .. ": that track has no regions") end
    local entry = regs[idx + 1]
    if not entry then
        fail (string.format ("%s: no region %d on that track (it has %d: 0-%d)", what, idx, #regs, #regs - 1))
    end
    return entry.region, idx
end

-- A region named by region_id (stable) or region_index (its place in
-- list_regions). Indexes shift whenever a move or a copy changes the
-- timeline order; the id is Ardour's own PBD::ID of the region
-- (Stateful::id), which a move, a copy elsewhere and Ardour's own undo/redo
-- leave alone (checked live, LIVE_ARDOUR.md). When both are given the id
-- wins: it names exactly the region the caller read, and a stale index is
-- the very case the id is for. The index it has now comes back too.
local function region_ref (track, args, what)
    local rid = args.region_id
    if rid ~= nil and rid ~= "" then
        rid = tostring (rid)
        for i, e in ipairs (track_regions (track)) do
            if e.key == rid then return e.region, i - 1 end
        end
        fail (string.format ("%s: no region with id %s on that track (it was removed or undone, "
            .. "or it is on another track); call list_regions", what, rid))
    end
    if args.region_index == nil then
        fail (what .. ": give region_id (from list_regions) or region_index")
    end
    return region_at_index (track, args.region_index, what)
end

-- A position for Region::set_position / Playlist::add_region in the region's
-- own time domain: beat time for MIDI (as Ardour keeps them, LIVE_ARDOUR.md),
-- audio time for audio (the sample the tempo map puts that beat on).
local function timepos_for (r, ticks)
    if is_midi_region (r) then return Temporal.timepos_t.from_ticks (to_int (ticks)) end
    return Temporal.timepos_t (to_int (tick_to_sample (ticks)))
end

local function region_pos_ticks (r)
    local f = region_frame (r)
    if f.ok then return f.pos end
    return sample_to_tick (r:position ():samples ())
end

local function find_region_by_key (track, key)
    for r in track:playlist ():region_list ():iter () do
        if region_key (r) == key then return r end
    end
    return nil
end

local ONE_TICK = 1   -- position read-back tolerance, ticks


-- move_region(track_id, region_index, to_beat): one reversible command
-- (playlist-level region change, StatefulDiffCommand on the region), one
-- journal entry whose inverse moves it back, refused if the user has moved
-- or removed it since.
function handlers.move_region (args)
    local track = track_or_fail (args.track_id)
    local to_beat = tonumber (args.to_beat)
    if not finite (to_beat) or to_beat < 0 then
        fail ("move_region: bad to_beat " .. tostring (args.to_beat))
    end
    local region, idx = region_ref (track, args, "move_region")
    assert_no_open_command ()
    local key = region_key (region)
    local from_ticks = region_pos_ticks (region)
    local to_ticks = beats_to_ticks (to_beat)
    if to_ticks == from_ticks then
        return { ok = true, moved = false, undoable = true, region_id = key, from_beat = from_ticks / TPB,
                 to_beat = to_beat, action_id = journal_noop ("move region (already there)") }
    end
    local function move_to (r, ticks, label)
        in_transaction (label, function (tx)
            tx.before (r)
            r:set_position (timepos_for (r, ticks))
            local now = region_pos_ticks (r)
            if math.abs (now - ticks) > ONE_TICK + 1 then
                error (string.format ("Ardour did not move the region (asked for beat %s, it is at beat %s)",
                    tostring (ticks / TPB), tostring (now / TPB)), 0)
            end
            tx.after (r)
        end)
    end
    move_to (region, to_ticks, "Stem: move region")
    local landed = region_pos_ticks (region)
    local action_id = journal_push ("move region " .. region:name (), {
        check = function ()
            local r = find_region_by_key (track, key)
            if not r then return false, "that region is no longer on the track" end
            if math.abs (region_pos_ticks (r) - landed) > ONE_TICK then
                return false, "the region has been moved since Stem moved it; not undoing over your change"
            end
            return true
        end,
        inverse = function ()
            move_to (find_region_by_key (track, key), from_ticks, "Stem: undo move region")
        end,
    })
    local now_index
    for i, e in ipairs (track_regions (track)) do if e.key == key then now_index = i - 1 end end
    return { ok = true, moved = true, action_id = action_id, undoable = true, region_id = key,
             region_index_before = idx, region_index_now = now_index,
             region = region_info (region, now_index), from_beat = from_ticks / TPB, to_beat = landed / TPB }
end

-- duplicate_region(track_id, region_index, times = 1, at_beat = nil)
-- Copies go end to end from at_beat (default: the region's own end), the
-- way Ardour's Duplicate places them. Not Playlist:duplicate: from Lua its
-- position-by-reference does not advance, so every copy after the first
-- landed on the same spot (live 8.12 and 9.8, times=2: two copies at b13440).
-- Each copy is RegionFactory.clone_region + Playlist:add_region, all in ONE
-- reversible command on the playlist and ONE journal entry. The copies are
-- found afterwards as "the regions on the playlist that were not there
-- before": for a MIDI clone, the object Lua hands to add_region is not the
-- one that ends up on the playlist (live, both versions: it still read its
-- old position, and its id matched no region on the playlist), so holding
-- on to it identifies nothing. MIDI copies are made with fork = true and are independent:
-- editing the notes of one copy (a fill in the last bar) leaves the others
-- alone. (Live, both versions: copies made with fork = false came out
-- independent too, so Stem offers no "linked" mode.)
local MAX_COPIES = 64

function handlers.duplicate_region (args)
    local track = track_or_fail (args.track_id)
    local times = (args.times == nil) and 1 or tonumber (args.times)
    if not finite (times) or times ~= math.floor (times) or times < 1 or times > MAX_COPIES then
        fail (string.format ("duplicate_region: times must be a whole number 1-%d, got %s",
            MAX_COPIES, tostring (args.times)))
    end
    local region, idx = region_ref (track, args, "duplicate_region")
    local at_ticks
    local len_ticks = region_len_ticks (region)
    if len_ticks <= 0 then fail ("duplicate_region: the region has no length") end
    local midi = is_midi_region (region)
    local len_samples = region:length ():samples ()
    if args.at_beat ~= nil then
        local at = tonumber (args.at_beat)
        if not finite (at) or at < 0 then fail ("duplicate_region: bad at_beat " .. tostring (args.at_beat)) end
        at_ticks = beats_to_ticks (at)
    elseif midi then
        at_ticks = region_pos_ticks (region) + len_ticks
    else
        at_ticks = sample_to_tick (region:position ():samples () + len_samples)
    end
    -- Where copy k goes. MIDI regions keep beat time, so copies sit a
    -- region-length in beats apart. An audio region keeps its length in
    -- samples, so its copies go end to end in samples: across a tempo change
    -- the same audio spans a different number of beats, and spacing by beats
    -- would leave gaps or overlaps.
    local targets = {}
    local at_sample = tick_to_sample (at_ticks)
    for k = 0, times - 1 do
        if midi then
            targets[k + 1] = { ticks = at_ticks + k * len_ticks }
        else
            local smp = at_sample + k * len_samples
            targets[k + 1] = { ticks = sample_to_tick (smp), samples = smp }
        end
    end
    local end_ticks = midi and (at_ticks + times * len_ticks) or sample_to_tick (at_sample + times * len_samples)
    assert_no_open_command ()

    local pl = track:playlist ()
    local existing = {}
    for r in pl:region_list ():iter () do existing[region_key (r)] = true end
    in_transaction ("Stem: duplicate region", function (tx)
        tx.before (pl)
        for k = 0, times - 1 do
            local copy = ARDOUR.RegionFactory.clone_region (region, true, true)
            if not copy or copy:isnil () then error ("Ardour did not copy the region", 0) end
            local tg = targets[k + 1]
            local pos = tg.samples and Temporal.timepos_t (to_int (tg.samples)) or timepos_for (copy, tg.ticks)
            pl:add_region (copy, pos, 1, false)
        end
        tx.after (pl)
    end)
    local copies = {}
    for r in pl:region_list ():iter () do
        local k = region_key (r)
        if not existing[k] then copies[#copies + 1] = { key = k, pos = region_pos_ticks (r) } end
    end
    table.sort (copies, function (a, b) return a.pos < b.pos end)

    local function remove_copies (label)
        in_transaction (label, function (tx)
            tx.before (pl)
            for k = #copies, 1, -1 do
                local r = find_region_by_key (track, copies[k].key)
                if r then pl:remove_region (r) end
            end
            tx.after (pl)
        end)
    end

    -- every copy where it was asked for, or none at all
    local bad = (#copies ~= times) and string.format ("%d copies appeared, %d were asked for", #copies, times) or nil
    if not bad then
        for k, c in ipairs (copies) do
            local want = targets[k].ticks
            if math.abs (c.pos - want) > ONE_TICK + 1 then
                bad = string.format ("copy %d is at beat %s instead of %s", k, tostring (c.pos / TPB),
                                     tostring (want / TPB))
                break
            end
        end
    end
    if bad then
        pcall (remove_copies, "Stem: roll back duplicate region")
        fail ("duplicate_region: " .. bad .. "; the copies were removed again")
    end

    local action_id = journal_push ("duplicate region " .. region:name (), {
        check = function ()
            for _, c in ipairs (copies) do
                local r = find_region_by_key (track, c.key)
                if not r then return false, "a copy Stem made is no longer on the track" end
                if math.abs (region_pos_ticks (r) - c.pos) > ONE_TICK then
                    return false, "a copy Stem made has been moved since; not undoing over your change"
                end
            end
            return true
        end,
        inverse = function () remove_copies ("Stem: undo duplicate region") end,
    })
    local placed, ids = {}, {}
    for _, c in ipairs (copies) do
        placed[#placed + 1] = c.pos / TPB
        ids[#ids + 1] = c.key
    end
    return { ok = true, action_id = action_id, undoable = true, copies = #copies,
             region_id = region_key (region), copy_region_ids = ids,
             copy_start_beats = placed, end_beat = end_ticks / TPB }
end


-- The region's layer, or nil where Ardour cannot say.
local function region_layer (r)
    local ok, l = pcall (function () return r:layer () end)
    if ok then return l end
    return nil
end

-- Puts a region Stem took off the playlist back where it was: the same
-- Region object (so the same id and the same notes) at the same position.
-- Playlist:add_region puts it on the top layer; when it was lower than that
-- before, it is lowered back to its old layer, so what was buried under
-- another region is buried again and what covered it covers it again.
local function put_back_region (pl, r, pos, layer, label)
    in_transaction (label, function (tx)
        tx.before (pl)
        pl:add_region (r, pos, 1, false)
        if layer ~= nil then
            if layer == 0 then
                pcall (function () r:lower_to_bottom () end)
            else
                for _ = 1, 64 do
                    local now = region_layer (r)
                    if now == nil or now <= layer then break end
                    r:lower ()
                end
            end
        end
        tx.after (pl)
    end)
end

-- remove_region(track_id, region_id | region_index): takes one region off
-- the track (its notes with it), as one reversible command. Undo puts the
-- same region back, at the same position and layer, with the same id. For
-- "take the bass out of the chorus" when a whole region is the chorus; to
-- silence a region but keep it, set_region_muted is the gentler edit.
function handlers.remove_region (args)
    local track = track_or_fail (args.track_id)
    local region, idx = region_ref (track, args, "remove_region")
    assert_no_open_command ()
    local key = region_key (region)
    local info = region_info (region, idx)
    local pos = region:position ()
    local layer = region_layer (region)
    local pl = track:playlist ()
    in_transaction ("Stem: remove region", function (tx)
        tx.before (pl)
        pl:remove_region (region)
        tx.after (pl)
    end)
    if find_region_by_key (track, key) then
        fail ("remove_region: Ardour did not remove the region")
    end
    local action_id = journal_push ("remove region " .. region:name (), {
        check = function ()
            if find_region_by_key (track, key) then
                return false, "that region is back on the track already"
            end
            return true
        end,
        inverse = function ()
            put_back_region (pl, region, pos, layer, "Stem: undo remove region")
            if not find_region_by_key (track, key) then
                error ("Ardour did not put the region back", 0)
            end
        end,
    })
    return { ok = true, action_id = action_id, undoable = true, removed = true, region_id = key,
             from_beat = info.position_beat, to_beat = info.end_beat,
             notes_removed = info.midi_notes or 0, regions_left = #track_regions (track) }
end

-- set_region_muted(track_id, region_id | region_index, muted = true): a
-- muted region stays where it is, with its notes, and plays nothing (and
-- hides nothing under it). One reversible command (StatefulDiffCommand on
-- the region); read back, and refused if Ardour did not take it. For a
-- drop, a break, or "no bass in the chorus" without deleting anything.
function handlers.set_region_muted (args)
    local track = track_or_fail (args.track_id)
    local want = args.muted ~= false
    local region, idx = region_ref (track, args, "set_region_muted")
    assert_no_open_command ()
    local key = region_key (region)
    local was = region:muted ()
    local info = region_info (region, idx)
    if was == want then
        return { ok = true, changed = false, undoable = true, region_id = key, muted = want,
                 from_beat = info.position_beat, to_beat = info.end_beat,
                 action_id = journal_noop ((want and "mute" or "unmute") .. " region (already)") }
    end
    local function set_to (r, v, label)
        in_transaction (label, function (tx)
            tx.before (r)
            r:set_muted (v)
            if r:muted () ~= v then
                error (string.format ("Ardour did not %s the region", v and "mute" or "unmute"), 0)
            end
            tx.after (r)
        end)
    end
    set_to (region, want, want and "Stem: mute region" or "Stem: unmute region")
    local action_id = journal_push ((want and "mute region " or "unmute region ") .. region:name (), {
        check = function ()
            local r = find_region_by_key (track, key)
            if not r then return false, "that region is no longer on the track" end
            if r:muted () ~= want then
                return false, "the region's mute has been changed since; not undoing over your change"
            end
            return true
        end,
        inverse = function ()
            set_to (find_region_by_key (track, key), was, "Stem: undo " .. (want and "mute" or "unmute") .. " region")
        end,
    })
    return { ok = true, changed = true, action_id = action_id, undoable = true, region_id = key, muted = want,
             from_beat = info.position_beat, to_beat = info.end_beat, notes = info.midi_notes or 0 }
end

-- split_region(track_id, region_id | region_index, at_beat): Ardour's own
-- split (Playlist:split_region, what the editor's S key does) at a session
-- beat strictly inside the region. The region is replaced by two new ones
-- with new ids, returned in timeline order; a note that crosses the split
-- point stops at it. One reversible command; undo takes the two pieces off
-- and puts the original region back (same id). So a 2-bar drop inside a
-- 4-bar loop copy is a split, then set_region_muted on one piece.
function handlers.split_region (args)
    local track = track_or_fail (args.track_id)
    local at = tonumber (args.at_beat)
    if not finite (at) or at < 0 then fail ("split_region: bad at_beat " .. tostring (args.at_beat)) end
    local region, idx = region_ref (track, args, "split_region")
    assert_no_open_command ()
    local key = region_key (region)
    local start_ticks = region_pos_ticks (region)
    local end_ticks = start_ticks + region_len_ticks (region)
    local at_ticks = beats_to_ticks (at)
    if at_ticks <= start_ticks + ONE_TICK or at_ticks >= end_ticks - ONE_TICK then
        fail (string.format ("split_region: beat %s is not inside that region (it runs from beat %s to %s)",
            tostring (at), tostring (start_ticks / TPB), tostring (end_ticks / TPB)))
    end
    local pos = region:position ()
    local layer = region_layer (region)
    local pl = track:playlist ()
    local existing = {}
    for r in pl:region_list ():iter () do existing[region_key (r)] = true end
    in_transaction ("Stem: split region", function (tx)
        tx.before (pl)
        pl:split_region (region, timepos_for (region, at_ticks))
        tx.after (pl)
    end)
    local pieces = {}
    for r in pl:region_list ():iter () do
        local k = region_key (r)
        if not existing[k] then
            pieces[#pieces + 1] = { key = k, pos = region_pos_ticks (r), len = region_len_ticks (r) }
        end
    end
    table.sort (pieces, function (a, b) return a.pos < b.pos end)
    local function undo_split (label)
        in_transaction (label, function (tx)
            tx.before (pl)
            for k = #pieces, 1, -1 do
                local r = find_region_by_key (track, pieces[k].key)
                if r then pl:remove_region (r) end
            end
            tx.after (pl)
        end)
        if not find_region_by_key (track, key) then
            put_back_region (pl, region, pos, layer, label)
        end
    end
    local bad
    if find_region_by_key (track, key) then
        bad = "the original region is still there"
    elseif #pieces ~= 2 then
        bad = string.format ("%d new regions appeared instead of 2", #pieces)
    elseif math.abs (pieces[1].pos - start_ticks) > ONE_TICK + 1
        or math.abs (pieces[2].pos - at_ticks) > ONE_TICK + 1
        or math.abs (pieces[2].pos + pieces[2].len - end_ticks) > ONE_TICK + 1 then
        bad = string.format ("the pieces are at beats %s+%s and %s+%s",
            tostring (pieces[1].pos / TPB), tostring (pieces[1].len / TPB),
            tostring (pieces[2].pos / TPB), tostring (pieces[2].len / TPB))
    end
    if bad then
        pcall (undo_split, "Stem: roll back split region")
        fail ("split_region: " .. bad .. "; the split was undone")
    end
    local action_id = journal_push ("split region " .. region:name (), {
        check = function ()
            for _, p in ipairs (pieces) do
                local r = find_region_by_key (track, p.key)
                if not r then return false, "a piece of the split is no longer on the track" end
                if math.abs (region_pos_ticks (r) - p.pos) > ONE_TICK
                    or math.abs (region_len_ticks (r) - p.len) > ONE_TICK then
                    return false, "a piece of the split has been moved or resized since; not undoing over your change"
                end
            end
            return true
        end,
        inverse = function ()
            undo_split ("Stem: undo split region")
            if not find_region_by_key (track, key) then error ("Ardour did not put the region back", 0) end
        end,
    })
    local ids = {}
    for _, p in ipairs (pieces) do ids[#ids + 1] = p.key end
    return { ok = true, action_id = action_id, undoable = true, region_id = key, at_beat = at_ticks / TPB,
             new_region_ids = ids,
             pieces = { { region_id = pieces[1].key, from_beat = pieces[1].pos / TPB, to_beat = at_ticks / TPB },
                        { region_id = pieces[2].key, from_beat = at_ticks / TPB,
                          to_beat = (pieces[2].pos + pieces[2].len) / TPB } } }
end

function handlers.repair_midi_region (args)
    local track = find_track (args.track_id)
    if not track or track:isnil () then fail ("no such track") end
    local mt = track:to_midi_track ()
    if mt:isnil () then fail ("not a midi track") end
    local repaired, undo_steps = 0, {}
    for region in mt:playlist ():region_list ():iter () do
        local mr = region:to_midiregion ()
        if not mr:isnil () then
            local mm = region_model (mr)
            local max_beat = 0
            if mm then
                for note in ARDOUR.LuaAPI.note_list (mm):iter () do
                    local finish = (note:time ():to_ticks () + note:length ():to_ticks ()) / TPB
                    if finish > max_beat then max_beat = finish end
                end
            end
            local want = bar_ticks_for_beats (max_beat)
            if region_len_ticks (region) < want then
                -- was a bare set_length: invisible to Ardour's undo. Now a
                -- StatefulDiffCommand in a named command, like a GUI trim.
                local old, reached = extend_region (region, want, "Stem: repair MIDI region")
                undo_steps[#undo_steps + 1] = { region = region, old = old, new = reached }
                repaired = repaired + 1
            end
        end
    end
    local out = { ok = true, repaired = repaired, undoable = (args.journal == true) }
    if args.journal == true then
        out.action_id = journal_push ("repair MIDI regions (" .. repaired .. ")", {
            check = function ()
                for _, s in ipairs (undo_steps) do
                    if math.abs (region_len_ticks (s.region) - s.new) > 1 then
                        return false, "a repaired region has been resized since"
                    end
                end
                return true
            end,
            inverse = function ()
                for i = #undo_steps, 1, -1 do
                    extend_region (undo_steps[i].region, undo_steps[i].old, "Stem: undo repair MIDI region")
                end
            end,
        })
    end
    return out
end

-- Find or create the track's MIDI region, growing it to span beats_needed.
--
-- There is NO region constructor in ARDOUR.LuaAPI and RegionFactory exposes only
-- region_by_id / regions / clone_region to Lua (luabindings.cc:3151-3154 in 8.12,
-- :3283-3286 in 9.8). So a blank MIDI region cannot be made from libardour
-- directly. Four routes, tried in order:
--   1. ARDOUR.LuaAPI.ensure_midi_region — ardour-ai fork only.
--   2. Editor -> MidiTimeAxisView:add_region — Ardour 9 only
--      (luainstance.cc:840 addCast to_midi_time_axis_view, :849 add_region).
--      Absent from 8.12: there is no MidiTimeAxisView binding there at all.
--   3. Track:bounce_range on the still-empty track (bound in both,
--      luabindings.cc:1584 in 8.12). With no endpoint processor it bounces
--      the track's own MIDI playlist; Session::write_one_track (session.cc
--      :6188 in 8.12) makes the source and a whole-file MIDI region for any
--      range with end > start, even with no events in it. A clone of that
--      region added to the playlist is a blank MIDI region of exactly the
--      bars asked for. This is how stock 8.x gets its first region.
--   4. Nothing: say why instead of returning a silent nil.
--
-- UNDO: each route here is its own reversible command, committed before the
-- note diff (commands cannot nest). add_region(..., true) opens and commits
-- "create region" itself (9.8 midi_time_axis.cc:1677-1726); route 3 opens and
-- commits "Stem: create MIDI region" around Playlist:add_region; growing an
-- existing region is extend_region's StatefulDiffCommand. The returned info
-- says what was done so the caller's journal entry can reverse it. The bounce
-- itself writes no undo step (it only makes a source and an unplaced
-- whole-file region, as Ardour's own "Bounce (without processing)" does).

-- The MIDI regions on a track by key, and the one that was not there before.
-- A new region is found this way rather than as "the first region": a region
-- made in front of others, or on a track that already has some, is not first.
local function midi_region_keys (mt)
    local s = {}
    for r in mt:playlist ():region_list ():iter () do s[region_key (r)] = true end
    return s
end

local function new_midi_region (mt, before)
    for r in mt:playlist ():region_list ():iter () do
        if not before[region_key (r)] then
            local mr = r:to_midiregion ()
            if not mr:isnil () then return r, mr end
        end
    end
    return nil
end

-- Route 3: a blank MIDI region from a bounce of the empty track, placed at
-- pos_ticks (0 when not given).
-- Returns the region as it sits on the playlist, or nil and a reason.
local function bounce_blank_midi_region (route, mt, required_ticks, pos_ticks, before)
    if not caps.bounce_region then
        return nil, "this Ardour has no ARDOUR.InterThreadInfo binding, so a track cannot be bounced"
    end
    local track = route:to_track ()
    if not track or track:isnil () or type (track.bounce_range) ~= "function" then
        return nil, "this Ardour has no Track:bounce_range binding"
    end
    -- The bounce carries what the track plays in the range it reads, so it
    -- reads the range the new region will cover, which callers keep clear of
    -- other regions. Until 2026-10-19 it read [0, len): blank only on an empty
    -- track or in front of the first region. A region made after another one
    -- (see hidden_source_limit) would have come back holding a copy of the
    -- notes at the start of the song.
    local p0 = (pos_ticks and pos_ticks > 0) and to_int (tick_to_sample (pos_ticks)) or 0
    local p1 = to_int (tick_to_sample ((pos_ticks or 0) + required_ticks))
    if not p0 or not p1 or p1 <= p0 then
        return nil, "could not convert the region length to samples"
    end
    -- typed null Processor: no endpoint, so the MIDI playlist itself is
    -- bounced (MIDI in, MIDI out), whatever instrument the track carries
    local none = track:nth_plugin (999999)
    local okb, made = pcall (function ()
        return track:bounce_range (p0, p1, ARDOUR.InterThreadInfo (), none, false,
                                   route:name (), false)
    end)
    if not okb then
        return nil, "bouncing the empty track failed: " .. tostring (made)
    end
    if not made or made:isnil () or made:to_midiregion ():isnil () then
        return nil, "bouncing the empty track gave no MIDI region"
    end

    assert_no_open_command ()
    local pl = mt:playlist ()
    Session:begin_reversible_command ("Stem: create MIDI region")
    local okp, perr = pcall (function ()
        pl:to_stateful ():clear_changes ()
        local copy = ARDOUR.RegionFactory.clone_region (made, true, false)
        local at = Temporal.timepos_t (0)
        if pos_ticks and pos_ticks > 0 then at = Temporal.timepos_t.from_ticks (pos_ticks) end
        pl:add_region (copy, at, 1, false)
        Session:add_stateful_diff_command (pl:to_statefuldestructible ())
    end)
    if not okp then
        Session:abort_reversible_command ()
        return nil, "adding the new MIDI region failed: " .. tostring (perr)
    end
    Session:commit_reversible_command (nil)

    -- For a MIDI clone the object passed to add_region is not the one that
    -- lands on the playlist (measured live, LIVE_ARDOUR.md 2026-10-04), so
    -- read it back from the playlist.
    local region
    if before then region = new_midi_region (mt, before) else region = first_midi_region (mt) end
    if not region then
        return nil, "the bounced MIDI region did not land on the track"
    end
    return region
end

local function get_or_make_region (route, mt, beats_needed)
    local required_ticks = bar_ticks_for_beats (beats_needed)
    local info = { created = false, old_len = nil, new_len = nil }   -- lengths in ticks

    local region, mr = first_midi_region (mt)
    if region then
        if region_len_ticks (region) < required_ticks then
            info.old_len, info.new_len = extend_region (region, required_ticks, "Stem: extend MIDI region")
        end
        return mr, nil, info, region
    end

    if caps.fork_ensure_midi_region then
        local ok_region, made = pcall (function ()
            return ARDOUR.LuaAPI.ensure_midi_region (Session, mt, bar_ceil_beats (beats_needed))
        end)
        if ok_region and made and not made:isnil () then
            info.created = true
            local r2 = first_midi_region (mt)
            return made, nil, info, r2 or made
        end
    end

    -- 2. Ardour 9: the editor's own "create region"
    local mtav, no_mtav = nil, nil
    if not Editor then
        no_mtav = "no Editor in this Lua context"
    else
        local rtav = Editor:rtav_from_route (route)
        local tav = rtav and rtav:to_timeaxisview () or nil
        if not rtav then
            no_mtav = "no editor view for this route"
        elseif not tav or type (tav.to_midi_time_axis_view) ~= "function" then
            no_mtav = "this Ardour has no MidiTimeAxisView Lua binding (added in Ardour 9)"
        else
            mtav = tav:to_midi_time_axis_view ()
            if not mtav then
                no_mtav = "to_midi_time_axis_view returned nil (not a MIDI track view?)"
            end
        end
    end
    if mtav then
        -- the region starts at 0, so its length in samples is where the tempo
        -- map puts its last beat
        mtav:add_region (Temporal.timepos_t (0), Temporal.timecnt_t (to_int (tick_to_sample (required_ticks))), true)
        local r3, mr3 = first_midi_region (mt)
        if r3 then
            info.created = true
            return mr3, nil, info, r3
        end
        return nil, "add_region did not produce a MIDI region"
    end

    -- 3. Ardour 8 (and any build without route 2): a bounce of the empty track
    local r4, why4 = bounce_blank_midi_region (route, mt, required_ticks)
    if r4 then
        info.created = true
        info.route = "bounce"
        -- the region is in beat time; if the bounce came back short of the
        -- bars asked for, grow it now. Stem's undo removes the region whole,
        -- so this growth needs no record of its own.
        if region_len_ticks (r4) < required_ticks - 1 then
            extend_region (r4, required_ticks, "Stem: extend MIDI region")
        end
        local _, mr4 = first_midi_region (mt)
        return mr4 or r4:to_midiregion (), nil, info, r4
    end

    return nil, "cannot create a MIDI region on this build: " .. tostring (no_mtav)
             .. "; and " .. tostring (why4) .. ". Draw one empty MIDI region on "
             .. "the track by hand once and Stem will reuse and extend it."
end


-- A new MIDI region of len_ticks starting at pos_ticks, made the same ways as
-- above (fork helper only at 0 on an empty track, then the Ardour 9 editor,
-- then a bounce on 8.x), whether or not the track already has regions.
-- LIVE (2026-10-17, 8.12 and 9.8): the first region always started at beat 0,
-- so "bring the bass in at bar 5" (insert_bassline start_beat 16) made a
-- 32-beat region with 16 silent beats in front, and duplicate_region copied
-- that silence with every loop: the bass played bars 5-8, 13-16, 21-24 and
-- the drums two bars in every six. Returns mr, why, info, region.
local function make_midi_region_at (route, mt, pos_ticks, len_ticks)
    local info = { created = false, old_len = nil, new_len = nil }
    local before = midi_region_keys (mt)
    local empty = next (before) == nil

    if pos_ticks == 0 and empty then
        return get_or_make_region (route, mt, len_ticks / TPB)
    end

    local function finish (region, how)
        if not region then return nil end
        info.created = true
        info.route = how
        local f = region_frame (region)
        if math.abs (f.pos - pos_ticks) > 1 then
            -- not where it was asked for: take it back and say so
            pcall (function () remove_region_reversibly (mt, region, "Stem: roll back create MIDI region") end)
            return nil, string.format ("the new MIDI region landed at beat %s, not %s",
                                       tostring (f.pos / TPB), tostring (pos_ticks / TPB))
        end
        if region_len_ticks (region) < len_ticks - 1 then
            extend_region (region, len_ticks, "Stem: extend MIDI region")
        end
        return region:to_midiregion (), nil, info, region
    end

    -- Ardour 9: the editor's own "create region", at the position
    local mtav = nil
    if Editor then
        local rtav = Editor:rtav_from_route (route)
        local tav = rtav and rtav:to_timeaxisview () or nil
        if tav and type (tav.to_midi_time_axis_view) == "function" then
            mtav = tav:to_midi_time_axis_view ()
        end
    end
    if mtav then
        local p_s = to_int (tick_to_sample (pos_ticks))
        local e_s = to_int (tick_to_sample (pos_ticks + len_ticks))
        mtav:add_region (Temporal.timepos_t (p_s), Temporal.timecnt_t (e_s - p_s), true)
        local r = new_midi_region (mt, before)
        if r then return finish (r, "editor") end
        return nil, "add_region did not produce a MIDI region"
    end

    -- Ardour 8: a bounce of the range the region will cover, placed at the
    -- position. Callers keep that range clear of regions, so it is empty.
    local r, why = bounce_blank_midi_region (route, mt, len_ticks, pos_ticks, before)
    if r then return finish (r, "bounce") end
    return nil, "cannot create a MIDI region at beat " .. tostring (pos_ticks / TPB)
             .. " on this build: " .. tostring (why)
end

local function midi_track_or_fail (track_id)
    local track = find_track (track_id)
    if not track or track:isnil () then fail ("no such track: " .. tostring (track_id)) end
    local mt = track:to_midi_track ()
    if mt:isnil () then fail ("not a midi track: " .. tostring (track_id)) end
    return mt
end

local function max_end_beat (values, floor_beats)
    local m = floor_beats or 0
    for _, v in ipairs (values) do
        local e = (v.start + v.length) / TPB
        if e > m then m = e end
    end
    return m
end

-- ----------------------------------------------------------------------
-- Writing notes on a track with any number of MIDI regions
-- ----------------------------------------------------------------------
-- A track can hold several regions (a loop duplicated into an arrangement,
-- a region moved, regions the user drew). Each note goes into the region it
-- belongs to on the timeline:
--   * the top-most region whose window contains the note's start (the last
--     one by position; Ardour layers later regions on top by default), else
--   * the last region that starts before it, grown to fit, but never into
--     the next region (growing is clamped at the next region's start; a note
--     that still does not fit is an error), else
--   * nothing: the note starts before every region, which is an error.
-- Each region touched gets ONE note diff (Ardour's own undo step for it);
-- the whole call is still ONE Stem journal entry, and a failure part-way
-- undoes the regions already written before re-raising.

local function midi_regions (mt)
    local out = {}
    local order = 0
    for r in mt:playlist ():region_list ():iter () do
        local mr = r:to_midiregion ()
        order = order + 1
        if not mr:isnil () then
            local okl, layer = pcall (function () return r:layer () end)
            -- Region::muted / Region::opaque are bound in both (luabindings.cc
            -- :1637-1638 in 8.12, :1681-1682 in 9.8). A region is opaque unless
            -- the user made it transparent (Region::_opaque defaults to true).
            local okm, muted = pcall (function () return r:muted () end)
            local oko, opaque = pcall (function () return r:opaque () end)
            out[#out + 1] = { region = r, mr = mr, frame = region_frame (r),
                              layer = (okl and type (layer) == "number") and layer or 0,
                              muted = okm and muted == true,
                              opaque = not (oko and opaque == false),
                              order = order }
        end
    end
    -- by position; regions stacked on the same spot: the top layer last
    table.sort (out, function (a, b)
        if a.frame.pos ~= b.frame.pos then return a.frame.pos < b.frame.pos end
        if a.layer ~= b.layer then return a.layer < b.layer end
        return a.order < b.order
    end)
    return out
end

local function frame_len_ticks (g)
    if g.frame.len then return g.frame.len end
    return region_len_ticks (g.region)
end

-- ----------------------------------------------------------------------
-- Which notes Ardour actually plays where MIDI regions overlap
-- ----------------------------------------------------------------------
-- MidiPlaylist::render (midi_playlist.cc:273 in 8.12, the same logic in 9.8)
-- with Playlist::region_is_audible_at (playlist.cc:1913 / :1931):
--   * muted regions are skipped: they play nothing and hide nothing;
--   * with one region left, or every region above the bottom one
--     transparent, or all of them on one layer, everything plays (MIDI adds);
--   * otherwise the top region (highest layer) plays as-is, and a note of a
--     lower region plays only if, at its note-on, no opaque unmuted region
--     above it covers that point. A note-on under an opaque region is
--     dropped, and so is its note-off: the whole note is silent, even the
--     part that sticks out past the region above;
--   * a lower note that is already sounding is cut (note-off) where an
--     opaque region above it STARTS.
-- Regions are opaque by default, so on a stock session a region stacked on
-- top hides what is under it.
local function region_covers (g, t)
    return g.frame.pos <= t and t < g.frame.pos + frame_len_ticks (g)
end

local function audibility (regs)
    local U = {}
    for _, g in ipairs (regs) do
        if not g.muted and g.frame.ok then U[#U + 1] = g end
    end
    -- RegionSortByLayer on a list (a stable sort), the playlist order breaking ties
    table.sort (U, function (a, b)
        if a.layer ~= b.layer then return a.layer < b.layer end
        return a.order < b.order
    end)
    local rank = {}
    for i, g in ipairs (U) do rank[g] = i end
    local flat = #U <= 1
    if not flat then
        local all_transparent, no_layers = true, true
        for i = 2, #U do
            if U[i].opaque then all_transparent = false end
            if U[i].layer ~= U[1].layer then no_layers = false end
        end
        flat = all_transparent or no_layers
    end
    return { U = U, rank = rank, flat = flat }
end

-- Is a note of region g, sounding over absolute ticks [t, e), heard?
-- Returns heard, cut (the absolute tick an opaque region above cuts it off,
-- or nil), and when not heard the region that hides it (or "muted").
local function note_heard (A, g, t, e)
    if g.muted then return false, nil, "muted" end
    if not g.frame.ok or A.flat then return true end
    local r = A.rank[g]
    if not r then return true end
    if r < #A.U then
        for i = #A.U, r + 1, -1 do
            local h = A.U[i]
            if h.opaque and region_covers (h, t) then return false, nil, h end
        end
    end
    local cut, cutter = nil, nil
    local g_end = g.frame.pos + frame_len_ticks (g)
    for i = r + 1, #A.U do
        local h = A.U[i]
        local p = h.frame.pos
        if h.opaque and p > t and p < e and p < g_end and (cut == nil or p < cut) then
            cut, cutter = p, h
        end
    end
    return true, cut, nil, cutter
end

-- Ardour 9.8 can lose the note-off of a cut note, so the note rings on.
-- Found live (2026-10-05) and traced to the source (2026-10-08):
--   * 9.8 added a poly-pressure pass to MidiStateTracker::resolve_state
--     (midi_state_tracker.cc:491) with its test inverted: it writes a
--     poly-pressure event for every key that has NO pressure state, with
--     data byte 0x80 -- 2032 invalid events per call.
--   * MidiPlaylist::render calls resolve_state for each lower region at
--     every start of an opaque region above it, processing regions top
--     layer first (the stable layer sort, playlist order breaking ties).
--     The region whose note is cut writes its note-off there AFTER the
--     junk any region processed before it wrote at the same instant.
--   * RTMidiBuffer::read stops the rest of the cycle at the first event
--     MidiBuffer::push_back refuses (rt_midibuffer.cc:428), and push_back
--     refuses an invalid event. So a note-off queued behind the junk is
--     never played. The sort of simultaneous events is not a strict
--     ordering, so whether it lands behind the junk varies: live, a loop
--     with one other region processed between it and the region above
--     rang on, one with two such regions did not.
-- 8.12 has no such pass; 9.7 neither; upstream fixed the test on
-- 2026-09-11 (Ardour commit c2fe477), after the 9.8 release. Ending the
-- note one tick before the cut (end_ringing_notes) avoids it: its own
-- note-off then comes before the junk (live, both versions).
local function ardour_98 ()
    local ok, rev = pcall (function () return tostring (ARDOUR.revision) end)
    if not ok or type (rev) ~= "string" then return false end
    return rev == "9.8" or rev:match ("^9%.8[^%d]") ~= nil
end

-- A note of region g cut by region `cutter` is at risk on 9.8 when some
-- other unmuted region is processed between them (see above).
local function may_ring_on (A, g, cutter)
    if not cutter then return false end
    local r, j = A.rank[g], A.rank[cutter]
    return r ~= nil and j ~= nil and j - r >= 2
end

local function hidden_reason (by)
    if by == "muted" then return "its region is muted" end
    return string.format ("under the region at beat %s (layer %d)", tostring (by.frame.pos / TPB), by.layer)
end

-- index into regs for a note starting at absolute tick t.
-- Returns idx, or nil and why: "before" (it starts before every region) or
-- "muted" (only muted regions cover it, or the region before it is muted).
-- Among the regions that contain t, the note goes into the one Ardour plays
-- there: the top unmuted one (highest layer). Before this, it went into the
-- region that STARTED last, which can sit under an opaque region and then
-- the note is silent (MidiPlaylist::render; see audibility above).
local function region_index_for (regs, t)
    local best, muted_cover, before, before_muted = nil, false, nil, false
    for i, g in ipairs (regs) do
        if g.frame.pos <= t then
            if region_covers (g, t) then
                if g.muted then
                    muted_cover = true
                elseif best == nil or g.layer > regs[best].layer
                       or (g.layer == regs[best].layer and g.order > regs[best].order) then
                    best = i
                end
            end
            if g.muted then before_muted = true else before, before_muted = i, false end
        end
    end
    if best then return best end
    if muted_cover then return nil, "muted" end
    if before_muted then return nil, "muted" end
    if before then return before end
    return nil, "before"
end

local function fmt_beat (t) return tostring (t / TPB) end

-- A tail that pokes past its region's end by less than a 16th note is a nudge,
-- not a longer part: it does not grow the region, and the note is trimmed to
-- end where the region ends. LIVE (2026-10-15, 8.12 and 9.8): `quantize` with
-- swing on a 2-bar hip-hop loop moved the last 16th hat to beat 7.83; its
-- 0.2-beat tail ended at 8.03, the region grew a whole bar to 12 beats, and
-- `duplicate_region` then put the copies on 12, 24 and 36, so every loop was
-- followed by a silent bar and the drums drifted a bar against the chords per
-- copy. A note that STARTS past the end still grows the region, and so does a
-- tail longer than a 16th (a chord held into the next bar).
local TAIL_NUDGE_TICKS = TPB / 4

-- Where a note needs its region to end (ticks from the region's start), for a
-- region currently `len` ticks long.
local function needed_end (v, base, len)
    local s = v.start - base
    local e = s + v.length
    if s < len and e > len and e - len < TAIL_NUDGE_TICKS then return len end
    return e
end

-- The same for a region about to be made: its length will end on a bar line,
-- so a tail nudged just past a bar line does not cost another bar.
local function needed_end_new (v)
    local s, e = v.start, v.start + v.length
    local bar = math.floor (beats_per_bar () * TPB + 0.5)
    local line = math.floor (e / bar) * bar
    if s < line then return needed_end (v, 0, line) end
    return e
end

-- Trim the tails in grp that poke past `reach` ticks by less than a 16th.
-- Returns how many notes were trimmed.
local function trim_nudged_tails (grp, reach, track_id, what)
    local n = 0
    for _, v in ipairs (grp.values) do
        local s = v.start - grp.g.frame.pos
        local e = s + v.length
        if s < reach and e > reach and e - reach < TAIL_NUDGE_TICKS then
            v.length = reach - s
            n = n + 1
        end
    end
    if n > 0 then grp.src = to_source_frame (grp.values, grp.g.frame, track_id, what) end
    return n
end

local function trim_all_tails (groups, track_id, what)
    local n = 0
    for _, grp in ipairs (groups) do
        if grp.reach and #grp.values > 0 then
            n = n + trim_nudged_tails (grp, grp.reach, track_id, what)
        end
    end
    return n
end


-- ----------------------------------------------------------------------
-- How far a region may grow without showing source it did not show
-- ----------------------------------------------------------------------
-- LIVE (2026-10-19, 8.12 and 9.8, LIVE_ARDOUR.md "Editing after a split"):
-- Playlist:split_region gives two regions that read ONE MIDI source, each
-- showing its own part of it, and a copy (clone_region) of a piece carries
-- the whole source, the other piece's notes too. Growing a region shows more
-- of its source, so before 2026-10-19:
--   * split 0-8 at 4, remove 4-8, add a hit at beat 5: 0-4 grew to 8 and the
--     4 deleted notes came back ("notes 4 -> 9" for one note inserted);
--   * split, move 4-8 to 12, add a note at 5: 0-4 grew over the moved piece's
--     notes, which then played twice (4-7 and 12-15), and the new note,
--     written into the shared source, also played at 13;
--   * a copy of a piece grown later brought back the other piece's notes.
-- Edits inside a piece stayed in it (a piece's notes are written at source
-- times only it shows). So a region grows only over source that holds no
-- note start and that no other region with the same source shows.
-- Region:source(0):to_stateful():id() reads the source's id on both
-- versions (MidiRegion:midi_source(0):to_stateful():id() does not: it read
-- 0 or garbage there).
local function region_source_key (region)
    local ok, k = pcall (function () return region:source (0):to_stateful ():id ():to_s () end)
    if ok and type (k) == "string" and k ~= "" and k ~= "0" then return k end
    return nil
end

-- Region-relative ticks at which the region's source stops being free past
-- its current end (len): the first note start there, or where another region
-- reading the same source starts showing it. nil when the source is free.
local function hidden_source_limit (g, len)
    if not g.frame.ok or g.frame.start == nil then return nil end
    local s_end = g.frame.start + len
    local best = nil
    local function at (src)
        local rel = math.max (src, s_end) - g.frame.start
        if best == nil or rel < best then best = rel end
    end
    local mm = region_model (g.mr)
    if mm then
        for note in ARDOUR.LuaAPI.note_list (mm):iter () do
            local t = note:time ():to_ticks ()
            if t >= s_end then at (t) end
        end
    end
    local key = region_source_key (g.region)
    if key then
        local me = region_key (g.region)
        for route in Session:get_routes ():iter () do
            local tr = route:to_track ()
            if not tr:isnil () then
                for r in tr:playlist ():region_list ():iter () do
                    if region_key (r) ~= me and is_midi_region (r) and region_source_key (r) == key then
                        local f = region_frame (r)
                        local l = f.len or region_len_ticks (r)
                        if f.ok and f.start + l > s_end then at (f.start) end
                    end
                end
            end
        end
    end
    return best
end

-- Group session-absolute values by target region and work out how far each
-- region must grow. Raises (nothing changed yet) if a note cannot be placed.
local function plan_groups (regs, values, track_id, what)
    local groups, order = {}, {}
    local overflow, cut = {}, 0
    for i, v in ipairs (values) do
        local idx, why = region_index_for (regs, v.start)
        if not idx and why == "muted" then
            fail (string.format ("%s: note %d at beat %s would land in a muted region on %s, "
                .. "where Ardour plays nothing; unmute that region first (set_region_muted with muted "
                .. "false), or place "
                .. "the note somewhere else", what, i, fmt_beat (v.start), tostring (track_id)))
        end
        if not idx then
            fail (string.format ("%s: note %d starts at beat %s, before the MIDI region on %s "
                .. "begins (beat %s); move or extend that region to the left in Ardour first",
                what, i, fmt_beat (v.start), tostring (track_id), fmt_beat (regs[1].frame.pos)))
        end
        if not groups[idx] then groups[idx] = { g = regs[idx], values = {} }; order[#order + 1] = idx end
        table.insert (groups[idx].values, v)
    end
    table.sort (order)
    local out = {}
    for _, idx in ipairs (order) do
        local grp = groups[idx]
        local g = grp.g
        local len = frame_len_ticks (g)
        local need = 0
        for _, v in ipairs (grp.values) do
            local e = needed_end (v, g.frame.pos, len)
            if e > need then need = e end
        end
        -- grow to the next bar line, not "end + 1 beat" (see bar_ceil_beats)
        if need > len then need = math.floor (bar_ceil_beats (need / TPB) * TPB + 0.5) end
        local limit = regs[idx + 1] and (regs[idx + 1].frame.pos - g.frame.pos) or nil
        local hidden = nil
        if need > len then
            hidden = hidden_source_limit (g, len)
            if hidden and hidden >= need then hidden = nil end
            if hidden and limit and limit <= hidden then hidden = nil end
        end
        local new_len = nil
        if need > len then
            new_len = need
            if limit and new_len > limit then new_len = limit end
            if hidden and new_len > hidden then new_len = hidden end
            if new_len <= len then new_len = nil end
        end
        local reach = new_len or len
        local inside, past = {}, {}
        for i, v in ipairs (grp.values) do
            local s = v.start - g.frame.pos
            if s >= reach then
                if not hidden then
                    fail (string.format ("%s: a note at beat %s falls in the gap before the region at "
                        .. "beat %s on %s, and growing the region before it would run into that region; "
                        .. "place it inside a region or move the regions apart", what, fmt_beat (v.start),
                        fmt_beat (regs[idx + 1].frame.pos), tostring (track_id)))
                end
                past[#past + 1] = v
            else
                -- growth stopped where the source holds notes this region
                -- hides: a tail past that point would only sound up to the
                -- region's end, so it is cut there, as Ardour plays it
                if hidden and s + v.length > reach then
                    v.length = reach - s
                    cut = cut + 1
                end
                inside[#inside + 1] = v
            end
        end
        grp.values = inside
        grp.src = to_source_frame (grp.values, g.frame, track_id, what)
        grp.grow_ticks = new_len
        grp.reach = reach
        if #inside > 0 then out[#out + 1] = grp end
        if #past > 0 then
            overflow[#overflow + 1] = { values = past, from = g.frame.pos + reach,
                                        limit = regs[idx + 1] and regs[idx + 1].frame.pos or nil }
        end
    end
    return out, overflow, cut
end

-- One journal entry's check/inverse for one region (was journal_note_edit).
local function note_edit_entry (label, mt, region, mr, added, removed, info)
    return {
        check = function ()
            if info.created or info.old_len then
                if not region_still_on (mt, region) then
                    return false, "the MIDI region Stem wrote into is no longer on the track"
                end
            end
            if #added > 0 then
                local mm = region_model (mr)
                if not mm then return false, "the MIDI region has no model any more" end
                local _, missing = find_model_notes (mm, added)
                if missing then
                    return false, string.format ("%d of the %d notes Stem wrote have been "
                        .. "changed or deleted since; not undoing over your edit", missing, #added)
                end
            end
            if info.old_len and math.abs (region_len_ticks (region) - info.new_len) > 1 then
                return false, "the region has been resized since Stem grew it"
            end
            if info.created and #removed == 0 then
                -- the region will be removed: it must hold nothing but Stem's notes
                if region_note_count (mr) ~= #added then
                    return false, "the region Stem created now holds notes Stem did not write; "
                        .. "not deleting it"
                end
            end
            return true
        end,
        inverse = function ()
            if #added > 0 or #removed > 0 then
                local mm = region_model (mr)
                local found = find_model_notes (mm, added)
                local cmd = mm:new_note_diff_command ("Stem: undo " .. label)
                for _, n in ipairs (found) do cmd:remove (n) end
                for _, n in ipairs (removed) do cmd:add (n) end
                apply_note_diff (mm, cmd)
            end
            if info.created and #removed == 0 then
                remove_region_reversibly (mt, region, "Stem: undo create MIDI region")
            elseif info.old_len then
                extend_region (region, info.old_len, "Stem: undo extend MIDI region")
            end
        end,
    }
end

local function composite_entry (entries)
    return {
        check = function ()
            for _, e in ipairs (entries) do
                local ok, why = e.check ()
                if not ok then return false, why end
            end
            return true
        end,
        inverse = function ()
            for k = #entries, 1, -1 do entries[k].inverse () end
        end,
    }
end

-- Apply planned groups. remove_fn(g) -> list of the model's NotePtrs to take
-- out of that region (replace), or nil (insert). Returns the composite
-- journal entry and the total removed.
local function apply_groups (label, mt, groups, removals)
    local done = {}
    local total_removed = 0
    local ok, err = pcall (function ()
        for _, grp in ipairs (groups) do
            local g = grp.g
            local info = grp.info or { created = false }
            if grp.grow_ticks and region_len_ticks (g.region) < grp.grow_ticks then
                info.old_len, info.new_len = extend_region (g.region, grp.grow_ticks,
                                                            "Stem: extend MIDI region")
            end
            local entry_removed = (removals and removals[g]) or {}
            local mm = region_model (g.mr)
            -- record the region change before the diff, so a failing diff rolls it back
            local entry = note_edit_entry (label, mt, g.region, g.mr, grp.src, entry_removed, info)
            local placeholder = { entry = entry, applied = false, info = info, g = g }
            done[#done + 1] = placeholder
            if not mm then fail ("midi region has no model") end
            if #grp.src > 0 or #entry_removed > 0 then
                local cmd = mm:new_note_diff_command ("Stem: " .. label)
                for _, n in ipairs (entry_removed) do cmd:remove (n) end
                for _, v in ipairs (grp.src) do cmd:add (new_note (v)) end
                apply_note_diff (mm, cmd)
            end
            placeholder.applied = true
            total_removed = total_removed + #entry_removed
        end
    end)
    if not ok then
        for k = #done, 1, -1 do
            local d = done[k]
            if d.applied then
                pcall (d.entry.inverse)
            elseif d.info.created then
                pcall (function () remove_region_reversibly (mt, d.g.region, "Stem: roll back create MIDI region") end)
            elseif d.info.old_len then
                pcall (function () extend_region (d.g.region, d.info.old_len, "Stem: roll back extend MIDI region") end)
            end
        end
        error (err, 0)
    end
    local entries = {}
    for _, d in ipairs (done) do entries[#entries + 1] = d.entry end
    return composite_entry (entries), total_removed
end

-- No region on the track yet: make one (fork helper / Ardour 9 editor) the
-- size the notes need, as a single group.
-- The region starts on the bar line at or before the earliest note, not at
-- beat 0 (see make_midi_region_at), and ends on a bar line; `limit` (ticks)
-- caps its end, for a region made in front of the track's first one.
local function groups_on_new_region (route, mt, values, track_id, what, limit, min_pos)
    local bar = math.floor (beats_per_bar () * TPB + 0.5)
    local first = nil
    for _, v in ipairs (values) do
        if first == nil or v.start < first then first = v.start end
    end
    local pos = 0
    if first and bar > 0 then pos = math.floor (first / bar) * bar end
    if min_pos and pos < min_pos then pos = min_pos end
    local needed = beats_per_bar ()   -- at least one bar
    for _, v in ipairs (values) do
        local e = (needed_end_new (v) - pos) / TPB
        if e > needed then needed = e end
    end
    local len = bar_ticks_for_beats (needed)
    if limit and pos + len > limit then len = limit - pos end
    local mr, why, info, region = make_midi_region_at (route, mt, pos, len)
    if not mr or mr:isnil () then fail (why or "could not create midi region") end
    local g = { region = region, mr = mr, frame = region_frame (region) }
    return { { g = g, values = values, src = to_source_frame (values, g.frame, track_id, what),
               info = info, reach = frame_len_ticks (g) } }
end

-- Notes that start before every region on the track get a region of their
-- own in front of the first one (ending no later than where it starts); the
-- rest are planned as usual. Before 2026-10-17 such notes were refused ("move
-- or extend that region to the left in Ardour first"); with first regions now
-- starting where the music does, "add a pickup in bar 4" before a bass that
-- comes in at bar 5 is an ordinary request. Planning the rest first keeps
-- "raises before anything changes".
local function plan_with_lead_in (route, mt, regs, values, track_id, what)
    local first_pos = nil
    for _, g in ipairs (regs) do
        if first_pos == nil or g.frame.pos < first_pos then first_pos = g.frame.pos end
    end
    local early, rest = {}, {}
    for _, v in ipairs (values) do
        if first_pos and v.start < first_pos then early[#early + 1] = v else rest[#rest + 1] = v end
    end
    local groups, overflow, cut = {}, {}, 0
    if #rest > 0 then groups, overflow, cut = plan_groups (regs, rest, track_id, what) end
    if #early > 0 then
        local lead = groups_on_new_region (route, mt, early, track_id, what, first_pos)
        table.insert (groups, 1, lead[1])
    end
    -- notes past where a region could grow without showing source it hides
    -- (see hidden_source_limit) get a region of their own from that point
    for _, o in ipairs (overflow) do
        local made = groups_on_new_region (route, mt, o.values, track_id, what, o.limit, o.from)
        groups[#groups + 1] = made[1]
    end
    table.sort (groups, function (a, b) return a.g.frame.pos < b.g.frame.pos end)
    return groups, { new_regions = #overflow, tails_cut = cut }
end

local function summary (groups)
    local starts, verified = {}, true
    for _, grp in ipairs (groups) do
        starts[#starts + 1] = grp.g.frame.pos / TPB
        if not grp.g.frame.ok then verified = false end
    end
    return starts, verified
end

function handlers.get_regions (args)
    local track = track_or_fail (args.track_id)
    local out = {}
    for i, e in ipairs (track_regions (track)) do out[#out + 1] = region_info (e.region, i - 1) end
    -- layering, for MIDI: which region is on top, and how many of each
    -- region's notes Ardour actually plays (see audibility)
    local mt = track:to_midi_track ()
    if not mt:isnil () then
        local regs = midi_regions (mt)
        local A = audibility (regs)
        local ring98 = ardour_98 ()
        local by_key = {}
        for _, g in ipairs (regs) do by_key[region_key (g.region)] = g end
        for i, e in ipairs (track_regions (track)) do
            local g = by_key[e.key]
            if g then
                local info = out[i]
                info.layer, info.muted, info.opaque = g.layer, g.muted, g.opaque
                local hidden, ringing = 0, 0
                local mm = region_model (g.mr)
                if mm then
                    for n in ARDOUR.LuaAPI.note_list (mm):iter () do
                        local src = n:time ():to_ticks ()
                        if in_frame (g.frame, src) then
                            local abs = src + g.frame.offset
                            local heard, _, _, cutter = note_heard (A, g, abs, abs + n:length ():to_ticks ())
                            if not heard then
                                hidden = hidden + 1
                            elseif ring98 and may_ring_on (A, g, cutter) then
                                ringing = ringing + 1
                            end
                        end
                    end
                end
                info.hidden_notes = hidden
                -- notes Ardour 9.8 may leave ringing (see ardour_98); 0 elsewhere
                info.ringing_notes = ringing
            end
        end
    end
    return { track_id = args.track_id, regions = out }
end

-- Two notes of the same pitch starting on the same tick are one note sounded
-- twice. LIVE (2026-10-13, 8.12 and 9.8): 16th hats inserted over a trap
-- pattern that already had hats on some of those 16ths ("make the drums
-- busier") left 80 doubled hits; on the AVL kit each doubled hit came out
-- 6-7 dB louder than a single one of the same velocity (the sample summed with
-- itself), so the new hats played as stray accents. The channel is not part
-- of the match: the pattern's hats were on channel 9 and the new ones on 0,
-- and the kit (like ACE Reasonable Synth) plays every channel the same. Ardour
-- adds such a note without complaint, so the insert decides: the note being
-- written wins, with its own channel.
local function onset_key (v)
    return string.format ("%d:%d", v.pitch, v.start)
end

-- Within one call: the last of several identical onsets is kept.
local function collapse_same_onsets (values)
    local last = {}
    for i, v in ipairs (values) do last[onset_key (v)] = i end
    local out = {}
    for i, v in ipairs (values) do
        if last[onset_key (v)] == i then out[#out + 1] = v end
    end
    return out, #values - #out
end

-- Existing notes (in the region each group writes to, inside the part of the
-- source the region shows) that a new note in that group sounds on top of.
-- They are removed in the same note diff that adds the new ones, so one undo
-- puts them back.
--
-- "The same onset" includes a few ticks either side. LIVE (2026-10-15, 8.12
-- and 9.8): a lo-fi beat at 75 bpm, `humanize`d (starts drift up to 0.02
-- beats), then "put a kick on the one of every bar": the new kicks on the
-- grid missed the humanized ones by 8 ticks, so 5 of the 8 downbeats played
-- two kicks 3 ms apart (a flam, louder than one kick) and the tool said
-- nothing. An existing note of the same pitch within NEAR_ONSET_TICKS (40
-- ticks, about 0.02 beats, the most `humanize` moves a note by default) of a
-- new one is the same hit and is replaced too, counted apart as
-- replaced_near_onset. Notes written in ONE call are never merged by this, so
-- a flam written on purpose (both strokes in one call) stays.
local NEAR_ONSET_TICKS = 40

local function same_onset_removals (groups)
    local removals, count, near = {}, 0, 0
    for _, grp in ipairs (groups) do
        local wanted = {}
        for _, v in ipairs (grp.src) do
            wanted[v.pitch] = wanted[v.pitch] or {}
            table.insert (wanted[v.pitch], v.start)
        end
        local mm = region_model (grp.g.mr)
        local list = {}
        if mm then
            for note in ARDOUR.LuaAPI.note_list (mm):iter () do
                local v = note_value (note)
                local best = nil
                for _, t in ipairs (wanted[v.pitch] or {}) do
                    local d = math.abs (t - v.start)
                    if d <= NEAR_ONSET_TICKS and (best == nil or d < best) then best = d end
                end
                if best and in_frame (grp.g.frame, v.start) then
                    list[#list + 1] = note
                    if best == 0 then count = count + 1 else near = near + 1 end
                end
            end
        end
        if #list > 0 then
            removals[grp.g] = list
        end
    end
    return removals, count, near
end

function handlers.insert_midi_notes (args)
    -- validate everything first: nothing may change before the last check
    local mt     = midi_track_or_fail (args.track_id)
    local values = validate_notes (args.notes, "insert_midi_notes")
    assert_no_open_command ()
    if #values == 0 then
        return { ok = true, inserted = 0, undoable = true,
                 action_id = journal_noop ("insert 0 notes") }
    end
    local asked = #values
    local collapsed
    values, collapsed = collapse_same_onsets (values)

    -- Beats are session-absolute. Every note is placed (and checked) against
    -- the region it belongs to BEFORE anything is created or grown.
    local regs = midi_regions (mt)
    local groups
    local removals, replaced, near = nil, 0, 0
    local hid = { new_regions = 0, tails_cut = 0 }
    if #regs > 0 then
        groups, hid = plan_with_lead_in (find_route (args.track_id), mt, regs, values,
                                         args.track_id, "insert_midi_notes")
        removals, replaced, near = same_onset_removals (groups)
    else
        groups = groups_on_new_region (find_route (args.track_id), mt, values,
                                       args.track_id, "insert_midi_notes")
    end
    local trimmed = trim_all_tails (groups, args.track_id, "insert_midi_notes")
    local entry = apply_groups ("insert notes", mt, groups, removals)
    local action_id = journal_push ("insert notes", entry)
    local starts, verified = summary (groups)
    return { ok = true, inserted = #values, action_id = action_id, undoable = true,
             asked = asked, duplicates_in_call = collapsed, replaced_same_onset = replaced,
             replaced_near_onset = near, tails_trimmed = trimmed,
             new_region_past_hidden = hid.new_regions, tails_cut_at_hidden = hid.tails_cut,
             region_start_beat = starts[1], regions_written = #groups,
             region_start_beats = starts, positions_verified = verified }
end

-- replace_midi_notes(track_id, notes, start_beat = 0.0, end_beat = nil)
--
-- Contract (the Python side builds against exactly this):
--   * existing notes whose START lies in [start_beat, end_beat) are removed,
--     in every region of the track (only notes a region actually shows:
--     notes hidden by a trimmed region are left alone);
--     end_beat absent (nil) = to the end of the track;
--   * `notes` go in at their own ABSOLUTE start_beat (the frame get_midi_notes
--     reports), even outside the range, each into the region it belongs to;
--   * all beats (start_beat, end_beat, each note's start_beat) are SESSION-
--     absolute, whatever position the regions have (see region_frame);
--   * note dict = insert_midi_notes' shape {pitch, start_beat, length_beats,
--     velocity, channel};
--   * per region, the removal and the additions are ONE NoteDiffCommand (the
--     remove+add-in-one-diff shape of Ardour's own
--     share/scripts/reverse_midi.lua:53-67, identical in 8.12 and 9.8), and
--     the whole call is ONE journal entry, so one undo restores the exact
--     prior notes.
--   * returns an action id.
-- Growing (or, on an empty track, creating) a region is a separate Ardour
-- command, committed first because commands cannot nest; the Stem undo step
-- reverses it together with the notes.
function handlers.replace_midi_notes (args)
    local mt     = midi_track_or_fail (args.track_id)
    local values = validate_notes (args.notes, "replace_midi_notes")
    local start_beat = (args.start_beat == nil) and 0.0 or tonumber (args.start_beat)
    if not finite (start_beat) or start_beat < 0 then
        fail ("replace_midi_notes: bad start_beat " .. tostring (args.start_beat))
    end
    local end_beat = nil
    if args.end_beat ~= nil then
        end_beat = tonumber (args.end_beat)
        if not finite (end_beat) or end_beat < start_beat then
            fail ("replace_midi_notes: bad end_beat " .. tostring (args.end_beat)
                  .. " (must be >= start_beat)")
        end
    end
    local lo = beats_to_ticks (start_beat)
    local hi = end_beat and beats_to_ticks (end_beat) or nil
    assert_no_open_command ()

    local regs = midi_regions (mt)
    if #regs == 0 and #values == 0 then
        -- nothing there and nothing to write: a successful no-op
        return { ok = true, removed = 0, added = 0, undoable = true,
                 action_id = journal_noop ("replace notes (nothing to replace)") }
    end

    local groups
    local hid = { new_regions = 0, tails_cut = 0 }
    if #regs == 0 then
        groups = groups_on_new_region (find_route (args.track_id), mt, values,
                                       args.track_id, "replace_midi_notes")
    else
        groups = {}
        if #values > 0 then
            groups, hid = plan_with_lead_in (find_route (args.track_id), mt, regs, values,
                                             args.track_id, "replace_midi_notes")
        end
    end

    -- what each region loses: its visible notes whose session start is in [lo, hi)
    -- Only notes Ardour plays are removed: a note buried under an opaque
    -- region (or in a muted one) is not in what get_midi_notes reports, so
    -- the edit tools' keep-list never carries it; removing it here would
    -- delete music the user cannot hear but gets back when they move or
    -- remove the region on top.
    local removals, by_region = {}, {}
    local A = audibility (regs)
    local kept_hidden = 0
    for _, grp in ipairs (groups) do by_region[grp.g.region] = grp end
    for _, g in ipairs (regs) do
        local mm = region_model (g.mr)
        local list = {}
        if mm then
            for note in ARDOUR.LuaAPI.note_list (mm):iter () do
                local t = note:time ():to_ticks ()
                local abs = t + g.frame.offset
                if abs >= lo and (hi == nil or abs < hi) and in_frame (g.frame, t) then
                    if note_heard (A, g, abs, abs + note:length ():to_ticks ()) then
                        list[#list + 1] = note
                    else
                        kept_hidden = kept_hidden + 1
                    end
                end
            end
        end
        if #list > 0 then
            local grp = by_region[g.region]
            if not grp then
                grp = { g = g, values = {}, src = {} }
                groups[#groups + 1] = grp
                by_region[g.region] = grp
            end
            removals[grp.g] = list
        end
    end

    -- A note that is removed and written back unchanged (the keep-list the
    -- edit tools send) stays where it is, in its own region: the pair cancels
    -- out. Without this, a quantize over stacked or neighbouring regions
    -- moved untouched notes into whichever region the planner picked.
    local function abs_key (pitch, start_abs, length, velocity, channel)
        return string.format ("%d:%d:%d:%d:%d", pitch, start_abs, length, velocity, channel)
    end
    local pending = {}
    for g, list in pairs (removals) do
        for i, n in ipairs (list) do
            local v = note_value (n)
            local k = abs_key (v.pitch, v.start + g.frame.offset, v.length, v.velocity, v.channel)
            pending[k] = pending[k] or {}
            table.insert (pending[k], { g = g, i = i })
        end
    end
    local kept = 0
    local drop = {}
    for _, grp in ipairs (groups) do
        local keep_values, keep_src = {}, {}
        for j, v in ipairs (grp.values) do
            local k = abs_key (v.pitch, v.start, v.length, v.velocity, v.channel)
            local bucket = pending[k]
            if bucket and #bucket > 0 then
                local hit = table.remove (bucket)
                drop[hit.g] = drop[hit.g] or {}
                drop[hit.g][hit.i] = true
                kept = kept + 1
            else
                keep_values[#keep_values + 1] = v
                keep_src[#keep_src + 1] = grp.src[j]
            end
        end
        grp.values, grp.src = keep_values, keep_src
    end
    -- What is left in each group is new (or changed) notes. They are checked
    -- against what the region already plays, the way inserts are (see
    -- same_onset_removals): a note there at the same pitch within
    -- NEAR_ONSET_TICKS, outside the range, is the same hit and is replaced
    -- in the same diff. Before this, a quantize or a
    -- move onto a hit just past the replace window (its edges sit in gaps, so
    -- a humanized neighbour can be outside it) sounded the note twice. Only
    -- the group's own region is looked at, and only notes Ardour plays: a
    -- stacked region's notes and notes buried under an opaque region stay.
    -- The notes of the call itself are written as given, and notes it writes
    -- back unchanged stay even under a new note of the same pitch: a user
    -- may have pasted a layer on purpose, and an edit to one copy of two
    -- stacked notes must leave the other.
    local rep_same, rep_near = 0, 0
    for _, grp in ipairs (groups) do
        if #grp.src > 0 then
            local wanted = {}
            for _, v in ipairs (grp.src) do
                wanted[v.pitch] = wanted[v.pitch] or {}
                table.insert (wanted[v.pitch], v.start)
            end
            local g = grp.g
            -- notes in the range: removed, or written back unchanged (the
            -- caller keeps them); either way not a neighbour to replace.
            -- Counted by value, not by object: LIVE (8.12 and 9.8,
            -- 2026-10-22) each note_list () walk hands out new NotePtr
            -- wrappers, so a table keyed by the note object never matched,
            -- and the kept copy of two stacked identical notes was replaced
            -- by the edited one.
            local mentioned = {}
            for _, n in ipairs (removals[g] or {}) do
                local k = value_key (note_value (n))
                mentioned[k] = (mentioned[k] or 0) + 1
            end
            local mm = region_model (g.mr)
            if mm then
                for note in ARDOUR.LuaAPI.note_list (mm):iter () do
                    local v = note_value (note)
                    local best = nil
                    for _, t in ipairs (wanted[v.pitch] or {}) do
                        local d = math.abs (t - v.start)
                        if d <= NEAR_ONSET_TICKS and (best == nil or d < best) then best = d end
                    end
                    local abs = v.start + g.frame.offset
                    local k = value_key (v)
                    if best and (mentioned[k] or 0) > 0 then
                        mentioned[k] = mentioned[k] - 1
                    elseif best and in_frame (g.frame, v.start)
                       and note_heard (A, g, abs, abs + v.length) then
                        removals[g] = removals[g] or {}
                        table.insert (removals[g], note)
                        if best == 0 then rep_same = rep_same + 1 else rep_near = rep_near + 1 end
                    end
                end
            end
        end
    end
    -- after the unchanged notes are taken out, so a note written back as it
    -- was is never trimmed
    local trimmed = trim_all_tails (groups, args.track_id, "replace_midi_notes")
    for g, list in pairs (removals) do
        if drop[g] then
            local rest = {}
            for i, n in ipairs (list) do if not drop[g][i] then rest[#rest + 1] = n end end
            removals[g] = rest
        end
    end
    -- groups left with nothing to add and nothing to remove are dropped (a
    -- region they would have grown for stays as it is)
    local live = {}
    for _, grp in ipairs (groups) do
        if #grp.src > 0 or (removals[grp.g] and #removals[grp.g] > 0) then
            if #grp.src == 0 then grp.grow_ticks = nil end
            live[#live + 1] = grp
        end
    end
    groups = live

    local entry, removed = apply_groups ("replace notes", mt, groups, removals)
    local action_id = journal_push ("replace notes", entry)
    local starts, verified = summary (groups)
    return { ok = true, removed = removed, added = #values - kept,
             unchanged = kept, replaced_same_onset = rep_same,
             replaced_near_onset = rep_near,
             hidden_left = kept_hidden, tails_trimmed = trimmed,
             new_region_past_hidden = hid.new_regions, tails_cut_at_hidden = hid.tails_cut,
             action_id = action_id, undoable = true,
             region_start_beat = starts[1], regions_written = #groups,
             region_start_beats = starts, positions_verified = verified }
end

-- get_midi_notes(track_id, include_hidden = false)
-- notes: what Ardour plays, session-absolute (see region_frame). A note that
-- a region above cuts short carries audible_length_beats (its stored length
-- is kept in length_beats, so a read-modify-write leaves it as it is).
-- hidden: how many notes are in a region but not played, because an opaque
-- region on a higher layer covers their start or their region is muted
-- (see audibility). include_hidden lists them in hidden_notes, with why.
-- Every note carries region_id: the region it sits in (region_key, the id
-- list_regions reports), so a caller can read one copy of a loop.
-- Notes outside a trimmed region's window are neither: they are not in the
-- region at all (in_frame).
-- On Ardour 9.8 a cut note that 9.8 may leave ringing (see ardour_98)
-- carries may_ring_on, ring_cut_beat and ring_safe_length_beats (its length
-- ending one tick before the cut); ringing counts them (0 on other versions).
function handlers.get_midi_notes (args)
    local track = find_track (args.track_id)
    if not track or track:isnil () then return { error = "no such track" } end
    local mt = track:to_midi_track ()
    if mt:isnil () then return { error = "not a midi track" } end
    local out, hidden_notes = {}, {}
    local hidden = 0
    local verified = true
    local regs = midi_regions (mt)
    local A = audibility (regs)
    local ring98, ringing = ardour_98 (), 0
    for _, g in ipairs (regs) do
        local mm = region_model (g.mr)
        local g_key = region_key (g.region)
        if mm then
            -- note:time() is SOURCE-relative (verified live on 8.12, see
            -- region_frame); report session-absolute beats.
            local frame = g.frame
            if not frame.ok then verified = false end
            for note in ARDOUR.LuaAPI.note_list (mm):iter () do
              local src = note:time ():to_ticks ()
              if in_frame (frame, src) then
                local abs = src + frame.offset
                local len = note:length ():to_ticks ()
                local heard, cut, by, cutter = note_heard (A, g, abs, abs + len)
                local n = {
                    pitch        = note:note (),
                    start_beat   = abs / TPB,
                    length_beats = len / TPB,
                    velocity     = note:velocity (),
                    -- was missing: a read-modify-write through
                    -- replace_midi_notes reset every note to channel 0.
                    -- Evoral::Note::channel is bound (luabindings.cc:1015 in 9.8).
                    channel      = note:channel (),
                    region_id    = g_key,
                }
                if heard then
                    if cut then
                        n.audible_length_beats = (cut - abs) / TPB
                        if ring98 and may_ring_on (A, g, cutter) then
                            -- Ardour 9.8 may drop this note-off (see ardour_98)
                            n.may_ring_on = true
                            n.ring_cut_beat = cut / TPB
                            if cut - 1 - abs >= 1 then
                                n.ring_safe_length_beats = (cut - 1 - abs) / TPB
                            end
                            ringing = ringing + 1
                        end
                    end
                    out[#out + 1] = n
                else
                    hidden = hidden + 1
                    if args.include_hidden then
                        n.hidden_by = hidden_reason (by)
                        n.region_beat = frame.pos / TPB
                        hidden_notes[#hidden_notes + 1] = n
                    end
                end
              end
            end
        end
    end
    local res = { notes = out, hidden = hidden, positions_verified = verified,
                  ringing = ringing }
    if args.include_hidden then res.hidden_notes = hidden_notes end
    return res
end

function handlers.import_audio (args)
    if type (args.file_path) ~= "string" or args.file_path == "" then
        fail ("import_audio: file_path is required")
    end
    -- LIVE FIX: a missing file made Ardour import nothing and raise nothing,
    -- and this handler answered ok/pending. Check the file is there and
    -- readable first (io is open to editor scripts; read_file uses it too).
    local readable = true
    pcall (function ()
        local f = io.open (args.file_path, "rb")
        if f then f:close () else readable = false end
    end)
    if not readable then
        fail ("import_audio: no readable file at " .. args.file_path)
    end
    local sr  = sample_rate ()
    local pos = math.floor ((tonumber (args.position_seconds) or 0) * sr)

    local before = {}
    for r in Session:get_routes ():iter () do before[object_key (r)] = true end
    local function created_route ()
        for r in Session:get_routes ():iter () do
            if not before[object_key (r)] then return r end
        end
        return nil
    end

    -- Journal: the import lands on a NEW track (ImportAsTrack; the fork helper
    -- does the same). Ardour cannot undo track creation, so the inverse is
    -- removing that track again.
    local function journal_import (route)
        local key, name = object_key (route), route:name ()
        return journal_push ("import " .. name, {
            check = function () return true end,
            inverse = function ()
                local r = route_by_key (key)
                if r then Session:remove_route (r) end
            end,
        })
    end

    -- 1) fork helper, if this build has it.
    if caps.fork_import_audio_file then
        local ok, track_id = pcall (function ()
            return ARDOUR.LuaAPI.import_audio_file (Session, args.file_path, pos)
        end)
        if ok and track_id and track_id ~= "" then
            local route = created_route ()
            if route then
                return { ok = true, imported = args.file_path, track_id = route:name (),
                         action_id = journal_import (route), undoable = true }
            end
            -- the helper reported success but no new track appeared: it
            -- imported onto an existing track, which Stem cannot reverse
            -- exactly. Still one journal entry (Python records one action);
            -- its undo says so instead of guessing.
            local tid = (type (track_id) == "string") and track_id or ""
            local action_id = journal_push ("import onto an existing track", {
                check = function ()
                    return false, "that import went onto an existing track; Stem cannot "
                        .. "remove just the imported audio"
                end,
                inverse = function () end,
            })
            return { ok = true, imported = args.file_path, track_id = tid,
                     action_id = action_id, undoable = false }
        end
    end

    -- 2) stock Ardour: Editor:do_import, exactly as the bundled
    --    share/scripts/s_import_files.lua does (identical in 8.12 and 9.8).
    --    Binding: gtk2_ardour/luainstance.cc:945 / :1017 (addRefFunction, because
    --    the timepos_t parameter is by reference). Signature:
    --    public_editor.h:300 / :228.
    if not Editor then
        fail ("no audio import path: this build has neither "
              .. "ARDOUR.LuaAPI.import_audio_file nor an Editor")
    end

    local files = C.StringVector ()
    files:push_back (args.file_path)
    local where = Temporal.timepos_t (pos)

    local ok, err = pcall (function ()
        Editor:do_import (files,
            Editing.ImportDistinctFiles, Editing.ImportAsTrack, ARDOUR.SrcQuality.SrcBest,
            ARDOUR.MidiTrackNameSource.SMFFileAndTrackName,
            ARDOUR.MidiTempoMapDisposition.SMFTempoIgnore,
            where, ARDOUR.PluginInfo (), ARDOUR.Track (), false)
    end)
    if not ok then
        fail ("do_import failed: " .. tostring (err))
    end

    local route = created_route ()
    -- VERIFIED LIVE (8.12 and 9.8): do_import is synchronous; the new track
    -- and its region exist when it returns. So no new track means Ardour
    -- refused the file (unreadable, not audio, unsupported format): an error,
    -- raised before anything is journaled, never "pending".
    if not route then
        fail ("import_audio: Ardour did not import " .. args.file_path
              .. " (no new track appeared; is it an audio file Ardour can read?)")
    end
    return {
        ok        = true,
        imported  = args.file_path,
        track_id  = route:name (),
        pending   = false,
        action_id = journal_import (route),
        undoable  = true,
    }
end

-- defined with the automation code below
local snapshot_timeline, realign_timeline

function handlers.set_tempo (args)
    local bpm = tonumber (args.bpm)
    if not finite (bpm) or bpm <= 0 then fail ("bad bpm: " .. tostring (args.bpm)) end

    -- The inverse needs the tempo being replaced. Read it BEFORE writing.
    -- Exact for a constant tempo at the session start (what Stem writes); a
    -- ramped first tempo would come back unramped — the end tempo of a ramp
    -- is not readable from Lua (Temporal::Tempo binds note_type,
    -- note_types_per_minute, quarter_notes_per_minute only; 9.8
    -- luabindings.cc:816-826).
    local prior = tempo_bpm_read ()
    if not prior then
        -- without the old value there is no exact inverse, and a tempo change
        -- Stem cannot take back is exactly what this work exists to prevent
        fail ("cannot read the current tempo on this build, so a tempo change "
              .. "could not be undone; not changing it")
    end
    assert_no_open_command ()
    -- where every curve point and audio region sits in beats, before the change
    local before = snapshot_timeline ()

    local function write_fork (value)
        local ok, rv = pcall (function ()
            return ARDOUR.LuaAPI.set_session_tempo (Session, value)
        end)
        return ok and rv
    end

    local function write_stock (value)
        -- write_copy MUST be matched by update() or abort_update() — the
        -- snippet share/scripts/s_tempo_map.lua:11-20 says so in its own comment.
        local tm = Temporal.TempoMap.write_copy ()
        local ok, err = pcall (function ()
            tm:set_tempo (Temporal.Tempo (value, value, 4), Temporal.timepos_t (0))
        end)
        if not ok then
            pcall (function () Temporal.TempoMap.abort_update () end)
            fail ("set_tempo failed: " .. tostring (err))
        end
        Temporal.TempoMap.update (tm)
    end

    local via
    -- 1) fork helper, if present. It commits a real Temporal::TempoCommand
    --    (the pattern of 9.8 session.cc:7826 / tempo.cc:5466), so this change
    --    IS on Ardour's undo stack, as its own command — nothing is opened here.
    if caps.fork_set_session_tempo and write_fork (bpm) then
        via = "fork"
    else
        -- 2) stock Ardour: write_copy / set_tempo / update. Bindings:
        --    TempoMap.write_copy / update / abort_update are static functions
        --    (luabindings.cc:839-841 in 8.12, :878-880 in 9.8); TempoMap:set_tempo
        --    takes (Tempo const&, timepos_t const&) (:842 / :881); the Tempo ctor is
        --    (double npm, double end_npm, int note_type) (:778 / :817).
        --
        --    This path CANNOT reach Ardour's undo history: that needs a
        --    Temporal::TempoCommand built from TempoMap::get_state() before and
        --    after, and neither TempoCommand nor TempoMap:get_state is bound to
        --    Lua in 8.12 or 9.8. (The begin/commit this handler used to put
        --    around update() recorded nothing: libtemporal has no access to
        --    session history, so abort_empty_reversible_command dropped it
        --    every time.) The bridge journal is the undo for this path.
        if not caps.tempo_write_copy then
            fail ("no tempo API available in this Ardour build")
        end
        write_stock (bpm)
        via = "tempomap"
    end

    local set_to = tempo_bpm ()
    local kept = realign_timeline (before)
    local action_id = journal_push ("set tempo " .. prior .. " -> " .. bpm, {
        check = function ()
            local now = tempo_bpm ()
            if near (now, prior) then return true end   -- already back
            if not (near (now, bpm) or near (now, set_to)) then
                return false, string.format ("the tempo has been changed since (now %.3f, Stem set %.3f)", now, bpm)
            end
            return true
        end,
        inverse = function ()
            if near (tempo_bpm (), prior) then return end
            local snap = snapshot_timeline ()
            if not (via == "fork" and write_fork (prior)) then write_stock (prior) end
            realign_timeline (snap)
        end,
    })
    return { ok = true, bpm = bpm, via = via, previous_bpm = prior,
             action_id = action_id, undoable = true,
             on_ardour_undo_stack = (via == "fork"),
             automation_kept_on_beat = kept.moved,
             automation_followed_by_ardour = kept.followed,
             markers_kept_on_beat = kept.markers_kept_on_beat,
             audio_regions_off_beat = kept.regions_off_beat }
end

-- The session meter, set at the session start. Same write path as stock
-- set_tempo above (TempoMap.write_copy / update), so the same limits: it is
-- not on Ardour's own undo stack, and the bridge journal is its undo. Notes,
-- regions and curves keep their beats (a meter change moves bar lines, not
-- beats); what changes is where every "bar N" is, and the size of the
-- regions Stem makes from here on (beats_per_bar above).
-- Bindings: Temporal.Meter (divisions_per_bar, note_value) and
-- TempoMap:set_meter (Meter const&, timepos_t const&).
local function meter_read ()
    local ok, d, n = pcall (function ()
        local m = Temporal.TempoMap.read ():meter_at (Temporal.timepos_t (0))
        return m:divisions_per_bar (), m:note_value ()
    end)
    if ok and finite (d) and finite (n) and d > 0 and n > 0 then
        return math.floor (d + 0.5), math.floor (n + 0.5)
    end
    return nil
end

local function meter_write (d, n)
    local tm = Temporal.TempoMap.write_copy ()
    local ok, err = pcall (function ()
        tm:set_meter (Temporal.Meter (d, n), Temporal.timepos_t (0))
    end)
    if not ok then
        pcall (function () Temporal.TempoMap.abort_update () end)
        fail ("set_meter failed: " .. tostring (err))
    end
    Temporal.TempoMap.update (tm)
end

function handlers.set_meter (args)
    local d, n = tonumber (args.divisions), tonumber (args.note_value)
    if not finite (d) or d < 1 or d > 32 or d ~= math.floor (d) then
        fail ("bad meter numerator: " .. tostring (args.divisions))
    end
    if not (n == 2 or n == 4 or n == 8 or n == 16) then
        fail ("bad meter note value: " .. tostring (args.note_value) .. " (2, 4, 8 or 16)")
    end
    if not caps.tempo_write_copy then fail ("no tempo map API in this Ardour build") end
    local pd, pn = meter_read ()
    if not pd then
        fail ("cannot read the current meter on this build, so a meter change could not "
              .. "be undone; not changing it")
    end
    assert_no_open_command ()
    meter_write (d, n)
    local nd, nn = meter_read ()
    if nd ~= d or nn ~= n then
        -- put back what was there rather than leave a half-made change
        pcall (meter_write, pd, pn)
        fail (string.format ("Ardour did not take the meter %d/%d (reads %s/%s)", d, n,
                             tostring (nd), tostring (nn)))
    end
    local label = string.format ("set meter %d/%d -> %d/%d", pd, pn, d, n)
    local action_id = journal_push (label, {
        check = function ()
            local cd, cn = meter_read ()
            if cd == pd and cn == pn then return true end
            if cd == d and cn == n then return true end
            return false, string.format ("the meter has been changed since (now %s/%s, Stem set %d/%d)",
                                         tostring (cd), tostring (cn), d, n)
        end,
        inverse = function ()
            local cd, cn = meter_read ()
            if cd == pd and cn == pn then return end
            meter_write (pd, pn)
        end,
    })
    return { ok = true, meter = string.format ("%d/%d", d, n),
             previous_meter = string.format ("%d/%d", pd, pn),
             beats_per_bar = beats_per_bar (), action_id = action_id, undoable = true,
             on_ardour_undo_stack = false }
end

-- Controllable writes are never on Ardour's undo stack (see UNDO above), so
-- both of these journal the prior value and restore it on undo. set_value can
-- be queued to the RT thread (AutomationControl::check_rt, 9.8
-- automation_control.cc:407-416), so the read-back right after the write may
-- still be the old value; the undo check accepts either the value asked for or
-- the value read back, and refuses only a value neither Stem nor the prior
-- state explains (the user moved the control since).
local function journal_control (label, get_ctrl, prior, wanted, readback)
    return journal_push (label, {
        check = function ()
            local c = get_ctrl ()
            if not c then return false, "that track is gone" end
            local now = c:get_value ()
            if near (now, prior) or near (now, wanted) or near (now, readback) then return true end
            return false, "it has been changed since Stem set it; not undoing over your change"
        end,
        inverse = function ()
            get_ctrl ():set_value (prior, PBD.GroupControlDisposition.NoGroup)
        end,
    })
end

-- Automation. AutomationControl::set_value returns WITHOUT doing anything,
-- and without an error, while the control's automation state is Play
-- (writable(), automation_control.cc:88-95 / :127 in 9.8; same in 8.12). In
-- Touch and Latch, playback overrides the value whenever nobody is touching
-- the control (AutomationList::automation_playback, automation_list.h:91).
-- Before this check Stem answered "ok" and journaled a gain change Ardour
-- had ignored. Off (Ardour's "Manual") and Write take the value.
-- automation_state is bound on AutomationControl in both versions.
local function refuse_if_automated (ctrl, what, track_id)
    local ok, state = pcall (function () return ctrl:automation_state () end)
    if not ok or type (state) ~= "number" or not (ARDOUR.AutoState) then return end
    local A = ARDOUR.AutoState
    local mode = (state == A.Play and "Play") or (state == A.Touch and "Touch")
              or (state == A.Latch and "Latch") or nil
    if mode then
        fail (string.format ("the %s on %s follows its automation lane (mode: %s), so Ardour would "
            .. "ignore or overwrite a fixed value; set that lane to Manual first, or change "
            .. "the curve with write_automation", what, tostring (track_id), mode))
    end
end

function handlers.set_track_gain (args)
    -- any route: a track, a bus or the Master (a bus's fader sets how hard
    -- it drives what comes after it)
    local track = find_route (args.track_id)
    if not track or track:isnil () then fail ("no such track or bus: " .. tostring (args.track_id)) end
    local db = tonumber (args.gain_db)
    if not finite (db) then fail ("bad gain_db: " .. tostring (args.gain_db)) end
    local key   = object_key (track)
    local ctrl  = track:gain_control ()
    refuse_if_automated (ctrl, "fader", args.track_id)
    local prior = ctrl:get_value ()
    local want  = ARDOUR.DSP.dB_to_coefficient (db)
    ctrl:set_value (want, PBD.GroupControlDisposition.NoGroup)
    local action_id = journal_control ("gain on " .. args.track_id, function ()
        local r = route_by_key (key)
        return r and r:gain_control () or nil
    end, prior, want, ctrl:get_value ())
    return { ok = true, action_id = action_id, undoable = true,
             previous_gain_db = ARDOUR.DSP.accurate_coefficient_to_dB (prior) }
end

function handlers.set_track_mute (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track or bus: " .. tostring (args.track_id)) end
    local key   = object_key (route)
    local ctrl  = route:mute_control ()
    refuse_if_automated (ctrl, "mute", args.track_id)
    local prior = ctrl:get_value ()
    local want  = args.muted and 1 or 0
    ctrl:set_value (want, PBD.GroupControlDisposition.NoGroup)
    local action_id = journal_control ((args.muted and "mute " or "unmute ") .. args.track_id, function ()
        local r = route_by_key (key)
        return r and r:mute_control () or nil
    end, prior, want, ctrl:get_value ())
    return { ok = true, action_id = action_id, undoable = true, previously_muted = (prior ~= 0) }
end

-- ======================================================================
-- automation curves: get_automation / write_automation
-- ======================================================================
--
-- Facts measured in real Ardour 8.12 and 9.8 (LIVE_ARDOUR.md, 2026-10-04):
--  * route:gain_control():alist() and route:pan_azimuth_control():alist()
--    are bound and live; size, events, add, clear_list, get_state and
--    memento_command all exist, identically in both. route:pannable() and
--    route:panner() are NOT bound; pan_azimuth_control is the way in.
--  * The lists keep AUDIO time. A beat-time position added
--    (timepos_t.from_ticks) is converted on the way in: 16 beats at 120 BPM
--    read back as a2257920000 (superclock) = 384000 samples. So every point
--    is written and read through timepos_t, which converts with the session
--    tempo map rather than a constant BPM.
--  * ControlList:clear(start, end) is NOT a plain erase: on a list with 0 /
--    8 s / 10 s points, clear(1, 9 s) left 3 points (guard points at the
--    range ends, the 8 s point moved to 9 s). The bridge never calls it; it
--    computes the lane it wants and rebuilds the list (clear_list + add).
--  * add(when, value, false, false) adds exactly that point (no guards, no
--    initial point).
--  * Gain lanes interpolate Exponential (interpolation() == 4), pan Linear
--    (1); the fader curve between 0 and 1.0 is not a straight line in
--    coefficient, it follows the fader's own taper.
--  * set_automation_state(ARDOUR.AutoState.Play) is bound and takes effect at
--    once (automation_state () reads 4).
--  * Pan azimuth 0 = hard left, 1 = hard right (Ardour source: the panners'
--    value_as_string prints "L<100*(1-v)> R<100*v>"); the user-facing value
--    is -1..1, azimuth = (pan + 1) / 2.
--
-- Undo: a lane rewrite is a MementoCommand (before/after XML of the list),
-- committed as one named reversible command, so Ardour's own history holds
-- it (the pattern of Ardour's share/scripts/_fader_automation.lua). The
-- Stem journal entry keeps the lane's prior points and automation state and
-- restores both; it refuses if the lane no longer holds exactly what Stem
-- wrote (the user drew on it, or Ardour recorded over it in Write/Touch).

-- ======================================================================
-- effect plugins and plugin parameters
-- ======================================================================
-- An Ardour PluginInsert's controls are addressed by "parameter number" n:
-- the n-th control port, as plugin:nth_parameter(n) counts them and as
-- ARDOUR.LuaAPI.set_plugin_insert_param takes it. The port id behind it
-- (cid) is what the descriptor and the automation control use. Stem names
-- parameters by their label ("Frequency", "Trim/Gain [dB]"), matched without
-- case, or by n.

local function route_plugin_list (route)
    local out = {}
    for i = 0, 63 do
        local p = try (function () return route:nth_plugin (i) end)
        if not p or try (function () return p:isnil () end) ~= false then break end
        out[#out + 1] = p
    end
    return out
end

local function plugin_of (proc)
    local pi = try (function () return proc:to_insert () end)
    if not pi or try (function () return pi:isnil () end) ~= false then return nil, nil end
    local pl = try (function () return pi:plugin (0) end)
    if not pl or try (function () return pl:isnil () end) ~= false then return pi, nil end
    return pi, pl
end

local function plugin_params (pl)
    local out = {}
    for n = 0, 255 do
        local ok, cid, okr = pcall (function () return pl:nth_parameter (n, true) end)
        if not ok then break end
        local found = okr
        if type (okr) == "table" then found = okr[2] end
        if not found then break end
        if pl:parameter_is_input (cid) then
            local _, t = pl:get_parameter_descriptor (cid, ARDOUR.ParameterDescriptor ())
            local pd = t[2]
            local e = {
                n = n, cid = cid, name = pl:parameter_label (cid),
                min = pd.lower, max = pd.upper, default = pd.normal,
                logarithmic = pd.logarithmic or nil,
                toggle = pd.toggled or nil,
                integer = pd.integer_step or nil,
            }
            if pd.enumeration then
                local okp, sp = pcall (function () return ARDOUR.LuaAPI.desc_scale_points (pd) end)
                if okp and sp then
                    local choices = {}
                    for label, v in pairs (sp) do choices[#choices + 1] = { label = label, value = v } end
                    table.sort (choices, function (a, b) return a.value < b.value end)
                    e.choices = choices
                end
            end
            out[#out + 1] = e
        end
    end
    return out
end

-- plugin_ref: 0-based index in the track's plugin list (the instrument is
-- usually 0), or a name matched without case (exact first, then contained).
local function find_plugin (route, plugin_ref)
    local list = route_plugin_list (route)
    if type (plugin_ref) == "number" then
        local p = list[math.floor (plugin_ref) + 1]
        if not p then
            fail (string.format ("%s has %d plugin(s); there is no plugin %d",
                  route:name (), #list, plugin_ref))
        end
        return p, math.floor (plugin_ref)
    end
    local want = string.lower (tostring (plugin_ref or ""))
    local hit, hit_i
    for i, p in ipairs (list) do
        local name = string.lower (try (function () return p:display_name () end) or "")
        if name == want then return p, i - 1 end
        if not hit and want ~= "" and string.find (name, want, 1, true) then hit, hit_i = p, i - 1 end
    end
    if hit then return hit, hit_i end
    local names = {}
    for _, p in ipairs (list) do names[#names + 1] = try (function () return p:display_name () end) or "?" end
    fail (string.format ("no plugin \"%s\" on %s (it has: %s)", tostring (plugin_ref),
          route:name (), table.concat (names, ", ")))
end

local function find_param (pl, param_ref)
    local params = plugin_params (pl)
    if type (param_ref) == "number" then
        for _, e in ipairs (params) do
            if e.n == math.floor (param_ref) then return e end
        end
    else
        local want = string.lower (tostring (param_ref or ""))
        for _, e in ipairs (params) do
            if string.lower (e.name) == want then return e end
        end
        for _, e in ipairs (params) do
            if want ~= "" and string.find (string.lower (e.name), want, 1, true) then return e end
        end
    end
    local names = {}
    for _, e in ipairs (params) do names[#names + 1] = e.name end
    fail (string.format ("no parameter \"%s\" on %s (it has: %s)", tostring (param_ref),
          pl:name (), table.concat (names, ", ")))
end

local function param_control (pi, cid)
    local c = pi:to_automatable ():automation_control (
        Evoral.Parameter (ARDOUR.AutomationType.PluginAutomation, 0, cid), false)
    if not c or c:isnil () then fail ("that parameter has no control") end
    return c
end

-- everything needed to find the same control again from a journal closure
local function plugin_target (route, plugin_ref, param_ref)
    local proc, index = find_plugin (route, plugin_ref)
    local pi, pl = plugin_of (proc)
    if not pl then fail ("plugin " .. tostring (plugin_ref) .. " is not a plugin insert") end
    local e = find_param (pl, param_ref)
    return {
        proc = proc, index = index, cid = e.cid, param = e,
        plugin_name = proc:display_name (), proc_key = object_key (proc),
        ctrl = param_control (pi, e.cid),
    }
end

local function refind_target (route, tg)
    for _, p in ipairs (route_plugin_list (route)) do
        if object_key (p) == tg.proc_key then
            local pi = plugin_of (p)
            if pi then return param_control (pi, tg.cid) end
        end
    end
    return nil
end

local function param_out (e, value)
    local o = { name = e.name, min = e.min, max = e.max, default = e.default,
                logarithmic = e.logarithmic, toggle = e.toggle, integer = e.integer,
                choices = e.choices }
    if value ~= nil then o.value = value end
    return o
end

local function plugin_summary (route, proc, index, with_params)
    local pi, pl = plugin_of (proc)
    local o = { index = index, name = try (function () return proc:display_name () end),
                active = try (function () return proc:active () end) }
    if pl then
        o.id = try (function () return pl:unique_id () end)
        o.instrument = plugin_is_instrument (pl)
        if with_params then
            local ps = {}
            for _, e in ipairs (plugin_params (pl)) do
                local v = try (function () return param_control (pi, e.cid):get_value () end)
                ps[#ps + 1] = param_out (e, v)
                if #ps >= 48 then break end
            end
            o.parameters = ps
        end
    end
    return o
end

local function effect_catalog ()
    local out, seen = {}, {}
    for info in ARDOUR.LuaAPI.list_plugins ():iter () do
        if not info_is_instrument (info) then
            local plugin_type = ARDOUR.PluginType.name (info.type, true)
            local key = plugin_type .. ":" .. info.unique_id
            local name = info.name or ""
            -- MIDI processors (x42 midifilters) and analysers are not effects
            local midi = string.sub (name, 1, 5) == "MIDI " or info.category == "MIDI"
            local analyser = info.category == "Analyser Plugin" or info.category == "Analyser"
            if not seen[key] and not midi and not analyser then
                seen[key] = true
                local np = 0
                pcall (function () for _ in info:get_presets ():iter () do np = np + 1 end end)
                out[#out + 1] = { id = info.unique_id, name = name, creator = info.creator,
                                  category = info.category, type = plugin_type, presets = np }
            end
        end
    end
    table.sort (out, function (a, b) return string.lower (a.name) < string.lower (b.name) end)
    return out
end

function handlers.list_effects (args)
    return { effects = effect_catalog () }
end

local function find_effect_info (effect_id)
    for info in ARDOUR.LuaAPI.list_plugins ():iter () do
        if not info_is_instrument (info) and (info.unique_id == effect_id or info.name == effect_id) then
            return info
        end
    end
    return nil
end

function handlers.get_plugins (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local out = {}
    if args.plugin ~= nil then
        local proc, index = find_plugin (route, args.plugin)
        out[1] = plugin_summary (route, proc, index, true)
    else
        for i, p in ipairs (route_plugin_list (route)) do
            out[#out + 1] = plugin_summary (route, p, i - 1, args.parameters == true)
        end
    end
    return { track_id = args.track_id, plugins = out }
end

function handlers.add_effect (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local info = find_effect_info (args.effect_id or "")
    if not info then fail ("no effect plugin \"" .. tostring (args.effect_id) .. "\" is installed (list_effects shows them)") end
    assert_no_open_command ()
    local proc = ARDOUR.LuaAPI.new_plugin (Session, info.unique_id, info.type, "")
    if not proc or proc:isnil () then fail ("Ardour could not load " .. info.name) end
    local preset_loaded = false
    if args.preset and args.preset ~= "" then
        local _, pl = plugin_of (proc)
        local p = pl and pl:preset_by_label (args.preset)
        if not (p and p.valid) then fail ("no preset \"" .. args.preset .. "\" for " .. info.name) end
        pl:load_preset (p)
        preset_loaded = true
    end
    -- -1: after the plugins already there, before the fader (where a user
    -- dragging an effect into the strip puts it)
    local rv = route:add_processor_by_index (proc, -1, nil, true)
    if rv ~= 0 then fail ("Ardour refused to add " .. info.name .. " (" .. tostring (rv) .. ")") end
    local index
    for i, p in ipairs (route_plugin_list (route)) do
        if p:sameinstance (proc) then index = i - 1 end
    end
    local key = object_key (route)
    local label = "add " .. info.name .. " on " .. tostring (args.track_id)
    local action_id = journal_push (label, {
        check = function ()
            local r = route_by_key (key)
            if not r then return false, "the track is gone" end
            for _, p in ipairs (route_plugin_list (r)) do
                if p:sameinstance (proc) then return true end
            end
            return false, "that plugin is no longer on the track"
        end,
        inverse = function ()
            local r = route_by_key (key)
            local rv2 = r:remove_processor (proc, nil, true)
            if rv2 ~= 0 then fail ("could not remove " .. info.name .. " (" .. tostring (rv2) .. ")") end
        end,
    })
    local s = plugin_summary (route, proc, index, true)
    return { ok = true, action_id = action_id, undoable = true, track_id = args.track_id,
             plugin = s, preset = preset_loaded and args.preset or nil }
end

-- ======================================================================
-- Vocoder: a carrier synth "talks" with a modulator track's audio.
--
-- LIVE (2026-10-22, 8.12 and 9.8): Calf Vocoder has four audio inputs:
-- in_l/in_r (the carrier) and sidechain/sidechain2 (the modulator), the
-- last two not flagged as side-chain pins, so Ardour maps only the first
-- two and leaves the modulator pins on silence (the vocoder then plays
-- nothing). Route:add_sidechain (proc) gives the insert a one-port
-- side-chain IO; its buffer comes after the channels the route delivers at
-- that point (ins:input_streams ()), so a stereo synth's side-chain is
-- buffer 2 but a mono audio track's is buffer 1, and set_input_map silently
-- refuses a pin mapped to a buffer that does not exist. The modulator
-- track's outputs are moved from wherever they went (normally the Master,
-- where the bare voice would be heard) onto that side-chain port.
local VOCODER_URIS = { "http://calf.sourceforge.net/plugins/Vocoder" }

local function vocoder_info (wanted)
    for info in ARDOUR.LuaAPI.list_plugins ():iter () do
        if wanted and wanted ~= "" then
            if info.unique_id == wanted or info.name == wanted then return info end
        else
            for _, u in ipairs (VOCODER_URIS) do
                if info.unique_id == u then return info end
            end
        end
    end
    return nil
end

local function vocoder_pins (ins)
    local dt = ARDOUR.DataType ("audio")
    local m = ins:input_map (0)
    local out = {}
    for i = 0, 3 do
        local b = m:get (dt, i)
        out[#out + 1] = (b ~= nil and b < 4294967295) and b or -1
    end
    return out
end

-- The vocoder already on a carrier, if any (the first plugin whose id is a
-- known vocoder, or the one asked for by id or name).
local function find_vocoder (route, wanted)
    for i, p in ipairs (route_plugin_list (route)) do
        local _, pl = plugin_of (p)
        if pl then
            local id = try (function () return pl:unique_id () end)
            local nm = try (function () return pl:name () end)
            local hit = false
            if wanted and wanted ~= "" then
                hit = (id == wanted or nm == wanted)
            else
                for _, u in ipairs (VOCODER_URIS) do if id == u then hit = true end end
            end
            if hit then return p, i - 1 end
        end
    end
    return nil
end

-- How a vocoder insert is wired right now, read from Ardour: its
-- side-chain IO, whether the modulator pins sit on the side-chain buffer,
-- which routes feed the side-chain, and whether the modulator also still
-- reaches somewhere else (the Master, where the bare voice would be heard).
local function vocoder_wiring (ins, mod)
    local w = { n = ins:input_streams ():n_audio (), pins = vocoder_pins (ins), fed = false,
                others = {}, leaks = {} }
    local sc = ins:sidechain_input ()
    if sc and not sc:isnil () and sc:n_ports ():n_audio () >= 1 then
        w.sc = sc
        w.port = sc:audio (0):name ()
    end
    w.pins_ok = w.sc ~= nil and w.pins[3] == w.n and w.pins[4] == w.n
    if w.sc then
        local o = mod:output ()
        for i = 0, o:n_ports ():n_audio () - 1 do
            if o:audio (i):connected_to (w.port) then w.fed = true end
        end
        local mkey = object_key (mod)
        for r in Session:get_routes ():iter () do
            if object_key (r) ~= mkey and r:output ():n_ports ():n_audio () > 0 then
                local ro = r:output ()
                for i = 0, ro:n_ports ():n_audio () - 1 do
                    if ro:audio (i):connected_to (w.port) then w.others[#w.others + 1] = r:name (); break end
                end
            end
        end
        -- feeds () lists route inputs only, never a side-chain port
        w.leaks = feeds (mod)
    end
    return w
end

-- Give a vocoder insert its side-chain (when it has none), put both
-- modulator pins on the side-chain buffer and move the modulator's
-- outputs onto the side-chain port. Raises on any step Ardour refuses.
local function wire_vocoder (car, proc, ins, mod, name)
    local sc = ins:sidechain_input ()
    if not sc or sc:isnil () or sc:n_ports ():n_audio () < 1 then
        if not car:add_sidechain (proc) then error ("Ardour refused a side-chain input on " .. name) end
        sc = ins:sidechain_input ()
    end
    if not sc or sc:isnil () or sc:n_ports ():n_audio () < 1 then
        error ("the side-chain input of " .. name .. " has no audio port")
    end
    local n = ins:input_streams ():n_audio ()
    if n == 0 then
        error (car:name () .. " has no audio to vocode (a MIDI track needs an instrument first)")
    end
    local dt = ARDOUR.DataType ("audio")
    local m = ins:input_map (0)
    if n == 1 then m:set (dt, 1, 0) end     -- a mono carrier feeds both carrier pins
    m:set (dt, 2, n); m:set (dt, 3, n)
    ins:set_input_map (0, m)
    local pins = vocoder_pins (ins)
    if pins[3] ~= n or pins[4] ~= n then
        error ("Ardour did not map the modulator pins to the side-chain (pins "
               .. table.concat (pins, ",") .. ", side-chain buffer " .. n .. ")")
    end
    local o = mod:output ()
    o:disconnect_all (nil)
    local scp = sc:audio (0):name ()
    for i = 0, o:n_ports ():n_audio () - 1 do
        local c = o:audio (i):connect (scp)
        if c ~= 0 then error ("Ardour refused to connect " .. mod:name () .. " to the side-chain") end
    end
    if not sc:audio (0):connected () then error ("the side-chain port reads unconnected") end
end

local function vocoder_result (car, proc, ins, index, mod, extra)
    local sc = ins:sidechain_input ()
    local out = {
        ok = true, track_id = car:name (), modulator_id = mod:name (),
        plugin = plugin_summary (car, proc, index, false),
        sidechain_port = sc:audio (0):name (),
        modulator_pins = vocoder_pins (ins),
        modulator_feeds = (function ()
            local f = feeds (mod)
            if mod:output ():audio (0):connected_to (sc:audio (0):name ()) then
                f[#f + 1] = sc:name ()
            end
            return f
        end) (),
    }
    for k, v in pairs (extra or {}) do out[k] = v end
    return out
end

-- LIVE (2026-10-23, 8.12 and 9.8): the side-chain IO, the pin map and the
-- modulator's connection all come back after save, quit and reopen, and the
-- reopened session renders the same vocoded lead. A chat that asks for the
-- vocoder again after a reopen (or twice in one session) used to add a
-- SECOND vocoder in series: the modulator was moved off the first one, so
-- the first played silence and the second vocoded that silence. Now a
-- carrier that already has a vocoder fed by this modulator is left alone
-- ("already wired"), and one whose wiring is broken (no side-chain, pins
-- off it, the modulator unplugged or also feeding the Master) is repaired
-- in place as one undoable step.
function handlers.add_vocoder (args)
    local car = find_route (args.track_id)
    if not car or car:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local mod = find_route (args.modulator_id)
    if not mod or mod:isnil () then fail ("no such modulator track: " .. tostring (args.modulator_id)) end
    if car:is_master () or mod:is_master () then fail ("the Master cannot be a vocoder's carrier or modulator") end
    if object_key (car) == object_key (mod) then fail ("the carrier and the modulator must be different tracks") end
    local n_mod = mod:output ():n_ports ():n_audio ()
    if n_mod == 0 then fail (mod:name () .. " has no audio outputs to feed the vocoder") end
    local key, mkey = object_key (car), object_key (mod)

    local existing, eidx = find_vocoder (car, args.plugin_id)
    if existing then
        local eins = existing:to_insert ()
        local ename = existing:display_name ()
        local w = vocoder_wiring (eins, mod)
        if not w.fed and #w.others > 0 then
            fail (car:name () .. " already has " .. ename .. ", fed by " .. table.concat (w.others, ", ")
                  .. "; undo that one or use another carrier track for " .. mod:name ())
        end
        if w.pins_ok and w.fed and #w.leaks == 0 then
            return vocoder_result (car, existing, eins, eidx, mod, {
                track_id = args.track_id, modulator_id = args.modulator_id,
                already_wired = true, undoable = false,
                note = car:name () .. " already has " .. ename .. " fed by " .. mod:name () .. "; nothing changed" })
        end
        local fixed = {}
        if not w.sc then fixed[#fixed + 1] = "side-chain input added" end
        if w.sc and not w.pins_ok then fixed[#fixed + 1] = "modulator pins put back on the side-chain" end
        if not w.fed then fixed[#fixed + 1] = mod:name () .. " reconnected to the side-chain" end
        if #w.leaks > 0 then fixed[#fixed + 1] = mod:name () .. " taken off " .. table.concat (w.leaks, ", ") end
        assert_no_open_command ()
        local saved = output_targets (mod)
        local old_map = eins:input_map (0)
        local had_sc = w.sc ~= nil
        local function unrepair ()
            local m = route_by_key (mkey)
            if m then restore_outputs (m, saved) end
            try (function () eins:set_input_map (0, old_map) end)
            local r = route_by_key (key)
            if r and not had_sc then try (function () return r:remove_sidechain (existing) end) end
        end
        local ok, err = pcall (wire_vocoder, car, existing, eins, mod, ename)
        if not ok then
            unrepair ()
            fail ("add_vocoder: repairing " .. ename .. ": " .. tostring (err))
        end
        local action_id = journal_push ("repair vocoder on " .. car:name () .. " from " .. mod:name (), {
            check = function ()
                local r = route_by_key (key)
                if not r then return false, "the carrier track is gone" end
                for _, p in ipairs (route_plugin_list (r)) do
                    if p:sameinstance (existing) then return true end
                end
                return false, "that vocoder is no longer on the track"
            end,
            inverse = unrepair,
        })
        return vocoder_result (car, existing, eins, eidx, mod, {
            track_id = args.track_id, modulator_id = args.modulator_id,
            repaired = fixed, undoable = true, action_id = action_id })
    end

    local info = vocoder_info (args.plugin_id)
    if not info then
        fail ("no vocoder plugin is installed (Calf Vocoder, from Debian's calf-plugins, takes a carrier and a modulator)")
    end
    assert_no_open_command ()

    local proc = ARDOUR.LuaAPI.new_plugin (Session, info.unique_id, info.type, "")
    if not proc or proc:isnil () then fail ("Ardour could not load " .. info.name) end
    local rv = car:add_processor_by_index (proc, -1, nil, true)
    if rv ~= 0 then fail ("Ardour refused to add " .. info.name .. " (" .. tostring (rv) .. ")") end
    local ins = proc:to_insert ()
    local saved = output_targets (mod)

    local function undo_now ()
        local m = route_by_key (mkey)
        if m then restore_outputs (m, saved) end
        local r = route_by_key (key)
        if r then r:remove_processor (proc, nil, true) end
    end

    local ok, err = pcall (wire_vocoder, car, proc, ins, mod, info.name)
    if not ok then
        undo_now ()
        fail ("add_vocoder: " .. tostring (err))
    end

    local index
    for i, p in ipairs (route_plugin_list (car)) do
        if p:sameinstance (proc) then index = i - 1 end
    end
    local label = "vocoder on " .. tostring (args.track_id) .. " from " .. tostring (args.modulator_id)
    local action_id = journal_push (label, {
        check = function ()
            local r = route_by_key (key)
            if not r then return false, "the carrier track is gone" end
            for _, p in ipairs (route_plugin_list (r)) do
                if p:sameinstance (proc) then return true end
            end
            return false, "that vocoder is no longer on the track"
        end,
        inverse = undo_now,
    })
    return vocoder_result (car, proc, ins, index, mod, {
        undoable = true, action_id = action_id,
        track_id = args.track_id, modulator_id = args.modulator_id,
        modulator_fed_before = (function ()
            local names, seen = {}, {}
            for i = 0, n_mod - 1 do
                for _, pn in ipairs (saved[i] or {}) do
                    local rn = pn:match ("^(.*)/[^/]*$") or pn
                    if not seen[rn] then seen[rn] = true; names[#names + 1] = rn end
                end
            end
            return names
        end) (),
    })
end

function handlers.set_plugin_parameter (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local tg = plugin_target (route, args.plugin, args.parameter)
    local e, ctrl = tg.param, tg.ctrl
    local value = tonumber (args.value)
    if not finite (value) then fail ("value must be a number") end
    if value < e.min - 1e-6 or value > e.max + 1e-6 then
        fail (string.format ("%s runs %g to %g, got %g", e.name, e.min, e.max, value))
    end
    if ctrl:automation_state () == ARDOUR.AutoState.Play and ctrl:alist ():size () > 0 then
        fail (string.format ("%s on %s plays an automation curve, which would override this; "
              .. "change the curve (write_automation) or remove it first", e.name, tg.plugin_name))
    end
    assert_no_open_command ()
    local before = ctrl:get_value ()
    ctrl:set_value (value, PBD.GroupControlDisposition.NoGroup)
    local now = ctrl:get_value ()
    local key = object_key (route)
    local label = string.format ("%s %s on %s", tg.plugin_name, e.name, tostring (args.track_id))
    local action_id = journal_push (label, {
        check = function ()
            local r = route_by_key (key)
            if not r then return false, "the track is gone" end
            local c = refind_target (r, tg)
            if not c then return false, "that plugin is no longer on the track" end
            if math.abs (c:get_value () - now) > 1e-4 * math.max (1, math.abs (now)) then
                return false, "the parameter has been changed since"
            end
            return true
        end,
        inverse = function ()
            local c = refind_target (route_by_key (key), tg)
            c:set_value (before, PBD.GroupControlDisposition.NoGroup)
        end,
    })
    return { ok = true, action_id = action_id, undoable = true, plugin = tg.plugin_name,
             plugin_index = tg.index, parameter = e.name, previous = before, value = now }
end

-- set_instrument_preset (2026-11-06): load another preset on a track's
-- instrument (or the plugin named), live. A preset is matched by its label:
-- exactly, then without case, then as the patch after "role: " in Stem's
-- "Stem <role>: <patch>" Surge XT presets (stem/surge.py), then contained.
-- Undo loads the preset that was loaded before; with none known (a plugin
-- that never had a preset loaded) the swap is not undoable and says so.
function handlers.set_instrument_preset (args)
    local PRESET = {}
    function PRESET.labels (pl)
        local out = {}
        pcall (function ()
            for pr in pl:get_info ():get_presets ():iter () do out[#out + 1] = pr.label end
        end)
        return out
    end

    function PRESET.match (labels, want)
        local lw = string.lower (want)
        for _, l in ipairs (labels) do if l == want then return l end end
        for _, l in ipairs (labels) do if string.lower (l) == lw then return l end end
        for _, l in ipairs (labels) do
            local ll = string.lower (l)
            if #ll > #lw + 1 and string.sub (ll, -(#lw + 2)) == ": " .. lw then return l end
        end
        for _, l in ipairs (labels) do
            if lw ~= "" and string.find (string.lower (l), lw, 1, true) then return l end
        end
        return nil
    end
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local want = tostring (args.preset or "")
    if want == "" then fail ("preset must name a preset") end
    local proc, index
    if args.plugin ~= nil then
        proc, index = find_plugin (route, args.plugin)
    else
        for i, p in ipairs (route_plugin_list (route)) do
            local _, pl = plugin_of (p)
            if pl and plugin_is_instrument (pl) then proc, index = p, i - 1 break end
        end
        if not proc then fail (route:name () .. " has no instrument plugin; name one with plugin") end
    end
    local _, pl = plugin_of (proc)
    if not pl then fail ("plugin " .. tostring (index) .. " on " .. route:name () .. " is not a plugin insert") end
    local labels = PRESET.labels (pl)
    local pr = try (function () return pl:preset_by_label (want) end)
    if not (pr and pr.valid) then
        local hit = PRESET.match (labels, want)
        if hit then pr = try (function () return pl:preset_by_label (hit) end) end
    end
    if not (pr and pr.valid) then
        local shown = {}
        for i = 1, math.min (#labels, 40) do shown[i] = labels[i] end
        fail (string.format ("no preset \"%s\" on %s (it has %d: %s)", want,
              try (function () return pl:name () end) or "that plugin", #labels,
              #labels > 0 and table.concat (shown, ", ") or "none listed"))
    end
    assert_no_open_command ()
    local lp = try (function () return pl:last_preset () end)
    local before = (lp and lp.valid and lp.label and lp.label ~= "") and lp.label or nil
    local loaded = try (function () return pl:load_preset (pr) end)
    if not loaded then fail ("Ardour did not load preset \"" .. tostring (pr.label) .. "\"") end
    local now = pr.label
    local key, pkey = object_key (route), object_key (proc)
    local pname = try (function () return proc:display_name () end) or try (function () return pl:name () end)
    local function same_plugin ()
        local r = route_by_key (key)
        if not r then return nil, "the track is gone" end
        for _, p in ipairs (route_plugin_list (r)) do
            if object_key (p) == pkey then
                local _, q = plugin_of (p)
                if q then return q end
            end
        end
        return nil, "that plugin is no longer on the track"
    end
    local label = string.format ("preset %s on %s", now, tostring (args.track_id))
    local entry = {
        check = function ()
            local q, why = same_plugin ()
            if not q then return false, why end
            local cur = try (function () return q:last_preset () end)
            if not (cur and cur.valid and cur.label == now) then
                return false, "another preset has been loaded since"
            end
            return true
        end,
        inverse = function ()
            local q = same_plugin ()
            if q and before then
                local bp = q:preset_by_label (before)
                if bp and bp.valid then q:load_preset (bp) end
            end
        end,
    }
    if not before then
        entry.check = function () return false, "no preset was loaded before, so there is none to go back to" end
    end
    local action_id = journal_push (label, entry)
    return { ok = true, action_id = action_id, undoable = before ~= nil, plugin = pname,
             plugin_index = index, preset = now, previous = before }
end

local AUTO_NAMES = { [0] = "manual", [1] = "write", [2] = "touch", [4] = "play", [8] = "latch" }
local GAIN_SILENCE_DB = -90.0
local GAIN_MAX_DB = 6.0

local function auto_mode_name (state)
    return AUTO_NAMES[state] or tostring (state)
end

local function automation_control (route, parameter, args)
    local ctrl
    if parameter == "gain" then
        ctrl = route:gain_control ()
    elseif parameter == "pan" then
        local ok, c = pcall (function () return route:pan_azimuth_control () end)
        ctrl = ok and c or nil
    elseif parameter == "send" then
        -- an aux send's level lane (Send:gain_control, a BusSendLevel
        -- control with its own AutomationList; LIVE 2026-10-26 on 8.12 and
        -- 9.8). The send's pan has no lane Stem can reach: on stock Ardour
        -- an aux send's panner is linked to the track's own pan
        -- (link-send-and-route-panner, on by default), and Lua binds neither
        -- Delivery:panner_shell nor PannerShell:set_linked_to_route, and
        -- Route:send_pan_azimuth_controllable returns nil (Mixbus only).
        args = args or {}
        if args.bus_id == nil then fail ("a send curve needs bus_id (the bus the send goes to)") end
        local dest = send_dest (args.bus_id)
        local s = send_to (route, dest)
        if not s then
            fail (route:name () .. " has no send to " .. dest:name () .. "; add_send first")
        end
        ctrl = s:to_send ():gain_control ()
    elseif parameter == "plugin" then
        args = args or {}
        if args.plugin == nil or args.plugin_parameter == nil then
            fail ("a plugin curve needs plugin (name or index) and plugin_parameter (its name)")
        end
        local tg = plugin_target (route, args.plugin, args.plugin_parameter)
        return tg.ctrl, tg
    else
        fail ("parameter must be gain, pan, send or plugin, got " .. tostring (parameter))
    end
    if not ctrl or ctrl:isnil () then
        fail (string.format ("%s has no %s control", route:name (),
              parameter == "pan" and "pan (its output is not panned)" or parameter))
    end
    return ctrl
end

-- user value <-> control value
local function to_control (parameter, x)
    if parameter == "plugin" then return x end   -- plugin lanes hold the value itself
    if parameter == "gain" or parameter == "send" then
        if x <= GAIN_SILENCE_DB then return 0.0 end
        return ARDOUR.DSP.dB_to_coefficient (x)
    end
    return (x + 1.0) / 2.0
end

local function from_control (parameter, v)
    if parameter == "plugin" then return v end
    if parameter == "gain" or parameter == "send" then
        if v <= 0 then return GAIN_SILENCE_DB end
        local db = ARDOUR.DSP.accurate_coefficient_to_dB (v)
        if not finite (db) or db < GAIN_SILENCE_DB then return GAIN_SILENCE_DB end
        return db
    end
    return v * 2.0 - 1.0
end

-- the lane as { {s = samples, v = control value}, ... } in time order
local function lane_events (al)
    local out = {}
    for e in al:events ():iter () do
        out[#out + 1] = { s = e.when:samples (), v = e.value }
    end
    table.sort (out, function (a, b) return a.s < b.s end)
    return out
end

local function same_events (a, b)
    if #a ~= #b then return false end
    for i = 1, #a do
        if a[i].s ~= b[i].s or math.abs (a[i].v - b[i].v) > 1e-9 then return false end
    end
    return true
end

-- the list holds exactly these events (nothing on Ardour's history)
local function fill_lane (al, events)
    al:clear_list ()
    for _, e in ipairs (events) do
        al:add (Temporal.timepos_t (to_int (e.s)), e.v, false, false)
    end
end

-- ----------------------------------------------------------------------
-- keeping the timeline on its beats through a tempo change
-- ----------------------------------------------------------------------
-- LIVE (2026-10-04, LIVE_ARDOUR.md): set the tempo to 90 after a pan point at
-- beat 8 of a 120 BPM session. Ardour 8.12 moved the point to stay on beat 8;
-- Ardour 9.8 left it at the same sample, which is beat 6 at the new tempo. So
-- on 9.x every curve written before "slow it down to 90" slid off its bars:
-- a fade over bars 1-4 became a fade over bars 1-3.
--
-- set_tempo now reads every gain and pan lane in beats before the change,
-- and after it puts back on its beats any lane Ardour left where it was. A
-- lane Ardour moved itself (8.12) is left alone, and so is one that changed
-- in some other way. The lane rewrite is not a command on Ardour's history,
-- like the stock tempo write it goes with (see set_tempo).
--
-- Audio regions keep their position in time, as Ardour keeps them. They are
-- not moved; the ones whose beat changed are reported, so the agent can say
-- so or move them on purpose.
local function events_on_ticks (a, ticks)
    if #a ~= #ticks then return false end
    for i = 1, #a do
        if math.abs (sample_to_tick (a[i].s) - ticks[i].t) > 1
           or math.abs (a[i].v - ticks[i].v) > 1e-9 then return false end
    end
    return true
end

local function with_ticks (events)
    local out = {}
    for i, e in ipairs (events) do out[i] = { s = e.s, v = e.v, t = sample_to_tick (e.s) } end
    return out
end

local function events_at_ticks (tev)
    local out = {}
    for i, e in ipairs (tev) do out[i] = { s = tick_to_sample (e.t), v = e.v } end
    return out
end

-- Markers and ranges (not the session range, loop or punch). LIVE
-- (2026-10-23, 8.12 and 9.8): Ardour keeps every Location in audio time,
-- even one added at a beat-time position or moved with Location:set_start
-- (is_beats () reads false), so a tempo change left "Drop" at its old
-- second: 122 -> 100 bpm moved a marker at beat 16 to beat 13.1. Stem's
-- set_tempo keeps beats for notes and curves, so it now keeps them for
-- markers too.
local function timeline_marks ()
    local out = {}
    local list = try (function () return Session:locations ():list () end)
    if not list then return out end
    for l in list:iter () do
        local mark  = try (function () return l:is_mark () end) == true
        local range = try (function () return l:is_range_marker () end) == true
        local xrun  = try (function () return l:is_xrun () end) == true
        if (mark or range) and not xrun then
            local s = try (function () return l:start ():samples () end)
            local e = try (function () return l:_end ():samples () end)
            if finite (s) then
                out[#out + 1] = { loc = l, range = range, t = sample_to_tick (s),
                                  te = finite (e) and sample_to_tick (e) or nil }
            end
        end
    end
    return out
end

snapshot_timeline = function ()
    local snap = { lanes = {}, regions = {}, marks = timeline_marks () }
    for r in Session:get_routes ():iter () do
        for _, p in ipairs ({ "gain", "pan" }) do
            local ok, c = pcall (automation_control, r, p)
            if ok then
                local ev = lane_events (c:alist ())
                if #ev > 0 then
                    snap.lanes[#snap.lanes + 1] = { key = object_key (r), name = r:name (),
                                                    parameter = p, events = with_ticks (ev) }
                end
            end
        end
        -- send level lanes too (Ardour keeps them in audio time)
        each_send (r, function (s)
            local t = send_target (s)
            local c = t and try (function () return s:to_send ():gain_control () end)
            local ev = c and lane_events (c:alist ()) or {}
            if #ev > 0 then
                snap.lanes[#snap.lanes + 1] = { key = object_key (r), name = r:name (),
                                                parameter = "send", args = { bus_id = t:name () },
                                                events = with_ticks (ev) }
            end
            return false
        end)
        local tr = r:to_track ()
        if not tr:isnil () and tr:to_midi_track ():isnil () then
            pcall (function ()
                for g in tr:playlist ():region_list ():iter () do
                    snap.regions[#snap.regions + 1] = { track = r:name (), region = g, key = region_key (g),
                        t = sample_to_tick (g:position ():samples ()) }
                end
            end)
        end
    end
    return snap
end

realign_timeline = function (snap)
    local moved, followed = {}, 0
    -- Ardour left the lane where it was in time, give or take its own
    -- rounding. LIVE (2026-10-26, 8.12 and 9.8): a send's level lane is kept
    -- in audio time, and a tempo change rewrote its points up to 8 samples
    -- off (beat 3.98 at 120 -> 1.990104 s, read back at 1.990278 s), so the
    -- exact comparison saw "changed some other way" and left the curve a
    -- beat early at 90 bpm. 64 samples is 1.3 ms at 48 kHz.
    local function left_in_time (a, b)
        if #a ~= #b then return false end
        for i = 1, #a do
            if math.abs (a[i].s - b[i].s) > 64 or math.abs (a[i].v - b[i].v) > 1e-9 then return false end
        end
        return true
    end
    for _, L in ipairs (snap.lanes) do
        local r = route_by_key (L.key)
        local ok, c = false, nil
        if r then ok, c = pcall (automation_control, r, L.parameter, L.args) end
        if ok then
            local al = c:alist ()
            local now = lane_events (al)
            if events_on_ticks (now, L.events) then
                followed = followed + 1                 -- Ardour moved it (8.12)
            elseif same_events (now, L.events) or left_in_time (now, L.events) then
                fill_lane (al, events_at_ticks (L.events))
                moved[#moved + 1] = { track = L.name, points = #L.events,
                                      parameter = L.args and ("send " .. tostring (L.args.bus_id)) or L.parameter }
            end
        end
    end
    local off = {}
    for _, g in ipairs (snap.regions) do
        local okp, t = pcall (function () return sample_to_tick (g.region:position ():samples ()) end)
        if okp and math.abs (t - g.t) > 1 then
            off[#off + 1] = { track = g.track, region_id = g.key,
                              was_beat = g.t / TPB, now_beat = t / TPB }
        end
    end
    local marks = 0
    for _, m in ipairs (snap.marks or {}) do
        local okp, t = pcall (function () return sample_to_tick (m.loc:start ():samples ()) end)
        if okp and math.abs (t - m.t) > 1 then
            local s = Temporal.timepos_t (to_int (tick_to_sample (m.t)))
            local e = s
            if m.range and m.te then e = Temporal.timepos_t (to_int (tick_to_sample (m.te))) end
            if pcall (function () m.loc:set (s, e) end) then marks = marks + 1 end
        end
    end
    return { moved = moved, followed = followed, regions_off_beat = off, markers_kept_on_beat = marks }
end

local function lane_points (parameter, events)
    local pts = {}
    for _, e in ipairs (events) do
        pts[#pts + 1] = {
            beat  = Temporal.timepos_t (to_int (e.s)):beats ():to_ticks () / TPB,
            value = from_control (parameter, e.v),
        }
    end
    return pts
end

local function lane_info (route, parameter)
    local ok, ctrl = pcall (automation_control, route, parameter)
    if not ok then return { mode = "none", points = {}, note = tostring (ctrl) } end
    return {
        mode   = auto_mode_name (ctrl:automation_state ()),
        unit   = parameter == "gain" and "dB" or "-1 left .. +1 right",
        points = lane_points (parameter, lane_events (ctrl:alist ())),
    }
end

local function plugin_lanes (route)
    local out = {}
    for i, p in ipairs (route_plugin_list (route)) do
        local pi, pl = plugin_of (p)
        if pl then
            for _, e in ipairs (plugin_params (pl)) do
                local c = try (function () return param_control (pi, e.cid) end)
                if c and c:alist ():size () > 0 then
                    out[#out + 1] = { plugin = p:display_name (), plugin_index = i - 1,
                                      parameter = e.name, min = e.min, max = e.max,
                                      mode = auto_mode_name (c:automation_state ()),
                                      points = lane_points ("plugin", lane_events (c:alist ())) }
                end
            end
        end
    end
    return out
end

function handlers.get_automation (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    -- every plugin parameter's current value, compact: lets a fingerprint
    -- see set_plugin_parameter (which moves no lane, note or fader).
    -- Instruments too (2026-10-27): they were skipped, so create_saw_stack's
    -- 13 JX10 settings, the 808's Monosynth setup and any synth tweak read
    -- "nothing measurable changed" and their undo could not be checked. A
    -- synth with a very long parameter list counts its first 128.
    local values = {}
    for i, p in ipairs (route_plugin_list (route)) do
        local pi, pl = plugin_of (p)
        if pl then
            local limit = plugin_is_instrument (pl) and 128 or math.huge
            for n, e in ipairs (plugin_params (pl)) do
                if n > limit then break end
                local v = try (function () return param_control (pi, e.cid):get_value () end)
                if v then values[#values + 1] = string.format ("%d:%s=%.5g", i - 1, e.name, v) end
            end
        end
    end
    local out = { track_id = args.track_id,
                  gain = lane_info (route, "gain"), pan = lane_info (route, "pan"),
                  plugins = plugin_lanes (route), plugin_values = values }
    -- each aux send's level lane, as "send <bus>" (dB, like gain)
    each_send (route, function (s)
        local t = send_target (s)
        local c = t and try (function () return s:to_send ():gain_control () end)
        if c then
            out["send " .. t:name ()] = {
                mode = auto_mode_name (c:automation_state ()), unit = "dB", bus_id = t:name (),
                points = lane_points ("send", lane_events (c:alist ())) }
        end
        return false
    end)
    return out
end

-- replace the list's contents with events, as ONE reversible command in
-- Ardour's history (MementoCommand: the list's XML before and after)
local function rewrite_lane (al, events, name)
    local before_events = lane_events (al)
    local before = al:get_state ()
    local ok, err = pcall (fill_lane, al, events)
    if not ok then
        pcall (fill_lane, al, before_events)    -- leave the lane as it was
        error (err, 0)
    end
    local after = al:get_state ()
    Session:begin_reversible_command (name)
    Session:add_command (al:memento_command (before, after))
    Session:commit_reversible_command (nil)
end

function handlers.write_automation (args)
    local route = find_route (args.track_id)
    if not route or route:isnil () then fail ("no such track: " .. tostring (args.track_id)) end
    local parameter = args.parameter
    local clear = args.clear or "range"
    if clear ~= "range" and clear ~= "all" and clear ~= "none" then
        fail ("clear must be range, all or none, got " .. tostring (clear))
    end
    local ctrl, tg = automation_control (route, parameter, args)

    -- validate everything before touching the lane
    local new = {}
    for i, p in ipairs (args.points or {}) do
        local beat, value = tonumber (p.beat), tonumber (p.value)
        if not finite (beat) or not finite (value) or beat < 0 then
            fail (string.format ("point %d: needs a beat >= 0 and a value, got %s / %s",
                  i, tostring (p.beat), tostring (p.value)))
        end
        if (parameter == "gain" or parameter == "send") and value > GAIN_MAX_DB + 1e-9 then
            fail (string.format ("point %d: %s tops out at +6 dB, got %s", i,
                  parameter == "send" and "a send level" or "gain", tostring (value)))
        end
        if tg and (value < tg.param.min - 1e-6 or value > tg.param.max + 1e-6) then
            fail (string.format ("point %d: %s runs %g to %g, got %s", i, tg.param.name,
                  tg.param.min, tg.param.max, tostring (value)))
        end
        if parameter == "pan" and (value < -1 - 1e-9 or value > 1 + 1e-9) then
            fail (string.format ("point %d: pan runs -1 (left) to 1 (right), got %s", i, tostring (value)))
        end
        local s = Temporal.timepos_t.from_ticks (to_int (beats_to_ticks (beat))):samples ()
        new[#new + 1] = { s = s, v = to_control (parameter, value), beat = beat }
    end
    table.sort (new, function (a, b) return a.s < b.s end)
    for i = 2, #new do
        if new[i].s == new[i - 1].s then
            fail (string.format ("two points on beat %s; a lane holds one value per instant",
                  tostring (new[i].beat)))
        end
    end
    if #new == 0 and clear ~= "all" then
        fail ("no points to write (to remove a curve, send no points with clear=all)")
    end
    assert_no_open_command ()

    local al = ctrl:alist ()
    local key = object_key (route)
    local prior = lane_events (al)
    local prior_state = ctrl:automation_state ()
    -- the control's own value, which playing a curve moves. LIVE FIX
    -- (2026-10-06, 8.12 and 9.8): undo put the lane's points and mode back
    -- but left the value where the curve had driven it, so after undoing
    -- "pan the bus hard left" the bus still played hard left (the exported
    -- mix was left-only) while verification said restored.
    local okp, prior_value = pcall (function () return ctrl:get_value () end)
    if not okp or not finite (prior_value) then prior_value = nil end

    local kept = {}
    if clear == "range" then
        local lo, hi = new[1].s, new[#new].s
        for _, e in ipairs (prior) do
            if e.s < lo or e.s > hi then kept[#kept + 1] = e end
        end
    elseif clear == "none" then
        local at = {}
        for _, e in ipairs (new) do at[e.s] = true end
        for _, e in ipairs (prior) do
            if not at[e.s] then kept[#kept + 1] = e end
        end
    end
    local lane = {}
    for _, e in ipairs (kept) do lane[#lane + 1] = { s = e.s, v = e.v } end
    for _, e in ipairs (new) do lane[#lane + 1] = { s = e.s, v = e.v } end
    table.sort (lane, function (a, b) return a.s < b.s end)

    local label = string.format ("%s automation on %s", parameter, tostring (args.track_id))
    if parameter == "send" then
        label = string.format ("send level to %s automation on %s", tostring (args.bus_id), tostring (args.track_id))
    end
    if tg then
        label = string.format ("%s %s automation on %s", tg.plugin_name, tg.param.name, tostring (args.track_id))
    end
    local function ctrl_of (r)
        if tg then
            local c = refind_target (r, tg)
            if not c then error ("that plugin is no longer on the track", 0) end
            return c
        end
        return automation_control (r, parameter, args)
    end
    rewrite_lane (al, lane, "Stem: " .. label)

    local want_state = prior_state
    if #new == 0 then
        want_state = ARDOUR.AutoState.Off       -- curve removed: the fader works again
    elseif args.play ~= false then
        want_state = ARDOUR.AutoState.Play      -- so the curve is heard
    end
    if want_state ~= prior_state then ctrl:set_automation_state (want_state) end

    local written = lane_events (al)
    -- The same points in beats. After a tempo change the lane holds them at
    -- other samples (moved by Ardour on 8.12, by set_tempo on 9.x), and that
    -- is still exactly Stem's curve. LIVE (2026-10-04, 8.12): undo after a
    -- tempo change refused, because the lane no longer held the samples Stem
    -- had written. The prior points go back on their beats for the same reason.
    local written_t, prior_t = with_ticks (written), with_ticks (prior)
    local action_id = journal_push (label, {
        check = function ()
            local r = route_by_key (key)
            if not r then return false, "that track is gone" end
            local ok, c = pcall (ctrl_of, r)
            if not ok then return false, tostring (c) end
            local now = lane_events (c:alist ())
            if not same_events (now, written) and not events_on_ticks (now, written_t) then
                return false, "the lane has been edited since Stem wrote it; not undoing over your change"
            end
            return true
        end,
        inverse = function ()
            local r = route_by_key (key)
            local c = ctrl_of (r)
            local back = prior
            if not same_events (lane_events (c:alist ()), written) then back = events_at_ticks (prior_t) end
            rewrite_lane (c:alist (), back, "Stem: undo " .. label)
            if c:automation_state () ~= prior_state then c:set_automation_state (prior_state) end
            -- under Play the restored curve drives the value again; in
            -- Manual (Off) nothing would, so put it back as it was
            if prior_value ~= nil and prior_state == ARDOUR.AutoState.Off then
                c:set_value (prior_value, PBD.GroupControlDisposition.NoGroup)
            end
        end,
    })
    -- A removed curve leaves the control where the curve had it at the
    -- playhead (live 2026-10-06, both versions: after removing a -1 -> +1 pan
    -- sweep with the playhead at 0 the track stayed hard left, and the next
    -- export was left-only). Say where it is now, so it is not a surprise.
    local value_now
    if #new == 0 then
        local okv, cv = pcall (function () return ctrl:get_value () end)
        if okv and finite (cv) then value_now = from_control (parameter, cv) end
    end
    return {
        ok = true, action_id = action_id, undoable = true, parameter = parameter,
        plugin = tg and tg.plugin_name or nil, plugin_index = tg and tg.index or nil,
        plugin_parameter = tg and tg.param.name or nil,
        bus_id = parameter == "send" and args.bus_id or nil,
        points_written = #new, points_removed = #prior - #kept,
        lane_points = #written,
        mode = auto_mode_name (ctrl:automation_state ()),
        previous_mode = auto_mode_name (prior_state),
        value_now = value_now,
    }
end

function handlers.add_marker (args)
    -- FIX: Session:locations():add_mark(...) DOES NOT EXIST. The Locations class
    -- is bound in both versions (luabindings.cc:1251 in 8.12, :1296 in 9.8) and
    -- exposes list/mark_at/add_range/remove/... — but no add_mark. Calling it
    -- raised "attempt to call a nil value (method 'add_mark')" AFTER
    -- Session:begin_reversible_command had already opened a command. Ardour
    -- then ABORTS the next begin_reversible_command together with the dangling
    -- one (session_state.cc:3382 in 8.12, history_owner.cc:68 in 9.8), so the
    -- user's next real edit silently never reached the undo history.
    --
    -- The supported route is the editor's own marker action, which opens and
    -- commits its own undo record ("add marker", a MementoCommand on Locations —
    -- 9.8 editor_ops.cc:1972 add_location_mark_with_flag): Editor:mouse_add_new_marker
    -- (timepos_t, flags, cue_id), bound at gtk2_ardour/luainstance.cc:1040 (8.12)
    -- / :1007 (9.8). This is exactly what the bundled share/scripts/add_cdmarker.lua:5
    -- does. Nothing is opened around it (commands cannot nest).
    if not Editor then fail ("no Editor: cannot add a marker") end
    local sr  = sample_rate ()
    local secs, pos
    if args.position_beats ~= nil then
        -- a beat goes through Ardour's tempo map, so "bar 17" lands on bar 17
        -- whatever the tempo (the caller does no seconds arithmetic)
        local b = tonumber (args.position_beats)
        if not finite (b) or b < 0 then fail ("bad position_beats: " .. tostring (args.position_beats)) end
        local s = tick_to_sample (b * TPB)
        pos = Temporal.timepos_t (to_int (s))
        secs = s / sr
    else
        secs = tonumber (args.position_seconds or 0)
        if not finite (secs) or secs < 0 then fail ("bad position_seconds: " .. tostring (args.position_seconds)) end
        pos = Temporal.timepos_t (math.floor (secs * sr))
    end

    assert_no_open_command ()
    -- LIVE FIX (2026-10-17, 8.12 and 9.8): Locations were told apart by
    -- object_key, i.e. Location:id (), which reads back as garbage on both
    -- versions (0, or a value shared with another marker). The fourth or
    -- fifth marker of a song (Intro, Verse, Chorus, Drop, Outro) was added
    -- but not recognised as new: it stayed "mark1", the tool said a marker
    -- already sat there, and nothing could undo it. A marker is now told
    -- apart by what it is: name, position and flags, counted.
    local function sig (l)
        local nm = try (function () return l:name () end) or ""
        local s  = try (function () return l:start ():samples () end) or -1
        local fl = try (function () return tostring (l:flags ()) end) or ""
        return nm .. "\0" .. tostring (s) .. "\0" .. fl
    end
    local before = {}
    for l in Session:locations ():list ():iter () do
        local k = sig (l); before[k] = (before[k] or 0) + 1
    end

    local ok, err = pcall (function ()
        Editor:mouse_add_new_marker (pos, ARDOUR.LocationFlags.IsMark, 0)
    end)
    if not ok then
        fail ("add marker failed: " .. tostring (err))
    end

    local loc = nil
    local seen = {}
    for l in Session:locations ():list ():iter () do
        local k = sig (l)
        seen[k] = (seen[k] or 0) + 1
        if loc == nil and seen[k] > (before[k] or 0) and l:is_mark () then loc = l end
    end
    if not loc then
        -- add_location_mark_with_flag returns silently when a marker already
        -- sits at that position (editor_ops.cc:1978 in 9.8). Say so — and
        -- journal nothing, because nothing happened.
        fail ("no marker was added: Ardour already has a marker at "
              .. string.format ("%.3f", secs) .. " s")
    end

    local renamed = false
    if args.name and args.name ~= "" then
        renamed = pcall (function () loc:set_name (args.name) end)
    end

    -- Journal: the inverse removes exactly this Location (Locations:remove is
    -- bound, luabindings.cc:1307 in 9.8). Bridge-side because the matching
    -- MementoCommand cannot be built from Lua (Locations:get_state is unbound).
    -- found again by name and flags plus its sample OR its beat: set_tempo
    -- moves Stem's markers to keep their beat (2026-10-23), and a tempo
    -- change made in Ardour keeps their sample
    local key = sig (loc)
    local function idkey (l)
        local nm = try (function () return l:name () end) or ""
        local fl = try (function () return tostring (l:flags ()) end) or ""
        return nm .. "\0" .. fl
    end
    local kname = idkey (loc)
    local ktick = try (function () return sample_to_tick (loc:start ():samples ()) end)
    local function find_it ()
        for l in Session:locations ():list ():iter () do
            if sig (l) == key then return l end
        end
        for l in Session:locations ():list ():iter () do
            if idkey (l) == kname and ktick then
                local t = try (function () return sample_to_tick (l:start ():samples ()) end)
                if t and math.abs (t - ktick) <= 1 then return l end
            end
        end
        return nil
    end
    local action_id = journal_push ("add marker " .. (args.name or ""), {
        check = function ()
            if find_it () then return true end
            return false, "the marker Stem added has been moved, renamed or removed since"
        end,
        inverse = function ()
            local l = find_it ()
            if l then Session:locations ():remove (l) end
        end,
    })
    local s = try (function () return loc:start ():samples () end)
    return { ok = true, named = renamed, name = args.name or "",
             position = finite (s) and s / sr or secs,
             beat = finite (s) and round4 (sample_to_tick (s) / TPB) or nil,
             action_id = action_id, undoable = true }
end

function handlers.transport_play (args)
    -- Start with an explicit LocateRoll request. Unlike OSC this is
    -- acknowledged, and unlike goto_start it cannot stop after locating when the
    -- transport state machine is already transitioning.
    if args and args.from_start == false then
        Session:request_roll (ARDOUR.TransportRequestSource.TRS_UI)
    else
        Session:request_locate (
            0, false,
            ARDOUR.LocateTransportDisposition.MustRoll,
            ARDOUR.TransportRequestSource.TRS_UI)
    end
    return { ok = true, requested = "roll", from_start = not (args and args.from_start == false) }
end

function handlers.rewind (args)
    Session:goto_start (false)
    return { ok = true }
end

function handlers.transport_stop (args)
    Session:request_stop (false, false, ARDOUR.TransportRequestSource.TRS_UI)
    return { ok = true }
end

function handlers.locate (args)
    Session:request_locate (math.floor (args.seconds * sample_rate ()),
        false, ARDOUR.LocateTransportDisposition.MustStop,
        ARDOUR.TransportRequestSource.TRS_UI)
    return { ok = true }
end

function handlers.undo (args)
    -- Undo exactly the most recent Stem action and nothing else, by applying
    -- the inverse its journal entry recorded. NEVER Editor:undo(1): Lua cannot
    -- see what is on top of Ardour's stack (see UNDO above), and blindly
    -- popping it undid the user's own edits.
    --
    -- Every outcome is returned as a VALUE, never raised. ArdourBridge pops its
    -- own action id before calling this (and calls it n times for
    -- undo(action_id)); a raised error would break its loop half-way and
    -- misalign the two sequences. A refused entry is dropped for the same
    -- reason, and the reply says so.
    local n = #J.entries
    local function known (id)
        for _, x in ipairs (J.entries) do if x.id == id then return true end end
        return false
    end
    if args.action_id ~= nil and not known (args.action_id) then
        -- not in this journal at all: made before Ardour was quit and
        -- reopened (the journal does not survive a restart), or already
        -- undone. `unknown` tells Stem to drop its dead ids.
        return { ok = false, undone = false, unknown = true, epoch = J.epoch,
                 error = "action " .. tostring (args.action_id) .. " is not in this "
                      .. "Ardour run's undo history: it was made before Ardour was "
                      .. "restarted or the session reopened, so Stem can no longer "
                      .. "undo it (Ardour's own undo history was not touched)" }
    end
    if n == 0 then
        return { ok = false, undone = false, epoch = J.epoch,
                 error = "nothing Stem did is left to undo in this Ardour session "
                      .. "(Ardour's own undo history was not touched)" }
    end
    local e = J.entries[n]
    if args.action_id ~= nil and args.action_id ~= e.id then
        return { ok = false, undone = false, top = e.id,
                 error = "action " .. tostring (args.action_id) .. " is not the most "
                      .. "recent Stem action (" .. e.id .. ", " .. e.label .. ")" }
    end
    J.entries[n] = nil

    if e.session ~= Session:name () then
        return { ok = false, undone = false, action_id = e.id, label = e.label, dropped = true,
                 error = "that action was made in another session (" .. tostring (e.session) .. ")" }
    end
    local ok, allowed, why = pcall (e.check)
    if not ok then allowed, why = false, tostring (allowed) end
    if not allowed then
        return { ok = false, undone = false, action_id = e.id, label = e.label, dropped = true,
                 error = "cannot undo '" .. e.label .. "': " .. tostring (why) }
    end
    local ok2, err = pcall (e.inverse)
    if not ok2 then
        -- never leave a command open behind a failed inverse
        pcall (function () Session:abort_reversible_command () end)
        return { ok = false, undone = false, action_id = e.id, label = e.label, dropped = true,
                 error = "undo of '" .. e.label .. "' failed: " .. tostring (err) }
    end
    return { ok = true, undone = true, action_id = e.id, label = e.label,
             noop = e.noop or false, remaining = #J.entries }
end

-- Read-only: what Stem can still undo, newest last.
function handlers.get_undo_journal (args)
    local out = {}
    for _, e in ipairs (J.entries) do
        out[#out + 1] = { action_id = e.id, label = e.label, noop = e.noop or false }
    end
    return { entries = out, count = #out, epoch = J.epoch }
end

function handlers.save_session (args)
    -- Session::save_state(snapshot, pending, switch_to_snapshot, template_only,
    -- for_archive, only_used_assets) — session.h:607 / :621. Bound in
    -- LuaBindings::session (8.12) / LuaBindings::non_rt (9.8); both are
    -- registered for the editor Lua state (luainstance.cc:786 / :788).
    --
    -- Undo-neutral: no reversible command, no journal entry. Saving writes
    -- the .history file beside the snapshot but leaves Ardour's undo stack
    -- and Stem's journal exactly as they were (live 2026-10-28, 8.12 + 9.8).
    -- A snapshot is saved WITHOUT switching to it (Ardour's "Snapshot (& keep
    -- working on current version)"): later saves still go to the current one.
    -- Session:dirty () is not bound in Lua on 8.12 or 9.8 (live 2026-10-28),
    -- so a snapshot-only save cannot tell whether the current one is unsaved.
    args = args or {}
    local snap = args.snapshot
    if snap == "" then snap = nil end
    local current = try (function () return Session:snap_name () end) or ""
    local dir = try (function () return Session:path () end) or ""
    if dir ~= "" and dir:sub (-1) ~= "/" then dir = dir .. "/" end
    if snap ~= nil then
        -- Session::session_name_is_legal (session_state.cc): / \\ : ; are illegal
        local bad = snap:match ("[/\\:;]")
        if bad then
            return { ok = false, saved = false,
                     error = "a snapshot name cannot contain '" .. bad .. "'" }
        end
        if snap == current then snap = nil end
    end
    local name = snap or current
    local file = dir .. name .. ".ardour"
    local existed = false
    if snap ~= nil then
        local f = io.open (file, "r")
        if f then f:close (); existed = true end
        if existed and not args.overwrite then
            return { ok = false, saved = false, exists = true, file = file,
                     error = "a snapshot named '" .. snap .. "' already exists; "
                          .. "pass overwrite=true to replace it" }
        end
    end
    local rv = Session:save_state (snap or "", false, false, false, false, false)
    if type (rv) == "number" and rv ~= 0 then
        return { ok = false, saved = false, file = file,
                 error = "Ardour could not save the session (save_state returned "
                      .. tostring (rv) .. ")" }
    end
    local f = io.open (file, "r")
    local size = nil
    if f then size = f:seek ("end"); f:close () end
    if not size or size == 0 then
        return { ok = false, saved = false, file = file,
                 error = "Ardour reported a save but " .. file .. " is missing or empty" }
    end
    return { ok = true, saved = true, session = try (function () return Session:name () end),
             snapshot = name, current_snapshot = current, is_snapshot = snap ~= nil,
             replaced = existed, file = file, bytes = size,
             undo_entries = #J.entries }
end

-- ======================================================================
-- render_audio: Stem's ears (2026-11-04)
-- ======================================================================
--
-- Render a stretch of the live session to a WAV file through Ardour's own
-- export (Session:simple_export, the same engine as Session > Export), so the
-- file is exactly what the master bus plays: plugins, buses, sends,
-- automation and the master chain included. With `solo` it renders only
-- those tracks: every OTHER track is muted for the render through its mute
-- control and put back afterwards, so buses and sends behave as in the mix
-- (a soloed pad still goes through its reverb send and the music bus).
--
-- Undo-neutral: no journal entry, no reversible command; the mutes are put
-- back to exactly what they were (also when the export fails).
--
-- The export needs a "real level" preset (no normalising) in Ardour's user
-- config folder. The handler writes it there when it is missing; Ardour reads
-- presets when it builds the export manager, so on a session opened before
-- the file existed the first render may be refused once (set_preset false)
-- and the reply says so.
function handlers.render_audio (args)
    args = args or {}
    local RA = {}
    RA.PRESET = "c0ffee00-5157-4e00-8a1d-000000000032"
    RA.PRESET_XML = [[<?xml version="1.0" encoding="UTF-8"?>
    <ExportPreset id="c0ffee00-5157-4e00-8a1d-000000000032" name="Stem real level">
      <ExportFormat id="20b4ab09-6452-4cb3-bd66-b921cdbd2942"/>
      <ExportFilename>
        <Folder relative="1" path="export"/>
        <Field name="label" enabled="0"/>
        <Field name="session" enabled="0"/>
        <Field name="snapshot" enabled="0"/>
        <Field name="timespan" enabled="1"/>
        <Field name="revision" enabled="0"/>
        <Field name="time" enabled="0" value="T_None"/>
        <Field name="date" enabled="0" value="D_None"/>
      </ExportFilename>
    </ExportPreset>
    ]]

    RA.ensure_preset = function ()
        local dir = try (function () return ARDOUR.user_config_directory (-1) end)
        if not dir or dir == "" then return nil end
        local p = dir .. "/export/stem_real_level.preset"
        local f = io.open (p, "r")
        if f then f:close (); return p end
        os.execute ("mkdir -p '" .. dir .. "/export'")
        write_file (p, RA.PRESET_XML)
        return p
    end


    local sr = sample_rate ()
    local s, e
    if args.start_beat ~= nil then
        s = tick_to_sample (beats_to_ticks (args.start_beat))
        e = tick_to_sample (beats_to_ticks (args.end_beat))
    else
        s = math.floor ((args.start_seconds or 0) * sr)
        e = math.floor ((args.end_seconds or 0) * sr)
    end
    if not e or not s or e <= s then fail ("render_audio: the end must come after the start") end
    local folder = args.folder or ""
    if folder == "" then fail ("render_audio: no folder") end
    local name = args.name or "stem_render"
    if name:match ("[/\\:;]") then fail ("render_audio: bad name " .. name) end
    os.execute ("mkdir -p '" .. folder .. "'")
    os.remove (folder .. "/" .. name .. ".wav")
    local preset_file = RA.ensure_preset ()

    -- solo by muting everything else (tracks only; buses stay open)
    local saved = {}
    local missing = {}
    if args.solo and #args.solo > 0 then
        local keep = {}
        for _, n in ipairs (args.solo) do
            local r = find_route (n)
            if not r or r:isnil () then missing[#missing + 1] = n else keep[n] = true end
        end
        if #missing > 0 then fail ("render_audio: no such track: " .. table.concat (missing, ", ")) end
        for r in Session:get_routes ():iter () do
            local t = r:to_track ()
            if t and not t:isnil () then
                local m = r:mute_control ()
                saved[#saved + 1] = { r, m:get_value () }
                m:set_value (keep[r:name ()] and 0 or 1, PBD.GroupControlDisposition.NoGroup)
            end
        end
    end
    local ok_out, ok_run, preset_ok
    local okp, perr = pcall (function ()
        local ex = Session:simple_export ()
        preset_ok = ex:set_preset (RA.PRESET)
        ex:set_folder (folder)
        ex:set_name (name)
        ex:set_range (s, e)
        ok_out = ex:check_outputs ()
        ok_run = ex:run_export ()
    end)
    for _, sv in ipairs (saved) do
        sv[1]:mute_control ():set_value (sv[2], PBD.GroupControlDisposition.NoGroup)
    end
    if not okp then fail ("render_audio: export failed: " .. tostring (perr)) end
    local file = folder .. "/" .. name .. ".wav"
    local f = io.open (file, "r")
    local size = nil
    if f then size = f:seek ("end"); f:close () end
    if preset_ok == false then
        return { ok = false, error = "Ardour has not loaded Stem's real-level export preset yet ("
                 .. tostring (preset_file) .. "); reopen the session once and render again" }
    end
    if not size or size == 0 then
        return { ok = false, error = "Ardour's export wrote no file at " .. file,
                 check_outputs = ok_out, run_export = ok_run }
    end
    return { ok = true, file = file, bytes = size, start_sample = s, end_sample = e,
             sample_rate = sr, solo = args.solo, muted_for_render = #saved,
             check_outputs = ok_out, run_export = ok_run }
end

-- ======================================================================
-- dispatch: one poll per LuaTimerDS tick (~100 ms, GUI thread)
-- ======================================================================
local function dispatch ()
    local raw = read_file (req_path)
    if not raw or raw == "" then return end
    os.remove (req_path)
    local req = json.decode (raw)
    if not req then
        write_file (dir .. "/bridge_error.log", "decode failed for: " .. raw)
        return
    end
    local h = handlers[req.method]
    local resp
    if h then
        local ok, result = pcall (h, req.args or {})
        resp = ok and { id = req.id, result = result }
                  or  { id = req.id, error = tostring (result) }
    else
        resp = { id = req.id, error = "unknown method: " .. tostring (req.method) }
    end
    local ok2, encoded = pcall (json.encode, resp)
    if not ok2 then
        encoded = '{"id":' .. json_quote (tostring (req.id))
               .. ',"error":' .. json_quote ("encode failed: " .. tostring (encoded)) .. '}'
    end
    write_file (resp_path, encoded)
end

return function ()
    dispatch ()
end
