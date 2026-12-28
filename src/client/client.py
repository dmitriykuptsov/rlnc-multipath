#!/usr/bin/python3

# Copyright (C) 2024 strangebit

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.

# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

__author__ = "Dmitriy Kuptsov"
__copyright__ = "Copyright 2024, strangebit"
__license__ = "GPL"
__version__ = "0.0.1a"
__maintainer__ = "Dmitriy Kuptsov"
__email__ = "dmitriy.kuptsov@gmail.com"
__status__ = "development"

import logging
import math
import os
import select
import socket
import sys
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.client.config import config
from src.common import probes, utils
from src.common.config import is_coded, validate
from src.packets import packets


@dataclass
class Route:
    name: str
    control: socket.socket
    data: socket.socket
    probe_address: tuple
    data_address: tuple
    bps: float = 0
    loss: float = 0
    updated: float = 0
    finish: float = 0  # Cumulative serialization time for scheduling.
    ready_at: float = 0  # Monotonic clock deadline for pacing.
    sent: int = 0


def open_routes(settings, stack):
    routes = []
    for name, network in settings["network"].items():
        control = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        control.bind((network["source"], network["source_port"]))
        data = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        data.bind((network["source"], 0))
        endpoint = settings["data-plane"][name]
        routes.append(Route(
            name, control, data,
            (network["destination"], network["destination_port"]),
            (endpoint["ip"], endpoint["port"]),
        ))
    return routes


class PathMonitor:
    def __init__(self, routes, general):
        self.routes = {route.control: route for route in routes}
        self.general = general
        self.index = 0
        self.next_probe = 0

    def _probe(self, now):
        self.index += 1
        interval = self.general["bw_probe_interval_s"]
        self.next_probe = now + interval
        payload = probes.probe(self.index, self.general["bw_probe_size_bytes"])
        for route in self.routes.values():
            if now - route.updated >= 3 * interval:
                route.bps = 0
            try:
                for _ in range(self.general["bw_probe_train_size"]):
                    route.control.sendto(payload, route.probe_address)
            except OSError as error:
                logging.warning("Probe on %s failed: %s", route.name, error)
                route.bps = 0

    def active(self, startup=False):
        """Keep probing when no route is usable, with a bounded initial wait."""
        start = time.monotonic()
        deadline = start + self.general["startup_timeout_s"]
        while True:
            now = time.monotonic()
            if now >= self.next_probe:
                self._probe(now)
            readable, _, _ = select.select(list(self.routes), [], [], 0)
            for sock in readable:
                data, address = sock.recvfrom(self.general["buffer_size"])
                route = self.routes[sock]
                result = probes.measurement(data, self.general)
                if address == route.probe_address and result:
                    if not route.bps:
                        # A returning path shouldn't have to catch up on missed traffic.
                        route.finish = min((r.finish for r in self.routes.values() if r.bps), default=0)
                    route.bps, route.loss = result
                    route.updated = now
            live = [route for route in self.routes.values() if route.bps > 0]
            if live and (not startup or len(live) == len(self.routes)
                         or now - start >= self.general["bw_probe_interval_s"] or now >= deadline):
                return live
            if now >= deadline:
                raise TimeoutError("no bandwidth feedback from any path")
            select.select(list(self.routes), [], [], min(self.next_probe, deadline) - now)


def choose_route(routes, byte_count):
    """Return the path with earliest estimated finish and its serialization time."""
    available = [route for route in routes if route.bps > 0]
    if not available:
        raise TimeoutError("no measured path is available")
    bits = 8 * byte_count
    route = min(available, key=lambda r: r.finish + bits / r.bps)
    return route, bits / route.bps


def coded_count(encoder, size, routes):
    # Scale the final short generation proportionally to the configured code rate.
    limit = math.ceil(size * encoder["coded_packets_size"] / encoder["generation_size"])
    if not encoder.get("adaptive_redundancy"):
        return limit
    sent = sum(route.bps for route in routes)
    received = sum(route.bps * (1 - route.loss) for route in routes)
    return min(limit, math.ceil(size * sent / received)) if received else limit


def encode_generation(generation, rows, count):
    size = len(rows)
    matrix = utils.get_random_GF_matrix(size, count)
    coded = utils.code_packets(matrix, rows, size, count, len(rows[0]))
    for coefficients, symbols in zip(matrix, coded):
        packet = packets.DataPacket()
        packet.set_type(packets.DATA_PACKET_TYPE)
        packet.set_generation(generation)
        packet.set_coefs(bytes(coefficients))
        packet.set_symbols(bytes(symbols))
        yield packet.to_bytes()


def regular_packet(sequence, payload):
    packet = packets.RegularDataPacket()
    packet.set_type(packets.GENERIC_DATA_PACKET_TYPE)
    packet.set_sequence(sequence)
    packet.set_payload(payload)
    return packet.to_bytes()


def send_datagram(routes, payload):
    while True:
        route, duration = choose_route(routes, len(payload))
        now = time.monotonic()
        delay = route.ready_at - now
        if delay > 0:
            time.sleep(delay)
        try:
            route.data.sendto(payload, route.data_address)
        except OSError as error:
            logging.warning("Sending on %s failed: %s", route.name, error)
            route.bps = 0
            continue
        route.finish += duration
        # Absorb small timer overshoots without building up credit on idle paths.
        if now - route.ready_at > duration:
            route.ready_at = now
        route.ready_at += duration
        route.sent += 1
        return


def transmit(settings, active_routes, payload_factory=os.urandom):
    """Send a finite batch using the latest path measurements per generation."""
    experiment = settings["experiment"]
    encoder = settings["encoder"]
    total = experiment["number_of_packets"]
    coded = is_coded(settings)
    size = encoder["generation_size"] if coded else 1
    for generation, offset in enumerate(range(0, total, size), 1):
        active = active_routes()
        rows = [payload_factory(experiment["packet_size"]) for _ in range(min(size, total - offset))]
        if coded:
            count = coded_count(encoder, len(rows), active)
            datagrams = encode_generation(generation, rows, count)
        else:
            datagrams = [regular_packet(generation, rows[0])]
        for payload in datagrams:
            send_datagram(active, payload)


def run(settings=config, payload_factory=os.urandom):
    validate(settings)
    if is_coded(settings):
        utils.code_packets([[1]], [[1]], 1, 1, 1)  # Warm up before probing.
    with ExitStack() as stack:
        routes = open_routes(settings, stack)
        monitor = PathMonitor(routes, settings["general"])
        monitor.active(startup=True)
        transmit(settings, monitor.active, payload_factory)
        sent = {route.name: route.sent for route in routes}
        logging.info("Sent %d source packets in %d datagrams across %s",
                     settings["experiment"]["number_of_packets"], sum(sent.values()), sent)
        return sent


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler("rlnc-client.log"), logging.StreamHandler(sys.stdout)],
    )
    run()
