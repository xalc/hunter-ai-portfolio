# Matching and approval

For a fuzzy request such as “Saturday morning,” resolve a narrow interval in the MCP's configured timezone and call `find_charging_sessions_for_cost` with `unpriced_only=true` and `limit=3`. Confirm a unique candidate from its ID, time, energy, and privacy-safe location label.

Use the amount labeled actual payment or total charged. Do not record a deposit, prepaid amount, or refund. A receipt's branded venue may differ from TeslaMate's reverse-geocoded label; timing and energy are independent matching evidence.

Submit all verified changes once through `request_charging_cost_changes`. The host approval card is the confirmation boundary. Treat a response as committed only when `write_performed=true`; report successes and pending failures per session.
