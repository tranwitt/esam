# SRS-PWR-002 — Power Distribution Unit Software Requirements Specification

| Document | Type | Revision | Subsystem |
|---|---|---|---|
| SRS-PWR-002 | SRS | A | SUB-ENG-ECM |

## 1. Scope

This document specifies the software of the power distribution unit. The unit will be
installed in the engine bay. Requirements are stated in section 3.

## 3. Requirements

### 3.1 Capability requirements

| Req ID | Requirement | Verification | Parent | Safety |
|---|---|---|---|---|
| PDU-REQ-001 | The software shall open the main contactor within 50 ms of an overcurrent trip. | Test | SYS-SSDD-LTV-041 | SwCI 2 |
| PDU-REQ-002 | The software shall report each feed's current on the backbone every 100 ms. | Test, Analysis | System spec 4.2 | |
| PDU-REQ-003 | The software will log every trip with a time stamp. | Inspection | | |

### 3.2 Interface requirements

REQ-PDU-10: The software shall accept the load-shed command only from the Engine Control Module.

**3.2.2** The software must ignore a load-shed command whose
checksum is wrong.

### 3.3 Start-up

On power-up the unit performs a self test. The software shall keep every feed open until the self test has passed. It then closes the feeds in order.

### 3.4 Design notes

- The software should prefer the A feed. This is guidance, not a requirement.
- **SW-SRS-PWR-200** The software shall debounce the trip input for 2 ms.
  Verification: T
