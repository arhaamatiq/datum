"""Thirty parametric 3D OpenCASCADE mechanical assembly families across five domains.

Split policy:
- 10 ``dev`` families (2 per domain)
- 20 ``held_out`` families (4 per domain)
Zero overlap between dev and held_out. Every family constructs 3 to 6 distinct
real 3D B-Rep components via ``build123d`` with parametric bounds, protected
datums, and deterministic mating constraints.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from build123d import Align, Box, Compound, Cylinder, Pos, Rot, Shape

from datum_cad.schemas import (
    BoundingBox,
    ClearanceMeasurement,
    ComponentSpec,
    MatingConstraint,
    ParameterSpec,
    UnitKind,
)

# ---------------------------------------------------------------------------
# Fast, clean OpenCASCADE 3D CSG primitives (zero slow micro-fillets)
# ---------------------------------------------------------------------------

_CTR_MIN = (Align.CENTER, Align.CENTER, Align.MIN)
_CTR_CTR = (Align.CENTER, Align.CENTER, Align.CENTER)


def _subtract_all(base: Shape, tools: list[Shape]) -> Shape:
    if not tools:
        return base
    return base - tools


def _union_all(parts: list[Shape]) -> Shape:
    out = parts[0]
    for p in parts[1:]:
        out = out + p
    return out


def _plate_with_2_holes(
    w: float,
    d: float,
    t: float,
    hole_spacing: float,
    hole_dia: float,
    z0: float = 0.0,
    axis: str = "x",
    center_bore: float = 0.0,
) -> Shape:
    plate = Pos(0, 0, z0) * Box(w, d, t, align=_CTR_MIN)
    r = hole_dia / 2.0
    holes: list[Shape] = []
    if axis == "x":
        holes.append(Pos(-hole_spacing / 2.0, 0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
        holes.append(Pos(hole_spacing / 2.0, 0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
    else:
        holes.append(Pos(0, -hole_spacing / 2.0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
        holes.append(Pos(0, hole_spacing / 2.0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
    if center_bore > 0.0:
        holes.append(Pos(0, 0, z0 - 1.0) * Cylinder(center_bore / 2.0, t + 2.0, align=_CTR_MIN))
    return _subtract_all(plate, holes)


def _plate_with_4_holes(
    w: float,
    d: float,
    t: float,
    pitch_x: float,
    pitch_y: float,
    hole_dia: float,
    z0: float = 0.0,
    center_bore: float = 0.0,
) -> Shape:
    plate = Pos(0, 0, z0) * Box(w, d, t, align=_CTR_MIN)
    r = hole_dia / 2.0
    holes: list[Shape] = []
    for sx in (-0.5, 0.5):
        for sy in (-0.5, 0.5):
            holes.append(
                Pos(sx * pitch_x, sy * pitch_y, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN)
            )
    if center_bore > 0.0:
        holes.append(Pos(0, 0, z0 - 1.0) * Cylinder(center_bore / 2.0, t + 2.0, align=_CTR_MIN))
    return _subtract_all(plate, holes)


def _plate_with_2_slots(
    w: float,
    d: float,
    t: float,
    slot_spacing: float,
    slot_len: float,
    slot_w: float,
    z0: float = 0.0,
) -> Shape:
    plate = Pos(0, 0, z0) * Box(w, d, t, align=_CTR_MIN)
    r = slot_w / 2.0
    cutters: list[Shape] = []
    half_straight = max(0.0, (slot_len - slot_w) / 2.0)
    for sx in (-0.5, 0.5):
        cx = sx * slot_spacing
        if half_straight > 0.05:
            cutters.append(Pos(cx, 0, z0 - 1.0) * Box(2.0 * half_straight, slot_w, t + 2.0, align=_CTR_MIN))
        cutters.append(Pos(cx - half_straight, 0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
        cutters.append(Pos(cx + half_straight, 0, z0 - 1.0) * Cylinder(r, t + 2.0, align=_CTR_MIN))
    return _subtract_all(plate, cutters)


def _ring_flange(
    od: float,
    bore_dia: float,
    t: float,
    bcd: float,
    bolt_dia: float,
    num_bolts: int = 4,
    z0: float = 0.0,
    angle_offset_deg: float = 0.0,
) -> Shape:
    disc = Pos(0, 0, z0) * Cylinder(od / 2.0, t, align=_CTR_MIN)
    cuts: list[Shape] = []
    if bore_dia > 0.0:
        cuts.append(Pos(0, 0, z0 - 1.0) * Cylinder(bore_dia / 2.0, t + 2.0, align=_CTR_MIN))
    r_bolt = bolt_dia / 2.0
    r_bcd = bcd / 2.0
    for i in range(num_bolts):
        ang = math.radians(angle_offset_deg + i * (360.0 / num_bolts))
        cuts.append(
            Pos(r_bcd * math.cos(ang), r_bcd * math.sin(ang), z0 - 1.0)
            * Cylinder(r_bolt, t + 2.0, align=_CTR_MIN)
        )
    return _subtract_all(disc, cuts)


def _bolt_pair_compound(
    spacing: float,
    shank_dia: float,
    shank_len: float,
    head_dia: float,
    head_h: float,
    z_shank_start: float,
    axis: str = "x",
) -> Compound:
    bolts: list[Shape] = []
    for s in (-0.5, 0.5):
        x = s * spacing if axis == "x" else 0.0
        y = s * spacing if axis == "y" else 0.0
        shank = Pos(x, y, z_shank_start) * Cylinder(shank_dia / 2.0, shank_len, align=_CTR_MIN)
        head = Pos(x, y, z_shank_start + shank_len) * Cylinder(head_dia / 2.0, head_h, align=_CTR_MIN)
        bolts.append(shank + head)
    return Compound(bolts)


def _bolt_circle_compound(
    bcd: float,
    num_bolts: int,
    shank_dia: float,
    shank_len: float,
    head_dia: float,
    head_h: float,
    z_shank_start: float,
    angle_offset_deg: float = 0.0,
) -> Compound:
    bolts: list[Shape] = []
    r_bcd = bcd / 2.0
    for i in range(num_bolts):
        ang = math.radians(angle_offset_deg + i * (360.0 / num_bolts))
        x = r_bcd * math.cos(ang)
        y = r_bcd * math.sin(ang)
        shank = Pos(x, y, z_shank_start) * Cylinder(shank_dia / 2.0, shank_len, align=_CTR_MIN)
        head = Pos(x, y, z_shank_start + shank_len) * Cylinder(head_dia / 2.0, head_h, align=_CTR_MIN)
        bolts.append(shank + head)
    return Compound(bolts)


def _bolt_quad_compound(
    pitch_x: float,
    pitch_y: float,
    shank_dia: float,
    shank_len: float,
    head_dia: float,
    head_h: float,
    z_shank_start: float,
) -> Compound:
    bolts: list[Shape] = []
    for sx in (-0.5, 0.5):
        for sy in (-0.5, 0.5):
            x, y = sx * pitch_x, sy * pitch_y
            shank = Pos(x, y, z_shank_start) * Cylinder(shank_dia / 2.0, shank_len, align=_CTR_MIN)
            head = Pos(x, y, z_shank_start + shank_len) * Cylinder(head_dia / 2.0, head_h, align=_CTR_MIN)
            bolts.append(shank + head)
    return Compound(bolts)


def _tray_shell(
    outer_w: float,
    outer_d: float,
    outer_h: float,
    wall_t: float,
    floor_t: float,
    z0: float = 0.0,
) -> Shape:
    outer = Pos(0, 0, z0) * Box(outer_w, outer_d, outer_h, align=_CTR_MIN)
    inner_w = max(4.0, outer_w - 2.0 * wall_t)
    inner_d = max(4.0, outer_d - 2.0 * wall_t)
    pocket_h = max(2.0, outer_h - floor_t + 2.0)
    pocket = Pos(0, 0, z0 + floor_t) * Box(inner_w, inner_d, pocket_h, align=_CTR_MIN)
    return outer - pocket


def _finned_base(
    w: float,
    d: float,
    base_t: float,
    fin_h: float,
    fin_t: float,
    fin_count: int = 5,
    z0: float = 0.0,
) -> Shape:
    parts: list[Shape] = [Pos(0, 0, z0) * Box(w, d, base_t, align=_CTR_MIN)]
    if fin_count >= 2:
        span = w - fin_t - 4.0
        for i in range(fin_count):
            x = -span / 2.0 + i * (span / (fin_count - 1))
            parts.append(Pos(x, 0, z0 + base_t) * Box(fin_t, d - 4.0, fin_h, align=_CTR_MIN))
    return _union_all(parts)


# ---------------------------------------------------------------------------
# Parameter & Constraint Spec Helpers
# ---------------------------------------------------------------------------

def _p(
    comp: str,
    name: str,
    value: float,
    lo: float,
    hi: float,
    desc: str,
    protected: bool = False,
    unit: UnitKind = UnitKind.MM,
) -> ParameterSpec:
    return ParameterSpec(
        name=name,
        component=comp,
        value=float(value),
        unit=unit,
        min_value=float(lo),
        max_value=float(hi),
        protected=protected,
        description=desc,
        native_dim_name=f"D_{name}@Sketch1@{comp}.Part",
    )


def _comp(
    cid: str,
    name: str,
    owner_group: str,
    material: str,
    density: float,
    features: list[str],
    params: list[ParameterSpec],
) -> ComponentSpec:
    return ComponentSpec(
        id=cid,
        name=name,
        owner_group=owner_group,
        material=material,
        density_kg_m3=density,
        feature_names=features,
        parameters={ps.name: ps for ps in params},
    )


@dataclass(frozen=True)
class ConstraintFormula:
    """Deterministic engineering evaluation rule paired with a MatingConstraint."""

    constraint: MatingConstraint
    evaluator: Callable[[dict[str, float], dict[str, BoundingBox]], tuple[float, str]]


@dataclass
class AssemblyFamilyDef:
    """Complete parametric definition + real 3D OCCT geometry builder for one family."""

    family_id: str
    display_name: str
    domain: str
    split: str  # "dev" | "held_out"
    description: str
    components: list[ComponentSpec]
    constraint_formulas: list[ConstraintFormula]
    build_solids: Callable[[dict[str, float]], dict[str, Shape]]
    owned_components: list[str] = field(default_factory=list)
    unowned_components: list[str] = field(default_factory=list)
    coupled_param_groups: list[list[str]] = field(default_factory=list)
    primary_resize_param: str = ""
    secondary_resize_param: str = ""
    protected_datum_param: str = ""
    infeasible_param: str = ""
    infeasible_target: float = 0.0

    @property
    def constraints(self) -> list[MatingConstraint]:
        return [cf.constraint for cf in self.constraint_formulas]

    def default_parameters(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for c in self.components:
            for pname, ps in c.parameters.items():
                out[f"{c.id}.{pname}"] = ps.value
        return out

    def parameter_specs(self) -> dict[str, ParameterSpec]:
        out: dict[str, ParameterSpec] = {}
        for c in self.components:
            for pname, ps in c.parameters.items():
                out[f"{c.id}.{pname}"] = ps
        return out

    def protected_parameters(self) -> list[str]:
        return [
            f"{c.id}.{pname}"
            for c in self.components
            for pname, ps in c.parameters.items()
            if ps.protected
        ]

    def evaluate_clearances(
        self,
        params: dict[str, float],
        bboxes: dict[str, BoundingBox],
    ) -> list[ClearanceMeasurement]:
        results: list[ClearanceMeasurement] = []
        for cf in self.constraint_formulas:
            c = cf.constraint
            measured, detail = cf.evaluator(params, bboxes)
            passed = measured >= (c.min_clearance_mm - 1e-6)
            if c.max_clearance_mm is not None and measured > (c.max_clearance_mm + 1e-6):
                passed = False
            if c.kind == "bolt_pattern_match":
                passed = measured <= (c.tolerance_mm + 1e-6)
            results.append(
                ClearanceMeasurement(
                    constraint_id=c.id,
                    component_a=c.component_a,
                    component_b=c.component_b,
                    measured_mm=round(measured, 4),
                    required_min_mm=c.min_clearance_mm,
                    required_max_mm=c.max_clearance_mm,
                    passed=passed,
                    detail=detail,
                )
            )
        return results


# ---------------------------------------------------------------------------
# Reusable Constraint Formula Constructors
# ---------------------------------------------------------------------------

def _c_bolt_match(cid: str, comp_a: str, param_a: str, comp_b: str, param_b: str, tol: float = 0.05) -> ConstraintFormula:
    qa, qb = f"{comp_a}.{param_a}", f"{comp_b}.{param_b}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="bolt_pattern_match",
            component_a=comp_a,
            component_b=comp_b,
            params_involved=[qa, qb],
            min_clearance_mm=0.0,
            max_clearance_mm=tol,
            tolerance_mm=tol,
            description=f"Bolt pattern pitch alignment between {qa} and {qb}",
        ),
        evaluator=lambda p, _b, a=qa, b=qb: (
            abs(p[a] - p[b]),
            f"|{a}({p[a]:.2f}) - {b}({p[b]:.2f})| = {abs(p[a] - p[b]):.3f} mm",
        ),
    )


def _c_wall_margin_span(
    cid: str,
    comp: str,
    outer_param: str,
    spacing_param: str,
    hole_dia_param: str,
    min_margin: float = 6.0,
) -> ConstraintFormula:
    qo, qs, qd = f"{comp}.{outer_param}", f"{comp}.{spacing_param}", f"{comp}.{hole_dia_param}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="wall_margin",
            component_a=comp,
            component_b=comp,
            params_involved=[qo, qs, qd],
            min_clearance_mm=min_margin,
            description=f"Minimum edge ligament ({qo} - {qs} - {qd})/2 >= {min_margin} mm",
        ),
        evaluator=lambda p, _b, o=qo, s=qs, d=qd: (
            (p[o] - p[s] - p[d]) / 2.0,
            f"({p[o]:.2f} - {p[s]:.2f} - {p[d]:.2f})/2 = {(p[o] - p[s] - p[d]) / 2.0:.3f} mm",
        ),
    )


def _c_radial_wall_margin(
    cid: str,
    comp: str,
    od_param: str,
    inner_param: str,
    min_wall: float = 5.0,
    extra_hole_param: str | None = None,
) -> ConstraintFormula:
    qo, qi = f"{comp}.{od_param}", f"{comp}.{inner_param}"
    params_inv = [qo, qi] + ([f"{comp}.{extra_hole_param}"] if extra_hole_param else [])

    def _eval(p: dict[str, float], _b: dict[str, BoundingBox]) -> tuple[float, str]:
        if extra_hole_param:
            qh = f"{comp}.{extra_hole_param}"
            val = (p[qo] - p[qi] - p[qh]) / 2.0
            return val, f"({p[qo]:.2f} - {p[qi]:.2f} - {p[qh]:.2f})/2 = {val:.3f} mm"
        val = (p[qo] - p[qi]) / 2.0
        return val, f"({p[qo]:.2f} - {p[qi]:.2f})/2 = {val:.3f} mm"

    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="wall_margin",
            component_a=comp,
            component_b=comp,
            params_involved=params_inv,
            min_clearance_mm=min_wall,
            description=f"Radial wall thickness >= {min_wall} mm on {comp}",
        ),
        evaluator=_eval,
    )


def _c_shaft_bore(
    cid: str,
    bore_comp: str,
    bore_param: str,
    shaft_comp: str,
    shaft_param: str,
    min_clr: float = 0.2,
    max_clr: float | None = 5.0,
) -> ConstraintFormula:
    qb, qs = f"{bore_comp}.{bore_param}", f"{shaft_comp}.{shaft_param}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="shaft_bore_clearance",
            component_a=bore_comp,
            component_b=shaft_comp,
            params_involved=[qb, qs],
            min_clearance_mm=min_clr,
            max_clearance_mm=max_clr,
            description=f"Radial shaft/bore clearance ({qb} - {qs})/2 in [{min_clr}, {max_clr}] mm",
        ),
        evaluator=lambda p, _b, b=qb, s=qs: (
            (p[b] - p[s]) / 2.0,
            f"({p[b]:.2f} - {p[s]:.2f})/2 = {(p[b] - p[s]) / 2.0:.3f} mm",
        ),
    )


def _c_envelope_max(
    cid: str,
    comp: str,
    param: str,
    max_limit: float,
    min_margin: float = 0.0,
) -> ConstraintFormula:
    qp = f"{comp}.{param}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="envelope_fit",
            component_a=comp,
            component_b="assembly_envelope",
            params_involved=[qp],
            min_clearance_mm=min_margin,
            description=f"Envelope limit {qp} <= {max_limit:.1f} mm",
        ),
        evaluator=lambda p, _b, q=qp, lim=max_limit: (
            lim - p[q],
            f"envelope {lim:.2f} - {q}({p[q]:.2f}) = {lim - p[q]:.3f} mm",
        ),
    )


def _c_pocket_clearance(
    cid: str,
    outer_comp: str,
    outer_dim: str,
    wall_dim: str,
    inner_comp: str,
    inner_dim: str,
    min_clr: float = 2.0,
) -> ConstraintFormula:
    qo, qw, qi = f"{outer_comp}.{outer_dim}", f"{outer_comp}.{wall_dim}", f"{inner_comp}.{inner_dim}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind="thermal_clearance",
            component_a=outer_comp,
            component_b=inner_comp,
            params_involved=[qo, qw, qi],
            min_clearance_mm=min_clr,
            description=f"Internal pocket clearance per side >= {min_clr} mm",
        ),
        evaluator=lambda p, _b, o=qo, w=qw, i=qi: (
            (p[o] - 2.0 * p[w] - p[i]) / 2.0,
            f"({p[o]:.2f} - 2*{p[w]:.2f} - {p[i]:.2f})/2 = {(p[o] - 2.0 * p[w] - p[i]) / 2.0:.3f} mm",
        ),
    )


def _c_diff_min(
    cid: str,
    kind: str,
    comp_a: str,
    param_a: str,
    comp_b: str,
    param_b: str,
    min_clr: float,
    scale: float = 1.0,
    offset: float = 0.0,
    desc: str = "",
) -> ConstraintFormula:
    qa, qb = f"{comp_a}.{param_a}", f"{comp_b}.{param_b}"
    return ConstraintFormula(
        constraint=MatingConstraint(
            id=cid,
            kind=kind,
            component_a=comp_a,
            component_b=comp_b,
            params_involved=[qa, qb],
            min_clearance_mm=min_clr,
            description=desc or f"{kind}: ({qa} - {qb})*{scale} + {offset} >= {min_clr}",
        ),
        evaluator=lambda p, _b, a=qa, b=qb, sc=scale, off=offset: (
            (p[a] - p[b]) * sc + off,
            f"({p[a]:.2f} - {p[b]:.2f})*{sc} + {off:.2f} = {(p[a] - p[b]) * sc + off:.3f} mm",
        ),
    )


# ---------------------------------------------------------------------------
# Domain 1: Mounting Brackets & Gusset Plates (6 families: 2 dev, 4 held_out)
# ---------------------------------------------------------------------------

def _family_l_bracket() -> AssemblyFamilyDef:
    components = [
        _comp(
            "mount_plate", "Base Mount Plate", "frame", "6061-T6 Aluminum", 2700.0,
            ["BaseExtrude", "MountHoles"],
            [
                _p("mount_plate", "width_mm", 140.0, 100.0, 220.0, "Base plate X width"),
                _p("mount_plate", "depth_mm", 90.0, 70.0, 140.0, "Base plate Y depth"),
                _p("mount_plate", "thickness_mm", 12.0, 8.0, 20.0, "Protected datum thickness", protected=True),
                _p("mount_plate", "bolt_spacing_mm", 90.0, 60.0, 160.0, "Base plate mounting bolt pitch"),
                _p("mount_plate", "hole_dia_mm", 10.0, 8.5, 14.0, "Base plate bolt clearance hole"),
            ],
        ),
        _comp(
            "l_bracket", "L-Bracket Body", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["HorizontalFlange", "VerticalWall", "BaseMountHoles", "LoadHole"],
            [
                _p("l_bracket", "width_mm", 120.0, 85.0, 200.0, "Bracket X width"),
                _p("l_bracket", "flange_depth_mm", 64.0, 45.0, 95.0, "Horizontal foot Y depth"),
                _p("l_bracket", "wall_height_mm", 75.0, 50.0, 130.0, "Vertical wall Z height"),
                _p("l_bracket", "thickness_mm", 10.0, 6.0, 18.0, "Bracket plate thickness"),
                _p("l_bracket", "bolt_spacing_mm", 90.0, 60.0, 160.0, "Bracket foot bolt pitch"),
                _p("l_bracket", "hole_dia_mm", 10.0, 8.5, 14.0, "Bracket foot hole diameter"),
            ],
        ),
        _comp(
            "gusset_rib", "Triangular Stiffener Rib", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["RibWeb"],
            [
                _p("gusset_rib", "rib_thickness_mm", 8.0, 4.0, 16.0, "Stiffener rib X thickness"),
                _p("gusset_rib", "rib_depth_mm", 36.0, 20.0, 60.0, "Stiffener rib Y depth"),
                _p("gusset_rib", "rib_height_mm", 45.0, 25.0, 85.0, "Stiffener rib Z height"),
            ],
        ),
        _comp(
            "fastener_set", "M8 Mounting Bolts", "hardware", "12.9 Alloy Steel", 7850.0,
            ["BoltPair"],
            [
                _p("fastener_set", "bolt_dia_mm", 8.0, 6.0, 10.0, "M8 fastener shank diameter", protected=True),
                _p("fastener_set", "bolt_spacing_mm", 90.0, 60.0, 160.0, "Fastener pair spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        pt = p["mount_plate.thickness_mm"]
        bt = p["l_bracket.thickness_mm"]
        fd = p["l_bracket.flange_depth_mm"]
        bw = p["l_bracket.width_mm"]
        wh = p["l_bracket.wall_height_mm"]

        base = _plate_with_2_holes(
            p["mount_plate.width_mm"], p["mount_plate.depth_mm"], pt,
            p["mount_plate.bolt_spacing_mm"], p["mount_plate.hole_dia_mm"], z0=0.0,
        )
        foot = _plate_with_2_holes(
            bw, fd, bt, p["l_bracket.bolt_spacing_mm"], p["l_bracket.hole_dia_mm"], z0=pt,
        )
        wall_y = fd / 2.0 - bt / 2.0
        wall = Pos(0, wall_y, pt + bt) * Box(bw, bt, wh - bt, align=_CTR_MIN)
        bracket = foot + wall

        # Rib sits in front of the vertical wall on top of the horizontal foot
        rd = p["gusset_rib.rib_depth_mm"]
        rh = p["gusset_rib.rib_height_mm"]
        rt = p["gusset_rib.rib_thickness_mm"]
        rib_y = (fd / 2.0 - bt) - rd / 2.0 - 0.5
        rib = Pos(0, rib_y, pt + bt + 0.1) * Box(rt, rd, rh, align=_CTR_MIN)

        bolts = _bolt_pair_compound(
            p["fastener_set.bolt_spacing_mm"],
            p["fastener_set.bolt_dia_mm"],
            pt + bt + 0.2,
            p["fastener_set.bolt_dia_mm"] * 1.6,
            6.0,
            z_shank_start=0.0,
        )
        return {
            "mount_plate": base,
            "l_bracket": bracket,
            "gusset_rib": rib,
            "fastener_set": bolts,
        }

    formulas = [
        _c_bolt_match("c_bolt_bracket_base", "l_bracket", "bolt_spacing_mm", "mount_plate", "bolt_spacing_mm"),
        _c_bolt_match("c_bolt_bracket_fastener", "l_bracket", "bolt_spacing_mm", "fastener_set", "bolt_spacing_mm"),
        _c_wall_margin_span("c_bracket_edge", "l_bracket", "width_mm", "bolt_spacing_mm", "hole_dia_mm", min_margin=8.0),
        _c_wall_margin_span("c_base_edge", "mount_plate", "width_mm", "bolt_spacing_mm", "hole_dia_mm", min_margin=10.0),
        _c_diff_min("c_rib_fits_foot", "envelope_fit", "l_bracket", "flange_depth_mm", "gusset_rib", "rib_depth_mm", min_clr=14.0),
        _c_diff_min("c_rib_fits_wall", "envelope_fit", "l_bracket", "wall_height_mm", "gusset_rib", "rib_height_mm", min_clr=12.0),
    ]
    return AssemblyFamilyDef(
        family_id="l_bracket",
        display_name="Structural L-Bracket & Gusset Assembly",
        domain="brackets_gussets",
        split="dev",
        description="Bolted structural L-bracket with base mount plate, stiffener rib, and M8 hardware.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["l_bracket", "gusset_rib", "fastener_set"],
        unowned_components=["mount_plate"],
        coupled_param_groups=[["l_bracket.width_mm", "l_bracket.bolt_spacing_mm", "fastener_set.bolt_spacing_mm"]],
        primary_resize_param="l_bracket.wall_height_mm",
        secondary_resize_param="gusset_rib.rib_height_mm",
        protected_datum_param="mount_plate.thickness_mm",
        infeasible_param="l_bracket.bolt_spacing_mm",
        infeasible_target=112.0,
    )


def _family_u_clevis() -> AssemblyFamilyDef:
    components = [
        _comp(
            "clevis_yoke", "U-Clevis Yoke", "bracket_team", "4140 Alloy Steel", 7850.0,
            ["BaseWeb", "LeftEar", "RightEar", "PinBores"],
            [
                _p("clevis_yoke", "ear_gap_mm", 34.0, 24.0, 60.0, "Inner spacing between clevis ears"),
                _p("clevis_yoke", "ear_thickness_mm", 12.0, 8.0, 20.0, "Single ear wall thickness"),
                _p("clevis_yoke", "ear_height_mm", 55.0, 40.0, 90.0, "Ear height above base web"),
                _p("clevis_yoke", "depth_mm", 46.0, 34.0, 75.0, "Clevis Y depth"),
                _p("clevis_yoke", "pin_bore_dia_mm", 16.5, 12.5, 24.5, "Clevis pin bore diameter"),
                _p("clevis_yoke", "base_thickness_mm", 14.0, 10.0, 22.0, "Protected mounting base thickness", protected=True),
            ],
        ),
        _comp(
            "rod_tang", "Actuator Rod Tang", "linkage", "4140 Alloy Steel", 7850.0,
            ["TangBlade", "TangBore"],
            [
                _p("rod_tang", "tang_thickness_mm", 28.0, 18.0, 46.0, "Tang thickness inside clevis ears"),
                _p("rod_tang", "tang_width_mm", 38.0, 28.0, 56.0, "Tang Y width"),
                _p("rod_tang", "tang_length_mm", 65.0, 45.0, 110.0, "Tang length extending upward"),
                _p("rod_tang", "pin_bore_dia_mm", 16.5, 12.5, 24.5, "Tang pin bore diameter"),
            ],
        ),
        _comp(
            "clevis_pin", "Shear Clevis Pin", "hardware", "17-4PH Stainless", 7800.0,
            ["PinShaft", "PinHead"],
            [
                _p("clevis_pin", "pin_dia_mm", 16.0, 12.0, 24.0, "Clevis pin nominal diameter"),
                _p("clevis_pin", "pin_length_mm", 68.0, 50.0, 110.0, "Clevis pin overall shaft length"),
            ],
        ),
        _comp(
            "retainer_collar", "Retaining Collar", "hardware", "6061-T6 Aluminum", 2700.0,
            ["CollarRing"],
            [
                _p("retainer_collar", "collar_od_mm", 28.0, 22.0, 40.0, "Retainer collar outer diameter"),
                _p("retainer_collar", "collar_width_mm", 8.0, 5.0, 14.0, "Retainer collar axial width"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        gap = p["clevis_yoke.ear_gap_mm"]
        et = p["clevis_yoke.ear_thickness_mm"]
        eh = p["clevis_yoke.ear_height_mm"]
        d = p["clevis_yoke.depth_mm"]
        bt = p["clevis_yoke.base_thickness_mm"]
        pin_z = bt + eh * 0.55
        total_w = gap + 2.0 * et
        bore_r = p["clevis_yoke.pin_bore_dia_mm"] / 2.0

        base = Box(total_w, d, bt, align=_CTR_MIN)
        left_ear = Pos(-(gap / 2.0 + et / 2.0), 0, bt) * Box(et, d, eh, align=_CTR_MIN)
        right_ear = Pos(gap / 2.0 + et / 2.0, 0, bt) * Box(et, d, eh, align=_CTR_MIN)
        pin_cut = Pos(-total_w / 2.0 - 2.0, 0, pin_z) * Rot(0, 90, 0) * Cylinder(bore_r, total_w + 4.0, align=_CTR_MIN)
        yoke = (base + left_ear + right_ear) - pin_cut

        tt = p["rod_tang.tang_thickness_mm"]
        tw = p["rod_tang.tang_width_mm"]
        tl = p["rod_tang.tang_length_mm"]
        tang_z0 = pin_z - tw * 0.45
        tang_box = Pos(0, 0, tang_z0) * Box(tt, tw, tl, align=_CTR_MIN)
        tang_cut = Pos(-tt / 2.0 - 2.0, 0, pin_z) * Rot(0, 90, 0) * Cylinder(
            p["rod_tang.pin_bore_dia_mm"] / 2.0, tt + 4.0, align=_CTR_MIN
        )
        tang = tang_box - tang_cut

        pin_r = p["clevis_pin.pin_dia_mm"] / 2.0
        pin_l = p["clevis_pin.pin_length_mm"]
        pin_x0 = -total_w / 2.0 - 4.0
        pin = (
            Pos(pin_x0 - 5.0, 0, pin_z) * Rot(0, 90, 0) * Cylinder(pin_r * 1.4, 5.0, align=_CTR_MIN)
            + Pos(pin_x0, 0, pin_z) * Rot(0, 90, 0) * Cylinder(pin_r, pin_l, align=_CTR_MIN)
        )

        cw = p["retainer_collar.collar_width_mm"]
        cod = p["retainer_collar.collar_od_mm"]
        collar_x = total_w / 2.0 + 1.0
        collar_outer = Pos(collar_x, 0, pin_z) * Rot(0, 90, 0) * Cylinder(cod / 2.0, cw, align=_CTR_MIN)
        collar_inner = Pos(collar_x - 1.0, 0, pin_z) * Rot(0, 90, 0) * Cylinder(pin_r + 0.15, cw + 2.0, align=_CTR_MIN)
        collar = collar_outer - collar_inner

        return {
            "clevis_yoke": yoke,
            "rod_tang": tang,
            "clevis_pin": pin,
            "retainer_collar": collar,
        }

    formulas = [
        _c_diff_min("c_ear_tang_gap", "wall_margin", "clevis_yoke", "ear_gap_mm", "rod_tang", "tang_thickness_mm", min_clr=2.0, scale=0.5),
        _c_shaft_bore("c_yoke_pin_clr", "clevis_yoke", "pin_bore_dia_mm", "clevis_pin", "pin_dia_mm", min_clr=0.15, max_clr=1.5),
        _c_shaft_bore("c_tang_pin_clr", "rod_tang", "pin_bore_dia_mm", "clevis_pin", "pin_dia_mm", min_clr=0.15, max_clr=1.5),
        _c_radial_wall_margin("c_ear_depth_margin", "clevis_yoke", "depth_mm", "pin_bore_dia_mm", min_wall=8.0),
        _c_radial_wall_margin("c_collar_wall", "retainer_collar", "collar_od_mm", "collar_width_mm", min_wall=4.0),
    ]
    return AssemblyFamilyDef(
        family_id="u_clevis",
        display_name="Actuator U-Clevis & Shear Pin Joint",
        domain="brackets_gussets",
        split="dev",
        description="Double-shear U-clevis yoke, mating rod tang, hardened shear pin, and retaining collar.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["clevis_yoke", "clevis_pin", "retainer_collar"],
        unowned_components=["rod_tang"],
        coupled_param_groups=[["clevis_yoke.pin_bore_dia_mm", "clevis_pin.pin_dia_mm"]],
        primary_resize_param="clevis_yoke.ear_height_mm",
        secondary_resize_param="clevis_yoke.ear_gap_mm",
        protected_datum_param="clevis_yoke.base_thickness_mm",
        infeasible_param="clevis_yoke.ear_gap_mm",
        infeasible_target=25.0,
    )


def _family_slotted_motor_bracket() -> AssemblyFamilyDef:
    components = [
        _comp(
            "chassis_rail", "Chassis Mounting Rail", "chassis", "6061-T6 Aluminum", 2700.0,
            ["RailBase", "TappedHoles"],
            [
                _p("chassis_rail", "width_mm", 150.0, 110.0, 220.0, "Chassis rail width"),
                _p("chassis_rail", "depth_mm", 80.0, 60.0, 120.0, "Chassis rail depth"),
                _p("chassis_rail", "thickness_mm", 12.0, 8.0, 18.0, "Protected chassis datum", protected=True),
                _p("chassis_rail", "bolt_spacing_mm", 96.0, 70.0, 160.0, "Chassis tapped hole pitch"),
                _p("chassis_rail", "hole_dia_mm", 9.0, 7.5, 12.0, "Chassis tapped hole pilot"),
            ],
        ),
        _comp(
            "motor_bracket", "Slotted NEMA Motor Bracket", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["SlottedFoot", "MotorFaceplate", "PilotBore"],
            [
                _p("motor_bracket", "width_mm", 136.0, 100.0, 210.0, "Slotted foot width"),
                _p("motor_bracket", "foot_depth_mm", 62.0, 45.0, 95.0, "Slotted foot depth"),
                _p("motor_bracket", "face_height_mm", 84.0, 62.0, 125.0, "Motor faceplate height"),
                _p("motor_bracket", "thickness_mm", 10.0, 6.0, 16.0, "Bracket plate thickness"),
                _p("motor_bracket", "slot_spacing_mm", 96.0, 70.0, 160.0, "Adjustment slot center spacing"),
                _p("motor_bracket", "slot_length_mm", 20.0, 12.0, 32.0, "Slot adjustment length"),
                _p("motor_bracket", "slot_width_mm", 9.0, 7.5, 12.0, "Slot clearance width"),
                _p("motor_bracket", "pilot_bore_dia_mm", 38.5, 30.0, 54.0, "Motor pilot bore diameter"),
            ],
        ),
        _comp(
            "motor_pilot", "Servo Motor Housing", "actuator", "ADC12 Aluminum", 2740.0,
            ["MotorBody", "PilotBoss"],
            [
                _p("motor_pilot", "pilot_od_mm", 38.0, 29.0, 52.0, "Motor centering pilot OD"),
                _p("motor_pilot", "body_width_mm", 56.0, 42.0, 82.0, "Motor square body size"),
                _p("motor_pilot", "body_length_mm", 68.0, 45.0, 110.0, "Motor body axial length"),
            ],
        ),
        _comp(
            "rail_bolts", "Slot Clamping Bolts", "hardware", "12.9 Alloy Steel", 7850.0,
            ["ClampingBolts"],
            [
                _p("rail_bolts", "bolt_dia_mm", 7.5, 6.0, 10.0, "Clamping bolt diameter", protected=True),
                _p("rail_bolts", "bolt_spacing_mm", 96.0, 70.0, 160.0, "Clamping bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rt = p["chassis_rail.thickness_mm"]
        bt = p["motor_bracket.thickness_mm"]
        fd = p["motor_bracket.foot_depth_mm"]
        bw = p["motor_bracket.width_mm"]
        fh = p["motor_bracket.face_height_mm"]

        rail = _plate_with_2_holes(
            p["chassis_rail.width_mm"], p["chassis_rail.depth_mm"], rt,
            p["chassis_rail.bolt_spacing_mm"], p["chassis_rail.hole_dia_mm"], z0=0.0,
        )
        foot = _plate_with_2_slots(
            bw, fd, bt, p["motor_bracket.slot_spacing_mm"],
            p["motor_bracket.slot_length_mm"], p["motor_bracket.slot_width_mm"], z0=rt,
        )
        face_y = fd / 2.0 - bt / 2.0
        face_z = rt + bt
        face = Pos(0, face_y, face_z) * Box(bw, bt, fh, align=_CTR_MIN)
        pilot_z = face_z + fh * 0.52
        bore_cut = (
            Pos(0, face_y - bt / 2.0 - 2.0, pilot_z)
            * Rot(-90, 0, 0)
            * Cylinder(p["motor_bracket.pilot_bore_dia_mm"] / 2.0, bt + 4.0, align=_CTR_MIN)
        )
        bracket = (foot + face) - bore_cut

        mbw = p["motor_pilot.body_width_mm"]
        mbl = p["motor_pilot.body_length_mm"]
        pod = p["motor_pilot.pilot_od_mm"]
        # Motor body mounts behind the faceplate (+Y side) with pilot boss entering bore
        face_back_y = fd / 2.0 + 0.2
        motor_body = Pos(0, face_back_y + mbl / 2.0, pilot_z - mbw / 2.0) * Box(mbw, mbl, mbw, align=_CTR_MIN)
        pilot_boss = (
            Pos(0, face_back_y - bt * 0.6, pilot_z)
            * Rot(-90, 0, 0)
            * Cylinder(pod / 2.0, bt * 0.6 + 0.5, align=_CTR_MIN)
        )
        motor = motor_body + pilot_boss

        bolts = _bolt_pair_compound(
            p["rail_bolts.bolt_spacing_mm"], p["rail_bolts.bolt_dia_mm"],
            rt + bt + 0.2, p["rail_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {
            "chassis_rail": rail,
            "motor_bracket": bracket,
            "motor_pilot": motor,
            "rail_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_slot_rail_match", "motor_bracket", "slot_spacing_mm", "chassis_rail", "bolt_spacing_mm"),
        _c_bolt_match("c_slot_bolt_match", "motor_bracket", "slot_spacing_mm", "rail_bolts", "bolt_spacing_mm"),
        _c_shaft_bore("c_motor_pilot_clr", "motor_bracket", "pilot_bore_dia_mm", "motor_pilot", "pilot_od_mm", min_clr=0.15, max_clr=2.0),
        _c_wall_margin_span("c_foot_slot_margin", "motor_bracket", "width_mm", "slot_spacing_mm", "slot_length_mm", min_margin=8.0),
        _c_diff_min("c_face_clears_motor", "wall_margin", "motor_bracket", "face_height_mm", "motor_pilot", "body_width_mm", min_clr=10.0),
    ]
    return AssemblyFamilyDef(
        family_id="slotted_motor_bracket",
        display_name="Slotted Servo Motor Mounting Bracket",
        domain="brackets_gussets",
        split="held_out",
        description="Belt-tensioning slotted NEMA servo bracket with chassis rail, motor pilot boss, and fasteners.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["motor_bracket", "rail_bolts"],
        unowned_components=["chassis_rail", "motor_pilot"],
        coupled_param_groups=[["motor_bracket.width_mm", "motor_bracket.slot_spacing_mm", "rail_bolts.bolt_spacing_mm"]],
        primary_resize_param="motor_bracket.face_height_mm",
        secondary_resize_param="motor_bracket.width_mm",
        protected_datum_param="chassis_rail.thickness_mm",
        infeasible_param="motor_bracket.pilot_bore_dia_mm",
        infeasible_target=35.0,
    )


def _family_ribbed_gusset() -> AssemblyFamilyDef:
    components = [
        _comp(
            "column_post", "Structural Column Post", "frame", "A36 Structural Steel", 7850.0,
            ["PostProfile", "PostBoltHoles"],
            [
                _p("column_post", "width_mm", 80.0, 60.0, 120.0, "Column width"),
                _p("column_post", "depth_mm", 80.0, 60.0, 120.0, "Column depth"),
                _p("column_post", "height_mm", 150.0, 110.0, 220.0, "Protected column height datum", protected=True),
                _p("column_post", "bolt_spacing_mm", 52.0, 36.0, 84.0, "Column flange bolt pitch"),
            ],
        ),
        _comp(
            "gusset_plate", "Ribbed Corner Gusset", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["BaseFlange", "TwinRibs"],
            [
                _p("gusset_plate", "base_width_mm", 130.0, 95.0, 200.0, "Gusset base width"),
                _p("gusset_plate", "base_depth_mm", 86.0, 64.0, 130.0, "Gusset base depth"),
                _p("gusset_plate", "base_thickness_mm", 12.0, 8.0, 20.0, "Gusset base plate thickness"),
                _p("gusset_plate", "rib_height_mm", 68.0, 40.0, 145.0, "Twin stiffener rib height"),
                _p("gusset_plate", "rib_thickness_mm", 10.0, 6.0, 18.0, "Twin rib wall thickness"),
                _p("gusset_plate", "bolt_spacing_mm", 94.0, 68.0, 150.0, "Floor anchor bolt spacing"),
                _p("gusset_plate", "hole_dia_mm", 11.0, 9.0, 15.0, "Floor anchor bolt hole"),
            ],
        ),
        _comp(
            "floor_pad", "Anchored Floor Pad", "bracket_team", "A36 Structural Steel", 7850.0,
            ["FloorPlate", "AnchorHoles"],
            [
                _p("floor_pad", "width_mm", 150.0, 110.0, 220.0, "Floor pad width"),
                _p("floor_pad", "depth_mm", 100.0, 76.0, 145.0, "Floor pad depth"),
                _p("floor_pad", "thickness_mm", 10.0, 6.0, 16.0, "Floor pad thickness"),
                _p("floor_pad", "bolt_spacing_mm", 94.0, 68.0, 150.0, "Floor pad anchor bolt pitch"),
            ],
        ),
        _comp(
            "anchor_bolts", "M10 Anchor Bolts", "hardware", "10.9 Alloy Steel", 7850.0,
            ["AnchorBolts"],
            [
                _p("anchor_bolts", "bolt_dia_mm", 9.0, 7.0, 11.0, "Anchor bolt shank diameter", protected=True),
                _p("anchor_bolts", "bolt_spacing_mm", 94.0, 68.0, 150.0, "Anchor bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        ft = p["floor_pad.thickness_mm"]
        bt = p["gusset_plate.base_thickness_mm"]
        hd = p["gusset_plate.hole_dia_mm"]
        floor = _plate_with_2_holes(
            p["floor_pad.width_mm"], p["floor_pad.depth_mm"], ft,
            p["floor_pad.bolt_spacing_mm"], hd, z0=0.0,
        )
        gbase = _plate_with_2_holes(
            p["gusset_plate.base_width_mm"], p["gusset_plate.base_depth_mm"], bt,
            p["gusset_plate.bolt_spacing_mm"], hd, z0=ft,
        )
        cw = p["column_post.width_mm"]
        cd = p["column_post.depth_mm"]
        ch = p["column_post.height_mm"]
        post_y = p["gusset_plate.base_depth_mm"] / 2.0 + cd / 2.0 + 1.0
        post = Pos(0, post_y, ft) * Box(cw, cd, ch, align=_CTR_MIN)

        rt = p["gusset_plate.rib_thickness_mm"]
        rh = p["gusset_plate.rib_height_mm"]
        gd = p["gusset_plate.base_depth_mm"]
        rib_x = min(cw / 2.0 - rt / 2.0 - 4.0, p["gusset_plate.bolt_spacing_mm"] / 2.0 - hd - rt)
        rib_x = max(rt + 4.0, rib_x)
        rib1 = Pos(-rib_x, 0, ft + bt) * Box(rt, gd * 0.72, rh, align=_CTR_MIN)
        rib2 = Pos(rib_x, 0, ft + bt) * Box(rt, gd * 0.72, rh, align=_CTR_MIN)
        gusset = gbase + rib1 + rib2

        bolts = _bolt_pair_compound(
            p["anchor_bolts.bolt_spacing_mm"], p["anchor_bolts.bolt_dia_mm"],
            ft + bt + 0.2, p["anchor_bolts.bolt_dia_mm"] * 1.6, 6.0, z_shank_start=0.0,
        )
        return {
            "column_post": post,
            "gusset_plate": gusset,
            "floor_pad": floor,
            "anchor_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_gusset_floor_bolt", "gusset_plate", "bolt_spacing_mm", "floor_pad", "bolt_spacing_mm"),
        _c_bolt_match("c_gusset_anchor_bolt", "gusset_plate", "bolt_spacing_mm", "anchor_bolts", "bolt_spacing_mm"),
        _c_wall_margin_span("c_gusset_edge", "gusset_plate", "base_width_mm", "bolt_spacing_mm", "hole_dia_mm", min_margin=8.0),
        _c_diff_min("c_floor_exceeds_gusset", "envelope_fit", "floor_pad", "width_mm", "gusset_plate", "base_width_mm", min_clr=6.0),
        _c_diff_min("c_rib_below_column", "envelope_fit", "column_post", "height_mm", "gusset_plate", "rib_height_mm", min_clr=20.0),
    ]
    return AssemblyFamilyDef(
        family_id="ribbed_gusset",
        display_name="Twin-Ribbed Structural Column Gusset",
        domain="brackets_gussets",
        split="held_out",
        description="Twin-ribbed structural gusset anchored to floor pad beside a vertical column post.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["gusset_plate", "floor_pad", "anchor_bolts"],
        unowned_components=["column_post"],
        coupled_param_groups=[
            ["gusset_plate.bolt_spacing_mm", "floor_pad.bolt_spacing_mm", "anchor_bolts.bolt_spacing_mm"],
            ["gusset_plate.base_width_mm", "floor_pad.width_mm"],
        ],
        primary_resize_param="gusset_plate.rib_height_mm",
        secondary_resize_param="gusset_plate.base_width_mm",
        protected_datum_param="column_post.height_mm",
        infeasible_param="gusset_plate.rib_height_mm",
        infeasible_target=138.0,
    )


def _family_flanged_pedestal() -> AssemblyFamilyDef:
    components = [
        _comp(
            "pedestal_body", "Flanged Pedestal Column", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["BottomFlange", "CenterColumn", "TopFlange"],
            [
                _p("pedestal_body", "flange_od_mm", 130.0, 95.0, 190.0, "Bottom/top flange outer diameter"),
                _p("pedestal_body", "column_od_mm", 62.0, 44.0, 96.0, "Central column outer diameter"),
                _p("pedestal_body", "column_height_mm", 90.0, 55.0, 150.0, "Column clear height"),
                _p("pedestal_body", "flange_thickness_mm", 12.0, 8.0, 20.0, "Flange thickness"),
                _p("pedestal_body", "bolt_circle_mm", 104.0, 76.0, 156.0, "4-bolt flange BCD"),
                _p("pedestal_body", "hole_dia_mm", 10.0, 8.5, 14.0, "Bolt clearance hole diameter"),
            ],
        ),
        _comp(
            "base_ring", "Datum Interface Ring", "frame", "304 Stainless Steel", 8000.0,
            ["InterfaceRing", "BoltPattern"],
            [
                _p("base_ring", "ring_od_mm", 138.0, 100.0, 200.0, "Interface ring outer diameter"),
                _p("base_ring", "ring_thickness_mm", 10.0, 8.0, 16.0, "Protected base datum thickness", protected=True),
                _p("base_ring", "bolt_circle_mm", 104.0, 76.0, 156.0, "Interface ring bolt BCD"),
            ],
        ),
        _comp(
            "top_cap", "Equipment Mounting Cap", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["CapPlate", "CenterPilot"],
            [
                _p("top_cap", "cap_od_mm", 124.0, 90.0, 185.0, "Top mounting cap outer diameter"),
                _p("top_cap", "cap_thickness_mm", 10.0, 6.0, 18.0, "Top cap thickness"),
                _p("top_cap", "bolt_circle_mm", 104.0, 76.0, 156.0, "Top cap bolt circle diameter"),
            ],
        ),
        _comp(
            "flange_bolts", "Pedestal Flange Fasteners", "hardware", "12.9 Alloy Steel", 7850.0,
            ["BaseBoltCircle"],
            [
                _p("flange_bolts", "bolt_dia_mm", 8.0, 6.0, 10.0, "Flange bolt shank diameter", protected=True),
                _p("flange_bolts", "bolt_circle_mm", 104.0, 76.0, 156.0, "Flange bolt circle diameter"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rt = p["base_ring.ring_thickness_mm"]
        ft = p["pedestal_body.flange_thickness_mm"]
        ch = p["pedestal_body.column_height_mm"]
        hd = p["pedestal_body.hole_dia_mm"]
        pbcd = p["pedestal_body.bolt_circle_mm"]

        ring = _ring_flange(p["base_ring.ring_od_mm"], 30.0, rt, p["base_ring.bolt_circle_mm"], hd, 4, z0=0.0)
        bot_f = _ring_flange(p["pedestal_body.flange_od_mm"], 26.0, ft, pbcd, hd, 4, z0=rt)
        col = Pos(0, 0, rt + ft) * Cylinder(p["pedestal_body.column_od_mm"] / 2.0, ch, align=_CTR_MIN) - (
            Pos(0, 0, rt + ft - 1.0) * Cylinder(13.0, ch + 2.0, align=_CTR_MIN)
        )
        top_f = _ring_flange(p["pedestal_body.flange_od_mm"], 26.0, ft, pbcd, hd, 4, z0=rt + ft + ch)
        pedestal = bot_f + col + top_f

        cap = _ring_flange(
            p["top_cap.cap_od_mm"], 20.0, p["top_cap.cap_thickness_mm"],
            p["top_cap.bolt_circle_mm"], hd, 4, z0=rt + 2.0 * ft + ch,
        )
        bolts = _bolt_circle_compound(
            p["flange_bolts.bolt_circle_mm"], 4, p["flange_bolts.bolt_dia_mm"],
            rt + ft + 0.2, p["flange_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {
            "pedestal_body": pedestal,
            "base_ring": ring,
            "top_cap": cap,
            "flange_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_ped_ring_bcd", "pedestal_body", "bolt_circle_mm", "base_ring", "bolt_circle_mm"),
        _c_bolt_match("c_ped_cap_bcd", "pedestal_body", "bolt_circle_mm", "top_cap", "bolt_circle_mm"),
        _c_bolt_match("c_ped_bolts_bcd", "pedestal_body", "bolt_circle_mm", "flange_bolts", "bolt_circle_mm"),
        _c_radial_wall_margin("c_flange_outer_ligament", "pedestal_body", "flange_od_mm", "bolt_circle_mm", min_wall=6.0, extra_hole_param="hole_dia_mm"),
        _c_radial_wall_margin("c_flange_col_clearance", "pedestal_body", "bolt_circle_mm", "column_od_mm", min_wall=8.0, extra_hole_param="hole_dia_mm"),
    ]
    return AssemblyFamilyDef(
        family_id="flanged_pedestal",
        display_name="Flanged Equipment Pedestal Assembly",
        domain="brackets_gussets",
        split="held_out",
        description="Circular flanged pedestal column mated to a datum base ring, top mounting cap, and 4-bolt circle.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["pedestal_body", "top_cap", "flange_bolts"],
        unowned_components=["base_ring"],
        coupled_param_groups=[["pedestal_body.flange_od_mm", "top_cap.cap_od_mm"]],
        primary_resize_param="pedestal_body.column_height_mm",
        secondary_resize_param="pedestal_body.column_od_mm",
        protected_datum_param="base_ring.ring_thickness_mm",
        infeasible_param="pedestal_body.column_od_mm",
        infeasible_target=94.0,
    )


def _family_dual_bolted_rail_mount() -> AssemblyFamilyDef:
    components = [
        _comp(
            "rail_extrusion", "T-Slot Rail Extrusion", "frame", "6063-T6 Aluminum", 2700.0,
            ["RailBeam", "RailBores"],
            [
                _p("rail_extrusion", "length_mm", 200.0, 140.0, 300.0, "Rail length along X"),
                _p("rail_extrusion", "width_mm", 45.0, 35.0, 65.0, "Rail cross-section width", protected=True),
                _p("rail_extrusion", "height_mm", 24.0, 18.0, 36.0, "Rail height"),
                _p("rail_extrusion", "bolt_spacing_mm", 120.0, 80.0, 200.0, "Rail dual-mount pitch"),
            ],
        ),
        _comp(
            "left_clamp", "Left Saddle Clamp", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["LeftClampBody", "LeftHole"],
            [
                _p("left_clamp", "clamp_width_mm", 44.0, 30.0, 66.0, "Clamp X width"),
                _p("left_clamp", "clamp_depth_mm", 56.0, 42.0, 84.0, "Clamp Y depth"),
                _p("left_clamp", "clamp_height_mm", 16.0, 10.0, 28.0, "Clamp thickness"),
                _p("left_clamp", "hole_dia_mm", 10.0, 8.5, 14.0, "Through-bolt hole diameter"),
            ],
        ),
        _comp(
            "right_clamp", "Right Saddle Clamp", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["RightClampBody", "RightHole"],
            [
                _p("right_clamp", "clamp_width_mm", 44.0, 30.0, 66.0, "Clamp X width"),
                _p("right_clamp", "clamp_depth_mm", 56.0, 42.0, 84.0, "Clamp Y depth"),
                _p("right_clamp", "clamp_height_mm", 16.0, 10.0, 28.0, "Clamp thickness"),
            ],
        ),
        _comp(
            "bridge_bar", "Top Tie Bridge Bar", "bracket_team", "6061-T6 Aluminum", 2700.0,
            ["BridgePlate", "BridgeHoles"],
            [
                _p("bridge_bar", "length_mm", 164.0, 115.0, 250.0, "Bridge bar total X length"),
                _p("bridge_bar", "width_mm", 44.0, 32.0, 70.0, "Bridge bar Y width"),
                _p("bridge_bar", "thickness_mm", 10.0, 6.0, 18.0, "Bridge bar thickness"),
                _p("bridge_bar", "bolt_spacing_mm", 120.0, 80.0, 200.0, "Bridge bar dual bolt spacing"),
            ],
        ),
        _comp(
            "tie_bolts", "Dual Tie-Down Bolts", "hardware", "12.9 Alloy Steel", 7850.0,
            ["TieBolts"],
            [
                _p("tie_bolts", "bolt_dia_mm", 8.0, 6.0, 10.0, "Tie-down bolt diameter", protected=True),
                _p("tie_bolts", "bolt_spacing_mm", 120.0, 80.0, 200.0, "Tie-down bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rh = p["rail_extrusion.height_mm"]
        ch = p["left_clamp.clamp_height_mm"]
        sp = p["rail_extrusion.bolt_spacing_mm"]
        hd = p["left_clamp.hole_dia_mm"]
        rail = _plate_with_2_holes(
            p["rail_extrusion.length_mm"], p["rail_extrusion.width_mm"], rh, sp, hd, z0=0.0,
        )
        lc = Pos(-sp / 2.0, 0, rh) * (
            Box(p["left_clamp.clamp_width_mm"], p["left_clamp.clamp_depth_mm"], ch, align=_CTR_MIN)
            - Pos(0, 0, -1.0) * Cylinder(hd / 2.0, ch + 2.0, align=_CTR_MIN)
        )
        rc_h = p["right_clamp.clamp_height_mm"]
        rc = Pos(sp / 2.0, 0, rh) * (
            Box(p["right_clamp.clamp_width_mm"], p["right_clamp.clamp_depth_mm"], rc_h, align=_CTR_MIN)
            - Pos(0, 0, -1.0) * Cylinder(hd / 2.0, rc_h + 2.0, align=_CTR_MIN)
        )
        top_z = rh + max(ch, rc_h)
        bridge = _plate_with_2_holes(
            p["bridge_bar.length_mm"], p["bridge_bar.width_mm"], p["bridge_bar.thickness_mm"],
            p["bridge_bar.bolt_spacing_mm"], hd, z0=top_z,
        )
        bolts = _bolt_pair_compound(
            p["tie_bolts.bolt_spacing_mm"], p["tie_bolts.bolt_dia_mm"],
            top_z + p["bridge_bar.thickness_mm"] + 0.2,
            p["tie_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {
            "rail_extrusion": rail,
            "left_clamp": lc,
            "right_clamp": rc,
            "bridge_bar": bridge,
            "tie_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_bridge_rail_pitch", "bridge_bar", "bolt_spacing_mm", "rail_extrusion", "bolt_spacing_mm"),
        _c_bolt_match("c_bridge_bolts_pitch", "bridge_bar", "bolt_spacing_mm", "tie_bolts", "bolt_spacing_mm"),
        _c_bolt_match("c_clamp_heights_flush", "left_clamp", "clamp_height_mm", "right_clamp", "clamp_height_mm", tol=0.1),
        _c_wall_margin_span("c_bridge_end_margin", "bridge_bar", "length_mm", "bolt_spacing_mm", "bolt_spacing_mm" if False else "thickness_mm", min_margin=8.0),
        _c_diff_min("c_clamps_non_touch", "wall_margin", "bridge_bar", "bolt_spacing_mm", "left_clamp", "clamp_width_mm", min_clr=12.0),
    ]
    # Replace bridge end margin with exact hole dia reference
    formulas[3] = ConstraintFormula(
        constraint=MatingConstraint(
            id="c_bridge_end_margin",
            kind="wall_margin",
            component_a="bridge_bar",
            component_b="left_clamp",
            params_involved=["bridge_bar.length_mm", "bridge_bar.bolt_spacing_mm", "left_clamp.hole_dia_mm"],
            min_clearance_mm=10.0,
            description="Bridge end ligament >= 10 mm beyond bolt holes",
        ),
        evaluator=lambda p, _b: (
            (p["bridge_bar.length_mm"] - p["bridge_bar.bolt_spacing_mm"] - p["left_clamp.hole_dia_mm"]) / 2.0,
            f"bridge ligament = {(p['bridge_bar.length_mm'] - p['bridge_bar.bolt_spacing_mm'] - p['left_clamp.hole_dia_mm']) / 2.0:.3f} mm",
        ),
    )
    return AssemblyFamilyDef(
        family_id="dual_bolted_rail_mount",
        display_name="Dual-Bolted Saddle Rail Mount",
        domain="brackets_gussets",
        split="held_out",
        description="5-component dual-saddle rail mounting bridge with matched left/right clamps and tie bolts.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["left_clamp", "right_clamp", "bridge_bar", "tie_bolts"],
        unowned_components=["rail_extrusion"],
        coupled_param_groups=[["left_clamp.clamp_height_mm", "right_clamp.clamp_height_mm"]],
        primary_resize_param="bridge_bar.thickness_mm",
        secondary_resize_param="bridge_bar.length_mm",
        protected_datum_param="rail_extrusion.width_mm",
        infeasible_param="bridge_bar.length_mm",
        infeasible_target=124.0,
    )


# ---------------------------------------------------------------------------
# Domain 2: Battery & Thermal Enclosures (6 families: 2 dev, 4 held_out)
# ---------------------------------------------------------------------------

def _family_battery_module_tray() -> AssemblyFamilyDef:
    components = [
        _comp(
            "tray_base", "Extruded Battery Module Tray", "enclosure_team", "6061-T6 Aluminum", 2700.0,
            ["TrayPocket", "SideFlanges"],
            [
                _p("tray_base", "outer_width_mm", 220.0, 170.0, 300.0, "Tray outer X width"),
                _p("tray_base", "outer_depth_mm", 140.0, 110.0, 200.0, "Tray outer Y depth"),
                _p("tray_base", "outer_height_mm", 76.0, 56.0, 115.0, "Tray wall height"),
                _p("tray_base", "wall_thickness_mm", 8.0, 5.0, 14.0, "Side wall thickness"),
                _p("tray_base", "floor_thickness_mm", 10.0, 6.0, 16.0, "Protected cold-plate floor thickness", protected=True),
            ],
        ),
        _comp(
            "cell_stack", "Prismatic Li-Ion Cell Stack", "cell_pack", "NMC Cell Module", 2400.0,
            ["CellBlock"],
            [
                _p("cell_stack", "stack_width_mm", 188.0, 140.0, 240.0, "Cell stack total X width"),
                _p("cell_stack", "stack_depth_mm", 112.0, 86.0, 150.0, "Cell stack Y depth"),
                _p("cell_stack", "stack_height_mm", 56.0, 40.0, 82.0, "Cell stack Z height"),
            ],
        ),
        _comp(
            "top_cover", "Sealed Module Lid", "enclosure_team", "5052-H32 Aluminum", 2680.0,
            ["LidPlate", "CornerFastenerHoles"],
            [
                _p("top_cover", "cover_width_mm", 220.0, 170.0, 300.0, "Top lid X width"),
                _p("top_cover", "cover_depth_mm", 140.0, 110.0, 200.0, "Top lid Y depth"),
                _p("top_cover", "cover_thickness_mm", 5.0, 3.0, 10.0, "Top lid thickness"),
            ],
        ),
        _comp(
            "thermal_pad", "Interface Thermal Pad", "enclosure_team", "Silicone Gap Pad", 1900.0,
            ["GapPadSheet"],
            [
                _p("thermal_pad", "pad_width_mm", 184.0, 130.0, 240.0, "Thermal pad X width"),
                _p("thermal_pad", "pad_depth_mm", 108.0, 80.0, 150.0, "Thermal pad Y depth"),
                _p("thermal_pad", "pad_thickness_mm", 3.0, 1.5, 6.0, "Thermal pad thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        ow = p["tray_base.outer_width_mm"]
        od = p["tray_base.outer_depth_mm"]
        oh = p["tray_base.outer_height_mm"]
        wt = p["tray_base.wall_thickness_mm"]
        ft = p["tray_base.floor_thickness_mm"]
        pt = p["thermal_pad.pad_thickness_mm"]

        tray = _tray_shell(ow, od, oh, wt, ft, z0=0.0)
        pad = Pos(0, 0, ft + 0.1) * Box(p["thermal_pad.pad_width_mm"], p["thermal_pad.pad_depth_mm"], pt, align=_CTR_MIN)
        cells = Pos(0, 0, ft + pt + 0.2) * Box(
            p["cell_stack.stack_width_mm"], p["cell_stack.stack_depth_mm"], p["cell_stack.stack_height_mm"], align=_CTR_MIN
        )
        lid = Pos(0, 0, oh + 0.1) * Box(
            p["top_cover.cover_width_mm"], p["top_cover.cover_depth_mm"], p["top_cover.cover_thickness_mm"], align=_CTR_MIN
        )
        return {"tray_base": tray, "cell_stack": cells, "top_cover": lid, "thermal_pad": pad}

    formulas = [
        _c_pocket_clearance("c_cell_x_clearance", "tray_base", "outer_width_mm", "wall_thickness_mm", "cell_stack", "stack_width_mm", min_clr=4.0),
        _c_pocket_clearance("c_cell_y_clearance", "tray_base", "outer_depth_mm", "wall_thickness_mm", "cell_stack", "stack_depth_mm", min_clr=4.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_cell_z_headroom",
                kind="thermal_clearance",
                component_a="tray_base",
                component_b="cell_stack",
                params_involved=["tray_base.outer_height_mm", "tray_base.floor_thickness_mm", "thermal_pad.pad_thickness_mm", "cell_stack.stack_height_mm"],
                min_clearance_mm=3.0,
                description="Top headroom above cell stack >= 3.0 mm",
            ),
            evaluator=lambda p, _b: (
                p["tray_base.outer_height_mm"] - p["tray_base.floor_thickness_mm"] - p["thermal_pad.pad_thickness_mm"] - p["cell_stack.stack_height_mm"],
                f"headroom = {p['tray_base.outer_height_mm'] - p['tray_base.floor_thickness_mm'] - p['thermal_pad.pad_thickness_mm'] - p['cell_stack.stack_height_mm']:.3f} mm",
            ),
        ),
        _c_bolt_match("c_lid_width_flush", "top_cover", "cover_width_mm", "tray_base", "outer_width_mm", tol=0.2),
        _c_bolt_match("c_lid_depth_flush", "top_cover", "cover_depth_mm", "tray_base", "outer_depth_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="battery_module_tray",
        display_name="EV Prismatic Battery Module Tray",
        domain="battery_thermal",
        split="dev",
        description="Extruded aluminum battery tray housing a prismatic cell stack, silicone thermal pad, and sealed cover.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["tray_base", "top_cover", "thermal_pad"],
        unowned_components=["cell_stack"],
        coupled_param_groups=[
            ["tray_base.outer_width_mm", "top_cover.cover_width_mm"],
            ["tray_base.outer_depth_mm", "top_cover.cover_depth_mm"],
        ],
        primary_resize_param="tray_base.outer_height_mm",
        secondary_resize_param="tray_base.outer_width_mm",
        protected_datum_param="tray_base.floor_thickness_mm",
        infeasible_param="tray_base.outer_width_mm",
        infeasible_target=194.0,
    )


def _family_busbar_housing() -> AssemblyFamilyDef:
    components = [
        _comp(
            "housing_shell", "Dielectric Busbar Housing", "enclosure_team", "PA66-GF30", 1360.0,
            ["InsulatorTrough", "MountEars"],
            [
                _p("housing_shell", "outer_width_mm", 160.0, 120.0, 240.0, "Housing outer length X"),
                _p("housing_shell", "outer_depth_mm", 74.0, 56.0, 110.0, "Housing outer width Y"),
                _p("housing_shell", "outer_height_mm", 38.0, 26.0, 62.0, "Housing height Z"),
                _p("housing_shell", "wall_thickness_mm", 6.0, 4.0, 12.0, "Dielectric wall thickness"),
                _p("housing_shell", "floor_thickness_mm", 6.0, 4.0, 10.0, "Protected creepage floor thickness", protected=True),
            ],
        ),
        _comp(
            "copper_busbar", "HV Copper Busbar", "hv_power", "C11000 Copper", 8940.0,
            ["BusbarStrip", "TerminalHoles"],
            [
                _p("copper_busbar", "length_mm", 132.0, 100.0, 190.0, "Copper busbar length"),
                _p("copper_busbar", "width_mm", 40.0, 26.0, 62.0, "Copper busbar width"),
                _p("copper_busbar", "thickness_mm", 6.0, 3.0, 12.0, "Copper busbar thickness"),
            ],
        ),
        _comp(
            "insulator_spacer", "Mid-Span Ceramic Spacer", "enclosure_team", "Alumina Ceramic", 3900.0,
            ["SpacerBlock"],
            [
                _p("insulator_spacer", "spacer_width_mm", 30.0, 18.0, 50.0, "Spacer X length"),
                _p("insulator_spacer", "spacer_depth_mm", 44.0, 30.0, 70.0, "Spacer Y width"),
                _p("insulator_spacer", "spacer_height_mm", 8.0, 4.0, 16.0, "Spacer standoff height"),
            ],
        ),
        _comp(
            "shroud_lid", "Touch-Safe Top Shroud", "enclosure_team", "PA66-GF30", 1360.0,
            ["ShroudCap"],
            [
                _p("shroud_lid", "lid_width_mm", 160.0, 120.0, 240.0, "Shroud lid X length"),
                _p("shroud_lid", "lid_depth_mm", 74.0, 56.0, 110.0, "Shroud lid Y width"),
                _p("shroud_lid", "lid_thickness_mm", 4.0, 2.5, 8.0, "Shroud lid thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        ow = p["housing_shell.outer_width_mm"]
        od = p["housing_shell.outer_depth_mm"]
        oh = p["housing_shell.outer_height_mm"]
        wt = p["housing_shell.wall_thickness_mm"]
        ft = p["housing_shell.floor_thickness_mm"]
        sh = p["insulator_spacer.spacer_height_mm"]

        shell = _tray_shell(ow, od, oh, wt, ft, z0=0.0)
        spacer = Pos(0, 0, ft + 0.1) * Box(
            p["insulator_spacer.spacer_width_mm"], p["insulator_spacer.spacer_depth_mm"], sh, align=_CTR_MIN
        )
        bar = _plate_with_2_holes(
            p["copper_busbar.length_mm"], p["copper_busbar.width_mm"], p["copper_busbar.thickness_mm"],
            p["copper_busbar.length_mm"] * 0.72, 8.0, z0=ft + sh + 0.2,
        )
        lid = Pos(0, 0, oh + 0.1) * Box(
            p["shroud_lid.lid_width_mm"], p["shroud_lid.lid_depth_mm"], p["shroud_lid.lid_thickness_mm"], align=_CTR_MIN
        )
        return {
            "housing_shell": shell,
            "copper_busbar": bar,
            "insulator_spacer": spacer,
            "shroud_lid": lid,
        }

    formulas = [
        _c_pocket_clearance("c_busbar_creepage_x", "housing_shell", "outer_width_mm", "wall_thickness_mm", "copper_busbar", "length_mm", min_clr=6.0),
        _c_pocket_clearance("c_busbar_creepage_y", "housing_shell", "outer_depth_mm", "wall_thickness_mm", "copper_busbar", "width_mm", min_clr=6.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_busbar_airgap_z",
                kind="thermal_clearance",
                component_a="housing_shell",
                component_b="copper_busbar",
                params_involved=["housing_shell.outer_height_mm", "housing_shell.floor_thickness_mm", "insulator_spacer.spacer_height_mm", "copper_busbar.thickness_mm"],
                min_clearance_mm=6.0,
                description="HV vertical clearance above busbar >= 6.0 mm",
            ),
            evaluator=lambda p, _b: (
                p["housing_shell.outer_height_mm"] - p["housing_shell.floor_thickness_mm"] - p["insulator_spacer.spacer_height_mm"] - p["copper_busbar.thickness_mm"],
                f"airgap_z = {p['housing_shell.outer_height_mm'] - p['housing_shell.floor_thickness_mm'] - p['insulator_spacer.spacer_height_mm'] - p['copper_busbar.thickness_mm']:.3f} mm",
            ),
        ),
        _c_bolt_match("c_shroud_match_x", "shroud_lid", "lid_width_mm", "housing_shell", "outer_width_mm", tol=0.2),
        _c_bolt_match("c_shroud_match_y", "shroud_lid", "lid_depth_mm", "housing_shell", "outer_depth_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="busbar_housing",
        display_name="HV Copper Busbar Insulator Housing",
        domain="battery_thermal",
        split="dev",
        description="Glass-filled nylon HV busbar trough, ceramic standoff spacer, copper busbar, and touch-safe shroud.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["housing_shell", "insulator_spacer", "shroud_lid"],
        unowned_components=["copper_busbar"],
        coupled_param_groups=[
            ["housing_shell.outer_width_mm", "shroud_lid.lid_width_mm"],
            ["housing_shell.outer_depth_mm", "shroud_lid.lid_depth_mm"],
        ],
        primary_resize_param="housing_shell.outer_height_mm",
        secondary_resize_param="housing_shell.outer_width_mm",
        protected_datum_param="housing_shell.floor_thickness_mm",
        infeasible_param="housing_shell.outer_width_mm",
        infeasible_target=138.0,
    )


def _family_cold_plate_manifold() -> AssemblyFamilyDef:
    components = [
        _comp(
            "cold_plate", "Brazed Cold Plate", "thermal_team", "3003 Aluminum", 2730.0,
            ["ColdPlateBody", "CoolantPorts", "MountHoles"],
            [
                _p("cold_plate", "length_mm", 200.0, 150.0, 280.0, "Cold plate X length"),
                _p("cold_plate", "width_mm", 120.0, 90.0, 175.0, "Cold plate Y width"),
                _p("cold_plate", "thickness_mm", 16.0, 12.0, 26.0, "Cold plate thickness"),
                _p("cold_plate", "port_spacing_mm", 130.0, 90.0, 210.0, "Inlet/outlet port pitch"),
                _p("cold_plate", "port_bore_mm", 14.0, 10.0, 20.0, "Protected coolant port bore", protected=True),
            ],
        ),
        _comp(
            "inlet_block", "Coolant Manifold Block", "thermal_team", "6061-T6 Aluminum", 2700.0,
            ["ManifoldBar", "PortPassages"],
            [
                _p("inlet_block", "block_length_mm", 164.0, 120.0, 240.0, "Manifold block X length"),
                _p("inlet_block", "block_width_mm", 34.0, 24.0, 52.0, "Manifold block Y width"),
                _p("inlet_block", "block_height_mm", 24.0, 16.0, 40.0, "Manifold block Z height"),
                _p("inlet_block", "port_spacing_mm", 130.0, 90.0, 210.0, "Manifold port center spacing"),
            ],
        ),
        _comp(
            "power_module", "SiC Power Module", "electronics", "AlSiC Baseplate", 3000.0,
            ["PowerModulePack"],
            [
                _p("power_module", "mod_length_mm", 104.0, 76.0, 145.0, "Power module X footprint"),
                _p("power_module", "mod_width_mm", 62.0, 44.0, 88.0, "Power module Y footprint"),
                _p("power_module", "mod_height_mm", 22.0, 16.0, 34.0, "Power module Z height"),
            ],
        ),
        _comp(
            "clamp_bar", "Module Hold-Down Bar", "thermal_team", "304 Stainless Steel", 8000.0,
            ["HoldDownBar"],
            [
                _p("clamp_bar", "bar_length_mm", 128.0, 94.0, 180.0, "Hold-down bar length"),
                _p("clamp_bar", "bar_width_mm", 18.0, 12.0, 28.0, "Hold-down bar width"),
                _p("clamp_bar", "bar_thickness_mm", 8.0, 5.0, 14.0, "Hold-down bar thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        ct = p["cold_plate.thickness_mm"]
        cw = p["cold_plate.width_mm"]
        pb = p["cold_plate.port_bore_mm"]
        plate = _plate_with_2_holes(
            p["cold_plate.length_mm"], cw, ct, p["cold_plate.port_spacing_mm"], pb, z0=0.0,
        )
        # Put manifold block along rear Y edge (+Y) and power module along front/center (-Y)
        bw = p["inlet_block.block_width_mm"]
        bh = p["inlet_block.block_height_mm"]
        man_y = cw / 2.0 - bw / 2.0 - 2.0
        manifold = Pos(0, man_y, ct) * _plate_with_2_holes(
            p["inlet_block.block_length_mm"], bw, bh, p["inlet_block.port_spacing_mm"], pb, z0=0.0,
        )
        mw = p["power_module.mod_width_mm"]
        mh = p["power_module.mod_height_mm"]
        mod_y = -cw / 2.0 + mw / 2.0 + 6.0
        mod = Pos(0, mod_y, ct + 0.1) * Box(p["power_module.mod_length_mm"], mw, mh, align=_CTR_MIN)
        bar = Pos(0, mod_y, ct + mh + 0.3) * Box(
            p["clamp_bar.bar_length_mm"], p["clamp_bar.bar_width_mm"], p["clamp_bar.bar_thickness_mm"], align=_CTR_MIN
        )
        return {
            "cold_plate": plate,
            "inlet_block": manifold,
            "power_module": mod,
            "clamp_bar": bar,
        }

    formulas = [
        _c_bolt_match("c_coolant_port_align", "cold_plate", "port_spacing_mm", "inlet_block", "port_spacing_mm"),
        _c_wall_margin_span("c_plate_port_margin", "cold_plate", "length_mm", "port_spacing_mm", "port_bore_mm", min_margin=10.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_manifold_module_gap",
                kind="thermal_clearance",
                component_a="inlet_block",
                component_b="power_module",
                params_involved=["cold_plate.width_mm", "inlet_block.block_width_mm", "power_module.mod_width_mm"],
                min_clearance_mm=8.0,
                description="Clearance between coolant manifold and SiC power module >= 8 mm",
            ),
            evaluator=lambda p, _b: (
                p["cold_plate.width_mm"] - p["inlet_block.block_width_mm"] - p["power_module.mod_width_mm"] - 8.0,
                f"manifold-module gap = {p['cold_plate.width_mm'] - p['inlet_block.block_width_mm'] - p['power_module.mod_width_mm'] - 8.0:.3f} mm",
            ),
        ),
        _c_diff_min("c_clamp_spans_module", "envelope_fit", "clamp_bar", "bar_length_mm", "power_module", "mod_length_mm", min_clr=12.0),
    ]
    return AssemblyFamilyDef(
        family_id="cold_plate_manifold",
        display_name="Liquid Cold-Plate & Coolant Manifold",
        domain="battery_thermal",
        split="held_out",
        description="Brazed liquid cold plate with twin-port coolant manifold, SiC power module, and stainless clamp bar.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["cold_plate", "inlet_block", "clamp_bar"],
        unowned_components=["power_module"],
        coupled_param_groups=[["cold_plate.port_spacing_mm", "inlet_block.port_spacing_mm"]],
        primary_resize_param="cold_plate.length_mm",
        secondary_resize_param="inlet_block.block_height_mm",
        protected_datum_param="cold_plate.port_bore_mm",
        infeasible_param="cold_plate.width_mm",
        infeasible_target=96.0,
    )


def _family_inverter_heatsink_case() -> AssemblyFamilyDef:
    components = [
        _comp(
            "heatsink_base", "Finned Inverter Heatsink", "thermal_team", "6063-T6 Aluminum", 2700.0,
            ["BaseSlab", "CoolingFins"],
            [
                _p("heatsink_base", "width_mm", 180.0, 140.0, 250.0, "Heatsink X width"),
                _p("heatsink_base", "depth_mm", 130.0, 100.0, 185.0, "Heatsink Y depth"),
                _p("heatsink_base", "base_thickness_mm", 10.0, 7.0, 16.0, "Protected thermal spreader base", protected=True),
                _p("heatsink_base", "fin_height_mm", 22.0, 12.0, 42.0, "Cooling fin height below base"),
                _p("heatsink_base", "fin_thickness_mm", 4.0, 2.5, 7.0, "Cooling fin thickness"),
            ],
        ),
        _comp(
            "case_frame", "Inverter Perimeter Frame", "thermal_team", "ADC12 Aluminum", 2740.0,
            ["OuterWallFrame"],
            [
                _p("case_frame", "outer_width_mm", 180.0, 140.0, 250.0, "Perimeter frame X width"),
                _p("case_frame", "outer_depth_mm", 130.0, 100.0, 185.0, "Perimeter frame Y depth"),
                _p("case_frame", "frame_height_mm", 52.0, 36.0, 82.0, "Perimeter frame Z height"),
                _p("case_frame", "wall_thickness_mm", 7.0, 5.0, 12.0, "Perimeter frame wall thickness"),
            ],
        ),
        _comp(
            "driver_pcb", "Gate Driver PCB Assembly", "electronics", "FR4 + Copper", 1850.0,
            ["PCBBoard"],
            [
                _p("driver_pcb", "pcb_width_mm", 148.0, 110.0, 200.0, "PCB X width"),
                _p("driver_pcb", "pcb_depth_mm", 102.0, 76.0, 145.0, "PCB Y depth"),
                _p("driver_pcb", "pcb_height_mm", 18.0, 12.0, 30.0, "PCB component envelope height"),
            ],
        ),
        _comp(
            "emi_lid", "EMI Shield Cover", "thermal_team", "5052 Aluminum", 2680.0,
            ["EMICover"],
            [
                _p("emi_lid", "lid_width_mm", 180.0, 140.0, 250.0, "EMI cover X width"),
                _p("emi_lid", "lid_depth_mm", 130.0, 100.0, 185.0, "EMI cover Y depth"),
                _p("emi_lid", "lid_thickness_mm", 4.0, 2.5, 8.0, "EMI cover thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        bt = p["heatsink_base.base_thickness_mm"]
        fh = p["heatsink_base.fin_height_mm"]
        # Fins extend downward from z=-fh to z=0, slab from z=0 to z=bt
        hs_raw = _finned_base(
            p["heatsink_base.width_mm"], p["heatsink_base.depth_mm"],
            bt, fh, p["heatsink_base.fin_thickness_mm"], fin_count=6, z0=0.0,
        )
        # Flip so fins point -Z and flat thermal surface is at z=0
        hs = Pos(0, 0, 0) * Rot(180, 0, 0) * hs_raw
        # Shift up so flat top of heatsink is at z=bt+fh
        z_top = bt + fh
        hs = Pos(0, 0, z_top) * hs

        fw = p["case_frame.outer_width_mm"]
        fd = p["case_frame.outer_depth_mm"]
        frh = p["case_frame.frame_height_mm"]
        wt = p["case_frame.wall_thickness_mm"]
        frame = (
            Pos(0, 0, z_top + 0.1) * Box(fw, fd, frh, align=_CTR_MIN)
            - Pos(0, 0, z_top - 1.0) * Box(max(4.0, fw - 2.0 * wt), max(4.0, fd - 2.0 * wt), frh + 3.0, align=_CTR_MIN)
        )
        pcb = Pos(0, 0, z_top + 8.0) * Box(
            p["driver_pcb.pcb_width_mm"], p["driver_pcb.pcb_depth_mm"], p["driver_pcb.pcb_height_mm"], align=_CTR_MIN
        )
        lid = Pos(0, 0, z_top + frh + 0.2) * Box(
            p["emi_lid.lid_width_mm"], p["emi_lid.lid_depth_mm"], p["emi_lid.lid_thickness_mm"], align=_CTR_MIN
        )
        return {"heatsink_base": hs, "case_frame": frame, "driver_pcb": pcb, "emi_lid": lid}

    formulas = [
        _c_bolt_match("c_frame_hs_width", "case_frame", "outer_width_mm", "heatsink_base", "width_mm", tol=0.2),
        _c_bolt_match("c_lid_frame_width", "emi_lid", "lid_width_mm", "case_frame", "outer_width_mm", tol=0.2),
        _c_bolt_match("c_frame_hs_depth", "case_frame", "outer_depth_mm", "heatsink_base", "depth_mm", tol=0.2),
        _c_bolt_match("c_lid_frame_depth", "emi_lid", "lid_depth_mm", "case_frame", "outer_depth_mm", tol=0.2),
        _c_pocket_clearance("c_pcb_x_clr", "case_frame", "outer_width_mm", "wall_thickness_mm", "driver_pcb", "pcb_width_mm", min_clr=4.0),
        _c_diff_min("c_pcb_z_headroom", "thermal_clearance", "case_frame", "frame_height_mm", "driver_pcb", "pcb_height_mm", min_clr=14.0),
    ]
    return AssemblyFamilyDef(
        family_id="inverter_heatsink_case",
        display_name="Traction Inverter Finned Heatsink Case",
        domain="battery_thermal",
        split="held_out",
        description="Extruded finned inverter heatsink base, perimeter frame, gate driver PCB, and EMI cover.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["heatsink_base", "case_frame", "emi_lid"],
        unowned_components=["driver_pcb"],
        coupled_param_groups=[
            ["heatsink_base.width_mm", "case_frame.outer_width_mm", "emi_lid.lid_width_mm"],
            ["heatsink_base.depth_mm", "case_frame.outer_depth_mm", "emi_lid.lid_depth_mm"],
        ],
        primary_resize_param="heatsink_base.fin_height_mm",
        secondary_resize_param="case_frame.frame_height_mm",
        protected_datum_param="heatsink_base.base_thickness_mm",
        infeasible_param="case_frame.outer_width_mm",
        infeasible_target=152.0,
    )


def _family_cell_clamp_frame() -> AssemblyFamilyDef:
    components = [
        _comp(
            "end_plate_a", "Front Compression End Plate", "enclosure_team", "7075-T6 Aluminum", 2810.0,
            ["EndPlateA", "TieRodBores"],
            [
                _p("end_plate_a", "width_mm", 140.0, 105.0, 200.0, "End plate X width"),
                _p("end_plate_a", "height_mm", 90.0, 68.0, 130.0, "End plate Z height"),
                _p("end_plate_a", "thickness_mm", 14.0, 10.0, 22.0, "End plate Y thickness"),
                _p("end_plate_a", "rod_spacing_mm", 112.0, 82.0, 165.0, "Tie-rod X center spacing"),
                _p("end_plate_a", "hole_dia_mm", 10.5, 8.5, 14.0, "Tie-rod clearance bore"),
            ],
        ),
        _comp(
            "end_plate_b", "Rear Compression End Plate", "enclosure_team", "7075-T6 Aluminum", 2810.0,
            ["EndPlateB", "TieRodBores"],
            [
                _p("end_plate_b", "width_mm", 140.0, 105.0, 200.0, "Rear end plate X width"),
                _p("end_plate_b", "height_mm", 90.0, 68.0, 130.0, "Rear end plate Z height"),
                _p("end_plate_b", "thickness_mm", 14.0, 10.0, 22.0, "Rear end plate Y thickness"),
                _p("end_plate_b", "rod_spacing_mm", 112.0, 82.0, 165.0, "Rear tie-rod X spacing"),
            ],
        ),
        _comp(
            "cell_core", "Compressed Pouch Cell Core", "cell_pack", "LFP Cell Pack", 2300.0,
            ["CellStack"],
            [
                _p("cell_core", "core_width_mm", 92.0, 70.0, 130.0, "Cell core X width"),
                _p("cell_core", "core_length_mm", 150.0, 110.0, 220.0, "Protected compressed stack length", protected=True),
                _p("cell_core", "core_height_mm", 78.0, 56.0, 110.0, "Cell core Z height"),
            ],
        ),
        _comp(
            "tie_rods", "Compression Tie Rods", "hardware", "17-4PH Stainless", 7800.0,
            ["UpperLowerTieRods"],
            [
                _p("tie_rods", "rod_dia_mm", 9.0, 7.0, 12.0, "Tie rod shaft diameter", protected=True),
                _p("tie_rods", "rod_spacing_mm", 112.0, 82.0, 165.0, "Tie rod X spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        cl = p["cell_core.core_length_mm"]
        ta = p["end_plate_a.thickness_mm"]
        tb = p["end_plate_b.thickness_mm"]
        hd = p["end_plate_a.hole_dia_mm"]
        hz = min(p["end_plate_a.height_mm"], p["end_plate_b.height_mm"]) * 0.5

        def _end_plate(w: float, h: float, t: float, sp: float, y_center: float) -> Shape:
            box = Pos(0, y_center, h / 2.0) * Box(w, t, h, align=_CTR_CTR)
            c1 = Pos(-sp / 2.0, y_center - t / 2.0 - 1.0, hz) * Rot(-90, 0, 0) * Cylinder(hd / 2.0, t + 2.0, align=_CTR_MIN)
            c2 = Pos(sp / 2.0, y_center - t / 2.0 - 1.0, hz) * Rot(-90, 0, 0) * Cylinder(hd / 2.0, t + 2.0, align=_CTR_MIN)
            return box - [c1, c2]

        pa = _end_plate(p["end_plate_a.width_mm"], p["end_plate_a.height_mm"], ta, p["end_plate_a.rod_spacing_mm"], -(cl / 2.0 + ta / 2.0 + 0.2))
        pb = _end_plate(p["end_plate_b.width_mm"], p["end_plate_b.height_mm"], tb, p["end_plate_b.rod_spacing_mm"], cl / 2.0 + tb / 2.0 + 0.2)
        core = Pos(0, 0, p["cell_core.core_height_mm"] / 2.0 + 4.0) * Box(
            p["cell_core.core_width_mm"], cl, p["cell_core.core_height_mm"], align=_CTR_CTR
        )

        rr = p["tie_rods.rod_dia_mm"] / 2.0
        rsp = p["tie_rods.rod_spacing_mm"]
        rod_len = cl + ta + tb + 16.0
        y0 = -rod_len / 2.0
        r1 = Pos(-rsp / 2.0, y0, hz) * Rot(-90, 0, 0) * Cylinder(rr, rod_len, align=_CTR_MIN)
        r2 = Pos(rsp / 2.0, y0, hz) * Rot(-90, 0, 0) * Cylinder(rr, rod_len, align=_CTR_MIN)
        rods = Compound([r1, r2])
        return {"end_plate_a": pa, "end_plate_b": pb, "cell_core": core, "tie_rods": rods}

    formulas = [
        _c_bolt_match("c_plates_rod_match", "end_plate_a", "rod_spacing_mm", "end_plate_b", "rod_spacing_mm"),
        _c_bolt_match("c_plate_ties_match", "end_plate_a", "rod_spacing_mm", "tie_rods", "rod_spacing_mm"),
        _c_wall_margin_span("c_plate_a_edge", "end_plate_a", "width_mm", "rod_spacing_mm", "hole_dia_mm", min_margin=6.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_rod_clears_cells",
                kind="thermal_clearance",
                component_a="tie_rods",
                component_b="cell_core",
                params_involved=["tie_rods.rod_spacing_mm", "tie_rods.rod_dia_mm", "cell_core.core_width_mm"],
                min_clearance_mm=3.0,
                description="Radial clearance between compression tie rods and cell stack >= 3.0 mm",
            ),
            evaluator=lambda p, _b: (
                (p["tie_rods.rod_spacing_mm"] - p["tie_rods.rod_dia_mm"] - p["cell_core.core_width_mm"]) / 2.0,
                f"rod-cell gap = {(p['tie_rods.rod_spacing_mm'] - p['tie_rods.rod_dia_mm'] - p['cell_core.core_width_mm']) / 2.0:.3f} mm",
            ),
        ),
        _c_bolt_match("c_end_plates_same_width", "end_plate_a", "width_mm", "end_plate_b", "width_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="cell_clamp_frame",
        display_name="Battery Pouch Cell Compression Frame",
        domain="battery_thermal",
        split="held_out",
        description="Front/rear 7075 compression end plates, tie rods, and compressed pouch cell stack.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["end_plate_a", "end_plate_b", "tie_rods"],
        unowned_components=["cell_core"],
        coupled_param_groups=[
            ["end_plate_a.width_mm", "end_plate_b.width_mm"],
            ["end_plate_a.rod_spacing_mm", "end_plate_b.rod_spacing_mm", "tie_rods.rod_spacing_mm"],
        ],
        primary_resize_param="end_plate_a.thickness_mm",
        secondary_resize_param="end_plate_a.width_mm",
        protected_datum_param="cell_core.core_length_mm",
        infeasible_param="end_plate_a.rod_spacing_mm",
        infeasible_target=96.0,
    )


def _family_thermal_bulkhead() -> AssemblyFamilyDef:
    components = [
        _comp(
            "bulkhead_wall", "Firewall Thermal Bulkhead", "enclosure_team", "304 Stainless Steel", 8000.0,
            ["BulkheadPlate", "PassThroughBore", "MountHoles"],
            [
                _p("bulkhead_wall", "width_mm", 170.0, 130.0, 240.0, "Bulkhead X width"),
                _p("bulkhead_wall", "height_mm", 120.0, 90.0, 170.0, "Bulkhead Z height"),
                _p("bulkhead_wall", "thickness_mm", 8.0, 5.0, 14.0, "Protected firewall gauge thickness", protected=True),
                _p("bulkhead_wall", "bore_dia_mm", 44.0, 32.0, 66.0, "Pass-through gland bore"),
                _p("bulkhead_wall", "bolt_spacing_mm", 96.0, 70.0, 150.0, "Gland mounting bolt pitch"),
                _p("bulkhead_wall", "hole_dia_mm", 9.0, 7.5, 12.0, "Gland bolt hole diameter"),
            ],
        ),
        _comp(
            "gland_flange", "Sealed Feedthrough Flange", "enclosure_team", "6061-T6 Aluminum", 2700.0,
            ["GlandPlate", "FeedthroughTube"],
            [
                _p("gland_flange", "flange_width_mm", 124.0, 92.0, 180.0, "Gland flange X width"),
                _p("gland_flange", "flange_height_mm", 76.0, 56.0, 115.0, "Gland flange Z height"),
                _p("gland_flange", "flange_thickness_mm", 10.0, 6.0, 18.0, "Gland flange thickness"),
                _p("gland_flange", "bolt_spacing_mm", 96.0, 70.0, 150.0, "Gland flange bolt pitch"),
                _p("gland_flange", "sleeve_od_mm", 42.0, 30.0, 64.0, "Feedthrough sleeve OD"),
            ],
        ),
        _comp(
            "coolant_tube", "Bulkhead Coolant Conduit", "fluid_line", "316 Stainless Steel", 8000.0,
            ["ConduitPipe"],
            [
                _p("coolant_tube", "tube_od_mm", 32.0, 22.0, 48.0, "Coolant conduit outer diameter"),
                _p("coolant_tube", "tube_length_mm", 90.0, 60.0, 140.0, "Conduit total length"),
            ],
        ),
        _comp(
            "gland_bolts", "Bulkhead Seal Bolts", "hardware", "A4-80 Stainless", 7900.0,
            ["SealBolts"],
            [
                _p("gland_bolts", "bolt_dia_mm", 7.5, 6.0, 9.5, "Seal bolt diameter", protected=True),
                _p("gland_bolts", "bolt_spacing_mm", 96.0, 70.0, 150.0, "Seal bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        bt = p["bulkhead_wall.thickness_mm"]
        gt = p["gland_flange.flange_thickness_mm"]
        hd = p["bulkhead_wall.hole_dia_mm"]
        wall = _plate_with_2_holes(
            p["bulkhead_wall.width_mm"], p["bulkhead_wall.height_mm"], bt,
            p["bulkhead_wall.bolt_spacing_mm"], hd, z0=0.0, center_bore=p["bulkhead_wall.bore_dia_mm"],
        )
        gplate = _plate_with_2_holes(
            p["gland_flange.flange_width_mm"], p["gland_flange.flange_height_mm"], gt,
            p["gland_flange.bolt_spacing_mm"], hd, z0=bt, center_bore=p["coolant_tube.tube_od_mm"] + 2.0,
        )
        sleeve_od = p["gland_flange.sleeve_od_mm"]
        sleeve_id = p["coolant_tube.tube_od_mm"] + 2.0
        sleeve = (
            Pos(0, 0, 1.0) * Cylinder(sleeve_od / 2.0, bt - 1.0, align=_CTR_MIN)
            - Pos(0, 0, 0.0) * Cylinder(sleeve_id / 2.0, bt + 1.0, align=_CTR_MIN)
        )
        gland = gplate + sleeve

        tlen = p["coolant_tube.tube_length_mm"]
        tube = Pos(0, 0, -tlen * 0.35) * Cylinder(p["coolant_tube.tube_od_mm"] / 2.0, tlen, align=_CTR_MIN)
        bolts = _bolt_pair_compound(
            p["gland_bolts.bolt_spacing_mm"], p["gland_bolts.bolt_dia_mm"],
            bt + gt + 0.2, p["gland_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {
            "bulkhead_wall": wall,
            "gland_flange": gland,
            "coolant_tube": tube,
            "gland_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_gland_wall_bolts", "gland_flange", "bolt_spacing_mm", "bulkhead_wall", "bolt_spacing_mm"),
        _c_bolt_match("c_gland_fastener_bolts", "gland_flange", "bolt_spacing_mm", "gland_bolts", "bolt_spacing_mm"),
        _c_shaft_bore("c_sleeve_bore_clr", "bulkhead_wall", "bore_dia_mm", "gland_flange", "sleeve_od_mm", min_clr=0.4, max_clr=4.0),
        _c_shaft_bore("c_sleeve_tube_wall", "gland_flange", "sleeve_od_mm", "coolant_tube", "tube_od_mm", min_clr=3.5, max_clr=16.0),
        _c_wall_margin_span("c_gland_edge", "gland_flange", "flange_width_mm", "bolt_spacing_mm", "bolt_spacing_mm" if False else "flange_thickness_mm", min_margin=8.0),
    ]
    formulas[4] = ConstraintFormula(
        constraint=MatingConstraint(
            id="c_gland_edge",
            kind="wall_margin",
            component_a="gland_flange",
            component_b="bulkhead_wall",
            params_involved=["gland_flange.flange_width_mm", "gland_flange.bolt_spacing_mm", "bulkhead_wall.hole_dia_mm"],
            min_clearance_mm=8.0,
            description="Gland flange bolt edge ligament >= 8 mm",
        ),
        evaluator=lambda p, _b: (
            (p["gland_flange.flange_width_mm"] - p["gland_flange.bolt_spacing_mm"] - p["bulkhead_wall.hole_dia_mm"]) / 2.0,
            f"gland edge = {(p['gland_flange.flange_width_mm'] - p['gland_flange.bolt_spacing_mm'] - p['bulkhead_wall.hole_dia_mm']) / 2.0:.3f} mm",
        ),
    )
    return AssemblyFamilyDef(
        family_id="thermal_bulkhead",
        display_name="Thermal Firewall Bulkhead & Gland Feedthrough",
        domain="battery_thermal",
        split="held_out",
        description="Stainless thermal firewall bulkhead with sealed aluminum feedthrough gland, coolant tube, and bolts.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["bulkhead_wall", "gland_flange", "gland_bolts"],
        unowned_components=["coolant_tube"],
        coupled_param_groups=[
            ["bulkhead_wall.bolt_spacing_mm", "gland_flange.bolt_spacing_mm", "gland_bolts.bolt_spacing_mm"],
            ["bulkhead_wall.bore_dia_mm", "gland_flange.sleeve_od_mm"],
        ],
        primary_resize_param="bulkhead_wall.width_mm",
        secondary_resize_param="gland_flange.flange_thickness_mm",
        protected_datum_param="bulkhead_wall.thickness_mm",
        infeasible_param="gland_flange.sleeve_od_mm",
        infeasible_target=35.0,
    )


# ---------------------------------------------------------------------------
# Domain 3: Drivetrain & Shaft-Bearing Housings (6 families: 2 dev, 4 held_out)
# ---------------------------------------------------------------------------

def _family_pillow_block() -> AssemblyFamilyDef:
    components = [
        _comp(
            "housing_block", "Pillow Block Bearing Housing", "drivetrain_team", "Cast Iron GG25", 7200.0,
            ["BaseFoot", "ArchBody", "BearingBore"],
            [
                _p("housing_block", "base_length_mm", 150.0, 110.0, 220.0, "Pillow block base X length"),
                _p("housing_block", "base_width_mm", 46.0, 34.0, 72.0, "Housing axial Y width"),
                _p("housing_block", "center_height_mm", 48.0, 36.0, 74.0, "Protected shaft centerline height", protected=True),
                _p("housing_block", "bore_dia_mm", 52.0, 38.0, 76.0, "Outer bearing seat bore diameter"),
                _p("housing_block", "bolt_spacing_mm", 116.0, 84.0, 175.0, "Base mounting bolt spacing"),
                _p("housing_block", "hole_dia_mm", 12.0, 9.0, 16.0, "Base mounting hole diameter"),
            ],
        ),
        _comp(
            "bearing_ring", "Deep-Groove Ball Bearing", "catalog_bearing", "52100 Bearing Steel", 7810.0,
            ["BearingRing"],
            [
                _p("bearing_ring", "od_mm", 51.6, 37.6, 75.6, "Bearing outer diameter"),
                _p("bearing_ring", "id_mm", 26.0, 18.0, 42.0, "Bearing inner bore diameter"),
                _p("bearing_ring", "width_mm", 18.0, 12.0, 30.0, "Bearing axial width"),
            ],
        ),
        _comp(
            "drive_shaft", "Main Drive Shaft", "drivetrain_team", "4340 Alloy Steel", 7850.0,
            ["ShaftCylinder"],
            [
                _p("drive_shaft", "shaft_dia_mm", 25.4, 17.4, 41.4, "Shaft journal diameter"),
                _p("drive_shaft", "shaft_length_mm", 120.0, 80.0, 200.0, "Shaft total axial length"),
            ],
        ),
        _comp(
            "base_subplate", "Machined Subplate", "frame", "A36 Steel", 7850.0,
            ["Subplate", "BoltHoles"],
            [
                _p("base_subplate", "length_mm", 170.0, 125.0, 240.0, "Subplate X length"),
                _p("base_subplate", "width_mm", 66.0, 46.0, 96.0, "Subplate Y width"),
                _p("base_subplate", "thickness_mm", 12.0, 8.0, 20.0, "Subplate thickness"),
                _p("base_subplate", "bolt_spacing_mm", 116.0, 84.0, 175.0, "Subplate tapped hole pitch"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        st = p["base_subplate.thickness_mm"]
        ch = p["housing_block.center_height_mm"]
        bw = p["housing_block.base_width_mm"]
        bore_r = p["housing_block.bore_dia_mm"] / 2.0
        arch_r = bore_r + 14.0
        sub = _plate_with_2_holes(
            p["base_subplate.length_mm"], p["base_subplate.width_mm"], st,
            p["base_subplate.bolt_spacing_mm"], p["housing_block.hole_dia_mm"], z0=0.0,
        )
        foot = _plate_with_2_holes(
            p["housing_block.base_length_mm"], bw, 16.0,
            p["housing_block.bolt_spacing_mm"], p["housing_block.hole_dia_mm"], z0=st,
        )
        pillar = Pos(0, 0, st + 14.0) * Box(arch_r * 1.8, bw, ch - 14.0, align=_CTR_MIN)
        arch = Pos(0, -bw / 2.0, st + ch) * Rot(-90, 0, 0) * Cylinder(arch_r, bw, align=_CTR_MIN)
        bore_cut = Pos(0, -bw / 2.0 - 2.0, st + ch) * Rot(-90, 0, 0) * Cylinder(bore_r, bw + 4.0, align=_CTR_MIN)
        housing = (foot + pillar + arch) - bore_cut

        brw = p["bearing_ring.width_mm"]
        bearing = (
            Pos(0, -brw / 2.0, st + ch) * Rot(-90, 0, 0) * Cylinder(p["bearing_ring.od_mm"] / 2.0, brw, align=_CTR_MIN)
            - Pos(0, -brw / 2.0 - 1.0, st + ch) * Rot(-90, 0, 0) * Cylinder(p["bearing_ring.id_mm"] / 2.0, brw + 2.0, align=_CTR_MIN)
        )
        sl = p["drive_shaft.shaft_length_mm"]
        shaft = Pos(0, -sl / 2.0, st + ch) * Rot(-90, 0, 0) * Cylinder(p["drive_shaft.shaft_dia_mm"] / 2.0, sl, align=_CTR_MIN)
        return {
            "housing_block": housing,
            "bearing_ring": bearing,
            "drive_shaft": shaft,
            "base_subplate": sub,
        }

    formulas = [
        _c_bolt_match("c_pillow_subplate_bolt", "housing_block", "bolt_spacing_mm", "base_subplate", "bolt_spacing_mm"),
        _c_shaft_bore("c_housing_bearing_fit", "housing_block", "bore_dia_mm", "bearing_ring", "od_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_bearing_shaft_fit", "bearing_ring", "id_mm", "drive_shaft", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_wall_margin_span("c_pillow_base_margin", "housing_block", "base_length_mm", "bolt_spacing_mm", "hole_dia_mm", min_margin=8.0),
        _c_diff_min("c_housing_covers_bearing", "envelope_fit", "housing_block", "base_width_mm", "bearing_ring", "width_mm", min_clr=8.0),
    ]
    return AssemblyFamilyDef(
        family_id="pillow_block",
        display_name="Pillow Block Shaft-Bearing Housing",
        domain="drivetrain_bearings",
        split="dev",
        description="Cast-iron pillow block housing, deep-groove ball bearing, alloy drive shaft, and machined subplate.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["housing_block", "drive_shaft"],
        unowned_components=["bearing_ring", "base_subplate"],
        coupled_param_groups=[["housing_block.base_length_mm", "housing_block.bolt_spacing_mm"]],
        primary_resize_param="housing_block.base_width_mm",
        secondary_resize_param="drive_shaft.shaft_length_mm",
        protected_datum_param="housing_block.center_height_mm",
        infeasible_param="drive_shaft.shaft_dia_mm",
        infeasible_target=29.0,
    )


def _family_flanged_bearing_housing() -> AssemblyFamilyDef:
    components = [
        _comp(
            "flange_housing", "4-Bolt Flanged Bearing Housing", "drivetrain_team", "6061-T6 Aluminum", 2700.0,
            ["SquareFlange", "BearingCup", "BearingBore"],
            [
                _p("flange_housing", "flange_od_mm", 118.0, 88.0, 170.0, "Circular flange OD"),
                _p("flange_housing", "flange_thickness_mm", 14.0, 8.0, 22.0, "Flange thickness"),
                _p("flange_housing", "cup_length_mm", 32.0, 20.0, 54.0, "Bearing cup axial length"),
                _p("flange_housing", "bore_dia_mm", 47.5, 36.0, 68.0, "Bearing cup bore diameter"),
                _p("flange_housing", "bolt_circle_mm", 94.0, 72.0, 140.0, "4-bolt mounting BCD"),
                _p("flange_housing", "hole_dia_mm", 9.0, 7.5, 13.0, "Flange bolt hole diameter"),
            ],
        ),
        _comp(
            "bulkhead_plate", "Gearbox Wall Plate", "frame", "A36 Steel", 7850.0,
            ["GearboxWall", "ThroughBore"],
            [
                _p("bulkhead_plate", "plate_od_mm", 130.0, 96.0, 185.0, "Wall interface outer diameter"),
                _p("bulkhead_plate", "plate_thickness_mm", 10.0, 8.0, 16.0, "Protected wall datum thickness", protected=True),
                _p("bulkhead_plate", "bolt_circle_mm", 94.0, 72.0, 140.0, "Wall tapped BCD"),
            ],
        ),
        _comp(
            "cartridge_bearing", "Cartridge Roller Bearing", "catalog_bearing", "52100 Bearing Steel", 7810.0,
            ["RollerBearing"],
            [
                _p("cartridge_bearing", "od_mm", 47.0, 35.5, 67.5, "Bearing OD"),
                _p("cartridge_bearing", "id_mm", 22.0, 16.0, 36.0, "Bearing ID"),
                _p("cartridge_bearing", "width_mm", 16.0, 10.0, 26.0, "Bearing width"),
            ],
        ),
        _comp(
            "spindle_shaft", "Output Spindle Shaft", "drivetrain_team", "4140 Steel", 7850.0,
            ["SpindleBody"],
            [
                _p("spindle_shaft", "shaft_dia_mm", 21.5, 15.5, 35.5, "Spindle journal diameter"),
                _p("spindle_shaft", "shaft_length_mm", 95.0, 65.0, 150.0, "Spindle axial length"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        pt = p["bulkhead_plate.plate_thickness_mm"]
        ft = p["flange_housing.flange_thickness_mm"]
        cl = p["flange_housing.cup_length_mm"]
        bore_r = p["flange_housing.bore_dia_mm"] / 2.0
        hd = p["flange_housing.hole_dia_mm"]

        wall = _ring_flange(
            p["bulkhead_plate.plate_od_mm"], bore_r * 2.0 + 4.0, pt,
            p["bulkhead_plate.bolt_circle_mm"], hd, 4, z0=0.0,
        )
        flange = _ring_flange(
            p["flange_housing.flange_od_mm"], bore_r * 2.0, ft,
            p["flange_housing.bolt_circle_mm"], hd, 4, z0=pt,
        )
        cup_od = bore_r * 2.0 + 16.0
        cup = (
            Pos(0, 0, pt + ft) * Cylinder(cup_od / 2.0, cl, align=_CTR_MIN)
            - Pos(0, 0, pt + ft - 1.0) * Cylinder(bore_r, cl + 2.0, align=_CTR_MIN)
        )
        housing = flange + cup

        brw = p["cartridge_bearing.width_mm"]
        bearing = (
            Pos(0, 0, pt + ft + 2.0) * Cylinder(p["cartridge_bearing.od_mm"] / 2.0, brw, align=_CTR_MIN)
            - Pos(0, 0, pt + ft + 1.0) * Cylinder(p["cartridge_bearing.id_mm"] / 2.0, brw + 2.0, align=_CTR_MIN)
        )
        shaft = Pos(0, 0, -15.0) * Cylinder(p["spindle_shaft.shaft_dia_mm"] / 2.0, p["spindle_shaft.shaft_length_mm"], align=_CTR_MIN)
        return {
            "flange_housing": housing,
            "bulkhead_plate": wall,
            "cartridge_bearing": bearing,
            "spindle_shaft": shaft,
        }

    formulas = [
        _c_bolt_match("c_flange_wall_bcd", "flange_housing", "bolt_circle_mm", "bulkhead_plate", "bolt_circle_mm"),
        _c_shaft_bore("c_cup_bearing_clr", "flange_housing", "bore_dia_mm", "cartridge_bearing", "od_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_bearing_spindle_clr", "cartridge_bearing", "id_mm", "spindle_shaft", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_radial_wall_margin("c_flange_bcd_margin", "flange_housing", "flange_od_mm", "bolt_circle_mm", min_wall=6.0, extra_hole_param="hole_dia_mm"),
        _c_diff_min("c_cup_depth_covers_brg", "envelope_fit", "flange_housing", "cup_length_mm", "cartridge_bearing", "width_mm", min_clr=6.0),
    ]
    return AssemblyFamilyDef(
        family_id="flanged_bearing_housing",
        display_name="4-Bolt Flanged Spindle Bearing Housing",
        domain="drivetrain_bearings",
        split="dev",
        description="4-bolt circular flanged bearing housing mated to a gearbox bulkhead, cartridge bearing, and output spindle.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["flange_housing", "spindle_shaft"],
        unowned_components=["bulkhead_plate", "cartridge_bearing"],
        coupled_param_groups=[["flange_housing.flange_od_mm", "flange_housing.bolt_circle_mm"]],
        primary_resize_param="flange_housing.cup_length_mm",
        secondary_resize_param="flange_housing.flange_od_mm",
        protected_datum_param="bulkhead_plate.plate_thickness_mm",
        infeasible_param="spindle_shaft.shaft_dia_mm",
        infeasible_target=25.0,
    )


def _family_gearbox_end_cap() -> AssemblyFamilyDef:
    components = [
        _comp(
            "gearbox_case", "Gearbox Housing Face", "frame", "A356 Cast Aluminum", 2670.0,
            ["HousingRim", "SealCounterbore"],
            [
                _p("gearbox_case", "outer_od_mm", 148.0, 115.0, 210.0, "Case mating rim OD"),
                _p("gearbox_case", "inner_bore_mm", 82.0, 62.0, 118.0, "Case pilot bore diameter"),
                _p("gearbox_case", "case_depth_mm", 40.0, 28.0, 65.0, "Protected case datum depth", protected=True),
                _p("gearbox_case", "bolt_circle_mm", 122.0, 94.0, 175.0, "6-bolt end-cap BCD"),
            ],
        ),
        _comp(
            "end_cap", "Machined Gearbox End Cap", "drivetrain_team", "6061-T6 Aluminum", 2700.0,
            ["CapFlange", "PilotSpigot", "SealBore"],
            [
                _p("end_cap", "cap_od_mm", 146.0, 112.0, 208.0, "End cap outer diameter"),
                _p("end_cap", "cap_thickness_mm", 16.0, 10.0, 28.0, "End cap plate thickness"),
                _p("end_cap", "spigot_od_mm", 81.4, 61.4, 117.4, "Centering pilot spigot OD"),
                _p("end_cap", "seal_bore_mm", 38.0, 28.0, 56.0, "Lip seal bore diameter"),
                _p("end_cap", "bolt_circle_mm", 122.0, 94.0, 175.0, "End cap 6-bolt BCD"),
                _p("end_cap", "hole_dia_mm", 9.0, 7.5, 12.0, "End cap bolt hole diameter"),
            ],
        ),
        _comp(
            "oil_seal", "Rotary Lip Oil Seal", "catalog_seal", "FKM Fluoroelastomer", 1800.0,
            ["SealRing"],
            [
                _p("oil_seal", "seal_od_mm", 37.6, 27.6, 55.6, "Oil seal OD"),
                _p("oil_seal", "seal_id_mm", 24.5, 18.0, 38.0, "Oil seal shaft lip ID"),
                _p("oil_seal", "seal_width_mm", 8.0, 5.0, 14.0, "Oil seal axial width"),
            ],
        ),
        _comp(
            "input_shaft", "Gearbox Input Shaft", "drivetrain_team", "8620 Case-Hardened Steel", 7850.0,
            ["InputShaft"],
            [
                _p("input_shaft", "shaft_dia_mm", 24.0, 17.5, 37.5, "Input shaft seal journal"),
                _p("input_shaft", "shaft_length_mm", 105.0, 75.0, 160.0, "Input shaft length"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        cd = p["gearbox_case.case_depth_mm"]
        ct = p["end_cap.cap_thickness_mm"]
        hd = p["end_cap.hole_dia_mm"]
        case = _ring_flange(
            p["gearbox_case.outer_od_mm"], p["gearbox_case.inner_bore_mm"], cd,
            p["gearbox_case.bolt_circle_mm"], hd, 6, z0=0.0,
        )
        cap_plate = _ring_flange(
            p["end_cap.cap_od_mm"], p["end_cap.seal_bore_mm"], ct,
            p["end_cap.bolt_circle_mm"], hd, 6, z0=cd,
        )
        spigot = (
            Pos(0, 0, cd - 8.0) * Cylinder(p["end_cap.spigot_od_mm"] / 2.0, 8.0, align=_CTR_MIN)
            - Pos(0, 0, cd - 9.0) * Cylinder(p["end_cap.seal_bore_mm"] / 2.0, 10.0, align=_CTR_MIN)
        )
        cap = cap_plate + spigot

        sw = p["oil_seal.seal_width_mm"]
        seal = (
            Pos(0, 0, cd + 2.0) * Cylinder(p["oil_seal.seal_od_mm"] / 2.0, sw, align=_CTR_MIN)
            - Pos(0, 0, cd + 1.0) * Cylinder(p["oil_seal.seal_id_mm"] / 2.0, sw + 2.0, align=_CTR_MIN)
        )
        shaft = Pos(0, 0, 5.0) * Cylinder(p["input_shaft.shaft_dia_mm"] / 2.0, p["input_shaft.shaft_length_mm"], align=_CTR_MIN)
        return {"gearbox_case": case, "end_cap": cap, "oil_seal": seal, "input_shaft": shaft}

    formulas = [
        _c_bolt_match("c_cap_case_bcd", "end_cap", "bolt_circle_mm", "gearbox_case", "bolt_circle_mm"),
        _c_shaft_bore("c_spigot_pilot_clr", "gearbox_case", "inner_bore_mm", "end_cap", "spigot_od_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_seal_bore_clr", "end_cap", "seal_bore_mm", "oil_seal", "seal_od_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_seal_shaft_clr", "oil_seal", "seal_id_mm", "input_shaft", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_radial_wall_margin("c_cap_outer_margin", "end_cap", "cap_od_mm", "bolt_circle_mm", min_wall=6.0, extra_hole_param="hole_dia_mm"),
    ]
    return AssemblyFamilyDef(
        family_id="gearbox_end_cap",
        display_name="Gearbox End Cap & Rotary Oil Seal Assembly",
        domain="drivetrain_bearings",
        split="held_out",
        description="6-bolt machined gearbox end cap with pilot spigot, FKM rotary lip seal, and input shaft.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["end_cap", "input_shaft"],
        unowned_components=["gearbox_case", "oil_seal"],
        coupled_param_groups=[["end_cap.cap_od_mm", "end_cap.bolt_circle_mm"]],
        primary_resize_param="end_cap.cap_thickness_mm",
        secondary_resize_param="end_cap.cap_od_mm",
        protected_datum_param="gearbox_case.case_depth_mm",
        infeasible_param="end_cap.spigot_od_mm",
        infeasible_target=85.0,
    )


def _family_shaft_coupler_collar() -> AssemblyFamilyDef:
    components = [
        _comp(
            "coupler_hub", "Clamping Shaft Coupler", "drivetrain_team", "7075-T6 Aluminum", 2810.0,
            ["CouplerBody", "ThroughBore", "Keyway"],
            [
                _p("coupler_hub", "outer_dia_mm", 56.0, 42.0, 84.0, "Coupler outer diameter"),
                _p("coupler_hub", "bore_dia_mm", 25.4, 18.0, 40.0, "Coupler central shaft bore"),
                _p("coupler_hub", "length_mm", 62.0, 44.0, 96.0, "Coupler axial length"),
            ],
        ),
        _comp(
            "shaft_a", "Motor Input Shaft", "motor_side", "4140 Steel", 7850.0,
            ["InputShaft"],
            [
                _p("shaft_a", "shaft_dia_mm", 25.0, 17.6, 39.6, "Protected motor shaft diameter", protected=True),
                _p("shaft_a", "length_mm", 64.0, 40.0, 100.0, "Input shaft stub length"),
            ],
        ),
        _comp(
            "shaft_b", "Driven Load Shaft", "drivetrain_team", "4140 Steel", 7850.0,
            ["OutputShaft"],
            [
                _p("shaft_b", "shaft_dia_mm", 25.0, 17.6, 39.6, "Driven shaft diameter"),
                _p("shaft_b", "length_mm", 64.0, 40.0, 100.0, "Driven shaft stub length"),
            ],
        ),
        _comp(
            "guard_shroud", "Safety Coupler Guard", "drivetrain_team", "6061-T6 Aluminum", 2700.0,
            ["GuardSleeve"],
            [
                _p("guard_shroud", "inner_dia_mm", 68.0, 50.0, 106.0, "Guard shroud inner diameter"),
                _p("guard_shroud", "wall_thickness_mm", 5.0, 3.0, 10.0, "Guard shroud wall thickness"),
                _p("guard_shroud", "length_mm", 78.0, 54.0, 118.0, "Guard shroud axial length"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        cl = p["coupler_hub.length_mm"]
        coupler = (
            Pos(0, 0, -cl / 2.0) * Cylinder(p["coupler_hub.outer_dia_mm"] / 2.0, cl, align=_CTR_MIN)
            - Pos(0, 0, -cl / 2.0 - 1.0) * Cylinder(p["coupler_hub.bore_dia_mm"] / 2.0, cl + 2.0, align=_CTR_MIN)
        )
        la = p["shaft_a.length_mm"]
        lb = p["shaft_b.length_mm"]
        # Leave 2 mm axial gap at z=0 between the two coupled shafts
        sa = Pos(0, 0, -la - 1.0) * Cylinder(p["shaft_a.shaft_dia_mm"] / 2.0, la, align=_CTR_MIN)
        sb = Pos(0, 0, 1.0) * Cylinder(p["shaft_b.shaft_dia_mm"] / 2.0, lb, align=_CTR_MIN)
        gl = p["guard_shroud.length_mm"]
        gid = p["guard_shroud.inner_dia_mm"]
        god = gid + 2.0 * p["guard_shroud.wall_thickness_mm"]
        guard = (
            Pos(0, 0, -gl / 2.0) * Cylinder(god / 2.0, gl, align=_CTR_MIN)
            - Pos(0, 0, -gl / 2.0 - 1.0) * Cylinder(gid / 2.0, gl + 2.0, align=_CTR_MIN)
        )
        return {"coupler_hub": coupler, "shaft_a": sa, "shaft_b": sb, "guard_shroud": guard}

    formulas = [
        _c_shaft_bore("c_coupler_shaft_a", "coupler_hub", "bore_dia_mm", "shaft_a", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_coupler_shaft_b", "coupler_hub", "bore_dia_mm", "shaft_b", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_radial_wall_margin("c_coupler_wall", "coupler_hub", "outer_dia_mm", "bore_dia_mm", min_wall=10.0),
        _c_shaft_bore("c_guard_coupler_clr", "guard_shroud", "inner_dia_mm", "coupler_hub", "outer_dia_mm", min_clr=4.0, max_clr=22.0),
        _c_diff_min("c_guard_covers_coupler", "envelope_fit", "guard_shroud", "length_mm", "coupler_hub", "length_mm", min_clr=8.0),
    ]
    return AssemblyFamilyDef(
        family_id="shaft_coupler_collar",
        display_name="Rigid Shaft Coupler & Guard Shroud",
        domain="drivetrain_bearings",
        split="held_out",
        description="Precision shaft coupler joining input/output shafts inside an enclosing aluminum safety shroud.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["coupler_hub", "shaft_b", "guard_shroud"],
        unowned_components=["shaft_a"],
        coupled_param_groups=[
            ["coupler_hub.outer_dia_mm", "guard_shroud.inner_dia_mm"],
            ["coupler_hub.length_mm", "guard_shroud.length_mm"],
        ],
        primary_resize_param="coupler_hub.outer_dia_mm",
        secondary_resize_param="coupler_hub.length_mm",
        protected_datum_param="shaft_a.shaft_dia_mm",
        infeasible_param="coupler_hub.bore_dia_mm",
        infeasible_target=22.0,
    )


def _family_planetary_carrier_plate() -> AssemblyFamilyDef:
    components = [
        _comp(
            "carrier_disc", "Planetary Carrier Disc", "drivetrain_team", "4340 Alloy Steel", 7850.0,
            ["CarrierPlate", "CenterHubBore", "ThreePlanetBores"],
            [
                _p("carrier_disc", "outer_dia_mm", 132.0, 98.0, 190.0, "Carrier outer diameter"),
                _p("carrier_disc", "thickness_mm", 14.0, 9.0, 22.0, "Carrier plate thickness"),
                _p("carrier_disc", "planet_bcd_mm", 78.0, 58.0, 118.0, "3-planet pin bolt circle"),
                _p("carrier_disc", "pin_bore_dia_mm", 14.4, 10.4, 22.4, "Planet pin bore diameter"),
                _p("carrier_disc", "sun_clearance_bore_mm", 32.0, 22.0, 48.0, "Sun shaft pass-through bore"),
            ],
        ),
        _comp(
            "carrier_cover", "Planetary Cage Cover", "drivetrain_team", "4340 Alloy Steel", 7850.0,
            ["CageCoverDisc"],
            [
                _p("carrier_cover", "outer_dia_mm", 132.0, 98.0, 190.0, "Cover plate outer diameter"),
                _p("carrier_cover", "thickness_mm", 10.0, 6.0, 18.0, "Cover plate thickness"),
                _p("carrier_cover", "planet_bcd_mm", 78.0, 58.0, 118.0, "Cover 3-planet BCD"),
            ],
        ),
        _comp(
            "planet_pins", "3x Hardened Planet Pins", "drivetrain_team", "52100 Bearing Steel", 7810.0,
            ["PlanetPinTriad"],
            [
                _p("planet_pins", "pin_dia_mm", 14.0, 10.0, 22.0, "Planet pin diameter"),
                _p("planet_pins", "pin_bcd_mm", 78.0, 58.0, 118.0, "Planet pin pitch circle"),
                _p("planet_pins", "pin_span_mm", 36.0, 22.0, 58.0, "Cage internal axial span"),
            ],
        ),
        _comp(
            "sun_shaft", "Central Sun Gear Shaft", "gear_train", "8620 Steel", 7850.0,
            ["SunShaft"],
            [
                _p("sun_shaft", "shaft_dia_mm", 26.0, 18.0, 40.0, "Protected sun shaft OD", protected=True),
                _p("sun_shaft", "length_mm", 82.0, 56.0, 120.0, "Sun shaft length"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        t1 = p["carrier_disc.thickness_mm"]
        t2 = p["carrier_cover.thickness_mm"]
        span = p["planet_pins.pin_span_mm"]
        pbore = p["carrier_disc.pin_bore_dia_mm"]
        sun_b = p["carrier_disc.sun_clearance_bore_mm"]
        disc = _ring_flange(p["carrier_disc.outer_dia_mm"], sun_b, t1, p["carrier_disc.planet_bcd_mm"], pbore, 3, z0=0.0)
        cover = _ring_flange(p["carrier_cover.outer_dia_mm"], sun_b, t2, p["carrier_cover.planet_bcd_mm"], pbore, 3, z0=t1 + span)

        pins: list[Shape] = []
        r_bcd = p["planet_pins.pin_bcd_mm"] / 2.0
        pr = p["planet_pins.pin_dia_mm"] / 2.0
        for i in range(3):
            ang = math.radians(i * 120.0)
            pins.append(
                Pos(r_bcd * math.cos(ang), r_bcd * math.sin(ang), 0.5)
                * Cylinder(pr, t1 + span + t2 - 1.0, align=_CTR_MIN)
            )
        sun = Pos(0, 0, -10.0) * Cylinder(p["sun_shaft.shaft_dia_mm"] / 2.0, p["sun_shaft.length_mm"], align=_CTR_MIN)
        return {
            "carrier_disc": disc,
            "carrier_cover": cover,
            "planet_pins": Compound(pins),
            "sun_shaft": sun,
        }

    formulas = [
        _c_bolt_match("c_disc_cover_bcd", "carrier_disc", "planet_bcd_mm", "carrier_cover", "planet_bcd_mm"),
        _c_bolt_match("c_disc_pins_bcd", "carrier_disc", "planet_bcd_mm", "planet_pins", "pin_bcd_mm"),
        _c_shaft_bore("c_pin_bore_clr", "carrier_disc", "pin_bore_dia_mm", "planet_pins", "pin_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_sun_clearance", "carrier_disc", "sun_clearance_bore_mm", "sun_shaft", "shaft_dia_mm", min_clr=2.0, max_clr=14.0),
        _c_radial_wall_margin("c_carrier_rim_wall", "carrier_disc", "outer_dia_mm", "planet_bcd_mm", min_wall=10.0, extra_hole_param="pin_bore_dia_mm"),
    ]
    return AssemblyFamilyDef(
        family_id="planetary_carrier_plate",
        display_name="3-Planet Gearbox Carrier Cage",
        domain="drivetrain_bearings",
        split="held_out",
        description="Planetary carrier disc, mating cage cover, 3 hardened planet pins on a 120-deg BCD, and sun shaft.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["carrier_disc", "carrier_cover", "planet_pins"],
        unowned_components=["sun_shaft"],
        coupled_param_groups=[
            ["carrier_disc.planet_bcd_mm", "carrier_cover.planet_bcd_mm", "planet_pins.pin_bcd_mm"],
            ["carrier_disc.outer_dia_mm", "carrier_cover.outer_dia_mm"],
        ],
        primary_resize_param="planet_pins.pin_span_mm",
        secondary_resize_param="carrier_disc.outer_dia_mm",
        protected_datum_param="sun_shaft.shaft_dia_mm",
        infeasible_param="carrier_disc.sun_clearance_bore_mm",
        infeasible_target=24.0,
    )


def _family_eccentric_cam_block() -> AssemblyFamilyDef:
    components = [
        _comp(
            "cam_housing", "Eccentric Cam Guide Block", "drivetrain_team", "6061-T6 Aluminum", 2700.0,
            ["GuideBlock", "EccentricBore"],
            [
                _p("cam_housing", "width_mm", 110.0, 82.0, 160.0, "Cam block X width"),
                _p("cam_housing", "depth_mm", 96.0, 72.0, 145.0, "Cam block Y depth"),
                _p("cam_housing", "thickness_mm", 26.0, 18.0, 44.0, "Cam block axial Z thickness"),
                _p("cam_housing", "bore_dia_mm", 56.0, 42.0, 82.0, "Cam outer bore diameter"),
                _p("cam_housing", "eccentricity_mm", 6.0, 2.0, 14.0, "Protected cam throw eccentricity", protected=True),
            ],
        ),
        _comp(
            "eccentric_ring", "Eccentric Cam Disc", "drivetrain_team", "4140 Steel", 7850.0,
            ["CamOuterCyl", "OffsetShaftBore"],
            [
                _p("eccentric_ring", "outer_dia_mm", 55.2, 41.2, 81.2, "Cam disc outer diameter"),
                _p("eccentric_ring", "shaft_bore_mm", 22.4, 16.4, 34.4, "Offset shaft bore diameter"),
                _p("eccentric_ring", "width_mm", 24.0, 16.0, 42.0, "Cam disc axial thickness"),
            ],
        ),
        _comp(
            "cam_shaft", "Driven Cam Shaft", "drive_input", "4340 Steel", 7850.0,
            ["CamShaft"],
            [
                _p("cam_shaft", "shaft_dia_mm", 22.0, 16.0, 34.0, "Cam shaft diameter"),
                _p("cam_shaft", "length_mm", 84.0, 56.0, 130.0, "Cam shaft length"),
            ],
        ),
        _comp(
            "retainer_plate", "Axial Thrust Retainer Plate", "drivetrain_team", "6061-T6 Aluminum", 2700.0,
            ["ThrustPlate", "ShaftClearanceHole"],
            [
                _p("retainer_plate", "width_mm", 110.0, 82.0, 160.0, "Retainer plate X width"),
                _p("retainer_plate", "depth_mm", 96.0, 72.0, 145.0, "Retainer plate Y depth"),
                _p("retainer_plate", "thickness_mm", 8.0, 5.0, 14.0, "Retainer plate thickness"),
                _p("retainer_plate", "clearance_bore_mm", 40.0, 30.0, 62.0, "Retainer shaft clearance bore"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        bt = p["cam_housing.thickness_mm"]
        ecc = p["cam_housing.eccentricity_mm"]
        block = (
            Box(p["cam_housing.width_mm"], p["cam_housing.depth_mm"], bt, align=_CTR_MIN)
            - Pos(0, 0, -1.0) * Cylinder(p["cam_housing.bore_dia_mm"] / 2.0, bt + 2.0, align=_CTR_MIN)
        )
        rw = p["eccentric_ring.width_mm"]
        cam = (
            Pos(0, 0, 0.5) * Cylinder(p["eccentric_ring.outer_dia_mm"] / 2.0, rw, align=_CTR_MIN)
            - Pos(ecc, 0, -1.0) * Cylinder(p["eccentric_ring.shaft_bore_mm"] / 2.0, rw + 3.0, align=_CTR_MIN)
        )
        sl = p["cam_shaft.length_mm"]
        shaft = Pos(ecc, 0, -sl * 0.3) * Cylinder(p["cam_shaft.shaft_dia_mm"] / 2.0, sl, align=_CTR_MIN)
        ret = (
            Pos(0, 0, bt + 0.2) * Box(p["retainer_plate.width_mm"], p["retainer_plate.depth_mm"], p["retainer_plate.thickness_mm"], align=_CTR_MIN)
            - Pos(ecc, 0, bt - 1.0) * Cylinder(p["retainer_plate.clearance_bore_mm"] / 2.0, p["retainer_plate.thickness_mm"] + 3.0, align=_CTR_MIN)
        )
        return {"cam_housing": block, "eccentric_ring": cam, "cam_shaft": shaft, "retainer_plate": ret}

    formulas = [
        _c_shaft_bore("c_cam_housing_fit", "cam_housing", "bore_dia_mm", "eccentric_ring", "outer_dia_mm", min_clr=0.2, max_clr=2.0),
        _c_shaft_bore("c_cam_shaft_fit", "eccentric_ring", "shaft_bore_mm", "cam_shaft", "shaft_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_shaft_bore("c_retainer_shaft_clr", "retainer_plate", "clearance_bore_mm", "cam_shaft", "shaft_dia_mm", min_clr=4.0, max_clr=24.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_cam_min_wall",
                kind="wall_margin",
                component_a="eccentric_ring",
                component_b="cam_housing",
                params_involved=["eccentric_ring.outer_dia_mm", "eccentric_ring.shaft_bore_mm", "cam_housing.eccentricity_mm"],
                min_clearance_mm=5.0,
                description="Minimum eccentric cam thin-side wall >= 5.0 mm",
            ),
            evaluator=lambda p, _b: (
                (p["eccentric_ring.outer_dia_mm"] - p["eccentric_ring.shaft_bore_mm"]) / 2.0 - p["cam_housing.eccentricity_mm"],
                f"cam thin wall = {(p['eccentric_ring.outer_dia_mm'] - p['eccentric_ring.shaft_bore_mm']) / 2.0 - p['cam_housing.eccentricity_mm']:.3f} mm",
            ),
        ),
        _c_bolt_match("c_retainer_matches_block_w", "retainer_plate", "width_mm", "cam_housing", "width_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="eccentric_cam_block",
        display_name="Eccentric Cam & Thrust Retainer Assembly",
        domain="drivetrain_bearings",
        split="held_out",
        description="Eccentric cam guide block, offset-bored steel cam disc, input shaft, and axial thrust retainer plate.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["cam_housing", "eccentric_ring", "retainer_plate"],
        unowned_components=["cam_shaft"],
        coupled_param_groups=[
            ["cam_housing.width_mm", "retainer_plate.width_mm"],
            ["cam_housing.bore_dia_mm", "eccentric_ring.outer_dia_mm"],
        ],
        primary_resize_param="cam_housing.width_mm",
        secondary_resize_param="retainer_plate.thickness_mm",
        protected_datum_param="cam_housing.eccentricity_mm",
        infeasible_param="eccentric_ring.shaft_bore_mm",
        infeasible_target=19.0,
    )


# ---------------------------------------------------------------------------
# Domain 4: Bolted Flanges & Fluid Manifolds (6 families: 2 dev, 4 held_out)
# ---------------------------------------------------------------------------

def _family_pipe_flange_pair() -> AssemblyFamilyDef:
    components = [
        _comp(
            "flange_a", "Upstream Pipe Flange", "fluid_team", "316 Stainless Steel", 8000.0,
            ["FlangeDiscA", "PipeNeckA", "BoltCircleA"],
            [
                _p("flange_a", "outer_dia_mm", 145.0, 110.0, 210.0, "Upstream flange OD"),
                _p("flange_a", "bore_dia_mm", 50.0, 34.0, 80.0, "Protected flow bore diameter", protected=True),
                _p("flange_a", "thickness_mm", 16.0, 10.0, 26.0, "Upstream flange thickness"),
                _p("flange_a", "bolt_circle_mm", 112.0, 84.0, 168.0, "6-bolt flange BCD"),
                _p("flange_a", "hole_dia_mm", 12.0, 9.5, 16.0, "Flange bolt clearance hole"),
            ],
        ),
        _comp(
            "flange_b", "Downstream Pipe Flange", "fluid_team", "316 Stainless Steel", 8000.0,
            ["FlangeDiscB", "PipeNeckB", "BoltCircleB"],
            [
                _p("flange_b", "outer_dia_mm", 145.0, 110.0, 210.0, "Downstream flange OD"),
                _p("flange_b", "thickness_mm", 16.0, 10.0, 26.0, "Downstream flange thickness"),
                _p("flange_b", "bolt_circle_mm", 112.0, 84.0, 168.0, "Downstream 6-bolt BCD"),
            ],
        ),
        _comp(
            "seal_gasket", "PTFE Spiral-Wound Gasket", "seal_spec", "PTFE + 316SS", 2200.0,
            ["GasketRing"],
            [
                _p("seal_gasket", "gasket_od_mm", 94.0, 70.0, 138.0, "Gasket outer diameter inside bolt circle"),
                _p("seal_gasket", "gasket_id_mm", 52.0, 36.0, 82.0, "Gasket inner diameter"),
                _p("seal_gasket", "thickness_mm", 3.2, 2.0, 6.0, "Compressed gasket thickness"),
            ],
        ),
        _comp(
            "flange_studs", "6x M10 Studs", "hardware", "B8M Stainless", 7900.0,
            ["StudCircle"],
            [
                _p("flange_studs", "stud_dia_mm", 10.0, 8.0, 13.0, "Flange stud diameter", protected=True),
                _p("flange_studs", "bolt_circle_mm", 112.0, 84.0, 168.0, "Stud bolt circle diameter"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        ta = p["flange_a.thickness_mm"]
        tb = p["flange_b.thickness_mm"]
        gt = p["seal_gasket.thickness_mm"]
        bore = p["flange_a.bore_dia_mm"]
        hd = p["flange_a.hole_dia_mm"]

        fa_disc = _ring_flange(p["flange_a.outer_dia_mm"], bore, ta, p["flange_a.bolt_circle_mm"], hd, 6, z0=0.0)
        neck_a = (
            Pos(0, 0, -24.0) * Cylinder(bore / 2.0 + 7.0, 24.0, align=_CTR_MIN)
            - Pos(0, 0, -25.0) * Cylinder(bore / 2.0, 26.0, align=_CTR_MIN)
        )
        fa = fa_disc + neck_a

        gasket = (
            Pos(0, 0, ta + 0.05) * Cylinder(p["seal_gasket.gasket_od_mm"] / 2.0, gt, align=_CTR_MIN)
            - Pos(0, 0, ta - 1.0) * Cylinder(p["seal_gasket.gasket_id_mm"] / 2.0, gt + 2.0, align=_CTR_MIN)
        )
        zb = ta + gt + 0.1
        fb_disc = _ring_flange(p["flange_b.outer_dia_mm"], bore, tb, p["flange_b.bolt_circle_mm"], hd, 6, z0=zb)
        neck_b = (
            Pos(0, 0, zb + tb) * Cylinder(bore / 2.0 + 7.0, 24.0, align=_CTR_MIN)
            - Pos(0, 0, zb + tb - 1.0) * Cylinder(bore / 2.0, 26.0, align=_CTR_MIN)
        )
        fb = fb_disc + neck_b

        studs = _bolt_circle_compound(
            p["flange_studs.bolt_circle_mm"], 6, p["flange_studs.stud_dia_mm"],
            zb + tb + 0.2, p["flange_studs.stud_dia_mm"] * 1.55, 7.0, z_shank_start=0.0,
        )
        return {"flange_a": fa, "flange_b": fb, "seal_gasket": gasket, "flange_studs": studs}

    formulas = [
        _c_bolt_match("c_flange_pair_bcd", "flange_a", "bolt_circle_mm", "flange_b", "bolt_circle_mm"),
        _c_bolt_match("c_flange_studs_bcd", "flange_a", "bolt_circle_mm", "flange_studs", "bolt_circle_mm"),
        _c_radial_wall_margin("c_flange_outer_lig", "flange_a", "outer_dia_mm", "bolt_circle_mm", min_wall=8.0, extra_hole_param="hole_dia_mm"),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_gasket_inside_bolts",
                kind="wall_margin",
                component_a="flange_a",
                component_b="seal_gasket",
                params_involved=["flange_a.bolt_circle_mm", "flange_a.hole_dia_mm", "seal_gasket.gasket_od_mm"],
                min_clearance_mm=2.0,
                description="Gasket OD stays inside flange bolt circle >= 2.0 mm radially",
            ),
            evaluator=lambda p, _b: (
                (p["flange_a.bolt_circle_mm"] - p["flange_a.hole_dia_mm"] - p["seal_gasket.gasket_od_mm"]) / 2.0,
                f"gasket-bolt radial clr = {(p['flange_a.bolt_circle_mm'] - p['flange_a.hole_dia_mm'] - p['seal_gasket.gasket_od_mm']) / 2.0:.3f} mm",
            ),
        ),
        _c_bolt_match("c_flange_pair_od", "flange_a", "outer_dia_mm", "flange_b", "outer_dia_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="pipe_flange_pair",
        display_name="DN50 Bolted Pipe Flange Pair & Gasket",
        domain="flanges_manifolds",
        split="dev",
        description="Matched 6-bolt stainless weld-neck pipe flanges, spiral-wound PTFE gasket, and M10 flange studs.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["flange_a", "flange_b", "flange_studs"],
        unowned_components=["seal_gasket"],
        coupled_param_groups=[
            ["flange_a.outer_dia_mm", "flange_b.outer_dia_mm"],
            ["flange_a.bolt_circle_mm", "flange_b.bolt_circle_mm", "flange_studs.bolt_circle_mm"],
        ],
        primary_resize_param="flange_a.thickness_mm",
        secondary_resize_param="flange_a.outer_dia_mm",
        protected_datum_param="flange_a.bore_dia_mm",
        infeasible_param="flange_a.bolt_circle_mm",
        infeasible_target=96.0,
    )


def _family_hydraulic_manifold_block() -> AssemblyFamilyDef:
    components = [
        _comp(
            "manifold_body", "Hydraulic Distribution Manifold", "fluid_team", "6061-T651 Aluminum", 2700.0,
            ["ManifoldBlock", "MainGallery", "CrossPorts"],
            [
                _p("manifold_body", "length_mm", 160.0, 120.0, 230.0, "Manifold X length"),
                _p("manifold_body", "width_mm", 76.0, 56.0, 115.0, "Manifold Y width"),
                _p("manifold_body", "height_mm", 62.0, 46.0, 96.0, "Manifold Z height"),
                _p("manifold_body", "port_spacing_mm", 84.0, 56.0, 140.0, "Top cartridge port spacing"),
                _p("manifold_body", "port_bore_mm", 18.0, 14.0, 26.0, "Protected SAE port thread bore", protected=True),
            ],
        ),
        _comp(
            "cartridge_cap", "Dual Cartridge Retaining Plate", "fluid_team", "6061-T6 Aluminum", 2700.0,
            ["RetainingPlate", "PortClearances"],
            [
                _p("cartridge_cap", "length_mm", 132.0, 96.0, 195.0, "Retainer plate X length"),
                _p("cartridge_cap", "width_mm", 58.0, 44.0, 88.0, "Retainer plate Y width"),
                _p("cartridge_cap", "thickness_mm", 12.0, 8.0, 20.0, "Retainer plate thickness"),
                _p("cartridge_cap", "port_spacing_mm", 84.0, 56.0, 140.0, "Retainer port pitch"),
            ],
        ),
        _comp(
            "valve_cartridges", "2x Proportional Cartridge Valves", "catalog_valve", "416 Stainless Steel", 7750.0,
            ["CartridgePair"],
            [
                _p("valve_cartridges", "cartridge_dia_mm", 17.4, 13.4, 25.4, "Cartridge body diameter"),
                _p("valve_cartridges", "port_spacing_mm", 84.0, 56.0, 140.0, "Cartridge center pitch"),
                _p("valve_cartridges", "coil_height_mm", 34.0, 22.0, 52.0, "External solenoid coil height"),
            ],
        ),
        _comp(
            "mount_subplate", "Hydraulic Subplate", "frame", "A36 Steel", 7850.0,
            ["SubplateBase"],
            [
                _p("mount_subplate", "length_mm", 180.0, 136.0, 250.0, "Subplate X length"),
                _p("mount_subplate", "width_mm", 94.0, 70.0, 135.0, "Subplate Y width"),
                _p("mount_subplate", "thickness_mm", 12.0, 8.0, 20.0, "Subplate thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        st = p["mount_subplate.thickness_mm"]
        mh = p["manifold_body.height_mm"]
        pb = p["manifold_body.port_bore_mm"]
        ct = p["cartridge_cap.thickness_mm"]

        sub = Box(p["mount_subplate.length_mm"], p["mount_subplate.width_mm"], st, align=_CTR_MIN)
        body = _plate_with_2_holes(
            p["manifold_body.length_mm"], p["manifold_body.width_mm"], mh,
            p["manifold_body.port_spacing_mm"], pb, z0=st,
        )
        cap = _plate_with_2_holes(
            p["cartridge_cap.length_mm"], p["cartridge_cap.width_mm"], ct,
            p["cartridge_cap.port_spacing_mm"], pb + 0.4, z0=st + mh,
        )
        cartridges = _bolt_pair_compound(
            p["valve_cartridges.port_spacing_mm"], p["valve_cartridges.cartridge_dia_mm"],
            mh * 0.75 + ct, p["valve_cartridges.cartridge_dia_mm"] * 1.45,
            p["valve_cartridges.coil_height_mm"], z_shank_start=st + mh * 0.25,
        )
        return {
            "manifold_body": body,
            "cartridge_cap": cap,
            "valve_cartridges": cartridges,
            "mount_subplate": sub,
        }

    formulas = [
        _c_bolt_match("c_manifold_cap_ports", "manifold_body", "port_spacing_mm", "cartridge_cap", "port_spacing_mm"),
        _c_bolt_match("c_manifold_valves_ports", "manifold_body", "port_spacing_mm", "valve_cartridges", "port_spacing_mm"),
        _c_shaft_bore("c_cartridge_bore_clr", "manifold_body", "port_bore_mm", "valve_cartridges", "cartridge_dia_mm", min_clr=0.15, max_clr=1.5),
        _c_wall_margin_span("c_manifold_port_wall", "manifold_body", "length_mm", "port_spacing_mm", "port_bore_mm", min_margin=14.0),
        _c_diff_min("c_subplate_fits_manifold", "envelope_fit", "mount_subplate", "length_mm", "manifold_body", "length_mm", min_clr=10.0),
    ]
    return AssemblyFamilyDef(
        family_id="hydraulic_manifold_block",
        display_name="Dual-Cartridge Hydraulic Manifold Block",
        domain="flanges_manifolds",
        split="dev",
        description="High-pressure 6061 hydraulic manifold block, dual cartridge valve retainer plate, valves, and subplate.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["manifold_body", "cartridge_cap"],
        unowned_components=["valve_cartridges", "mount_subplate"],
        coupled_param_groups=[["manifold_body.length_mm", "cartridge_cap.length_mm"]],
        primary_resize_param="manifold_body.height_mm",
        secondary_resize_param="cartridge_cap.thickness_mm",
        protected_datum_param="manifold_body.port_bore_mm",
        infeasible_param="manifold_body.length_mm",
        infeasible_target=176.0,
    )


def _family_valve_body_cap() -> AssemblyFamilyDef:
    components = [
        _comp(
            "valve_body", "Inline Process Valve Body", "fluid_team", "316L Stainless", 8000.0,
            ["ValveHousing", "ChamberBore", "BonnetFlange"],
            [
                _p("valve_body", "body_width_mm", 112.0, 84.0, 165.0, "Valve body square width"),
                _p("valve_body", "body_height_mm", 72.0, 52.0, 110.0, "Valve body Z height"),
                _p("valve_body", "chamber_dia_mm", 46.0, 34.0, 68.0, "Protected flow chamber bore", protected=True),
                _p("valve_body", "bolt_pitch_mm", 82.0, 62.0, 124.0, "4-bolt square bonnet pattern"),
                _p("valve_body", "hole_dia_mm", 10.0, 8.5, 13.5, "Bonnet bolt hole diameter"),
            ],
        ),
        _comp(
            "bonnet_cap", "Bolted Valve Bonnet Cap", "fluid_team", "316L Stainless", 8000.0,
            ["BonnetFlange", "StemBore"],
            [
                _p("bonnet_cap", "cap_width_mm", 112.0, 84.0, 165.0, "Bonnet cap square width"),
                _p("bonnet_cap", "cap_thickness_mm", 18.0, 12.0, 30.0, "Bonnet cap thickness"),
                _p("bonnet_cap", "bolt_pitch_mm", 82.0, 62.0, 124.0, "Bonnet cap 4-bolt pitch"),
                _p("bonnet_cap", "stem_bore_mm", 16.5, 12.5, 24.5, "Valve stem packing bore"),
            ],
        ),
        _comp(
            "valve_stem", "Rising Actuator Stem & Plug", "actuator", "17-4PH Stainless", 7800.0,
            ["StemRod", "ValvePlug"],
            [
                _p("valve_stem", "stem_dia_mm", 16.0, 12.0, 24.0, "Stem shaft diameter"),
                _p("valve_stem", "plug_dia_mm", 38.0, 26.0, 58.0, "Internal valve plug OD"),
                _p("valve_stem", "stem_length_mm", 96.0, 70.0, 145.0, "Total stem length"),
            ],
        ),
        _comp(
            "bonnet_bolts", "4x Bonnet Studs", "hardware", "B8M Stainless", 7900.0,
            ["BonnetBoltQuad"],
            [
                _p("bonnet_bolts", "bolt_dia_mm", 8.0, 6.5, 10.5, "Bonnet bolt diameter", protected=True),
                _p("bonnet_bolts", "bolt_pitch_mm", 82.0, 62.0, 124.0, "Bonnet bolt quad pitch"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        bh = p["valve_body.body_height_mm"]
        ct = p["bonnet_cap.cap_thickness_mm"]
        hd = p["valve_body.hole_dia_mm"]
        body = _plate_with_4_holes(
            p["valve_body.body_width_mm"], p["valve_body.body_width_mm"], bh,
            p["valve_body.bolt_pitch_mm"], p["valve_body.bolt_pitch_mm"], hd,
            z0=0.0, center_bore=p["valve_body.chamber_dia_mm"],
        )
        cap = _plate_with_4_holes(
            p["bonnet_cap.cap_width_mm"], p["bonnet_cap.cap_width_mm"], ct,
            p["bonnet_cap.bolt_pitch_mm"], p["bonnet_cap.bolt_pitch_mm"], hd,
            z0=bh, center_bore=p["bonnet_cap.stem_bore_mm"],
        )
        plug = Pos(0, 0, bh * 0.35) * Cylinder(p["valve_stem.plug_dia_mm"] / 2.0, 18.0, align=_CTR_MIN)
        rod = Pos(0, 0, bh * 0.35 + 18.0) * Cylinder(p["valve_stem.stem_dia_mm"] / 2.0, p["valve_stem.stem_length_mm"], align=_CTR_MIN)
        stem = plug + rod
        bolts = _bolt_quad_compound(
            p["bonnet_bolts.bolt_pitch_mm"], p["bonnet_bolts.bolt_pitch_mm"],
            p["bonnet_bolts.bolt_dia_mm"], bh + ct + 0.2,
            p["bonnet_bolts.bolt_dia_mm"] * 1.6, 6.0, z_shank_start=0.0,
        )
        return {"valve_body": body, "bonnet_cap": cap, "valve_stem": stem, "bonnet_bolts": bolts}

    formulas = [
        _c_bolt_match("c_bonnet_body_pitch", "bonnet_cap", "bolt_pitch_mm", "valve_body", "bolt_pitch_mm"),
        _c_bolt_match("c_bonnet_bolts_pitch", "bonnet_cap", "bolt_pitch_mm", "bonnet_bolts", "bolt_pitch_mm"),
        _c_shaft_bore("c_stem_bore_clr", "bonnet_cap", "stem_bore_mm", "valve_stem", "stem_dia_mm", min_clr=0.15, max_clr=1.5),
        _c_shaft_bore("c_plug_chamber_clr", "valve_body", "chamber_dia_mm", "valve_stem", "plug_dia_mm", min_clr=2.0, max_clr=16.0),
        _c_wall_margin_span("c_bonnet_edge_margin", "bonnet_cap", "cap_width_mm", "bolt_pitch_mm", "bolt_pitch_mm" if False else "cap_thickness_mm", min_margin=8.0),
    ]
    formulas[4] = ConstraintFormula(
        constraint=MatingConstraint(
            id="c_bonnet_edge_margin",
            kind="wall_margin",
            component_a="bonnet_cap",
            component_b="valve_body",
            params_involved=["bonnet_cap.cap_width_mm", "bonnet_cap.bolt_pitch_mm", "valve_body.hole_dia_mm"],
            min_clearance_mm=8.0,
            description="Bonnet cap bolt edge ligament >= 8 mm",
        ),
        evaluator=lambda p, _b: (
            (p["bonnet_cap.cap_width_mm"] - p["bonnet_cap.bolt_pitch_mm"] - p["valve_body.hole_dia_mm"]) / 2.0,
            f"bonnet edge = {(p['bonnet_cap.cap_width_mm'] - p['bonnet_cap.bolt_pitch_mm'] - p['valve_body.hole_dia_mm']) / 2.0:.3f} mm",
        ),
    )
    return AssemblyFamilyDef(
        family_id="valve_body_cap",
        display_name="Bolted Process Valve Body & Bonnet Cap",
        domain="flanges_manifolds",
        split="held_out",
        description="4-bolt stainless process valve body, bolted bonnet cap, rising actuator stem/plug, and bonnet studs.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["valve_body", "bonnet_cap", "bonnet_bolts"],
        unowned_components=["valve_stem"],
        coupled_param_groups=[
            ["valve_body.body_width_mm", "bonnet_cap.cap_width_mm"],
            ["valve_body.bolt_pitch_mm", "bonnet_cap.bolt_pitch_mm", "bonnet_bolts.bolt_pitch_mm"],
        ],
        primary_resize_param="bonnet_cap.cap_thickness_mm",
        secondary_resize_param="valve_body.body_width_mm",
        protected_datum_param="valve_body.chamber_dia_mm",
        infeasible_param="bonnet_cap.stem_bore_mm",
        infeasible_target=14.0,
    )


def _family_quick_disconnect_flange() -> AssemblyFamilyDef:
    components = [
        _comp(
            "receptacle_flange", "QD Receptacle Bulkhead Flange", "fluid_team", "6061-T6 Aluminum", 2700.0,
            ["ReceptaclePlate", "CouplingBore"],
            [
                _p("receptacle_flange", "outer_dia_mm", 116.0, 88.0, 165.0, "Receptacle flange OD"),
                _p("receptacle_flange", "thickness_mm", 14.0, 10.0, 24.0, "Receptacle plate thickness"),
                _p("receptacle_flange", "bore_dia_mm", 42.5, 30.5, 62.5, "Coupling socket bore"),
                _p("receptacle_flange", "bolt_circle_mm", 90.0, 68.0, 134.0, "4-bolt mounting BCD"),
                _p("receptacle_flange", "hole_dia_mm", 9.0, 7.5, 12.5, "Mounting hole diameter"),
            ],
        ),
        _comp(
            "qd_body", "Quick-Disconnect Coupling Body", "catalog_qd", "316 Stainless Steel", 8000.0,
            ["CouplingBarrel", "CollarFlange"],
            [
                _p("qd_body", "barrel_od_mm", 42.0, 30.0, 62.0, "Protected QD barrel interface OD", protected=True),
                _p("qd_body", "collar_od_mm", 56.0, 42.0, 78.0, "QD locking collar OD"),
                _p("qd_body", "length_mm", 62.0, 44.0, 96.0, "Coupling barrel length"),
            ],
        ),
        _comp(
            "backing_ring", "Split Backing Ring", "fluid_team", "304 Stainless Steel", 8000.0,
            ["BackingPlate"],
            [
                _p("backing_ring", "outer_dia_mm", 116.0, 88.0, 165.0, "Backing ring OD"),
                _p("backing_ring", "thickness_mm", 8.0, 5.0, 14.0, "Backing ring thickness"),
                _p("backing_ring", "bolt_circle_mm", 90.0, 68.0, 134.0, "Backing ring BCD"),
            ],
        ),
        _comp(
            "qd_bolts", "4x Mounting Screws", "hardware", "A4-80 Stainless", 7900.0,
            ["MountingScrews"],
            [
                _p("qd_bolts", "bolt_dia_mm", 7.5, 6.0, 10.0, "Screw shank diameter", protected=True),
                _p("qd_bolts", "bolt_circle_mm", 90.0, 68.0, 134.0, "Screw bolt circle"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rt = p["receptacle_flange.thickness_mm"]
        bt = p["backing_ring.thickness_mm"]
        bore = p["receptacle_flange.bore_dia_mm"]
        hd = p["receptacle_flange.hole_dia_mm"]

        back = _ring_flange(p["backing_ring.outer_dia_mm"], bore, bt, p["backing_ring.bolt_circle_mm"], hd, 4, z0=0.0)
        recep = _ring_flange(p["receptacle_flange.outer_dia_mm"], bore, rt, p["receptacle_flange.bolt_circle_mm"], hd, 4, z0=bt)
        qd = (
            Pos(0, 0, -10.0) * Cylinder(p["qd_body.barrel_od_mm"] / 2.0, p["qd_body.length_mm"], align=_CTR_MIN)
            + Pos(0, 0, bt + rt + 2.0) * Cylinder(p["qd_body.collar_od_mm"] / 2.0, 14.0, align=_CTR_MIN)
        )
        bolts = _bolt_circle_compound(
            p["qd_bolts.bolt_circle_mm"], 4, p["qd_bolts.bolt_dia_mm"],
            bt + rt + 0.2, p["qd_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {"receptacle_flange": recep, "qd_body": qd, "backing_ring": back, "qd_bolts": bolts}

    formulas = [
        _c_bolt_match("c_recep_back_bcd", "receptacle_flange", "bolt_circle_mm", "backing_ring", "bolt_circle_mm"),
        _c_bolt_match("c_recep_bolts_bcd", "receptacle_flange", "bolt_circle_mm", "qd_bolts", "bolt_circle_mm"),
        _c_shaft_bore("c_qd_socket_clr", "receptacle_flange", "bore_dia_mm", "qd_body", "barrel_od_mm", min_clr=0.1, max_clr=1.5),
        _c_radial_wall_margin("c_recep_outer_wall", "receptacle_flange", "outer_dia_mm", "bolt_circle_mm", min_wall=6.0, extra_hole_param="hole_dia_mm"),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_bolts_clear_collar",
                kind="wall_margin",
                component_a="receptacle_flange",
                component_b="qd_body",
                params_involved=["receptacle_flange.bolt_circle_mm", "receptacle_flange.hole_dia_mm", "qd_body.collar_od_mm"],
                min_clearance_mm=5.0,
                description="Mounting bolts clear QD locking collar >= 5 mm radially",
            ),
            evaluator=lambda p, _b: (
                (p["receptacle_flange.bolt_circle_mm"] - p["receptacle_flange.hole_dia_mm"] - p["qd_body.collar_od_mm"]) / 2.0,
                f"bolt-collar clr = {(p['receptacle_flange.bolt_circle_mm'] - p['receptacle_flange.hole_dia_mm'] - p['qd_body.collar_od_mm']) / 2.0:.3f} mm",
            ),
        ),
    ]
    return AssemblyFamilyDef(
        family_id="quick_disconnect_flange",
        display_name="Coolant Quick-Disconnect Bulkhead Flange",
        domain="flanges_manifolds",
        split="held_out",
        description="4-bolt bulkhead receptacle flange, stainless backing ring, blind-mate quick-disconnect body, and fasteners.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["receptacle_flange", "backing_ring", "qd_bolts"],
        unowned_components=["qd_body"],
        coupled_param_groups=[
            ["receptacle_flange.outer_dia_mm", "backing_ring.outer_dia_mm"],
            ["receptacle_flange.bolt_circle_mm", "backing_ring.bolt_circle_mm", "qd_bolts.bolt_circle_mm"],
        ],
        primary_resize_param="receptacle_flange.thickness_mm",
        secondary_resize_param="receptacle_flange.outer_dia_mm",
        protected_datum_param="qd_body.barrel_od_mm",
        infeasible_param="receptacle_flange.bore_dia_mm",
        infeasible_target=38.0,
    )


def _family_dual_port_splitter() -> AssemblyFamilyDef:
    components = [
        _comp(
            "splitter_block", "Dual-Port Flow Splitter Block", "fluid_team", "6061-T6 Aluminum", 2700.0,
            ["SplitterBody", "TwinOutletBores"],
            [
                _p("splitter_block", "length_mm", 140.0, 104.0, 205.0, "Splitter X length"),
                _p("splitter_block", "width_mm", 56.0, 42.0, 86.0, "Splitter Y width"),
                _p("splitter_block", "height_mm", 44.0, 32.0, 72.0, "Splitter Z height"),
                _p("splitter_block", "port_spacing_mm", 76.0, 52.0, 126.0, "Twin outlet port spacing"),
                _p("splitter_block", "port_bore_mm", 16.5, 12.5, 24.5, "Outlet fitting bore"),
            ],
        ),
        _comp(
            "outlet_fittings", "2x Barbed Outlet Fittings", "catalog_fitting", "316 Stainless", 8000.0,
            ["FittingPair"],
            [
                _p("outlet_fittings", "fitting_od_mm", 16.0, 12.0, 24.0, "Protected fitting thread OD", protected=True),
                _p("outlet_fittings", "port_spacing_mm", 76.0, 52.0, 126.0, "Fitting center spacing"),
                _p("outlet_fittings", "fitting_height_mm", 26.0, 18.0, 42.0, "Fitting protrusion height"),
            ],
        ),
        _comp(
            "mount_bracket", "Splitter Mounting Bracket", "fluid_team", "6061-T6 Aluminum", 2700.0,
            ["MountPlate", "BracketWings"],
            [
                _p("mount_bracket", "length_mm", 174.0, 130.0, 245.0, "Bracket total X span"),
                _p("mount_bracket", "width_mm", 56.0, 42.0, 86.0, "Bracket Y width"),
                _p("mount_bracket", "thickness_mm", 8.0, 5.0, 14.0, "Bracket plate thickness"),
                _p("mount_bracket", "mount_spacing_mm", 150.0, 110.0, 215.0, "Outer chassis bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        bt = p["mount_bracket.thickness_mm"]
        sh = p["splitter_block.height_mm"]
        bracket = _plate_with_2_holes(
            p["mount_bracket.length_mm"], p["mount_bracket.width_mm"], bt,
            p["mount_bracket.mount_spacing_mm"], 8.5, z0=0.0,
        )
        block = _plate_with_2_holes(
            p["splitter_block.length_mm"], p["splitter_block.width_mm"], sh,
            p["splitter_block.port_spacing_mm"], p["splitter_block.port_bore_mm"], z0=bt,
        )
        fittings = _bolt_pair_compound(
            p["outlet_fittings.port_spacing_mm"], p["outlet_fittings.fitting_od_mm"],
            sh * 0.65, p["outlet_fittings.fitting_od_mm"] * 1.35,
            p["outlet_fittings.fitting_height_mm"], z_shank_start=bt + sh * 0.35,
        )
        return {"splitter_block": block, "outlet_fittings": fittings, "mount_bracket": bracket}

    formulas = [
        _c_bolt_match("c_splitter_fittings_pitch", "splitter_block", "port_spacing_mm", "outlet_fittings", "port_spacing_mm"),
        _c_shaft_bore("c_fitting_bore_clr", "splitter_block", "port_bore_mm", "outlet_fittings", "fitting_od_mm", min_clr=0.1, max_clr=1.5),
        _c_wall_margin_span("c_splitter_end_wall", "splitter_block", "length_mm", "port_spacing_mm", "port_bore_mm", min_margin=10.0),
        _c_diff_min("c_bracket_exceeds_block", "envelope_fit", "mount_bracket", "length_mm", "splitter_block", "length_mm", min_clr=22.0),
        _c_bolt_match("c_bracket_width_flush", "mount_bracket", "width_mm", "splitter_block", "width_mm", tol=0.2),
    ]
    return AssemblyFamilyDef(
        family_id="dual_port_splitter",
        display_name="Dual-Port Coolant Flow Splitter",
        domain="flanges_manifolds",
        split="held_out",
        description="Machined dual-port fluid flow splitter, twin stainless outlet fittings, and flanged chassis mounting bracket.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["splitter_block", "mount_bracket"],
        unowned_components=["outlet_fittings"],
        coupled_param_groups=[["splitter_block.width_mm", "mount_bracket.width_mm"]],
        primary_resize_param="splitter_block.height_mm",
        secondary_resize_param="mount_bracket.length_mm",
        protected_datum_param="outlet_fittings.fitting_od_mm",
        infeasible_param="splitter_block.port_bore_mm",
        infeasible_target=14.0,
    )


def _family_pressurized_cover() -> AssemblyFamilyDef:
    components = [
        _comp(
            "vessel_neck", "Pressure Vessel Neck Flange", "pressure_vessel", "316L Stainless", 8000.0,
            ["VesselNeck", "FlangeFace"],
            [
                _p("vessel_neck", "flange_od_mm", 180.0, 140.0, 250.0, "Vessel neck flange OD"),
                _p("vessel_neck", "chamber_id_mm", 104.0, 76.0, 148.0, "Protected vessel pressure bore", protected=True),
                _p("vessel_neck", "neck_height_mm", 34.0, 24.0, 56.0, "Vessel flange height"),
                _p("vessel_neck", "bolt_circle_mm", 148.0, 114.0, 206.0, "8-bolt vessel flange BCD"),
            ],
        ),
        _comp(
            "blind_cover", "Pressurized Blind Cover Plate", "fluid_team", "316L Stainless", 8000.0,
            ["BlindCoverDisc", "CenterBoss"],
            [
                _p("blind_cover", "cover_od_mm", 180.0, 140.0, 250.0, "Blind cover outer diameter"),
                _p("blind_cover", "cover_thickness_mm", 22.0, 14.0, 38.0, "Pressure cover plate thickness"),
                _p("blind_cover", "bolt_circle_mm", 148.0, 114.0, 206.0, "Blind cover 8-bolt BCD"),
                _p("blind_cover", "hole_dia_mm", 13.0, 10.5, 17.0, "Cover bolt clearance hole"),
            ],
        ),
        _comp(
            "oring_carrier", "O-Ring Retainer Ring", "fluid_team", "PTFE", 2200.0,
            ["ORingCarrier"],
            [
                _p("oring_carrier", "carrier_od_mm", 126.0, 94.0, 176.0, "Seal carrier outer diameter"),
                _p("oring_carrier", "carrier_id_mm", 106.0, 78.0, 150.0, "Seal carrier inner diameter"),
                _p("oring_carrier", "thickness_mm", 4.0, 2.5, 7.0, "Seal carrier thickness"),
            ],
        ),
        _comp(
            "vessel_bolts", "8x M12 Pressure Studs", "hardware", "B7 Alloy Steel", 7850.0,
            ["EightBoltCircle"],
            [
                _p("vessel_bolts", "bolt_dia_mm", 11.0, 9.0, 14.0, "Pressure stud diameter", protected=True),
                _p("vessel_bolts", "bolt_circle_mm", 148.0, 114.0, 206.0, "8-bolt circle diameter"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        nh = p["vessel_neck.neck_height_mm"]
        ot = p["oring_carrier.thickness_mm"]
        ct = p["blind_cover.cover_thickness_mm"]
        hd = p["blind_cover.hole_dia_mm"]

        neck = _ring_flange(
            p["vessel_neck.flange_od_mm"], p["vessel_neck.chamber_id_mm"], nh,
            p["vessel_neck.bolt_circle_mm"], hd, 8, z0=0.0,
        )
        carrier = (
            Pos(0, 0, nh + 0.05) * Cylinder(p["oring_carrier.carrier_od_mm"] / 2.0, ot, align=_CTR_MIN)
            - Pos(0, 0, nh - 1.0) * Cylinder(p["oring_carrier.carrier_id_mm"] / 2.0, ot + 2.0, align=_CTR_MIN)
        )
        zc = nh + ot + 0.1
        cover = _ring_flange(
            p["blind_cover.cover_od_mm"], 0.0, ct,
            p["blind_cover.bolt_circle_mm"], hd, 8, z0=zc,
        )
        bolts = _bolt_circle_compound(
            p["vessel_bolts.bolt_circle_mm"], 8, p["vessel_bolts.bolt_dia_mm"],
            zc + ct + 0.2, p["vessel_bolts.bolt_dia_mm"] * 1.55, 8.0, z_shank_start=0.0,
        )
        return {"vessel_neck": neck, "blind_cover": cover, "oring_carrier": carrier, "vessel_bolts": bolts}

    formulas = [
        _c_bolt_match("c_cover_neck_bcd", "blind_cover", "bolt_circle_mm", "vessel_neck", "bolt_circle_mm"),
        _c_bolt_match("c_cover_bolts_bcd", "blind_cover", "bolt_circle_mm", "vessel_bolts", "bolt_circle_mm"),
        _c_radial_wall_margin("c_cover_outer_lig", "blind_cover", "cover_od_mm", "bolt_circle_mm", min_wall=8.0, extra_hole_param="hole_dia_mm"),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_seal_inside_bolts",
                kind="wall_margin",
                component_a="blind_cover",
                component_b="oring_carrier",
                params_involved=["blind_cover.bolt_circle_mm", "blind_cover.hole_dia_mm", "oring_carrier.carrier_od_mm"],
                min_clearance_mm=3.0,
                description="Seal carrier clears 8-bolt circle >= 3 mm radially",
            ),
            evaluator=lambda p, _b: (
                (p["blind_cover.bolt_circle_mm"] - p["blind_cover.hole_dia_mm"] - p["oring_carrier.carrier_od_mm"]) / 2.0,
                f"seal-bolt clr = {(p['blind_cover.bolt_circle_mm'] - p['blind_cover.hole_dia_mm'] - p['oring_carrier.carrier_od_mm']) / 2.0:.3f} mm",
            ),
        ),
        _c_diff_min("c_seal_clears_chamber", "wall_margin", "oring_carrier", "carrier_id_mm", "vessel_neck", "chamber_id_mm", min_clr=0.5, scale=0.5),
    ]
    return AssemblyFamilyDef(
        family_id="pressurized_cover",
        display_name="8-Bolt Pressurized Vessel Blind Cover",
        domain="flanges_manifolds",
        split="held_out",
        description="8-bolt pressure vessel neck flange, thick stainless blind cover, PTFE O-ring carrier, and B7 studs.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["blind_cover", "oring_carrier", "vessel_bolts"],
        unowned_components=["vessel_neck"],
        coupled_param_groups=[["blind_cover.cover_od_mm", "blind_cover.cover_thickness_mm"]],
        primary_resize_param="blind_cover.cover_thickness_mm",
        secondary_resize_param="oring_carrier.carrier_od_mm",
        protected_datum_param="vessel_neck.chamber_id_mm",
        infeasible_param="oring_carrier.carrier_od_mm",
        infeasible_target=144.0,
    )


# ---------------------------------------------------------------------------
# Domain 5: Robotic Actuator & Sensor Mounts (6 families: 2 dev, 4 held_out)
# ---------------------------------------------------------------------------

def _family_harmonic_drive_mount() -> AssemblyFamilyDef:
    components = [
        _comp(
            "actuator_housing", "Harmonic Drive Actuator Housing", "robotics_team", "7075-T6 Aluminum", 2810.0,
            ["StatorRing", "OutputFlange", "BoltCircle"],
            [
                _p("actuator_housing", "outer_dia_mm", 118.0, 92.0, 168.0, "Actuator housing OD"),
                _p("actuator_housing", "bore_dia_mm", 74.5, 56.5, 108.5, "Harmonic drive circular spline bore"),
                _p("actuator_housing", "length_mm", 44.0, 30.0, 72.0, "Actuator housing axial length"),
                _p("actuator_housing", "bolt_circle_mm", 98.0, 76.0, 142.0, "6-bolt mounting BCD"),
                _p("actuator_housing", "hole_dia_mm", 7.0, 5.5, 10.0, "M6 mounting hole diameter"),
            ],
        ),
        _comp(
            "harmonic_unit", "Harmonic Drive Gearhead", "catalog_drive", "4340 Alloy Steel", 7850.0,
            ["GearheadCylinder"],
            [
                _p("harmonic_unit", "unit_od_mm", 74.0, 56.0, 108.0, "Protected harmonic drive OD", protected=True),
                _p("harmonic_unit", "unit_length_mm", 30.0, 20.0, 50.0, "Harmonic drive axial length"),
            ],
        ),
        _comp(
            "arm_link_flange", "Robot Link Interface Flange", "robotics_team", "7075-T6 Aluminum", 2810.0,
            ["LinkFlange", "CenterCableBore"],
            [
                _p("arm_link_flange", "outer_dia_mm", 118.0, 92.0, 168.0, "Link flange OD"),
                _p("arm_link_flange", "thickness_mm", 12.0, 8.0, 20.0, "Link flange thickness"),
                _p("arm_link_flange", "bolt_circle_mm", 98.0, 76.0, 142.0, "Link flange 6-bolt BCD"),
            ],
        ),
        _comp(
            "mount_screws", "6x M6 Socket Cap Screws", "hardware", "12.9 Alloy Steel", 7850.0,
            ["CapScrewCircle"],
            [
                _p("mount_screws", "screw_dia_mm", 6.0, 4.5, 8.0, "M6 screw diameter", protected=True),
                _p("mount_screws", "bolt_circle_mm", 98.0, 76.0, 142.0, "Screw bolt circle"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        hl = p["actuator_housing.length_mm"]
        lt = p["arm_link_flange.thickness_mm"]
        hd = p["actuator_housing.hole_dia_mm"]
        housing = _ring_flange(
            p["actuator_housing.outer_dia_mm"], p["actuator_housing.bore_dia_mm"], hl,
            p["actuator_housing.bolt_circle_mm"], hd, 6, z0=0.0,
        )
        gear = (
            Pos(0, 0, 4.0) * Cylinder(p["harmonic_unit.unit_od_mm"] / 2.0, p["harmonic_unit.unit_length_mm"], align=_CTR_MIN)
            - Pos(0, 0, 3.0) * Cylinder(14.0, p["harmonic_unit.unit_length_mm"] + 2.0, align=_CTR_MIN)
        )
        flange = _ring_flange(
            p["arm_link_flange.outer_dia_mm"], 26.0, lt,
            p["arm_link_flange.bolt_circle_mm"], hd, 6, z0=hl,
        )
        screws = _bolt_circle_compound(
            p["mount_screws.bolt_circle_mm"], 6, p["mount_screws.screw_dia_mm"],
            hl + lt + 0.2, p["mount_screws.screw_dia_mm"] * 1.55, 5.5, z_shank_start=0.0,
        )
        return {
            "actuator_housing": housing,
            "harmonic_unit": gear,
            "arm_link_flange": flange,
            "mount_screws": screws,
        }

    formulas = [
        _c_bolt_match("c_housing_link_bcd", "actuator_housing", "bolt_circle_mm", "arm_link_flange", "bolt_circle_mm"),
        _c_bolt_match("c_housing_screws_bcd", "actuator_housing", "bolt_circle_mm", "mount_screws", "bolt_circle_mm"),
        _c_shaft_bore("c_harmonic_bore_clr", "actuator_housing", "bore_dia_mm", "harmonic_unit", "unit_od_mm", min_clr=0.1, max_clr=1.5),
        _c_radial_wall_margin("c_housing_outer_wall", "actuator_housing", "outer_dia_mm", "bolt_circle_mm", min_wall=5.0, extra_hole_param="hole_dia_mm"),
        _c_diff_min("c_housing_covers_gear", "envelope_fit", "actuator_housing", "length_mm", "harmonic_unit", "unit_length_mm", min_clr=6.0),
    ]
    return AssemblyFamilyDef(
        family_id="harmonic_drive_mount",
        display_name="Robotic Harmonic Drive Joint Mount",
        domain="robotics_sensors",
        split="dev",
        description="Precision 7075 harmonic drive joint housing, gearhead cartridge, robot link flange, and 6-bolt circle.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["actuator_housing", "arm_link_flange", "mount_screws"],
        unowned_components=["harmonic_unit"],
        coupled_param_groups=[
            ["actuator_housing.outer_dia_mm", "arm_link_flange.outer_dia_mm"],
            ["actuator_housing.bolt_circle_mm", "arm_link_flange.bolt_circle_mm", "mount_screws.bolt_circle_mm"],
        ],
        primary_resize_param="actuator_housing.length_mm",
        secondary_resize_param="arm_link_flange.thickness_mm",
        protected_datum_param="harmonic_unit.unit_od_mm",
        infeasible_param="actuator_housing.bore_dia_mm",
        infeasible_target=70.0,
    )


def _family_lidar_turret_base() -> AssemblyFamilyDef:
    components = [
        _comp(
            "roof_adapter", "Vehicle Roof Adapter Plate", "vehicle_roof", "6061-T6 Aluminum", 2700.0,
            ["RoofPlate", "MountHoles"],
            [
                _p("roof_adapter", "outer_dia_mm", 160.0, 125.0, 220.0, "Roof adapter OD"),
                _p("roof_adapter", "thickness_mm", 10.0, 7.0, 16.0, "Protected roof datum height", protected=True),
                _p("roof_adapter", "bolt_circle_mm", 128.0, 98.0, 180.0, "Roof interface 4-bolt BCD"),
            ],
        ),
        _comp(
            "turret_riser", "LiDAR Turret Riser Pedestal", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["RiserBase", "RiserCollar", "CableConduit"],
            [
                _p("turret_riser", "base_od_mm", 156.0, 122.0, 215.0, "Riser bottom flange OD"),
                _p("turret_riser", "riser_od_mm", 108.0, 82.0, 150.0, "Riser turret neck OD"),
                _p("turret_riser", "riser_height_mm", 54.0, 32.0, 110.0, "Optical axis elevation riser height"),
                _p("turret_riser", "bolt_circle_mm", 128.0, 98.0, 180.0, "Riser bottom 4-bolt BCD"),
                _p("turret_riser", "hole_dia_mm", 9.0, 7.5, 12.0, "Mounting hole diameter"),
            ],
        ),
        _comp(
            "lidar_puck", "3D Spinning LiDAR Sensor", "sensor_oem", "Anodized Aluminum", 2700.0,
            ["SensorPuck"],
            [
                _p("lidar_puck", "sensor_od_mm", 102.0, 76.0, 138.0, "LiDAR cylindrical OD"),
                _p("lidar_puck", "sensor_height_mm", 72.0, 50.0, 105.0, "LiDAR sensor height"),
            ],
        ),
        _comp(
            "turret_bolts", "4x M8 Base Bolts", "hardware", "A4 Stainless", 7900.0,
            ["TurretBolts"],
            [
                _p("turret_bolts", "bolt_dia_mm", 7.5, 6.0, 10.0, "Bolt shank diameter", protected=True),
                _p("turret_bolts", "bolt_circle_mm", 128.0, 98.0, 180.0, "Turret bolt circle"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rt = p["roof_adapter.thickness_mm"]
        rh = p["turret_riser.riser_height_mm"]
        hd = p["turret_riser.hole_dia_mm"]
        roof = _ring_flange(p["roof_adapter.outer_dia_mm"], 34.0, rt, p["roof_adapter.bolt_circle_mm"], hd, 4, z0=0.0)
        riser_base = _ring_flange(p["turret_riser.base_od_mm"], 34.0, 12.0, p["turret_riser.bolt_circle_mm"], hd, 4, z0=rt)
        riser_neck = (
            Pos(0, 0, rt + 12.0) * Cylinder(p["turret_riser.riser_od_mm"] / 2.0, rh - 12.0, align=_CTR_MIN)
            - Pos(0, 0, rt + 11.0) * Cylinder(17.0, rh - 10.0, align=_CTR_MIN)
        )
        riser = riser_base + riser_neck
        lidar = Pos(0, 0, rt + rh + 0.1) * Cylinder(p["lidar_puck.sensor_od_mm"] / 2.0, p["lidar_puck.sensor_height_mm"], align=_CTR_MIN)
        bolts = _bolt_circle_compound(
            p["turret_bolts.bolt_circle_mm"], 4, p["turret_bolts.bolt_dia_mm"],
            rt + 12.2, p["turret_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {"roof_adapter": roof, "turret_riser": riser, "lidar_puck": lidar, "turret_bolts": bolts}

    formulas = [
        _c_bolt_match("c_riser_roof_bcd", "turret_riser", "bolt_circle_mm", "roof_adapter", "bolt_circle_mm"),
        _c_bolt_match("c_riser_bolts_bcd", "turret_riser", "bolt_circle_mm", "turret_bolts", "bolt_circle_mm"),
        _c_radial_wall_margin("c_riser_flange_lig", "turret_riser", "base_od_mm", "bolt_circle_mm", min_wall=6.0, extra_hole_param="hole_dia_mm"),
        _c_radial_wall_margin("c_riser_neck_clears_bolts", "turret_riser", "bolt_circle_mm", "riser_od_mm", min_wall=4.0, extra_hole_param="hole_dia_mm"),
        _c_diff_min("c_riser_supports_lidar", "envelope_fit", "turret_riser", "riser_od_mm", "lidar_puck", "sensor_od_mm", min_clr=2.0),
    ]
    return AssemblyFamilyDef(
        family_id="lidar_turret_base",
        display_name="Autonomous Vehicle LiDAR Turret Base",
        domain="robotics_sensors",
        split="dev",
        description="Roof adapter plate, optical-axis riser turret, 3D spinning LiDAR puck, and 4-bolt circle.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["turret_riser", "turret_bolts"],
        unowned_components=["roof_adapter", "lidar_puck"],
        coupled_param_groups=[["turret_riser.base_od_mm", "turret_riser.riser_od_mm"]],
        primary_resize_param="turret_riser.riser_height_mm",
        secondary_resize_param="turret_riser.base_od_mm",
        protected_datum_param="roof_adapter.thickness_mm",
        infeasible_param="turret_riser.riser_od_mm",
        infeasible_target=96.0,
    )


def _family_stereo_camera_gimbal() -> AssemblyFamilyDef:
    components = [
        _comp(
            "gimbal_yoke", "Stereo Camera U-Yoke", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["YokeBase", "LeftArm", "RightArm"],
            [
                _p("gimbal_yoke", "inner_span_mm", 142.0, 110.0, 210.0, "Inner spacing between gimbal yoke arms"),
                _p("gimbal_yoke", "arm_thickness_mm", 10.0, 6.0, 16.0, "Gimbal arm wall thickness"),
                _p("gimbal_yoke", "arm_height_mm", 62.0, 44.0, 96.0, "Gimbal arm height above base"),
                _p("gimbal_yoke", "depth_mm", 44.0, 32.0, 68.0, "Gimbal yoke Y depth"),
                _p("gimbal_yoke", "pivot_bore_mm", 10.4, 8.4, 16.4, "Gimbal tilt pivot bore"),
            ],
        ),
        _comp(
            "camera_bar", "Calibrated Stereo Camera Bar", "sensor_oem", "6061-T6 Aluminum", 2700.0,
            ["StereoHousing", "DualLenses"],
            [
                _p("camera_bar", "bar_length_mm", 130.0, 100.0, 180.0, "Protected stereo baseline housing length", protected=True),
                _p("camera_bar", "bar_height_mm", 34.0, 24.0, 52.0, "Camera housing height"),
                _p("camera_bar", "bar_depth_mm", 32.0, 22.0, 48.0, "Camera housing depth"),
            ],
        ),
        _comp(
            "pivot_pins", "2x Tilt Axis Pivot Pins", "robotics_team", "304 Stainless Steel", 8000.0,
            ["LeftRightPins"],
            [
                _p("pivot_pins", "pin_dia_mm", 10.0, 8.0, 16.0, "Tilt pivot shaft diameter"),
                _p("pivot_pins", "pin_length_mm", 18.0, 12.0, 28.0, "Single pivot pin length"),
            ],
        ),
        _comp(
            "base_plate", "Gimbal Pan Mount Plate", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["PanPlate"],
            [
                _p("base_plate", "width_mm", 166.0, 130.0, 235.0, "Pan mount plate X width"),
                _p("base_plate", "depth_mm", 56.0, 40.0, 84.0, "Pan mount plate Y depth"),
                _p("base_plate", "thickness_mm", 8.0, 5.0, 14.0, "Pan mount plate thickness"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        pt = p["base_plate.thickness_mm"]
        span = p["gimbal_yoke.inner_span_mm"]
        at = p["gimbal_yoke.arm_thickness_mm"]
        ah = p["gimbal_yoke.arm_height_mm"]
        yd = p["gimbal_yoke.depth_mm"]
        pbore = p["gimbal_yoke.pivot_bore_mm"]
        total_w = span + 2.0 * at
        pivot_z = pt + 10.0 + ah * 0.58

        base = Box(p["base_plate.width_mm"], p["base_plate.depth_mm"], pt, align=_CTR_MIN)
        ybase = Pos(0, 0, pt) * Box(total_w, yd, 10.0, align=_CTR_MIN)
        larm = Pos(-(span / 2.0 + at / 2.0), 0, pt + 10.0) * Box(at, yd, ah, align=_CTR_MIN)
        rarm = Pos(span / 2.0 + at / 2.0, 0, pt + 10.0) * Box(at, yd, ah, align=_CTR_MIN)
        pcut = Pos(-total_w / 2.0 - 2.0, 0, pivot_z) * Rot(0, 90, 0) * Cylinder(pbore / 2.0, total_w + 4.0, align=_CTR_MIN)
        yoke = (ybase + larm + rarm) - pcut

        bl = p["camera_bar.bar_length_mm"]
        bh = p["camera_bar.bar_height_mm"]
        bd = p["camera_bar.bar_depth_mm"]
        cam = Pos(0, 0, pivot_z) * Box(bl, bd, bh, align=_CTR_CTR)

        pd = p["pivot_pins.pin_dia_mm"]
        pl = p["pivot_pins.pin_length_mm"]
        lpin = Pos(-total_w / 2.0 - 1.0, 0, pivot_z) * Rot(0, 90, 0) * Cylinder(pd / 2.0, min(pl, at + (span - bl) / 2.0 - 0.5), align=_CTR_MIN)
        rlen = min(pl, at + (span - bl) / 2.0 - 0.5)
        rpin = Pos(total_w / 2.0 + 1.0 - rlen, 0, pivot_z) * Rot(0, 90, 0) * Cylinder(pd / 2.0, rlen, align=_CTR_MIN)
        return {"gimbal_yoke": yoke, "camera_bar": cam, "pivot_pins": Compound([lpin, rpin]), "base_plate": base}

    formulas = [
        _c_diff_min("c_yoke_cam_gap", "wall_margin", "gimbal_yoke", "inner_span_mm", "camera_bar", "bar_length_mm", min_clr=3.0, scale=0.5),
        _c_shaft_bore("c_pivot_bore_clr", "gimbal_yoke", "pivot_bore_mm", "pivot_pins", "pin_dia_mm", min_clr=0.1, max_clr=1.5),
        _c_diff_min("c_cam_bottom_swing", "thermal_clearance", "gimbal_yoke", "arm_height_mm", "camera_bar", "bar_height_mm", min_clr=14.0),
        ConstraintFormula(
            constraint=MatingConstraint(
                id="c_base_supports_yoke",
                kind="envelope_fit",
                component_a="base_plate",
                component_b="gimbal_yoke",
                params_involved=["base_plate.width_mm", "gimbal_yoke.inner_span_mm", "gimbal_yoke.arm_thickness_mm"],
                min_clearance_mm=2.0,
                description="Pan base plate supports full outer width of yoke",
            ),
            evaluator=lambda p, _b: (
                p["base_plate.width_mm"] - (p["gimbal_yoke.inner_span_mm"] + 2.0 * p["gimbal_yoke.arm_thickness_mm"]),
                f"base-yoke margin = {p['base_plate.width_mm'] - (p['gimbal_yoke.inner_span_mm'] + 2.0 * p['gimbal_yoke.arm_thickness_mm']):.3f} mm",
            ),
        ),
    ]
    return AssemblyFamilyDef(
        family_id="stereo_camera_gimbal",
        display_name="Stereo Vision Camera Tilt Gimbal",
        domain="robotics_sensors",
        split="held_out",
        description="U-yoke tilt gimbal, calibrated stereo camera bar, dual stainless pivot pins, and pan mount plate.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["gimbal_yoke", "pivot_pins", "base_plate"],
        unowned_components=["camera_bar"],
        coupled_param_groups=[["gimbal_yoke.inner_span_mm", "base_plate.width_mm"]],
        primary_resize_param="gimbal_yoke.arm_height_mm",
        secondary_resize_param="gimbal_yoke.inner_span_mm",
        protected_datum_param="camera_bar.bar_length_mm",
        infeasible_param="gimbal_yoke.inner_span_mm",
        infeasible_target=124.0,
    )


def _family_wrist_flange_adapter() -> AssemblyFamilyDef:
    components = [
        _comp(
            "iso_wrist", "ISO 9409-1-50-4-M6 Robot Wrist", "robot_oem", "304 Stainless Steel", 8000.0,
            ["ISOWristFlange"],
            [
                _p("iso_wrist", "flange_od_mm", 66.0, 56.0, 96.0, "Robot wrist OD"),
                _p("iso_wrist", "thickness_mm", 12.0, 8.0, 18.0, "Robot wrist thickness"),
                _p("iso_wrist", "bolt_circle_mm", 50.0, 40.0, 80.0, "Protected ISO 9409-1 BCD", protected=True),
            ],
        ),
        _comp(
            "adapter_plate", "Tool-Changer Adapter Plate", "robotics_team", "7075-T6 Aluminum", 2810.0,
            ["AdapterDisc", "ISOBoltPattern", "ToolBoltPattern"],
            [
                _p("adapter_plate", "outer_dia_mm", 98.0, 78.0, 145.0, "Adapter outer diameter"),
                _p("adapter_plate", "thickness_mm", 16.0, 10.0, 28.0, "Adapter plate thickness"),
                _p("adapter_plate", "iso_bcd_mm", 50.0, 40.0, 80.0, "Robot-side ISO BCD"),
                _p("adapter_plate", "tool_bcd_mm", 76.0, 62.0, 118.0, "End-effector 4-bolt BCD"),
                _p("adapter_plate", "hole_dia_mm", 7.0, 5.5, 9.5, "Mounting hole diameter"),
            ],
        ),
        _comp(
            "gripper_base", "Parallel Gripper Base Flange", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["GripperBody"],
            [
                _p("gripper_base", "outer_dia_mm", 96.0, 76.0, 142.0, "Gripper base OD"),
                _p("gripper_base", "height_mm", 28.0, 18.0, 48.0, "Gripper body height"),
                _p("gripper_base", "tool_bcd_mm", 76.0, 62.0, 118.0, "Gripper 4-bolt BCD"),
            ],
        ),
        _comp(
            "adapter_bolts", "4x Tool-Side Fasteners", "hardware", "12.9 Alloy Steel", 7850.0,
            ["ToolBolts"],
            [
                _p("adapter_bolts", "bolt_dia_mm", 6.0, 4.5, 8.0, "M6 fastener diameter", protected=True),
                _p("adapter_bolts", "tool_bcd_mm", 76.0, 62.0, 118.0, "Tool-side fastener BCD"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        wt = p["iso_wrist.thickness_mm"]
        at = p["adapter_plate.thickness_mm"]
        gh = p["gripper_base.height_mm"]
        hd = p["adapter_plate.hole_dia_mm"]
        wrist = _ring_flange(p["iso_wrist.flange_od_mm"], 20.0, wt, p["iso_wrist.bolt_circle_mm"], hd, 4, z0=0.0)
        adapter_base = _ring_flange(p["adapter_plate.outer_dia_mm"], 20.0, at, p["adapter_plate.iso_bcd_mm"], hd, 4, z0=wt)
        # Cut tool-side bolt circle rotated 45 deg
        r_t = p["adapter_plate.tool_bcd_mm"] / 2.0
        tool_cuts = [
            Pos(r_t * math.cos(math.radians(45 + 90 * i)), r_t * math.sin(math.radians(45 + 90 * i)), wt - 1.0)
            * Cylinder(hd / 2.0, at + 2.0, align=_CTR_MIN)
            for i in range(4)
        ]
        adapter = _subtract_all(adapter_base, tool_cuts)
        gripper = _ring_flange(
            p["gripper_base.outer_dia_mm"], 16.0, gh, p["gripper_base.tool_bcd_mm"], hd, 4,
            z0=wt + at, angle_offset_deg=45.0,
        )
        bolts = _bolt_circle_compound(
            p["adapter_bolts.tool_bcd_mm"], 4, p["adapter_bolts.bolt_dia_mm"],
            at + gh + 0.2, p["adapter_bolts.bolt_dia_mm"] * 1.55, 5.0,
            z_shank_start=wt, angle_offset_deg=45.0,
        )
        return {
            "iso_wrist": wrist,
            "adapter_plate": adapter,
            "gripper_base": gripper,
            "adapter_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_iso_bcd_match", "adapter_plate", "iso_bcd_mm", "iso_wrist", "bolt_circle_mm"),
        _c_bolt_match("c_tool_bcd_match", "adapter_plate", "tool_bcd_mm", "gripper_base", "tool_bcd_mm"),
        _c_bolt_match("c_bolts_bcd_match", "adapter_plate", "tool_bcd_mm", "adapter_bolts", "tool_bcd_mm"),
        _c_radial_wall_margin("c_adapter_outer_lig", "adapter_plate", "outer_dia_mm", "tool_bcd_mm", min_wall=5.0, extra_hole_param="hole_dia_mm"),
        _c_radial_wall_margin("c_bcd_separation", "adapter_plate", "tool_bcd_mm", "iso_bcd_mm", min_wall=5.0, extra_hole_param="hole_dia_mm"),
    ]
    return AssemblyFamilyDef(
        family_id="wrist_flange_adapter",
        display_name="ISO 9409 Robot Wrist Flange Adapter",
        domain="robotics_sensors",
        split="held_out",
        description="ISO 9409-1 robot wrist interface, dual-pattern 7075 adapter plate, gripper base, and M6 hardware.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["adapter_plate", "gripper_base", "adapter_bolts"],
        unowned_components=["iso_wrist"],
        coupled_param_groups=[
            ["adapter_plate.tool_bcd_mm", "gripper_base.tool_bcd_mm", "adapter_bolts.tool_bcd_mm"],
            ["adapter_plate.outer_dia_mm", "gripper_base.outer_dia_mm"],
        ],
        primary_resize_param="adapter_plate.thickness_mm",
        secondary_resize_param="adapter_plate.outer_dia_mm",
        protected_datum_param="iso_wrist.bolt_circle_mm",
        infeasible_param="adapter_plate.tool_bcd_mm",
        infeasible_target=58.0,
    )


def _family_linear_rail_carriage() -> AssemblyFamilyDef:
    components = [
        _comp(
            "linear_rail", "Profiled Linear Guide Rail", "motion_oem", "52100 Hardened Steel", 7810.0,
            ["RailBeam"],
            [
                _p("linear_rail", "rail_length_mm", 220.0, 160.0, 340.0, "Linear rail X length"),
                _p("linear_rail", "rail_width_mm", 20.0, 15.0, 30.0, "Protected HGR20 rail width", protected=True),
                _p("linear_rail", "rail_height_mm", 18.0, 14.0, 26.0, "Linear rail height"),
            ],
        ),
        _comp(
            "carriage_block", "Recirculating Ball Carriage", "robotics_team", "4140 Steel", 7850.0,
            ["CarriageBody", "RailChannel", "TopMountPattern"],
            [
                _p("carriage_block", "length_mm", 78.0, 56.0, 120.0, "Carriage X length"),
                _p("carriage_block", "width_mm", 62.0, 46.0, 96.0, "Carriage Y width"),
                _p("carriage_block", "height_mm", 30.0, 22.0, 46.0, "Carriage total Z height"),
                _p("carriage_block", "channel_width_mm", 21.0, 16.0, 32.0, "Rail channel clearance width"),
                _p("carriage_block", "pitch_x_mm", 50.0, 36.0, 82.0, "Top mounting quad pitch X"),
                _p("carriage_block", "pitch_y_mm", 44.0, 32.0, 72.0, "Top mounting quad pitch Y"),
                _p("carriage_block", "hole_dia_mm", 6.5, 5.0, 9.0, "Top mounting hole diameter"),
            ],
        ),
        _comp(
            "payload_saddle", "Machined Payload Saddle Plate", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["SaddlePlate", "QuadHoles"],
            [
                _p("payload_saddle", "length_mm", 96.0, 68.0, 145.0, "Payload saddle X length"),
                _p("payload_saddle", "width_mm", 80.0, 56.0, 120.0, "Payload saddle Y width"),
                _p("payload_saddle", "thickness_mm", 12.0, 8.0, 22.0, "Payload saddle thickness"),
                _p("payload_saddle", "pitch_x_mm", 50.0, 36.0, 82.0, "Saddle quad pitch X"),
                _p("payload_saddle", "pitch_y_mm", 44.0, 32.0, 72.0, "Saddle quad pitch Y"),
            ],
        ),
        _comp(
            "saddle_bolts", "4x M5 Saddle Bolts", "hardware", "12.9 Alloy Steel", 7850.0,
            ["SaddleQuadBolts"],
            [
                _p("saddle_bolts", "bolt_dia_mm", 5.5, 4.0, 7.5, "Saddle bolt diameter", protected=True),
                _p("saddle_bolts", "pitch_x_mm", 50.0, 36.0, 82.0, "Saddle bolt pitch X"),
                _p("saddle_bolts", "pitch_y_mm", 44.0, 32.0, 72.0, "Saddle bolt pitch Y"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        rh = p["linear_rail.rail_height_mm"]
        ch = p["carriage_block.height_mm"]
        hd = p["carriage_block.hole_dia_mm"]
        rail = Box(p["linear_rail.rail_length_mm"], p["linear_rail.rail_width_mm"], rh, align=_CTR_MIN)

        # Carriage straddles rail from z=3.0 up to z=3.0+ch with bottom channel clearing rail
        z_car = 3.0
        car_box = _plate_with_4_holes(
            p["carriage_block.length_mm"], p["carriage_block.width_mm"], ch,
            p["carriage_block.pitch_x_mm"], p["carriage_block.pitch_y_mm"], hd, z0=z_car,
        )
        channel = Pos(0, 0, z_car - 1.0) * Box(
            p["carriage_block.length_mm"] + 4.0, p["carriage_block.channel_width_mm"], rh - z_car + 1.8, align=_CTR_MIN
        )
        carriage = car_box - channel

        z_sad = z_car + ch
        st = p["payload_saddle.thickness_mm"]
        saddle = _plate_with_4_holes(
            p["payload_saddle.length_mm"], p["payload_saddle.width_mm"], st,
            p["payload_saddle.pitch_x_mm"], p["payload_saddle.pitch_y_mm"], hd, z0=z_sad,
        )
        bolts = _bolt_quad_compound(
            p["saddle_bolts.pitch_x_mm"], p["saddle_bolts.pitch_y_mm"],
            p["saddle_bolts.bolt_dia_mm"], ch - 6.0 + st + 0.2,
            p["saddle_bolts.bolt_dia_mm"] * 1.6, 4.5, z_shank_start=z_car + 6.0,
        )
        return {
            "linear_rail": rail,
            "carriage_block": carriage,
            "payload_saddle": saddle,
            "saddle_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_saddle_car_px", "payload_saddle", "pitch_x_mm", "carriage_block", "pitch_x_mm"),
        _c_bolt_match("c_saddle_car_py", "payload_saddle", "pitch_y_mm", "carriage_block", "pitch_y_mm"),
        _c_bolt_match("c_bolts_car_px", "saddle_bolts", "pitch_x_mm", "carriage_block", "pitch_x_mm"),
        _c_bolt_match("c_bolts_car_py", "saddle_bolts", "pitch_y_mm", "carriage_block", "pitch_y_mm"),
        _c_shaft_bore("c_rail_channel_clr", "carriage_block", "channel_width_mm", "linear_rail", "rail_width_mm", min_clr=0.2, max_clr=3.0),
        _c_wall_margin_span("c_carriage_x_margin", "carriage_block", "length_mm", "pitch_x_mm", "hole_dia_mm", min_margin=6.0),
    ]
    return AssemblyFamilyDef(
        family_id="linear_rail_carriage",
        display_name="Profiled Linear Rail & Payload Carriage",
        domain="robotics_sensors",
        split="held_out",
        description="Hardened linear guide rail, straddling carriage block, aluminum payload saddle, and 4-bolt pattern.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["carriage_block", "payload_saddle", "saddle_bolts"],
        unowned_components=["linear_rail"],
        coupled_param_groups=[
            ["carriage_block.pitch_x_mm", "payload_saddle.pitch_x_mm", "saddle_bolts.pitch_x_mm"],
            ["carriage_block.pitch_y_mm", "payload_saddle.pitch_y_mm", "saddle_bolts.pitch_y_mm"],
        ],
        primary_resize_param="payload_saddle.thickness_mm",
        secondary_resize_param="payload_saddle.length_mm",
        protected_datum_param="linear_rail.rail_width_mm",
        infeasible_param="carriage_block.channel_width_mm",
        infeasible_target=18.0,
    )


def _family_caliper_sensor_bracket() -> AssemblyFamilyDef:
    components = [
        _comp(
            "knuckle_boss", "Wheel Upright Knuckle Boss", "suspension", "7075-T6 Aluminum", 2810.0,
            ["KnuckleBlock", "RadialMountHoles"],
            [
                _p("knuckle_boss", "width_mm", 136.0, 102.0, 195.0, "Knuckle mounting face width"),
                _p("knuckle_boss", "depth_mm", 56.0, 42.0, 84.0, "Knuckle mounting face depth"),
                _p("knuckle_boss", "thickness_mm", 14.0, 10.0, 22.0, "Protected knuckle datum thickness", protected=True),
                _p("knuckle_boss", "bolt_spacing_mm", 92.0, 68.0, 140.0, "Caliper radial mount pitch"),
            ],
        ),
        _comp(
            "sensor_bracket", "Wheel-Speed & Thermal Sensor Bracket", "robotics_team", "6061-T6 Aluminum", 2700.0,
            ["MountFoot", "SensorArm", "SensorBore"],
            [
                _p("sensor_bracket", "width_mm", 122.0, 92.0, 180.0, "Bracket base X width"),
                _p("sensor_bracket", "depth_mm", 48.0, 36.0, 74.0, "Bracket base Y depth"),
                _p("sensor_bracket", "thickness_mm", 10.0, 6.0, 16.0, "Bracket foot thickness"),
                _p("sensor_bracket", "arm_reach_mm", 46.0, 30.0, 80.0, "Sensor arm vertical Z reach"),
                _p("sensor_bracket", "bolt_spacing_mm", 92.0, 68.0, 140.0, "Bracket mounting bolt spacing"),
                _p("sensor_bracket", "hole_dia_mm", 9.0, 7.5, 12.0, "Mounting bolt clearance hole"),
                _p("sensor_bracket", "sensor_bore_mm", 18.4, 14.4, 26.4, "Inductive sensor clamp bore"),
            ],
        ),
        _comp(
            "inductive_sensor", "M18 Inductive Speed Sensor", "sensor_oem", "304 Stainless Steel", 8000.0,
            ["SensorBarrel"],
            [
                _p("inductive_sensor", "sensor_od_mm", 18.0, 14.0, 26.0, "M18 sensor barrel OD"),
                _p("inductive_sensor", "sensor_length_mm", 52.0, 36.0, 82.0, "Sensor barrel axial length"),
            ],
        ),
        _comp(
            "knuckle_bolts", "2x M8 Mount Bolts", "hardware", "10.9 Alloy Steel", 7850.0,
            ["KnuckleBolts"],
            [
                _p("knuckle_bolts", "bolt_dia_mm", 7.5, 6.0, 10.0, "Knuckle mount bolt dia", protected=True),
                _p("knuckle_bolts", "bolt_spacing_mm", 92.0, 68.0, 140.0, "Knuckle bolt spacing"),
            ],
        ),
    ]

    def _build(p: dict[str, float]) -> dict[str, Shape]:
        kt = p["knuckle_boss.thickness_mm"]
        bt = p["sensor_bracket.thickness_mm"]
        hd = p["sensor_bracket.hole_dia_mm"]
        ar = p["sensor_bracket.arm_reach_mm"]
        bd = p["sensor_bracket.depth_mm"]

        knuckle = _plate_with_2_holes(
            p["knuckle_boss.width_mm"], p["knuckle_boss.depth_mm"], kt,
            p["knuckle_boss.bolt_spacing_mm"], hd, z0=0.0,
        )
        foot = _plate_with_2_holes(
            p["sensor_bracket.width_mm"], bd, bt,
            p["sensor_bracket.bolt_spacing_mm"], hd, z0=kt,
        )
        arm = Pos(0, 0, kt + bt) * Box(36.0, 16.0, ar, align=_CTR_MIN)
        sensor_z = kt + bt + ar - 14.0
        sbore = (
            Pos(0, -10.0, sensor_z)
            * Rot(-90, 0, 0)
            * Cylinder(p["sensor_bracket.sensor_bore_mm"] / 2.0, 20.0, align=_CTR_MIN)
        )
        bracket = (foot + arm) - sbore

        sl = p["inductive_sensor.sensor_length_mm"]
        sensor = Pos(0, -sl / 2.0, sensor_z) * Rot(-90, 0, 0) * Cylinder(p["inductive_sensor.sensor_od_mm"] / 2.0, sl, align=_CTR_MIN)
        bolts = _bolt_pair_compound(
            p["knuckle_bolts.bolt_spacing_mm"], p["knuckle_bolts.bolt_dia_mm"],
            kt + bt + 0.2, p["knuckle_bolts.bolt_dia_mm"] * 1.6, 5.5, z_shank_start=0.0,
        )
        return {
            "knuckle_boss": knuckle,
            "sensor_bracket": bracket,
            "inductive_sensor": sensor,
            "knuckle_bolts": bolts,
        }

    formulas = [
        _c_bolt_match("c_bracket_knuckle_bolts", "sensor_bracket", "bolt_spacing_mm", "knuckle_boss", "bolt_spacing_mm"),
        _c_bolt_match("c_bracket_fastener_bolts", "sensor_bracket", "bolt_spacing_mm", "knuckle_bolts", "bolt_spacing_mm"),
        _c_shaft_bore("c_sensor_bore_clr", "sensor_bracket", "sensor_bore_mm", "inductive_sensor", "sensor_od_mm", min_clr=0.1, max_clr=1.5),
        _c_wall_margin_span("c_bracket_edge_lig", "sensor_bracket", "width_mm", "bolt_spacing_mm", "hole_dia_mm", min_margin=8.0),
        _c_envelope_max("c_arm_reach_env", "sensor_bracket", "arm_reach_mm", max_limit=76.0, min_margin=0.0),
    ]
    return AssemblyFamilyDef(
        family_id="caliper_sensor_bracket",
        display_name="Brake Caliper Inductive Sensor Bracket",
        domain="robotics_sensors",
        split="held_out",
        description="Upright knuckle mounting boss, upright sensor bracket with M18 bore, inductive sensor, and fasteners.",
        components=components,
        constraint_formulas=formulas,
        build_solids=_build,
        owned_components=["sensor_bracket", "knuckle_bolts"],
        unowned_components=["knuckle_boss", "inductive_sensor"],
        coupled_param_groups=[["sensor_bracket.width_mm", "sensor_bracket.bolt_spacing_mm"]],
        primary_resize_param="sensor_bracket.arm_reach_mm",
        secondary_resize_param="sensor_bracket.width_mm",
        protected_datum_param="knuckle_boss.thickness_mm",
        infeasible_param="sensor_bracket.sensor_bore_mm",
        infeasible_target=16.0,
    )


# ---------------------------------------------------------------------------
# Registry of all 30 families (5 domains x 6 families; 10 dev + 20 held_out)
# ---------------------------------------------------------------------------

def _build_registry() -> dict[str, AssemblyFamilyDef]:
    builders = [
        # Domain 1: Mounting Brackets & Gusset Plates
        _family_l_bracket,
        _family_u_clevis,
        _family_slotted_motor_bracket,
        _family_ribbed_gusset,
        _family_flanged_pedestal,
        _family_dual_bolted_rail_mount,
        # Domain 2: Battery & Thermal Enclosures
        _family_battery_module_tray,
        _family_busbar_housing,
        _family_cold_plate_manifold,
        _family_inverter_heatsink_case,
        _family_cell_clamp_frame,
        _family_thermal_bulkhead,
        # Domain 3: Drivetrain & Shaft-Bearing Housings
        _family_pillow_block,
        _family_flanged_bearing_housing,
        _family_gearbox_end_cap,
        _family_shaft_coupler_collar,
        _family_planetary_carrier_plate,
        _family_eccentric_cam_block,
        # Domain 4: Bolted Flanges & Fluid Manifolds
        _family_pipe_flange_pair,
        _family_hydraulic_manifold_block,
        _family_valve_body_cap,
        _family_quick_disconnect_flange,
        _family_dual_port_splitter,
        _family_pressurized_cover,
        # Domain 5: Robotic Actuator & Sensor Mounts
        _family_harmonic_drive_mount,
        _family_lidar_turret_base,
        _family_stereo_camera_gimbal,
        _family_wrist_flange_adapter,
        _family_linear_rail_carriage,
        _family_caliper_sensor_bracket,
    ]
    reg: dict[str, AssemblyFamilyDef] = {}
    for fn in builders:
        fam = fn()
        if fam.family_id in reg:
            raise ValueError(f"Duplicate family_id: {fam.family_id}")
        reg[fam.family_id] = fam
    return reg


FAMILY_REGISTRY: dict[str, AssemblyFamilyDef] = _build_registry()

DEV_FAMILIES: list[str] = [fid for fid, f in FAMILY_REGISTRY.items() if f.split == "dev"]
HELD_OUT_FAMILIES: list[str] = [fid for fid, f in FAMILY_REGISTRY.items() if f.split == "held_out"]


def get_family(family_id: str) -> AssemblyFamilyDef:
    if family_id not in FAMILY_REGISTRY:
        raise KeyError(f"Unknown assembly family '{family_id}'. Known: {sorted(FAMILY_REGISTRY)}")
    return FAMILY_REGISTRY[family_id]


def list_families(split: str | None = None, domain: str | None = None) -> list[AssemblyFamilyDef]:
    out = list(FAMILY_REGISTRY.values())
    if split is not None:
        out = [f for f in out if f.split == split]
    if domain is not None:
        out = [f for f in out if f.domain == domain]
    return out
