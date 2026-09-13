# MCP Tool Reference

| Tool | Use |
|---|---|
| `list_machines` | List tailnet machines and resolve names, DNS names, IPs, and online state. Default is compact; `detail=true` adds routes and relay metadata. |
| `machine_network` | Collect interfaces, routes, DNS, and the target's local Tailscale view. |
| `list_containers` | List running Docker containers and Compose projects. `include_stopped=true` adds stopped containers; `detail=true` adds low-level fields. |
| `list_listening_ports` | List TCP/UDP listeners and owning process information when available. |
| `list_running_services` | List running systemd system services. |
| `list_services` | Return compact tailnet-visible services, running containers, Compose projects, and counts. `detail=true` adds loopback listeners and every systemd unit. |
| `inspect_machine` | Collect the full network and deployment inventory for one machine. |
| `check_port` | Test one TCP endpoint on a known tailnet machine. |
| `traffic_overview` | Compare the latest WAN totals for monitored machines in one compact call. `include_tailscale=true` adds local peer counters only when requested. |
| `traffic_history` | Query 5-minute, hourly, daily, or monthly traffic from central vnStat. Defaults to 3 compact periods; `detail=true` adds raw bytes and lifetime totals. |
| `live_traffic` | Sample the configured Linux interface and return current receive/transmit bytes per second. |
| `tailscale_traffic` | Return compact cumulative peer counters observed by the MCP host's local tailscaled process. `detail=true` adds raw byte fields. |

Machine identifiers may be a Tailscale hostname, MagicDNS name, Tailscale IP, or `local`/`self` for the MCP host.

Traffic sources have different meanings: vnStat measures a configured WAN/interface total, while Tailscale counters only measure traffic between the MCP host and a peer.
