# SSDD-SUSP-001 — Suspension/Steering System Design Description

SYNTHETIC LEARNING DOCUMENT. Programme SYNTH-LTV is fictional.

| Document | Type | Revision | System |
|---|---|---|---|
| SSDD-SUSP-001 | SSDD | A | SYS-SUSP |

## 1. Scope

This document describes the design of the Suspension/Steering system (SYS-SUSP, WBS 1.1.1.5) of the SYNTH-LTV vehicle: the units it is made of and how its brake function reaches the rest of the vehicle. It is a system-level document, so it is attached to the system and not to one subsystem.

## 2. System architecture

The system contains one software-bearing unit, the Brake Control ECU (SUB-BRK-ECU). It reports brake state to the Vehicle Electronics system (SYS-VETR) over the J1939 backbone, as Figure 1 shows.

> **Picture 1** (`image1.png`). Caption: Figure 1 — Brake system in the vehicle.
> Text in the picture (OCR): Figure 1 Brake system in the vehicle Suspension/Steering Vehicle Electronics EBC1 Brake Control ECU (ABS)

Figure 1 — Brake system in the vehicle

### 2.1 Hydraulic control

The Brake Control ECU drives the hydraulic control unit through four valve pairs. On an internal fault the valves are released and the vehicle keeps conventional braking.

> **Picture 2** (`image2.jpeg`). Caption: Figure 2 — Valve command path.
> Text in the picture (OCR): Brake ECU valve cmd Hydraulic Control Unit

Figure 2 — Valve command path

## 3. Unit interfaces

| Interface | Carries | Drawing |
|---|---|---|
| Wheel speed inputs | Four variable-reluctance sensors, one per wheel | (Picture 3, below) |
| J1939 | EBC1 (PGN 61441) every 100 ms | see ICD-BRK-001 |

> **Picture 3** (`image3.png`).
> Not described: no vision model is configured and no text could be read locally.

## 4. Fault reporting

A brake fault reaches the driver through three units:

> **Picture 4** (`drawing1`). Caption: Figure 3 — Fault reporting chain.
> Text in the picture: Brake Control ECU; J1939 Backbone; Driver Digital Cluster.

Figure 3 — Fault reporting chain

The budget from detection to a lit telltale is 500 ms.

> **Picture 5** (`drawing2`).
> Text in the picture: Design note: 100 ms of the budget is the EBC1 period.

- EBC1 broadcast period: 100 ms
- Cluster reaction: 250 ms
- Margin: 150 ms

## 5. Design decisions

1. The brake function keeps working with no data bus.
2. Display software is never in the path of a brake command.

> **Picture 6** (`image1.png`). Caption: Figure 4 — Figure 1 again, reduced.
> Text in the picture (OCR): Figure 1 Brake system in the vehicle Suspension/Steering Vehicle Electronics EBC1 Brake Control ECU (ABS)

Figure 4 — Figure 1 again, reduced

## 6. System requirements

What the system must do, whatever mix of hardware and software does it. System requirements are stated here and nowhere else; the software requirements of a subsystem (SRS) sit one level below them. A Traces to line names the SRS requirements that implement a system requirement, or the document it was derived from.

- **SYS-SSDD-SUSP-040** The Brake Control ECU shall prevent sustained lock-up of any braked wheel during service braking at speeds above 8 km/h.
  Safety: SwCI 1 | Verification: T, A | Traces to: SW-SRS-BRK-010, SW-SRS-BRK-011
- **SYS-SSDD-SUSP-041** The Brake Control ECU shall revert to conventional braking when it can no longer modulate brake pressure.
  Safety: SwCI 1 | Verification: T
- **SYS-SSDD-SUSP-042** The Brake Control ECU shall report its anti-lock state and its faults to the vehicle over the J1939 backbone.
  Verification: T | Traces to: ICD-BRK-001 §3.1
- **SYS-SSDD-SUSP-043** The Brake Control ECU shall complete its power-up self-test within 500 ms of ignition on.
  Timing: 500 ms max | Verification: T
- **SYS-SSDD-SUSP-044** The Suspension/Steering system shall make a brake-system fault known to the driver within 500 ms of detecting it.
  Timing: 500 ms max | Verification: T
