"""Minimal read-only OnlineRequest codec, based on upstream protocol definitions."""
import socket
import ipaddress
import time

MAX_FRAME = 65536
MAX_IDS = 100


def varint(n):
    if n < 0:
        raise ValueError("negative varint")
    result = bytearray()
    while n >= 128:
        result.append((n & 127) | 128)
        n >>= 7
    return bytes(result) + bytes([n])


def field(number, value):
    return varint(number * 8 + 2) + varint(len(value)) + value


def read_varint(data, pos):
    result = 0
    for shift in range(0, 70, 7):
        if pos >= len(data):
            raise ValueError("truncated varint")
        b = data[pos]
        pos += 1
        result |= (b & 127) << shift
        if not b & 128:
            return result, pos
    raise ValueError("oversized varint")


def fields(data):
    pos = 0
    while pos < len(data):
        tag, pos = read_varint(data, pos)
        number, wire = tag >> 3, tag & 7
        if not number:
            raise ValueError("invalid field")
        if wire == 2:
            n, pos = read_varint(data, pos)
            end = pos + n
            if end > len(data):
                raise ValueError("truncated field")
            yield number, data[pos:end]
            pos = end
        elif wire == 0:
            _, pos = read_varint(data, pos)
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
            if pos > len(data):
                raise ValueError("truncated fixed field")
        else:
            raise ValueError("unsupported protobuf wire type")


def frame(payload):
    n = len(payload)
    if n > MAX_FRAME:
        raise ValueError("frame too large")
    width = next(w for w in range(1, 5) if n < 1 << (8*w-2))
    return ((n << 2) | (width-1)).to_bytes(width, "little") + payload


def exact(sock, n, deadline):
    data = bytearray()
    while len(data) < n:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("query deadline")
        sock.settimeout(remaining)
        b = sock.recv(n-len(data))
        if not b:
            raise ValueError("connection closed")
        data.extend(b)
    return bytes(data)


def response(sock, deadline):
    first = exact(sock, 1, deadline)
    width = (first[0] & 3) + 1
    n = int.from_bytes(first + exact(sock, width-1, deadline), "little") >> 2
    if not 0 < n <= MAX_FRAME:
        raise ValueError("invalid frame length")
    return exact(sock, n, deadline)


def decode_online(data, count):
    envelopes = [v for n, v in fields(data) if n == 24]
    if len(envelopes) != 1:
        raise ValueError("missing OnlineResponse")
    bitmaps = [v for n, v in fields(envelopes[0]) if n == 1]
    if len(bitmaps) != 1 or len(bitmaps[0]) != (count+7)//8:
        raise ValueError("invalid bitmap length")
    bitmap = bitmaps[0]
    return [bool(bitmap[i//8] & (1 << (7-i%8))) for i in range(count)]


def online(ids, host="127.0.0.1", port=21116, nat_port=None):
    if not ids:
        return []
    if len(ids) > MAX_IDS or any(not 0 < len(i.encode("utf-8")) <= 100 for i in ids):
        raise ValueError("invalid peer batch")
    request = field(23, field(1, b"000000000") + b"".join(field(2, i.encode()) for i in ids))
    deadline = time.monotonic() + 4
    # Only a configured local IPv4 is allowed; never accept a network target
    # supplied by the web browser. Native/host-network hbbs needs non-loopback.
    host = str(ipaddress.IPv4Address(host))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.bind((host, 0))
    nat_port = port-1 if nat_port is None else nat_port
    if not 1 <= nat_port <= 65535:
        raise ValueError("invalid NAT listener port")
    with socket.create_connection((host, nat_port), timeout=2) as sock:
        sock.settimeout(max(.001, deadline-time.monotonic()))
        sock.sendall(frame(request))
        return decode_online(response(sock, deadline), len(ids))
