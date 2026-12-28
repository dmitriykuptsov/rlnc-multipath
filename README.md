# rlnc-multipath

Compare uncoded UDP and random linear network coding (RLNC) over multiple paths.
The client generates random source packets. The server recovers them by sequence
number and reports how many arrived, how many generations completed, decoding
time and payload goodput.

## Set up and test

Run from the repository root. The tests and smoke benchmark use only local
loopback sockets on OS-assigned ports. They leave the lab addresses untouched.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m unittest -v
.venv/bin/python -m benchmarks.smoke --repeats 5
```

The first finite-field operations can take extra time while the library compiles
them. The smoke benchmark writes one CSV row per trial to standard output.
See [the measurements and interpretation](benchmarks/README.md).

## Run on the testbed

1. Check the local and remote addresses and ports in [client/config.py](src/client/config.py)
   and [server/config.py](src/server/config.py). Each source IP must belong to
   the corresponding machine. Each data endpoint must be reachable from its
   client source IP. Probe and data sockets use the same local interface address.
2. Use the same [experiment settings](src/common/config.py) on both hosts.
   Set `experiment.type` to `RLNC` or `uncoded`. The legacy `RNLC` spelling is accepted.
3. Start the receiver with `.venv/bin/python -m src.server.server`. Once it logs
   that it is listening, start `.venv/bin/python -m src.client.client` on the sender.

Each command runs one finite experiment. The client probes each path and can
proceed with one responsive path. The default startup timeout is 30 seconds.
The server stops after recovering all source packets or 3 seconds of inactivity
after data begins. A partial transfer gives a nonzero server exit status. Both
programs write a summary to the console and a local log.

## How it works

The default experiment sends 1,000 source packets of 1,000 bytes each. It
combines three source packets into five coded datagrams over GF(256). A short
final generation contains only the remaining source packets, with redundancy
scaled proportionally and rounded up. The first three coefficient rows of a
full generation are independent. After loss, any three independent rows from
that generation suffice. If a solve fails because the rows are dependent, the
receiver retains the independent rows and waits for further combinations.

Both modes schedule UDP payloads, including the experiment headers, by
estimated serialization time in seconds. The estimate uses the arrival
intervals of probe packets and a bandwidth in bits per second. Setting
`encoder.adaptive_redundancy` to `True` makes the client estimate loss from
probe trains and reduce the coded count when conditions allow. The configured
count is the upper bound. This experimental option defaults to off.

The server counts each recovered source packet once. To consume the bytes
programmatically, pass an `on_packet(sequence, payload)` callback to
`src.server.server.run`. Sequence numbers start at 1. Generations can finish
out of order. UDP loss beyond the available redundancy can leave gaps.
