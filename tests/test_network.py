import unittest
from unittest.mock import Mock, patch

from src.client import client
from src.common import probes
from src.common.config import experiment_settings, is_coded, validate
from src.packets import packets
from src.server import server


class SettingsTests(unittest.TestCase):
    def test_shared_defaults_and_legacy_mode(self):
        for section in ("encoder", "general", "experiment"):
            self.assertEqual(client.config[section], server.config[section])
            self.assertIsNot(client.config[section], server.config[section])
        settings = experiment_settings()
        settings["experiment"]["type"] = "RNLC"
        self.assertTrue(is_coded(settings))
        validate(settings)
        settings["experiment"]["type"] = "typo"
        with self.assertRaises(ValueError):
            validate(settings)

    def test_invalid_experiments_rejected_before_opening_sockets(self):
        for name, field, value in (
            ("general", "buffer_size", 1400),
            ("general", "bw_probe_train_size", 1),
            ("general", "idle_timeout_s", 0),
            ("experiment", "packet_size", 2048),
            ("encoder", "coded_packets_size", 2),
            ("encoder", "GF", 2),
        ):
            settings = experiment_settings()
            settings[name][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(settings)


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.general = experiment_settings()["general"]
        self.general.update(bw_probe_size_bytes=988, bw_probe_train_size=4)
        self.train = probes.ProbeTrain(self.general)
        self.probe = probes.probe(1, 988)

    def test_rate_counts_intervals_and_wire_bytes(self):
        self.assertEqual(len(self.probe), 1000)
        for i in range(3):
            self.assertIsNone(self.train.record(self.probe, i * 0.001))
        ack = self.train.record(self.probe, 0.003)
        self.assertEqual(probes.measurement(ack, self.general), (8_000_000, 0))
        self.assertIsNone(self.train.record(self.probe, 0.004))

    def test_loss_measurement_at_next_train(self):
        for i in range(3):
            self.train.record(self.probe, i * 0.001)
        ack = self.train.record(probes.probe(2, 988), 1)
        self.assertEqual(probes.measurement(ack, self.general), (8_000_000, 0.25))
        self.assertIsNone(self.train.record(self.probe, 1.1))
        self.assertEqual(self.train.count, 1)

    def test_truncation_and_zero_duration_are_ignored(self):
        self.assertIsNone(self.train.record(self.probe[:-1], 1))
        ack = packets.TputProbeACK()
        ack.set_type(packets.TPUT_ACK_TYPE)
        ack.set_pps(4)
        self.assertIsNone(probes.measurement(ack.to_bytes(), self.general))
        self.assertIsNone(probes.measurement(b"", self.general))


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        self.fast = client.Route("fast", Mock(), Mock(), (), ("127.0.0.1", 1), bps=16_000)
        self.slow = client.Route("slow", Mock(), Mock(), (), ("127.0.0.1", 2), bps=8_000)
        self.routes = [self.fast, self.slow]

    @patch("src.client.client.time.sleep")
    def test_bits_per_second_and_weighted_scheduling(self, sleep):
        self.assertEqual(client.choose_route(self.routes, 1000), (self.fast, 0.5))
        for _ in range(6):
            client.send_datagram(self.routes, bytes(1000))
        self.assertEqual((self.fast.sent, self.slow.sent), (4, 2))
        self.assertEqual((self.fast.finish, self.slow.finish), (2, 2))
        self.slow.data.sendto.assert_called_with(bytes(1000), self.slow.data_address)
        sleep.assert_called()

    def test_unusable_path_is_excluded(self):
        self.fast.bps = 0
        self.assertEqual(client.choose_route(self.routes, 1000), (self.slow, 1))
        self.slow.bps = 0
        with self.assertRaises(TimeoutError):
            client.choose_route(self.routes, 1000)

    def test_failed_send_uses_other_path(self):
        self.fast.data.sendto.side_effect = OSError("unreachable")
        with self.assertLogs(level="WARNING"):
            client.send_datagram(self.routes, b"payload")
        self.assertEqual((self.fast.sent, self.slow.sent), (0, 1))
        self.slow.data.sendto.assert_called_once_with(b"payload", self.slow.data_address)

    def test_adaptive_redundancy_respects_configured_limit(self):
        encoder = experiment_settings()["encoder"]
        self.assertEqual(client.coded_count(encoder, 3, self.routes), 5)
        self.assertEqual(client.coded_count(encoder, 1, self.routes), 2)
        encoder["adaptive_redundancy"] = True
        self.assertEqual(client.coded_count(encoder, 3, self.routes), 3)
        self.fast.loss = 0.25
        self.assertEqual(client.coded_count(encoder, 3, self.routes), 4)
        self.fast.loss = 0.95
        self.assertEqual(client.coded_count(encoder, 3, self.routes), 5)
