# RLNC smoke comparison

**The main benefit in this test was delivery under loss.** With the same
8 Mbit/s total budget as the single-path baseline, two-path RLNC reduced clean
goodput by 40.7%. Under 10% simulated packet loss, it delivered 99.1% of
source packets versus the baseline's 90.9%, with 35.8% lower goodput.

With two full 8 Mbit/s paths, RLNC beat the single-path baseline by 7.5% on
clean links and 10.7% under loss. Uncoded UDP on those same two paths
achieved higher goodput in both cases. Using five datagrams per three source
packets consumes about 67% more payload capacity, before headers.

## Median of five trials per condition

| Mode | Paced paths (Mbit/s) | Clean goodput (Mbit/s) | Goodput at 10% loss (Mbit/s) | Source packets delivered at 10% loss |
| --- | ---: | ---: | ---: | ---: |
| Uncoded baseline | 1 × 8 | 7.89 | 7.18 | 909 / 1,000 |
| Uncoded | 2 × 4 | 7.90 | 7.11 | 902 / 1,000 |
| RLNC | 2 × 4 | 4.68 | 4.61 | 991 / 1,000 |
| Uncoded | 2 × 8 | 15.70 | 14.12 | 902 / 1,000 |
| RLNC | 2 × 8 | 8.49 | 7.95 | 991 / 1,000 |

All 25 clean trials delivered all 1,000 packets. The clean two-path RLNC
results at 8 Mbit/s per path ranged from 7.78 to 8.81 Mbit/s. The baseline
ranged from 7.51 to 7.91 Mbit/s. The ranges overlap, so the small median
advantage is sensitive to machine load. [All 50 measurements](smoke-results.csv)
include the actual number of dropped datagrams and verified source packets.

## Reproduce

From the repository root, after installing the dependencies, run

```sh
.venv/bin/python -m benchmarks.smoke --repeats 5
```

The recorded run used Python 3.13.2, galois 0.4.13 and NumPy 2.5.5 on macOS.
The benchmark uses separate sender and receiver processes on IPv4 loopback.
It supplies fixed rates to the normal scheduler in place of probe estimates.
The integration tests exercise the probe exchange separately.

- Each trial sends the same 1,000 source packets of 1,000 bytes. RLNC uses
  a fixed 3-to-5 ratio and a 1-to-2 final generation, totaling 1,667 datagrams.
  Uncoded mode uses 1,000 datagrams. Neither mode retransmits.
- The scheduler charges the full UDP payload including experiment headers.
  A seeded per-path random draw drops 0% or approximately 10% of datagrams
  after scheduling. A dropped datagram still consumes its transmission slot.
  Coefficients are randomly sampled each generation. Timing and recovery may
  vary across runs.
- The receiver compares each delivered payload against the original bytes
  for that sequence. Duplicates, corruption, incorrect counts or incomplete
  clean runs fail the benchmark.
- Goodput is verified source bits divided by elapsed seconds from the start
  of transmission through the later of the last scheduled send completion
  and the last verified delivery. This includes encoding, redundancy, pacing
  and decoding. It excludes JIT warm-up and the receiver's final idle timeout.

These measurements cover sender pacing and independent erasures on one host.
They do not measure physical routes, congestion, burst loss, retransmissions
or the time to deliver a complete reliable stream.
