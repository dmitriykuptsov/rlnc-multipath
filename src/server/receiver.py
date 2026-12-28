"""Reassemble source packets independently of arrival order or path."""

import time

import numpy as np

from src.common import utils
from src.common.config import is_coded
from src.packets import packets


class Receiver:
    def __init__(self, config, on_packet=None):
        self.total = config["experiment"]["number_of_packets"]
        self.packet_size = config["experiment"]["packet_size"]
        self.coded = is_coded(config)
        self.generation_size = config["encoder"]["generation_size"] if self.coded else 1
        self.on_packet = on_packet
        self.pending = {}
        self.completed = set()
        self.delivered = 0
        self.decode_seconds = 0.0
        self.singular = 0

    @property
    def complete(self):
        return self.delivered == self.total

    @property
    def generation_count(self):
        return (self.total + self.generation_size - 1) // self.generation_size

    def accept(self, data):
        """Return True for a new, well-formed packet relevant to this run."""
        if not self.coded:
            if not packets.valid_header(data, packets.GENERIC_DATA_PACKET_TYPE,
                                        packets.GENERIC_DATA_PACKET_PAYLOAD_OFFSET):
                return False
            packet = packets.RegularDataPacket(data)
            seq = packet.get_sequence()
            payload = packet.get_payload()
            if not 1 <= seq <= self.total or seq in self.completed or len(payload) != self.packet_size:
                return False
            self._deliver(seq, [payload])
            return True

        if not packets.valid_header(data, packets.DATA_PACKET_TYPE, packets.DATA_PACKET_COEF_OFFSET):
            return False
        packet = packets.DataPacket(data)
        generation = packet.get_generation()
        if not 1 <= generation <= self.generation_count or generation in self.completed:
            return False
        offset = (generation - 1) * self.generation_size
        size = min(self.generation_size, self.total - offset)
        if packet.get_generation_size() != size or len(packet.get_symbols()) != self.packet_size:
            return False

        coefficients = bytes(packet.get_coefs())
        if not any(coefficients):
            return False
        rows = self.pending.setdefault(generation, {})
        if coefficients in rows:
            return False
        rows[coefficients] = bytes(packet.get_symbols())
        if len(rows) < size:
            return True

        start = time.perf_counter()
        try:
            decoded = utils.decode_packets(list(rows), list(rows.values()), size, self.packet_size)
        except np.linalg.LinAlgError:
            # Only row-reduce on a singular solve. Keep useful rows for the next arrival.
            self.singular += 1
            keys = list(rows)
            self.pending[generation] = {keys[i]: rows[keys[i]] for i in utils.independent_rows(keys)}
            return True
        finally:
            self.decode_seconds += time.perf_counter() - start

        del self.pending[generation]
        self._deliver(generation, decoded)
        return True

    def _deliver(self, generation, rows):
        if self.on_packet is not None:
            first = (generation - 1) * self.generation_size + 1
            for seq, row in enumerate(rows, first):
                self.on_packet(seq, bytes(row))
        self.completed.add(generation)
        self.delivered += len(rows)
