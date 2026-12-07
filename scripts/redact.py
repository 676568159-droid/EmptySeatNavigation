"""输出脱敏工具：避免把 RTSP 账号密码打印到终端或日志。"""

from __future__ import annotations


def mask_source(value: object) -> str:
    """把 ``scheme://user:pass@host/...`` 中的凭据替换成 ``***``。

    非 URL 或本来就没有用户信息的值原样返回。
    """
    text = str(value)
    if "://" not in text:
        return text
    scheme, sep, rest = text.partition("://")
    authority, slash, tail = rest.partition("/")
    if "@" not in authority:
        return text
    host = authority.rsplit("@", 1)[1]
    return f"{scheme}{sep}***@{host}{slash}{tail}"
