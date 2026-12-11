# Engineering Productivity Study Protocol

## Purpose

Establish fair, reproducible, non-fabricated evidence of how much repetitive CAD authoring and rework Datum eliminates compared with conventional engineering workflows, using identical starting 3D assemblies, identical engineering change requirements, and identical `IndependentBRepAuditor` geometric acceptance criteria.

## Experimental Design

### Representative Scenarios (12 Total)
10 single-assembly mechanical ECOs covering all standard mechanical CAD change archetypes (`p01`–`p10`: mounting-hole relocation, fastener spacing, bracket resize, shaft/bore clearance propagation, pedestal resize, mating pipe flange interface, thermal heatsink/case propagation, pressure vessel cover, hydraulic manifold ECO, robotic wrist flange) plus 2 assembly-wide dimensional refreshes (`p11`: 16-part EV battery pack; `p12`: 10-part planetary gearbox).

### Compared Workflows
1. **Conventional Single-Pass Scripted ECO (`conventional_scripted_eco`)**: Directly updates the requested primary parameter(s) and checks rebuild/clearances; when coupled mates fail, measures the exact rework loop required to patch dependent dimensions and re-rebuild.
2. **Interactive Step-by-Step CAD Editing (`interactive_step_by_step_cad`)**: Executes every discrete operation performed sequentially in interactive CAD (inspect tree, edit primary dimension, rebuild, check interferences/clearances, diagnose failing mates, edit each dependent component sequentially, rebuild/re-check, export STEP/STL, commit). Reports directly measured operation counts, rebuild cycles, rework loops, and real OCCT compute time — **never fabricating human think-time**.
3. **Datum Complete Autonomous Workflow (`datum_autonomous_workflow`)**: Natural-language ECO submission -> `deterministic_first_hybrid` (with live LLM semantic intent resolution) -> AgentGate authorization -> deterministic coupled constraint propagation -> isolated OCCT rebuild -> independent B-Rep validation -> STEP/STL diff export -> single console review approval.
4. **Live Human Participant Arm (Optional, Consent-Gated)**: Executed via `scripts/run_human_cad_study.py` by consented competent CAD engineers on the identical 10 ECOs and audited by the identical `IndependentBRepAuditor`. No human clock timings are reported unless recorded via real timed participant sessions.

## Metrics Recorded
- Valid revision completion rate & first-pass valid rate
- Zero-violation / geometry & constraint preservation rate
- Discrete CAD operations & manual CAD authoring steps
- B-Rep rebuild cycles & rework loops
- Active human review/interaction actions
- End-to-end wall-clock latency (separating NL intent latency from OCCT kernel latency for both single-assembly and 8-worker parallel swarm runs)
- LLM calls & USD cost per ECO
