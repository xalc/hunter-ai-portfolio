# Hermes OCI Cost MCP

Read-only MCP server for Oracle Cloud Infrastructure billing and Always Free
checks. It exposes OCI Usage API cost queries and checks current Block Volume
capacity from the OCI resource inventory.

## Tools

- `oci_cost_summary`: total cost and service breakdown.
- `oci_cost_by_service`: cost grouped by service.
- `oci_cost_resources`: cost grouped by resource.
- `oci_cost_daily`: daily cost trend.
- `oci_free_tier_check`: current boot/block volume capacity plus cautious
  billing-based checks for object storage and outbound transfer.

Block Storage is measured from live boot and block volume sizes in every
compartment and availability domain of the home region. Billing `GB Months`
is retained as a reference and is not used as the current capacity percentage.
If the resource inventory is incomplete or unauthorized, the result is
`unknown` instead of a false zero.

## Local setup

Copy the example OCI config and fill it with a user that can read tenancy,
compartment, availability-domain, boot-volume, block-volume and usage-report
data. Keep the config and private key outside Git.

```bash
cp config/oci/config.example config/oci/config
# place the matching private key at the path referenced by config/oci/config
export OCI_COST_MCP_TOKEN='use-a-long-random-local-token'
uv run --with pytest pytest -q
uv run hermes-oci-cost-mcp
```

The HTTP server binds to `127.0.0.1:8771` by default and requires a Bearer
token. For a container deployment, adapt `compose.yaml.example`; it mounts
the local OCI config read-only and keeps the token in an ignored environment
file.

Hermes can register the HTTP endpoint with:

```yaml
oci_cost:
  url: http://127.0.0.1:8771/mcp
  headers:
    Authorization: Bearer ${OCI_COST_MCP_TOKEN}
  timeout: 60
```

## Permissions

The OCI user needs read access for the Usage API and inspect/read access to
the compartment and Block Volume resources. No create, update, delete, or
network mutation operation is implemented.
