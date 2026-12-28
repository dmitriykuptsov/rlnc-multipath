"""Bandwidth probes and feedback shared by the two endpoints."""

from src.packets import packets


def probe(index, size):
    packet = packets.TputProbe()
    packet.set_type(packets.TPUT_PROBE_TYPE)
    packet.set_index(index)
    packet.set_payload(bytes(size))
    return packet.to_bytes()


class ProbeTrain:
    def __init__(self, general):
        self.size = general["bw_probe_train_size"]
        self.length = packets.TPUT_PAYLOAD_OFFSET + general["bw_probe_size_bytes"]
        self.index = 0
        self.count = 0

    def record(self, data, now):
        if len(data) != self.length or not packets.valid_header(data, packets.TPUT_PROBE_TYPE, self.length):
            return None
        index = packets.TputProbe(data).get_index()
        if index < self.index or index == 0:
            return None
        feedback = None
        if index != self.index:
            # A missing probe shouldn't prevent all feedback from a lossy path.
            if 2 <= self.count < self.size:
                feedback = self._ack()
            self.index = index
            self.first = now
            self.count = 0
        if self.count < self.size:
            self.count += 1
            self.last = now
            if self.count == self.size:
                feedback = self._ack()
        return feedback

    def _ack(self):
        ack = packets.TputProbeACK()
        ack.set_type(packets.TPUT_ACK_TYPE)
        ack.set_pps(self.count)
        ack.set_time_delta(max(1, round((self.last - self.first) * 1_000_000)))
        return ack.to_bytes()


def measurement(data, general):
    if len(data) != packets.TPUT_ACK_LENGTH or not packets.valid_header(
        data, packets.TPUT_ACK_TYPE, packets.TPUT_ACK_LENGTH
    ):
        return None
    ack = packets.TputProbeACK(data)
    count = ack.get_pps()
    elapsed = ack.get_time_delta()
    total = general["bw_probe_train_size"]
    if elapsed == 0 or not 2 <= count <= total:
        return None
    # The time between first and last arrival spans count - 1 intervals.
    bits = (count - 1) * (general["bw_probe_size_bytes"] + packets.TPUT_PAYLOAD_OFFSET) * 8
    return bits * 1_000_000 / elapsed, 1 - count / total
