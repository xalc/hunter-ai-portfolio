# Tailnet AI Manager

Read-only MCP server for inventorying Tailscale machines, services, Docker,
ports, systemd units and centrally collected vnStat traffic.

Copy the files in `config/` without the `.example` suffix and keep the runtime
copies untracked. HTTP transport requires a bearer token. Bind to localhost by
default and expose it only through a trusted private network.

```bash
uv sync --locked
uv run --with pytest pytest -q
uv run tailnet-ai-manager --transport stdio
```

For HTTP/systemd deployment, adapt `systemd/tailnet-ai-manager.service.example`
to the target account and installation path.
