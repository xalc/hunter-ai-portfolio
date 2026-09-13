"""Offline smoke test against the configured identity bindings.

The script never prints identity or account-scope values.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import yaml


def _load_plugin(plugin_dir: Path):
    spec = importlib.util.spec_from_file_location(
        "profile_identity_routing_smoke", plugin_dir / "__init__.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load profile identity routing plugin")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("'").strip('"')
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument(
        "--runtime",
        action="store_true",
        help="also verify the installed Hermes streaming compatibility hooks",
    )
    args = parser.parse_args()

    config_path = args.config.resolve()
    root_home = config_path.parent
    plugin = _load_plugin(Path(__file__).resolve().parents[1])
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    config = raw.get("identity_routing") or {}
    bindings = config.get("bindings") or []
    default_profile = str(
        (bindings[0].get("profile") if bindings else None)
        or config.get("unknown_profile")
        or "guest"
    ).strip()
    profile_env = _dotenv(root_home / "profiles" / default_profile / ".env")
    router = plugin.IdentityRouter(config_path)
    plugin._router = router
    served_profiles = sorted(
        {
            str(binding.get("profile") or "").strip()
            for binding in bindings
            if str(binding.get("profile") or "").strip()
        }
        | {str(config.get("unknown_profile") or "guest").strip()}
    )

    results: list[tuple[int, str, str | None]] = []
    for index, binding in enumerate(bindings):
        ids = binding.get("ids") or {}
        sender = SimpleNamespace(
            open_id=ids.get("open_id"),
            user_id=ids.get("user_id"),
            union_id=ids.get("union_id"),
        )
        source = SimpleNamespace(
            platform=SimpleNamespace(value=binding.get("platform") or "feishu"),
            chat_id=ids.get("chat_id") or "offline-smoke",
            chat_type="group",
            thread_id=None,
            user_id=ids.get("user_id") or ids.get("open_id"),
            user_id_alt=ids.get("union_id"),
            user_name="offline-smoke",
            is_bot=False,
            profile=None,
        )
        event = SimpleNamespace(
            source=source,
            raw_message=SimpleNamespace(
                event=SimpleNamespace(
                    sender=SimpleNamespace(sender_id=sender),
                )
            ),
            text="offline smoke",
            channel_context=None,
            get_command=lambda: None,
        )
        scope = str(binding.get("account_scope") or "")
        if scope.startswith("${") and scope.endswith("}"):
            scope = profile_env.get(scope[2:-1], "")
        adapter = SimpleNamespace(_app_id=scope)
        gateway = SimpleNamespace(
            config=SimpleNamespace(
                multiplex_profiles=True,
                multiplex_profile_allowlist=served_profiles,
            ),
            _registered_transport_adapter=lambda _source, value=adapter: value,
            _is_user_authorized=lambda _source: True,
        )
        plugin._on_pre_gateway_dispatch(event=event, gateway=gateway)
        results.append((index, str(binding.get("profile") or ""), source.profile))

    print(
        "routes="
        + ", ".join(
            f"binding[{index}] expected={expected} actual={actual}"
            for index, expected, actual in results
        )
    )
    if not results or any(expected != actual for _, expected, actual in results):
        print("real_config_smoke=FAIL")
        return 1
    print("real_config_smoke=PASS")

    identity_binding = next(
        (
            binding
            for binding in bindings
            if any((binding.get("ids") or {}).get(kind) for kind in plugin._ID_PRIORITY)
        ),
        None,
    )
    if identity_binding is not None:
        identity_ids = identity_binding.get("ids") or {}
        identity_scope = str(identity_binding.get("account_scope") or "")
        if identity_scope.startswith("${") and identity_scope.endswith("}"):
            identity_scope = profile_env.get(identity_scope[2:-1], "")
        identity_adapter = SimpleNamespace(_app_id=identity_scope)
        identity_gateway = SimpleNamespace(
            _registered_transport_adapter=(
                lambda _source, value=identity_adapter: value
            ),
        )
        identity_source = SimpleNamespace(
            platform=SimpleNamespace(value="feishu"),
            profile=str(identity_binding.get("profile") or "").strip(),
            user_id=identity_ids.get("open_id") or identity_ids.get("user_id"),
            user_id_alt=identity_ids.get("union_id"),
            open_id=identity_ids.get("open_id"),
            union_id=identity_ids.get("union_id"),
        )
        if not plugin._is_explicitly_bound_identity(
            identity_source, gateway=identity_gateway
        ):
            print("bound_identity_auth_smoke=FAIL")
            return 1
        identity_source.user_id = "offline-unbound-user"
        identity_source.user_id_alt = None
        identity_source.open_id = None
        identity_source.union_id = None
        if plugin._is_explicitly_bound_identity(
            identity_source, gateway=identity_gateway
        ):
            print("bound_identity_auth_smoke=FAIL")
            return 1
        print("bound_identity_auth_smoke=PASS")

    open_group_binding = next(
        (
            binding
            for binding in bindings
            if binding.get("authorize_group_members")
            and (binding.get("ids") or {}).get("chat_id")
        ),
        None,
    )
    if open_group_binding is not None:
        bound_chat_id = str((open_group_binding.get("ids") or {})["chat_id"])
        bound_profile = str(open_group_binding.get("profile") or "").strip()

        class Authorization:
            def __init__(self):
                self._adapter = SimpleNamespace(_app_id="offline-bound-app")

            def _registered_transport_adapter(self, _source):
                return self._adapter

            def _is_user_authorized(self, _source):
                return False

        plugin._install_gateway_authorization_class_patch(Authorization)
        auth_gateway = Authorization()

        def auth_source(chat_id: str, chat_type: str = "group"):
            return SimpleNamespace(
                platform=SimpleNamespace(value="feishu"),
                chat_id=chat_id,
                chat_type=chat_type,
                profile=bound_profile,
            )

        if not auth_gateway._is_user_authorized(auth_source(bound_chat_id)):
            print("bound_group_auth_smoke=FAIL")
            return 1
        if auth_gateway._is_user_authorized(auth_source("offline-other-chat")):
            print("bound_group_auth_smoke=FAIL")
            return 1
        if auth_gateway._is_user_authorized(auth_source(bound_chat_id, "dm")):
            print("bound_group_auth_smoke=FAIL")
            return 1
        print("bound_group_auth_smoke=PASS")

    if args.runtime:
        plugin._install_runtime_patches()
        if not plugin._runtime_patches_installed:
            print("runtime_hook_smoke=FAIL")
            return 1

        from gateway.stream_consumer import GatewayStreamConsumer, StreamConsumerConfig

        calls: list[str] = []

        class Adapter:
            SUPPORTS_MESSAGE_EDITING = True

            async def send(self, *send_args, **send_kwargs):
                content = send_kwargs.get("content")
                if content is None and len(send_args) > 1:
                    content = send_args[1]
                calls.append(str(content or ""))
                return SimpleNamespace(success=True, message_id="smoke")

        stream_config = StreamConsumerConfig()
        stream_config._identity_reply_prefix = "To smoke:"
        consumer = GatewayStreamConsumer(
            adapter=Adapter(),
            chat_id="offline-smoke",
            config=stream_config,
        )
        asyncio.run(consumer.adapter.send(chat_id="offline-smoke", content="ok"))
        if calls != ["To smoke: ok"]:
            print("runtime_hook_smoke=FAIL")
            return 1
        print("runtime_hook_smoke=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
