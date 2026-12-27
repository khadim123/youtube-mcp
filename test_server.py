#!/usr/bin/env python3
"""Mocked tests: no credentials, no network. Run: python3 test_server.py"""
import io, json, os, sys, tempfile, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ["YOUTUBE_CLIENT_ID"] = "cid"; os.environ["YOUTUBE_CLIENT_SECRET"] = "secret"
tmp = tempfile.mkdtemp(); os.environ["YOUTUBE_TOKEN_FILE"] = os.path.join(tmp, "tok.json")
json.dump({"access_token": "AT", "refresh_token": "RT", "expires_at": 9999999999},
          open(os.environ["YOUTUBE_TOKEN_FILE"], "w"))
import server

CALLS = []; RESPONSES = []
class Resp:
    def __init__(self, obj): self.b = json.dumps(obj).encode()
    def read(self): return self.b
    def __enter__(self): return self
    def __exit__(self, *a): pass
def fake_urlopen(req, timeout=None):
    CALLS.append((req.get_method(), req.full_url, req.data,
                  dict(req.header_items())))
    r = RESPONSES.pop(0)
    if isinstance(r, Exception): raise r
    return Resp(r)
server.urllib.request.urlopen = fake_urlopen
def http_err(code, body=b'{"error":"x"}'):
    return urllib.error.HTTPError("u", code, "e", {}, io.BytesIO(body))
passed = failed = 0
def check(name, cond, extra=""):
    global passed, failed
    if cond: passed += 1; print("PASS", name)
    else: failed += 1; print("FAIL", name, extra)

# protocol
r = server.handle({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}})
check("initialize", r["result"]["protocolVersion"]=="2024-11-05" and r["result"]["serverInfo"]["name"]=="youtube-mcp")
r = server.handle({"jsonrpc":"2.0","id":2,"method":"initialize","params":{"protocolVersion":"1999-01-01"}})
check("initialize unknown version negotiates", r["result"]["protocolVersion"] in server.SUPPORTED_PROTOCOLS)
check("notification no reply", server.handle({"jsonrpc":"2.0","method":"notifications/initialized"}) is None)
check("ping", server.handle({"jsonrpc":"2.0","id":3,"method":"ping"})["result"]=={})
r = server.handle({"jsonrpc":"2.0","id":4,"method":"tools/list"})
check("tools/list 8 tools schemas", len(r["result"]["tools"])==8 and all(t["inputSchema"]["type"]=="object" for t in r["result"]["tools"]))
r = server.handle({"jsonrpc":"2.0","id":5,"method":"bogus"})
check("unknown method -32601", r["error"]["code"]==-32601)
r = server.handle({"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"nope","arguments":{}}})
check("unknown tool isError", r["result"]["isError"] is True)
r = server.handle({"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"youtube_get_video","arguments":{}}})
check("missing arg isError not crash", r["result"]["isError"] is True and "video_id" in r["result"]["content"][0]["text"])

# malformed stdin via subprocess
import subprocess
p = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__),"server.py")],
    input='not json\n{"jsonrpc":"2.0","id":9,"method":"ping"}\n', capture_output=True, text=True, timeout=20)
lines = [json.loads(l) for l in p.stdout.strip().splitlines()]
check("malformed JSON -> -32700, server survives", lines[0]["error"]["code"]==-32700 and lines[1]["id"]==9)

# tools with mocked API
def tool(name, args, responses):
    CALLS.clear(); RESPONSES.clear(); RESPONSES.extend(responses)
    return server.call(name, args)

out = tool("youtube_channel", {}, [{"items":[{"id":"UC1"}]}])
check("channel mine=true", "mine=true" in CALLS[0][1] and out["items"][0]["id"]=="UC1")

vid = lambda i, priv="public", pub=None: {"id":i,"snippet":{"title":"T"+i},
  "status":{"privacyStatus":priv, **({"publishAt":pub} if pub else {})},
  "contentDetails":{"duration":"PT1M"}}
out = tool("youtube_list_videos", {"max_results":3}, [
  {"items":[{"contentDetails":{"relatedPlaylists":{"uploads":"UU1"}}}]},
  {"items":[{"contentDetails":{"videoId":v}} for v in ("a","b","c")]},
  {"items":[vid("c"),vid("a"),vid("b")]}])
check("list_videos uploads playlist + order kept", [v["id"] for v in out["videos"]]==["a","b","c"]
      and "playlistId=UU1" in CALLS[1][1])
out = tool("youtube_list_scheduled", {}, [
  {"items":[{"contentDetails":{"relatedPlaylists":{"uploads":"UU1"}}}]},
  {"items":[{"contentDetails":{"videoId":v}} for v in ("a","b","c")]},
  {"items":[vid("a"),vid("b","private","2027-01-02T00:00:00Z"),vid("c","private","2027-01-01T00:00:00Z")]}])
check("list_scheduled filter+sort", [v["id"] for v in out["scheduled"]]==["c","b"])

out = tool("youtube_get_video", {"video_id":"xyz"}, [{"items":[vid("xyz")]}])
check("get_video id param", "id=xyz" in CALLS[0][1])

out = tool("youtube_update_video", {"video_id":"v1","title":"New"}, [
  {"items":[{"snippet":{"title":"Old","description":"D","tags":["t"],"categoryId":"27","defaultLanguage":"en"}}]},
  {"id":"v1"}])
body = json.loads(CALLS[1][2])
check("update preserves fields", CALLS[1][0]=="PUT" and body["snippet"]=={"title":"New","description":"D","tags":["t"],"categoryId":"27","defaultLanguage":"en"})

out = tool("youtube_reschedule", {"video_id":"v1","publish_at_utc":"2027-01-07T16:00:00Z"}, [
  {"items":[{"status":{"privacyStatus":"private","embeddable":True,"license":"youtube","selfDeclaredMadeForKids":False,"uploadStatus":"processed"}}]},
  {"id":"v1"}])
body = json.loads(CALLS[1][2])
check("reschedule preserves status, drops uploadStatus", body["status"]["publishAt"]=="2027-01-07T16:00:00Z"
      and body["status"]["embeddable"] is True and "uploadStatus" not in body["status"])

img = os.path.join(tmp,"t.jpg"); open(img,"wb").write(b"\xff\xd8fake")
out = tool("youtube_set_thumbnail", {"video_id":"v1","image_path":img}, [{"items":[{}]}])
check("thumbnail upload endpoint+mime", "upload/youtube/v3/thumbnails/set?videoId=v1" in CALLS[0][1]
      and CALLS[0][3].get("Content-type")=="image/jpeg")
try:
    tool("youtube_set_thumbnail", {"video_id":"v1","image_path":img+".gif"}, []); ok=False
except RuntimeError: ok=True
check("thumbnail missing/bad ext rejected", ok)
big = os.path.join(tmp,"big.png"); open(big,"wb").write(b"x"*(2*1024*1024+1))
try:
    tool("youtube_set_thumbnail", {"video_id":"v1","image_path":big}, []); ok=False
except RuntimeError as e: ok="2MB" in str(e)
check("thumbnail >2MB rejected", ok)

out = tool("youtube_analytics", {"start_date":"2026-12-01","end_date":"2026-12-27","dimensions":"day"}, [{"rows":[]}])
check("analytics params", "ids=channel%3D%3DMINE" in CALLS[0][1] and "dimensions=day" in CALLS[0][1]
      and "subscribersGained" in CALLS[0][1])

# 401 -> refresh -> retry
CALLS.clear(); RESPONSES.clear()
RESPONSES.extend([http_err(401), {"access_token":"AT2","expires_in":3600}, {"items":[{"id":"UC1"}]}])
out = server.call("youtube_channel", {})
check("401 refresh retry", out["items"][0]["id"]=="UC1" and "oauth2.googleapis.com/token" in CALLS[1][1]
      and CALLS[2][3].get("Authorization")=="Bearer AT2")
check("token file 0600", oct(os.stat(os.environ["YOUTUBE_TOKEN_FILE"]).st_mode)[-3:]=="600")

# 403 quota propagates as tool error
RESPONSES.clear(); RESPONSES.append(http_err(403, b'quotaExceeded'))
r = server.handle({"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"youtube_channel","arguments":{}}})
check("403 isError with detail", r["result"]["isError"] and "403" in r["result"]["content"][0]["text"])

# missing env vars -> clear error, no hang
server.CLIENT_ID = ""
try:
    server._token(); ok=False
except RuntimeError as e: ok="YOUTUBE_CLIENT_ID" in str(e)
check("missing env clear error", ok)

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
