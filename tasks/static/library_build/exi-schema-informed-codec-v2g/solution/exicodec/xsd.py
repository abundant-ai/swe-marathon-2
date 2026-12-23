"""A small XML Schema 1.0 component model: what EXI grammars need, read from schema documents.

Covers import and include, global and local element and attribute declarations, named and
anonymous types, simple and complex content by extension and restriction, model groups, attribute
groups, wildcards, substitution groups, list and union, and the facets EXI uses.
"""

import os
import xml.parsers.expat

from .bits import EXIError
from .strtab import XSD_NS

UNBOUNDED = None


class Node:
    __slots__ = ("attrs", "children", "doc", "nsmap", "tag")

    def __init__(self, tag, attrs, nsmap, doc):
        self.tag = tag
        self.attrs = attrs
        self.children = []
        self.nsmap = nsmap
        self.doc = doc

    def kids(self, local=None):
        for c in self.children:
            if (
                c.tag[0] == XSD_NS
                and c.tag[1] != "annotation"
                and (local is None or c.tag[1] == local)
            ):
                yield c

    def get(self, name, default=None):
        return self.attrs.get(name, default)

    def qname(self, value):
        value = value.strip()
        if ":" in value:
            p, local = value.split(":", 1)
        else:
            p, local = "", value
        if p not in self.nsmap:
            if p == "":
                # a document with no target namespace included into one with a target
                # namespace takes that namespace for its unqualified references (chameleon)
                if self.doc is not None and self.doc.get("chameleon"):
                    return (self.doc["tns"], local)
                return ("", local)
            raise EXIError("unbound prefix in schema: " + p)
        uri = self.nsmap[p]
        if uri == "" and p == "" and self.doc is not None and self.doc.get("chameleon"):
            return (self.doc["tns"], local)
        return (uri, local)


def parse_tree(path, doc, data=None):
    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    stack = []
    root = []
    pending = {}

    def start_ns(prefix, uri):
        pending[prefix or ""] = uri or ""

    def start(name, attrs):
        parent_map = (
            stack[-1].nsmap
            if stack
            else {"xml": "http://www.w3.org/XML/1998/namespace"}
        )
        nsmap = dict(parent_map)
        nsmap.update(pending)
        pending.clear()
        if " " in name:
            uri, local = name.split(" ", 1)
        else:
            uri, local = "", name
        a = {}
        for k, v in attrs.items():
            if " " in k:
                continue
            a[k] = v
        n = Node((uri, local), a, nsmap, doc)
        if stack:
            stack[-1].children.append(n)
        else:
            root.append(n)
        stack.append(n)

    def end(name):
        stack.pop()

    parser.StartNamespaceDeclHandler = start_ns
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    if data is not None:
        parser.Parse(data, True)
    else:
        with open(path, "rb") as f:
            parser.ParseFile(f)
    return root[0]


# ---------------------------------------------------------------------------------------------
# Components


class Wildcard:
    def __init__(self, constraint, process="strict", order=None):
        self.constraint = constraint  # ("any",) | ("not", ns) | ("set", frozenset)
        self.process = process
        self.order = order  # namespaces as listed in the schema, for element wildcards

    def allows(self, ns):
        c = self.constraint
        if c[0] == "any":
            return True
        if c[0] == "not":
            return ns is not None and ns != "" and ns != c[1]
        return ns in c[1] or (ns == "" and None in c[1])

    def uris(self):
        if self.constraint[0] == "set":
            return sorted("" if u is None else u for u in self.constraint[1])
        return []

    def listed_uris(self):
        """Namespaces in the order the wildcard lists them (duplicates dropped)."""
        if self.constraint[0] != "set":
            return []
        if self.order is None:
            return self.uris()
        out = []
        for u in self.order:
            u = "" if u is None else u
            if u not in out:
                out.append(u)
        return out


def wildcard_union(a, b):
    ca, cb = a.constraint, b.constraint
    if ca == cb:
        return ca
    if ca[0] == "any" or cb[0] == "any":
        return ("any",)
    if ca[0] == "set" and cb[0] == "set":
        return ("set", ca[1] | cb[1])
    if ca[0] == "not" and cb[0] == "not":
        return ("not", None)
    neg, s = (ca, cb[1]) if ca[0] == "not" else (cb, ca[1])
    if neg[1] is not None:
        if neg[1] in s and None in s:
            return ("any",)
        if neg[1] in s:
            return ("not", None)
        if None in s:
            raise EXIError("attribute wildcard union is not expressible")
        return neg
    return ("any",) if None in s else ("not", None)


def wildcard_intersection(a, b):
    ca, cb = a.constraint, b.constraint
    if ca == cb:
        return ca
    if ca[0] == "any":
        return cb
    if cb[0] == "any":
        return ca
    if ca[0] == "set" and cb[0] == "set":
        return ("set", ca[1] & cb[1])
    if ca[0] == "not" and cb[0] == "not":
        if ca[1] is None:
            return cb
        if cb[1] is None:
            return ca
        raise EXIError("attribute wildcard intersection is not expressible")
    neg, s = (ca, cb[1]) if ca[0] == "not" else (cb, ca[1])
    return ("set", frozenset(x for x in s if x != neg[1] and x is not None))


class Particle:
    __slots__ = ("max", "min", "term")

    def __init__(self, mn, mx, term):
        self.min = mn
        self.max = mx
        self.term = term


class ModelGroup:
    __slots__ = ("compositor", "particles")

    def __init__(self, compositor, particles):
        self.compositor = compositor
        self.particles = particles


class ElementDecl:
    def __init__(self, name, ns, is_global):
        self.name = name
        self.ns = ns
        self.is_global = is_global
        self.type = None
        self.nillable = False
        self.abstract = False
        self.subst_head = None
        self.subst_members = []  # direct members

    @property
    def qname(self):
        return (self.ns, self.name)


class AttributeDecl:
    def __init__(self, name, ns, is_global):
        self.name = name
        self.ns = ns
        self.is_global = is_global
        self.type = None

    @property
    def qname(self):
        return (self.ns, self.name)


class AttributeUse:
    __slots__ = ("decl", "required")

    def __init__(self, decl, required):
        self.decl = decl
        self.required = required


class SimpleType:
    is_simple = True

    def __init__(self, name=None, ns=None):
        self.name = name
        self.ns = ns
        self.base = None
        self.variety = "atomic"
        self.item = None
        self.members = []
        self.builtin = False
        self.enumeration = None  # list of lexical values defined at this level
        self.patterns = None  # list of patterns defined at this level
        self.min_incl = None
        self.max_incl = None
        self.min_excl = None
        self.max_excl = None
        self.whitespace = None
        self.facet_owner = None

    @property
    def qname(self):
        return None if self.name is None else (self.ns, self.name)

    def ancestors(self):
        t = self
        while t is not None:
            yield t
            t = t.base


class ComplexType:
    is_simple = False

    def __init__(self, name=None, ns=None):
        self.name = name
        self.ns = ns
        self.base = None
        self.derivation = "restriction"
        self.abstract = False
        self.attribute_uses = []
        self.attribute_wildcard = None
        self.content = "empty"  # "empty" | SimpleType | Particle
        self.mixed = False
        self.builtin = False
        self.resolved = False
        self.node = None

    @property
    def qname(self):
        return None if self.name is None else (self.ns, self.name)


# ---------------------------------------------------------------------------------------------
# Built-in datatypes


def _builtin_simple_types():
    t = {}

    def mk(name, base, **facets):
        st = SimpleType(name, XSD_NS)
        st.builtin = True
        st.base = t[base] if base else None
        for k, v in facets.items():
            setattr(st, k, v)
        t[name] = st
        return st

    mk("anySimpleType", None)
    for p in (
        "string",
        "boolean",
        "decimal",
        "float",
        "double",
        "duration",
        "dateTime",
        "time",
        "date",
        "gYearMonth",
        "gYear",
        "gMonthDay",
        "gDay",
        "gMonth",
        "hexBinary",
        "base64Binary",
        "anyURI",
        "QName",
        "NOTATION",
    ):
        mk(p, "anySimpleType")
    mk("normalizedString", "string")
    mk("token", "normalizedString")
    mk("language", "token")
    mk("NMTOKEN", "token")
    mk("Name", "token")
    mk("NCName", "Name")
    mk("ID", "NCName")
    mk("IDREF", "NCName")
    mk("ENTITY", "NCName")
    mk("integer", "decimal")
    mk("nonPositiveInteger", "integer", max_incl=0)
    mk("negativeInteger", "nonPositiveInteger", max_incl=-1)
    mk("long", "integer", min_incl=-(2**63), max_incl=2**63 - 1)
    mk("int", "long", min_incl=-(2**31), max_incl=2**31 - 1)
    mk("short", "int", min_incl=-(2**15), max_incl=2**15 - 1)
    mk("byte", "short", min_incl=-128, max_incl=127)
    mk("nonNegativeInteger", "integer", min_incl=0)
    mk("unsignedLong", "nonNegativeInteger", max_incl=2**64 - 1)
    mk("unsignedInt", "unsignedLong", max_incl=2**32 - 1)
    mk("unsignedShort", "unsignedInt", max_incl=65535)
    mk("unsignedByte", "unsignedShort", max_incl=255)
    mk("positiveInteger", "nonNegativeInteger", min_incl=1)
    for name, item in (
        ("NMTOKENS", "NMTOKEN"),
        ("IDREFS", "IDREF"),
        ("ENTITIES", "ENTITY"),
    ):
        st = SimpleType(name, XSD_NS)
        st.builtin = True
        st.base = t["anySimpleType"]
        st.variety = "list"
        st.item = t[item]
        t[name] = st
    return t


BUILTIN_RANGE_NAMES = None


class SchemaSet:
    """Every component declared by a list of schema documents and what they import or include."""

    def __init__(self, paths, inline=()):
        self.simple = {}
        self.complex = {}
        self.elements = {}
        self.attributes = {}
        self.groups = {}
        self.attr_groups = {}
        self.target_namespaces = set()
        self.wildcard_uris = set()
        self.all_elements = []  # every element declaration (global and local) in document order
        self.all_attributes = []
        self.named_types = []
        self.loaded = set()
        self.docs = []
        self._anon_complex = []
        self._group_cache = {}
        self._attr_group_cache = {}
        self._with_subtypes = None
        for name, st in _builtin_simple_types().items():
            self.simple[(XSD_NS, name)] = st
        any_type = ComplexType("anyType", XSD_NS)
        any_type.builtin = True
        any_type.resolved = True
        any_type.mixed = True
        any_type.attribute_wildcard = Wildcard(("any",), "lax")
        any_type.content = Particle(
            1,
            1,
            ModelGroup("sequence", [Particle(0, UNBOUNDED, Wildcard(("any",), "lax"))]),
        )
        self.complex[(XSD_NS, "anyType")] = any_type
        self.any_type = any_type
        self.inline = dict(inline)
        for name, _data in inline:
            self._load(name, None)
        for p in paths:
            self._load(os.path.abspath(p), None)
        self._index_docs()
        self._resolve_all()

    # -- loading ----------------------------------------------------------------------------
    def _load(self, path, chameleon_ns):
        key = (path, chameleon_ns)
        if key in self.loaded:
            return
        self.loaded.add(key)
        if path in self.inline:
            root = parse_tree(path, None, self.inline[path])
        elif not os.path.exists(path):
            raise EXIError("schema document not found: " + path)
        else:
            root = parse_tree(path, None)
        if root.tag != (XSD_NS, "schema"):
            raise EXIError("not a schema document: " + path)
        tns = root.get("targetNamespace")
        chameleon = tns is None and bool(chameleon_ns)
        if tns is None:
            tns = chameleon_ns if chameleon_ns is not None else ""
        doc = {
            "chameleon": chameleon,
            "path": path,
            "root": root,
            "tns": tns,
            "efd": root.get("elementFormDefault", "unqualified") == "qualified",
            "afd": root.get("attributeFormDefault", "unqualified") == "qualified",
        }
        self._set_doc(root, doc)
        self.docs.append(doc)
        if tns:
            self.target_namespaces.add(tns)
        base = os.path.dirname(path)
        for child in root.kids():
            loc = child.get("schemaLocation")
            if child.tag[1] == "import" and loc:
                self._load(os.path.abspath(os.path.join(base, loc)), None)
            elif child.tag[1] == "include" and loc:
                self._load(os.path.abspath(os.path.join(base, loc)), tns)
            elif child.tag[1] == "redefine":
                raise EXIError("xs:redefine is not supported")

    def _set_doc(self, node, doc):
        node.doc = doc
        for c in node.children:
            self._set_doc(c, doc)

    def _index_docs(self):
        for doc in self.docs:
            tns = doc["tns"]
            for c in doc["root"].kids():
                kind = c.tag[1]
                name = c.get("name")
                if kind == "element":
                    self.elements[(tns, name)] = c
                elif kind == "attribute":
                    self.attributes[(tns, name)] = c
                elif kind == "complexType":
                    self.complex.setdefault((tns, name), c)
                elif kind == "simpleType":
                    self.simple.setdefault((tns, name), c)
                elif kind == "group":
                    self.groups[(tns, name)] = c
                elif kind == "attributeGroup":
                    self.attr_groups[(tns, name)] = c

    # -- resolution -------------------------------------------------------------------------
    def _resolve_all(self):
        for q in list(self.simple):
            self.simple_type(q)
        for q in list(self.complex):
            self.complex_type(q)
        for q in list(self.attributes):
            self.global_attribute(q)
        for q in list(self.elements):
            self.global_element(q)
        for q, e in list(self.elements.items()):
            node = getattr(e, "_node", None)
            if node is not None and node.get("substitutionGroup"):
                head = self.global_element(node.qname(node.get("substitutionGroup")))
                e.subst_head = head
                head.subst_members.append(e)
        changed = True
        while changed:
            changed = False
            for q, t in list(self.complex.items()):
                if isinstance(t, ComplexType) and not t.resolved:
                    self._finish_complex(t)
                    changed = True
        for t in self._anon_complex:
            if not t.resolved:
                self._finish_complex(t)
        for t in list(self.simple.values()):
            if isinstance(t, SimpleType) and t.name is not None and not t.builtin:
                self.named_types.append(t)
        for t in list(self.complex.values()):
            if isinstance(t, ComplexType) and t.name is not None and not t.builtin:
                self.named_types.append(t)

    def type_by_qname(self, q):
        if q in self.simple:
            return self.simple_type(q)
        if q in self.complex:
            return self.complex_type(q)
        raise EXIError("unknown type {{{}}}{}".format(*q))

    def simple_type(self, q):
        v = self.simple[q]
        if isinstance(v, Node):
            st = SimpleType(q[1], q[0])
            self.simple[q] = st
            self._build_simple(st, v)
            return st
        return v

    def complex_type(self, q):
        v = self.complex[q]
        if isinstance(v, Node):
            ct = ComplexType(q[1], q[0])
            ct.node = v
            self.complex[q] = ct
            ct.abstract = v.get("abstract", "false") in ("true", "1")
            self._derive_head(ct, v)
            return ct
        return v

    def _build_simple(self, st, node):
        for c in node.kids():
            kind = c.tag[1]
            if kind == "restriction":
                if c.get("base"):
                    st.base = self.simple_type_ref(c, c.get("base"))
                else:
                    inner = next(c.kids("simpleType"))
                    st.base = self.anon_simple(inner)
                self._apply_facets(st, c)
                if st.base.variety == "list":
                    st.variety = "list"
                    st.item = st.base.item
                elif st.base.variety == "union":
                    st.variety = "union"
                    st.members = st.base.members
            elif kind == "list":
                st.variety = "list"
                st.base = self.simple[(XSD_NS, "anySimpleType")]
                if c.get("itemType"):
                    st.item = self.simple_type_ref(c, c.get("itemType"))
                else:
                    st.item = self.anon_simple(next(c.kids("simpleType")))
            elif kind == "union":
                st.variety = "union"
                st.base = self.simple[(XSD_NS, "anySimpleType")]
                for m in (c.get("memberTypes") or "").split():
                    st.members.append(self.simple_type_ref(c, m))
                for inner in c.kids("simpleType"):
                    st.members.append(self.anon_simple(inner))

    def simple_type_ref(self, node, value):
        q = node.qname(value)
        if q not in self.simple:
            raise EXIError("unknown simple type {{{}}}{}".format(*q))
        return self.simple_type(q)

    def anon_simple(self, node):
        st = SimpleType()
        self._build_simple(st, node)
        return st

    def _apply_facets(self, st, node):
        for f in node.kids():
            kind = f.tag[1]
            v = f.get("value")
            if kind == "enumeration":
                if st.enumeration is None:
                    st.enumeration = []
                st.enumeration.append((v, f.nsmap))
            elif kind == "pattern":
                if st.patterns is None:
                    st.patterns = []
                st.patterns.append(v)
            elif kind == "minInclusive":
                st.min_incl = v
            elif kind == "maxInclusive":
                st.max_incl = v
            elif kind == "minExclusive":
                st.min_excl = v
            elif kind == "maxExclusive":
                st.max_excl = v
            elif kind == "whiteSpace":
                st.whitespace = v

    # -- complex types ------------------------------------------------------------------------
    def anon_complex(self, node):
        ct = ComplexType()
        ct.node = node
        ct.abstract = False
        self._derive_head(ct, node)
        self._anon_complex.append(ct)
        return ct

    def _derive_head(self, ct, node):
        ct.base = self.any_type
        ct.derivation = "restriction"
        for c in node.kids():
            if c.tag[1] in ("simpleContent", "complexContent"):
                d = next(c.kids())
                ct.derivation = d.tag[1]
                ct.base = self.type_by_qname(d.qname(d.get("base")))
                break

    def _finish_complex(self, ct):
        if ct.resolved:
            return
        ct.resolved = True
        node = ct.node
        base = ct.base
        if isinstance(base, ComplexType) and not base.resolved:
            self._finish_complex(base)
        tns = node.doc["tns"]
        mixed_ct = node.get("mixed", "false") in ("true", "1")
        content_holder = node
        simple_content = None
        for c in node.kids():
            if c.tag[1] == "simpleContent":
                simple_content = next(c.kids())
            elif c.tag[1] == "complexContent":
                d = next(c.kids())
                content_holder = d
                if c.get("mixed") is not None:
                    mixed_ct = c.get("mixed") in ("true", "1")
        holder = simple_content if simple_content is not None else content_holder
        own_uses, own_wild = self._attributes_of(holder, tns)
        # attribute uses
        if ct.derivation == "extension" and isinstance(base, ComplexType):
            uses = list(base.attribute_uses)
            names = {u.decl.qname for u in uses}
            for u in own_uses:
                if u is not None and u.decl.qname not in names:
                    uses.append(u)
        elif ct.derivation == "restriction" and isinstance(base, ComplexType):
            own = {}
            prohibited = set()
            for u in own_uses:
                if isinstance(u, tuple):
                    prohibited.add(u[1])
                else:
                    own[u.decl.qname] = u
            uses = [
                u
                for u in base.attribute_uses
                if u.decl.qname not in own and u.decl.qname not in prohibited
            ]
            uses += list(own.values())
        else:
            uses = [u for u in own_uses if not isinstance(u, tuple)]
        ct.attribute_uses = [u for u in uses if not isinstance(u, tuple)]
        # attribute wildcard
        if ct.derivation == "extension" and isinstance(base, ComplexType):
            bw = base.attribute_wildcard
            if own_wild is None:
                ct.attribute_wildcard = bw
            elif bw is None:
                ct.attribute_wildcard = own_wild
            else:
                ct.attribute_wildcard = Wildcard(
                    wildcard_union(own_wild, bw), own_wild.process
                )
        else:
            ct.attribute_wildcard = own_wild
        if ct.attribute_wildcard is not None:
            for u in ct.attribute_wildcard.uris():
                self.wildcard_uris.add(u)
        # content type
        if simple_content is not None:
            ct.mixed = False
            if isinstance(base, ComplexType):
                bst = base.content if isinstance(base.content, SimpleType) else None
                if bst is None:
                    raise EXIError(
                        "simple content derived from a type without simple content"
                    )
            else:
                bst = base
            if simple_content.tag[1] == "restriction":
                inner = list(simple_content.kids("simpleType"))
                st = SimpleType()
                st.base = self.anon_simple(inner[0]) if inner else bst
                self._apply_facets(st, simple_content)
                if st.base.variety != "atomic":
                    st.variety = st.base.variety
                    st.item = st.base.item
                    st.members = st.base.members
                ct.content = st
            else:
                ct.content = bst
            return
        particle_node = None
        for c in content_holder.kids():
            if c.tag[1] in ("group", "all", "choice", "sequence"):
                particle_node = c
                break
        explicit = None
        if particle_node is not None:
            kind = particle_node.tag[1]
            nkids = len(list(particle_node.kids()))
            mx = particle_node.get("maxOccurs", "1")
            mn = particle_node.get("minOccurs", "1")
            empty = (
                (kind in ("all", "sequence") and nkids == 0)
                or (kind == "choice" and nkids == 0 and mn == "0")
                or mx == "0"
            )
            if not empty:
                explicit = self._particle(particle_node, tns, top=True)
        ct.mixed = mixed_ct
        if ct.derivation == "extension" and isinstance(base, ComplexType):
            if explicit is None:
                ct.content = base.content
                ct.mixed = base.mixed if base.content != "empty" else mixed_ct
            elif base.content == "empty" or isinstance(base.content, SimpleType):
                ct.content = explicit
            else:
                ct.content = Particle(
                    1, 1, ModelGroup("sequence", [base.content, explicit])
                )
        else:
            ct.content = explicit if explicit is not None else "empty"
            if explicit is None and mixed_ct:
                ct.content = Particle(1, 1, ModelGroup("sequence", []))

    def _attributes_of(self, holder, tns):
        uses = []
        wild = None
        group_wilds = []
        for c in holder.kids():
            kind = c.tag[1]
            if kind == "attribute":
                u = self._attribute_use(c, tns)
                if u is not None:
                    uses.append(u)
            elif kind == "attributeGroup":
                g_uses, g_wild = self.attribute_group(c.qname(c.get("ref")))
                uses.extend(g_uses)
                if g_wild is not None:
                    group_wilds.append(g_wild)
            elif kind == "anyAttribute":
                wild = self._wildcard(c, tns)
        if wild is not None:
            for gw in group_wilds:
                wild = Wildcard(wildcard_intersection(wild, gw), wild.process)
        elif group_wilds:
            wild = group_wilds[0]
            for gw in group_wilds[1:]:
                wild = Wildcard(wildcard_intersection(wild, gw), wild.process)
        return uses, wild

    def attribute_group(self, q):
        if q in self._attr_group_cache:
            return self._attr_group_cache[q]
        node = self.attr_groups[q]
        self._attr_group_cache[q] = ([], None)
        res = self._attributes_of(node, node.doc["tns"])
        self._attr_group_cache[q] = res
        return res

    def _attribute_use(self, node, tns):
        use = node.get("use", "optional")
        if node.get("ref"):
            q = node.qname(node.get("ref"))
            decl = self.global_attribute(q)
        else:
            qualified = node.get("form")
            if qualified is None:
                qualified = node.doc["afd"]
            else:
                qualified = qualified == "qualified"
            decl = AttributeDecl(node.get("name"), tns if qualified else "", False)
            decl.type = self._attr_type(node)
            self.all_attributes.append(decl)
        if use == "prohibited":
            return ("prohibited", decl.qname)
        return AttributeUse(decl, use == "required")

    def _attr_type(self, node):
        if node.get("type"):
            return self.simple_type_ref(node, node.get("type"))
        inner = list(node.kids("simpleType"))
        if inner:
            return self.anon_simple(inner[0])
        return self.simple[(XSD_NS, "anySimpleType")]

    def global_attribute(self, q):
        v = self.attributes.get(q)
        if v is None:
            raise EXIError("unknown attribute {{{}}}{}".format(*q))
        if isinstance(v, Node):
            decl = AttributeDecl(q[1], q[0], True)
            self.attributes[q] = decl
            decl.type = self._attr_type(v)
            self.all_attributes.append(decl)
            return decl
        return v

    def global_element(self, q):
        v = self.elements.get(q)
        if v is None:
            raise EXIError("unknown element {{{}}}{}".format(*q))
        if isinstance(v, Node):
            decl = ElementDecl(q[1], q[0], True)
            decl._node = v
            self.elements[q] = decl
            self.all_elements.append(decl)
            self._element_props(decl, v)
            return decl
        return v

    def _element_props(self, decl, node):
        decl.nillable = node.get("nillable", "false") in ("true", "1")
        decl.abstract = node.get("abstract", "false") in ("true", "1")
        if node.get("type"):
            decl.type = self.type_by_qname(node.qname(node.get("type")))
        else:
            inner = list(node.kids("complexType")) + list(node.kids("simpleType"))
            if inner:
                if inner[0].tag[1] == "complexType":
                    decl.type = self.anon_complex(inner[0])
                else:
                    decl.type = self.anon_simple(inner[0])
            elif node.get("substitutionGroup") and decl.is_global:
                head = self.global_element(node.qname(node.get("substitutionGroup")))
                decl.type = head.type
            else:
                decl.type = self.any_type

    def _occurs(self, node):
        mn = int(node.get("minOccurs", "1"))
        mx = node.get("maxOccurs", "1")
        mx = UNBOUNDED if mx == "unbounded" else int(mx)
        return mn, mx

    def _particle(self, node, tns, top=False):
        kind = node.tag[1]
        mn, mx = self._occurs(node)
        if mx == 0:
            return None
        if kind == "element":
            if node.get("ref"):
                term = self.global_element(node.qname(node.get("ref")))
            else:
                qualified = node.get("form")
                if qualified is None:
                    qualified = node.doc["efd"]
                else:
                    qualified = qualified == "qualified"
                term = ElementDecl(node.get("name"), tns if qualified else "", False)
                self.all_elements.append(term)
                self._element_props(term, node)
            return Particle(mn, mx, term)
        if kind == "any":
            w = self._wildcard(node, tns)
            for u in w.uris():
                self.wildcard_uris.add(u)
            return Particle(mn, mx, w)
        if kind == "group":
            q = node.qname(node.get("ref"))
            mg = self._group_cache.get(q)
            if mg is None:
                gnode = self.groups[q]
                inner = next(gnode.kids())
                mg = self._model_group(inner, gnode.doc["tns"])
                self._group_cache[q] = mg
            return Particle(mn, mx, mg)
        mg = self._model_group(node, tns)
        return Particle(mn, mx, mg)

    def _model_group(self, node, tns):
        parts = []
        for c in node.kids():
            if c.tag[1] in ("element", "any", "group", "choice", "sequence", "all"):
                p = self._particle(c, tns)
                if p is not None:
                    parts.append(p)
        return ModelGroup(node.tag[1], parts)

    def _wildcard(self, node, tns):
        ns = node.get("namespace", "##any").split()
        pc = node.get("processContents", "strict")
        if ns == ["##any"]:
            return Wildcard(("any",), pc)
        if ns == ["##other"]:
            return Wildcard(("not", tns if tns else None), pc)
        s = set()
        order = []
        for u in ns:
            if u == "##targetNamespace":
                v = tns if tns else None
            elif u == "##local":
                v = None
            else:
                v = u
            s.add(v)
            order.append(v)
        return Wildcard(("set", frozenset(s)), pc, order)

    # -- queries ------------------------------------------------------------------------------
    def substitution_set(self, decl):
        out = []
        seen = set()

        def walk(e):
            if id(e) in seen:
                return
            seen.add(id(e))
            out.append(e)
            for m in e.subst_members:
                walk(m)

        walk(decl)
        return out

    def derives_from(self, t, base):
        while t is not None:
            if t is base:
                return True
            nxt = t.base
            if nxt is t:
                break
            t = nxt
        return False

    def all_named_types(self):
        out = [t for t in self.simple.values() if isinstance(t, SimpleType) and t.name]
        out += [
            t for t in self.complex.values() if isinstance(t, ComplexType) and t.name
        ]
        return out

    def base_of(self, t):
        if t is self.any_type:
            return None
        if t.base is None:
            return self.any_type
        return t.base

    def has_named_subtypes(self, t):
        if self._with_subtypes is None:
            marked = set()
            for other in self.all_named_types():
                b = self.base_of(other)
                while b is not None:
                    marked.add(id(b))
                    b = self.base_of(b)
            self._with_subtypes = marked
        return id(t) in self._with_subtypes
