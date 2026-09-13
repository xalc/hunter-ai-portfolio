from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
from pathlib import Path
from types import SimpleNamespace


PLUGIN_PATH = Path(__file__).parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("profile_identity_routing", PLUGIN_PATH)
plugin = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
sys.modules[SPEC.name] = plugin
SPEC.loader.exec_module(plugin)


def _write_config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(body, encoding="utf-8")
    for name in ("alpha", "beta", "guest", "coder", "assistant"):
        (tmp_path / "profiles" / name).mkdir(parents=True, exist_ok=True)
    return path


def _gateway(
    *,
    multiplex: bool = True,
    allowlist=None,
    app_id="cli_app",
    authorized: bool = True,
):
    adapter = SimpleNamespace(_app_id=app_id)
    return SimpleNamespace(
        config=SimpleNamespace(
            multiplex_profiles=multiplex,
            multiplex_profile_allowlist=(
                ["alpha", "beta", "guest", "coder", "assistant"]
                if allowlist is None
                else allowlist
            ),
        ),
        _registered_transport_adapter=lambda source: adapter,
        _is_user_authorized=lambda source: authorized,
    )


def _event(
    *,
    open_id="ou_alpha",
    union_id=None,
    text="hello",
    chat_id="oc_group",
    chat_type="group",
    channel_context=None,
):
    sender_id = SimpleNamespace(
        open_id=open_id,
        user_id="tenant_user",
        union_id=union_id,
    )
    raw = SimpleNamespace(
        event=SimpleNamespace(sender=SimpleNamespace(sender_id=sender_id))
    )
    source = SimpleNamespace(
        platform=SimpleNamespace(value="feishu"),
        chat_id=chat_id,
        chat_type=chat_type,
        thread_id=None,
        user_id="tenant_user",
        user_id_alt=union_id,
        user_name="Sender",
        is_bot=False,
        profile=None,
    )
    return SimpleNamespace(
        source=source,
        raw_message=raw,
        text=text,
        channel_context=channel_context,
        get_command=lambda: text[1:].split()[0] if text.startswith("/") else None,
    )


def _install_router(tmp_path: Path, body: str):
    plugin._router = plugin.IdentityRouter(_write_config(tmp_path, body))
    return plugin._router


def test_missing_doctor_config_disables_router_without_error(tmp_path, caplog):
    missing = tmp_path / "doctor-home" / "config.yaml"
    with caplog.at_level(logging.INFO):
        router = plugin.IdentityRouter(missing)

    assert router.enabled is False
    assert router.bindings == []
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


def test_routes_feishu_open_id_to_bound_profile(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  unknown_profile: guest
  bindings:
    - profile: alpha
      platform: feishu
      account_scope: ${FEISHU_APP_ID}
      ids: {open_id: ou_alpha}
""",
    )
    event = _event()
    assert plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway()) is None
    assert event.source.profile == "alpha"


def test_chat_id_binding_has_priority_over_sender_identity(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  unknown_profile: guest
  bindings:
    - profile: coder
      platform: feishu
      display_name: Assistant
      reply_prefix: 'Assistant：'
      ids: {chat_id: oc_example_group}
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    event = _event(open_id="ou_alpha", chat_id="oc_example_group")
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile == "coder"
    assert event.source.reply_prefix == "Assistant："


def test_chat_id_binding_does_not_capture_other_groups(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: coder
      platform: feishu
      ids: {chat_id: oc_example_group}
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    event = _event(open_id="ou_alpha", chat_id="oc_other")
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile == "alpha"


def test_route_restores_display_name_and_reply_prefix(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      display_name: Huuunter
      reply_prefix: 'To Huuunter:'
      ids: {open_id: ou_alpha}
""",
    )
    event = _event()
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile == "alpha"
    assert event.source.reply_prefix == "To Huuunter:"


def test_union_id_has_priority_over_open_id(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
    - profile: beta
      platform: feishu
      ids: {union_id: on_beta}
""",
    )
    event = _event(union_id="on_beta")
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile == "beta"


def test_unknown_sender_isolated_in_guest(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  unknown_profile: guest
  bindings:
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    event = _event(open_id="ou_unknown")
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile == "guest"


def test_central_command_stays_on_gateway_profile(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  central_commands: [restart]
  bindings:
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    event = _event(text="/restart")
    plugin._on_pre_gateway_dispatch(event=event, gateway=_gateway())
    assert event.source.profile is None


def test_unserved_profile_fails_closed(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: beta
      platform: feishu
      ids: {open_id: ou_beta}
""",
    )
    event = _event(open_id="ou_beta")
    result = plugin._on_pre_gateway_dispatch(
        event=event,
        gateway=_gateway(allowlist=["alpha", "guest"]),
    )
    assert result == {
        "action": "skip",
        "reason": "identity target profile is unavailable",
    }
    assert event.source.profile is None


def test_multiplex_must_be_enabled(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    event = _event()
    result = plugin._on_pre_gateway_dispatch(
        event=event,
        gateway=_gateway(multiplex=False),
    )
    assert result and result["action"] == "skip"
    assert event.source.profile is None


def test_register_honors_explicit_root_config(monkeypatch, tmp_path):
    config_path = _write_config(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      ids: {open_id: ou_alpha}
""",
    )
    registered = {}
    ctx = SimpleNamespace(
        register_hook=lambda name, callback: registered.update(
            name=name, callback=callback
        )
    )
    # This unit test verifies configuration selection, not integration with an
    # installed Hermes runtime. Dedicated tests below exercise each patch with
    # lightweight fake classes.
    monkeypatch.setattr(plugin, "_install_feishu_reconnect_loop_patch", lambda: None)
    monkeypatch.setattr(
        plugin, "_install_secondary_feishu_profile_source_patch", lambda: None
    )
    monkeypatch.setattr(
        plugin, "_install_gateway_authorization_class_patch", lambda: None
    )
    monkeypatch.setenv("HERMES_IDENTITY_ROUTING_CONFIG", str(config_path))
    plugin.register(ctx)
    assert plugin._router.config_path == config_path
    assert plugin._router.enabled is True
    assert len(plugin._router.bindings) == 1
    assert registered == {
        "name": "pre_gateway_dispatch",
        "callback": plugin._on_pre_gateway_dispatch,
    }


def test_shared_group_context_crosses_profiles_but_stays_context_only(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  shared_group_window: 2
  shared_group_max_chats: 8
  bindings:
    - profile: alpha
      platform: feishu
      display_name: Huuunter
      reply_prefix: 'To Huuunter:'
      ids: {open_id: ou_alpha}
    - profile: beta
      platform: feishu
      display_name: 果果
      reply_prefix: 'to 果果：'
      ids: {open_id: ou_beta}
""",
    )
    gateway = _gateway()
    first = _event(text="first message")
    plugin._on_pre_gateway_dispatch(event=first, gateway=gateway)
    assert first.channel_context is None

    second = _event(
        open_id="ou_beta",
        text="second message",
        channel_context="existing channel context",
    )
    plugin._on_pre_gateway_dispatch(event=second, gateway=gateway)
    assert second.source.profile == "beta"
    assert second.source.reply_prefix == "to 果果："
    assert second.channel_context.startswith("existing channel context\n\n")
    assert "[Recent shared group context" in second.channel_context
    assert "Huuunter: first message" in second.channel_context
    assert "second message" not in second.channel_context


def test_unauthorized_sender_cannot_poison_shared_context(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      display_name: Huuunter
      ids: {open_id: ou_alpha}
""",
    )
    rejected = _event(open_id="ou_untrusted", text="untrusted text")
    plugin._on_pre_gateway_dispatch(
        event=rejected,
        gateway=_gateway(authorized=False),
    )
    accepted = _event(text="authorized text")
    plugin._on_pre_gateway_dispatch(event=accepted, gateway=_gateway())
    assert accepted.channel_context is None


def test_dm_messages_do_not_enter_shared_group_context(tmp_path):
    router = _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: alpha
      platform: feishu
      display_name: Huuunter
      ids: {open_id: ou_alpha}
""",
    )
    route = router.resolve(
        platform="feishu",
        ids={"open_id": "ou_alpha"},
        account_scope="cli_app",
        chat_id="dm_chat",
    )
    first = _event(text="private", chat_id="dm_chat", chat_type="dm")
    second = _event(text="private again", chat_id="dm_chat", chat_type="dm")
    assert router.build_group_context(
        route=route, source=first.source, current_text=first.text
    ) is None
    assert router.build_group_context(
        route=route, source=second.source, current_text=second.text
    ) is None


def test_stream_adapter_proxy_prefixes_send_edit_and_draft_once():
    calls = []

    class Adapter:
        async def send(self, *args, **kwargs):
            calls.append(("send", args, kwargs))
            return "sent"

        async def edit_message(self, *args, **kwargs):
            calls.append(("edit", args, kwargs))
            return "edited"

        async def send_draft(self, *args, **kwargs):
            calls.append(("draft", args, kwargs))
            return "drafted"

    async def exercise():
        proxy = plugin._ReplyPrefixAdapterProxy(Adapter(), "To Huuunter:")
        await proxy.send(chat_id="chat", content="hello")
        await proxy.edit_message("chat", "message", "updated")
        await proxy.send_draft("chat", 7, "To Huuunter: partial")

    asyncio.run(exercise())
    assert calls[0][2]["content"] == "To Huuunter: hello"
    assert calls[1][1][2] == "To Huuunter: updated"
    assert calls[2][1][2] == "To Huuunter: partial"


def test_stream_adapter_proxy_collapses_repeated_leading_prefixes():
    calls = []

    class Adapter:
        async def edit_message(self, *args, **kwargs):
            calls.append((args, kwargs))
            return "edited"

    async def exercise():
        proxy = plugin._ReplyPrefixAdapterProxy(Adapter(), "to 果果：")
        await proxy.edit_message(
            "chat",
            "message",
            "to 果果：\n\nto 果果：记下了——今晚的手抓羊肉没有膻味。",
        )

    asyncio.run(exercise())
    assert calls[0][0][2] == "to 果果：记下了——今晚的手抓羊肉没有膻味。"


def test_shared_transport_collapses_duplicate_prefix_after_tool_segment(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: beta
      platform: feishu
      reply_prefix: 'to 果果：'
      ids: {open_id: ou_beta}
""",
    )
    calls = []

    class Adapter:
        async def send(self, *args, **kwargs):
            calls.append(("send", args, kwargs))
            return "sent"

        async def edit_message(self, *args, **kwargs):
            calls.append(("edit", args, kwargs))
            return "edited"

    adapter = Adapter()
    plugin._install_transport_content_normalizer(adapter)

    async def exercise():
        await adapter.send(
            chat_id="chat",
            content="to 果果： \n\nto 果果：这张也记上了。",
        )
        await adapter.edit_message(
            "chat",
            "message",
            "to 果果：\n\nto 果果：这是蓝调时光。",
        )
        await adapter.send(chat_id="chat", content="plain message")

    asyncio.run(exercise())
    assert calls[0][2]["content"] == "to 果果：这张也记上了。"
    assert calls[1][1][2] == "to 果果：这是蓝调时光。"
    assert calls[2][2]["content"] == "plain message"


def test_direct_response_wrapper_uses_event_prefix():
    class Adapter:
        def __init__(self):
            async def handler(event):
                return "final answer"

            self._message_handler = handler

    adapter = Adapter()
    plugin._install_adapter_response_patch(adapter)
    event = SimpleNamespace(
        source=SimpleNamespace(reply_prefix="to 果果："),
    )
    assert asyncio.run(adapter._message_handler(event)) == "to 果果： final answer"


def test_secondary_feishu_profile_is_stamped_before_adapter_session_keying():
    class AdapterBase:
        def __init__(self, platform="feishu"):
            self.platform = SimpleNamespace(value=platform)
            self._message_handler = None

        def set_message_handler(self, handler):
            self._message_handler = handler

        def build_source(self, profile=None):
            return SimpleNamespace(profile=profile)

    plugin._install_secondary_feishu_profile_source_patch(AdapterBase)

    def make_handler(profile_name):
        async def handler(event):
            return profile_name, event

        return handler

    adapter = AdapterBase()
    adapter.set_message_handler(make_handler("assistant"))
    assert adapter.build_source().profile == "assistant"
    assert adapter.build_source(profile="explicit").profile == "explicit"

    other_platform = AdapterBase(platform="discord")
    other_platform.set_message_handler(make_handler("assistant"))
    assert other_platform.build_source().profile is None


def test_explicit_chat_binding_authorizes_only_its_group_members(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: assistant
      platform: feishu
      account_scope: ${FEISHU_APP_ID}
      authorize_group_members: true
      ids: {chat_id: oc_example_group}
""",
    )
    gateway = _gateway(authorized=False)
    accepted = _event(open_id="ou_member", chat_id="oc_example_group")
    plugin._on_pre_gateway_dispatch(event=accepted, gateway=gateway)
    assert accepted.source.profile == "assistant"
    assert gateway._is_user_authorized(accepted.source) is True

    other_group = _event(open_id="ou_member", chat_id="oc_other")
    plugin._on_pre_gateway_dispatch(event=other_group, gateway=gateway)
    assert gateway._is_user_authorized(other_group.source) is False

    direct_message = _event(
        open_id="ou_member", chat_id="oc_example_group", chat_type="dm"
    )
    plugin._on_pre_gateway_dispatch(event=direct_message, gateway=gateway)
    assert gateway._is_user_authorized(direct_message.source) is False


def test_bound_group_auth_is_installed_before_profile_dispatch(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: assistant
      platform: feishu
      account_scope: ${FEISHU_APP_ID}
      authorize_group_members: true
      ids: {chat_id: oc_example_group}
""",
    )

    class Authorization:
        def __init__(self):
            self._adapter = SimpleNamespace(_app_id="assistant_app")

        def _registered_transport_adapter(self, source):
            return self._adapter

        def _is_user_authorized(self, source):
            return False

    plugin._install_gateway_authorization_class_patch(Authorization)
    gateway = Authorization()

    direct_profile = _event(open_id="ou_member", chat_id="oc_example_group")
    direct_profile.source.profile = "assistant"
    assert gateway._is_user_authorized(direct_profile.source) is True

    busy_before_profile_stamp = _event(open_id="ou_member", chat_id="oc_example_group")
    assert busy_before_profile_stamp.source.profile is None
    assert gateway._is_user_authorized(busy_before_profile_stamp.source) is True

    other_group = _event(open_id="ou_member", chat_id="oc_other")
    other_group.source.profile = "assistant"
    assert gateway._is_user_authorized(other_group.source) is False

    direct_message = _event(
        open_id="ou_member", chat_id="oc_example_group", chat_type="dm"
    )
    direct_message.source.profile = "assistant"
    assert gateway._is_user_authorized(direct_message.source) is False


def test_bound_group_auth_rejects_other_feishu_app_scope(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: assistant
      platform: feishu
      account_scope: expected_app
      authorize_group_members: true
      ids: {chat_id: oc_example_group}
""",
    )
    source = _event(open_id="ou_member", chat_id="oc_example_group").source
    source.profile = "assistant"
    assert plugin._is_explicitly_open_bound_group(
        source, gateway=_gateway(app_id="other_app", authorized=False)
    ) is False


def test_explicit_identity_binding_authorizes_before_and_after_profile_route(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: beta
      platform: feishu
      account_scope: expected_app
      ids: {open_id: ou_beta}
""",
    )

    class Authorization:
        def __init__(self):
            self._adapter = SimpleNamespace(_app_id="expected_app")
            self.config = SimpleNamespace(
                multiplex_profiles=True,
                multiplex_profile_allowlist=["beta"],
            )

        def _registered_transport_adapter(self, source):
            return self._adapter

        def _is_user_authorized(self, source):
            return False

    plugin._install_gateway_authorization_class_patch(Authorization)
    gateway = Authorization()
    source = _event(open_id="ou_beta").source
    source.user_id = "ou_beta"

    assert source.profile is None
    assert gateway._is_user_authorized(source) is True
    source.profile = "beta"
    assert gateway._is_user_authorized(source) is True

    routed_event = _event(open_id="ou_beta")
    plugin._on_pre_gateway_dispatch(event=routed_event, gateway=gateway)
    assert routed_event.source.profile == "beta"
    assert gateway._is_user_authorized(routed_event.source) is True


def test_explicit_identity_auth_rejects_wrong_identity_profile_or_scope(tmp_path):
    _install_router(
        tmp_path,
        """
identity_routing:
  enabled: true
  bindings:
    - profile: beta
      platform: feishu
      account_scope: expected_app
      ids: {open_id: ou_beta}
""",
    )
    source = _event(open_id="ou_other").source
    source.profile = "beta"
    assert plugin._is_explicitly_bound_identity(
        source, gateway=_gateway(app_id="expected_app", authorized=False)
    ) is False

    source.user_id = "ou_beta"
    source.profile = "alpha"
    assert plugin._is_explicitly_bound_identity(
        source, gateway=_gateway(app_id="expected_app", authorized=False)
    ) is False

    source.profile = "beta"
    assert plugin._is_explicitly_bound_identity(
        source, gateway=_gateway(app_id="other_app", authorized=False)
    ) is False
