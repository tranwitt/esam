# SSDD-LTV-001 — SYNTH-LTV Lead Variant System/Subsystem Design Description

> SYNTHETIC LEARNING DOCUMENT. Programme SYNTH-LTV is fictional.

| Document | Type | Revision | Variant |
|---|---|---|---|
| SSDD-LTV-001 | SSDD | A | VAR-001 |

This is the design of one variant of the SYNTH-LTV family: the Lead Variant (Utility), `VAR-001`
(MIL-STD-498 SSDD). It is attached to the variant, not to the vehicle, the family or one system,
because the variant is the thing that is built: a variant is one configuration of the family's systems,
and another variant has its own SSDD.

## 1. Scope

This document describes the Lead Variant (Utility) (VAR-001, WBS 1.1.1) of the SYNTH-LTV Family of
Vehicles (FAM-001): which systems make up this variant, which of them it shares with the rest of the
family, the design decisions that hold across the variant, and what the variant as a whole must do.
The design inside one system is in that system's SSDD (SSDD-SUSP-001 for Suspension/Steering); the
design of a subsystem's software is in its SDD.

The lead variant is the first variant designed and the reference for the family. A derivative variant
starts from this document and records only where it differs (section 6).

## 2. Variant-wide design decisions

These hold for every system fitted to the lead variant.

- All electronic control units of the variant exchange data over one SAE J1939 CAN backbone at
  250 kbit/s (SUB-J1939-BB). No subsystem talks to another by a private link.
- Safety-critical control loops run on a real-time operating system. Display and crew-station
  software may run on a general-purpose operating system and shall never be in the path of a
  safety-critical command.
- A subsystem that loses the backbone keeps its own function in a defined degraded mode. The brake
  ECU regulates wheel slip with no bus at all.
- Every message a subsystem depends on is defined in an interface control document owned by the
  sender.
- The variant is fitted only with systems that are universal to the family (section 3), so a decision
  made here is the starting point for every later variant.

## 3. Configuration of the variant

The systems fitted to VAR-001. "Universal" means the same system, unchanged, is fitted to every variant
of the family; a system marked "variant-specific" would exist only on this one.

| System | WBS | In the family | Subsystems on this variant | Role |
|---|---|---|---|---|
| Suspension/Steering (SYS-SUSP) | 1.1.1.5 | Universal | Brake Control ECU (SUB-BRK-ECU) | Wheel-slip regulation; broadcasts brake state (EBC1) |
| Vehicle Electronics (SYS-VETR) | 1.1.1.6 | Universal | J1939 Vehicle Data Backbone (SUB-J1939-BB), Driver Digital Cluster (SUB-DCL) | Data distribution; driver displays and warnings |
| Power Package/Drive Train (SYS-PWR) | 1.1.1.7 | Universal | Engine Control Module (SUB-ENG-ECM) | Engine control |

The lead variant has no variant-specific system. Its three systems are the family baseline.

## 4. Allocation of functions to subsystems

What the variant does, and which subsystem of which system does it. A function that crosses systems is
why it is recorded here and not in one system's SSDD.

| Variant function | Allocated to | Crosses systems | Criticality |
|---|---|---|---|
| Prevent wheel lock-up under braking | SUB-BRK-ECU (FN-BRK-SLIP) | No (Suspension/Steering) | MIL-STD-882E SwCI 1 |
| Tell the driver about a brake-system fault | SUB-BRK-ECU (FN-BRK-STATUS) sends; SUB-DCL (FN-DCL-BRKWARN) shows | Yes: Suspension/Steering to Vehicle Electronics | Sender SwCI 1; display not safety-critical |
| Carry messages between ECUs | SUB-J1939-BB (FN-BB-TRANSPORT) | Yes: serves all three systems | Safety-critical |
| Night-vision-compatible display | SUB-DCL (FN-DCL-NVG) | No (Vehicle Electronics) | Not safety-critical |

The brake warning reaches the driver through two systems and the backbone. The variant-level
budget from fault detection to a lit telltale is 500 ms: 100 ms for the EBC1 broadcast period, and
the rest for the cluster.

## 5. Interfaces between the variant's systems

| From | To | Carries | Defined in |
|---|---|---|---|
| SUB-BRK-ECU (Suspension/Steering) | SUB-J1939-BB (Vehicle Electronics) | EBC1 (PGN 61441), every 100 ms | ICD-BRK-001 |
| SUB-J1939-BB (Vehicle Electronics) | SUB-DCL (Vehicle Electronics) | EBC1 (PGN 61441) | ICD-BRK-001 |
| SUB-J1939-BB (Vehicle Electronics) | SUB-ENG-ECM (Power Package/Drive Train) | EBC1 (PGN 61441), use by the ECM not confirmed | none yet |

## 6. Differences from other variants

VAR-001 is the only variant of the family so far, so there is nothing to compare it with. When a
derivative variant is added it gets its own SSDD, which states:

- the systems it adds, removes or changes against section 3 of this document;
- any variant-wide decision of section 2 it does not keep, and why;
- its own system requirements. The requirements of section 7 belong to the lead variant and are not
  inherited by saying nothing.

## 7. System requirements of the variant

What the lead variant must do across its systems, whatever mix of hardware and software does it. Each
one needs more than one system to be met, which is why it is stated here and not in a system's SSDD.
System requirements are stated in an SSDD and nowhere else; the software requirements of a subsystem
(SRS) sit one level below them and name them on a `Traces to:` line.

- **SYS-SSDD-LTV-040** The lead variant shall reduce engine torque, through its Engine Control Module, when the brake ECU requests traction control.
  Verification: T
- **SYS-SSDD-LTV-041** The lead variant shall keep its engine controlled, in a defined degraded mode, when the Engine Control Module loses the J1939 backbone.
  Verification: T
- **SYS-SSDD-LTV-042** The lead variant shall withdraw engine braking while the brake ECU reports anti-lock control active.
  Verification: T
- **SYS-SSDD-LTV-043** The lead variant's electronic control units shall exchange data with one another only over the J1939 backbone.
  Verification: I
