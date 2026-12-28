from src.common.config import experiment_settings

config = {
    "network": {
        "path1": {
            "source": "1.1.1.6",
            "destination": "1.1.1.2",
            "source_port": 10001,
            "destination_port": 10011
        },
        "path2": {
            "source": "192.168.1.101",
            "destination": "192.168.1.3",
            "source_port": 10002,
            "destination_port": 10012
        }
    },
    "data-plane": {
        "path1": {
            "ip": "1.1.1.2",
            "port": 10003
        },
        "path2": {
            "ip": "192.168.1.3",
            "port": 10003
        }
    },
    **experiment_settings(),
}
