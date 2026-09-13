# Profile identity routing

Local Hermes plugin that preserves the existing root `identity_routing` config
while using official Hermes multiplex profile execution.

- Reads the official Hermes default-root `config.yaml` and reloads it when its
  mtime changes. `HERMES_IDENTITY_ROUTING_CONFIG` can override that path.
- Routes an explicitly bound `chat_id` first, then routes senders by `union_id`,
  `user_id`, and `open_id`.
- Keeps central gateway commands on the active profile.
- Sends unknown identities to the configured guest profile.
- Refuses delivery when the target profile is missing or outside the multiplex
  allowlist, preventing accidental execution under the wrong profile.
- Applies each binding's `reply_prefix` to streaming edits, commentary, fallback
  chunks, and non-streaming final replies without modifying the official image.
- Shares a bounded, in-memory group/thread context across routed profiles using
  `shared_group_window` and `shared_group_max_chats`. The context is injected as
  context-only text and never written into another profile's private history.
- Records shared context only after the routed profile's authorization check,
  preventing rejected senders from poisoning a later authorized turn.
- Treats an exact Feishu `union_id`, `user_id`, or `open_id` routing binding as
  an authorization grant for only that identity and app scope. This keeps a
  shared ingress working when the target profile has no duplicate Feishu env.
- When a chat binding sets `authorize_group_members: true`, authorizes members
  of that exact Feishu chat and app scope before normal and busy-session
  dispatch, without opening DMs, other chats, or other Feishu apps.
- Stamps secondary Feishu adapters with their profile while constructing the
  message source, keeping busy/clarify queue keys aligned with the gateway's
  profile-scoped session key.
- Logs only a short SHA-256 identity fingerprint, never the identity value.

An entire group can be pinned to one profile without changing sender bindings:

```yaml
identity_routing:
  bindings:
    - profile: coder
      platform: feishu
      display_name: Assistant
      reply_prefix: 'Assistant：'
      authorize_group_members: true
      ids:
        chat_id: oc_example
```

Offline verification:

```bash
python scripts/smoke_test.py --config /opt/data/config.yaml
```

Successful output includes `real_config_smoke=PASS`,
`bound_identity_auth_smoke=PASS`, and, when an explicit open group binding is
configured, `bound_group_auth_smoke=PASS`.
