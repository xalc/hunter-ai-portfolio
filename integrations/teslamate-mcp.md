# TeslaMate MCP

TeslaMate's read-only and expense MCP services remain independently versioned:

- Repository: https://github.com/xalc/teslamate-mcp
- Minimum toolkit-compatible version: `0.5.0`
- Recommended location privacy: `coarse` (the server default)

Configure MCP URLs and bearer tokens in the local Agent runtime. Do not commit
those values here. The `teslamate-query`, `teslamate-cost-recording`, and
`teslamate-toll-recording` skills depend on the corresponding remote services.
