# Hernia CJ — Mini Project — protocol role
"""Newline-delimited JSON framing shared by the server and client."""

import json
import select
import socket
from typing import Any

# Wire limits: one JSON line, at most 4096 bytes, sent within 1s.
MAX_LINE_BYTES = 4096
SEND_TIMEOUT = 1.0


# Base class so callers can catch every framing failure together.
class ProtocolError(Exception):
    pass


# Invalid JSON or an object without a string 'type'.
class BadMessage(ProtocolError):
    pass


# Frame exceeded the byte limit before parsing.
class LineTooLong(ProtocolError):
    pass


# Peer stayed unwritable for the whole send window.
class SendTimeout(ProtocolError):
    pass


# Socket call failed or the peer disappeared.
class ConnectionClosed(ProtocolError):
    pass


# Require an object with a string 'type' in both the send and receive paths.
def _check_message(message: Any) -> None:
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise BadMessage("message must be an object with a string 'type'")


# Build one newline-terminated frame and reject oversize output.
def encode_message(message: dict[str, Any]) -> bytes:
    _check_message(message)
    line = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(line) > MAX_LINE_BYTES:
        raise LineTooLong(f"message is {len(line)} bytes; limit is {MAX_LINE_BYTES}")
    return line + b"\n"


# Decode one frame:
# 1. Reject lines over the byte limit before parsing.
# 2. Decode UTF-8 and parse the JSON object.
# 3. Require a string 'type' field.
def decode_message(line: bytes) -> dict[str, Any]:
    if len(line) > MAX_LINE_BYTES:
        raise LineTooLong(f"line is {len(line)} bytes; limit is {MAX_LINE_BYTES}")
    try:
        text = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BadMessage("line is not valid UTF-8") from exc
    try:
        message = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadMessage(f"invalid JSON: {exc.msg}") from exc
    _check_message(message)
    return message


# Return the next complete message:
# 1. Split a buffered line at the first newline.
# 2. Read more bytes until a newline arrives.
# 3. Treat EOF as a clean close.
def recv_message(sock: socket.socket, buffer: bytearray) -> dict[str, Any] | None:
    """Return the next message, or None on EOF, preserving partial frames in buffer."""
    while True:
        newline_index = buffer.find(b"\n")
        if newline_index != -1:
            line = bytes(buffer[:newline_index])
            del buffer[:newline_index + 1]
            return decode_message(line)

        if len(buffer) > MAX_LINE_BYTES:
            raise LineTooLong(f"line exceeds {MAX_LINE_BYTES} bytes")

        chunk = sock.recv(MAX_LINE_BYTES + 1 - len(buffer))
        if not chunk:
            return None
        buffer.extend(chunk)


# Send one frame:
# 1. Wait up to 1s for the socket to become writable.
# 2. Send all bytes, mapping socket errors to ConnectionClosed.
def send_message(sock: socket.socket, message: dict[str, Any]) -> None:
    """Send one frame, raising SendTimeout if the peer stays unwritable for 1 second."""
    frame = encode_message(message)
    try:
        _, writable, _ = select.select([], [sock], [], SEND_TIMEOUT)
    except (OSError, ValueError) as exc:
        raise ConnectionClosed(str(exc)) from exc
    if not writable:
        raise SendTimeout(f"peer was not writable within {SEND_TIMEOUT:g}s")
    try:
        sock.sendall(frame)
    except OSError as exc:
        raise ConnectionClosed(str(exc)) from exc
