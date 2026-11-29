EXECUTABLE REFERENCE AND NUMERICAL SPECIFICATION

The original 432-action reference computes aggregate-identifiable availability,
encoded-size and quality parameters from the a0 measurements. Reward weights are
1/0.2/0.2/2/0.05 for quality/latency/age/decoding failure/switching, normalized
by 40 dB, 500 ms and 500 ms as applicable. These are declared design preferences.
Transitions explicitly represent frame generation, records, aggregation, bounded
FIFO queues, overflow, SPI, DECT service, UART and IDR/SPS/PPS recovery.
Candidate actions are evaluated from the state, not replayed from a selected-action
CSV. Pending work preserves its generating action's size, aggregation and references.

From this directory:
  python3 -m pip install -e .
  python3 scripts/run_documented_reference.py --plots
  python3 -m unittest discover -s tests -v
Read docs/documented_reference_v2.md and configs/documented_reference_v2.json.

The original executable reference is distinct from the historical model-output
curves used to report 2.8%. Its baseline scene latencies average to the pooled
481.4-ms observation and need not equal the historical 472/489-ms outputs.
It executes twelve decisions between thirteen endpoints. The complete final
supplement adds matched H1/H2/H3 comparisons, the measured a1/a2 checks, individual
recalibrations and the 434-action integration in their separately labeled folders.
Raw hardware event logs and proprietary firmware are not redistributed.
