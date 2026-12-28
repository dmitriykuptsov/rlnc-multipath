"""Use two real loopback paths with OS-assigned ports, independent of lab addresses."""

import copy
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from src.client import client
from src.server import server

LOCAL = "127.0.0.1"


@contextmanager
def loopback(mode, total, packet_size=1000):
    tx = copy.deepcopy(client.config)
    rx = copy.deepcopy(server.config)
    for settings in (tx, rx):
        settings["experiment"].update(type=mode, number_of_packets=total, packet_size=packet_size)
        settings["general"].update(bw_probe_interval_s=0.1, startup_timeout_s=3, idle_timeout_s=1)
        for path in settings["network"].values():
            path.update(source=LOCAL, source_port=0, destination=LOCAL, destination_port=0)
        for endpoint in settings["data-plane"].values():
            endpoint.update(ip=LOCAL, port=0)
    with server.listen(rx) as (controls, data):
        for name in controls:
            tx["network"][name]["destination_port"] = controls[name].getsockname()[1]
            tx["data-plane"][name]["port"] = data[name].getsockname()[1]
        yield tx, rx, controls, data


class LoopbackTests(unittest.TestCase):
    def transfer(self, mode, total, missing_path=False):
        source = {}
        delivered = {}

        def payload(size):
            sequence = len(source) + 1
            source[sequence] = sequence.to_bytes(4, "big") + bytes(range(249)) * 4
            self.assertEqual(len(source[sequence]), size)
            return source[sequence]

        with loopback(mode, total) as (tx, rx, controls, data), ThreadPoolExecutor(1) as executor:
            if missing_path:
                # The second control socket is bound but never serviced.
                controls = {"path1": controls["path1"]}
            received = executor.submit(server.receive, rx, controls, data, delivered.__setitem__)
            sent = client.run(tx, payload)
            result = received.result(timeout=10)

        self.assertTrue(result.complete)
        self.assertEqual(result.delivered, total)
        self.assertEqual(len(source), total)
        self.assertEqual(delivered, source)
        self.assertGreater(sent["path1"], 0)
        if missing_path:
            self.assertEqual(sent["path2"], 0)
        else:
            self.assertGreater(sent["path2"], 0)
        self.assertFalse(result.pending)
        return sum(sent.values())

    def test_coded_both_paths_and_short_tail(self):
        self.assertEqual(self.transfer("RLNC", 1000), 333 * 5 + 2)

    def test_uncoded_both_paths(self):
        self.assertEqual(self.transfer("uncoded", 1000), 1000)

    def test_one_unresponsive_path(self):
        self.assertEqual(self.transfer("RLNC", 8, missing_path=True), 14)

    def test_no_feedback_times_out_without_sending_data(self):
        with loopback("uncoded", 3) as (tx, _, _, data):
            tx["general"]["startup_timeout_s"] = 0.05
            with self.assertRaisesRegex(TimeoutError, "no bandwidth feedback"):
                client.run(tx)
            for sock in data.values():
                sock.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    sock.recvfrom(2048)

    def test_incomplete_transfer_returns_partial_result(self):
        with loopback("uncoded", 3, 4) as (_, rx, controls, data):
            rx["general"]["idle_timeout_s"] = 0.05
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for seq in (3, 1, 1):
                    sender.sendto(client.regular_packet(seq, b"test"), data["path1"].getsockname())
            with self.assertLogs(level="WARNING"):
                result = server.receive(rx, controls, data)
        self.assertFalse(result.complete)
        self.assertEqual(result.delivered, 2)
