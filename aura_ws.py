"""aura_ws.py - tiny dependency-free WebSocket client (RFC 6455): ws:// and wss://, text/binary, ping/pong, fragments, close."""
import base64
import hashlib
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlparse

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WSError(Exception):
    pass


class WSClient:
    def __init__(self, url, headers=None, timeout=8.0):
        u = urlparse(url)
        tls = u.scheme == "wss"
        host, port = u.hostname, u.port or (443 if tls else 80)
        raw = socket.create_connection((host, port), timeout=timeout)
        raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if tls else raw
        self._lock = threading.Lock()
        self.closed = False
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        req = ["GET %s HTTP/1.1" % path, "Host: %s" % u.netloc, "Upgrade: websocket", "Connection: Upgrade",
               "Sec-WebSocket-Key: %s" % key, "Sec-WebSocket-Version: 13"]
        req += ["%s: %s" % kv for kv in (headers or {}).items()]
        self.sock.sendall(("\r\n".join(req) + "\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WSError("connection closed during handshake")
            head += chunk
            if len(head) > 65536:
                raise WSError("handshake too long")
        head, _, self._rest = head.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status = lines[0].split(" ", 2)
        if len(status) < 2 or status[1] != "101":
            raise WSError("handshake refused: %s" % lines[0])
        hdr = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
        want = base64.b64encode(hashlib.sha1((key + _GUID).encode()).digest()).decode()
        if hdr.get("sec-websocket-accept") != want:
            raise WSError("bad Sec-WebSocket-Accept")
        self.sock.settimeout(None)

    # ---------------------------------------------------------------- sending
    def _send(self, opcode, payload=b""):
        n = len(payload)
        hdr = bytearray([0x80 | opcode])
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        hdr += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload)) if n < 4096 else _mask_big(payload, mask)
        with self._lock:
            self.sock.sendall(bytes(hdr) + masked)

    def send_binary(self, data):
        self._send(0x2, data)

    def send_text(self, text):
        self._send(0x1, text.encode("utf-8"))

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                self._send(0x8, b"\x03\xe8")
            except Exception:
                pass
            try:
                self.sock.close()
            except Exception:
                pass

    # ---------------------------------------------------------------- receiving
    def _read(self, n):
        buf = self._rest[:n]
        self._rest = self._rest[n:]
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise WSError("connection closed")
            buf += chunk
        return buf

    def recv(self, timeout=None):
        """-> (opcode, payload) for a complete text/binary message, or None on timeout. Raises WSError when closed."""
        self.sock.settimeout(timeout)
        msg, op0 = b"", None
        try:
            while True:
                b0, b1 = self._read(2)
                fin, op, ln = b0 & 0x80, b0 & 0x0F, b1 & 0x7F
                if ln == 126:
                    ln = struct.unpack("!H", self._read(2))[0]
                elif ln == 127:
                    ln = struct.unpack("!Q", self._read(8))[0]
                mask = self._read(4) if b1 & 0x80 else None
                data = self._read(ln) if ln else b""
                if mask:
                    data = _mask_big(data, mask)
                if op == 0x9:
                    self._send(0xA, data)
                    continue
                if op == 0xA:
                    continue
                if op == 0x8:
                    self.closed = True
                    raise WSError("closed by server")
                if op in (0x1, 0x2):
                    op0, msg = op, data
                else:
                    msg += data
                if fin:
                    return op0, msg
        except socket.timeout:
            return None
        except (OSError, ssl.SSLError) as e:
            raise WSError(str(e))


def _mask_big(data, mask):
    """XOR with a 4-byte mask quickly (numpy if present, else big-int trick)."""
    n = len(data)
    if not n:
        return b""
    full = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(full, "big")).to_bytes(n, "big")
