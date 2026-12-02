"""Read CGMES instance files (CIM/XML, RDF) into one object table.

Objects keep their attributes and references; profiles that add to the same
object (rdf:about) are merged. Works for CGMES 2.4.15 and 3.0 because only
the local names of classes and properties are used.
"""
from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
ENUM_MARKERS = ("CIM-schema", "CIM100", "CIM/", "SchemaExtension", "profile.eu", "cgmes")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ref_id(value: str) -> str:
    """Normalise '#_abc', 'urn:uuid:abc' and '_abc' to one form."""
    value = value.strip()
    if value.startswith("#"):
        return value[1:]
    if value.startswith("urn:uuid:"):
        return "_" + value[len("urn:uuid:"):]
    return value


@dataclass
class Obj:
    id: str
    cls: str | None = None
    attrs: dict = field(default_factory=dict)
    refs: dict = field(default_factory=lambda: defaultdict(list))
    files: list = field(default_factory=list)
    defined_in: str | None = None  # file that declared it with rdf:ID

    def ref(self, name: str) -> str | None:
        values = self.refs.get(name)
        return values[0] if values else None

    def num(self, name: str, default: float | None = None) -> float | None:
        try:
            return float(self.attrs[name])
        except (KeyError, ValueError):
            return default


@dataclass
class Header:
    file: str
    id: str
    profiles: list
    dependencies: list
    mas: str | None
    scenario_time: str | None


@dataclass
class Model:
    objects: dict = field(default_factory=dict)
    headers: list = field(default_factory=list)
    enums: dict = field(default_factory=dict)
    duplicates: list = field(default_factory=list)  # rdf:ID defined twice
    bad_refs: list = field(default_factory=list)    # rdf:resource without '#'
    class_conflicts: list = field(default_factory=list)  # (id, class, other class, file)
    about_classes: list = field(default_factory=list)
    namespaces: dict = field(default_factory=dict)  # property -> {namespace: object id}
    _by_class: dict | None = None
    _reverse: dict | None = None

    def of(self, *classes: str) -> list:
        if self._by_class is None:
            self._by_class = defaultdict(list)
            for obj in self.objects.values():
                self._by_class[obj.cls].append(obj)
        return [o for c in classes for o in self._by_class.get(c, [])]

    def get(self, oid: str | None) -> Obj | None:
        return self.objects.get(oid) if oid else None

    def follow(self, obj: Obj | None, name: str) -> Obj | None:
        return self.get(obj.ref(name)) if obj is not None else None

    def referrers(self, oid: str, prop: str) -> list:
        if self._reverse is None:
            self._reverse = defaultdict(list)
            for obj in self.objects.values():
                for p, targets in obj.refs.items():
                    for t in targets:
                        self._reverse[(t, p)].append(obj)
        return self._reverse.get((oid, prop), [])

    def terminals(self, equipment_id: str) -> list:
        """Terminals of an equipment, ordered by sequence number."""
        found = self.referrers(equipment_id, "Terminal.ConductingEquipment")
        return sorted(found, key=lambda t: t.num("ACDCTerminal.sequenceNumber",
                                                 t.num("Terminal.sequenceNumber", 1)))

    def invalidate(self) -> None:
        self._by_class = self._reverse = None


def iter_documents(path: Path):
    """Yield (name, bytes) for XML files in a file, directory or nested zip."""
    path = Path(path)
    if path.is_dir():
        for child in sorted(path.rglob("*")):
            if child.suffix.lower() in (".xml", ".zip"):
                yield from iter_documents(child)
    elif path.suffix.lower() == ".zip":
        yield from _iter_zip(path.name, path.read_bytes())
    else:
        yield path.name, path.read_bytes()


def _iter_zip(name: str, data: bytes):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in sorted(archive.namelist()):
            if member.lower().endswith(".zip"):
                yield from _iter_zip(member, archive.read(member))
            elif member.lower().endswith(".xml"):
                yield member, archive.read(member)


def add_document(model: Model, name: str, data: bytes) -> None:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(data, parser)
    for element in root:
        if not isinstance(element.tag, str):
            continue
        cls = local(element.tag)
        rdf_id = element.get(RDF + "ID")
        about = element.get(RDF + "about")
        oid = rdf_id if rdf_id is not None else ref_id(about or "")
        if cls == "FullModel":
            model.headers.append(_header(name, oid, element))
            continue
        obj = model.objects.get(oid)
        if obj is None:
            obj = model.objects[oid] = Obj(oid)
        if rdf_id is not None:
            if obj.defined_in is not None and obj.defined_in != name:
                model.duplicates.append((oid, obj.defined_in, name))
            obj.defined_in = name
            obj.cls = cls
        elif obj.cls is None and cls != "Description":
            obj.cls = cls
        obj.files.append(name)
        if rdf_id is None and cls != "Description":
            model.about_classes.append((oid, cls, name))
        for child in element:
            if not isinstance(child.tag, str):
                continue
            prop = local(child.tag)
            namespace = child.tag.partition("}")[0].lstrip("{")
            model.namespaces.setdefault(prop, {}).setdefault(namespace, oid)
            resource = child.get(RDF + "resource")
            if resource is None:
                obj.attrs[prop] = (child.text or "").strip()
            elif "#" in resource and not resource.startswith("#"):
                model.enums[(oid, prop)] = resource.rsplit("#", 1)[1]
                obj.attrs[prop] = resource.rsplit("#", 1)[1].rsplit(".", 1)[-1]
            else:
                if not resource.startswith(("#", "urn:")):
                    model.bad_refs.append((oid, prop, resource, name))
                target = ref_id(resource)
                if target not in obj.refs[prop]:
                    obj.refs[prop].append(target)
    model.invalidate()


def _header(name: str, oid: str, element) -> Header:
    profiles, deps, mas, time = [], [], None, None
    for child in element:
        if not isinstance(child.tag, str):
            continue
        prop = local(child.tag)
        if prop == "Model.profile":
            profiles.append((child.text or "").strip())
        elif prop == "Model.DependentOn":
            deps.append(ref_id(child.get(RDF + "resource", "")))
        elif prop == "Model.modelingAuthoritySet":
            mas = (child.text or "").strip()
        elif prop == "Model.scenarioTime":
            time = (child.text or "").strip()
    return Header(name, oid, profiles, deps, mas, time)


def load(*paths) -> Model:
    model = Model()
    for path in paths:
        for name, data in iter_documents(path):
            add_document(model, name, data)
    return model
