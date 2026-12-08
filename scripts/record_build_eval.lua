-- Recording harness for scripts/record_build.py, NOT part of Stem's bridge.
-- Installed by `record_build.py seed` as ~/.stem/bridge_impl.lua, with the
-- repo's stem/bridge/bridge_impl.lua beside it as repo_bridge_impl.lua. Every
-- request goes to the repo's bridge unchanged; ~/.stem/eval.lua, when present,
-- is evaluated inside Ardour instead and its result written to ~/.stem/eval.out.
-- The recording uses it for camera work only (Editor:access_action:
-- show-editor / show-mixer / fit_all_tracks / zoom-to-session) and to stop
-- plugin GUIs opening on insert. Same wrapper as LIVE_ARDOUR.md "Test-only
-- wrapper".
local home = os.getenv ("HOME")
local dir  = home .. "/.stem"
local impl = assert (loadfile (dir .. "/repo_bridge_impl.lua")) ()
local function rd (p) local f = io.open (p, "r"); if not f then return nil end local c = f:read ("*a"); f:close (); return c end
return function ()
    local raw = rd (dir .. "/eval.lua")
    if raw and raw ~= "" then
        os.remove (dir .. "/eval.lua")
        local fn, err = load (raw, "eval", "t", _ENV)
        local out
        if not fn then out = "LOADERR: " .. tostring (err)
        else
            local ok, res = xpcall (fn, debug and debug.traceback or tostring)
            out = (ok and "OK: " or "ERR: ") .. tostring (res)
        end
        local f = io.open (dir .. "/eval.out", "w"); f:write (out); f:close ()
        return
    end
    impl ()
end
