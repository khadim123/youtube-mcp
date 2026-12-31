# YouTube MCP Server

[![tests](https://github.com/khadim123/youtube-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/khadim123/youtube-mcp/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![MCP](https://img.shields.io/badge/MCP-stdio%20%2F%20JSON--RPC%202.0-6E56CF)
[![M8ven Score](https://m8ven.ai/badge/mcp/khadim123/youtube-mcp)](https://m8ven.ai/mcp/khadim123/youtube-mcp?s=readme)

A local [Model Context Protocol](https://modelcontextprotocol.io) server that gives any MCP client
(Codex, Claude Desktop, etc.) direct control over a YouTube channel through the official
**YouTube Data API v3** and **YouTube Analytics API**.

Python 3 standard library only — no pip installs, no third-party SDKs.

## Tools

| Tool | What it does |
| :--- | :--- |
| `youtube_channel` | Own channel info and statistics |
| `youtube_list_videos` | Own videos incl. private/scheduled (uploads playlist, newest first) |
| `youtube_list_scheduled` | Private videos with a future `publishAt`, sorted by publish time |
| `youtube_get_video` | One video's snippet/status/contentDetails/statistics by ID |
| `youtube_update_video` | Update title/description/tags/category; unspecified fields preserved |
| `youtube_reschedule` | Set a new `publishAt` (UTC ISO8601); stays private until then, other status fields preserved |
| `youtube_set_thumbnail` | Upload a jpg/png thumbnail from a local path (max 2 MB) |
| `youtube_analytics` | Analytics report (metrics / dimensions / filters / sort) |

## How it works

- **Transport:** MCP over stdio — newline-delimited JSON-RPC 2.0 on stdin/stdout, logs go to stderr.
- **Protocol:** handles `initialize` (with version negotiation), `ping`, `tools/list`, `tools/call`.
- **Auth:** OAuth2 installed-app (Desktop) flow with a loopback redirect on `127.0.0.1:8765`.
  The token is cached at `~/.youtube-mcp-token.json` (mode `0600`) and auto-refreshed.
- **Resilience:** a `401` from Google triggers a force-refresh and a single retry; malformed
  input returns proper JSON-RPC errors without killing the server; tool errors surface as
  `isError: true` results.
- **Quota-aware:** lists videos through the uploads playlist instead of `search.list forMine`,
  which is quota-expensive and can miss scheduled uploads.

## 1. Create Google OAuth credentials (free, ~5 min)
1. https://console.cloud.google.com/ → create a project.
2. APIs & Services → Library → enable **YouTube Data API v3** and **YouTube Analytics API**.
3. OAuth consent screen → External → add your Google account as a **Test user**.
4. Credentials → Create OAuth client ID → **Desktop app**. (Desktop type allows the loopback redirect this server uses.)
5. Note the Client ID and Client Secret.

## 2. Configure your MCP client

**Codex** — add to `~/.codex/config.toml` (adjust the path to where you unzipped this):

```toml
[mcp_servers.youtube]
command = "python3"
args = ["/path/to/youtube-mcp/server.py"]
env = { YOUTUBE_CLIENT_ID = "YOUR_CLIENT_ID", YOUTUBE_CLIENT_SECRET = "YOUR_CLIENT_SECRET" }
```

Windows: use `python` and a Windows path, e.g. `args = ["C:\\youtube-mcp\\server.py"]`.

**Any other MCP client** — run `python server.py` as a stdio server with the same two environment
variables set.

## 3. First run
The first tool call opens your browser for Google consent (sign in with the channel account).
Token is cached in `~/.youtube-mcp-token.json` and auto-refreshed. Delete that file to re-authorize.

## Tests

```bash
python3 test_server.py
```

23 offline mocked tests — no credentials, no network. They cover protocol handling, malformed
input, every tool's request shape, field preservation on update/reschedule, thumbnail validation,
and the 401 → refresh → retry path.

## Security notes

- Client ID / Secret are read from environment variables only; nothing is hardcoded.
- The token file is written with `0600` permissions and is excluded from git via `.gitignore`.
- Keep the Client Secret and token file private; never commit them.

## Notes
- Reschedule expects UTC ISO8601, e.g. `2026-12-27T13:00:00Z` (= 6:00 PM PKT).
- Free API quota: 10,000 units/day; a list+reschedule batch uses a small fraction.

## Troubleshooting
- "Set YOUTUBE_CLIENT_ID..." → env vars missing in your MCP client config.
- Browser doesn't open on first call → the authorize URL is printed to stderr; open it manually.
- "app not verified" → add your account as a Test user on the OAuth consent screen.
- Auth errors after changing scopes → delete `~/.youtube-mcp-token.json` and re-authorize.
