#!/usr/bin/env python3
"""YouTube MCP server (stdio, JSON-RPC 2.0, newline-delimited) — stdlib only.
Tools: youtube_channel, youtube_list_videos, youtube_list_scheduled,
youtube_get_video, youtube_update_video, youtube_reschedule,
youtube_set_thumbnail, youtube_analytics.
Auth: OAuth2 installed-app (Desktop) flow, loopback redirect.
Env: YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET. Optional YOUTUBE_TOKEN_FILE.
Token cached in ~/.youtube-mcp-token.json (mode 0600), auto-refreshed.
First tool call opens a browser for consent; URL also printed to stderr.
stdout is reserved for MCP messages; all logging goes to stderr."""
import json, os, secrets, sys, time, urllib.error, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

CLIENT_ID = os.environ.get("YOUTUBE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("YOUTUBE_CLIENT_SECRET", "")
TOKEN_FILE = os.environ.get("YOUTUBE_TOKEN_FILE", os.path.expanduser("~/.youtube-mcp-token.json"))
SCOPES = "https://www.googleapis.com/auth/youtube https://www.googleapis.com/auth/yt-analytics.readonly"
API = "https://www.googleapis.com/youtube/v3"
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024

def log(*a): print(*a, file=sys.stderr, flush=True)

def _post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OAuth token request failed ({e.code}): {e.read().decode(errors='replace')[:500]}")

def _save_token(tok):
    tok = dict(tok); tok["expires_at"] = time.time() + tok.get("expires_in", 3600)
    tmp = TOKEN_FILE + ".tmp"
    with open(tmp, "w") as f: json.dump(tok, f)
    try: os.chmod(tmp, 0o600)
    except OSError: pass
    os.replace(tmp, TOKEN_FILE)
    return tok

def _load_token():
    try:
        with open(TOKEN_FILE) as f: return json.load(f)
    except (OSError, ValueError):
        return {}

def _authorize():
    state = secrets.token_urlsafe(16); holder = {}
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [None])[0] == state:
                holder["code"] = q.get("code", [None])[0]
                holder["error"] = q.get("error", [None])[0]
            self.send_response(200); self.end_headers()
            self.wfile.write(b"YouTube MCP authorized. You can close this tab.")
        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 8765), H); srv.timeout = 300
    redirect = "http://127.0.0.1:8765/"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID, "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state})
    log("Authorize YouTube MCP in your browser. If it does not open, visit:\n" + url)
    try: webbrowser.open(url)
    except Exception: pass
    srv.handle_request(); srv.server_close()
    if holder.get("error"):
        raise RuntimeError(f"Authorization denied: {holder['error']}")
    if not holder.get("code"):
        raise RuntimeError("Authorization failed / no code received (timed out or state mismatch).")
    r = _post_form("https://oauth2.googleapis.com/token", {
        "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "code": holder["code"],
        "redirect_uri": redirect, "grant_type": "authorization_code"})
    return _save_token(r)["access_token"]

def _token(force_refresh=False):
    if not CLIENT_ID or not CLIENT_SECRET:
        raise RuntimeError("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET env vars (see README).")
    tok = _load_token()
    if not force_refresh and tok.get("access_token") and tok.get("expires_at", 0) > time.time() + 60:
        return tok["access_token"]
    if tok.get("refresh_token"):
        r = _post_form("https://oauth2.googleapis.com/token", {
            "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
            "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
        tok.update(r)
        return _save_token(tok)["access_token"]
    return _authorize()

def _request(method, url, body=None, content_type="application/json", raw_body=None):
    """One API call; on 401 force-refresh the token and retry once."""
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
    for attempt in (0, 1):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + _token(force_refresh=(attempt == 1)),
            "Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read(); return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:800]
            if e.code == 401 and attempt == 0:
                continue
            raise RuntimeError(f"YouTube API {e.code}: {detail}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"YouTube API unreachable: {e.reason}")

def api(method, path, params=None, body=None, base=API):
    url = base + path
    if params: url += "?" + urllib.parse.urlencode(params)
    return _request(method, url, body=body)

def _clamp_max(value, default, cap=500):
    try: n = int(value)
    except (TypeError, ValueError): n = default
    return max(1, min(cap, n))

def list_mine(max_results=50):
    """All own videos incl. private/scheduled, via the uploads playlist
    (search.list forMine is quota-expensive and can miss scheduled items)."""
    max_results = _clamp_max(max_results, 50)
    ch = api("GET", "/channels", {"part": "contentDetails", "mine": "true"})
    items = ch.get("items") or []
    if not items: raise RuntimeError("No channel found for this account.")
    uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, page = [], None
    while len(ids) < max_results:
        p = {"part": "contentDetails", "playlistId": uploads,
             "maxResults": min(50, max_results - len(ids))}
        if page: p["pageToken"] = page
        r = api("GET", "/playlistItems", p)
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        page = r.get("nextPageToken")
        if not page: break
    out = []
    for i in range(0, len(ids), 50):
        r = api("GET", "/videos", {"part": "snippet,status,contentDetails,statistics",
                                   "id": ",".join(ids[i:i+50])})
        by_id = {v["id"]: v for v in r.get("items", [])}
        out += [by_id[v] for v in ids[i:i+50] if v in by_id]  # keep playlist order
    return out

def _require(a, *keys):
    missing = [k for k in keys if not a.get(k)]
    if missing: raise RuntimeError(f"Missing required argument(s): {', '.join(missing)}")

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": True}
WRITE = {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True, "openWorldHint": True}
TOOLS = [
 {"name": "youtube_channel", "description": "Get own channel info and statistics.", "annotations": READ_ONLY,
  "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
 {"name": "youtube_list_videos", "description": "List own videos incl. private/scheduled (uploads-playlist order, newest first) with privacy, publishAt, duration, views.", "annotations": READ_ONLY,
  "inputSchema": {"type": "object", "properties": {"max_results": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500}}, "additionalProperties": False}},
 {"name": "youtube_list_scheduled", "description": "List only scheduled (private with future publishAt) videos, sorted by publish time. Scans up to max_results uploads.", "annotations": READ_ONLY,
  "inputSchema": {"type": "object", "properties": {"max_results": {"type": "integer", "default": 200, "minimum": 1, "maximum": 500}}, "additionalProperties": False}},
 {"name": "youtube_get_video", "description": "Get one video's snippet/status/contentDetails/statistics by ID.", "annotations": READ_ONLY,
  "inputSchema": {"type": "object", "properties": {"video_id": {"type": "string"}}, "required": ["video_id"], "additionalProperties": False}},
 {"name": "youtube_update_video", "description": "Update title/description/tags/category. Unspecified fields (incl. language) are preserved.", "annotations": WRITE,
  "inputSchema": {"type": "object", "properties": {
      "video_id": {"type": "string"}, "title": {"type": "string"},
      "description": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}},
      "category_id": {"type": "string"}}, "required": ["video_id"], "additionalProperties": False}},
 {"name": "youtube_reschedule", "description": "Reschedule a video to a new publish time (ISO8601 UTC, e.g. 2026-12-27T13:00:00Z). Sets privacy private until then; other status fields preserved.", "annotations": WRITE,
  "inputSchema": {"type": "object", "properties": {
      "video_id": {"type": "string"}, "publish_at_utc": {"type": "string"}},
      "required": ["video_id", "publish_at_utc"], "additionalProperties": False}},
 {"name": "youtube_set_thumbnail", "description": "Upload a thumbnail image file (jpg/png, max 2MB, local path) for a video.", "annotations": WRITE,
  "inputSchema": {"type": "object", "properties": {
      "video_id": {"type": "string"}, "image_path": {"type": "string"}},
      "required": ["video_id", "image_path"], "additionalProperties": False}},
 {"name": "youtube_analytics", "description": "Channel analytics report. metrics e.g. views,estimatedMinutesWatched,subscribersGained; dimensions e.g. day,video,insightTrafficSourceType; optional filters/sort/max_results.", "annotations": READ_ONLY,
  "inputSchema": {"type": "object", "properties": {
      "start_date": {"type": "string", "description": "YYYY-MM-DD"}, "end_date": {"type": "string", "description": "YYYY-MM-DD"},
      "metrics": {"type": "string", "default": "views,estimatedMinutesWatched,subscribersGained,subscribersLost"},
      "dimensions": {"type": "string"}, "filters": {"type": "string"},
      "sort": {"type": "string"}, "max_results": {"type": "integer"}},
      "required": ["start_date", "end_date"], "additionalProperties": False}},
]
TOOL_NAMES = {t["name"] for t in TOOLS}

def call(name, a):
    a = a or {}
    if name not in TOOL_NAMES:
        raise RuntimeError(f"Unknown tool {name}")
    if name == "youtube_channel":
        return api("GET", "/channels", {"part": "snippet,statistics,brandingSettings", "mine": "true"})
    if name == "youtube_list_videos":
        vids = list_mine(a.get("max_results", 50))
        return {"count": len(vids), "videos": vids}
    if name == "youtube_list_scheduled":
        vids = [v for v in list_mine(a.get("max_results", 200))
                if v.get("status", {}).get("privacyStatus") == "private" and v["status"].get("publishAt")]
        vids.sort(key=lambda v: v["status"]["publishAt"])
        return {"count": len(vids), "scheduled": [
            {"id": v["id"], "title": v["snippet"]["title"], "publishAt": v["status"]["publishAt"],
             "duration": v.get("contentDetails", {}).get("duration")} for v in vids]}
    if name == "youtube_get_video":
        _require(a, "video_id")
        return api("GET", "/videos", {"part": "snippet,status,contentDetails,statistics", "id": a["video_id"]})
    if name == "youtube_update_video":
        _require(a, "video_id")
        items = api("GET", "/videos", {"part": "snippet", "id": a["video_id"]}).get("items") or []
        if not items: raise RuntimeError(f"Video not found: {a['video_id']}")
        cur = items[0]["snippet"]
        sn = {"title": a.get("title", cur["title"]),
              "description": a.get("description", cur.get("description", "")),
              "tags": a.get("tags", cur.get("tags", [])),
              "categoryId": a.get("category_id", cur["categoryId"])}
        for k in ("defaultLanguage", "defaultAudioLanguage"):
            if cur.get(k): sn[k] = cur[k]
        return api("PUT", "/videos", {"part": "snippet"}, {"id": a["video_id"], "snippet": sn})
    if name == "youtube_reschedule":
        _require(a, "video_id", "publish_at_utc")
        items = api("GET", "/videos", {"part": "status", "id": a["video_id"]}).get("items") or []
        if not items: raise RuntimeError(f"Video not found: {a['video_id']}")
        status = dict(items[0].get("status", {}))
        status.pop("uploadStatus", None); status.pop("failureReason", None)
        status.pop("rejectionReason", None)
        status["privacyStatus"] = "private"
        status["publishAt"] = a["publish_at_utc"]
        status.setdefault("selfDeclaredMadeForKids", False)
        return api("PUT", "/videos", {"part": "status"}, {"id": a["video_id"], "status": status})
    if name == "youtube_set_thumbnail":
        _require(a, "video_id", "image_path")
        path = os.path.expanduser(a["image_path"])
        if not os.path.isfile(path): raise RuntimeError(f"Image not found: {path}")
        lower = path.lower()
        if lower.endswith(".png"): mime = "image/png"
        elif lower.endswith((".jpg", ".jpeg")): mime = "image/jpeg"
        else: raise RuntimeError("Thumbnail must be .jpg, .jpeg or .png")
        with open(path, "rb") as f: data = f.read()
        if len(data) > MAX_THUMBNAIL_BYTES:
            raise RuntimeError(f"Thumbnail is {len(data)} bytes; YouTube limit is 2MB")
        url = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set?" + \
              urllib.parse.urlencode({"videoId": a["video_id"]})
        return _request("POST", url, raw_body=data, content_type=mime)
    if name == "youtube_analytics":
        _require(a, "start_date", "end_date")
        p = {"ids": "channel==MINE", "startDate": a["start_date"], "endDate": a["end_date"],
             "metrics": a.get("metrics") or "views,estimatedMinutesWatched,subscribersGained,subscribersLost"}
        for k_src, k_dst in [("dimensions", "dimensions"), ("filters", "filters"),
                             ("sort", "sort"), ("max_results", "maxResults")]:
            if a.get(k_src): p[k_dst] = a[k_src]
        return api("GET", "/reports", p, base=ANALYTICS)
    raise RuntimeError(f"Unknown tool {name}")  # unreachable

def handle(msg):
    """Return a JSON-RPC response dict, or None for notifications."""
    mid = msg.get("id"); method = msg.get("method", "")
    if method.startswith("notifications/") or mid is None:
        return None
    if method == "initialize":
        wanted = (msg.get("params") or {}).get("protocolVersion")
        version = wanted if wanted in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[-1]
        result = {"protocolVersion": version, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "youtube-mcp", "version": "1.1.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "ping":
        result = {}
    elif method == "tools/call":
        p = msg.get("params") or {}
        try:
            out = call(p.get("name", ""), p.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(out, indent=1)[:60000]}],
                      "isError": False}
        except Exception as e:
            result = {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid,
                "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line: continue
        try:
            msg = json.loads(line)
        except ValueError:
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32700, "message": "Parse error"}}), flush=True)
            continue
        if not isinstance(msg, dict):
            print(json.dumps({"jsonrpc": "2.0", "id": None,
                              "error": {"code": -32600, "message": "Invalid Request"}}), flush=True)
            continue
        try:
            resp = handle(msg)
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": msg.get("id"),
                    "error": {"code": -32603, "message": str(e)}}
        if resp is not None:
            print(json.dumps(resp), flush=True)

if __name__ == "__main__":
    main()
