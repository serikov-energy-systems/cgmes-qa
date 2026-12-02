"""Write a solved state as a CGMES 2.4.15 State Variables (SV) instance file."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from lxml import etree

CIM = "http://iec.ch/TC57/2013/CIM-schema-cim16#"
MD = "http://iec.ch/TC57/61970-552/ModelDescription/1#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
SV_PROFILE = "http://entsoe.eu/CIM/StateVariables/4/1"
# (pandapower table, sign that turns the pandapower result into the CIM load convention)
FLOWS = (("gen", -1.0), ("load", 1.0), ("shunt", 1.0))


def _tag(namespace, name):
    return f"{{{namespace}}}{name}"


def _new(parent, cls):
    element = etree.SubElement(parent, _tag(CIM, cls))
    element.set(_tag(RDF, "ID"), f"_{uuid.uuid4()}")
    return element


def _value(parent, prop, value):
    etree.SubElement(parent, _tag(CIM, prop)).text = str(value)


def _link(parent, prop, target):
    etree.SubElement(parent, _tag(CIM, prop)).set(_tag(RDF, "resource"), f"#{target}")


def write_sv(net, path, depends_on: list, scenario_time: str, authority: str) -> dict:
    """SvVoltage per bus, SvPowerFlow for generators, loads and shunts, one island."""
    root = etree.Element(_tag(RDF, "RDF"), nsmap={"cim": CIM, "md": MD, "rdf": RDF})
    header = etree.SubElement(root, _tag(MD, "FullModel"))
    header.set(_tag(RDF, "about"), f"urn:uuid:{uuid.uuid4()}")
    for name, text in (("Model.scenarioTime", scenario_time),
                       ("Model.created", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")),
                       ("Model.description", "Merged state, research demonstration"),
                       ("Model.version", "1"), ("Model.profile", SV_PROFILE),
                       ("Model.modelingAuthoritySet", authority)):
        etree.SubElement(header, _tag(MD, name)).text = text
    for dependency in depends_on:
        link = etree.SubElement(header, _tag(MD, "Model.DependentOn"))
        link.set(_tag(RDF, "resource"), "urn:uuid:" + dependency.lstrip("_"))

    counts = {"SvVoltage": 0, "SvPowerFlow": 0}
    nodes = []
    for bus, row in net.bus.iterrows():
        result = net.res_bus.loc[bus]
        if result["vm_pu"] != result["vm_pu"]:  # NaN: not energised
            continue
        element = _new(root, "SvVoltage")
        _value(element, "SvVoltage.v", f"{result['vm_pu'] * row['vn_kv']:.6f}")
        _value(element, "SvVoltage.angle", f"{result['va_degree']:.6f}")
        _link(element, "SvVoltage.TopologicalNode", row["origin_id"])
        nodes.append(row["origin_id"])
        counts["SvVoltage"] += 1
    for table, sign in FLOWS:
        for index, row in net[table].iterrows():
            if not row["in_service"]:
                continue
            result = net["res_" + table].loc[index]
            element = _new(root, "SvPowerFlow")
            _value(element, "SvPowerFlow.p", f"{sign * result['p_mw']:.6f}")
            _value(element, "SvPowerFlow.q", f"{sign * result['q_mvar']:.6f}")
            _link(element, "SvPowerFlow.Terminal", row["terminal"])
            counts["SvPowerFlow"] += 1

    slack = net.gen[net.gen["slack"] & net.gen["in_service"]]
    if len(slack):
        island = _new(root, "TopologicalIsland")
        _value(island, "IdentifiedObject.name", "merged")
        _link(island, "TopologicalIsland.AngleRefTopologicalNode",
              net.bus.at[slack["bus"].iloc[0], "origin_id"])
        for node in nodes:
            _link(island, "TopologicalIsland.TopologicalNodes", node)
    etree.ElementTree(root).write(str(path), xml_declaration=True, encoding="UTF-8",
                                  pretty_print=True)
    return counts
