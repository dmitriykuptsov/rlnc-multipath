#!/usr/bin/python3

# Copyright (C) 2022 strangebit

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
import select
import socket
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.common import utils
from src.common.config import is_coded, validate
from src.common.probes import ProbeTrain
from src.server.config import config
from src.server.receiver import Receiver


@contextmanager
def listen(settings):
    validate(settings)
    if is_coded(settings):
        # Compile the field operations before traffic can fill the UDP buffers.
        utils.decode_packets([[1, 0], [0, 1]], [[1], [2]], 2, 1)
    with ExitStack() as stack:
        def bind(address):
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
            sock.bind(address)
            return sock

        controls = {}
        data = {}
        for name, path in settings["network"].items():
            controls[name] = bind((path["source"], path["source_port"]))
            endpoint = settings["data-plane"][name]
            data[name] = bind((endpoint["ip"], endpoint["port"]))
        yield controls, data


def receive(settings, controls, data, on_packet=None):
    general = settings["general"]
    receiver = Receiver(settings, on_packet)
    trains = {sock: ProbeTrain(general) for sock in controls.values()}
    sockets = [*trains, *data.values()]
    logging.info("Listening on %d UDP paths", len(controls))
    deadline = time.monotonic() + general["startup_timeout_s"]
    first_data = None
    last_data = None
    while not receiver.complete:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        readable, _, _ = select.select(sockets, [], [], remaining)
        for sock in readable:
            # One extra byte makes oversized datagrams detectable even if truncated.
            payload, address = sock.recvfrom(general["buffer_size"] + 1)
            now = time.monotonic()
            if sock in trains:
                ack = trains[sock].record(payload, now)
                if ack:
                    sock.sendto(ack, address)
            elif receiver.accept(payload):
                if first_data is None:
                    first_data = now
                last_data = time.monotonic()
                deadline = last_data + general["idle_timeout_s"]

    elapsed = last_data - first_data if first_data is not None else 0
    goodput = receiver.delivered * receiver.packet_size * 8 / elapsed if elapsed else 0
    logging.info(
        "Delivered %d/%d source packets, completed %d/%d generations, "
        "%d singular attempts, %.2f ms decoding, %.2f Mbit/s goodput",
        receiver.delivered, receiver.total, len(receiver.completed), receiver.generation_count,
        receiver.singular, 1000 * receiver.decode_seconds, goodput / 1e6,
    )
    if not receiver.complete:
        logging.warning("Receive timeout with %d source packets missing", receiver.total - receiver.delivered)
    return receiver


def run(settings=config, on_packet=None):
    with listen(settings) as (controls, data):
        return receive(settings, controls, data, on_packet)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler("rlnc-server.log"), logging.StreamHandler(sys.stdout)],
    )
    sys.exit(0 if run().complete else 1)
