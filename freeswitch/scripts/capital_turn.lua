-- Optional module. Load with dofile from the recording loop on the FreeSWITCH host.
local http = require("socket.http")
local ltn12 = require("ltn12")
local json = require("cjson.safe")
local key = assert(os.getenv("CAPITAL_INTERNAL_KEY"))
local base = "http://127.0.0.1:8000"
local function post(path, data)
    local body = assert(json.encode(data))
    local chunks = {}
    local ok, code = http.request{
        url = base .. path, method = "POST", redirect = false,
        headers = {["content-type"]="application/json", ["content-length"]=#body,
                   ["X-Internal-Key"]=key},
        source = ltn12.source.string(body), sink = ltn12.sink.table(chunks)
    }
    if ok and tonumber(code) == 200 then return json.decode(table.concat(chunks)) end
end

return function(session, recording)
    local result = post("/calls/turn", {uuid=session:get_uuid(), file=recording})
    if not result or type(result.audio_path) ~= "string" then return "EMPTY" end
    if session:ready() then session:streamFile(result.audio_path) end
    local action = (result.actions or {})[1]
    if not action or action.type ~= "transfer" then return "played" end
    local id = action.request_id
    if type(id) ~= "string" or not id:match("^[%x%-]+$") then return "failed" end
    local path = "/internal/transfers/" .. id
    local function report(status)
        post(path .. "/status", {status=status})
        return status
    end
    if not session:ready() then return report("disconnected") end
    local claim = post(path .. "/claim", {call_id=session:get_uuid()})
    if not claim then return "failed" end
    local extension = claim.extension
    if type(extension) ~= "string" or not extension:match("^%d%d+$") or #extension > 10 then
        return report("unavailable")
    end
    session:setVariable("call_timeout","25")
    session:setVariable("continue_on_fail","true")
    session:setVariable("hangup_after_bridge","false")
    session:execute("bridge","user/" .. extension)
    local cause = session:getVariable("bridge_hangup_cause") or session:getVariable("originate_disposition")
    if cause == "NORMAL_CLEARING" and tonumber(session:getVariable("bridge_epoch") or "0") > 0 then
        return report("completed")
    end
    if not session:ready() then return report("disconnected") end
    if cause == "USER_BUSY" then return report("busy") end
    if cause == "NO_ANSWER" or cause == "ALLOTTED_TIMEOUT" then return report("timeout") end
    return report("failed")
end
