"""
CDD to SQLite Converter
=======================
Converts a CANDELA (.cdd) diagnostic description file into a fully relational SQLite database.

Captures all major entities and their relationships:
  - ECU & ECU Variants (VARs)
  - Diagnostic Classes (DIAGCLASS)
  - Diagnostic Instances (DIAGINST) with services and data objects
  - Services (SERVICE) per diagnostic instance
  - Data Objects (DATAOBJ, STRUCT, SPECDATAOBJ)
  - Data Types: IDENT, TEXTTBL (enums), STRUCTDT, MUXDT, LINCOMP
  - Text Maps (enum values)
  - Protocol Services (UDS service definitions)
  - Negative Response Codes (NRC)
  - State Groups & States (session/security states)
  - Target Groups (access levels)
  - Diagnostic Class Templates (DCLTMPL)
  - Authors & History
  - Attribute Categories
  - External Storage Items (embedded files)

Usage:
    python cdd_to_sqlite.py <input.cdd> [output.db]

If output.db is omitted, it defaults to <input_basename>.db
"""

import sys
import os
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path


# ─── XML helpers ──────────────────────────────────────────────────────────────

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

def get_name(elem, lang="en-US"):
    """Return the display name (TUV) for the preferred language, fallback to first."""
    n = elem.find("n") or elem.find("NAME")
    if n is None:
        return None
    tuvs = n.findall("TUV")
    if not tuvs:
        return (n.text or "").strip() or None
    for tuv in tuvs:
        if tuv.get(XML_LANG) == lang:
            return (tuv.text or "").strip() or None
    return (tuvs[0].text or "").strip() or None

def get_qual(elem):
    q = elem.find("QUAL")
    return (q.text or "").strip() if q is not None else None

def get_desc(elem, lang="en-US"):
    desc = elem.find("DESC")
    if desc is None:
        return None
    tuvs = desc.findall("TUV")
    if not tuvs:
        return None
    for tuv in tuvs:
        if tuv.get(XML_LANG) == lang:
            parts = [p.text or "" for p in tuv.findall("PARA")]
            text = " ".join(p.strip() for p in parts if p.strip())
            return text or (tuv.text or "").strip() or None
    # fallback: first TUV
    tuv = tuvs[0]
    parts = [p.text or "" for p in tuv.findall("PARA")]
    text = " ".join(p.strip() for p in parts if p.strip())
    return text or (tuv.text or "").strip() or None

def a(elem, attr, default=None):
    """Shorthand for elem.attrib.get."""
    return elem.get(attr, default)


# ─── Schema ───────────────────────────────────────────────────────────────────

SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

-- ── Top-level document metadata ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ecudoc (
    id              INTEGER PRIMARY KEY,
    oid             TEXT UNIQUE,
    temploid        TEXT,
    doctype         TEXT,
    manufacturer    TEXT,
    mid             TEXT,
    saveno          INTEGER,
    languages       TEXT,
    dtd_version     TEXT,
    default_lang    TEXT DEFAULT 'en-US'
);

-- ── ECU (the physical control unit) ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS ecu (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    name            TEXT,
    qual            TEXT,
    description     TEXT,
    max_combined_service_ids  INTEGER,
    max_ecu_scheduler_ids     INTEGER
);

-- ── ECU Variants (VAR elements – base or derived) ───────────────────────────
CREATE TABLE IF NOT EXISTS ecu_variant (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    ecu_id          INTEGER REFERENCES ecu(id),
    name            TEXT,
    qual            TEXT,
    is_base         INTEGER DEFAULT 0,   -- 1 = base variant
    base_variant_id INTEGER REFERENCES ecu_variant(id)
);

-- ── Diagnostic Classes ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS diag_class (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    tmplref         TEXT,
    variant_id      INTEGER REFERENCES ecu_variant(id),
    parent_class_id INTEGER REFERENCES diag_class(id),
    name            TEXT,
    qual            TEXT,
    description     TEXT
);

-- ── Diagnostic Instances ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS diag_instance (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    tmplref         TEXT,
    diag_class_id   INTEGER REFERENCES diag_class(id),
    variant_id      INTEGER REFERENCES ecu_variant(id),
    name            TEXT,
    qual            TEXT,
    description     TEXT,
    req             TEXT,   -- required attribute
    xauth           TEXT,   -- access authorization
    act             TEXT    -- action
);

-- ── Services (per diagnostic instance) ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS service (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    tmplref         TEXT,
    diag_instance_id INTEGER REFERENCES diag_instance(id),
    name            TEXT,
    qual            TEXT,
    shortcut_name   TEXT,
    shortcut_qual   TEXT,
    semantic        TEXT,   -- SESSION / CONTROL / STOREDDATAREAD / SECURITY / etc.
    func            TEXT,   -- functional addressing
    phys            TEXT,   -- physical addressing
    resp_on_phys    TEXT,
    resp_on_func    TEXT,
    req             TEXT,
    may_be_exec     TEXT,
    trans           TEXT
);

-- ── Data Objects (DATAOBJ, STRUCT members inside DIAGINSTs) ─────────────────
CREATE TABLE IF NOT EXISTS data_object (
    id              INTEGER PRIMARY KEY,
    oid             TEXT,
    parent_type     TEXT,   -- 'service' | 'diag_instance' | 'struct' | 'muxdt_case'
    parent_id       INTEGER,
    name            TEXT,
    qual            TEXT,
    datatype_id     INTEGER REFERENCES data_type(id),
    spec            TEXT,   -- e.g. 'R' read / 'W' write
    value           TEXT,   -- default/fixed value if present
    position        INTEGER -- order within parent
);

-- ── SIMPLECOMPCONT containers (proxy wrappers around data objects) ───────────
CREATE TABLE IF NOT EXISTS comp_container (
    id              INTEGER PRIMARY KEY,
    oid             TEXT,
    diag_instance_id INTEGER REFERENCES diag_instance(id),
    shproxyref      TEXT,
    kind            TEXT    -- 'data' | 'spec' (SPECDATAOBJ = NRC container)
);

-- ─── Data Types ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS data_type (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    kind            TEXT,   -- IDENT | TEXTTBL | STRUCTDT | MUXDT | LINCOMP
    name            TEXT,
    qual            TEXT,
    -- encoding
    bit_length      INTEGER,
    bit_offset      INTEGER,
    encoding        TEXT,
    signed          INTEGER,
    default_value   TEXT,
    quantity        TEXT,
    size            INTEGER,
    min_size        INTEGER,
    max_size        INTEGER,
    -- LINCOMP only
    unit            TEXT,
    comp_scale_start TEXT,
    comp_scale_end   TEXT,
    comp_factor      TEXT,
    comp_offset      TEXT,
    -- mux selector type ref
    mux_dtref       TEXT
);

-- ── TEXTTBL text maps (enum value → label) ───────────────────────────────────
CREATE TABLE IF NOT EXISTS text_map (
    id              INTEGER PRIMARY KEY,
    data_type_id    INTEGER REFERENCES data_type(id),
    range_start     TEXT,
    range_end       TEXT,
    label           TEXT,
    label_it        TEXT
);

-- ── STRUCTDT members ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS struct_member (
    id              INTEGER PRIMARY KEY,
    parent_dt_id    INTEGER REFERENCES data_type(id),
    name            TEXT,
    qual            TEXT,
    member_dt_id    INTEGER REFERENCES data_type(id),  -- nullable for GAP
    spec            TEXT,
    is_gap          INTEGER DEFAULT 0,
    gap_bits        INTEGER,
    position        INTEGER
);

-- ── MUXDT cases ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS muxdt_case (
    id              INTEGER PRIMARY KEY,
    muxdt_id        INTEGER REFERENCES data_type(id),
    oid             TEXT,
    range_start     TEXT,
    range_end       TEXT,
    position        INTEGER
);

-- ── MUXDT case members ───────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS muxdt_case_member (
    id              INTEGER PRIMARY KEY,
    case_id         INTEGER REFERENCES muxdt_case(id),
    name            TEXT,
    qual            TEXT,
    member_dt_id    INTEGER REFERENCES data_type(id),
    spec            TEXT,
    position        INTEGER
);

-- ── Protocol Services (UDS service catalog) ──────────────────────────────────
CREATE TABLE IF NOT EXISTS protocol_service (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    name            TEXT,
    qual            TEXT,
    func            TEXT,
    phys            TEXT,
    mresp           TEXT,
    resp_on_phys    TEXT,
    resp_on_func    TEXT
);

-- ── Protocol Service message components ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS protocol_service_component (
    id              INTEGER PRIMARY KEY,
    protocol_service_id INTEGER REFERENCES protocol_service(id),
    msg_type        TEXT,   -- REQ | POS | NEG
    comp_kind       TEXT,   -- CONSTCOMP | STATICCOMP | SIMPLEPROXYCOMP
    xml_id          TEXT,
    oid             TEXT,
    must            TEXT,
    spec            TEXT,
    bit_length      INTEGER,
    value           TEXT,
    dtref           TEXT,
    dest            TEXT,
    min_bit_length  INTEGER,
    max_bit_length  INTEGER
);

-- ── Negative Response Codes ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS neg_response_code (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    hex_value       TEXT,   -- e.g. "10", "11", "22"
    qual            TEXT,
    name            TEXT
);

-- ── Protocol Service ↔ NRC relationships ────────────────────────────────────
CREATE TABLE IF NOT EXISTS protocol_service_nrc (
    protocol_service_id INTEGER REFERENCES protocol_service(id),
    nrc_id          INTEGER REFERENCES neg_response_code(id),
    PRIMARY KEY (protocol_service_id, nrc_id)
);

-- ── Diag Instance ↔ NRC relationships ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS diag_instance_nrc (
    diag_instance_id INTEGER REFERENCES diag_instance(id),
    nrc_id           INTEGER REFERENCES neg_response_code(id),
    PRIMARY KEY (diag_instance_id, nrc_id)
);

-- ── DID / Parameter static values ───────────────────────────────────────────
CREATE TABLE IF NOT EXISTS diag_static_value (
  id               INTEGER PRIMARY KEY,
  diag_instance_id INTEGER REFERENCES diag_instance(id),
  shstaticref      TEXT,
  value_int        INTEGER,
  value_hex        TEXT
);

-- ── Normalized DID / DTC identifier index ────────────────────────────────────
CREATE TABLE IF NOT EXISTS diag_identifier (
  diag_instance_id INTEGER REFERENCES diag_instance(id),
  id_kind          TEXT,         -- 'DID' or 'DTC' (extend later)
  code_int         INTEGER,
  code_hex         TEXT,
  PRIMARY KEY (diag_instance_id, id_kind, code_int)
);

CREATE INDEX IF NOT EXISTS idx_diag_identifier_kind_code
  ON diag_identifier(id_kind, code_int);

-- ── State Groups & States ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS state_group (
    id              INTEGER PRIMARY KEY,
    oid             TEXT,
    temploid        TEXT,
    spec            TEXT,
    name            TEXT,
    qual            TEXT,
    description     TEXT
);

CREATE TABLE IF NOT EXISTS state (
    id              INTEGER PRIMARY KEY,
    state_group_id  INTEGER REFERENCES state_group(id),
    oid             TEXT,
    temploid        TEXT,
    name            TEXT,
    qual            TEXT
);

-- ── Target Groups (access levels / roles) ────────────────────────────────────
CREATE TABLE IF NOT EXISTS target_group (
    id              INTEGER PRIMARY KEY,
    oid             TEXT,
    temploid        TEXT,
    name            TEXT,
    qual            TEXT
);

-- ── Diag Instance ↔ Target Group relationships ───────────────────────────────
-- (req attribute encodes the target group reference; captured per-instance)

-- ── Diagnostic Class Templates ───────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dcl_template (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT UNIQUE,
    oid             TEXT,
    temploid        TEXT,
    cls             TEXT,
    single          TEXT,
    name            TEXT,
    qual            TEXT
);

-- ── DCL Service Templates (DCLSRVTMPL inside DCLTMPL) ───────────────────────
CREATE TABLE IF NOT EXISTS dcl_service_template (
    id              INTEGER PRIMARY KEY,
    dcl_template_id INTEGER REFERENCES dcl_template(id),
    xml_id          TEXT,
    oid             TEXT,
    temploid        TEXT,
    tmplref         TEXT,
    dtref           TEXT,
    conv            TEXT,
    name            TEXT,
    qual            TEXT,
    semantic        TEXT
);

-- ── Authors ───────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS author (
    id              INTEGER PRIMARY KEY,
    name            TEXT,
    qual            TEXT
);

-- ── History Items ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS history_item (
    id              INTEGER PRIMARY KEY,
    name            TEXT,
    qual            TEXT
);

-- ── External Storage Items (embedded files) ──────────────────────────────────
CREATE TABLE IF NOT EXISTS external_storage_item (
    id              INTEGER PRIMARY KEY,
    xml_id          TEXT,
    name            TEXT,
    filename        TEXT,
    creation_dt     TEXT,
    change_dt       TEXT,
    file_size       INTEGER,
    file_contents   BLOB    -- base64-decoded binary
);

-- ── Attribute Categories ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS attr_category (
    id              INTEGER PRIMARY KEY,
    name            TEXT,
    qual            TEXT
);

-- ── Convenient views ─────────────────────────────────────────────────────────
CREATE VIEW IF NOT EXISTS v_diag_instances AS
SELECT
    di.id,
    di.xml_id,
    di.name                 AS instance_name,
    di.qual                 AS instance_qual,
    di.description,
    di.req,
    dc.name                 AS class_name,
    dc.qual                 AS class_qual,
    ev.name                 AS variant_name,
    ev.is_base              AS is_base_variant
FROM diag_instance di
LEFT JOIN diag_class dc ON dc.id = di.diag_class_id
LEFT JOIN ecu_variant ev ON ev.id = di.variant_id;

CREATE VIEW IF NOT EXISTS v_services AS
SELECT
    s.id,
    s.name                  AS service_name,
    s.qual                  AS service_qual,
    s.semantic,
    s.shortcut_qual,
    di.name                 AS diag_instance_name,
    di.qual                 AS diag_instance_qual,
    dc.name                 AS diag_class_name
FROM service s
LEFT JOIN diag_instance di ON di.id = s.diag_instance_id
LEFT JOIN diag_class dc ON dc.id = di.diag_class_id;

CREATE VIEW IF NOT EXISTS v_data_objects AS
SELECT
    dobj.id,
    dobj.name,
    dobj.qual,
    dobj.spec,
    dobj.parent_type,
    dt.name                 AS datatype_name,
    dt.qual                 AS datatype_qual,
    dt.kind                 AS datatype_kind,
    dt.bit_length,
    dt.unit,
    dt.encoding
FROM data_object dobj
LEFT JOIN data_type dt ON dt.id = dobj.datatype_id;

CREATE VIEW IF NOT EXISTS v_nrc_by_service AS
SELECT
    ps.name                 AS protocol_service_name,
    ps.qual                 AS protocol_service_qual,
    nrc.hex_value,
    nrc.qual                AS nrc_qual,
    nrc.name                AS nrc_name
FROM protocol_service_nrc psn
JOIN protocol_service ps ON ps.id = psn.protocol_service_id
JOIN neg_response_code nrc ON nrc.id = psn.nrc_id
ORDER BY ps.qual, nrc.hex_value;
"""


# ─── Converter class ──────────────────────────────────────────────────────────

class CDDConverter:

    def __init__(self, cdd_path: str, db_path: str):
        self.cdd_path = cdd_path
        self.db_path = db_path
        self.conn = None
        self.cur = None
        # lookup caches: xml_id / oid → sqlite rowid
        self._dt_cache = {}      # xml_id → data_type.id
        self._nrc_cache = {}     # xml_id → neg_response_code.id
        self._ps_cache = {}      # xml_id → protocol_service.id
        self._di_cache = {}      # xml_id → diag_instance.id
        self._dc_cache = {}      # xml_id → diag_class.id
        self._ev_cache = {}      # xml_id → ecu_variant.id
        self._ecu_id = None

    # ── DB helpers ────────────────────────────────────────────────────────────

    def _connect(self):
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.cur = self.conn.cursor()

    def _exec(self, sql, params=()):
        self.cur.execute(sql, params)
        return self.cur.lastrowid

    def _commit(self):
        self.conn.commit()

    # ── Main entry ────────────────────────────────────────────────────────────

    def convert(self):
        print(f"[*] Parsing {self.cdd_path} …")
        tree = ET.parse(self.cdd_path)
        root = tree.getroot()
        ecudoc_elem = root.find("ECUDOC")
        if ecudoc_elem is None:
            raise ValueError("No <ECUDOC> element found – not a valid CDD file.")

        print(f"[*] Creating database {self.db_path} …")
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self._connect()
        self.cur.executescript(SCHEMA)
        self._commit()

        print("[*] Importing document metadata …")
        self._import_ecudoc(root, ecudoc_elem)

        print("[*] Importing ECU …")
        self._import_ecu(ecudoc_elem)

        print("[*] Importing data types …")
        self._import_datatypes(ecudoc_elem)

        print("[*] Importing negative response codes …")
        self._import_nrc(ecudoc_elem)

        print("[*] Importing protocol services …")
        self._import_protocol_services(ecudoc_elem)

        print("[*] Importing state groups …")
        self._import_state_groups(ecudoc_elem)

        print("[*] Importing target groups …")
        self._import_target_groups(ecudoc_elem)

        print("[*] Importing diagnostic class templates …")
        self._import_dcl_templates(ecudoc_elem)

        print("[*] Importing ECU variants & diagnostic hierarchy …")
        self._import_variants_and_diag(ecudoc_elem)

        print("[*] Importing authors …")
        self._import_authors(ecudoc_elem)

        print("[*] Importing history …")
        self._import_history(ecudoc_elem)

        print("[*] Importing attribute categories …")
        self._import_attr_cats(ecudoc_elem)

        print("[*] Importing external storage items …")
        self._import_ext_storage(ecudoc_elem)

        self._commit()
        self.conn.close()
        print(f"[✓] Done. Database written to: {self.db_path}")
        self._print_stats()

    # ── Document metadata ─────────────────────────────────────────────────────

    def _import_ecudoc(self, root, ecudoc):
        self._exec(
            """INSERT OR REPLACE INTO ecudoc
               (oid, temploid, doctype, manufacturer, mid, saveno, languages, dtd_version)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                a(ecudoc, "oid"),
                a(ecudoc, "temploid"),
                a(ecudoc, "doctype"),
                a(ecudoc, "manufacturer"),
                a(ecudoc, "mid"),
                self._safe_int(a(ecudoc, "saveno", 0)),
                a(ecudoc, "languages"),
                a(root, "dtdvers"),
            ),
        )

    # ── ECU ───────────────────────────────────────────────────────────────────

    def _import_ecu(self, ecudoc):
        ecu = ecudoc.find("ECU")
        if ecu is None:
            return
        row_id = self._exec(
            """INSERT INTO ecu
               (xml_id, oid, temploid, name, qual, description,
                max_combined_service_ids, max_ecu_scheduler_ids)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                a(ecu, "id"),
                a(ecu, "oid"),
                a(ecu, "temploid"),
                get_name(ecu),
                get_qual(ecu),
                get_desc(ecu),
                self._safe_int(a(ecu, "maxCombinedServiceIds", 0)),
                self._safe_int(a(ecu, "maxEcuSchedulerIds", 0)),
            ),
        )
        self._ecu_id = row_id

    # ── Data types ────────────────────────────────────────────────────────────

    @staticmethod
    def _safe_int(val, default=0):
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def _cvt_attrs(self, vtype):
        """Extract common value-type attributes."""
        if vtype is None:
            return {}
        si = self._safe_int
        return {
            "bit_length": si(a(vtype, "bl", 0)),
            "bit_offset": si(a(vtype, "bo", 0)),
            "encoding": a(vtype, "enc"),
            "signed": 1 if a(vtype, "sig", "0") == "1" else 0,
            "default_value": a(vtype, "df"),
            "quantity": a(vtype, "qty"),
            "size": si(a(vtype, "sz", 0)),
            "min_size": si(a(vtype, "minsz", 0)),
            "max_size": si(a(vtype, "maxsz", 0)),
        }

    def _import_datatypes(self, ecudoc):
        dts = ecudoc.find("DATATYPES")
        if dts is None:
            return
        for dt in dts:
            kind = dt.tag  # IDENT | TEXTTBL | STRUCTDT | MUXDT | LINCOMP
            xml_id = a(dt, "id")
            cv = self._cvt_attrs(dt.find("CVALUETYPE"))

            # LINCOMP extras
            unit = None
            comp_s = comp_e = comp_f = comp_o = None
            if kind == "LINCOMP":
                u = dt.find("PVALUETYPE/UNIT")
                if u is None:
                    u = dt.find("UNIT")
                unit = (u.text or "").strip() if u is not None else None
                comp = dt.find("COMP")
                if comp is not None:
                    comp_s = a(comp, "s")
                    comp_e = a(comp, "e")
                    comp_f = a(comp, "f")
                    comp_o = a(comp, "o")

            mux_dtref = a(dt, "dtref") if kind == "MUXDT" else None

            row_id = self._exec(
                """INSERT INTO data_type
                   (xml_id, oid, temploid, kind, name, qual,
                    bit_length, bit_offset, encoding, signed,
                    default_value, quantity, size, min_size, max_size,
                    unit, comp_scale_start, comp_scale_end, comp_factor, comp_offset,
                    mux_dtref)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    xml_id, a(dt, "oid"), a(dt, "temploid"), kind,
                    get_name(dt), get_qual(dt),
                    cv.get("bit_length"), cv.get("bit_offset"), cv.get("encoding"),
                    cv.get("signed"), cv.get("default_value"), cv.get("quantity"),
                    cv.get("size"), cv.get("min_size"), cv.get("max_size"),
                    unit, comp_s, comp_e, comp_f, comp_o, mux_dtref,
                ),
            )
            if xml_id:
                self._dt_cache[xml_id] = row_id

            # TEXTTBL → text maps
            if kind == "TEXTTBL":
                for tm in dt.findall("TEXTMAP"):
                    txt = tm.find("TEXT")
                    self._exec(
                        """INSERT INTO text_map
                           (data_type_id, range_start, range_end, label)
                           VALUES (?,?,?,?)""",
                        (row_id, a(tm, "s"), a(tm, "e"),
                         (txt.text or "").strip() if txt is not None else None),
                    )

            # STRUCTDT → struct_member
            elif kind == "STRUCTDT":
                pos = 0
                for st in dt.findall("STRUCT"):
                    for child in st:
                        if child.tag == "DATAOBJ":
                            dt_id = self._dt_cache.get(a(child, "dtref"))
                            self._exec(
                                """INSERT INTO struct_member
                                   (parent_dt_id, name, qual, member_dt_id, spec, is_gap, position)
                                   VALUES (?,?,?,?,?,0,?)""",
                                (row_id, get_name(child), get_qual(child), dt_id,
                                 a(child, "spec"), pos),
                            )
                        elif child.tag == "GAPDATAOBJ":
                            self._exec(
                                """INSERT INTO struct_member
                                   (parent_dt_id, is_gap, gap_bits, position)
                                   VALUES (?,1,?,?)""",
                                (row_id, self._safe_int(a(child, "bl", 0)), pos),
                            )
                        pos += 1

            # MUXDT → muxdt_case + members
            elif kind == "MUXDT":
                case_pos = 0
                for case in dt.findall("CASE"):
                    case_id = self._exec(
                        """INSERT INTO muxdt_case
                           (muxdt_id, oid, range_start, range_end, position)
                           VALUES (?,?,?,?,?)""",
                        (row_id, a(case, "oid"), a(case, "s"), a(case, "e"), case_pos),
                    )
                    mem_pos = 0
                    for struct in case.findall("STRUCTURE"):
                        for dobj in struct.findall("DATAOBJ"):
                            self._exec(
                                """INSERT INTO muxdt_case_member
                                   (case_id, name, qual, member_dt_id, spec, position)
                                   VALUES (?,?,?,?,?,?)""",
                                (case_id, get_name(dobj), get_qual(dobj),
                                 self._dt_cache.get(a(dobj, "dtref")),
                                 a(dobj, "spec"), mem_pos),
                            )
                            mem_pos += 1
                    case_pos += 1

    # ── Negative Response Codes ───────────────────────────────────────────────

    def _import_nrc(self, ecudoc):
        nrcs = ecudoc.find("NEGRESCODES")
        if nrcs is None:
            return
        for nrc in nrcs.findall("NEGRESCODE"):
            xml_id = a(nrc, "id")
            row_id = self._exec(
                """INSERT INTO neg_response_code
                   (xml_id, oid, temploid, hex_value, qual, name)
                   VALUES (?,?,?,?,?,?)""",
                (xml_id, a(nrc, "oid"), a(nrc, "temploid"),
                 a(nrc, "v"), get_qual(nrc), get_name(nrc)),
            )
            if xml_id:
                self._nrc_cache[xml_id] = row_id

    # ── Protocol Services ─────────────────────────────────────────────────────

    def _import_protocol_services(self, ecudoc):
        pss = ecudoc.find("PROTOCOLSERVICES")
        if pss is None:
            return
        for ps in pss.findall("PROTOCOLSERVICE"):
            xml_id = a(ps, "id")
            ps_id = self._exec(
                """INSERT INTO protocol_service
                   (xml_id, oid, temploid, name, qual,
                    func, phys, mresp, resp_on_phys, resp_on_func)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (xml_id, a(ps, "oid"), a(ps, "temploid"),
                 get_name(ps), get_qual(ps),
                 a(ps, "func"), a(ps, "phys"), a(ps, "mresp"),
                 a(ps, "respOnPhys"), a(ps, "respOnFunc")),
            )
            if xml_id:
                self._ps_cache[xml_id] = ps_id

            # Message components: REQ, POS, NEG
            for msg_tag in ("REQ", "POS", "NEG"):
                msg = ps.find(msg_tag)
                if msg is None:
                    continue
                for comp in msg:
                    if comp.tag in ("CONSTCOMP", "STATICCOMP", "SIMPLEPROXYCOMP"):
                        self._exec(
                            """INSERT INTO protocol_service_component
                               (protocol_service_id, msg_type, comp_kind,
                                xml_id, oid, must, spec,
                                bit_length, value, dtref, dest,
                                min_bit_length, max_bit_length)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                ps_id, msg_tag, comp.tag,
                                a(comp, "id"), a(comp, "oid"),
                                a(comp, "must"), a(comp, "spec"),
                                self._safe_int(a(comp, "bl", 0)),
                                a(comp, "v"),
                                a(comp, "dtref"),
                                a(comp, "dest"),
                                self._safe_int(a(comp, "minbl", 0)),
                                self._safe_int(a(comp, "maxbl", 0)),
                            ),
                        )

            # NRC proxies for this protocol service
            nrcp = ps.find("NEGRESCODEPROXIES")
            if nrcp is not None:
                for proxy in nrcp.findall("NEGRESCODEPROXY"):
                    nrc_xml_id = a(proxy, "idref")
                    nrc_db_id = self._nrc_cache.get(nrc_xml_id)
                    if nrc_db_id:
                        self._exec(
                            "INSERT OR IGNORE INTO protocol_service_nrc VALUES (?,?)",
                            (ps_id, nrc_db_id),
                        )

    # ── State Groups ──────────────────────────────────────────────────────────

    def _import_state_groups(self, ecudoc):
        sgs = ecudoc.find("STATEGROUPS")
        if sgs is None:
            return
        for sg in sgs.findall("STATEGROUP"):
            sg_id = self._exec(
                """INSERT INTO state_group
                   (oid, temploid, spec, name, qual, description)
                   VALUES (?,?,?,?,?,?)""",
                (a(sg, "oid"), a(sg, "temploid"), a(sg, "spec"),
                 get_name(sg), get_qual(sg), get_desc(sg)),
            )
            for state in sg.findall("STATE"):
                self._exec(
                    """INSERT INTO state
                       (state_group_id, oid, temploid, name, qual)
                       VALUES (?,?,?,?,?)""",
                    (sg_id, a(state, "oid"), a(state, "temploid"),
                     get_name(state), get_qual(state)),
                )

    # ── Target Groups ─────────────────────────────────────────────────────────

    def _import_target_groups(self, ecudoc):
        tgs = ecudoc.find("TARGETGROUPS")
        if tgs is None:
            return
        for tg in tgs.findall("TARGETGROUP"):
            self._exec(
                """INSERT INTO target_group (oid, temploid, name, qual)
                   VALUES (?,?,?,?)""",
                (a(tg, "oid"), a(tg, "temploid"), get_name(tg), get_qual(tg)),
            )

    # ── DCL Templates ─────────────────────────────────────────────────────────

    def _import_dcl_templates(self, ecudoc):
        tmpls = ecudoc.find("DCLTMPLS")
        if tmpls is None:
            return
        for tmpl in tmpls.findall("DCLTMPL"):
            xml_id = a(tmpl, "id")
            t_id = self._exec(
                """INSERT INTO dcl_template
                   (xml_id, oid, temploid, cls, single, name, qual)
                   VALUES (?,?,?,?,?,?,?)""",
                (xml_id, a(tmpl, "oid"), a(tmpl, "temploid"),
                 a(tmpl, "cls"), a(tmpl, "single"),
                 get_name(tmpl), get_qual(tmpl)),
            )
            for dclsrv in tmpl.findall("DCLSRVTMPL"):
                sem = dclsrv.find("SEMANTIC")
                self._exec(
                    """INSERT INTO dcl_service_template
                       (dcl_template_id, xml_id, oid, temploid, tmplref, dtref, conv, name, qual, semantic)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (t_id, a(dclsrv, "id"), a(dclsrv, "oid"),
                     a(dclsrv, "temploid"), a(dclsrv, "tmplref"),
                     a(dclsrv, "dtref"), a(dclsrv, "conv"),
                     get_name(dclsrv), get_qual(dclsrv),
                     (sem.text or "").strip() if sem is not None else None),
                )

    # ── Variants & Diagnostic hierarchy ──────────────────────────────────────

    def _import_variants_and_diag(self, ecudoc):
        ecu = ecudoc.find("ECU")
        if ecu is None:
            return

        base_var_id = None
        for var in ecu.findall("VAR"):
            is_base = self._safe_int(a(var, "base", 0))
            v_id = self._exec(
                """INSERT INTO ecu_variant
                   (xml_id, oid, ecu_id, name, qual, is_base, base_variant_id)
                   VALUES (?,?,?,?,?,?,?)""",
                (a(var, "id"), a(var, "oid"), self._ecu_id,
                 get_name(var), get_qual(var), is_base,
                 base_var_id if not is_base else None),
            )
            xml_id = a(var, "id")
            if xml_id:
                self._ev_cache[xml_id] = v_id
            if is_base:
                base_var_id = v_id

            # Walk DIAGCLASS (possibly nested) and DIAGINST at top level
            self._walk_diagclasses(var, v_id, parent_class_id=None)
            for di_elem in var.findall("DIAGINST"):
                self._import_diaginst(di_elem, v_id, diag_class_id=None)

    def _walk_diagclasses(self, parent_elem, variant_id, parent_class_id):
        for dc_elem in parent_elem.findall("DIAGCLASS"):
            dc_id = self._exec(
                """INSERT INTO diag_class
                   (xml_id, oid, temploid, tmplref, variant_id, parent_class_id,
                    name, qual, description)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (a(dc_elem, "id"), a(dc_elem, "oid"), a(dc_elem, "temploid"),
                 a(dc_elem, "tmplref"), variant_id, parent_class_id,
                 get_name(dc_elem), get_qual(dc_elem), get_desc(dc_elem)),
            )
            xml_id = a(dc_elem, "id")
            if xml_id:
                self._dc_cache[xml_id] = dc_id

            # Nested classes
            self._walk_diagclasses(dc_elem, variant_id, parent_class_id=dc_id)

            # Instances inside this class
            for di_elem in dc_elem.findall("DIAGINST"):
                self._import_diaginst(di_elem, variant_id, diag_class_id=dc_id)

    def _import_diaginst(self, di, variant_id, diag_class_id):
        xml_id = a(di, "id")
        di_id = self._exec(
            """INSERT INTO diag_instance
               (xml_id, oid, temploid, tmplref, diag_class_id, variant_id,
                name, qual, description, req, xauth, act)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (xml_id, a(di, "oid"), a(di, "temploid"), a(di, "tmplref"),
             diag_class_id, variant_id,
             get_name(di), get_qual(di), get_desc(di),
             a(di, "req"), a(di, "xauth"), a(di, "act")),
        )
        if xml_id:
            self._di_cache[xml_id] = di_id

        # STATICVALUE (often carries DID / subfunction / etc.)
        for sv in di.findall("STATICVALUE"):
            v_raw = a(sv, "v")
            try:
                v_int = int(v_raw)
            except (TypeError, ValueError):
                continue
            shstaticref = a(sv, "shstaticref")
            self._exec(
                """INSERT INTO diag_static_value
                   (diag_instance_id, shstaticref, value_int, value_hex)
                   VALUES (?,?,?,?)""",
                (di_id, shstaticref, v_int, f"0x{v_int:04X}"),
            )
            # Heuristic: values > 0xFF in a ReadDID / StoredDataRead context
            # are almost always 2-byte DIDs.
            if v_int > 0xFF:
                self._exec(
                    """INSERT OR IGNORE INTO diag_identifier
                       (diag_instance_id, id_kind, code_int, code_hex)
                       VALUES (?,?,?,?)""",
                    (di_id, "DID", v_int, f"0x{v_int:04X}"),
                )

        # Services
        for svc in di.findall("SERVICE"):
            self._import_service(svc, di_id)

        # SIMPLECOMPCONT (proxy wrappers)
        for scc in di.findall("SIMPLECOMPCONT"):
            kind = "data"
            sdo = scc.find("SPECDATAOBJ")
            if sdo is not None:
                kind = "spec"
            cc_id = self._exec(
                """INSERT INTO comp_container
                   (oid, diag_instance_id, shproxyref, kind)
                   VALUES (?,?,?,?)""",
                (a(scc, "oid"), di_id, a(scc, "shproxyref"), kind),
            )

            # Data objects directly inside scc
            pos = 0
            for dobj in scc.findall("DATAOBJ"):
                self._import_dataobj(dobj, "comp_container", cc_id, pos)
                pos += 1
            for st in scc.findall("STRUCT"):
                for dobj in st.findall("DATAOBJ"):
                    self._import_dataobj(dobj, "comp_container", cc_id, pos)
                    pos += 1

            # NRC proxies inside SPECDATAOBJ
            if sdo is not None:
                nrcp = sdo.find("NEGRESCODEPROXIES")
                if nrcp is not None:
                    for proxy in nrcp.findall("NEGRESCODEPROXY"):
                        nrc_db_id = self._nrc_cache.get(a(proxy, "idref"))
                        if nrc_db_id:
                            self._exec(
                                "INSERT OR IGNORE INTO diag_instance_nrc VALUES (?,?)",
                                (di_id, nrc_db_id),
                            )

    def _import_service(self, svc, di_id):
        xml_id = a(svc, "id")
        sem = svc.find("SEMANTIC")
        sc_name = svc.find("SHORTCUTNAME")
        sc_qual = svc.find("SHORTCUTQUAL")
        self._exec(
            """INSERT INTO service
               (xml_id, oid, temploid, tmplref, diag_instance_id,
                name, qual, shortcut_name, shortcut_qual, semantic,
                func, phys, resp_on_phys, resp_on_func, req, may_be_exec, trans)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                xml_id, a(svc, "oid"), a(svc, "temploid"), a(svc, "tmplref"), di_id,
                get_name(svc), get_qual(svc),
                get_name(sc_name) if sc_name is not None else None,
                (sc_qual.text or "").strip() if sc_qual is not None else None,
                (sem.text or "").strip() if sem is not None else None,
                a(svc, "func"), a(svc, "phys"),
                a(svc, "respOnPhys"), a(svc, "respOnFunc"),
                a(svc, "req"), a(svc, "mayBeExec"), a(svc, "trans"),
            ),
        )

    def _import_dataobj(self, dobj, parent_type, parent_id, pos):
        dtref = a(dobj, "dtref")
        dt_db_id = self._dt_cache.get(dtref)
        self._exec(
            """INSERT INTO data_object
               (oid, parent_type, parent_id, name, qual, datatype_id, spec, value, position)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (a(dobj, "oid"), parent_type, parent_id,
             get_name(dobj), get_qual(dobj),
             dt_db_id, a(dobj, "spec"), a(dobj, "v"), pos),
        )

    # ── Authors ───────────────────────────────────────────────────────────────

    def _import_authors(self, ecudoc):
        authors = ecudoc.find("AUTHORS")
        if authors is None:
            return
        for author in authors.findall("AUTHOR"):
            self._exec(
                "INSERT INTO author (name, qual) VALUES (?,?)",
                (get_name(author), get_qual(author)),
            )

    # ── History ───────────────────────────────────────────────────────────────

    def _import_history(self, ecudoc):
        hist = ecudoc.find("HISTITEMS")
        if hist is None:
            return
        for item in hist.findall("HISTITEM"):
            self._exec(
                "INSERT INTO history_item (name, qual) VALUES (?,?)",
                (get_name(item), get_qual(item)),
            )

    # ── Attribute Categories ──────────────────────────────────────────────────

    def _import_attr_cats(self, ecudoc):
        cats = ecudoc.find("ATTRCATS")
        if cats is None:
            return
        for cat in cats.findall("ATTRCAT"):
            self._exec(
                "INSERT INTO attr_category (name, qual) VALUES (?,?)",
                (get_name(cat), get_qual(cat)),
            )

    # ── External Storage Items ────────────────────────────────────────────────

    def _import_ext_storage(self, ecudoc):
        items = ecudoc.find("EXTSTORAGEITEMS")
        if items is None:
            return
        for item in items.findall("EXTSTORAGEITEM"):
            xml_id = a(item, "id")
            name = get_name(item)
            doc = item.find("EXTDOC")
            filename = creation_dt = change_dt = None
            file_size = 0
            contents_blob = None
            if doc is not None:
                fn = doc.find("FILENAME")
                filename = (fn.text or "").strip() if fn is not None else None
                creation_dt = a(doc, "creationdt")
                change_dt = a(doc, "changedt")
                fc = doc.find("FILECONTENTS")
                if fc is not None:
                    file_size = self._safe_int(a(fc, "len", 0))
                    import base64
                    raw = (fc.text or "").replace("\n", "").replace(" ", "")
                    try:
                        contents_blob = base64.b64decode(raw)
                    except Exception:
                        contents_blob = None
            self._exec(
                """INSERT INTO external_storage_item
                   (xml_id, name, filename, creation_dt, change_dt, file_size, file_contents)
                   VALUES (?,?,?,?,?,?,?)""",
                (xml_id, name, filename, creation_dt, change_dt, file_size, contents_blob),
            )

    # ── Stats ─────────────────────────────────────────────────────────────────

    def _print_stats(self):
        conn = sqlite3.connect(self.db_path)
        tables = [
            "ecu", "ecu_variant", "diag_class", "diag_instance",
            "service", "data_object", "comp_container",
            "data_type", "text_map", "struct_member", "muxdt_case", "muxdt_case_member",
            "protocol_service", "protocol_service_component",
            "neg_response_code", "protocol_service_nrc", "diag_instance_nrc",
            "diag_static_value", "diag_identifier",
            "state_group", "state", "target_group",
            "dcl_template", "dcl_service_template",
            "external_storage_item",
        ]
        print("\n── Row counts ─────────────────────────────────────")
        for t in tables:
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                print(f"  {t:<35} {cnt:>6}")
            except Exception:
                pass
        conn.close()


# ─── Entry point ──────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    cdd_path = sys.argv[1]
    if not os.path.isfile(cdd_path):
        print(f"Error: file not found: {cdd_path}")
        sys.exit(1)

    if len(sys.argv) >= 3:
        db_path = sys.argv[2]
    else:
        db_path = str(Path(cdd_path).with_suffix(".db"))

    CDDConverter(cdd_path, db_path).convert()


if __name__ == "__main__":
    main()
