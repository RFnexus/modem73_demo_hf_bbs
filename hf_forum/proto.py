import hashlib
import json
import struct
import threading
from typing import NamedTuple

import zstandard

VER = 0
REQ, RSP, ACK, NAK = 0, 1, 2, 3
TYPE_NAMES = {REQ: "REQ", RSP: "RSP", ACK: "ACK", NAK: "NAK"}
F_RAW = 0x04

HDR = struct.Struct(">BHHBBB")
HDR_LEN = HDR.size
MAX_BODY = 1 << 20

_DICT = (
    b'{"c":"list","p":0,"a":""}{"c":"thread","i":1,"p":0}{"c":"info"}'
    b'{"c":"post","s":"","b":"","a":""}{"c":"reply","i":1,"b":"","a":""}'
    b'{"ok":true,"err":"","page":0,"pages":1,"n":0,"name":""}'
    b'{"threads":[{"i":1,"s":"","a":"","t":0,"n":0}]}'
    b'{"posts":[{"a":"","t":0,"b":""}],"s":"","i":1}'
)
_dict = zstandard.ZstdCompressionDict(_DICT, dict_type=zstandard.DICT_TYPE_RAWCONTENT)
_cc = zstandard.ZstdCompressor(level=19, dict_data=_dict, write_content_size=False)
_dc = zstandard.ZstdDecompressor(dict_data=_dict)
_zlock = threading.Lock()


class Frame(NamedTuple):
    typ: int
    src: int
    dst: int
    conv: int
    seg: int
    total: int
    raw: bool
    body: bytes


def station_id(call):
    digest = hashlib.blake2s(call.strip().upper().encode(), digest_size=2).digest()
    return struct.unpack(">H", digest)[0]


def pack(typ, src, dst, conv, seg=0, total=1, body=b"", raw=False):
    flags = (VER << 6) | (typ << 3) | (F_RAW if raw else 0)
    return HDR.pack(flags, src, dst, conv, seg, total) + body


def unpack(data):
    if len(data) < HDR_LEN:
        return None
    flags, src, dst, conv, seg, total = HDR.unpack_from(data)
    if flags >> 6 != VER or total == 0 or seg >= total:
        return None
    return Frame((flags >> 3) & 7, src, dst, conv, seg, total,
                 bool(flags & F_RAW), data[HDR_LEN:])


def encode(obj):
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
    with _zlock:
        comp = _cc.compress(raw)
    return (raw, True) if len(comp) >= len(raw) else (comp, False)


def decode_sized(body, raw):
    if raw:
        return json.loads(body), len(body)
    with _zlock:
        plain = _dc.decompress(body, max_output_size=MAX_BODY)
    return json.loads(plain), len(plain)


def decode(body, raw):
    return decode_sized(body, raw)[0]


def segment(body, mtu):
    n = max(1, mtu - HDR_LEN)
    return [body[i:i + n] for i in range(0, len(body), n)] or [b""]


def missing_mask(have, total):
    mask = bytearray((total + 7) // 8)
    for i in range(total):
        if i not in have:
            mask[i >> 3] |= 1 << (i & 7)
    return bytes(mask)


def mask_indices(mask, total):
    return [i for i in range(total)
            if (i >> 3) < len(mask) and (mask[i >> 3] >> (i & 7)) & 1]
