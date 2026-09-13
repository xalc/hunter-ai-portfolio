from tailnet_ai_manager.server import (
    _application_systemd_units,
    _compact_compose_project,
    _compact_container,
    _compact_machine,
    _compact_traffic_row,
    _human_bytes,
    _parse_json_lines,
    _parse_ss,
)


def test_parse_json_lines():
    assert _parse_json_lines('{"Names":"web"}\n')[0]["Names"] == "web"


def test_parse_ss_listener():
    sample = 'tcp LISTEN 0 4096 100.64.0.1:8080 0.0.0.0:* users:(("nginx",pid=1,fd=2))'
    rows = _parse_ss(sample)
    assert rows[0]["port"] == 8080
    assert rows[0]["address"] == "100.64.0.1"


def test_human_bytes():
    assert _human_bytes(1024) == "1.0 KiB"
    assert _human_bytes(1024 * 1024) == "1.0 MiB"


def test_compact_machine_uses_one_ip_and_roles():
    row = {
        "name": "router",
        "dns_name": "router.example.ts.net",
        "tailscale_ips": ["100.64.0.1", "fd7a::1"],
        "online": True,
        "os": "linux",
        "is_self": False,
        "exit_node": False,
        "can_be_exit_node": True,
        "routes": ["192.168.1.0/24"],
        "relay": "hkg",
    }
    compact = _compact_machine(row)
    assert compact["tailscale_ip"] == "100.64.0.1"
    assert compact["roles"] == ["exit-node-capable", "subnet-router"]
    assert "relay" not in compact


def test_compact_container_drops_low_level_fields():
    row = {
        "ID": "abc",
        "Names": "web",
        "Image": "nginx:latest",
        "State": "running",
        "Status": "Up 2 hours",
        "Ports": "8080->80/tcp",
        "CreatedAt": "yesterday",
    }
    assert _compact_container(row) == {
        "name": "web",
        "state": "running",
        "published_ports": ["8080/tcp"],
    }


def test_compact_compose_project_drops_config_path():
    row = {
        "Name": "app",
        "Status": "running(3)",
        "ConfigFiles": "/opt/application/app/compose.yaml",
    }
    assert _compact_compose_project(row) == {"name": "app", "status": "running(3)"}


def test_application_systemd_units_hides_os_plumbing():
    rows = [
        {"unit": "systemd-resolved.service"},
        {"unit": "ssh.service"},
        {"unit": "xray.service"},
        {"unit": "tailnet-ai-manager.service"},
    ]
    assert _application_systemd_units(rows) == [
        "xray.service",
        "tailnet-ai-manager.service",
    ]


def test_compact_traffic_drops_raw_bytes_and_lifetime_by_default():
    row = {
        "machine": "app-server",
        "source": "vnstat-central",
        "interface": "wan_remote",
        "timezone": "UTC",
        "updated_at": "2026-07-17 12:00:00",
        "lifetime": {"rx_human": "10 GiB", "tx_human": "9 GiB", "total_human": "19 GiB"},
        "periods": [{
            "start": "2026-07-17",
            "rx_bytes": 1024,
            "tx_bytes": 2048,
            "rx_human": "1.0 KiB",
            "tx_human": "2.0 KiB",
            "total_human": "3.0 KiB",
        }],
    }
    compact = _compact_traffic_row(row)
    assert compact["periods"] == [{
        "start": "2026-07-17",
        "rx": "1.0 KiB",
        "tx": "2.0 KiB",
        "total": "3.0 KiB",
    }]
    assert "lifetime" not in compact
    assert "rx_bytes" not in compact["periods"][0]
