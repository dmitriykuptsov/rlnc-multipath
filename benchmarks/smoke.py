"""Compare verified UDP goodput on paced loopback links. Run as python -m benchmarks.smoke."""

import argparse
import csv
import logging
import random
import socket
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack

from src.client import client
from src.common import utils
from src.common.config import experiment_settings
from src.server import server


LOCAL = "127.0.0.1"


class LossyLink:
    """Drop after scheduling so erased packets still consume the path's capacity."""

    def __init__(self, sock, loss, seed):
        self.sock = sock
        self.rng = random.Random(seed)
        self.loss = loss
        self.dropped = 0

    def sendto(self, payload, address):
        if self.rng.random() < self.loss:
            self.dropped += 1
        else:
            self.sock.sendto(payload, address)


def warm_receiver():
    logging.basicConfig(level=logging.ERROR)  # Partial transfers are expected under loss.
    utils.decode_packets([[1, 0], [0, 1]], [[1], [2]], 2, 1)


def verify_transfer(settings, controls, data, source):
    delivered = set()
    last_delivery = 0

    def verify(sequence, payload):
        nonlocal last_delivery
        if sequence in delivered or source[sequence - 1] != payload:
            raise AssertionError(f"duplicate or corrupt source packet {sequence}")
        delivered.add(sequence)
        last_delivery = time.monotonic()

    result = server.receive(settings, controls, data, verify)
    if result.delivered != len(delivered):
        raise AssertionError("receiver reported an incorrect delivery count")
    return len(delivered), last_delivery


def trial(executor, source, mode, paths, mbps, loss, seed):
    settings = experiment_settings()
    settings["experiment"].update(type=mode, number_of_packets=len(source), packet_size=len(source[0]))
    settings["general"]["idle_timeout_s"] = 0.3
    settings["network"] = {i: dict(source=LOCAL, source_port=0) for i in range(paths)}
    settings["data-plane"] = {i: dict(ip=LOCAL, port=0) for i in range(paths)}

    with server.listen(settings) as (controls, data), ExitStack() as stack:
        routes = []
        for i, receiver in data.items():
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.bind((LOCAL, 0))
            link = LossyLink(sock, loss, seed + i)
            routes.append(client.Route(str(i), None, link, None, receiver.getsockname(), bps=mbps * 1e6))

        pending = executor.submit(verify_transfer, settings, controls, data, source)
        rows = iter(source)
        start = time.monotonic()
        client.transmit(settings, lambda: routes, lambda size: next(rows))
        sender_done = max(time.monotonic(), *(route.ready_at for route in routes))
        verified, last_delivery = pending.result()

    # Include encoding, parity, pacing and decoding. Exclude the receiver's idle
    # timeout, which only tells us that no more UDP datagrams will arrive.
    seconds = max(last_delivery, sender_done) - start
    if loss == 0 and verified != len(source):
        raise AssertionError(f"incomplete clean run: {verified}/{len(source)}")
    return (
        sum(r.sent for r in routes), sum(r.data.dropped for r in routes), verified,
        round(seconds, 6), round(verified * len(source[0]) * 8 / seconds / 1e6, 4),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["run", "loss", "mode", "paths", "mbps_per_path", "datagrams",
                     "simulated_drops", "verified_of_1000", "seconds", "goodput_mbps"])
    rng = random.Random(42)
    source = [rng.randbytes(1000) for _ in range(1000)]
    list(client.encode_generation(1, source[:3], 5))  # Exclude JIT compilation.
    scenarios = [
        ("uncoded", 1, 8),
        ("uncoded", 2, 4),
        ("RLNC", 2, 4),
        ("uncoded", 2, 8),
        ("RLNC", 2, 8),
    ]
    with ProcessPoolExecutor(1) as executor:
        executor.submit(warm_receiver).result()
        for run in range(1, args.repeats + 1):
            for loss in (0, 0.10):
                for mode, paths, mbps in scenarios:
                    stats = trial(executor, source, mode, paths, mbps, loss, seed=100 * run)
                    writer.writerow([run, loss, mode, paths, mbps, *stats])
                    sys.stdout.flush()


if __name__ == "__main__":
    main()
