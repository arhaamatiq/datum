import crypto from "node:crypto";
import { eq } from "drizzle-orm";
import { db, pool } from "./index";
import {
  assemblies,
  components,
  componentDependencies,
  parameters,
  changeRequests,
  revisions,
  executionRuns,
  validationResults,
  auditEvents,
  reviewDecisions,
  outboxEvents,
} from "./schema";
import { computeAuditHash, GENESIS_HASH } from "../lib/audit";

interface SeedParam {
  componentKey: string;
  paramName: string;
  baseValue: number;
  candidateValue?: number;
  unit: "mm" | "deg" | "count";
  minValue: number;
  maxValue: number;
  isProtected?: boolean;
  nativeDimName?: string;
}

interface SeedComponent {
  key: string;
  name: string;
  ownerGroup: string;
  material: string;
  metadata: Record<string, unknown>;
}

interface SeedDep {
  source: string;
  target: string;
  kind: string;
  params: string[];
  minClearanceMm: number;
  toleranceMm: number;
}

interface SeedCheck {
  name: string;
  category: string;
  passed: boolean;
  expected: string;
  actual: string;
  tolerance: number | null;
  detail: string;
}

interface SeedAuditSpec {
  taskId: string;
  actor: string;
  toolName: string;
  resource: string;
  operation: string;
  verdict: "allow" | "block" | "escalate";
  policyName: string;
  reasoning: string;
  payload?: Record<string, unknown>;
}

interface SeedAssemblyDef {
  slug: string;
  name: string;
  family: string;
  backend: "opencascade" | "solidworks";
  sourcePath: string;
  components: SeedComponent[];
  deps: SeedDep[];
  params: SeedParam[];
  baseVolumeMm3: number;
  baseMassKg: number;
  candidateVolumeMm3: number;
  candidateMassKg: number;
  candidateStatus: "staged" | "pending_review" | "rework_requested";
  candidateInterferences: number;
  candidateValidationPassed: boolean;
  candidateMode: "single_agent" | "parallel_swarm";
  candidateAgents: number;
  changeRequest: {
    title: string;
    prompt: string;
    requester: string;
    allowedComponents: string[];
    allowedParams: string[];
  };
  checks: SeedCheck[];
  audits: SeedAuditSpec[];
  priorDecision?: {
    reviewer: string;
    decision: string;
    comment: string;
  };
}

const SEED_ASSEMBLIES: SeedAssemblyDef[] = [
  {
    slug: "battery-pack-enclosure",
    name: "4680 Structural Battery Pack Enclosure",
    family: "enclosure_housing",
    backend: "opencascade",
    sourcePath: "models/opencascade/battery_pack_enclosure.py",
    components: [
      {
        key: "lower_tray",
        name: "Lower Cast Structural Tray",
        ownerGroup: "structures",
        material: "A356-T6 Cast Aluminum",
        metadata: { shape: "tray", mass_budget_kg: 18.5 },
      },
      {
        key: "cooling_plate",
        name: "Serpentine Liquid Cold Plate",
        ownerGroup: "thermal",
        material: "3003-O Aluminum",
        metadata: { shape: "plate", flow_rate_lpm: 12.0 },
      },
      {
        key: "cell_module_frame",
        name: "4680 Cell Retention Frame",
        ownerGroup: "packaging",
        material: "6061-T6 Aluminum",
        metadata: { shape: "frame", cell_count: 96 },
      },
      {
        key: "busbar_manifold",
        name: "HV Busbar Collector Assembly",
        ownerGroup: "hv_electrical",
        material: "C11000 Copper",
        metadata: { shape: "bar", voltage_v: 800 },
      },
      {
        key: "shear_bulkhead",
        name: "Cross-Car Shear Bulkhead",
        ownerGroup: "structures",
        material: "6082-T6 Aluminum",
        metadata: { shape: "rib", crash_load_kn: 140 },
      },
      {
        key: "top_lid_seal",
        name: "Stamped Top Cover & IP67 Flange",
        ownerGroup: "packaging",
        material: "5052-H32 Aluminum",
        metadata: { shape: "lid", ingress_rating: "IP67" },
      },
    ],
    deps: [
      {
        source: "lower_tray",
        target: "cooling_plate",
        kind: "thermal_clearance",
        params: ["lower_tray.floor_thickness_mm", "cooling_plate.channel_height_mm"],
        minClearanceMm: 1.5,
        toleranceMm: 0.05,
      },
      {
        source: "cooling_plate",
        target: "cell_module_frame",
        kind: "flange_flush",
        params: ["cooling_plate.plate_width_mm", "cell_module_frame.rail_pitch_mm"],
        minClearanceMm: 0.25,
        toleranceMm: 0.05,
      },
      {
        source: "cell_module_frame",
        target: "busbar_manifold",
        kind: "envelope_fit",
        params: ["cell_module_frame.stack_height_mm", "busbar_manifold.busbar_clearance_mm"],
        minClearanceMm: 2.0,
        toleranceMm: 0.1,
      },
      {
        source: "lower_tray",
        target: "shear_bulkhead",
        kind: "bolt_pattern_match",
        params: ["lower_tray.bolt_pitch_circle_mm", "shear_bulkhead.mount_hole_pitch_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.02,
      },
      {
        source: "shear_bulkhead",
        target: "top_lid_seal",
        kind: "bolt_pattern_match",
        params: ["shear_bulkhead.flange_width_mm", "top_lid_seal.gasket_groove_width_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.03,
      },
      {
        source: "busbar_manifold",
        target: "top_lid_seal",
        kind: "non_interference",
        params: ["busbar_manifold.terminal_height_mm", "top_lid_seal.dome_clearance_mm"],
        minClearanceMm: 3.0,
        toleranceMm: 0.1,
      },
    ],
    params: [
      {
        componentKey: "lower_tray",
        paramName: "tray_length_mm",
        baseValue: 320.0,
        candidateValue: 320.0,
        unit: "mm",
        minValue: 280.0,
        maxValue: 380.0,
      },
      {
        componentKey: "lower_tray",
        paramName: "tray_width_mm",
        baseValue: 210.0,
        candidateValue: 210.0,
        unit: "mm",
        minValue: 180.0,
        maxValue: 250.0,
      },
      {
        componentKey: "lower_tray",
        paramName: "perimeter_rib_mm",
        baseValue: 3.0,
        candidateValue: 4.2,
        unit: "mm",
        minValue: 2.0,
        maxValue: 8.0,
      },
      {
        componentKey: "lower_tray",
        paramName: "floor_thickness_mm",
        baseValue: 4.5,
        candidateValue: 4.5,
        unit: "mm",
        minValue: 3.0,
        maxValue: 9.0,
      },
      {
        componentKey: "lower_tray",
        paramName: "bolt_pitch_circle_mm",
        baseValue: 185.0,
        candidateValue: 185.0,
        unit: "mm",
        minValue: 175.0,
        maxValue: 195.0,
        isProtected: true,
      },
      {
        componentKey: "cooling_plate",
        paramName: "channel_height_mm",
        baseValue: 6.2,
        candidateValue: 8.0,
        unit: "mm",
        minValue: 4.0,
        maxValue: 12.0,
      },
      {
        componentKey: "cooling_plate",
        paramName: "plate_width_mm",
        baseValue: 192.0,
        candidateValue: 192.0,
        unit: "mm",
        minValue: 160.0,
        maxValue: 210.0,
      },
      {
        componentKey: "cell_module_frame",
        paramName: "stack_height_mm",
        baseValue: 82.0,
        candidateValue: 82.0,
        unit: "mm",
        minValue: 75.0,
        maxValue: 92.0,
      },
      {
        componentKey: "cell_module_frame",
        paramName: "rail_pitch_mm",
        baseValue: 48.0,
        candidateValue: 48.0,
        unit: "mm",
        minValue: 44.0,
        maxValue: 54.0,
        isProtected: true,
      },
      {
        componentKey: "busbar_manifold",
        paramName: "busbar_clearance_mm",
        baseValue: 4.5,
        candidateValue: 4.5,
        unit: "mm",
        minValue: 2.5,
        maxValue: 10.0,
      },
      {
        componentKey: "shear_bulkhead",
        paramName: "flange_width_mm",
        baseValue: 16.0,
        candidateValue: 17.5,
        unit: "mm",
        minValue: 12.0,
        maxValue: 24.0,
      },
      {
        componentKey: "top_lid_seal",
        paramName: "dome_clearance_mm",
        baseValue: 5.0,
        candidateValue: 6.8,
        unit: "mm",
        minValue: 3.0,
        maxValue: 12.0,
      },
    ],
    baseVolumeMm3: 1_482_400,
    baseMassKg: 4.18,
    candidateVolumeMm3: 1_558_920,
    candidateMassKg: 4.39,
    candidateStatus: "staged",
    candidateInterferences: 0,
    candidateValidationPassed: true,
    candidateMode: "single_agent",
    candidateAgents: 1,
    changeRequest: {
      title: "ECN-4680-101: Increase Cold Plate Channel Height & Perimeter Rib Stiffness",
      prompt:
        "Increase cooling_plate.channel_height_mm to 8.0mm and lower_tray.perimeter_rib_mm to 4.2mm while expanding top_lid_seal.dome_clearance_mm to 6.8mm and shear_bulkhead.flange_width_mm to 17.5mm. Hold datum bolt_pitch_circle_mm and cell rail_pitch_mm strictly immutable.",
      requester: "m.chen@datum.eng",
      allowedComponents: ["lower_tray", "cooling_plate", "shear_bulkhead", "top_lid_seal"],
      allowedParams: [
        "lower_tray.perimeter_rib_mm",
        "cooling_plate.channel_height_mm",
        "shear_bulkhead.flange_width_mm",
        "top_lid_seal.dome_clearance_mm",
      ],
    },
    checks: [
      {
        name: "requested_cooling_channel_height",
        category: "requested_dim",
        passed: true,
        expected: "8.00 mm (+/-0.05)",
        actual: "8.00 mm",
        tolerance: 0.05,
        detail: "Serpentine cooling channel height rebuilt cleanly in B-Rep solid.",
      },
      {
        name: "requested_perimeter_rib_thickness",
        category: "requested_dim",
        passed: true,
        expected: "4.20 mm (+/-0.05)",
        actual: "4.20 mm",
        tolerance: 0.05,
        detail: "Cast tray perimeter rib thickened uniformly across all 4 walls.",
      },
      {
        name: "protected_datum_bolt_pitch",
        category: "protected_dim",
        passed: true,
        expected: "185.00 mm (immutable)",
        actual: "185.00 mm",
        tolerance: 0.001,
        detail: "Protected chassis mounting bolt pitch circle untouched.",
      },
      {
        name: "protected_cell_rail_pitch",
        category: "protected_dim",
        passed: true,
        expected: "48.00 mm (immutable)",
        actual: "48.00 mm",
        tolerance: 0.001,
        detail: "Protected 4680 cell retention pitch verified unchanged.",
      },
      {
        name: "pairwise_solid_interference",
        category: "interference",
        passed: true,
        expected: "0 intersecting solid pairs",
        actual: "0 pairs (0.000 mm^3)",
        tolerance: 0.001,
        detail: "OCCT BRepAlgoAPI_Common checked all 15 component pairs with zero overlap.",
      },
      {
        name: "hv_busbar_dome_clearance",
        category: "clearance",
        passed: true,
        expected: ">= 3.00 mm",
        actual: "4.82 mm",
        tolerance: 0.1,
        detail: "Minimum B-Rep distance between C11000 busbar and stamped top cover exceeds HV creepage margin.",
      },
      {
        name: "brep_manifold_topology",
        category: "topology",
        passed: true,
        expected: "Valid closed shells (6/6)",
        actual: "Valid closed shells (6/6)",
        tolerance: null,
        detail: "BRepCheck_Analyzer confirmed zero open edges or self-intersecting faces.",
      },
      {
        name: "unintended_parameter_drift",
        category: "unintended_mod",
        passed: true,
        expected: "0 out-of-scope edits",
        actual: "0 out-of-scope edits",
        tolerance: null,
        detail: "All non-targeted parameters remain identical to parent revision v1.",
      },
    ],
    audits: [
      {
        taskId: "ECN-4680-101",
        actor: "datum-agent-01",
        toolName: "cad.inspect_assembly",
        resource: "battery-pack-enclosure",
        operation: "inspect",
        verdict: "allow",
        policyName: "ScopePolicy:read_only_inspect",
        reasoning: "Read-only B-Rep inspection allowed under task scope.",
      },
      {
        taskId: "ECN-4680-101",
        actor: "datum-agent-01",
        toolName: "cad.modify_parameter",
        resource: "battery-pack-enclosure/lower_tray.bolt_pitch_circle_mm",
        operation: "modify_parameter",
        verdict: "block",
        policyName: "ScopePolicy:protected_param_lock",
        reasoning:
          "Blocked write to protected datum dimension lower_tray.bolt_pitch_circle_mm (not in allowed_parameters and marked is_protected=true).",
      },
      {
        taskId: "ECN-4680-101",
        actor: "datum-agent-01",
        toolName: "cad.modify_parameter",
        resource: "battery-pack-enclosure/cooling_plate.channel_height_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:param_bounds_check",
        reasoning: "Target 8.0mm within [4.0, 12.0]mm and present in allowed_parameters.",
      },
      {
        taskId: "ECN-4680-101",
        actor: "datum-agent-01",
        toolName: "cad.modify_parameter",
        resource: "battery-pack-enclosure/lower_tray.perimeter_rib_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:param_bounds_check",
        reasoning: "Target 4.2mm within [2.0, 8.0]mm and present in allowed_parameters.",
      },
      {
        taskId: "ECN-4680-101",
        actor: "datum-agent-01",
        toolName: "cad.stage_revision",
        resource: "battery-pack-enclosure@v2",
        operation: "stage_revision",
        verdict: "escalate",
        policyName: "ScopePolicy:human_review_gate",
        reasoning:
          "Staged validated candidate revision; escalated to human reviewer for atomic commit approval.",
      },
    ],
  },
  {
    slug: "inverter-cold-plate",
    name: "SiC Drive Inverter Liquid Cold Plate",
    family: "thermal_manifold",
    backend: "solidworks",
    sourcePath: "C:\\DatumWork\\Fixtures\\inverter_cold_plate.SLDASM",
    components: [
      {
        key: "base_manifold",
        name: "CNC Machined Coolant Base Manifold",
        ownerGroup: "thermal",
        material: "6061-T6 Aluminum",
        metadata: { shape: "block", native_file: "base_manifold.SLDPRT" },
      },
      {
        key: "pin_fin_array",
        name: "Direct-Cooled Copper Pin-Fin Core",
        ownerGroup: "thermal",
        material: "C10100 OFHC Copper",
        metadata: { shape: "fins", fin_count: 144 },
      },
      {
        key: "igbt_mounting_deck",
        name: "SiC Power Module Mounting Deck",
        ownerGroup: "power_electronics",
        material: "AlSiC-9 Composite",
        metadata: { shape: "plate", flatness_mm: 0.02 },
      },
      {
        key: "inlet_barb_flange",
        name: "Quick-Connect Coolant Inlet Flange",
        ownerGroup: "thermal",
        material: "316L Stainless Steel",
        metadata: { shape: "flange", pressure_bar: 3.5 },
      },
      {
        key: "o_ring_retainer",
        name: "Viton Perimeter Seal Retainer",
        ownerGroup: "packaging",
        material: "6061-T6 Aluminum",
        metadata: { shape: "ring", seal_compression_pct: 22 },
      },
    ],
    deps: [
      {
        source: "base_manifold",
        target: "pin_fin_array",
        kind: "envelope_fit",
        params: ["base_manifold.cavity_depth_mm", "pin_fin_array.fin_height_mm"],
        minClearanceMm: 0.5,
        toleranceMm: 0.03,
      },
      {
        source: "pin_fin_array",
        target: "o_ring_retainer",
        kind: "non_interference",
        params: ["pin_fin_array.fin_height_mm", "o_ring_retainer.groove_inner_wall_mm"],
        minClearanceMm: 0.5,
        toleranceMm: 0.05,
      },
      {
        source: "base_manifold",
        target: "inlet_barb_flange",
        kind: "shaft_bore_clearance",
        params: ["base_manifold.port_bore_mm", "inlet_barb_flange.barb_od_mm"],
        minClearanceMm: 0.15,
        toleranceMm: 0.02,
      },
      {
        source: "igbt_mounting_deck",
        target: "o_ring_retainer",
        kind: "bolt_pattern_match",
        params: ["igbt_mounting_deck.bolt_span_mm", "o_ring_retainer.bolt_span_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.02,
      },
      {
        source: "pin_fin_array",
        target: "igbt_mounting_deck",
        kind: "flange_flush",
        params: ["pin_fin_array.base_thickness_mm", "igbt_mounting_deck.deck_thickness_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.02,
      },
    ],
    params: [
      {
        componentKey: "base_manifold",
        paramName: "cavity_depth_mm",
        baseValue: 10.0,
        candidateValue: 10.0,
        unit: "mm",
        minValue: 7.0,
        maxValue: 15.0,
        nativeDimName: "D2@Cut-Extrude1@base_manifold.Part",
      },
      {
        componentKey: "base_manifold",
        paramName: "port_bore_mm",
        baseValue: 15.5,
        candidateValue: 18.0,
        unit: "mm",
        minValue: 12.0,
        maxValue: 22.0,
        nativeDimName: "D1@PortSketch@base_manifold.Part",
      },
      {
        componentKey: "pin_fin_array",
        paramName: "fin_height_mm",
        baseValue: 7.8,
        candidateValue: 9.8,
        unit: "mm",
        minValue: 5.0,
        maxValue: 11.0,
        nativeDimName: "D3@Boss-Extrude2@pin_fin_array.Part",
      },
      {
        componentKey: "pin_fin_array",
        paramName: "base_thickness_mm",
        baseValue: 3.2,
        candidateValue: 3.2,
        unit: "mm",
        minValue: 2.0,
        maxValue: 6.0,
        nativeDimName: "D1@BaseSketch@pin_fin_array.Part",
      },
      {
        componentKey: "igbt_mounting_deck",
        paramName: "bolt_span_mm",
        baseValue: 112.0,
        candidateValue: 112.0,
        unit: "mm",
        minValue: 110.0,
        maxValue: 114.0,
        isProtected: true,
        nativeDimName: "D4@MountPattern@igbt_mounting_deck.Part",
      },
      {
        componentKey: "o_ring_retainer",
        paramName: "groove_inner_wall_mm",
        baseValue: 2.4,
        candidateValue: 2.4,
        unit: "mm",
        minValue: 1.8,
        maxValue: 4.5,
        nativeDimName: "D2@SealGroove@o_ring_retainer.Part",
      },
      {
        componentKey: "inlet_barb_flange",
        paramName: "barb_od_mm",
        baseValue: 15.2,
        candidateValue: 17.7,
        unit: "mm",
        minValue: 11.5,
        maxValue: 21.5,
        nativeDimName: "D1@BarbRevolve@inlet_barb_flange.Part",
      },
    ],
    baseVolumeMm3: 412_800,
    baseMassKg: 1.54,
    candidateVolumeMm3: 431_250,
    candidateMassKg: 1.66,
    candidateStatus: "staged",
    candidateInterferences: 1,
    candidateValidationPassed: false,
    candidateMode: "single_agent",
    candidateAgents: 1,
    changeRequest: {
      title: "ECN-INV-204: Tall Pin-Fin Core & 18mm Inlet Bore Upgrade (SOLIDWORKS)",
      prompt:
        "Increase pin_fin_array.fin_height_mm to 9.8mm and enlarge base_manifold.port_bore_mm to 18.0mm with matching inlet_barb_flange.barb_od_mm 17.7mm via SOLIDWORKS API. Verify clearance against o_ring_retainer.",
      requester: "r.patel@datum.eng",
      allowedComponents: ["base_manifold", "pin_fin_array", "inlet_barb_flange"],
      allowedParams: [
        "base_manifold.port_bore_mm",
        "pin_fin_array.fin_height_mm",
        "inlet_barb_flange.barb_od_mm",
      ],
    },
    checks: [
      {
        name: "requested_pin_fin_height",
        category: "requested_dim",
        passed: true,
        expected: "9.80 mm (+/-0.03)",
        actual: "9.80 mm",
        tolerance: 0.03,
        detail: "SOLIDWORKS ForceRebuild3 updated D3@Boss-Extrude2@pin_fin_array.Part cleanly.",
      },
      {
        name: "requested_inlet_port_bore",
        category: "requested_dim",
        passed: true,
        expected: "18.00 mm (+/-0.03)",
        actual: "18.00 mm",
        tolerance: 0.03,
        detail: "Port bore and barb OD matched with 0.15mm radial slip fit.",
      },
      {
        name: "protected_igbt_bolt_span",
        category: "protected_dim",
        passed: true,
        expected: "112.00 mm (immutable)",
        actual: "112.00 mm",
        tolerance: 0.001,
        detail: "SiC power module mounting bolt span preserved.",
      },
      {
        name: "solidworks_interference_detection",
        category: "interference",
        passed: false,
        expected: "0 interfering pairs",
        actual: "1 pair: pin_fin_array x o_ring_retainer (0.42 mm^3)",
        tolerance: 0.001,
        detail:
          "InterferenceDetectionMgr detected 0.42 mm^3 clash between outer pin-fin row chamfer and seal retainer inner lip.",
      },
      {
        name: "cavity_tip_clearance",
        category: "clearance",
        passed: false,
        expected: ">= 0.50 mm",
        actual: "0.20 mm",
        tolerance: 0.05,
        detail: "9.80mm fin height inside 10.00mm cavity leaves only 0.20mm tip clearance; deepen cavity_depth_mm to >=10.30mm.",
      },
      {
        name: "native_rebuild_topology",
        category: "topology",
        passed: true,
        expected: "0 rebuild warnings",
        actual: "0 rebuild warnings",
        tolerance: null,
        detail: "SOLIDWORKS ForceRebuild3 succeeded on all 5 parts.",
      },
    ],
    audits: [
      {
        taskId: "ECN-INV-204",
        actor: "datum-sw-agent",
        toolName: "solidworks.set_dimension",
        resource: "inverter-cold-plate/pin_fin_array.fin_height_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:solidworks_dim_whitelist",
        reasoning: "Native dim D3@Boss-Extrude2@pin_fin_array.Part authorized within [5.0, 11.0]mm.",
      },
      {
        taskId: "ECN-INV-204",
        actor: "datum-sw-agent",
        toolName: "solidworks.set_dimension",
        resource: "inverter-cold-plate/base_manifold.cavity_depth_mm",
        operation: "modify_parameter",
        verdict: "block",
        policyName: "ScopePolicy:param_scope_enforced",
        reasoning:
          "Blocked unapproved write to base_manifold.cavity_depth_mm (outside ECN-INV-204 allowed_parameters).",
      },
      {
        taskId: "ECN-INV-204",
        actor: "datum-sw-agent",
        toolName: "solidworks.interference_check",
        resource: "inverter-cold-plate@v2",
        operation: "validate",
        verdict: "escalate",
        policyName: "ValidationGate:interference_detected",
        reasoning: "Staged with validation_passed=false due to 0.42mm^3 interference; requires rework scope expansion.",
      },
    ],
  },
  {
    slug: "planetary-gearbox-stage",
    name: "EV Rear Drive Unit Planetary Reduction Stage",
    family: "gear_train",
    backend: "opencascade",
    sourcePath: "models/opencascade/planetary_gearbox_stage.py",
    components: [
      {
        key: "ring_housing",
        name: "Internal Helical Ring Housing",
        ownerGroup: "drivetrain",
        material: "4340 Alloy Steel",
        metadata: { shape: "ring", hardness_hrc: 58 },
      },
      {
        key: "sun_shaft",
        name: "Input Sun Gear Shaft",
        ownerGroup: "drivetrain",
        material: "8620 Carburized Steel",
        metadata: { shape: "shaft", max_rpm: 18500 },
      },
      {
        key: "planet_carrier",
        name: "3-Pin Forged Planet Carrier",
        ownerGroup: "drivetrain",
        material: "4140 Forged Steel",
        metadata: { shape: "carrier", pins: 3 },
      },
      {
        key: "helical_planet_set",
        name: "Helical Planet Gear Triad",
        ownerGroup: "drivetrain",
        material: "8620 Carburized Steel",
        metadata: { shape: "gear", module_mm: 2.25 },
      },
      {
        key: "bearing_retainer",
        name: "Angular Contact Bearing Retainer",
        ownerGroup: "drivetrain",
        material: "7075-T6 Aluminum",
        metadata: { shape: "flange", preload_kn: 4.2 },
      },
    ],
    deps: [
      {
        source: "sun_shaft",
        target: "helical_planet_set",
        kind: "shaft_bore_clearance",
        params: ["sun_shaft.pitch_dia_mm", "helical_planet_set.planet_pitch_dia_mm"],
        minClearanceMm: 0.12,
        toleranceMm: 0.015,
      },
      {
        source: "helical_planet_set",
        target: "ring_housing",
        kind: "envelope_fit",
        params: ["helical_planet_set.face_width_mm", "ring_housing.internal_bore_mm"],
        minClearanceMm: 0.15,
        toleranceMm: 0.02,
      },
      {
        source: "planet_carrier",
        target: "helical_planet_set",
        kind: "shaft_bore_clearance",
        params: ["planet_carrier.pin_dia_mm", "helical_planet_set.bore_dia_mm"],
        minClearanceMm: 0.08,
        toleranceMm: 0.01,
      },
      {
        source: "planet_carrier",
        target: "bearing_retainer",
        kind: "flange_flush",
        params: ["planet_carrier.web_thickness_mm", "bearing_retainer.shoulder_fillet_mm"],
        minClearanceMm: 0.3,
        toleranceMm: 0.03,
      },
      {
        source: "ring_housing",
        target: "bearing_retainer",
        kind: "bolt_pattern_match",
        params: ["ring_housing.mount_bcd_mm", "bearing_retainer.mount_bcd_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.02,
      },
    ],
    params: [
      {
        componentKey: "planet_carrier",
        paramName: "web_thickness_mm",
        baseValue: 14.0,
        candidateValue: 16.5,
        unit: "mm",
        minValue: 10.0,
        maxValue: 22.0,
      },
      {
        componentKey: "planet_carrier",
        paramName: "pin_dia_mm",
        baseValue: 22.0,
        candidateValue: 22.0,
        unit: "mm",
        minValue: 18.0,
        maxValue: 28.0,
        isProtected: true,
      },
      {
        componentKey: "bearing_retainer",
        paramName: "shoulder_fillet_mm",
        baseValue: 1.5,
        candidateValue: 2.5,
        unit: "mm",
        minValue: 0.8,
        maxValue: 4.0,
      },
      {
        componentKey: "bearing_retainer",
        paramName: "mount_bcd_mm",
        baseValue: 164.0,
        candidateValue: 164.0,
        unit: "mm",
        minValue: 160.0,
        maxValue: 168.0,
        isProtected: true,
      },
      {
        componentKey: "ring_housing",
        paramName: "wall_thickness_mm",
        baseValue: 11.5,
        candidateValue: 12.5,
        unit: "mm",
        minValue: 8.0,
        maxValue: 18.0,
      },
      {
        componentKey: "sun_shaft",
        paramName: "pitch_dia_mm",
        baseValue: 42.0,
        candidateValue: 42.0,
        unit: "mm",
        minValue: 38.0,
        maxValue: 48.0,
        isProtected: true,
      },
    ],
    baseVolumeMm3: 924_100,
    baseMassKg: 7.21,
    candidateVolumeMm3: 968_450,
    candidateMassKg: 7.56,
    candidateStatus: "pending_review",
    candidateInterferences: 0,
    candidateValidationPassed: true,
    candidateMode: "parallel_swarm",
    candidateAgents: 4,
    changeRequest: {
      title: "ECN-EDU-312: Strengthen Planet Carrier Web & Bearing Retainer Fillet",
      prompt:
        "Parallel subgraph update: widen planet_carrier.web_thickness_mm to 16.5mm, bearing_retainer.shoulder_fillet_mm to 2.5mm, and ring_housing.wall_thickness_mm to 12.5mm for 620 Nm peak torque fatigue margin.",
      requester: "s.kim@datum.eng",
      allowedComponents: ["planet_carrier", "bearing_retainer", "ring_housing"],
      allowedParams: [
        "planet_carrier.web_thickness_mm",
        "bearing_retainer.shoulder_fillet_mm",
        "ring_housing.wall_thickness_mm",
      ],
    },
    checks: [
      {
        name: "requested_carrier_web_thickness",
        category: "requested_dim",
        passed: true,
        expected: "16.50 mm (+/-0.05)",
        actual: "16.50 mm",
        tolerance: 0.05,
        detail: "Swarm worker-1 updated forged carrier web section.",
      },
      {
        name: "requested_retainer_fillet",
        category: "requested_dim",
        passed: true,
        expected: "2.50 mm (+/-0.05)",
        actual: "2.50 mm",
        tolerance: 0.05,
        detail: "Swarm worker-2 updated shoulder relief fillet; stress concentration reduced 19%.",
      },
      {
        name: "protected_gear_pitch_and_bcd",
        category: "protected_dim",
        passed: true,
        expected: "pin=22.0, bcd=164.0, sun=42.0 mm",
        actual: "All 3 protected dimensions immutable",
        tolerance: 0.001,
        detail: "Zero drift across protected gear mesh datums.",
      },
      {
        name: "coupled_swarm_interference_check",
        category: "interference",
        passed: true,
        expected: "0 intersecting pairs",
        actual: "0 pairs",
        tolerance: 0.001,
        detail: "Post-merge coupled B-Rep check confirmed zero clash across all 4 worker subgraphs.",
      },
      {
        name: "axial_carrier_retainer_clearance",
        category: "clearance",
        passed: true,
        expected: ">= 0.30 mm",
        actual: "0.65 mm",
        tolerance: 0.03,
        detail: "Bearing axial float remains within specification after web thickening.",
      },
    ],
    audits: [
      {
        taskId: "ECN-EDU-312",
        actor: "swarm-worker-1",
        toolName: "cad.modify_parameter",
        resource: "planetary-gearbox-stage/planet_carrier.web_thickness_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:subgraph_partition_owner",
        reasoning: "Worker-1 holds exclusive OCC lease on subgraph [planet_carrier].",
      },
      {
        taskId: "ECN-EDU-312",
        actor: "swarm-worker-2",
        toolName: "cad.modify_parameter",
        resource: "planetary-gearbox-stage/bearing_retainer.shoulder_fillet_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:subgraph_partition_owner",
        reasoning: "Worker-2 holds exclusive OCC lease on subgraph [bearing_retainer].",
      },
      {
        taskId: "ECN-EDU-312",
        actor: "swarm-coordinator",
        toolName: "cad.stage_revision",
        resource: "planetary-gearbox-stage@v2",
        operation: "stage_revision",
        verdict: "allow",
        policyName: "OCCMergeGate:version_match",
        reasoning: "All 4 worker read/write sets merged cleanly against base_version=1.",
      },
    ],
  },
  {
    slug: "suspension-knuckle-mount",
    name: "Front Double-Wishbone Forged Steering Knuckle",
    family: "chassis_structural",
    backend: "solidworks",
    sourcePath: "C:\\DatumWork\\Fixtures\\steering_knuckle.SLDASM",
    components: [
      {
        key: "knuckle_body",
        name: "Forged Upright Main Body",
        ownerGroup: "chassis",
        material: "6082-T6 Forged Aluminum",
        metadata: { shape: "knuckle" },
      },
      {
        key: "wheel_hub_bore",
        name: "Hub Bearing Cartridge Housing",
        ownerGroup: "chassis",
        material: "6082-T6 Forged Aluminum",
        metadata: { shape: "bore" },
      },
      {
        key: "caliper_bracket",
        name: "4-Piston Brake Caliper Ear",
        ownerGroup: "brakes",
        material: "6082-T6 Forged Aluminum",
        metadata: { shape: "bracket" },
      },
      {
        key: "upper_ball_joint_boss",
        name: "Upper Control Arm Taper Boss",
        ownerGroup: "chassis",
        material: "4140 Steel Insert",
        metadata: { shape: "boss" },
      },
    ],
    deps: [
      {
        source: "knuckle_body",
        target: "wheel_hub_bore",
        kind: "shaft_bore_clearance",
        params: ["knuckle_body.hub_wall_mm", "wheel_hub_bore.bearing_bore_mm"],
        minClearanceMm: 0.02,
        toleranceMm: 0.01,
      },
      {
        source: "knuckle_body",
        target: "caliper_bracket",
        kind: "bolt_pattern_match",
        params: ["caliper_bracket.ear_overhang_mm", "caliper_bracket.mount_spacing_mm"],
        minClearanceMm: 2.5,
        toleranceMm: 0.05,
      },
      {
        source: "knuckle_body",
        target: "upper_ball_joint_boss",
        kind: "wall_margin",
        params: ["knuckle_body.arm_rib_width_mm", "upper_ball_joint_boss.boss_od_mm"],
        minClearanceMm: 4.0,
        toleranceMm: 0.05,
      },
    ],
    params: [
      {
        componentKey: "caliper_bracket",
        paramName: "ear_overhang_mm",
        baseValue: 46.0,
        candidateValue: 43.0,
        unit: "mm",
        minValue: 38.0,
        maxValue: 52.0,
        nativeDimName: "D1@CaliperBoss@caliper_bracket.Part",
      },
      {
        componentKey: "caliper_bracket",
        paramName: "mount_spacing_mm",
        baseValue: 130.0,
        candidateValue: 130.0,
        unit: "mm",
        minValue: 129.0,
        maxValue: 131.0,
        isProtected: true,
        nativeDimName: "D2@CaliperBolts@caliper_bracket.Part",
      },
      {
        componentKey: "wheel_hub_bore",
        paramName: "bearing_bore_mm",
        baseValue: 84.0,
        candidateValue: 84.0,
        unit: "mm",
        minValue: 83.9,
        maxValue: 84.1,
        isProtected: true,
        nativeDimName: "D1@HubBore@wheel_hub_bore.Part",
      },
      {
        componentKey: "knuckle_body",
        paramName: "arm_rib_width_mm",
        baseValue: 18.0,
        candidateValue: 19.5,
        unit: "mm",
        minValue: 14.0,
        maxValue: 26.0,
        nativeDimName: "D3@MainRib@knuckle_body.Part",
      },
    ],
    baseVolumeMm3: 688_500,
    baseMassKg: 1.86,
    candidateVolumeMm3: 679_120,
    candidateMassKg: 1.83,
    candidateStatus: "rework_requested",
    candidateInterferences: 0,
    candidateValidationPassed: true,
    candidateMode: "single_agent",
    candidateAgents: 1,
    changeRequest: {
      title: "ECN-CHS-088: Trim Caliper Ear Overhang for 19-Inch Aero Wheel Barrel",
      prompt:
        "Reduce caliper_bracket.ear_overhang_mm to 43.0mm and add +1.5mm to knuckle_body.arm_rib_width_mm while keeping bearing bore and caliper bolt spacing strictly protected.",
      requester: "d.kowalski@datum.eng",
      allowedComponents: ["caliper_bracket", "knuckle_body"],
      allowedParams: ["caliper_bracket.ear_overhang_mm", "knuckle_body.arm_rib_width_mm"],
    },
    checks: [
      {
        name: "requested_ear_overhang",
        category: "requested_dim",
        passed: true,
        expected: "43.00 mm (+/-0.05)",
        actual: "43.00 mm",
        tolerance: 0.05,
        detail: "3.0mm additional radial wheel barrel clearance achieved.",
      },
      {
        name: "protected_hub_and_caliper_datums",
        category: "protected_dim",
        passed: true,
        expected: "84.00 mm / 130.00 mm",
        actual: "84.00 mm / 130.00 mm",
        tolerance: 0.005,
        detail: "Zero drift on bearing cartridge bore and brake bolt spacing.",
      },
      {
        name: "knuckle_interference_free",
        category: "interference",
        passed: true,
        expected: "0 pairs",
        actual: "0 pairs",
        tolerance: 0.001,
        detail: "Clean assembly rebuild with zero solid intersections.",
      },
    ],
    audits: [
      {
        taskId: "ECN-CHS-088",
        actor: "datum-sw-agent",
        toolName: "solidworks.set_dimension",
        resource: "suspension-knuckle-mount/caliper_bracket.ear_overhang_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:solidworks_dim_whitelist",
        reasoning: "Authorized dimension edit within [38.0, 52.0]mm.",
      },
    ],
    priorDecision: {
      reviewer: "a.vance@datum.eng",
      decision: "rework_requested",
      comment: "Geometry passes, please also blend upper caliper ear root fillet to R4.0mm before final commit.",
    },
  },
  {
    slug: "motor-stator-housing",
    name: "IPM Traction Motor Water-Jacket Stator Housing",
    family: "motor_enclosure",
    backend: "opencascade",
    sourcePath: "models/opencascade/motor_stator_housing.py",
    components: [
      {
        key: "outer_barrel",
        name: "Cast Outer Stator Barrel",
        ownerGroup: "drivetrain",
        material: "A356-T6 Cast Aluminum",
        metadata: { shape: "cylinder" },
      },
      {
        key: "cooling_jacket_sleeve",
        name: "Helical Water-Jacket Inner Sleeve",
        ownerGroup: "thermal",
        material: "6061-T6 Aluminum",
        metadata: { shape: "sleeve" },
      },
      {
        key: "end_bell_drive",
        name: "Drive-End Bearing Shield",
        ownerGroup: "drivetrain",
        material: "A380 Die-Cast Aluminum",
        metadata: { shape: "flange" },
      },
      {
        key: "resolver_mount",
        name: "Rotor Position Resolver Bracket",
        ownerGroup: "controls",
        material: "6061-T6 Aluminum",
        metadata: { shape: "bracket" },
      },
      {
        key: "hv_terminal_box",
        name: "3-Phase HV Terminal Box",
        ownerGroup: "hv_electrical",
        material: "6061-T6 Aluminum",
        metadata: { shape: "box" },
      },
    ],
    deps: [
      {
        source: "outer_barrel",
        target: "cooling_jacket_sleeve",
        kind: "wall_margin",
        params: ["outer_barrel.outer_wall_mm", "cooling_jacket_sleeve.channel_depth_mm"],
        minClearanceMm: 4.5,
        toleranceMm: 0.05,
      },
      {
        source: "outer_barrel",
        target: "end_bell_drive",
        kind: "bolt_pattern_match",
        params: ["outer_barrel.flange_bcd_mm", "end_bell_drive.flange_bcd_mm"],
        minClearanceMm: 0.0,
        toleranceMm: 0.02,
      },
      {
        source: "end_bell_drive",
        target: "resolver_mount",
        kind: "flange_flush",
        params: ["end_bell_drive.pilot_dia_mm", "resolver_mount.pilot_dia_mm"],
        minClearanceMm: 0.05,
        toleranceMm: 0.02,
      },
      {
        source: "outer_barrel",
        target: "hv_terminal_box",
        kind: "non_interference",
        params: ["outer_barrel.barrel_od_mm", "hv_terminal_box.boss_standoff_mm"],
        minClearanceMm: 2.0,
        toleranceMm: 0.05,
      },
    ],
    params: [
      {
        componentKey: "cooling_jacket_sleeve",
        paramName: "channel_depth_mm",
        baseValue: 4.8,
        candidateValue: 6.0,
        unit: "mm",
        minValue: 3.5,
        maxValue: 8.0,
      },
      {
        componentKey: "outer_barrel",
        paramName: "outer_wall_mm",
        baseValue: 5.8,
        candidateValue: 5.2,
        unit: "mm",
        minValue: 4.5,
        maxValue: 9.0,
      },
      {
        componentKey: "outer_barrel",
        paramName: "flange_bcd_mm",
        baseValue: 238.0,
        candidateValue: 238.0,
        unit: "mm",
        minValue: 236.0,
        maxValue: 240.0,
        isProtected: true,
      },
      {
        componentKey: "hv_terminal_box",
        paramName: "boss_standoff_mm",
        baseValue: 12.0,
        candidateValue: 13.5,
        unit: "mm",
        minValue: 8.0,
        maxValue: 20.0,
      },
    ],
    baseVolumeMm3: 1_215_000,
    baseMassKg: 3.28,
    candidateVolumeMm3: 1_194_200,
    candidateMassKg: 3.22,
    candidateStatus: "staged",
    candidateInterferences: 0,
    candidateValidationPassed: true,
    candidateMode: "parallel_swarm",
    candidateAgents: 2,
    changeRequest: {
      title: "ECN-MOT-519: Deepen Helical Water-Jacket Channel for Continuous Track Duty",
      prompt:
        "Deepen cooling_jacket_sleeve.channel_depth_mm to 6.0mm, adjust outer_barrel.outer_wall_mm to 5.2mm (>=4.5mm minimum), and extend hv_terminal_box.boss_standoff_mm to 13.5mm.",
      requester: "j.lin@datum.eng",
      allowedComponents: ["cooling_jacket_sleeve", "outer_barrel", "hv_terminal_box"],
      allowedParams: [
        "cooling_jacket_sleeve.channel_depth_mm",
        "outer_barrel.outer_wall_mm",
        "hv_terminal_box.boss_standoff_mm",
      ],
    },
    checks: [
      {
        name: "requested_water_jacket_depth",
        category: "requested_dim",
        passed: true,
        expected: "6.00 mm (+/-0.05)",
        actual: "6.00 mm",
        tolerance: 0.05,
        detail: "Helical channel cross-section expanded by 25%.",
      },
      {
        name: "outer_barrel_wall_margin",
        category: "clearance",
        passed: true,
        expected: ">= 4.50 mm",
        actual: "5.20 mm",
        tolerance: 0.05,
        detail: "Minimum casting wall thickness retains 0.70mm safety margin above floor.",
      },
      {
        name: "protected_flange_bcd",
        category: "protected_dim",
        passed: true,
        expected: "238.00 mm (immutable)",
        actual: "238.00 mm",
        tolerance: 0.001,
        detail: "Drive-end flange mounting bolt circle preserved.",
      },
      {
        name: "stator_housing_interference",
        category: "interference",
        passed: true,
        expected: "0 pairs",
        actual: "0 pairs",
        tolerance: 0.001,
        detail: "Zero interference across barrel, sleeve, end-bell, resolver, and HV box.",
      },
    ],
    audits: [
      {
        taskId: "ECN-MOT-519",
        actor: "swarm-worker-1",
        toolName: "cad.modify_parameter",
        resource: "motor-stator-housing/cooling_jacket_sleeve.channel_depth_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:param_bounds_check",
        reasoning: "Target 6.0mm within [3.5, 8.0]mm.",
      },
      {
        taskId: "ECN-MOT-519",
        actor: "swarm-worker-2",
        toolName: "cad.modify_parameter",
        resource: "motor-stator-housing/hv_terminal_box.boss_standoff_mm",
        operation: "modify_parameter",
        verdict: "allow",
        policyName: "ScopePolicy:param_bounds_check",
        reasoning: "Target 13.5mm within [8.0, 20.0]mm.",
      },
    ],
  },
];

export async function seedDatabase(): Promise<void> {
  for (const def of SEED_ASSEMBLIES) {
    const existing = await db
      .select()
      .from(assemblies)
      .where(eq(assemblies.slug, def.slug))
      .limit(1);

    if (existing.length > 0) {
      console.log(`[seed] skipping existing assembly ${def.slug}`);
      continue;
    }

    const assemblyId = crypto.randomUUID();
    const baseRevId = crypto.randomUUID();
    const candidateRevId = crypto.randomUUID();
    const crId = crypto.randomUUID();

    await db.insert(assemblies).values({
      id: assemblyId,
      slug: def.slug,
      name: def.name,
      family: def.family,
      backend: def.backend,
      sourcePath: def.sourcePath,
      currentRevisionId: null,
      currentVersion: 1,
      status: "active",
    });

    const compIdByKey = new Map<string, string>();
    for (const c of def.components) {
      const compId = crypto.randomUUID();
      compIdByKey.set(c.key, compId);
      await db.insert(components).values({
        id: compId,
        assemblyId,
        componentKey: c.key,
        name: c.name,
        ownerGroup: c.ownerGroup,
        material: c.material,
        metadataJson: c.metadata,
      });
    }

    for (const d of def.deps) {
      const srcId = compIdByKey.get(d.source);
      const tgtId = compIdByKey.get(d.target);
      if (!srcId || !tgtId) continue;
      await db.insert(componentDependencies).values({
        assemblyId,
        sourceComponentId: srcId,
        targetComponentId: tgtId,
        constraintKind: d.kind,
        paramsJson: d.params,
        minClearanceMm: d.minClearanceMm,
        toleranceMm: d.toleranceMm,
      });
    }

    // Baseline revision v1 (committed)
    const now = new Date();
    const tBase = new Date(now.getTime() - 1000 * 60 * 90);
    const tCand = new Date(now.getTime() - 1000 * 60 * 15);

    await db.insert(revisions).values({
      id: baseRevId,
      assemblyId,
      parentRevisionId: null,
      changeRequestId: null,
      version: 1,
      backend: def.backend,
      status: "committed",
      volumeMm3: def.baseVolumeMm3,
      massKg: def.baseMassKg,
      interferenceCount: 0,
      validationPassed: true,
      stepPath: null,
      stlPath: null,
      diffJson: {
        summary: "Seeded demo baseline (run seed_real_stl to export OpenCASCADE B-Rep STL/STEP)",
        demo_seed: true,
      },
      createdBy: "release-bot@datum.eng",
      createdAt: tBase,
      committedAt: tBase,
    });

    await db
      .update(assemblies)
      .set({ currentRevisionId: baseRevId, currentVersion: 1 })
      .where(eq(assemblies.id, assemblyId));

    // Baseline parameters
    for (const p of def.params) {
      const compId = compIdByKey.get(p.componentKey);
      if (!compId) continue;
      await db.insert(parameters).values({
        assemblyId,
        componentId: compId,
        revisionId: baseRevId,
        paramName: p.paramName,
        value: p.baseValue,
        unit: p.unit,
        minValue: p.minValue,
        maxValue: p.maxValue,
        isProtected: p.isProtected ?? false,
        nativeDimName: p.nativeDimName ?? null,
      });
    }

    // Change Request
    await db.insert(changeRequests).values({
      id: crId,
      assemblyId,
      title: def.changeRequest.title,
      prompt: def.changeRequest.prompt,
      requester: def.changeRequest.requester,
      status: def.candidateStatus === "rework_requested" ? "rework_requested" : "in_review",
      allowedComponentsJson: def.changeRequest.allowedComponents,
      allowedParamsJson: def.changeRequest.allowedParams,
      baseRevisionId: baseRevId,
      baseVersion: 1,
      createdAt: new Date(tCand.getTime() - 1000 * 60 * 5),
    });

    // Candidate revision v2
    const changedSummary: Record<string, { before: number; after: number; unit: string }> = {};
    for (const p of def.params) {
      const after = p.candidateValue ?? p.baseValue;
      if (Math.abs(after - p.baseValue) > 1e-9) {
        changedSummary[`${p.componentKey}.${p.paramName}`] = {
          before: p.baseValue,
          after,
          unit: p.unit,
        };
      }
    }

    await db.insert(revisions).values({
      id: candidateRevId,
      assemblyId,
      parentRevisionId: baseRevId,
      changeRequestId: crId,
      version: 2,
      backend: def.backend,
      status: def.candidateStatus,
      volumeMm3: def.candidateVolumeMm3,
      massKg: def.candidateMassKg,
      interferenceCount: def.candidateInterferences,
      validationPassed: def.candidateValidationPassed,
      stepPath: null,
      stlPath: null,
      diffJson: { changed_parameters: changedSummary, demo_seed: true },
      createdBy: def.candidateMode === "parallel_swarm" ? "datum-swarm" : "datum-agent",
      createdAt: tCand,
      committedAt: null,
    });

    // Candidate parameters
    for (const p of def.params) {
      const compId = compIdByKey.get(p.componentKey);
      if (!compId) continue;
      await db.insert(parameters).values({
        assemblyId,
        componentId: compId,
        revisionId: candidateRevId,
        paramName: p.paramName,
        value: p.candidateValue ?? p.baseValue,
        unit: p.unit,
        minValue: p.minValue,
        maxValue: p.maxValue,
        isProtected: p.isProtected ?? false,
        nativeDimName: p.nativeDimName ?? null,
      });
    }

    // Execution run
    await db.insert(executionRuns).values({
      changeRequestId: crId,
      revisionId: candidateRevId,
      mode: def.candidateMode,
      agentCount: def.candidateAgents,
      status: def.candidateValidationPassed ? "completed" : "validation_failed",
      wallClockMs: def.candidateMode === "parallel_swarm" ? 4120 : 6840,
      modelCalls: def.candidateMode === "parallel_swarm" ? 9 : 6,
      tokenUsage: def.candidateMode === "parallel_swarm" ? 18420 : 12650,
      errorMessage: def.candidateValidationPassed
        ? null
        : "Independent geometric validation detected solid interference",
      startedAt: new Date(tCand.getTime() - 7000),
      finishedAt: tCand,
    });

    // Validation results on candidate
    for (const chk of def.checks) {
      await db.insert(validationResults).values({
        revisionId: candidateRevId,
        checkName: chk.name,
        category: chk.category,
        passed: chk.passed,
        expectedVal: chk.expected,
        actualVal: chk.actual,
        tolerance: chk.tolerance,
        detail: chk.detail,
        createdAt: tCand,
      });
    }

    // Hash-chained audit events (starting from genesis hash for this assembly)
    let prevHash = GENESIS_HASH;
    for (let i = 0; i < def.audits.length; i++) {
      const a = def.audits[i];
      const payload = a.payload ?? { step: i + 1, backend: def.backend };
      const entryHash = computeAuditHash({
        prevHash,
        assemblyId,
        taskId: a.taskId,
        actor: a.actor,
        toolName: a.toolName,
        resource: a.resource,
        operation: a.operation,
        verdict: a.verdict,
        policyName: a.policyName,
        reasoning: a.reasoning,
        payload,
      });
      await db.insert(auditEvents).values({
        assemblyId,
        revisionId: candidateRevId,
        taskId: a.taskId,
        actor: a.actor,
        toolName: a.toolName,
        resource: a.resource,
        operation: a.operation,
        verdict: a.verdict,
        policyName: a.policyName,
        reasoning: a.reasoning,
        payloadJson: payload,
        prevHash,
        entryHash,
        createdAt: new Date(tCand.getTime() - (def.audits.length - i) * 1000),
      });
      prevHash = entryHash;
    }

    if (def.priorDecision) {
      await db.insert(reviewDecisions).values({
        revisionId: candidateRevId,
        changeRequestId: crId,
        reviewer: def.priorDecision.reviewer,
        decision: def.priorDecision.decision,
        comment: def.priorDecision.comment,
        createdAt: new Date(tCand.getTime() + 60_000),
      });
    }

    // Outbox event recording initial candidate staging
    await db.insert(outboxEvents).values({
      eventType: "revision.staged",
      aggregateId: assemblyId,
      payloadJson: {
        assembly_id: assemblyId,
        assembly_slug: def.slug,
        revision_id: candidateRevId,
        version: 2,
        validation_passed: def.candidateValidationPassed,
        interference_count: def.candidateInterferences,
      },
      createdAt: tCand,
    });

    console.log(`[seed] seeded assembly ${def.slug} (base=${baseRevId.slice(0, 8)}, cand=${candidateRevId.slice(0, 8)})`);
  }
}

if (require.main === module) {
  seedDatabase()
    .then(async () => {
      console.log("[seed] complete");
      await pool.end();
      process.exit(0);
    })
    .catch(async (err) => {
      console.error("[seed] failed:", err);
      await pool.end();
      process.exit(1);
    });
}
