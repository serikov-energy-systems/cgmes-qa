"""Put one defect into a loaded model and see whether the expected rule reports it.

The defects and the rules were written by the same person, so this is a
sensitivity test of the rules, not an independent validation.
"""
from __future__ import annotations

import copy
import random

from . import checks
from .model import Model

LOADS = ("EnergyConsumer", "ConformLoad", "NonConformLoad")


def _pick(objects, rng):
    objects = sorted(objects, key=lambda o: o.id)
    return rng.choice(objects) if objects else None


def drop_load_p(m, rng):
    obj = _pick([o for o in m.of(*LOADS) if "EnergyConsumer.p" in o.attrs], rng)
    if obj:
        del obj.attrs["EnergyConsumer.p"]
        return obj.id


def dangling_base_voltage(m, rng):
    obj = _pick(m.of("VoltageLevel"), rng)
    if obj:
        obj.refs["VoltageLevel.BaseVoltage"] = ["_missing"]
        return obj.id


def terminal_without_node(m, rng):
    obj = _pick([t for t in m.of("Terminal") if "Terminal.TopologicalNode" in t.refs
                 and "Terminal.ConnectivityNode" not in t.refs], rng)
    if obj:
        del obj.refs["Terminal.TopologicalNode"]
        return obj.id


def line_across_voltages(m, rng):
    line = _pick([x for x in m.of("ACLineSegment") if len(m.terminals(x.id)) == 2], rng)
    if not line:
        return None
    terminal = m.terminals(line.id)[0]
    own = checks._node_kv(m, terminal)
    candidates = []
    for node in m.of("TopologicalNode"):
        base = m.follow(node, "TopologicalNode.BaseVoltage")
        if base is not None and own and not 0.8 < base.num("BaseVoltage.nominalVoltage") / own < 1.25:
            candidates.append(node)
    other = _pick(candidates, rng)
    if other:
        terminal.refs["Terminal.TopologicalNode"] = [other.id]
        return line.id


def tap_out_of_range(m, rng):
    obj = _pick([o for o in m.objects.values()
                 if "TapChanger.step" in o.attrs and "TapChanger.highStep" in o.attrs], rng)
    if obj:
        obj.attrs["TapChanger.step"] = str(obj.num("TapChanger.highStep") + 5)
        return obj.id


def negative_reactance(m, rng):
    obj = _pick(m.of("ACLineSegment"), rng)
    if obj:
        obj.attrs["ACLineSegment.x"] = str(-(abs(obj.num("ACLineSegment.x", 1.0)) or 1.0))
        return obj.id


def bad_boolean(m, rng):
    obj = _pick([o for o in m.of("Terminal") if "ACDCTerminal.connected" in o.attrs], rng)
    if obj:
        obj.attrs["ACDCTerminal.connected"] = "yes"
        return obj.id


def load_set_point_changed(m, rng):
    solved = {f.ref("SvPowerFlow.Terminal") for f in m.of("SvPowerFlow")}
    voltages = checks.voltages(m)

    def energised(load):
        for t in m.terminals(load.id):
            node = checks.terminal_node(m, t)
            if t.id in solved and node is not None and abs(voltages.get(node.id, 1)) > 0:
                return True
        return False

    obj = _pick([o for o in m.of(*LOADS) if energised(o)], rng)
    if obj:
        obj.attrs["EnergyConsumer.p"] = str(obj.num("EnergyConsumer.p", 0.0) + 10.0)
        return obj.id


DEFECTS = {
    "load p missing": (drop_load_p, "required_attribute"),
    "base voltage reference broken": (dangling_base_voltage, "dangling_reference"),
    "terminal without node": (terminal_without_node, "terminal_topology"),
    "line end on wrong voltage": (line_across_voltages, "line_voltage_levels"),
    "tap position out of range": (tap_out_of_range, "tap_range"),
    "negative reactance": (negative_reactance, "line_impedance"),
    "invalid boolean": (bad_boolean, "value_domain"),
    "SSH load changed by 10 MW": (load_set_point_changed, "sv_ssh_consistency"),
}


def run(model: Model, trials: int = 20, seed: int = 1) -> list:
    rng = random.Random(seed)
    rules = {r.rule_name: r for r in checks.RULES}
    base = {name: {f.object_id for f in rules[name](model)} for _, name in DEFECTS.values()}
    rows = []
    for label, (mutate, rule_name) in DEFECTS.items():
        injected = detected = 0
        for _ in range(trials):
            model.invalidate()  # do not copy the lookup caches
            clone = copy.deepcopy(model)
            target = mutate(clone, rng)
            if target is None:
                break
            clone.invalidate()
            injected += 1
            new = {f.object_id for f in rules[rule_name](clone)} - base[rule_name]
            detected += target in new
        rows.append({"defect": label, "rule": rule_name, "injected": injected,
                     "detected": detected})
    return rows
