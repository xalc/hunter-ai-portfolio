# TeslaMate MCP tool routing

- `get_vehicle_state`: current compact state, including privacy-filtered location.
- `list_vehicles`: vehicle selection only.
- `list_drives` / `get_drive`: trip discovery and one-trip detail.
- `get_drive_route`: downsampled route; coordinates follow server privacy policy.
- `export_drive_data`: versioned trip and telemetry export; use only when a durable dataset is requested.
- `driving_summary`: distance, duration, energy and efficiency over a period.
- `list_charging_sessions` / `get_charging_session`: charging history and one charging curve.
- `charging_summary`: aggregate charging by day, month, or privacy-filtered location.
- `battery_range_trend`: projected range trend, not a measured capacity test.
- `lifetime_stats`: compact lifetime totals.
- `get_health`: database, MQTT and TeslaMate service diagnostics.

Every result includes `location_privacy`:

- `hidden`: place and coordinate fields are `null`.
- `coarse`: city/alias labels and rounded coordinates may be returned.
- `precise`: exact data is enabled by the server operator.
