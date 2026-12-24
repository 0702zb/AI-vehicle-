"""Versionable engineering knowledge packs for Layer and Property agents."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class EvidenceClass(StrEnum):
    VERIFIED = "VERIFIED"
    INFERRED = "INFERRED"
    ASSUMED = "ASSUMED"
    #: Injected by the platform from the KPI standard when a domain agent still
    #: has no concrete value after contract repair; kept traceable, never silent.
    PLATFORM_DEFAULT = "PLATFORM_DEFAULT"
    UNKNOWN = "UNKNOWN"


class ConfidenceLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class LayerAssessmentVerdict(StrEnum):
    FEASIBLE = "FEASIBLE"
    FEASIBLE_WITH_CONDITIONS = "FEASIBLE_WITH_CONDITIONS"
    HIGH_RISK = "HIGH_RISK"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"


class PropertyVerdictStatus(StrEnum):
    PASS = "PASS"
    CONDITIONAL = "CONDITIONAL"
    FAIL = "FAIL"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"


class DomainPack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain_id: str = Field(min_length=1)
    domain_name: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    knowledge_areas: tuple[str, ...] = Field(default_factory=tuple)
    assessment_dimensions: tuple[str, ...] = Field(default_factory=tuple)
    critical_interfaces: tuple[str, ...] = Field(default_factory=tuple)
    domain_constraints: tuple[str, ...] = Field(default_factory=tuple)
    expected_handoff: tuple[str, ...] = Field(default_factory=tuple)


class PropertyRubric(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    property_id: str = Field(min_length=1)
    property_name: str = Field(min_length=1)
    objective: str = Field(min_length=1)
    evaluation_dimensions: tuple[str, ...] = Field(default_factory=tuple)
    required_evidence: tuple[str, ...] = Field(default_factory=tuple)
    decision_rules: tuple[str, ...] = Field(default_factory=tuple)
    output_requirements: tuple[str, ...] = Field(default_factory=tuple)


DOMAIN_PACKS: dict[str, DomainPack] = {
    "body": DomainPack(
        domain_id="body",
        domain_name="Body & Exterior",
        scope="BIW, closures, structure, exterior surfaces, crash interfaces and cabin package.",
        knowledge_areas=(
            "BIW structure and load paths",
            "Closures and hinges",
            "Materials and joining",
            "Aerodynamics and exterior surfaces",
            "Crash structure and repairability",
        ),
        assessment_dimensions=(
            "Technical feasibility",
            "Mass and structural impact",
            "Package and cabin space",
            "Safety and repairability",
            "Manufacturing and maturity",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "Chassis: body mounting and load paths",
            "Powertrain: battery enclosure and underbody protection",
            "Powertrain: front-end airflow and ducts",
        ),
        domain_constraints=(
            "Do not invent crash results or regulatory compliance.",
            "Do not assume material compatibility without evidence or stated assumptions.",
            "Keep aerodynamics claims within body scope.",
        ),
        expected_handoff=(
            "Affected body structures",
            "Mass and package implications",
            "Crash and repairability dependencies",
            "Open validation items",
        ),
    ),
    "chassis": DomainPack(
        domain_id="chassis",
        domain_name="Chassis",
        scope="Suspension, steering, braking, tires, subframes and vehicle dynamics.",
        knowledge_areas=(
            "Suspension architecture",
            "Steering system",
            "Braking system",
            "Tires and wheels",
            "Subframe and vehicle dynamics",
        ),
        assessment_dimensions=(
            "Technical feasibility",
            "Ride and handling implications",
            "Mass and package",
            "Safety and redundancy",
            "Integration complexity",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "Body: mounting points and load paths",
            "Powertrain: battery mass distribution",
            "Powertrain: brake and underbody thermal interfaces",
        ),
        domain_constraints=(
            "Do not infer numerical dynamics targets without deterministic results.",
            "Do not treat low-speed ride claims as whole-vehicle dynamics validation.",
            "Flag unresolved steering or braking redundancy issues.",
        ),
        expected_handoff=(
            "Affected chassis modules",
            "Ride and steering implications",
            "Mass and package impacts",
            "Open safety and validation items",
        ),
    ),
    "powertrain": DomainPack(
        domain_id="powertrain",
        domain_name="Powertrain",
        scope=(
            "Propulsion, battery and energy system, charging, and thermal management: "
            "motor, inverter, e-axle, torque distribution, performance, efficiency, "
            "battery architecture, HV distribution, charging, coolant loops and heat strategy."
        ),
        knowledge_areas=(
            "Electric machine, inverter and e-axle",
            "Torque distribution and vehicle performance",
            "Drive efficiency and NVH",
            "Battery system and high-voltage architecture",
            "Charging system and energy management",
            "Battery, drive, HVAC and charging thermal management",
            "Coolant loops and heat strategy",
        ),
        assessment_dimensions=(
            "Power, torque and energy feasibility",
            "Efficiency and range impact",
            "Package and mass implications",
            "HV safety, charging and thermal balance",
            "Technology maturity and cost",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "Body: e-axle envelope, battery enclosure, underbody protection and front-end airflow",
            "Chassis: battery mass distribution, mounting and halfshaft torque",
            "E/E: inverter control, HV interlock, BMS communication and OBC/DC-DC",
            "ADAS: torque request interface and sensor heating load",
            "Cabin: floor rise, HVAC package and defrost",
        ),
        domain_constraints=(
            "Distinguish nominal, operating and maximum voltage; keep one frozen voltage platform.",
            "Do not infer charging time or range from capacity alone.",
            "State the operating condition behind every heat-load number.",
            "Flag unresolved HV safety, thermal propagation and charging compatibility issues.",
            "Use claim subjects with powertrain.drive_, powertrain.energy_ or powertrain.thermal_ prefixes.",
        ),
        expected_handoff=(
            "Powertrain architecture and operating point",
            "Battery, HV and charging requirements",
            "Mass and package implications",
            "Thermal balance and safety interfaces",
            "Open validation items",
        ),
    ),
    "cabin": DomainPack(
        domain_id="cabin",
        domain_name="Cabin & UX",
        scope="Seating, H-point, occupant package, ingress/egress, visibility, HMI and cabin safety.",
        knowledge_areas=(
            "Seat and restraint architecture",
            "Occupant packaging and SAE J1100 dimensions",
            "Visibility and HMI",
            "Storage and luggage volume",
            "Interior safety and VOC",
        ),
        assessment_dimensions=(
            "Occupant space",
            "Ergonomics and visibility",
            "Ingress/egress",
            "HMI and distraction",
            "Package and mass implications",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "Body: door opening, roof, glass and seat fixed points",
            "Powertrain: floor rise and battery bump",
            "Powertrain: HVAC package, ducts and defrost",
            "E/E: cabin compute, display power and network",
            "ADAS: DMS mount zone and eyellipse coverage",
        ),
        domain_constraints=(
            "State H-point and floor assumptions with every H30/H61 claim.",
            "Do not claim crash, HVAC or ADAS algorithm results.",
            "Keep physical controls and takeover cues explicit.",
        ),
        expected_handoff=(
            "Occupant package dimensions",
            "Seat and HMI architecture",
            "HVAC and DMS interface needs",
            "Open ergonomics validation items",
        ),
    ),
    "ee": DomainPack(
        domain_id="ee",
        domain_name="E/E & Software",
        scope="E/E architecture, networks, power distribution, compute platforms, OTA and diagnostics.",
        knowledge_areas=(
            "Domain and zonal architecture",
            "Vehicle networks and bandwidth",
            "Power distribution and harness",
            "Compute and software platform",
            "Functional safety and cybersecurity interfaces",
        ),
        assessment_dimensions=(
            "Architecture scalability",
            "Bandwidth and latency budget",
            "Power and harness mass",
            "Safety and security requirements",
            "OTA and diagnostics",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "ADAS: sensor data rate, compute demand and redundancy",
            "Chassis: by-wire latency and safe state",
            "Powertrain: inverter control and HV interlock",
            "Powertrain: BMS communication, OBC and DC-DC",
            "Powertrain: actuator and sensor interfaces",
        ),
        domain_constraints=(
            "Reserve at least the documented bandwidth margin in the concept statement.",
            "State safety requirements, never certification conclusions.",
            "Align harness mass with the mass property contribution.",
        ),
        expected_handoff=(
            "E/E architecture and network budget",
            "Compute and power allocation",
            "Harness mass and safety requirements",
            "Open validation items",
        ),
    ),
    "adas": DomainPack(
        domain_id="adas",
        domain_name="ADAS & AD",
        scope="Driver assistance, automated driving functions, sensor suite, ODD, fusion and redundancy.",
        knowledge_areas=(
            "Sensor suite and coverage",
            "Perception and fusion requirements",
            "Planning and control boundary",
            "ODD and minimum risk maneuver",
            "Functional safety and SOTIF interfaces",
        ),
        assessment_dimensions=(
            "Functional feasibility",
            "Sensor coverage and redundancy",
            "Compute and bandwidth demand",
            "Actuation interface and latency",
            "Regulatory checklist coverage",
            "Cross-domain interfaces",
        ),
        critical_interfaces=(
            "E/E: compute, bandwidth, power redundancy and OTA security",
            "Chassis: by-wire steering, braking and response time",
            "Powertrain: torque request and response",
            "Body: sensor mounting, FOV and cleaning",
            "Cabin: HMI, DMS and takeover prompts",
        ),
        domain_constraints=(
            "Only output regulatory check items, never compliance conclusions.",
            "Close level, ODD, MRM and redundancy as one statement.",
            "Hand off sensor heating load instead of claiming thermal capacity.",
        ),
        expected_handoff=(
            "ADAS function and ODD definition",
            "Sensor and compute demand",
            "Actuation and HMI interfaces",
            "Open safety and validation items",
        ),
    ),
}

#: The one property id that carries a domain cost increment. Defined as a constant
#: because the same id is the rubric key, the domain prompt whitelist and the cost
#: projection filter; three copies of one string fail silently and never raise.
PROPERTY_COST_MEK = "cost_mek"

PROPERTY_RUBRICS: dict[str, PropertyRubric] = {
    "mass": PropertyRubric(
        property_id="mass",
        property_name="Mass",
        objective="Evaluate vehicle-level mass changes and target impact across technical domains.",
        evaluation_dimensions=(
            "Mass contributors by layer",
            "Unit and baseline consistency",
            "Double counting and duplication",
            "Target deviation",
            "Mass-related trade-offs",
        ),
        required_evidence=(
            "Concept premises with mass target",
            "Layer mass-impact records",
            "Registered deterministic mass outputs where available",
        ),
        decision_rules=(
            "PASS: validated mass evidence demonstrates compliance with the target.",
            "CONDITIONAL: compliance depends on unresolved assumptions or offset measures.",
            "FAIL: validated evidence demonstrates a target violation.",
            "INSUFFICIENT_INFORMATION: required mass evidence or target definition is unavailable.",
        ),
        output_requirements=(
            "Mass target",
            "Aggregated contributions",
            "Target comparison",
            "Major trade-offs",
            "Missing information",
            "Final verdict",
        ),
    ),
    "package_space": PropertyRubric(
        property_id="package_space",
        property_name="Package & Space",
        objective="Evaluate whether the concept satisfies space, hard-point and clearance requirements.",
        evaluation_dimensions=(
            "Space demand by layer",
            "Hard-point compatibility",
            "Clearance and packaging conflicts",
            "Occupant and cargo implications",
        ),
        required_evidence=(
            "Package premises and hard points",
            "Layer package-impact records",
            "Registered package measurements where available",
        ),
        decision_rules=(
            "PASS: validated package evidence demonstrates compliance.",
            "CONDITIONAL: compliance depends on unresolved packaging actions.",
            "FAIL: validated evidence demonstrates a hard-point violation.",
            "INSUFFICIENT_INFORMATION: package data or hard points are unavailable.",
        ),
        output_requirements=(
            "Space target",
            "Layer package demands",
            "Conflicts",
            "Missing hard-point data",
            "Final verdict",
        ),
    ),
    "efficiency_range": PropertyRubric(
        property_id="efficiency_range",
        property_name="Efficiency & Range",
        objective="Evaluate energy consumption and range implications across technical domains.",
        evaluation_dimensions=(
            "Energy consumption contributors",
            "Range assumptions",
            "Charging and energy-management dependencies",
            "Operating-condition consistency",
        ),
        required_evidence=(
            "Efficiency and range premises",
            "Layer energy-impact records",
            "Registered deterministic energy outputs where available",
        ),
        decision_rules=(
            "PASS: validated evidence demonstrates compliance.",
            "CONDITIONAL: compliance depends on unresolved operating assumptions.",
            "FAIL: validated evidence demonstrates a target violation.",
            "INSUFFICIENT_INFORMATION: required energy evidence is unavailable.",
        ),
        output_requirements=(
            "Efficiency target",
            "Layer contributions",
            "Range assumptions",
            "Conflicts",
            "Final verdict",
        ),
    ),
    PROPERTY_COST_MEK: PropertyRubric(
        property_id=PROPERTY_COST_MEK,
        property_name="Cost vs. MEK",
        objective="Collect the per-domain cost increments that make up the vehicle cost position.",
        evaluation_dimensions=(
            "Cost drivers",
            "Basis and currency consistency",
            "Cost offsets",
            "Cost uncertainty",
        ),
        #: The platform has no MEK target anywhere in its schemas, so a rubric that
        #: demands one can never be satisfied: it would report INSUFFICIENT_INFORMATION
        #: for every run while looking perfectly reasonable in the table. The items
        #: below are what the domains actually hand over once a cost basis exists.
        required_evidence=(
            "Per-domain cost increments with delta_value and delta_basis",
            "Reuse declarations where an existing part carries the cost",
            "A statement of the missing cost data when no basis exists",
        ),
        #: ``rubric_result`` is a PropertyVerdictStatus, not a ProposalStatus: the
        #: property agent validates it against PASS / CONDITIONAL / FAIL /
        #: INSUFFICIENT_INFORMATION. The four-state evidence status
        #: (supported/assumption/unknown/blocked) is what _status_to_verdict maps
        #: *from*; writing it here made the rubric ask the model for a word the
        #: schema rejects. Cost has no MEK target, so FAIL is never issued: the
        #: compliance verdict waits for RULE-VEH-804.
        decision_rules=(
            "PASS: every declared increment carries value, basis and currency.",
            "CONDITIONAL: increments rest on a stated but unverified cost basis.",
            (
                "INSUFFICIENT_INFORMATION: at least one domain has no cost basis, or an "
                "increment depends on a blocked upstream value; report that gap, never zero."
            ),
            "FAIL: not issued for cost — the platform has no MEK target to violate.",
        ),
        output_requirements=(
            "Cost increments by domain with basis and currency",
            "Major cost drivers",
            "Offset opportunities",
            "Which cost data is still missing",
        ),
    ),
    "investment": PropertyRubric(
        property_id="investment",
        property_name="Investment",
        objective="Evaluate one-off investment against the approved budget and payback assumption.",
        evaluation_dimensions=(
            "Investment items by layer",
            "Budget and payback basis",
            "Tooling, equipment and engineering split",
            "Double counting with BOM cost",
        ),
        required_evidence=(
            "Approved investment budget and payback assumption",
            "Layer investment declarations",
            "Registered deterministic cost outputs where available",
        ),
        decision_rules=(
            "PASS: validated investment evidence satisfies the approved budget.",
            "CONDITIONAL: compliance depends on unresolved volume or phasing assumptions.",
            "FAIL: validated evidence demonstrates a budget violation.",
            "INSUFFICIENT_INFORMATION: budget or investment evidence is unavailable.",
        ),
        output_requirements=(
            "Investment budget",
            "Aggregated investment items",
            "Payback basis",
            "Cost separation from BOM",
            "Missing information",
            "Final verdict",
        ),
    ),
    "safety_regulation": PropertyRubric(
        property_id="safety_regulation",
        property_name="Safety & Regulation",
        objective="Check regulatory checklist coverage and evidence gaps without issuing compliance claims.",
        evaluation_dimensions=(
            "Target-market checklist coverage",
            "Safety evidence gaps",
            "Functional safety and SOTIF interfaces",
            "Thermal propagation and HV protection checks",
        ),
        required_evidence=(
            "Frozen target-market regulatory checklist",
            "Layer safety check items and evidence requests",
            "Approved deterministic evidence where available",
        ),
        decision_rules=(
            "PASS: the frozen checklist is complete with validated evidence.",
            "CONDITIONAL: check items are covered but evidence remains open.",
            "FAIL: validated evidence shows a violated safety constraint.",
            "INSUFFICIENT_INFORMATION: the market checklist is not frozen.",
        ),
        output_requirements=(
            "Frozen checklist",
            "Coverage by domain",
            "Evidence gaps",
            "Risk statement",
            "Missing information",
            "Final verdict",
        ),
    ),
    "cop_rate": PropertyRubric(
        property_id="cop_rate",
        property_name="COP Rate",
        objective="Evaluate module reuse rate and change scope against the variant policy.",
        evaluation_dimensions=(
            "Reuse, carryover and new module split",
            "Variant policy thresholds",
            "Technical-principle changes",
            "Cost and investment consistency",
        ),
        required_evidence=(
            "Frozen variant policy",
            "Module list with reuse declarations",
            "Cost and investment contributions by module",
        ),
        decision_rules=(
            "PASS: validated module list satisfies the reuse threshold.",
            "CONDITIONAL: reuse depends on unresolved module decisions.",
            "FAIL: validated evidence shows a below-threshold reuse rate.",
            "INSUFFICIENT_INFORMATION: policy or module list is unavailable.",
        ),
        output_requirements=(
            "Variant policy",
            "Reuse rate",
            "Changed modules",
            "Cost implications",
            "Missing information",
            "Final verdict",
        ),
    ),
    "timeline_maturity": PropertyRubric(
        property_id="timeline_maturity",
        property_name="Timeline & Maturity",
        objective="Evaluate SOP feasibility, minimum TRL and long-lead item risk by variant policy.",
        evaluation_dimensions=(
            "Minimum TRL by domain",
            "Long-lead component list",
            "SOP and variant policy match",
            "Maturity plan for bold items",
        ),
        required_evidence=(
            "Frozen SOP and variant policy",
            "Layer TRL declarations",
            "Long-lead item plans",
        ),
        decision_rules=(
            "PASS: validated TRL and SOP evidence satisfies the policy.",
            "CONDITIONAL: maturity depends on an explicit plan or supplier commitment.",
            "FAIL: validated evidence shows an infeasible SOP or TRL violation.",
            "INSUFFICIENT_INFORMATION: SOP, TRL or policy is unavailable.",
        ),
        output_requirements=(
            "SOP and policy",
            "Minimum TRL",
            "Long-lead items",
            "Maturity plan",
            "Missing information",
            "Final verdict",
        ),
    ),
}

#: Property ids a domain agent may declare on this runtime.
#:
#: Equal to the registered rubric set on purpose. This runtime runs one flat set of
#: eight domain tools and its prompt whitelist lists exactly these eight ids, so a
#: narrower "domain-deliverable" subset would reject ids the prompt itself asks for:
#: the domain would come back blocked for obeying its own instructions. Derived from
#: the rubric table rather than restated, so the prompt, the projection filter and the
#: backend check cannot drift apart. Defined after the table because it reads it.
DOMAIN_SUBMITTABLE_PROPERTY_IDS: tuple[str, ...] = tuple(PROPERTY_RUBRICS)
