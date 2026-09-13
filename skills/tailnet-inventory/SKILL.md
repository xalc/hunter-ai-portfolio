---
name: tailnet-inventory
description: Inspect machines, deployed services, and network traffic in a Tailscale network. Use when Codex needs to list tailnet machines, inspect networking, enumerate Docker containers or Compose projects, list listening ports and systemd services, identify service URLs, check a TCP port, report current interface speed, compare daily or monthly WAN usage, or show Tailscale peer traffic for named machines.
---

# Tailnet Inventory

Use the `tailnet-inventory` MCP tools to build a live, evidence-backed inventory. Treat the MCP as read-only: never substitute arbitrary SSH or shell commands for its fixed inspection tools.

## Workflow

1. Call `list_machines` only when the machine name is ambiguous, unknown, or the user asks for all machines. A known configured name can go directly to the requested narrow tool.
2. For a general inventory request, call `list_services` on the selected machine.
3. Call the narrower tool when the user asks specifically about Docker, ports, systemd, or networking.
4. Use `inspect_machine` only when a full report is requested because it returns more data.
5. Use `check_port` to verify a specific endpoint; do not infer reachability only from a listener.
6. Report live facts separately from annotations in the inventory configuration.
7. Use default compact output. Set `detail=true` only when the user explicitly asks for raw or complete details.

## Traffic Queries

1. Call `traffic_overview` for a quick comparison of monitored machines.
2. Call `traffic_history` for 5-minute, hourly, daily, or monthly WAN/interface totals from central vnStat.
3. Call `live_traffic` for a short current-rate sample on one configured Linux machine.
4. Call `tailscale_traffic` only for traffic between this MCP host and its Tailscale peers.
5. Do not combine `traffic_overview` with `traffic_history` for the same period, or add `tailscale_traffic` unless the user asked for it.
6. State the measurement source, interface, timezone, and update time once. Never describe Tailscale peer counters as a peer's complete WAN traffic.

## Present Results

Respond in Chinese unless the user requests another language. Lead with the answer and include only the category the user asked about. A routine answer should be 1-3 natural sentences or at most 5 short bullets. Do not turn a simple query into a full inventory report.

- For machines, give name, MagicDNS or Tailscale IP, and online state only.
- For services or Docker, give service/container name and endpoint; omit image, internal IDs, and status wording unless relevant.
- For traffic, give the requested period's total first, then receive/transmit only if useful. Do not recite every returned period.
- Mention errors or anomalies only when they affect the answer. Do not speculate about causes from traffic symmetry or volume alone.
- Do not add greetings, section-per-field formatting, methodology, suggestions, or repeated caveats.

Do not print raw environment variables, Docker secrets, container environment, authentication tokens, private keys, or complete process command lines.

## Remote Machines

Remote inspection uses the machine's current MagicDNS name and the configured SSH user. If SSH returns an authentication error, state that the machine is visible in Tailscale but remote inventory is unavailable. Do not change keys, ACLs, SSH configuration, or Tailscale identity.

## Tool Reference

Read [references/tools.md](references/tools.md) when exact tool selection or field meanings are needed.
