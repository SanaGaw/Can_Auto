import os
import re
import sqlite3
from pathlib import Path
from datetime import datetime

import cantools
from openpyxl import load_workbook
import xml.etree.ElementTree as ET


# -------------------------
# SQLite helpers
# -------------------------
def connect_db(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA synchronous=NORMAL;")
    con.execute("PRAGMA temp_store=MEMORY;")
    con.execute("PRAGMA foreign_keys=ON;")
    return con


def init_schema(con: sqlite3.Connection) -> None:
    cur = con.cursor()

    # Core tables
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS sources (
      source_id INTEGER PRIMARY KEY,
      path TEXT NOT NULL UNIQUE,
      kind TEXT NOT NULL,               -- dbc | vsysvar | xlsx
      mtime INTEGER NOT NULL,
      loaded_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS dbc_files (
      dbc_id INTEGER PRIMARY KEY,
      path TEXT NOT NULL UNIQUE,
      name TEXT NOT NULL,
      loaded_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS nodes (
      node_id INTEGER PRIMARY KEY,
      dbc_id INTEGER NOT NULL,
      name TEXT NOT NULL,
      UNIQUE(dbc_id, name),
      FOREIGN KEY(dbc_id) REFERENCES dbc_files(dbc_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS messages (
      msg_id INTEGER PRIMARY KEY,
      dbc_id INTEGER NOT NULL,
      name TEXT NOT NULL,
      frame_id INTEGER NOT NULL,
      dlc INTEGER,
      cycle_time_ms REAL,
      sender_node TEXT,
      comment TEXT,
      UNIQUE(dbc_id, name),
      FOREIGN KEY(dbc_id) REFERENCES dbc_files(dbc_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS signals (
      sig_id INTEGER PRIMARY KEY,
      msg_id INTEGER NOT NULL,
      name TEXT NOT NULL,
      start_bit INTEGER,
      bit_length INTEGER,
      byte_order TEXT,
      is_signed INTEGER,
      scale REAL,
      offset REAL,
      min_val REAL,
      max_val REAL,
      unit TEXT,
      comment TEXT,
      UNIQUE(msg_id, name),
      FOREIGN KEY(msg_id) REFERENCES messages(msg_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS signal_choices (
      choice_id INTEGER PRIMARY KEY,
      sig_id INTEGER NOT NULL,
      value INTEGER NOT NULL,
      label TEXT NOT NULL,
      UNIQUE(sig_id, value),
      FOREIGN KEY(sig_id) REFERENCES signals(sig_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS sysvar_files (
      svf_id INTEGER PRIMARY KEY,
      path TEXT NOT NULL UNIQUE,
      name TEXT NOT NULL,
      loaded_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS sysvars (
      sv_id INTEGER PRIMARY KEY,
      svf_id INTEGER NOT NULL,
      full_path TEXT NOT NULL,
      name TEXT,
      data_type TEXT,
      unit TEXT,
      comment TEXT,
      UNIQUE(svf_id, full_path),
      FOREIGN KEY(svf_id) REFERENCES sysvar_files(svf_id) ON DELETE CASCADE
    );

    CREATE TABLE IF NOT EXISTS cal_files (
      calf_id INTEGER PRIMARY KEY,
      path TEXT NOT NULL UNIQUE,
      name TEXT NOT NULL,
      loaded_at TEXT NOT NULL
    );

    -- store raw rows so we don't depend on exact excel structure
    CREATE TABLE IF NOT EXISTS cal_rows (
      row_id INTEGER PRIMARY KEY,
      calf_id INTEGER NOT NULL,
      sheet TEXT NOT NULL,
      row_index INTEGER NOT NULL,
      key_guess TEXT,
      data_json TEXT NOT NULL,
      UNIQUE(calf_id, sheet, row_index),
      FOREIGN KEY(calf_id) REFERENCES cal_files(calf_id) ON DELETE CASCADE
    );

    -- Optional links (heuristic / later improved)
    CREATE TABLE IF NOT EXISTS links_signal_sysvar (
      link_id INTEGER PRIMARY KEY,
      sig_key TEXT NOT NULL,      -- dbc::msg::sig
      sysvar_key TEXT NOT NULL,   -- file::full_path
      confidence REAL NOT NULL,
      evidence TEXT,
      UNIQUE(sig_key, sysvar_key)
    );

    CREATE TABLE IF NOT EXISTS links_signal_cal (
      link_id INTEGER PRIMARY KEY,
      sig_key TEXT NOT NULL,
      cal_key TEXT NOT NULL,      -- file::sheet::row_index (or key_guess)
      confidence REAL NOT NULL,
      evidence TEXT,
      UNIQUE(sig_key, cal_key)
    );
    """)

    # Indexes
    cur.executescript("""
    CREATE INDEX IF NOT EXISTS idx_messages_frame_id ON messages(frame_id);
    CREATE INDEX IF NOT EXISTS idx_messages_name ON messages(name);
    CREATE INDEX IF NOT EXISTS idx_signals_name ON signals(name);
    CREATE INDEX IF NOT EXISTS idx_sysvars_name ON sysvars(name);
    CREATE INDEX IF NOT EXISTS idx_sysvars_full_path ON sysvars(full_path);
    """)

    # FTS (fast search)
    # signals_fts will be rebuilt after inserts (simpler & robust)
    cur.executescript("""
    CREATE VIRTUAL TABLE IF NOT EXISTS signals_fts USING fts5(
      dbc_name, msg_name, sig_name, sig_comment, msg_comment,
      content=''
    );

    CREATE VIRTUAL TABLE IF NOT EXISTS sysvars_fts USING fts5(
      file_name, full_path, name, comment,
      content=''
    );

    CREATE VIRTUAL TABLE IF NOT EXISTS cal_fts USING fts5(
      file_name, sheet, key_guess, data_json,
      content=''
    );
    """)

    con.commit()


def upsert_source(con: sqlite3.Connection, path: Path, kind: str) -> None:
    mtime = int(path.stat().st_mtime)
    con.execute("""
      INSERT INTO sources(path, kind, mtime, loaded_at)
      VALUES(?, ?, ?, ?)
      ON CONFLICT(path) DO UPDATE SET
        kind=excluded.kind,
        mtime=excluded.mtime,
        loaded_at=excluded.loaded_at
    """, (str(path), kind, mtime, datetime.utcnow().isoformat()))


def source_needs_reload(con: sqlite3.Connection, path: Path) -> bool:
    mtime = int(path.stat().st_mtime)
    row = con.execute("SELECT mtime FROM sources WHERE path=?", (str(path),)).fetchone()
    if row is None:
        return True
    return mtime != int(row[0])


# -------------------------
# DBC ingestion
# -------------------------
def ingest_dbc(con: sqlite3.Connection, dbc_path: Path) -> None:
    db = cantools.database.load_file(str(dbc_path))
    now = datetime.utcnow().isoformat()

    con.execute("""
      INSERT INTO dbc_files(path, name, loaded_at)
      VALUES(?, ?, ?)
      ON CONFLICT(path) DO UPDATE SET
        name=excluded.name,
        loaded_at=excluded.loaded_at
    """, (str(dbc_path), dbc_path.name, now))

    dbc_id = con.execute("SELECT dbc_id FROM dbc_files WHERE path=?", (str(dbc_path),)).fetchone()[0]

    # Nodes
    for node in (db.nodes or []):
        con.execute("""
          INSERT INTO nodes(dbc_id, name) VALUES(?, ?)
          ON CONFLICT(dbc_id, name) DO NOTHING
        """, (dbc_id, node.name))

    # Messages & signals
    for msg in db.messages:
        sender = msg.senders[0] if msg.senders else None
        con.execute("""
          INSERT INTO messages(dbc_id, name, frame_id, dlc, cycle_time_ms, sender_node, comment)
          VALUES(?, ?, ?, ?, ?, ?, ?)
          ON CONFLICT(dbc_id, name) DO UPDATE SET
            frame_id=excluded.frame_id,
            dlc=excluded.dlc,
            cycle_time_ms=excluded.cycle_time_ms,
            sender_node=excluded.sender_node,
            comment=excluded.comment
        """, (
            dbc_id, msg.name, int(msg.frame_id), int(msg.length) if msg.length is not None else None,
            float(msg.cycle_time) if msg.cycle_time is not None else None,
            sender, msg.comment
        ))
        msg_id = con.execute("""
          SELECT msg_id FROM messages WHERE dbc_id=? AND name=?
        """, (dbc_id, msg.name)).fetchone()[0]

        for sig in msg.signals:
            con.execute("""
              INSERT INTO signals(msg_id, name, start_bit, bit_length, byte_order, is_signed,
                                 scale, offset, min_val, max_val, unit, comment)
              VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
              ON CONFLICT(msg_id, name) DO UPDATE SET
                start_bit=excluded.start_bit,
                bit_length=excluded.bit_length,
                byte_order=excluded.byte_order,
                is_signed=excluded.is_signed,
                scale=excluded.scale,
                offset=excluded.offset,
                min_val=excluded.min_val,
                max_val=excluded.max_val,
                unit=excluded.unit,
                comment=excluded.comment
            """, (
                msg_id, sig.name, int(sig.start), int(sig.length),
                str(sig.byte_order), 1 if sig.is_signed else 0,
                float(sig.scale) if sig.scale is not None else None,
                float(sig.offset) if sig.offset is not None else None,
                float(sig.minimum) if sig.minimum is not None else None,
                float(sig.maximum) if sig.maximum is not None else None,
                sig.unit, sig.comment
            ))
            sig_id = con.execute("""
              SELECT sig_id FROM signals WHERE msg_id=? AND name=?
            """, (msg_id, sig.name)).fetchone()[0]

            # Choices / enums
            if sig.choices:
                for val, lab in sig.choices.items():
                    con.execute("""
                      INSERT INTO signal_choices(sig_id, value, label)
                      VALUES(?, ?, ?)
                      ON CONFLICT(sig_id, value) DO UPDATE SET label=excluded.label
                    """, (sig_id, int(val), str(lab)))

    upsert_source(con, dbc_path, "dbc")
    con.commit()


# -------------------------
# VSYSVAR ingestion (XML)
# -------------------------
def _guess_name_from_fullpath(fp: str) -> str:
    if "::" in fp:
        return fp.split("::")[-1]
    if "." in fp:
        return fp.split(".")[-1]
    return fp


def ingest_vsysvar(con: sqlite3.Connection, vsysvar_path: Path) -> None:
    now = datetime.utcnow().isoformat()

    con.execute("""
      INSERT INTO sysvar_files(path, name, loaded_at)
      VALUES(?, ?, ?)
      ON CONFLICT(path) DO UPDATE SET
        name=excluded.name,
        loaded_at=excluded.loaded_at
    """, (str(vsysvar_path), vsysvar_path.name, now))
    svf_id = con.execute("SELECT svf_id FROM sysvar_files WHERE path=?", (str(vsysvar_path),)).fetchone()[0]

    # Parse XML
    # vsysvar files are typically XML; we will capture any variable-like nodes with a path/name
    tree = ET.parse(str(vsysvar_path))
    root = tree.getroot()

    # Common patterns: elements called "sysvar", "systemVariable", etc.
    # We'll search for attributes that look like names/paths.
    candidates = []
    for elem in root.iter():
        attrs = elem.attrib or {}
        text = (elem.text or "").strip()

        # heuristics for name
        possible = None
        for k in ("name", "Name", "fullName", "FullName", "path", "Path"):
            if k in attrs and attrs[k].strip():
                possible = attrs[k].strip()
                break

        # sometimes the name is in text
        if not possible and text and len(text) < 200 and ("::" in text or "HIL" in text):
            possible = text

        if possible and (("::" in possible) or ("HIL" in possible) or ("VTS" in possible)):
            candidates.append((possible, attrs.get("type") or attrs.get("Type"), attrs.get("unit") or attrs.get("Unit"), None))

    # Deduplicate
    seen = set()
    rows = []
    for full_path, dtype, unit, comment in candidates:
        full_path = full_path.strip()
        if full_path in seen:
            continue
        seen.add(full_path)
        rows.append((svf_id, full_path, _guess_name_from_fullpath(full_path), dtype, unit, comment))

    for r in rows:
        con.execute("""
          INSERT INTO sysvars(svf_id, full_path, name, data_type, unit, comment)
          VALUES(?, ?, ?, ?, ?, ?)
          ON CONFLICT(svf_id, full_path) DO UPDATE SET
            name=excluded.name,
            data_type=excluded.data_type,
            unit=excluded.unit,
            comment=excluded.comment
        """, r)

    upsert_source(con, vsysvar_path, "vsysvar")
    con.commit()


# -------------------------
# Excel CAL ingestion (store rows as JSON text)
# -------------------------
def dict_to_json(d: dict) -> str:
    # lightweight JSON without importing json for speed of editing; but safe enough:
    import json
    return json.dumps(d, ensure_ascii=False)


def ingest_excel_cal(con: sqlite3.Connection, xlsx_path: Path) -> None:
    now = datetime.utcnow().isoformat()

    con.execute("""
      INSERT INTO cal_files(path, name, loaded_at)
      VALUES(?, ?, ?)
      ON CONFLICT(path) DO UPDATE SET
        name=excluded.name,
        loaded_at=excluded.loaded_at
    """, (str(xlsx_path), xlsx_path.name, now))
    calf_id = con.execute("SELECT calf_id FROM cal_files WHERE path=?", (str(xlsx_path),)).fetchone()[0]

    wb = load_workbook(filename=str(xlsx_path), read_only=True, data_only=True)

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        # read header from first non-empty row
        header = None
        header_row_idx = None

        for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if row and any(cell is not None and str(cell).strip() != "" for cell in row):
                # first non-empty row = header candidate if it looks like strings
                if sum(isinstance(cell, str) for cell in row if cell is not None) >= max(2, len(row)//4):
                    header = [str(c).strip() if c is not None else "" for c in row]
                    header_row_idx = r_idx
                break

        if not header:
            continue

        # read following rows
        for r_idx, row in enumerate(ws.iter_rows(min_row=header_row_idx+1, values_only=True), start=header_row_idx+1):
            if not row or not any(cell is not None and str(cell).strip() != "" for cell in row):
                continue

            data = {}
            for c_idx, cell in enumerate(row):
                if c_idx >= len(header):
                    break
                key = header[c_idx] if header[c_idx] else f"COL_{c_idx+1}"
                if cell is None:
                    continue
                data[key] = cell

            if not data:
                continue

            # key_guess: try to find a likely parameter name column
            key_guess = None
            for k in ("Parameter", "Param", "Name", "CAL", "Calibration", "Parameter Name", "ParamName", "Signal", "ID"):
                for kk in data.keys():
                    if k.lower() == str(kk).lower():
                        key_guess = str(data[kk])
                        break
                if key_guess:
                    break

            con.execute("""
              INSERT INTO cal_rows(calf_id, sheet, row_index, key_guess, data_json)
              VALUES(?, ?, ?, ?, ?)
              ON CONFLICT(calf_id, sheet, row_index) DO UPDATE SET
                key_guess=excluded.key_guess,
                data_json=excluded.data_json
            """, (calf_id, sheet_name, r_idx, key_guess, dict_to_json(data)))

    upsert_source(con, xlsx_path, "xlsx")
    con.commit()


# -------------------------
# FTS rebuild
# -------------------------
def rebuild_fts(con: sqlite3.Connection) -> None:
    cur = con.cursor()
    # Contentless FTS5 tables don't support DELETE; drop and recreate instead
    cur.executescript("""
    DROP TABLE IF EXISTS signals_fts;
    DROP TABLE IF EXISTS sysvars_fts;
    DROP TABLE IF EXISTS cal_fts;

    CREATE VIRTUAL TABLE signals_fts USING fts5(
      dbc_name, msg_name, sig_name, sig_comment, msg_comment,
      content=''
    );

    CREATE VIRTUAL TABLE sysvars_fts USING fts5(
      file_name, full_path, name, comment,
      content=''
    );

    CREATE VIRTUAL TABLE cal_fts USING fts5(
      file_name, sheet, key_guess, data_json,
      content=''
    );
    """)

    # signals_fts
    for row in cur.execute("""
        SELECT d.name AS dbc_name, m.name AS msg_name, s.name AS sig_name,
               COALESCE(s.comment,''), COALESCE(m.comment,'')
        FROM signals s
        JOIN messages m ON m.msg_id=s.msg_id
        JOIN dbc_files d ON d.dbc_id=m.dbc_id
    """):
        cur.execute("""
          INSERT INTO signals_fts(dbc_name, msg_name, sig_name, sig_comment, msg_comment)
          VALUES(?, ?, ?, ?, ?)
        """, row)

    # sysvars_fts
    for row in cur.execute("""
        SELECT f.name AS file_name, v.full_path, COALESCE(v.name,''), COALESCE(v.comment,'')
        FROM sysvars v
        JOIN sysvar_files f ON f.svf_id=v.svf_id
    """):
        cur.execute("""
          INSERT INTO sysvars_fts(file_name, full_path, name, comment)
          VALUES(?, ?, ?, ?)
        """, row)

    # cal_fts
    for row in cur.execute("""
        SELECT cf.name AS file_name, r.sheet, COALESCE(r.key_guess,''), r.data_json
        FROM cal_rows r
        JOIN cal_files cf ON cf.calf_id=r.calf_id
    """):
        cur.execute("""
          INSERT INTO cal_fts(file_name, sheet, key_guess, data_json)
          VALUES(?, ?, ?, ?)
        """, row)

    con.commit()


# -------------------------
# Heuristic linking (optional)
# -------------------------
def tokenize(name: str) -> list[str]:
    toks = [t for t in re.split(r"[_\W]+", name) if len(t) >= 4]
    return toks[:12]


def heuristic_links(con: sqlite3.Connection) -> None:
    """
    Create lightweight links between signals and sysvars/cal rows by token overlap.
    This is optional but useful to auto-suggest related sysvars/calib.
    """
    cur = con.cursor()

    # Build sysvar token index
    sysvars = cur.execute("""
      SELECT f.name, v.full_path
      FROM sysvars v JOIN sysvar_files f ON f.svf_id=v.svf_id
    """).fetchall()

    sysvar_index = []
    for file_name, fp in sysvars:
        fp_upper = fp.upper()
        sysvar_index.append((f"{file_name}::{fp}", fp_upper))

    # Build cal token index
    calrows = cur.execute("""
      SELECT cf.name, r.sheet, r.row_index, COALESCE(r.key_guess,''), r.data_json
      FROM cal_rows r JOIN cal_files cf ON cf.calf_id=r.calf_id
    """).fetchall()

    cal_index = []
    for file_name, sheet, row_i, key_guess, data_json in calrows:
        blob = (key_guess + " " + data_json).upper()
        cal_index.append((f"{file_name}::{sheet}::{row_i}", blob))

    # Iterate signals
    sig_rows = cur.execute("""
      SELECT d.name, m.name, s.name
      FROM signals s
      JOIN messages m ON m.msg_id=s.msg_id
      JOIN dbc_files d ON d.dbc_id=m.dbc_id
    """).fetchall()

    for dbc_name, msg_name, sig_name in sig_rows:
        sig_key = f"{dbc_name}::{msg_name}::{sig_name}"
        toks = tokenize(sig_name.upper())
        if not toks:
            continue

        # sysvar links
        for sys_key, sys_blob in sysvar_index:
            hits = sum(1 for t in toks if t in sys_blob)
            if hits >= 2:
                conf = min(0.95, 0.35 + 0.2 * hits)
                cur.execute("""
                  INSERT INTO links_signal_sysvar(sig_key, sysvar_key, confidence, evidence)
                  VALUES(?, ?, ?, ?)
                  ON CONFLICT(sig_key, sysvar_key) DO UPDATE SET
                    confidence=excluded.confidence,
                    evidence=excluded.evidence
                """, (sig_key, sys_key, conf, f"token_overlap:{hits}"))

        # cal links
        for cal_key, cal_blob in cal_index:
            hits = sum(1 for t in toks if t in cal_blob)
            if hits >= 2:
                conf = min(0.9, 0.30 + 0.15 * hits)
                cur.execute("""
                  INSERT INTO links_signal_cal(sig_key, cal_key, confidence, evidence)
                  VALUES(?, ?, ?, ?)
                  ON CONFLICT(sig_key, cal_key) DO UPDATE SET
                    confidence=excluded.confidence,
                    evidence=excluded.evidence
                """, (sig_key, cal_key, conf, f"token_overlap:{hits}"))

    con.commit()


# -------------------------
# Query (signal -> context pack)
# -------------------------
def query_signal(con: sqlite3.Connection, signal_name: str, limit: int = 20) -> dict:
    import json
    cur = con.cursor()

    # Try exact matches first
    exact = cur.execute("""
      SELECT d.name, m.name, m.frame_id, m.dlc, m.cycle_time_ms, m.sender_node,
             s.name, s.start_bit, s.bit_length, s.byte_order, s.is_signed,
             s.scale, s.offset, s.min_val, s.max_val, s.unit,
             COALESCE(s.comment,''), COALESCE(m.comment,'')
      FROM signals s
      JOIN messages m ON m.msg_id=s.msg_id
      JOIN dbc_files d ON d.dbc_id=m.dbc_id
      WHERE s.name = ?
      LIMIT ?
    """, (signal_name, limit)).fetchall()

    # If no exact, do FTS contains
    if not exact:
        fts = cur.execute("""
          SELECT dbc_name, msg_name, sig_name, sig_comment, msg_comment
          FROM signals_fts
          WHERE signals_fts MATCH ?
          LIMIT ?
        """, (signal_name, limit)).fetchall()

        candidates = []
        for dbc_name, msg_name, sig_name, sig_c, msg_c in fts:
            candidates.append({"dbc": dbc_name, "message": msg_name, "signal": sig_name, "sig_comment": sig_c, "msg_comment": msg_c})
        return {"query": signal_name, "exact": False, "candidates": candidates}

    # Build full context for first match (or all)
    results = []
    for r in exact:
        (dbc_name, msg_name, frame_id, dlc, cycle, sender,
         sig, start, blen, bo, signed,
         scale, offset, mn, mx, unit,
         sig_comment, msg_comment) = r

        # same message signals
        same = cur.execute("""
          SELECT name FROM signals
          WHERE msg_id = (
            SELECT m2.msg_id FROM messages m2
            JOIN dbc_files d2 ON d2.dbc_id=m2.dbc_id
            WHERE d2.name=? AND m2.name=?
          )
        """, (dbc_name, msg_name)).fetchall()
        same_list = [x[0] for x in same]

        # enums
        choices = cur.execute("""
          SELECT value, label
          FROM signal_choices
          WHERE sig_id = (
            SELECT s2.sig_id FROM signals s2
            JOIN messages m2 ON m2.msg_id=s2.msg_id
            JOIN dbc_files d2 ON d2.dbc_id=m2.dbc_id
            WHERE d2.name=? AND m2.name=? AND s2.name=?
          )
          ORDER BY value
        """, (dbc_name, msg_name, sig)).fetchall()

        # linked sysvars
        sig_key = f"{dbc_name}::{msg_name}::{sig}"
        sys_links = cur.execute("""
          SELECT sysvar_key, confidence, evidence
          FROM links_signal_sysvar
          WHERE sig_key=?
          ORDER BY confidence DESC
          LIMIT 25
        """, (sig_key,)).fetchall()

        # linked cal
        cal_links = cur.execute("""
          SELECT cal_key, confidence, evidence
          FROM links_signal_cal
          WHERE sig_key=?
          ORDER BY confidence DESC
          LIMIT 25
        """, (sig_key,)).fetchall()

        results.append({
            "dbc": dbc_name,
            "message": {
                "name": msg_name,
                "frame_id_hex": hex(frame_id),
                "frame_id_dec": frame_id,
                "dlc": dlc,
                "cycle_time_ms": cycle,
                "sender": sender,
                "comment": msg_comment
            },
            "signal": {
                "name": sig,
                "start_bit": start,
                "bit_length": blen,
                "byte_order": bo,
                "is_signed": bool(signed),
                "scale": scale,
                "offset": offset,
                "min": mn,
                "max": mx,
                "unit": unit,
                "comment": sig_comment,
                "choices": [{"value": v, "label": l} for v, l in choices]
            },
            "same_message_signals": same_list,
            "linked_sysvars": [{"key": k, "confidence": c, "evidence": e} for k, c, e in sys_links],
            "linked_cal": [{"key": k, "confidence": c, "evidence": e} for k, c, e in cal_links],
        })

    return {"query": signal_name, "exact": True, "matches": results}


# -------------------------
# Main: scan folders + incremental update
# -------------------------
def scan_and_build(folders: list[Path], db_path: Path, do_links: bool = True) -> None:
    con = connect_db(db_path)
    init_schema(con)

    dbc_files = []
    vsysvar_files = []
    xlsx_files = []

    for folder in folders:
        if not folder.exists():
            print(f"[WARN] folder does not exist, skipping: {folder}")
            continue
        for p in folder.rglob("*"):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext == ".dbc":
                dbc_files.append(p)
            elif ext == ".vsysvar":
                vsysvar_files.append(p)
            elif ext in (".xlsx", ".xlsm"):
                xlsx_files.append(p)

    print(f"[SCAN] Found {len(dbc_files)} DBC, {len(vsysvar_files)} VSYSVAR, {len(xlsx_files)} XLSX files")

    # Ingest changed/new only
    for f in dbc_files:
        if source_needs_reload(con, f):
            try:
                print(f"[DBC] ingest {f.name}")
                ingest_dbc(con, f)
            except Exception as e:
                print(f"[DBC] ERROR ingesting {f.name}: {e}")

    for f in vsysvar_files:
        if source_needs_reload(con, f):
            try:
                print(f"[VSYSVAR] ingest {f.name}")
                ingest_vsysvar(con, f)
            except Exception as e:
                print(f"[VSYSVAR] ERROR ingesting {f.name}: {e}")

    for f in xlsx_files:
        if source_needs_reload(con, f):
            try:
                print(f"[XLSX] ingest {f.name}")
                ingest_excel_cal(con, f)
            except Exception as e:
                print(f"[XLSX] ERROR ingesting {f.name}: {e}")

    # Rebuild FTS (fast and robust)
    print("[FTS] rebuild")
    rebuild_fts(con)

    if do_links:
        print("[LINKS] heuristic linking")
        heuristic_links(con)

    con.close()
    print(f"Done. DB at: {db_path}")


if __name__ == "__main__":
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Build/update SQLite knowledge DB from DBC + VSYSVAR + CAL Excel files.")
    ap.add_argument("--folder", required=True, nargs="+", help="One or more folders containing .dbc/.vsysvar/.xlsx files")
    ap.add_argument("--db", default="can_knowledge.db", help="SQLite DB output path")
    ap.add_argument("--no-links", action="store_true", help="Disable heuristic linking")
    ap.add_argument("--query", default=None, help="If provided, query a signal name after building")
    args = ap.parse_args()

    folders = [Path(f).resolve() for f in args.folder]
    db_path = Path(args.db).resolve()

    scan_and_build(folders, db_path, do_links=not args.no_links)

    if args.query:
        con = connect_db(db_path)
        out = query_signal(con, args.query)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        con.close()
