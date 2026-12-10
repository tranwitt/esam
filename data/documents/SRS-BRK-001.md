# SRS-BRK-001 — Brake Control ECU Software Requirements

> SYNTHETIC LEARNING DOCUMENT. Programme SYNTH-LTV is fictional.

This SRS holds software requirements only (ids `SW-SRS-BRK-…`). Each sits one level below a system
requirement, and system requirements are stated in the system design description, SSDD-SUSP-001 section 6
(ids `SYS-SSDD-SUSP-…`). The link is written on a `Traces to:` line here, or on the system requirement's
line there: SW-SRS-BRK-010 and SW-SRS-BRK-011 are named by SYS-SSDD-SUSP-040.

## 1. Control requirements

- **SW-SRS-BRK-010** The software shall execute the wheel-slip control loop every 5 ms with jitter
  not exceeding 0.5 ms.
- **SW-SRS-BRK-011** The software shall release brake pressure on a wheel within 15 ms of
  detecting incipient lock-up on that wheel.
- **SW-SRS-BRK-012** The software shall support a crew-selectable off-road ABS mode that permits
  limited wheel lock to build a soil wedge on loose terrain.
  Traces to: SYS-SSDD-SUSP-040

## 2. Safety requirements

- **SW-SRS-BRK-020** The software is assigned Software Criticality Index 1 under MIL-STD-882E and
  shall be developed to the corresponding level of rigor.
  Traces to: SYS-SSDD-SUSP-040, SYS-SSDD-SUSP-041
- **SW-SRS-BRK-021** On detection of an internal fault, the software shall revert the hydraulic
  unit to conventional braking within 20 ms.
  Traces to: SYS-SSDD-SUSP-041, SSDD-SUSP-001 §2.1
- **SW-SRS-BRK-022** The software shall not allocate memory dynamically after initialisation.
  Traces to: SYS-SSDD-SUSP-041

## 3. Interface requirements

- **SW-SRS-BRK-030** The software shall transmit EBC1 (PGN 61441) every 100 ms ± 10 ms as defined
  in ICD-BRK-001.
  Traces to: SYS-SSDD-SUSP-042
- **SW-SRS-BRK-031** The software shall set the amber warning lamp request in EBC1 whenever
  anti-lock modulation is unavailable.
  Traces to: SYS-SSDD-SUSP-042, SSDD-SUSP-001 §4
- **SW-SRS-BRK-032** The software shall transmit DM1 within 1 s of any new active fault.
  Traces to: SYS-SSDD-SUSP-042
