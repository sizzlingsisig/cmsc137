import socket
import unittest
from unittest import mock

import Hernia_CJ_LE4_2_protocol as protocol


class FakeSocket:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def recv(self, size: int) -> bytes:
        if not self.chunks:
            return b""
        chunk = self.chunks[0]
        if len(chunk) <= size:
            return self.chunks.pop(0)
        self.chunks[0] = chunk[size:]
        return chunk[:size]

    def sendall(self, _data: bytes) -> None:
        pass


class ProtocolTests(unittest.TestCase):
    def test_encode_adds_one_newline_and_round_trips(self) -> None:
        message = {"type": "hello", "version": 1, "name": "Alice"}
        frame = protocol.encode_message(message)
        self.assertEqual(frame.count(b"\n"), 1)
        self.assertTrue(frame.endswith(b"\n"))
        self.assertEqual(protocol.decode_message(frame[:-1]), message)

    def test_encode_keeps_unicode(self) -> None:
        message = {"type": "hello", "name": "Zoë"}
        frame = protocol.encode_message(message)
        self.assertEqual(protocol.decode_message(frame[:-1]), message)

    def test_encode_rejects_non_object_or_missing_type(self) -> None:
        with self.assertRaises(protocol.BadMessage):
            protocol.encode_message(["hello"])
        with self.assertRaises(protocol.BadMessage):
            protocol.encode_message({"name": "Alice"})
        with self.assertRaises(protocol.BadMessage):
            protocol.encode_message({"type": 1})

    def test_decode_rejects_bad_json_and_non_objects(self) -> None:
        for line in (b"{", b"\xff", b"[]", b'{"type": 1}', b""):
            with self.subTest(line=line), self.assertRaises(protocol.BadMessage):
                protocol.decode_message(line)

    def test_decode_accepts_exactly_max_line(self) -> None:
        prefix = b'{"type":"x","pad":"'
        suffix = b'"}'
        padding = protocol.MAX_LINE_BYTES - len(prefix) - len(suffix)
        line = prefix + b"a" * padding + suffix
        self.assertEqual(len(line), protocol.MAX_LINE_BYTES)
        self.assertEqual(protocol.decode_message(line)["type"], "x")

    def test_decode_rejects_line_over_max(self) -> None:
        line = b'{"type":"x","pad":"' + b"a" * protocol.MAX_LINE_BYTES + b'"}'
        with self.assertRaises(protocol.LineTooLong):
            protocol.decode_message(line)

    def test_recv_coalesced_messages(self) -> None:
        sock = FakeSocket([b'{"type":"a"}\n{"type":"b"}\n'])
        buffer = bytearray()
        self.assertEqual(protocol.recv_message(sock, buffer), {"type": "a"})
        self.assertEqual(protocol.recv_message(sock, buffer), {"type": "b"})
        self.assertIsNone(protocol.recv_message(sock, buffer))
        self.assertEqual(buffer, bytearray())

    def test_recv_split_message(self) -> None:
        sock = FakeSocket([b'{"type":"hel', b'lo"}\n'])
        self.assertEqual(protocol.recv_message(sock, bytearray()), {"type": "hello"})

    def test_recv_split_and_coalesced_messages(self) -> None:
        sock = FakeSocket([b'{"type":"a"}\n{"type"', b':"b"}\n'])
        buffer = bytearray()
        self.assertEqual(protocol.recv_message(sock, buffer), {"type": "a"})
        self.assertEqual(protocol.recv_message(sock, buffer), {"type": "b"})

    def test_recv_rejects_oversized_line_before_parsing(self) -> None:
        sock = FakeSocket([b"x" * (protocol.MAX_LINE_BYTES + 1) + b"\n"])
        with self.assertRaises(protocol.LineTooLong):
            protocol.recv_message(sock, bytearray())

    def test_recv_rejects_oversized_partial_line(self) -> None:
        sock = FakeSocket([b"x" * (protocol.MAX_LINE_BYTES + 1)])
        with self.assertRaises(protocol.LineTooLong):
            protocol.recv_message(sock, bytearray())

    def test_send_message_writes_one_frame(self) -> None:
        left, right = socket.socketpair()
        try:
            protocol.send_message(left, {"type": "ping"})
            self.assertEqual(right.recv(1024), b'{"type":"ping"}\n')
        finally:
            left.close()
            right.close()

    def test_send_message_times_out(self) -> None:
        with mock.patch("Hernia_CJ_LE4_2_protocol.select.select", return_value=([], [], [])):
            with self.assertRaises(protocol.SendTimeout):
                protocol.send_message(FakeSocket([]), {"type": "ping"})

    def test_send_message_reports_closed_socket(self) -> None:
        sock = FakeSocket([])
        with mock.patch("Hernia_CJ_LE4_2_protocol.select.select", return_value=([], [sock], [])):
            with mock.patch.object(sock, "sendall", side_effect=BrokenPipeError):
                with self.assertRaises(protocol.ConnectionClosed):
                    protocol.send_message(sock, {"type": "ping"})
