"""Newline-delimited JSON framing shared by the server and client."""

import json
import select
import socket
from typing import Any

MAX_LINE_BYTES = 4096
SEND_TIMEOUT = 1.0


class ProtocolError(Exception):
    pass


class BadMessage(ProtocolError):
    pass


class LineTooLong(ProtocolError):
    pass


class SendTimeout(ProtocolError):
    pass


class ConnectionClosed(ProtocolError):
    pass


def encode_message(message: dict[str, Any]) -> bytes:
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise BadMessage("message must be an object with a string 'type'")
    line = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(line) > MAX_LINE_BYTES:
        raise LineTooLong(f"message is {len(line)} bytes; limit is {MAX_LINE_BYTES}")
    return line + b"\n"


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
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise BadMessage("message must be an object with a string 'type'")
    return message


def recv_message(sock: socket.socket, buffer: bytearray) -> dict[str, Any] | None:
    """Return the next message, or None on EOF, preserving partial frames in buffer."""
    while True:
        newline = buffer.find(b"\n")
        if newline != -1:
            line = bytes(buffer[:newline])
            del buffer[:newline + 1]
            return decode_message(line)

        if len(buffer) > MAX_LINE_BYTES:
            raise LineTooLong(f"line exceeds {MAX_LINE_BYTES} bytes")

        chunk = sock.recv(MAX_LINE_BYTES + 1 - len(buffer))
        if not chunk:
            return None
        buffer.extend(chunk)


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
