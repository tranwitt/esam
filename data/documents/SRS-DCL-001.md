# SRS-DCL-001 — Driver Digital Cluster Software Requirements

> SYNTHETIC LEARNING DOCUMENT. Programme SYNTH-LTV is fictional.

This SRS holds software requirements only (ids `SW-SRS-DCL-…`). The two brake warning requirements sit
under a system requirement of the Suspension/Steering design description (SYS-SSDD-SUSP-044). The others
have no system requirement above them yet: the Vehicle Electronics system has no design description
(SSDD) to state one, and the document review and the health report say so.

## 1. Display requirements

- **SW-SRS-DCL-010** The software shall render primary gauges at no less than 30 frames per second
  under all operating conditions.
- **SW-SRS-DCL-011** The software shall display critical telltales within 2 s of power-on.

## 2. Brake warning requirements

- **SW-SRS-DCL-020** The software shall illuminate the amber ABS telltale within 200 ms of
  receiving an EBC1 frame requesting the amber warning lamp.
  Traces to: SYS-SSDD-SUSP-044
- **SW-SRS-DCL-021** The software shall treat anti-lock braking as unavailable and illuminate the
  ABS telltale if no EBC1 frame is received for 300 ms.
  Traces to: SYS-SSDD-SUSP-044
- **SW-SRS-DCL-022** The software shall display brake ECU DM1 trouble codes on the maintenance page.

## 3. Night operations requirements

- **SW-SRS-DCL-030** The software shall provide an NVG-compatible display mode.
- **SW-SRS-DCL-031** In blackout mode the software shall suppress all graphics except critical
  warnings.
