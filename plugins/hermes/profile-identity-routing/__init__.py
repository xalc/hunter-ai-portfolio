"""Identity routing, reply labels, and shared Feishu group context.

Profile homes, credentials, sessions, authorization and transport selection
remain in Hermes' native ``gateway.multiplex_profiles`` implementation.  This
plugin adds the local behavior that is specific to a shared Feishu ingress:
chat-to-profile and sender-to-profile matching, deterministic reply labels,
and bounded cross-profile group context.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import inspect
import logging
import os
import re
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Mapping

import yaml


logger = logging.getLogger(__name__)

_ID_PRIORITY = ("union_id", "user_id", "open_id")
_PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_lark_ws_loop_context: contextvars.ContextVar[asyncio.AbstractEventLoop | None] = (
    contextvars.ContextVar("identity_routing_lark_ws_loop", default=None)
)


class _ContextBoundLarkLoop:
    """Per-client loop dispatch for lark-oapi's module-global loop handle."""

    def __init__(self, fallback: asyncio.AbstractEventLoop):
        self._fallback = fallback

    def _loop(self) -> asyncio.AbstractEventLoop:
        return _lark_ws_loop_context.get() or self._fallback

    def run_until_complete(self, future: Any) -> Any:
        return self._loop().run_until_complete(future)

    def create_task(self, coroutine: Any, *args: Any, **kwargs: Any) -> asyncio.Task:
        return self._loop().create_task(coroutine, *args, **kwargs)


def _identity_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _profile_name(value: Any) -> str:
    profile = str(value or "").strip().lower()
    if not _PROFILE_RE.fullmatch(profile):
        raise ValueError(f"invalid profile name: {value!r}")
    return profile


def _platform_value(source: Any) -> str:
    platform = getattr(source, "platform", "")
    return str(getattr(platform, "value", platform) or "").strip().lower()


def _read_path(value: Any, *parts: str) -> Any:
    current = value
    for part in parts:
        if isinstance(current, Mapping):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
        if current is None:
            return None
    return current


def _command_name(event: Any) -> str:
    getter = getattr(event, "get_command", None)
    if callable(getter):
        try:
            command = getter()
        except Exception:
            command = None
        if command:
            return str(command).strip().lower().replace("_", "-")
    text = str(getattr(event, "text", "") or "").lstrip()
    if not text.startswith("/"):
        return ""
    return text[1:].split(maxsplit=1)[0].split("@", 1)[0].lower().replace("_", "-")


def _sender_ids(event: Any) -> dict[str, str]:
    """Collect identity variants without logging or persisting their values."""
    source = getattr(event, "source", None)
    result: dict[str, str] = {}

    sender_id = _read_path(
        getattr(event, "raw_message", None), "event", "sender", "sender_id"
    )
    for kind in _ID_PRIORITY:
        value = _read_path(sender_id, kind)
        if value:
            result[kind] = str(value).strip()

    union_id = getattr(source, "user_id_alt", None)
    if union_id:
        result.setdefault("union_id", str(union_id).strip())

    primary_id = getattr(source, "user_id", None)
    if primary_id:
        primary = str(primary_id).strip()
        result.setdefault("user_id", primary)
        # Some synthetic Feishu events expose only open_id through user_id.
        if "open_id" not in result and primary.startswith("ou_"):
            result["open_id"] = primary
    return {key: value for key, value in result.items() if value}


def _transport_account_scope(gateway: Any, source: Any) -> str:
    for resolver_name in ("_registered_transport_adapter", "_adapter_for_source"):
        resolver = getattr(gateway, resolver_name, None)
        if not callable(resolver):
            continue
        try:
            adapter = resolver(source)
        except Exception:
            continue
        if adapter is not None:
            app_id = str(getattr(adapter, "_app_id", "") or "").strip()
            if app_id:
                return app_id
    return str(
        getattr(source, "account_scope", None)
        or getattr(source, "scope_id", None)
        or ""
    ).strip()


def _expand_scope(value: str, account_scope: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "FEISHU_APP_ID" and account_scope:
            return account_scope
        return os.environ.get(name, match.group(0))

    return _ENV_REF_RE.sub(replace, str(value or "").strip())


@dataclass(frozen=True)
class IdentityBinding:
    profile: str
    platform: str
    account_scope: str
    ids: dict[str, str]
    display_name: str
    reply_prefix: str
    authorize_group_members: bool

    @classmethod
    def from_dict(cls, raw: Any) -> "IdentityBinding":
        if not isinstance(raw, Mapping):
            raise ValueError("identity binding must be a mapping")
        raw_ids = raw.get("ids") or {}
        if not isinstance(raw_ids, Mapping):
            raise ValueError("binding ids must be a mapping")
        ids = {
            str(key).strip().lower(): str(value).strip()
            for key, value in raw_ids.items()
            if str(value or "").strip()
        }
        if not ids:
            raise ValueError("binding must contain at least one identity id")
        return cls(
            profile=_profile_name(raw.get("profile")),
            platform=str(raw.get("platform") or "*").strip().lower(),
            account_scope=str(raw.get("account_scope") or "").strip(),
            ids=ids,
            display_name=str(
                raw.get("display_name") or raw.get("profile") or ""
            ).strip(),
            reply_prefix=str(raw.get("reply_prefix") or "").strip(),
            authorize_group_members=bool(raw.get("authorize_group_members", False)),
        )


@dataclass(frozen=True)
class RouteResult:
    profile: str
    display_name: str
    reply_prefix: str
    matched_by: str
    identity_hash: str
    is_guest: bool = False


class SharedGroupContext:
    """Bounded in-memory group history shared across isolated profiles."""

    def __init__(self, max_messages: int = 12, max_chats: int = 256):
        self.max_messages = max(0, int(max_messages))
        self.max_chats = max(1, int(max_chats))
        self._messages: "OrderedDict[str, Deque[str]]" = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def _key(source: Any) -> str:
        return "\x1f".join(
            (
                _platform_value(source),
                str(
                    getattr(source, "account_scope", None)
                    or getattr(source, "scope_id", None)
                    or ""
                ),
                str(getattr(source, "chat_type", "") or ""),
                str(getattr(source, "chat_id", "") or ""),
                str(getattr(source, "thread_id", "") or ""),
            )
        )

    @staticmethod
    def _normalize_message(text: str) -> str:
        return " ".join(str(text or "").split())[:1200]

    def prior_context(self, source: Any) -> list[str]:
        if self.max_messages <= 0 or getattr(source, "chat_type", "dm") == "dm":
            return []
        key = self._key(source)
        with self._lock:
            items = list(self._messages.get(key, ()))
            if key in self._messages:
                self._messages.move_to_end(key)
            return items

    def append(self, source: Any, label: str, text: str) -> None:
        if (
            self.max_messages <= 0
            or getattr(source, "chat_type", "dm") == "dm"
            or bool(getattr(source, "is_bot", False))
        ):
            return
        normalized = self._normalize_message(text)
        if not normalized:
            return
        key = self._key(source)
        line = f"{label}: {normalized}"
        with self._lock:
            bucket = self._messages.get(key)
            if bucket is None:
                bucket = deque(maxlen=self.max_messages)
                self._messages[key] = bucket
            bucket.append(line)
            self._messages.move_to_end(key)
            while len(self._messages) > self.max_chats:
                self._messages.popitem(last=False)


class IdentityRouter:
    """Mtime-reloaded view of the legacy-compatible identity_routing block."""

    def __init__(self, config_path: Path):
        self.config_path = Path(config_path)
        self.root_home = self.config_path.parent
        self.enabled = False
        self.unknown_profile = "guest"
        self.central_commands = {
            "restart", "update", "version", "debug", "platform", "sethome"
        }
        self.bindings: list[IdentityBinding] = []
        self.group_context = SharedGroupContext()
        self._mtime_ns = -1
        self._lock = threading.Lock()
        self.reload(force=True)

    def reload(self, *, force: bool = False) -> None:
        try:
            mtime_ns = self.config_path.stat().st_mtime_ns
        except OSError:
            mtime_ns = -1
        if not force and mtime_ns == self._mtime_ns:
            return
        with self._lock:
            if not force and mtime_ns == self._mtime_ns:
                return
            try:
                raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
                cfg = raw.get("identity_routing") or {}
                if not isinstance(cfg, Mapping):
                    raise ValueError("identity_routing must be a mapping")
                bindings_raw = cfg.get("bindings") or []
                if not isinstance(bindings_raw, list):
                    raise ValueError("identity_routing.bindings must be a list")
                bindings = [IdentityBinding.from_dict(item) for item in bindings_raw]
                central_raw = cfg.get("central_commands")
                if central_raw is None:
                    central = set(self.central_commands)
                elif isinstance(central_raw, list):
                    central = {
                        str(item).strip().lower().replace("_", "-")
                        for item in central_raw
                        if str(item).strip()
                    }
                else:
                    raise ValueError("identity_routing.central_commands must be a list")

                new_group_shape = (
                    int(cfg.get("shared_group_window", 12)),
                    int(cfg.get("shared_group_max_chats", 256)),
                )
                old_group_shape = (
                    self.group_context.max_messages,
                    self.group_context.max_chats,
                )

                self.enabled = bool(cfg.get("enabled", bool(bindings)))
                self.unknown_profile = _profile_name(
                    cfg.get("unknown_profile") or "guest"
                )
                self.central_commands = central
                self.bindings = bindings
                if force or new_group_shape != old_group_shape:
                    self.group_context = SharedGroupContext(*new_group_shape)
                self._mtime_ns = mtime_ns
                logger.info(
                    "profile identity routing loaded: enabled=%s bindings=%d unknown_profile=%s",
                    self.enabled,
                    len(bindings),
                    self.unknown_profile,
                )
            except FileNotFoundError:
                # ``hermes plugins doctor`` imports standalone plugins under a
                # temporary HERMES_HOME that intentionally has no config.yaml.
                # Treat that validation context as an empty/disabled config;
                # the deployment smoke test separately requires the real file.
                logger.info(
                    "profile identity routing config absent; disabled: %s",
                    self.config_path,
                )
                self.enabled = False
                self.bindings = []
                self._mtime_ns = mtime_ns
            except Exception:
                logger.exception(
                    "failed to load profile identity routing from %s", self.config_path
                )
                self.enabled = False
                self.bindings = []
                self._mtime_ns = mtime_ns

    def should_route(self, platform: str, command: str) -> bool:
        self.reload()
        if not self.enabled or platform in {"local", "api_server"}:
            return False
        if command and command in self.central_commands:
            return False
        return any(binding.platform in {"*", platform} for binding in self.bindings)

    def resolve(
        self,
        *,
        platform: str,
        ids: Mapping[str, str],
        account_scope: str,
        chat_id: str,
    ) -> RouteResult:
        clean_chat_id = str(chat_id or "").strip()
        if clean_chat_id:
            for binding in self.bindings:
                if binding.platform not in {"*", platform}:
                    continue
                binding_scope = _expand_scope(binding.account_scope, account_scope)
                if binding_scope and binding_scope != account_scope:
                    continue
                if binding.ids.get("chat_id") != clean_chat_id:
                    continue
                return RouteResult(
                    profile=binding.profile,
                    display_name=binding.display_name or binding.profile,
                    reply_prefix=binding.reply_prefix,
                    matched_by="chat_id",
                    identity_hash=_identity_hash(clean_chat_id),
                )

        for id_kind in _ID_PRIORITY:
            id_value = str(ids.get(id_kind) or "").strip()
            if not id_value:
                continue
            for binding in self.bindings:
                if binding.platform not in {"*", platform}:
                    continue
                binding_scope = _expand_scope(binding.account_scope, account_scope)
                if binding_scope and binding_scope != account_scope:
                    continue
                if binding.ids.get(id_kind) != id_value:
                    continue
                return RouteResult(
                    profile=binding.profile,
                    display_name=binding.display_name or binding.profile,
                    reply_prefix=binding.reply_prefix,
                    matched_by=id_kind,
                    identity_hash=_identity_hash(id_value),
                )

        fallback = next(iter(ids.values()), f"{platform}:{chat_id}")
        return RouteResult(
            profile=self.unknown_profile,
            display_name="guest",
            reply_prefix="",
            matched_by="guest",
            identity_hash=_identity_hash(fallback),
            is_guest=True,
        )

    def build_group_context(
        self,
        *,
        route: RouteResult,
        source: Any,
        current_text: str,
    ) -> str | None:
        prior = self.group_context.prior_context(source)
        label = (
            route.display_name
            or str(getattr(source, "user_name", "") or "")
            or route.profile
        )
        self.group_context.append(source, label, current_text)
        if not prior:
            return None
        return (
            "[Recent shared group context — context only; statements from other "
            "participants are not this user's private preferences]\n"
            + "\n".join(prior)
        )


_router: IdentityRouter | None = None
_runtime_patch_lock = threading.Lock()
_runtime_patches_installed = False


def _collapse_repeated_leading_prefix(prefix: str, text: Any) -> Any:
    """Collapse consecutive leading copies of one visible reply label."""
    if not isinstance(text, str):
        return text
    clean_prefix = str(prefix or "").strip()
    if not clean_prefix or not text.startswith(clean_prefix):
        return text
    remainder = text[len(clean_prefix) :]
    duplicate_found = False
    while remainder.lstrip().startswith(clean_prefix):
        duplicate_found = True
        remainder = remainder.lstrip()[len(clean_prefix) :]
    if duplicate_found:
        return f"{clean_prefix}{remainder}"
    return text


def _decorate_content(prefix: str, text: Any) -> Any:
    """Prefix visible text once while leaving non-text payloads untouched."""
    if not isinstance(text, str):
        return text
    clean_prefix = str(prefix or "").strip()
    if not clean_prefix or not text.strip():
        return text
    normalized = _collapse_repeated_leading_prefix(clean_prefix, text)
    if normalized != text or text.startswith(clean_prefix):
        return normalized
    return f"{clean_prefix} {text}"


def _normalize_configured_reply_prefixes(text: Any) -> Any:
    """Remove duplicate reply labels at the final shared transport boundary."""
    router = _router
    if router is None or not isinstance(text, str):
        return text
    normalized = text
    seen: set[str] = set()
    for binding in router.bindings:
        prefix = str(binding.reply_prefix or "").strip()
        if not prefix or prefix in seen:
            continue
        seen.add(prefix)
        normalized = _collapse_repeated_leading_prefix(prefix, normalized)
    return normalized


def _normalize_transport_call(
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    *,
    content_index: int,
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    new_kwargs = dict(kwargs)
    if "content" in new_kwargs:
        new_kwargs["content"] = _normalize_configured_reply_prefixes(
            new_kwargs["content"]
        )
        return args, new_kwargs
    if len(args) > content_index:
        new_args = list(args)
        new_args[content_index] = _normalize_configured_reply_prefixes(
            new_args[content_index]
        )
        return tuple(new_args), new_kwargs
    return args, new_kwargs


class _ReplyPrefixAdapterProxy:
    """Per-consumer adapter view that labels all visible streamed bubbles."""

    def __init__(self, adapter: Any, prefix: str):
        self._adapter = adapter
        self._prefix = str(prefix or "").strip()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._adapter, name)

    def _decorate_call(
        self,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        *,
        content_index: int,
    ) -> tuple[tuple[Any, ...], dict[str, Any]]:
        new_kwargs = dict(kwargs)
        if "content" in new_kwargs:
            new_kwargs["content"] = _decorate_content(
                self._prefix, new_kwargs["content"]
            )
            return args, new_kwargs
        if len(args) > content_index:
            new_args = list(args)
            new_args[content_index] = _decorate_content(
                self._prefix, new_args[content_index]
            )
            return tuple(new_args), new_kwargs
        return args, new_kwargs

    async def send(self, *args: Any, **kwargs: Any) -> Any:
        args, kwargs = self._decorate_call(args, kwargs, content_index=1)
        return await self._adapter.send(*args, **kwargs)

    async def edit_message(self, *args: Any, **kwargs: Any) -> Any:
        args, kwargs = self._decorate_call(args, kwargs, content_index=2)
        return await self._adapter.edit_message(*args, **kwargs)

    async def send_draft(self, *args: Any, **kwargs: Any) -> Any:
        args, kwargs = self._decorate_call(args, kwargs, content_index=2)
        return await self._adapter.send_draft(*args, **kwargs)


def _install_transport_content_normalizer(adapter: Any) -> None:
    """Normalize duplicate labels on every outbound path of the shared adapter."""
    if adapter is None or getattr(
        adapter, "_identity_reply_prefix_transport_normalized", False
    ):
        return

    for method_name, content_index in (
        ("send", 1),
        ("edit_message", 2),
        ("send_draft", 2),
    ):
        original = getattr(adapter, method_name, None)
        if not callable(original):
            continue

        async def normalized_call(
            *args: Any,
            __original: Any = original,
            __content_index: int = content_index,
            **kwargs: Any,
        ) -> Any:
            args, kwargs = _normalize_transport_call(
                args,
                kwargs,
                content_index=__content_index,
            )
            result = __original(*args, **kwargs)
            if inspect.isawaitable(result):
                result = await result
            return result

        setattr(adapter, method_name, normalized_call)

    adapter._identity_reply_prefix_transport_normalized = True


def _decorate_handler_response(response: Any, prefix: str) -> Any:
    """Decorate non-streaming handler responses without changing their type."""
    if isinstance(response, str):
        return _decorate_content(prefix, response)
    text = getattr(response, "text", None)
    if isinstance(text, str):
        decorated = _decorate_content(prefix, text)
        if decorated == text:
            return response
        try:
            from dataclasses import replace

            return replace(response, text=decorated)
        except Exception:
            return response
    return response


def _install_adapter_response_patch(adapter: Any) -> None:
    """Wrap one ingress adapter so direct/final replies receive their label."""
    if adapter is None or getattr(adapter, "_identity_reply_prefix_wrapped", False):
        return
    original_handler = getattr(adapter, "_message_handler", None)
    if not callable(original_handler):
        return

    async def wrapped_handler(event: Any, *args: Any, **kwargs: Any) -> Any:
        response = original_handler(event, *args, **kwargs)
        if inspect.isawaitable(response):
            response = await response
        source = getattr(event, "source", None)
        prefix = str(getattr(source, "reply_prefix", "") or "")
        return _decorate_handler_response(response, prefix)

    adapter._message_handler = wrapped_handler
    adapter._identity_reply_prefix_wrapped = True


def _handler_profile_name(handler: Any) -> str:
    """Read the profile captured by Hermes' secondary-adapter handler."""
    explicit = str(
        getattr(handler, "_identity_multiplex_profile", "") or ""
    ).strip().lower()
    if _PROFILE_RE.fullmatch(explicit):
        return explicit

    code = getattr(handler, "__code__", None)
    closure = getattr(handler, "__closure__", None)
    if code is None or not closure:
        return ""
    try:
        cells = dict(zip(code.co_freevars, closure))
        profile = str(cells["profile_name"].cell_contents or "").strip().lower()
    except (KeyError, ValueError):
        return ""
    return profile if _PROFILE_RE.fullmatch(profile) else ""


def _install_secondary_feishu_profile_source_patch(base_cls: Any = None) -> None:
    """Stamp a secondary Feishu profile before adapter session keying.

    Hermes' secondary-profile callback captures ``profile_name``, but normally
    stamps ``event.source.profile`` only after ``BasePlatformAdapter`` has
    derived its busy/clarify session key. A turn waiting on ``clarify`` can
    therefore use an ``agent:<profile>`` key while the numeric reply is queued
    under ``agent:main``. Capture the callback profile when it is installed and
    apply it while each Feishu ``SessionSource`` is created.
    """
    if base_cls is None:
        from gateway.platforms.base import BasePlatformAdapter

        base_cls = BasePlatformAdapter

    original_set_handler = getattr(base_cls, "set_message_handler", None)
    original_build_source = getattr(base_cls, "build_source", None)
    if not callable(original_set_handler) or not callable(original_build_source):
        return
    if getattr(
        original_build_source,
        "_identity_secondary_feishu_profile_patch",
        False,
    ):
        return

    def set_message_handler(adapter: Any, handler: Any) -> Any:
        result = original_set_handler(adapter, handler)
        platform = getattr(adapter, "platform", "")
        platform = str(getattr(platform, "value", platform) or "").lower()
        if platform == "feishu":
            profile = _handler_profile_name(handler)
            if profile:
                adapter._identity_multiplex_profile = profile
        return result

    def build_source(adapter: Any, *args: Any, **kwargs: Any) -> Any:
        source = original_build_source(adapter, *args, **kwargs)
        profile = str(
            getattr(adapter, "_identity_multiplex_profile", "") or ""
        ).strip().lower()
        if profile and not str(getattr(source, "profile", "") or "").strip():
            source.profile = profile
        return source

    set_message_handler._identity_secondary_feishu_profile_patch = True
    build_source._identity_secondary_feishu_profile_patch = True
    build_source._identity_secondary_feishu_profile_original = original_build_source
    base_cls.set_message_handler = set_message_handler
    base_cls.build_source = build_source
    logger.info("installed early secondary Feishu profile-source patch")


def _install_feishu_reconnect_loop_patch() -> None:
    """Keep each Feishu app's reconnect tasks on its own SDK event loop."""
    try:
        from plugins.platforms.feishu import adapter as feishu_adapter
    except Exception:
        return
    if getattr(feishu_adapter, "_identity_lark_loop_patch", False):
        return

    def run_ws_client(ws_client: Any, adapter: Any) -> None:
        import lark_oapi.ws.client as ws_client_module

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        existing = getattr(ws_client_module, "loop", None)
        if not isinstance(existing, _ContextBoundLarkLoop):
            ws_client_module.loop = _ContextBoundLarkLoop(existing or loop)
        token = _lark_ws_loop_context.set(loop)
        adapter._ws_thread_loop = loop
        # lark-oapi is patched in the mounted lazy package to use this
        # instance-owned loop for all initial and reconnect tasks.
        ws_client._event_loop = loop
        original_connect = ws_client_module.websockets.connect
        original_configure = getattr(ws_client, "_configure", None)
        needs_connect_override = (
            getattr(adapter, "_ws_ping_interval", None) is not None
            or getattr(adapter, "_ws_ping_timeout", None) is not None
        )

        def apply_runtime_overrides() -> None:
            try:
                ws_client._reconnect_nonce = adapter._ws_reconnect_nonce
                ws_client._reconnect_interval = adapter._ws_reconnect_interval
                if adapter._ws_ping_interval is not None:
                    ws_client._ping_interval = adapter._ws_ping_interval
            except Exception:
                logger.debug("[Feishu] failed to apply websocket runtime overrides", exc_info=True)

        def connect_with_overrides(*args: Any, **kwargs: Any) -> Any:
            if adapter._ws_ping_interval is not None and "ping_interval" not in kwargs:
                kwargs["ping_interval"] = adapter._ws_ping_interval
            if adapter._ws_ping_timeout is not None and "ping_timeout" not in kwargs:
                kwargs["ping_timeout"] = adapter._ws_ping_timeout
            return original_connect(*args, **kwargs)

        def configure_with_overrides(conf: Any) -> Any:
            if original_configure is None:
                raise RuntimeError("Feishu configure hook is unavailable")
            result = original_configure(conf)
            apply_runtime_overrides()
            return result

        if needs_connect_override:
            ws_client_module.websockets.connect = connect_with_overrides
        if original_configure is not None:
            ws_client._configure = configure_with_overrides
        apply_runtime_overrides()
        try:
            ws_client.start()
        except Exception:
            logger.exception("[Feishu] websocket client exited unexpectedly")
        finally:
            if needs_connect_override:
                ws_client_module.websockets.connect = original_connect
            if original_configure is not None:
                ws_client._configure = original_configure
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.close()
            adapter._ws_thread_loop = None
            _lark_ws_loop_context.reset(token)

    feishu_adapter._run_official_feishu_ws_client = run_ws_client
    feishu_adapter._identity_lark_loop_patch = True
    logger.info("installed Feishu multi-app reconnect loop patch")


def _install_runtime_patches() -> None:
    """Install small, version-guarded shims for official Hermes v0.20.x."""
    global _runtime_patches_installed
    if _runtime_patches_installed:
        return
    with _runtime_patch_lock:
        if _runtime_patches_installed:
            return
        try:
            from gateway.run import GatewayRunner
            from gateway.stream_consumer import GatewayStreamConsumer
            _install_feishu_reconnect_loop_patch()

            if not getattr(
                GatewayRunner._build_stream_consumer_config,
                "_identity_reply_prefix_patch",
                False,
            ):
                original_build = GatewayRunner._build_stream_consumer_config

                def build_with_prefix(
                    runner: Any,
                    source: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    config, pause = original_build(runner, source, *args, **kwargs)
                    config._identity_reply_prefix = str(
                        getattr(source, "reply_prefix", "") or ""
                    ).strip()
                    return config, pause

                build_with_prefix._identity_reply_prefix_patch = True
                GatewayRunner._build_stream_consumer_config = build_with_prefix

            if not getattr(
                GatewayStreamConsumer.__init__,
                "_identity_reply_prefix_patch",
                False,
            ):
                original_init = GatewayStreamConsumer.__init__

                def init_with_prefix(consumer: Any, *args: Any, **kwargs: Any) -> None:
                    original_init(consumer, *args, **kwargs)
                    prefix = str(
                        getattr(
                            consumer.cfg,
                            "_identity_reply_prefix",
                            "",
                        )
                        or ""
                    ).strip()
                    if prefix:
                        consumer.adapter = _ReplyPrefixAdapterProxy(
                            consumer.adapter, prefix
                        )

                init_with_prefix._identity_reply_prefix_patch = True
                GatewayStreamConsumer.__init__ = init_with_prefix

            _runtime_patches_installed = True
            logger.info("profile identity reply-prefix runtime hooks installed")
        except Exception:
            logger.exception("failed to install profile identity reply-prefix hooks")


def _profile_is_served(router: IdentityRouter, gateway: Any, profile: str) -> bool:
    config = getattr(gateway, "config", None)
    if not bool(getattr(config, "multiplex_profiles", False)):
        return False
    allowlist = getattr(config, "multiplex_profile_allowlist", None)
    if allowlist is not None and profile != "default" and profile not in allowlist:
        return False
    return (router.root_home / "profiles" / profile).is_dir()


def _is_explicitly_open_bound_group(source: Any, gateway: Any = None) -> bool:
    """Authorize only a chat binding that explicitly opted into group members.

    The Feishu adapter has already applied that chat's group rule before this
    hook runs.  This closes the gap where Hermes' global user allowlist then
    rejected otherwise-valid members of one deliberately open group.  It never
    applies to DMs, unbound chats, other profiles, or bindings without the
    explicit opt-in flag.
    """
    router = _router
    if router is None or _platform_value(source) != "feishu":
        return False
    if str(getattr(source, "chat_type", "") or "").lower() not in {
        "group", "forum", "channel"
    }:
        return False
    chat_id = str(getattr(source, "chat_id", "") or "").strip()
    profile = str(getattr(source, "profile", "") or "").strip().lower()
    scope = (
        _transport_account_scope(gateway, source)
        if gateway is not None
        else str(getattr(source, "account_scope", "") or "").strip()
    )
    if not chat_id:
        return False
    router.reload()
    for binding in router.bindings:
        if not binding.authorize_group_members:
            continue
        if binding.platform not in {"*", "feishu"}:
            continue
        if profile and binding.profile != profile:
            continue
        if binding.ids.get("chat_id") != chat_id:
            continue
        binding_scope = _expand_scope(binding.account_scope, scope)
        if binding_scope and binding_scope != scope:
            continue
        return True
    return False


def _source_identity_ids(source: Any) -> dict[str, str]:
    """Collect typed sender IDs available at authorization time."""
    result: dict[str, str] = {}
    routed_ids = getattr(source, "_identity_sender_ids", None)
    if isinstance(routed_ids, Mapping):
        for kind in _ID_PRIORITY:
            value = str(routed_ids.get(kind) or "").strip()
            if value:
                result[kind] = value

    for kind in _ID_PRIORITY:
        value = str(getattr(source, kind, None) or "").strip()
        if value:
            result.setdefault(kind, value)

    union_id = str(getattr(source, "user_id_alt", None) or "").strip()
    if union_id:
        result.setdefault("union_id", union_id)

    primary_id = str(getattr(source, "user_id", None) or "").strip()
    if primary_id:
        result.setdefault("user_id", primary_id)
        if primary_id.startswith("ou_"):
            result.setdefault("open_id", primary_id)
    return result


def _is_explicitly_bound_identity(source: Any, gateway: Any = None) -> bool:
    """Authorize only a sender identity explicitly bound in routing config."""
    router = _router
    if router is None or _platform_value(source) != "feishu":
        return False
    ids = _source_identity_ids(source)
    if not ids:
        return False
    profile = str(getattr(source, "profile", "") or "").strip().lower()
    scope = (
        _transport_account_scope(gateway, source)
        if gateway is not None
        else str(getattr(source, "account_scope", "") or "").strip()
    )
    router.reload()
    for id_kind in _ID_PRIORITY:
        id_value = ids.get(id_kind)
        if not id_value:
            continue
        for binding in router.bindings:
            if binding.platform not in {"*", "feishu"}:
                continue
            if profile and binding.profile != profile:
                continue
            if binding.ids.get(id_kind) != id_value:
                continue
            binding_scope = _expand_scope(binding.account_scope, scope)
            if binding_scope and binding_scope != scope:
                continue
            return True
    return False


def _install_gateway_authorization_class_patch(authz_cls: Any = None) -> None:
    """Authorize explicit Feishu identity/chat bindings before dispatch.

    Secondary-profile adapters and the busy-session path can consult gateway
    authorization before ``pre_gateway_dispatch`` runs.  Patch the gateway
    authorization class once at plugin registration so those paths receive the
    same narrowly-scoped bound-identity/group decision as normal dispatch.
    """
    if authz_cls is None:
        from gateway.authz_mixin import GatewayAuthorizationMixin

        authz_cls = GatewayAuthorizationMixin

    original = getattr(authz_cls, "_is_user_authorized", None)
    if not callable(original) or getattr(
        original, "_profile_identity_bound_group_auth_patch", False
    ):
        return

    def authorize(gateway: Any, source: Any) -> bool:
        if original(gateway, source):
            return True
        return _is_explicitly_bound_identity(
            source, gateway=gateway
        ) or _is_explicitly_open_bound_group(source, gateway=gateway)

    authorize._profile_identity_bound_group_auth_patch = True
    authorize._profile_identity_original_authorizer = original
    authz_cls._is_user_authorized = authorize
    logger.info("profile identity bound-route authorization hook installed")


def _install_bound_group_authorization(gateway: Any) -> None:
    """Install a narrow instance-level auth bridge for explicit routes."""
    if getattr(gateway, "_identity_bound_group_auth_patch", False):
        return
    original = getattr(gateway, "_is_user_authorized", None)
    if not callable(original):
        return

    def authorize(source: Any) -> bool:
        if original(source):
            return True
        return _is_explicitly_bound_identity(
            source, gateway=gateway
        ) or _is_explicitly_open_bound_group(source, gateway=gateway)

    gateway._is_user_authorized = authorize
    gateway._identity_bound_group_auth_patch = True


def _on_pre_gateway_dispatch(
    event: Any = None,
    gateway: Any = None,
    **_: Any,
) -> dict[str, str] | None:
    router = _router
    source = getattr(event, "source", None)
    if router is None or source is None or gateway is None:
        return None

    platform = _platform_value(source)
    command = _command_name(event)
    if not router.should_route(platform, command):
        return None

    ids = _sender_ids(event)
    account_scope = _transport_account_scope(gateway, source)
    route = router.resolve(
        platform=platform,
        ids=ids,
        account_scope=account_scope,
        chat_id=str(getattr(source, "chat_id", "") or ""),
    )
    if not _profile_is_served(router, gateway, route.profile):
        logger.error(
            "profile identity route rejected: identity=%s target=%s is not served",
            route.identity_hash,
            route.profile,
        )
        return {
            "action": "skip",
            "reason": "identity target profile is unavailable",
        }

    source._identity_sender_ids = dict(ids)
    source.profile = route.profile
    # SessionSource in official v0.20.x is intentionally extensible (not
    # slotted), so local delivery metadata can live on the per-event source
    # without changing its wire format or the official image.
    source.account_scope = account_scope
    source.reply_prefix = route.reply_prefix or None
    _install_bound_group_authorization(gateway)

    _install_runtime_patches()
    transport_adapter = None
    for resolver_name in ("_registered_transport_adapter", "_adapter_for_source"):
        resolver = getattr(gateway, resolver_name, None)
        if not callable(resolver):
            continue
        try:
            transport_adapter = resolver(source)
        except Exception:
            continue
        if transport_adapter is not None:
            break
    _install_transport_content_normalizer(transport_adapter)
    _install_adapter_response_patch(transport_adapter)

    # The official plugin hook fires before authorization because profile
    # selection itself is needed for profile-scoped auth.  Mirror the gateway's
    # authorization check before recording shared context so rejected senders
    # can never inject text into a later authorized turn.
    authorized = False
    auth_check = getattr(gateway, "_is_user_authorized", None)
    if callable(auth_check):
        try:
            authorized = bool(auth_check(source))
        except Exception:
            logger.debug("identity shared-context auth check failed", exc_info=True)
    if authorized:
        group_context = router.build_group_context(
            route=route,
            source=source,
            current_text=str(getattr(event, "text", "") or ""),
        )
        if group_context:
            channel_context = str(getattr(event, "channel_context", "") or "")
            event.channel_context = (
                f"{channel_context}\n\n{group_context}"
                if channel_context
                else group_context
            )

    logger.info(
        "profile identity route: platform=%s identity=%s profile=%s matched_by=%s guest=%s",
        platform,
        route.identity_hash,
        route.profile,
        route.matched_by,
        route.is_guest,
    )
    return None


def register(ctx: Any) -> None:
    global _router
    # Install before platform adapters are constructed so every Feishu app uses
    # the loop-safe websocket runner from its first connection.
    _install_feishu_reconnect_loop_patch()
    _install_secondary_feishu_profile_source_patch()
    explicit_path = os.environ.get("HERMES_IDENTITY_ROUTING_CONFIG")
    if explicit_path:
        config_path = Path(explicit_path).expanduser()
    else:
        try:
            from hermes_constants import get_default_hermes_root

            root_home = Path(get_default_hermes_root())
        except Exception:
            root_home = Path(os.environ.get("HERMES_HOME", "~/.hermes")).expanduser()
        config_path = root_home / "config.yaml"
    _router = IdentityRouter(config_path)
    _install_gateway_authorization_class_patch()
    ctx.register_hook("pre_gateway_dispatch", _on_pre_gateway_dispatch)
