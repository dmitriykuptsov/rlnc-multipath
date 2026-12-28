"""Settings shared by the two endpoints of an experiment."""

from src.packets import packets


def experiment_settings():
    return {
        "encoder": {
            "GF": 2**8,
            "generation_size": 3,
            "coded_packets_size": 5,
            "adaptive_redundancy": False,
        },
        "experiment": {
            "number_of_packets": 1000,
            "packet_size": 1000,
            "type": "RLNC",
        },
        "general": {
            "bw_probe_interval_s": 1,
            "bw_probe_size_bytes": 1400,
            "bw_probe_train_size": 30,
            "startup_timeout_s": 30,
            "idle_timeout_s": 3,
            "buffer_size": 2048,
        },
    }


def is_coded(config):
    mode = config["experiment"]["type"].upper()
    if mode in ("RLNC", "RNLC"):  # Accept the original spelling.
        return True
    if mode in ("UNCODED", "REGULAR", "NOCODING"):
        return False
    raise ValueError("experiment type must be RLNC or uncoded")


def validate(config):
    encoder = config["encoder"]
    experiment = config["experiment"]
    general = config["general"]
    if experiment["number_of_packets"] < 1 or experiment["packet_size"] < 1:
        raise ValueError("packet count and size must be positive")
    if encoder["GF"] != 256:
        raise ValueError("the wire format uses GF(256)")
    k = encoder["generation_size"]
    if not 1 <= k <= encoder["coded_packets_size"]:
        raise ValueError("need at least one coded packet per source packet")
    if general["bw_probe_train_size"] < 2 or general["bw_probe_size_bytes"] < 1:
        raise ValueError("bandwidth measurement requires at least two nonempty probes")
    if min(general["bw_probe_interval_s"], general["startup_timeout_s"], general["idle_timeout_s"]) <= 0:
        raise ValueError("timeouts and probe interval must be positive")
    data_header = (
        packets.DATA_PACKET_COEF_OFFSET + k if is_coded(config)
        else packets.GENERIC_DATA_PACKET_PAYLOAD_OFFSET
    )
    largest = max(
        data_header + experiment["packet_size"],
        packets.TPUT_PAYLOAD_OFFSET + general["bw_probe_size_bytes"],
        packets.TPUT_ACK_LENGTH,
    )
    if largest > min(general["buffer_size"], 65507):
        raise ValueError("datagram exceeds the receive buffer or IPv4 UDP payload limit")
