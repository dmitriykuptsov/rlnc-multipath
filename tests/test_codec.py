import unittest

import numpy as np

from src.client import client
from src.common import utils
from src.common.config import experiment_settings
from src.packets import packets
from src.server.receiver import Receiver


class CodecTests(unittest.TestCase):
    def test_batch_matches_independent_columns_and_preserves_shape(self):
        coefficients = utils.gf([[1, 2, 78], [3, 43, 1], [23, 54, 102], [24, 55, 156]])
        source = utils.gf.Random((3, 257), seed=12)
        encoded = utils.code_packets(coefficients, [bytearray(row) for row in source], 3, 4, 257)
        self.assertEqual(encoded.shape, (4, 257))
        for i in (0, 1, 128, 256):
            expected = np.add.reduce(coefficients * source[:, i], axis=1)
            np.testing.assert_array_equal(encoded[:, i], expected)

        # Drop one combination, then use the remaining rows out of order.
        selected = [3, 0, 2]
        decoded = utils.decode_packets(coefficients[selected], [bytes(encoded[i]) for i in selected], 3, 257)
        self.assertEqual(decoded.shape, (3, 257))
        np.testing.assert_array_equal(decoded, source)

    def test_generated_matrix_has_decodable_prefix(self):
        for k, n in ((1, 1), (1, 5), (3, 5), (5, 10)):
            matrix = utils.get_random_GF_matrix(k, n)
            self.assertEqual(matrix.shape, (n, k))
            self.assertTrue(np.all(np.any(matrix, axis=1)))
            np.testing.assert_array_equal(utils.find_inverse_matrix(matrix[:k]) @ matrix[:k], np.eye(k))

    def test_invalid_dimensions_and_singular_matrix(self):
        with self.assertRaises(ValueError):
            utils.get_random_GF_matrix(3, 2)
        with self.assertRaises(ValueError):
            utils.code_packets([[1]], [b"ABC"], 1, 1, 4)
        with self.assertRaises(ValueError):
            utils.decode_packets([[1], [2]], [b"ab", b"cd"], 2, 2)
        with self.assertRaises(np.linalg.LinAlgError):
            utils.decode_packets([[1, 2], [2, 4]], [b"ab", b"cd"], 2, 2)


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.settings = experiment_settings()
        self.settings["experiment"].update(number_of_packets=3, packet_size=4)
        self.output = {}
        self.rx = Receiver(self.settings, self.output.__setitem__)

    def test_dependent_rows_retained_for_recovery_without_false_success(self):
        source = [b"abcd", b"efgh", b"ijkl"]
        coefficients = [[1, 2, 3], [2, 4, 6], [0, 1, 0], [0, 0, 1]]
        coded = utils.code_packets(coefficients, source, 3, 4, 4)
        datagrams = []
        for row, symbols in zip(coefficients, coded):
            packet = packets.DataPacket()
            packet.set_type(packets.DATA_PACKET_TYPE)
            packet.set_generation(1)
            packet.set_coefs(bytes(row))
            packet.set_symbols(bytes(symbols))
            datagrams.append(packet.to_bytes())

        self.assertTrue(self.rx.accept(datagrams[0]))
        self.assertFalse(self.rx.accept(datagrams[0]))
        self.rx.accept(datagrams[1])
        self.rx.accept(datagrams[2])
        self.assertEqual(self.rx.singular, 1)
        self.assertEqual(len(self.rx.pending[1]), 2)
        self.assertEqual(self.rx.delivered, 0)
        self.assertEqual(self.output, {})
        self.assertFalse(self.rx.complete)
        self.rx.accept(datagrams[3])
        self.assertTrue(self.rx.complete)
        self.assertEqual(self.output, dict(enumerate(source, 1)))
        self.assertFalse(self.rx.accept(datagrams[2]))
        self.assertEqual(self.rx.delivered, 3)
        self.assertFalse(self.rx.pending)

    def test_short_final_generation_can_finish_first(self):
        self.settings["experiment"]["number_of_packets"] = 4
        rx = Receiver(self.settings, self.output.__setitem__)
        source = [b"abcd", b"efgh", b"ijkl", b"mnop"]
        last = list(client.encode_generation(2, source[3:], 2))
        self.assertTrue(rx.accept(last[-1]))
        self.assertFalse(rx.accept(last[0]))
        self.assertEqual(self.output, {4: source[-1]})
        for datagram in reversed(list(client.encode_generation(1, source[:3], 5))[:3]):
            rx.accept(datagram)
        self.assertTrue(rx.complete)
        self.assertEqual(self.output, dict(enumerate(source, 1)))

    def test_bad_headers_wrong_mode_and_size_are_ignored(self):
        valid = next(client.encode_generation(1, [b"abcd"] * 3, 5))
        for length in range(len(valid)):
            self.assertFalse(self.rx.accept(valid[:length]))
        for invalid in (
            client.regular_packet(1, b"test"),
            next(client.encode_generation(0, [b"abcd"] * 3, 5)),
            next(client.encode_generation(2, [b"abcd"] * 3, 5)),
            next(client.encode_generation(1, [b"abcd"] * 2, 5)),
            next(client.encode_generation(1, [b"abc"] * 3, 5)),
            valid + b"junk",
        ):
            self.assertFalse(self.rx.accept(invalid))
        self.assertFalse(self.rx.pending)
        self.assertEqual(self.rx.delivered, 0)

    def test_uncoded_sequences_are_one_based_and_deduplicated(self):
        self.settings["experiment"]["type"] = "uncoded"
        rx = Receiver(self.settings, self.output.__setitem__)
        for seq in (3, 1, 1, 0, 4, 2):
            data = client.regular_packet(seq, bytes([seq]) * 4)
            packet = packets.RegularDataPacket(data)
            self.assertEqual(packet.get_type(), packets.GENERIC_DATA_PACKET_TYPE)
            self.assertEqual(packet.get_length(), len(data))
            rx.accept(data)
        self.assertEqual(rx.delivered, 3)
        self.assertEqual(self.output, {i: bytes([i]) * 4 for i in (1, 2, 3)})
