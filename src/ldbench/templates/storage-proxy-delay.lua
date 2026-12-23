-- Delays the first byte of every response as a storage delay profile says (storageproxy.py).
-- Arguments: seed, then the distribution as percentile=milliseconds pairs in ascending order.
--
-- The draw depends only on the seed, the request (method, path, range) and how often this request was seen before, not
-- on the order in which parallel requests arrive: two runs that send the same requests get the same delays.
local args = table.pack(...)
local seed = math.tointeger(tonumber(args[1]))
local points = {}
for i = 2, args.n do
  local p, ms = args[i]:match("^([%d.]+)=([%d.]+)$")
  points[#points + 1] = {tonumber(p) / 100, tonumber(ms)}
end
local seen = {}

local function quantile(u)
  for i = 2, #points do
    local a, b = points[i - 1], points[i]
    if u <= b[1] then
      return a[2] + (b[2] - a[2]) * (u - a[1]) / (b[1] - a[1])
    end
  end
  return points[#points][2]
end

core.register_action("first_byte_delay", {"http-res"}, function(txn)
  local request = txn:get_var("txn.request")
  local id = txn.c:xxh64(request, 0)
  local n = (seen[id] or 0) + 1
  seen[id] = n
  local hash = txn.c:xxh64(request .. "#" .. n, seed)
  local target = quantile((hash >> 11) * 2.0 ^ -53)
  local ms = target
  -- reads: the time the local storage took counts towards the delay. Writes answer after their body was received,
  -- so for them that time is the upload, not the storage's latency.
  if txn:get_var("txn.body") ~= "1" then
    local now = core.now()
    ms = target - (now.sec * 1000 + now.usec / 1000 - txn.f:request_date("us") / 1000)
  end
  if ms >= 0.5 then
    core.msleep(math.floor(ms + 0.5))
  end
end)
