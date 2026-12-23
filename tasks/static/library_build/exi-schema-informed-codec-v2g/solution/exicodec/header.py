"""The EXI header (EXI 1.0 section 5), including the EXI options document."""

from .bits import EXIError, Reader, Writer
from .strtab import XSD_NS, XSI_NS
from .xsd import SchemaSet

EXI_NS = "http://www.w3.org/2009/exi"

OPTIONS_SCHEMA = """<xsd:schema targetNamespace="http://www.w3.org/2009/exi"
  xmlns:xsd="http://www.w3.org/2001/XMLSchema" elementFormDefault="qualified">
 <xsd:element name="header"><xsd:complexType><xsd:sequence>
  <xsd:element name="lesscommon" minOccurs="0"><xsd:complexType><xsd:sequence>
   <xsd:element name="uncommon" minOccurs="0"><xsd:complexType><xsd:sequence>
    <xsd:any namespace="##other" minOccurs="0" maxOccurs="unbounded" processContents="skip"/>
    <xsd:element name="alignment" minOccurs="0"><xsd:complexType><xsd:choice>
     <xsd:element name="byte"><xsd:complexType/></xsd:element>
     <xsd:element name="pre-compress"><xsd:complexType/></xsd:element>
    </xsd:choice></xsd:complexType></xsd:element>
    <xsd:element name="selfContained" minOccurs="0"><xsd:complexType/></xsd:element>
    <xsd:element name="valueMaxLength" minOccurs="0"><xsd:simpleType>
     <xsd:restriction base="xsd:unsignedInt"/></xsd:simpleType></xsd:element>
    <xsd:element name="valuePartitionCapacity" minOccurs="0"><xsd:simpleType>
     <xsd:restriction base="xsd:unsignedInt"/></xsd:simpleType></xsd:element>
    <xsd:element name="datatypeRepresentationMap" minOccurs="0" maxOccurs="unbounded">
     <xsd:complexType><xsd:sequence>
      <xsd:any namespace="##other" processContents="skip"/>
      <xsd:any processContents="skip"/>
     </xsd:sequence></xsd:complexType></xsd:element>
   </xsd:sequence></xsd:complexType></xsd:element>
   <xsd:element name="preserve" minOccurs="0"><xsd:complexType><xsd:sequence>
    <xsd:element name="dtd" minOccurs="0"><xsd:complexType/></xsd:element>
    <xsd:element name="prefixes" minOccurs="0"><xsd:complexType/></xsd:element>
    <xsd:element name="lexicalValues" minOccurs="0"><xsd:complexType/></xsd:element>
    <xsd:element name="comments" minOccurs="0"><xsd:complexType/></xsd:element>
    <xsd:element name="pis" minOccurs="0"><xsd:complexType/></xsd:element>
   </xsd:sequence></xsd:complexType></xsd:element>
   <xsd:element name="blockSize" minOccurs="0"><xsd:simpleType>
    <xsd:restriction base="xsd:unsignedInt"><xsd:minInclusive value="1"/></xsd:restriction>
   </xsd:simpleType></xsd:element>
  </xsd:sequence></xsd:complexType></xsd:element>
  <xsd:element name="common" minOccurs="0"><xsd:complexType><xsd:sequence>
   <xsd:element name="compression" minOccurs="0"><xsd:complexType/></xsd:element>
   <xsd:element name="fragment" minOccurs="0"><xsd:complexType/></xsd:element>
   <xsd:element name="schemaId" minOccurs="0" nillable="true"><xsd:simpleType>
    <xsd:restriction base="xsd:string"/></xsd:simpleType></xsd:element>
  </xsd:sequence></xsd:complexType></xsd:element>
  <xsd:element name="strict" minOccurs="0"><xsd:complexType/></xsd:element>
 </xsd:sequence></xsd:complexType></xsd:element>
 <xsd:simpleType name="base64Binary"><xsd:restriction base="xsd:base64Binary"/></xsd:simpleType>
 <xsd:simpleType name="hexBinary"><xsd:restriction base="xsd:hexBinary"/></xsd:simpleType>
 <xsd:simpleType name="boolean"><xsd:restriction base="xsd:boolean"/></xsd:simpleType>
 <xsd:simpleType name="decimal"><xsd:restriction base="xsd:decimal"/></xsd:simpleType>
 <xsd:simpleType name="double"><xsd:restriction base="xsd:double"/></xsd:simpleType>
 <xsd:simpleType name="integer"><xsd:restriction base="xsd:integer"/></xsd:simpleType>
 <xsd:simpleType name="string"><xsd:restriction base="xsd:string"/></xsd:simpleType>
 <xsd:simpleType name="dateTime"><xsd:restriction base="xsd:dateTime"/></xsd:simpleType>
 <xsd:simpleType name="date"><xsd:restriction base="xsd:date"/></xsd:simpleType>
 <xsd:simpleType name="time"><xsd:restriction base="xsd:time"/></xsd:simpleType>
 <xsd:simpleType name="gYearMonth"><xsd:restriction base="xsd:gYearMonth"/></xsd:simpleType>
 <xsd:simpleType name="gMonthDay"><xsd:restriction base="xsd:gMonthDay"/></xsd:simpleType>
 <xsd:simpleType name="gYear"><xsd:restriction base="xsd:gYear"/></xsd:simpleType>
 <xsd:simpleType name="gMonth"><xsd:restriction base="xsd:gMonth"/></xsd:simpleType>
 <xsd:simpleType name="gDay"><xsd:restriction base="xsd:gDay"/></xsd:simpleType>
 <xsd:simpleType name="ieeeBinary32"><xsd:restriction base="xsd:float"/></xsd:simpleType>
 <xsd:simpleType name="ieeeBinary64"><xsd:restriction base="xsd:double"/></xsd:simpleType>
</xsd:schema>
"""

_OPTIONS_SET = None


def options_schema():
    global _OPTIONS_SET
    if _OPTIONS_SET is None:
        _OPTIONS_SET = SchemaSet(
            [], inline=[("exi-options.xsd", OPTIONS_SCHEMA.encode())]
        )
    return _OPTIONS_SET


def _e(local):
    return (EXI_NS, local)


def option_events(o):
    """The events of the EXI options document for an options mapping."""
    ev = [["SD"], ["SE", EXI_NS, "header", ""]]

    def leaf(name):
        ev.append(["SE", EXI_NS, name, ""])
        ev.append(["EE"])

    def valued(name, v):
        ev.append(["SE", EXI_NS, name, ""])
        ev.append(["CH", str(v)])
        ev.append(["EE"])

    pres = o.get("preserve") or {}
    canonical = bool(o.get("canonical"))
    compression = bool(o.get("compression"))
    alignment = o.get("alignment", "bit-packed")
    if canonical and compression:
        compression = False
        alignment = "pre-compression"
    dtr = (
        []
        if pres.get("lexicalValues")
        else list(o.get("datatypeRepresentationMap") or [])
    )
    if canonical:
        dtr.sort(key=lambda m: (m["type"][1], m["type"][0]))
    vml = o.get("valueMaxLength")
    vpc = o.get("valuePartitionCapacity")
    bs = o.get("blockSize")
    bs_on = (
        bs is not None
        and bs != 1000000
        and (compression or alignment == "pre-compression")
    )
    uncommon = (
        alignment in ("byte-alignment", "pre-compression")
        or vml is not None
        or vpc is not None
        or bool(dtr)
    )
    preserve = any(
        pres.get(k) for k in ("prefixes", "lexicalValues", "comments", "pis")
    )
    if uncommon or preserve or bs_on:
        ev.append(["SE", EXI_NS, "lesscommon", ""])
        if uncommon:
            ev.append(["SE", EXI_NS, "uncommon", ""])
            if alignment in ("byte-alignment", "pre-compression"):
                ev.append(["SE", EXI_NS, "alignment", ""])
                leaf("byte" if alignment == "byte-alignment" else "pre-compress")
                ev.append(["EE"])
            if vml is not None:
                valued("valueMaxLength", vml)
            if vpc is not None:
                valued("valuePartitionCapacity", vpc)
            for m in dtr:
                ev.append(["SE", EXI_NS, "datatypeRepresentationMap", ""])
                ev.append(["SE", m["type"][0], m["type"][1], ""])
                ev.append(["EE"])
                ev.append(["SE", m["representation"][0], m["representation"][1], ""])
                ev.append(["EE"])
                ev.append(["EE"])
            ev.append(["EE"])
        if preserve:
            ev.append(["SE", EXI_NS, "preserve", ""])
            for k in ("prefixes", "lexicalValues", "comments", "pis"):
                if pres.get(k):
                    leaf(k)
            ev.append(["EE"])
        if bs_on:
            valued("blockSize", bs)
        ev.append(["EE"])
    sid = o.get("schemaId")
    common = compression or bool(o.get("fragment")) or sid is not None
    if common:
        ev.append(["SE", EXI_NS, "common", ""])
        if compression:
            leaf("compression")
        if o.get("fragment"):
            leaf("fragment")
        if sid is not None:
            ev.append(["SE", EXI_NS, "schemaId", ""])
            if isinstance(sid, dict) and sid.get("nil"):
                ev.append(["AT", XSI_NS, "nil", "", "true"])
            else:
                ev.append(["CH", sid])
            ev.append(["EE"])
        ev.append(["EE"])
    if o.get("strict"):
        leaf("strict")
    ev.append(["EE"])
    ev.append(["ED"])
    return ev


def options_from_events(events):
    """Rebuild an options mapping from a decoded options document."""
    o = {"preserve": {}}
    path = []
    last_text = None
    for ev in events:
        e = ev["e"]
        if e == "SE":
            path.append((ev["uri"], ev["local"]))
            names = [p[1] for p in path]
            local = ev["local"]
            if names[-2:] == ["alignment", "byte"]:
                o["alignment"] = "byte-alignment"
            elif names[-2:] == ["alignment", "pre-compress"]:
                o["alignment"] = "pre-compression"
            elif len(names) >= 2 and names[-2] == "preserve":
                o["preserve"][local] = True
            elif local == "compression" and len(names) == 3:
                o["compression"] = True
            elif local == "fragment" and len(names) == 3:
                o["fragment"] = True
            elif local == "strict" and len(names) == 2:
                o["strict"] = True
            elif local == "selfContained":
                raise EXIError("selfContained is not supported")
            elif len(names) >= 2 and names[-2] == "datatypeRepresentationMap":
                o.setdefault("_dtr", []).append([ev["uri"], local])
            last_text = None
        elif e == "CH":
            last_text = ev["v"].get("i", ev["v"].get("s"))
        elif e == "AT" and ev["local"] == "nil":
            o["schemaId"] = {"nil": True}
        elif e == "EE":
            local = path[-1][1]
            if local in ("valueMaxLength", "valuePartitionCapacity", "blockSize"):
                o[local] = int(last_text)
            elif local == "schemaId" and "schemaId" not in o:
                o["schemaId"] = last_text if last_text is not None else ""
            path.pop()
    pairs = o.pop("_dtr", [])
    if pairs:
        o["datatypeRepresentationMap"] = [
            {"type": pairs[i], "representation": pairs[i + 1]}
            for i in range(0, len(pairs), 2)
        ]
    return o


def write_header(w, o, include_options, cookie):
    """Header bits into the bit-packed writer w."""
    from .codec import Config, Encoder

    if cookie:
        for b in b"$EXI":
            w.raw_bits(b, 8)
    w.raw_bits(0b10, 2)
    w.raw_bits(1 if include_options else 0, 1)
    w.raw_bits(0, 5)
    if include_options:
        cfg = Config({"strict": True}, options_schema())
        enc = Encoder(cfg, option_events(o))
        enc.w = w
        enc.run()


def read_header(data):
    """Returns (bit position of the body, options document mapping or None, cookie flag)."""
    from .codec import Config, Decoder

    r = Reader(data, False)
    cookie = False
    if data[:4] == b"$EXI":
        cookie = True
        r.pos = 32
    if r.raw_bits(2) != 0b10:
        raise EXIError("distinguishing bits missing")
    present = r.raw_bits(1)
    if r.raw_bits(1) != 0:
        raise EXIError("preview version")
    v = 1
    while True:
        part = r.raw_bits(4)
        v += part
        if part != 15:
            break
    if v != 1:
        raise EXIError("unsupported EXI version")
    opts = None
    if present:
        cfg = Config({"strict": True}, options_schema())
        dec = Decoder(cfg, data, r.pos)
        events = dec.run()
        opts = options_from_events(events)
        r.pos = dec.r.pos
    return r.pos, opts, cookie


XSD = XSD_NS
_ = Writer
