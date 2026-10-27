-- tests/lua/serve.lua
--
-- One mock Ardour that stays up for a whole test: stem/bridge/bridge_impl.lua
-- loaded once over tests/lua/mock_ardour.lua, ticked on demand. The Python
-- side (luaharness.LuaArdourBridge) is the real ArdourBridge with only its
-- mailbox transport swapped, so a TOOL (add_drive, create_bus, ...) runs
-- end to end: tool -> ArdourBridge -> bridge_impl.lua -> mock Ardour.
--
--   lua5.3 serve.lua <mock_ardour.lua> <bridge_impl.lua>
-- stdin, one command per line:
--   tick    run one bridge tick (it reads ~/.stem/request.json); answers "done"
--   state   answers mock_state_json () on one line
--   calls   answers the Ardour-side calls so far, joined by "|"
--   restart drops Lua globals and reloads the bridge (an Ardour quit + reopen)
local mock_path   = assert(arg[1], "arg1: mock_ardour.lua")
local bridge_path = assert(arg[2], "arg2: bridge_impl.lua")
dofile(mock_path)
local impl = assert(loadfile(bridge_path))()
assert(type(impl) == "function", "bridge_impl.lua must return a function")
for line in io.lines() do
  if line == "tick" then
    local ok, err = pcall(impl)
    io.write(ok and "done\n" or ("crash " .. tostring(err):gsub("\n", " ") .. "\n"))
  elseif line == "state" then
    io.write(mock_state_json(), "\n")
  elseif line == "calls" then
    io.write(table.concat(CALLS, "|"), "\n")
  elseif line == "restart" then
    -- Ardour quit and reopened on the same saved session: the session's
    -- routes and plugins come back, Lua globals (Stem's undo journal) do not
    _G.STEM_UNDO_JOURNAL = nil
    impl = assert(loadfile(bridge_path))()
    io.write("done\n")
  elseif line == "quit" then
    break
  end
  io.flush()
end
