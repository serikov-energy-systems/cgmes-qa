"""Data quality rules for CGMES grid models.

Every rule returns Finding objects. The rules are generic (no object ids of
the test sets are hard coded). Severity: 'error' breaks a data exchange or a
load flow, 'warning' needs a look.
"""
from __future__ import annotations

import cmath
import math
from dataclasses import dataclass

from .model import Model

RULES: list = []


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    object_id: str
    cls: str
    message: str


def rule(name: str, severity: str):
    def wrap(func):
        def run(model: Model) -> list:
            out = []
            for oid, message in func(model):
                obj = model.get(oid)
                out.append(Finding(name, severity, oid, (obj.cls or "?") if obj else "?", message))
            return out

        run.rule_name = name
        run.severity = severity
        run.description = (func.__doc__ or "").strip()
        RULES.append(run)
        return run

    return wrap


def run_all(model: Model) -> list:
    return [finding for check in RULES for finding in check(model)]


# ---------------------------------------------------------------- structure

@rule("header_dependency", "error")
def header_dependency(m):
    """Every Model.DependentOn points to a model that is part of the delivery."""
    ids = {h.id for h in m.headers}
    for h in m.headers:
        for dep in h.dependencies:
            if dep not in ids:
                yield h.id, f"{h.file}: dependency {dep} not delivered"


@rule("duplicate_id", "warning")
def duplicate_id(m):
    """An rdf:ID is declared in one file only; other profiles use rdf:about."""
    for oid, first, second in m.duplicates:
        yield oid, f"defined in {first} and again in {second}"


@rule("reference_syntax", "error")
def reference_syntax(m):
    """A local rdf:resource starts with '#' (or is a urn)."""
    for oid, prop, value, file in m.bad_refs:
        yield oid, f"{prop}='{value}' in {file}"


@rule("dangling_reference", "error")
def dangling_reference(m):
    """Every reference resolves to an object (checked when the boundary set is loaded)."""
    for obj in m.objects.values():
        for prop, targets in obj.refs.items():
            for target in targets:
                if target not in m.objects:
                    yield obj.id, f"{prop} -> {target} does not exist"


# abstract parents that profiles may legitimately use with rdf:about (CGMES 3.0)
PARENT_CLASSES = {"IdentifiedObject", "PowerSystemResource", "Equipment", "ConductingEquipment"}


@rule("class_mismatch", "error")
def class_mismatch(m):
    """A profile that adds to an object (rdf:about) uses the class it was declared with."""
    for oid, cls, file in m.about_classes:
        obj = m.get(oid)
        if obj is not None and obj.defined_in and obj.cls != cls and cls not in PARENT_CLASSES:
            yield oid, f"declared {obj.cls}, used as {cls} in {file}"


@rule("id_format", "warning")
def id_format(m):
    """rdf:ID starts with '_' and contains no spaces."""
    for oid in m.objects:
        if not oid.startswith("_") or " " in oid:
            yield oid, "rdf:ID does not follow the CGMES naming rule"


@rule("namespace_consistency", "warning")
def namespace_consistency(m):
    """One property name is used with one XML namespace in a delivery."""
    for prop, used in m.namespaces.items():
        if len(used) > 1 and not prop.startswith("Model."):
            rarest = sorted(used)[0]
            yield used[rarest], f"{prop} appears in {len(used)} namespaces"


@rule("name_length", "warning")
def name_length(m):
    """IdentifiedObject.name at most 32 characters, shortName at most 12."""
    for obj in m.objects.values():
        for prop, limit in (("IdentifiedObject.name", 32), ("IdentifiedObject.shortName", 12)):
            value = obj.attrs.get(prop, "")
            if len(value) > limit and obj.cls in ("Substation", "EnergyConsumer", "ConformLoad",
                                                  "NonConformLoad", "ACLineSegment"):
                yield obj.id, f"{prop} has {len(value)} characters (limit {limit})"


# ---------------------------------------------------------------- required data

REQUIRED_ATTRS = {
    "EnergyConsumer": ["EnergyConsumer.p", "EnergyConsumer.q"],
    "ConformLoad": ["EnergyConsumer.p", "EnergyConsumer.q"],
    "NonConformLoad": ["EnergyConsumer.p", "EnergyConsumer.q"],
    "EquivalentInjection": ["EquivalentInjection.p", "EquivalentInjection.q"],
    "SynchronousMachine": ["RotatingMachine.p", "RotatingMachine.q",
                           "SynchronousMachine.referencePriority"],
    "ACLineSegment": ["ACLineSegment.r", "ACLineSegment.x"],
    "DiagramObject": ["IdentifiedObject.name"],
    "GeneratingUnit": ["IdentifiedObject.name"],
    "ThermalGeneratingUnit": ["IdentifiedObject.name"],
    "EnergySource": ["IdentifiedObject.name"],
    "HydroGeneratingUnit": ["IdentifiedObject.name"],
}


for _cls in ("EnergyConsumer", "ConformLoad", "NonConformLoad"):
    REQUIRED_ATTRS[_cls] = REQUIRED_ATTRS[_cls] + ["IdentifiedObject.name"]


@rule("required_attribute", "error")
def required_attribute(m):
    """Attributes that a load flow or the exchange needs are present."""
    has_ssh = any("SteadyState" in p for h in m.headers for p in h.profiles)
    for cls, props in REQUIRED_ATTRS.items():
        for obj in m.of(cls):
            for prop in props:
                ssh_only = prop.endswith((".p", ".q", ".referencePriority"))
                if ssh_only and not has_ssh:
                    continue
                if prop not in obj.attrs:
                    yield obj.id, f"{prop} missing"


@rule("equipment_container", "warning")
def equipment_container(m):
    """A load belongs to an equipment container."""
    for obj in m.of("EnergyConsumer", "ConformLoad", "NonConformLoad"):
        if m.follow(obj, "Equipment.EquipmentContainer") is None:
            yield obj.id, "no equipment container"


def _in_power_flow(m, terminal) -> bool:
    equipment = m.follow(terminal, "Terminal.ConductingEquipment")
    return equipment is None or equipment.cls != "Junction"


@rule("terminal_connected_flag", "error")
def terminal_connected_flag(m):
    """With a SSH profile every terminal states whether it is connected."""
    if not any("SteadyState" in p for h in m.headers for p in h.profiles):
        return
    for t in m.of("Terminal"):
        if _in_power_flow(m, t) and "ACDCTerminal.connected" not in t.attrs:
            yield t.id, "ACDCTerminal.connected missing"


@rule("base_voltage", "error")
def base_voltage(m):
    """Voltage levels, topological nodes and transformer ends have a base voltage."""
    for cls, prop in (("VoltageLevel", "VoltageLevel.BaseVoltage"),
                      ("TopologicalNode", "TopologicalNode.BaseVoltage"),
                      ("PowerTransformerEnd", "TransformerEnd.BaseVoltage")):
        for obj in m.of(cls):
            target = m.follow(obj, prop)
            if target is None or target.num("BaseVoltage.nominalVoltage") is None:
                yield obj.id, f"no usable {prop}"
    for cls in ("ACLineSegment", "EquivalentInjection", "EnergyConsumer"):
        for obj in m.of(cls):
            own = m.follow(obj, "ConductingEquipment.BaseVoltage")
            container = m.follow(obj, "Equipment.EquipmentContainer")
            in_level = container is not None and container.cls in ("VoltageLevel", "Bay")
            if own is None and not in_level:
                yield obj.id, "no base voltage (neither own nor from a voltage level)"


TERMINAL_COUNT = {"ACLineSegment": 2, "Breaker": 2, "Disconnector": 2, "LoadBreakSwitch": 2,
                  "SeriesCompensator": 2, "EnergyConsumer": 1, "ConformLoad": 1,
                  "NonConformLoad": 1, "SynchronousMachine": 1, "AsynchronousMachine": 1,
                  "LinearShuntCompensator": 1, "EquivalentInjection": 1, "BusbarSection": 1,
                  "ExternalNetworkInjection": 1}


@rule("terminal_count", "error")
def terminal_count(m):
    """Equipment has the number of terminals its class needs."""
    for cls, expected in TERMINAL_COUNT.items():
        for obj in m.of(cls):
            found = len(m.terminals(obj.id))
            if found != expected:
                yield obj.id, f"{found} terminals, expected {expected}"
    for obj in m.of("PowerTransformer"):
        ends = len(m.referrers(obj.id, "PowerTransformerEnd.PowerTransformer"))
        found = len(m.terminals(obj.id))
        if ends != found or ends < 2:
            yield obj.id, f"{ends} transformer ends and {found} terminals"


def terminal_node(m, terminal):
    """Topological node of a terminal, directly or through its connectivity node."""
    node = m.follow(terminal, "Terminal.TopologicalNode")
    if node is None:
        connectivity = m.follow(terminal, "Terminal.ConnectivityNode")
        node = m.follow(connectivity, "ConnectivityNode.TopologicalNode")
    return node


@rule("terminal_topology", "error")
def terminal_topology(m):
    """With a topology profile every connected terminal sits on a topological node."""
    if not m.of("TopologicalNode"):
        return
    for t in m.of("Terminal"):
        if t.attrs.get("ACDCTerminal.connected") == "false":
            continue
        if _in_power_flow(m, t) and terminal_node(m, t) is None:
            yield t.id, "no existing topological node"


@rule("generating_unit_container", "warning")
def generating_unit_container(m):
    """A generating unit belongs to a substation, not to a voltage level."""
    for obj in m.of("GeneratingUnit", "ThermalGeneratingUnit", "HydroGeneratingUnit",
                    "WindGeneratingUnit", "NuclearGeneratingUnit", "SolarGeneratingUnit"):
        container = m.follow(obj, "Equipment.EquipmentContainer")
        if container is not None and container.cls != "Substation":
            yield obj.id, f"contained in a {container.cls}"


ENUMS = {"RegulatingControl.discrete": {"true", "false"},
         "RegulatingControl.enabled": {"true", "false"},
         "ACDCTerminal.connected": {"true", "false"},
         "Switch.open": {"true", "false"},
         "RegulatingControl.targetValueUnitMultiplier":
             {"p", "n", "micro", "m", "c", "d", "k", "M", "G", "T", "none", "P"}}


@rule("value_domain", "error")
def value_domain(m):
    """Booleans and unit multipliers have an allowed value."""
    for obj in m.objects.values():
        for prop, allowed in ENUMS.items():
            if prop in obj.attrs and obj.attrs[prop] not in allowed:
                yield obj.id, f"{prop}='{obj.attrs[prop]}'"


@rule("operational_limit_type", "warning")
def operational_limit_type(m):
    """An operational limit type states its kind (limitType or kind)."""
    for obj in m.of("OperationalLimitType"):
        if not any(k.endswith((".limitType", ".kind")) for k in obj.attrs):
            yield obj.id, "limit type missing"


@rule("angle_reference", "error")
def angle_reference(m):
    """Every topological island names its angle reference node."""
    for obj in m.of("TopologicalIsland"):
        if m.follow(obj, "TopologicalIsland.AngleRefTopologicalNode") is None:
            yield obj.id, "no angle reference node"


# ---------------------------------------------------------------- physics

def _node_kv(m, terminal):
    node = terminal_node(m, terminal)
    if node is None:
        return None
    base = m.follow(node, "TopologicalNode.BaseVoltage")
    return base.num("BaseVoltage.nominalVoltage") if base else None


@rule("line_end_voltages", "warning")
def line_end_voltages(m):
    """Both nodes of a line have the same base voltage."""
    for line in m.of("ACLineSegment"):
        values = {v for v in (_node_kv(m, t) for t in m.terminals(line.id)) if v}
        if len(values) > 1:
            yield line.id, f"end nodes at {sorted(values)} kV"


@rule("line_voltage_levels", "error")
def line_voltage_levels(m):
    """Both ends of a line have the same nominal voltage as the line (within 10%)."""
    for line in m.of("ACLineSegment"):
        values = [_node_kv(m, t) for t in m.terminals(line.id)]
        base = m.follow(line, "ConductingEquipment.BaseVoltage")
        if base is not None:
            values.append(base.num("BaseVoltage.nominalVoltage"))
        values = [v for v in values if v]
        if values and max(values) > 1.1 * min(values):
            yield line.id, f"voltages {sorted(set(values))} kV on one line"


@rule("line_impedance", "warning")
def line_impedance(m):
    """Line impedance is positive and x/r is plausible."""
    for line in m.of("ACLineSegment"):
        r, x = line.num("ACLineSegment.r"), line.num("ACLineSegment.x")
        if r is None or x is None:
            continue
        if x <= 0 or r < 0:
            yield line.id, f"r={r}, x={x} ohm"
        elif r > 0 and x / r > 50:
            yield line.id, f"x/r={x / r:.0f}"


@rule("transformer_rated_voltage", "warning")
def transformer_rated_voltage(m):
    """Rated voltage of a transformer end is within 20% of its base voltage."""
    for end in m.of("PowerTransformerEnd"):
        base = m.follow(end, "TransformerEnd.BaseVoltage")
        rated = end.num("PowerTransformerEnd.ratedU")
        kv = base.num("BaseVoltage.nominalVoltage") if base else None
        if rated and kv and not 0.8 <= rated / kv <= 1.2:
            yield end.id, f"ratedU={rated} kV on base {kv} kV"


@rule("tap_range", "error")
def tap_range(m):
    """Tap positions (SSH, SV) lie between lowStep and highStep."""
    def check(changer, value, source):
        low, high = changer.num("TapChanger.lowStep"), changer.num("TapChanger.highStep")
        if value is not None and low is not None and high is not None and not low <= value <= high:
            return f"{source} position {value:g} outside [{low:g}, {high:g}]"
        return None

    for obj in m.objects.values():
        if "TapChanger.step" in obj.attrs:
            message = check(obj, obj.num("TapChanger.step"), "SSH")
            if message:
                yield obj.id, message
    for sv in m.of("SvTapStep"):
        changer = m.follow(sv, "SvTapStep.TapChanger")
        if changer is not None:
            message = check(changer, sv.num("SvTapStep.position", sv.num("SvTapStep.continuousPosition")), "SV")
            if message:
                yield sv.id, message


@rule("shunt_sections", "error")
def shunt_sections(m):
    """Switched shunt sections (SSH, SV) do not exceed the maximum."""
    def maximum(shunt):
        return shunt.num("ShuntCompensator.maximumSections")

    for shunt in m.of("LinearShuntCompensator", "NonlinearShuntCompensator"):
        value, top = shunt.num("ShuntCompensator.sections"), maximum(shunt)
        if value is not None and top is not None and value > top:
            yield shunt.id, f"SSH sections {value:g} > maximum {top:g}"
    for sv in m.of("SvShuntCompensatorSections"):
        shunt = m.follow(sv, "SvShuntCompensatorSections.ShuntCompensator")
        if shunt is not None:
            value = sv.num("SvShuntCompensatorSections.sections",
                           sv.num("SvShuntCompensatorSections.continuousSections"))
            top = maximum(shunt)
            if value is not None and top is not None and value > top:
                yield sv.id, f"SV sections {value:g} > maximum {top:g}"


def voltages(m: Model) -> dict:
    """Complex voltage (kV, line-line) per topological node from the SV profile."""
    out = {}
    for sv in m.of("SvVoltage"):
        node = sv.ref("SvVoltage.TopologicalNode")
        v, angle = sv.num("SvVoltage.v"), sv.num("SvVoltage.angle")
        if node and v is not None and angle is not None:
            out[node] = cmath.rect(v, math.radians(angle))
    return out


@rule("voltage_range", "warning")
def voltage_range(m):
    """Solved voltages stay within 0.85 to 1.15 of nominal (energised nodes)."""
    for node_id, v in voltages(m).items():
        node = m.get(node_id)
        base = m.follow(node, "TopologicalNode.BaseVoltage") if node else None
        kv = base.num("BaseVoltage.nominalVoltage") if base else None
        if kv and abs(v) > 0 and not 0.85 <= abs(v) / kv <= 1.15:
            yield node_id, f"{abs(v) / kv:.3f} pu"


SSH_VALUES = {"EnergyConsumer": "EnergyConsumer", "ConformLoad": "EnergyConsumer",
              "NonConformLoad": "EnergyConsumer", "EquivalentInjection": "EquivalentInjection"}


@rule("sv_ssh_consistency", "warning")
def sv_ssh_consistency(m, tolerance: float = 1.0):
    """Solved flow of loads and equivalent injections equals the SSH set point (1 MW/Mvar).

    Regulating equivalent injections may differ in Q; only P is compared for them.
    """
    solved = voltages(m)
    for flow in m.of("SvPowerFlow"):
        terminal = m.follow(flow, "SvPowerFlow.Terminal")
        node = terminal_node(m, terminal) if terminal else None
        if node is not None and node.id in solved and abs(solved[node.id]) == 0:
            continue  # de-energised
        equipment = m.follow(terminal, "Terminal.ConductingEquipment")
        if equipment is None or equipment.cls not in SSH_VALUES:
            continue
        prefix = SSH_VALUES[equipment.cls]
        for letter in ("p", "q"):
            if letter == "q" and prefix == "EquivalentInjection":
                continue
            ssh, sv = equipment.num(f"{prefix}.{letter}"), flow.num(f"SvPowerFlow.{letter}")
            if ssh is not None and sv is not None and abs(ssh - sv) > tolerance:
                yield equipment.id, f"{letter}: SSH {ssh:g}, SV {sv:g}"


@rule("sv_flow_missing", "warning")
def sv_flow_missing(m):
    """A solved model gives a power flow for every connected shunt compensator."""
    with_flow = {f.ref("SvPowerFlow.Terminal") for f in m.of("SvPowerFlow")}
    if not with_flow:
        return
    for shunt in m.of("LinearShuntCompensator", "NonlinearShuntCompensator"):
        for t in m.terminals(shunt.id):
            if t.attrs.get("ACDCTerminal.connected") != "false" and t.id not in with_flow:
                yield shunt.id, "no SvPowerFlow"
