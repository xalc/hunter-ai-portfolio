---
name: teslamate-query
description: Query an existing TeslaMate MCP for vehicle state, drives, routes, charging, efficiency, battery trends, and lifetime statistics. Use for read-only questions about TeslaMate data; do not use it to change charging or toll costs.
---

# TeslaMate Query

Use the configured TeslaMate read-only MCP. Select the narrowest tool that answers the request and avoid fetching precise routes unless the user actually needs route geometry.

## Workflow

1. For a routine current-status, battery, odometer, lock, charging, or location question, call only `get_vehicle_state`.
2. Use `list_vehicles` only when vehicle selection is ambiguous. Use `get_health` only for service diagnostics or stale-data investigation.
3. For trip questions, list a small candidate set first, then fetch one drive or route only when needed.
4. Treat charging totals, efficiency, and projected range as estimates when the response says so.
5. Respect the response's `location_privacy.mode`. Never imply that coarse coordinates or labels are exact, and never ask a tool call to elevate server-side privacy.
6. Use cost-recording or toll-recording workflows for writes; this skill is read-only.

Lead with the answer, use the user's language, and include only the requested facts. Mention timestamps once when freshness matters.

Read [references/tools.md](references/tools.md) when exact tool selection or location behavior is unclear.
