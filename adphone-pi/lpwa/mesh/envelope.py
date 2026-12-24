"""Short application envelope used by both current and older gateways."""
from __future__ import annotations

import struct
from .station_area import PREFIX

# R2: 本文の先頭に付けるメッセージ ID の印。0xAE は UTF-8 の先頭に現れない（続きのバイト）ので、
# アプリの本文（UTF-8）や旧アプリの生テキストと取り違えない
APP_MID_MARK = 0xAE
_APP_MID = struct.Struct("!BI")


def wrap_app_mid(app_mid: int, payload: bytes) -> bytes:
    return _APP_MID.pack(APP_MID_MARK, app_mid & 0xFFFFFFFF) + payload


def unwrap_app_mid(payload: bytes) -> tuple[int | None, bytes]:
    """(メッセージ ID, 本文)。ID が付いていなければ (None, そのまま)。"""
    if len(payload) >= _APP_MID.size and payload[0] == APP_MID_MARK:
        return _APP_MID.unpack_from(payload)[1], payload[_APP_MID.size:]
    return None, payload


def payload_for_log(payload: bytes) -> str:
    _, body = unwrap_app_mid(payload)
    if body.startswith((PREFIX, b"ADZN|", b"ADMP|", b"ADMX1|", b"ADPHONE-MAP/")):
        return "[位置の共有・本文非表示]"
    return payload.decode("utf-8", errors="replace")
