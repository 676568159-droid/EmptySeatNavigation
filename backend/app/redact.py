"""数据源脱敏：RTSP/HTTP 地址里的 ``user:pass`` 打码后才允许进日志或接口。

评审（PR #7 第 1 条）指出：只改 ``describe_source()`` 的返回值不够——
启动日志、``/api/metrics``、capture 的 ``lastError``（会经 ``/api/source`` 暴露）
都是**独立出口**。所以脱敏统一收在这里，所有出口复用同一份逻辑，
以后新增出口只要调用 :func:`redact_source` 就不会再漏。

约定：打码后的形态是 ``rtsp://***@host/path``，主机名与路径保留（排查要用），
用户名与密码一起抹掉；非 URL 的摄像头序号/文件路径原样返回。
"""

from __future__ import annotations

from typing import Any

_STREAM_PREFIXES = (
    "rtsp://",
    "rtmp://",
    "http://",
    "https://",
    "udp://",
    "tcp://",
    "rtp://",
)


def is_stream_source(text: str) -> bool:
    """字符串是否看起来像流地址（带协议前缀）。"""
    return text.strip().lower().startswith(_STREAM_PREFIXES)


def redact_source(source: Any) -> str:
    """返回可安全写日志/返回接口的数据源字符串。

    只在 authority（``scheme://`` 与第一个 ``/`` 之间）里存在 ``@`` 时才打码，
    因此 ``rtsp://host/path@v2`` 这种路径里带 ``@`` 的地址不会被误伤。
    """
    text = str(source).strip()
    if not is_stream_source(text):
        return text

    scheme, sep, rest = text.partition("://")
    if not sep:
        return text
    authority, slash, tail = rest.partition("/")
    if "@" not in authority:
        return text
    # 用 rsplit 而不是 split：密码里出现 @（未转义）时也能整体抹掉
    _, _, host = authority.rpartition("@")
    return f"{scheme}://***@{host}{slash}{tail}"


__all__ = ["is_stream_source", "redact_source"]
