"""Tests on a small synthetic CGMES model written for this repository (no ENTSO-E data)."""
import sys
from pathlib import Path

import pandapower as pp
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from cgmesqa import checks, export, merge, repairs
from cgmesqa.model import Model, add_document, load, ref_id

HEAD = ('<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        'xmlns:cim="http://iec.ch/TC57/2013/CIM-schema-cim16#">')


def doc(body):
    return (HEAD + body + "</rdf:RDF>").encode()


def element(cls, oid, about=False, refs=(), **attrs):
    key = f'rdf:about="#{oid}"' if about else f'rdf:ID="{oid}"'
    inner = ""
    for name, value in attrs.items():
        tag = "cim:" + name.replace("__", ".")
        inner += f"<{tag}>{value}</{tag}>"
    inner += "".join(f'<cim:{prop} rdf:resource="#{target}"/>' for prop, target in refs)
    return f"<cim:{cls} {key}>{inner}</cim:{cls}>"


def line_model(kv_b=110, x=4.0, terminals=2):
    body = element("BaseVoltage", "_bv1", BaseVoltage__nominalVoltage=110)
    body += element("BaseVoltage", "_bv2", BaseVoltage__nominalVoltage=kv_b)
    body += element("TopologicalNode", "_n1", refs=[("TopologicalNode.BaseVoltage", "_bv1")])
    body += element("TopologicalNode", "_n2", refs=[("TopologicalNode.BaseVoltage", "_bv2")])
    body += element("ACLineSegment", "_line", ACLineSegment__r=1.0, ACLineSegment__x=x,
                    refs=[("ConductingEquipment.BaseVoltage", "_bv1")])
    for i in range(terminals):
        body += element("Terminal", f"_t{i}", ACDCTerminal__sequenceNumber=i + 1,
                        refs=[("Terminal.ConductingEquipment", "_line"),
                              ("Terminal.TopologicalNode", f"_n{i + 1}")])
    model = Model()
    add_document(model, "eq.xml", doc(body))
    return model


def rules_found(model):
    return {f.rule for f in checks.run_all(model)}


def test_reference_forms_are_normalised():
    assert ref_id("#_a") == "_a" and ref_id("urn:uuid:a") == "_a"


def test_clean_line_model_has_no_findings():
    assert checks.run_all(line_model()) == []


@pytest.mark.parametrize("kwargs,rule", [({"kv_b": 20}, "line_voltage_levels"),
                                         ({"x": -1.0}, "line_impedance"),
                                         ({"terminals": 1}, "terminal_count")])
def test_defects_are_found(kwargs, rule):
    assert rule in rules_found(line_model(**kwargs))


def test_profiles_merge_and_read_order_is_not_a_duplicate():
    model = Model()
    add_document(model, "ssh.xml", doc(element("EnergyConsumer", "_l", about=True,
                                               EnergyConsumer__p=5)))
    add_document(model, "eq.xml", doc(element("EnergyConsumer", "_l")))
    assert model.get("_l").num("EnergyConsumer.p") == 5 and not model.duplicates


def test_misspelled_class_is_reported_but_parent_class_is_allowed():
    model = Model()
    add_document(model, "eq.xml", doc(element("EquivalentInjection", "_i")
                                      + element("Breaker", "_b")))
    add_document(model, "ssh.xml", doc(element("EquivalentInjections", "_i", about=True)
                                       + element("Equipment", "_b", about=True)))
    assert [f.object_id for f in checks.class_mismatch(model)] == ["_i"]


def test_zero_star_branch_is_found_and_moved():
    net = pp.create_empty_network()
    buses = [pp.create_bus(net, kv) for kv in (400, 120, 30)]
    pp.create_transformer3w_from_parameters(
        net, *buses, vn_hv_kv=400, vn_mv_kv=120, vn_lv_kv=30, sn_hv_mva=350, sn_mv_mva=350,
        sn_lv_mva=50, vk_hv_percent=21, vk_mv_percent=7, vk_lv_percent=10, vkr_hv_percent=0.26,
        vkr_mv_percent=0.16, vkr_lv_percent=0.16, pfe_kw=0, i0_percent=0, name="T")
    assert repairs.star_impedances(net.trafo3w.iloc[0])["mv"] == pytest.approx(0, abs=1e-9)
    assert len(repairs.fix_zero_star_branch(net)) == 1
    assert repairs.fix_zero_star_branch(net) == []


def test_motor_sign_follows_ssh():
    net = pp.create_empty_network()
    bus = pp.create_bus(net, 10)
    pp.create_motor(net, bus, pn_mech_mw=5, cos_phi=0.9, loading_percent=-100, name="M")
    net.motor["origin_id"] = "_m"
    model = Model()
    add_document(model, "ssh.xml", doc(element("AsynchronousMachine", "_m", RotatingMachine__p=5)))
    repairs.fix_motor_sign(net, model)
    assert net.motor.loading_percent.iloc[0] == 100


def test_boundary_mismatch():
    def side(p):
        model = Model()
        add_document(model, "s.xml", doc(
            element("EquivalentInjection", f"_i{p}", EquivalentInjection__p=p,
                    EquivalentInjection__q=0)
            + element("Terminal", f"_t{p}", refs=[("Terminal.ConductingEquipment", f"_i{p}"),
                                                  ("Terminal.TopologicalNode", "_border")])))
        return model

    boundary = Model()
    add_document(boundary, "bd.xml", doc(element("TopologicalNode", "_border")))
    row = merge.boundary_table(side(-40), side(37), boundary)[0]
    assert row["mismatch_mva"] == pytest.approx(3)


def test_written_sv_file_reads_back(tmp_path):
    net = pp.create_empty_network()
    a, b = pp.create_bus(net, 110), pp.create_bus(net, 110)
    pp.create_gen(net, a, p_mw=0, vm_pu=1.02, slack=True)
    pp.create_load(net, b, p_mw=20, q_mvar=5)
    pp.create_line_from_parameters(net, a, b, 10, 0.1, 0.4, 0, 1)
    net.bus["origin_id"] = ["_n1", "_n2"]
    net.gen["terminal"], net.load["terminal"] = "_tg", "_tl"
    pp.runpp(net)
    path = tmp_path / "sv.xml"
    counts = export.write_sv(net, path, ["_dep"], "2030-01-01T00:00:00", "urn:test")
    model = load(path)
    assert counts == {"SvVoltage": 2, "SvPowerFlow": 2}
    assert abs(checks.voltages(model)["_n1"]) == pytest.approx(1.02 * 110, abs=1e-4)
    assert model.headers[0].dependencies == ["_dep"]
