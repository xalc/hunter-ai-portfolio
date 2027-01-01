# Hunter AI Portfolio

[简体中文](README.zh-CN.md)

A public, cross-Agent collection of reusable Skills, a read-only Tailnet MCP,
and a hardened Hermes identity-routing plugin. Runtime credentials and personal
inventory stay outside Git.

## Catalog

| Component | Type | Purpose |
|---|---|---|
| `blog-publisher` | Skill | Write and illustrate Markdown blog drafts for author review |
| `tailnet-inventory` | Skill | Query machines, services and traffic with compact output |
| `teslamate-query` | Skill | Read vehicle, trip, charging and battery data safely |
| `teslamate-cost-recording` | Skill | Match charging receipts and request approved writes |
| `teslamate-toll-recording` | Skill | Match toll receipts to one or more drives |
| `tesla2story-trip-capture` | Skill | Capture travel moments and build a story brief |
| `mcp/tailnet-ai-manager` | MCP | Read-only Tailnet and service inventory |
| `mcp/oci-cost-mcp` | MCP | Read-only OCI cost and Always Free capacity checks |
| `plugins/hermes/profile-identity-routing` | Hermes plugin | Route shared chats to isolated profiles |

TeslaMate MCP is maintained as an [independent repository](integrations/teslamate-mcp.md).

## Install

The repository root is a Codex plugin, so its Skills can be installed from
this Git repository. Other Agents can copy or link individual folders from
`skills/` because each uses the portable `SKILL.md` layout.

See the [Blog Publisher Skill setup guide](integrations/blog-authoring-skill.md) for Codex and WorkBuddy.

MCP servers and Hermes plugins require separate runtime configuration. Start
from committed example files and keep the real versions ignored.

## Verification

```bash
python3 /path/to/skill-creator/scripts/quick_validate.py skills/teslamate-query
python3 /path/to/plugin-creator/scripts/validate_plugin.py .
cd mcp/tailnet-ai-manager && uv run --with pytest pytest -q
```

Licensed under the MIT License.
