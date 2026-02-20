import os
import re
import sys
import sqlite3
import shutil
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import List, Dict, Optional, Tuple

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QFileDialog, QTableWidget, QTableWidgetItem,
    QProgressBar, QPlainTextEdit, QMessageBox, QHeaderView
)

@dataclass(frozen=True)
class FileRef:
    base: str
    cfg_path: str
    ext: str
    category: str

@dataclass
class ResolvedRef:
    ref: FileRef
    source_path: Optional[Path]
    dest_path: Optional[Path]
    status: str
    note: str = ""

CFG_VFILENAME_RE = re.compile(
    r'<VFileName\b[^>]*>\s*\d+\s+(?:(?:base=(cfg|app))\s+)?\"([^\"]*)\"',
    re.IGNORECASE
)

def categorize_by_ext(ext: str) -> str:
    ext = ext.lower()
    if ext == ".dbc":
        return "dbc"
    if ext == ".ldf":
        return "ldf"
    if ext == ".vsysvar":
        return "sysvar"
    if ext == ".cdd":
        return "cdd"
    if ext in (".can", ".cin", ".capl", ".cpl"):
        return "capl"
    return "other"

def parse_cfg(cfg_path: Path) -> List[FileRef]:
    txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
    found: List[FileRef] = []

    for m in CFG_VFILENAME_RE.finditer(txt):
        base = (m.group(1) or "unknown").lower()
        p = (m.group(2) or "").strip()
        if not p:
            continue
        if p.lower().endswith(".cfg"):
            continue

        ext = Path(p).suffix.lower()
        cat = categorize_by_ext(ext)
        found.append(FileRef(base=base, cfg_path=p, ext=ext, category=cat))

    seen = set()
    unique = []
    for r in found:
        key = (r.base, r.cfg_path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(r)
    return unique

def safe_relpath(p: str) -> str:
    p = p.replace("/", "\\").strip()
    p = p.strip('"').strip("'")
    if re.match(r"^[A-Za-z]:\\", p):
        p = p.split(":", 1)[1].lstrip("\\")
    p = p.lstrip("\\")
    parts = []
    for part in p.split("\\"):
        if part in ("", "."):
            continue
        if part == "..":
            continue
        parts.append(part)
    return str(Path(*parts))

def workspace_for_cfg(cfg_path: Path) -> Path:
    # Workspace is created next to this script (same directory as the code)
    script_dir = Path(__file__).resolve().parent
    return script_dir / (cfg_path.stem + "_digest_workspace")
def ensure_workspace_folders(ws: Path) -> Dict[str, Path]:
    folders = {
        "dbc": ws / "dbc",
        "ldf": ws / "ldf",
        "sysvar": ws / "sysvar",
        "cdd": ws / "cdd",
        "capl": ws / "capl",
        "other": ws / "other"
    }
    ws.mkdir(parents=True, exist_ok=True)
    for f in folders.values():
        f.mkdir(parents=True, exist_ok=True)
    return folders

def resolve_refs(cfg_path: Path, refs: List[FileRef], ws: Path) -> List[ResolvedRef]:
    folders = ensure_workspace_folders(ws)
    cfg_dir = cfg_path.parent
    resolved: List[ResolvedRef] = []

    for r in refs:
        cat_folder = folders.get(r.category, folders["other"])
        rel_safe = safe_relpath(r.cfg_path)
        dest = cat_folder / rel_safe

        if r.base == "app":
            resolved.append(ResolvedRef(ref=r, source_path=None, dest_path=None, status="EXTERNAL",
                                        note="base=app (Vector install / external)"))
            continue

        src1 = cfg_dir / r.cfg_path
        if src1.exists():
            resolved.append(ResolvedRef(ref=r, source_path=src1, dest_path=dest, status="FOUND",
                                        note="found next to cfg (relative path)"))
            continue

        src2 = dest
        if src2.exists():
            resolved.append(ResolvedRef(ref=r, source_path=src2, dest_path=dest, status="FOUND",
                                        note="found in workspace (mirrored path)"))
            continue

        basename = Path(r.cfg_path).name
        matches = list(cat_folder.rglob(basename))
        if len(matches) == 1:
            resolved.append(ResolvedRef(ref=r, source_path=matches[0], dest_path=dest, status="FOUND",
                                        note=f"found by basename in workspace: {matches[0].relative_to(ws)}"))
            continue
        elif len(matches) > 1:
            resolved.append(ResolvedRef(ref=r, source_path=None, dest_path=dest, status="MISSING",
                                        note=f"ambiguous: {len(matches)} matches by basename in workspace"))
            continue

        resolved.append(ResolvedRef(ref=r, source_path=None, dest_path=dest, status="MISSING",
                                    note="not found (add it to workspace)"))

    return resolved

def copy_found_to_workspace(ws: Path, resolved: List[ResolvedRef]) -> Tuple[int, int]:
    copied = 0
    skipped = 0
    for rr in resolved:
        if rr.status != "FOUND":
            skipped += 1
            continue
        if rr.source_path is None or rr.dest_path is None:
            skipped += 1
            continue

        try:
            rr.source_path.relative_to(ws)
            if rr.source_path.resolve() == rr.dest_path.resolve():
                skipped += 1
                continue
        except Exception:
            pass

        rr.dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(rr.source_path, rr.dest_path)
        copied += 1
    return copied, skipped

DB_SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  category TEXT,
  base TEXT,
  cfg_path TEXT,
  resolved_path TEXT,
  note TEXT
);

CREATE TABLE IF NOT EXISTS dbc_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dbc_file TEXT,
  name TEXT,
  frame_id INTEGER,
  is_extended INTEGER,
  length INTEGER,
  cycle_time INTEGER,
  senders TEXT,
  comment TEXT
);

CREATE TABLE IF NOT EXISTS dbc_signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  dbc_file TEXT,
  message_name TEXT,
  name TEXT,
  start INTEGER,
  length INTEGER,
  byte_order TEXT,
  is_signed INTEGER,
  scale REAL,
  offset REAL,
  minimum REAL,
  maximum REAL,
  unit TEXT,
  receivers TEXT,
  comment TEXT
);

CREATE TABLE IF NOT EXISTS nodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_file TEXT,
  source_type TEXT,
  name TEXT
);

CREATE TABLE IF NOT EXISTS sysvars (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vsysvar_file TEXT,
  full_name TEXT,
  var_type TEXT,
  initial_value TEXT,
  comment TEXT
);

CREATE TABLE IF NOT EXISTS capl_refs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  capl_file TEXT,
  kind TEXT,
  symbol TEXT,
  line_no INTEGER,
  line_text TEXT
);

CREATE INDEX IF NOT EXISTS idx_dbc_sig_name ON dbc_signals(name);
CREATE INDEX IF NOT EXISTS idx_sysvars_full_name ON sysvars(full_name);
CREATE INDEX IF NOT EXISTS idx_capl_symbol ON capl_refs(symbol);
"""

def open_db(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.executescript(DB_SCHEMA)
    return con

def digest_dbc(con: sqlite3.Connection, dbc_path: Path, log_cb):
    import cantools
    db = cantools.database.load_file(str(dbc_path))

    nodes = []
    if getattr(db, "nodes", None):
        for n in db.nodes:
            nodes.append((str(dbc_path), "dbc", n.name))
    con.executemany("INSERT INTO nodes(source_file, source_type, name) VALUES (?,?,?)", nodes)

    msg_rows = []
    sig_rows = []
    for msg in db.messages:
        senders = ",".join(msg.senders) if msg.senders else ""
        comment = msg.comment or ""
        msg_rows.append((
            str(dbc_path), msg.name, int(msg.frame_id), int(bool(msg.is_extended_frame)),
            int(msg.length), int(msg.cycle_time) if msg.cycle_time is not None else None,
            senders, comment
        ))

        for sig in msg.signals:
            receivers = ",".join(sig.receivers) if sig.receivers else ""
            sig_rows.append((
                str(dbc_path), msg.name, sig.name,
                int(sig.start), int(sig.length),
                str(sig.byte_order),
                int(bool(sig.is_signed)),
                float(sig.scale) if sig.scale is not None else None,
                float(sig.offset) if sig.offset is not None else None,
                float(sig.minimum) if sig.minimum is not None else None,
                float(sig.maximum) if sig.maximum is not None else None,
                sig.unit or "",
                receivers,
                sig.comment or ""
            ))

    con.executemany("""
        INSERT INTO dbc_messages(dbc_file, name, frame_id, is_extended, length, cycle_time, senders, comment)
        VALUES (?,?,?,?,?,?,?,?)
    """, msg_rows)

    con.executemany("""
        INSERT INTO dbc_signals(dbc_file, message_name, name, start, length, byte_order, is_signed, scale, offset,
                                minimum, maximum, unit, receivers, comment)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, sig_rows)

    log_cb(f"DBC digested: {dbc_path.name} ({len(msg_rows)} msgs, {len(sig_rows)} signals)")

def digest_ldf(con: sqlite3.Connection, ldf_path: Path, log_cb):
    import cantools
    try:
        db = cantools.database.load_file(str(ldf_path))
    except Exception as e:
        log_cb(f"LDF parse failed (kept as file only): {ldf_path.name} | {e}")
        return

    nodes = []
    if getattr(db, "nodes", None):
        for n in db.nodes:
            nodes.append((str(ldf_path), "ldf", n.name))
    con.executemany("INSERT INTO nodes(source_file, source_type, name) VALUES (?,?,?)", nodes)

    msg_rows = []
    sig_rows = []
    for msg in getattr(db, "messages", []):
        senders = ",".join(msg.senders) if getattr(msg, "senders", None) else ""
        comment = getattr(msg, "comment", "") or ""
        msg_rows.append((
            str(ldf_path), msg.name, int(msg.frame_id), int(bool(getattr(msg, "is_extended_frame", False))),
            int(msg.length), int(getattr(msg, "cycle_time", 0) or 0),
            senders, comment
        ))
        for sig in getattr(msg, "signals", []):
            receivers = ",".join(sig.receivers) if getattr(sig, "receivers", None) else ""
            sig_rows.append((
                str(ldf_path), msg.name, sig.name,
                int(sig.start), int(sig.length),
                str(sig.byte_order),
                int(bool(sig.is_signed)),
                float(sig.scale) if sig.scale is not None else None,
                float(sig.offset) if sig.offset is not None else None,
                float(sig.minimum) if sig.minimum is not None else None,
                float(sig.maximum) if sig.maximum is not None else None,
                sig.unit or "",
                receivers,
                sig.comment or ""
            ))

    con.executemany("""
        INSERT INTO dbc_messages(dbc_file, name, frame_id, is_extended, length, cycle_time, senders, comment)
        VALUES (?,?,?,?,?,?,?,?)
    """, msg_rows)

    con.executemany("""
        INSERT INTO dbc_signals(dbc_file, message_name, name, start, length, byte_order, is_signed, scale, offset,
                                minimum, maximum, unit, receivers, comment)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, sig_rows)

    log_cb(f"LDF digested: {ldf_path.name} ({len(msg_rows)} frames, {len(sig_rows)} signals)")

def digest_vsysvar(con: sqlite3.Connection, vsysvar_path: Path, log_cb):
    import xml.etree.ElementTree as ET

    raw = vsysvar_path.read_text(encoding="utf-8", errors="ignore")
    try:
        root = ET.fromstring(raw)
    except Exception as e:
        log_cb(f"VSYSVAR parse failed (kept as file only): {vsysvar_path.name} | {e}")
        return

    rows = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag in ("variable", "systemvariable", "sysvar"):
            name = elem.attrib.get("name") or elem.attrib.get("Name") or ""
            if not name:
                continue
            vtype = elem.attrib.get("type") or elem.attrib.get("Type") or ""
            init = elem.attrib.get("initialvalue") or elem.attrib.get("InitialValue") or ""
            comment = elem.attrib.get("comment") or elem.attrib.get("Comment") or ""
            if not comment:
                c = elem.find(".//comment")
                if c is not None and c.text:
                    comment = c.text.strip()
            rows.append((str(vsysvar_path), name, vtype, init, comment))

    if not rows:
        name_re = re.compile(r'\bname="([^"]+)"', re.IGNORECASE)
        seen = set()
        for m in name_re.finditer(raw):
            nm = m.group(1)
            if nm in seen:
                continue
            seen.add(nm)
            rows.append((str(vsysvar_path), nm, "", "", ""))

    con.executemany("""
        INSERT INTO sysvars(vsysvar_file, full_name, var_type, initial_value, comment)
        VALUES (?,?,?,?,?)
    """, rows)

    log_cb(f"VSYSVAR digested: {vsysvar_path.name} ({len(rows)} vars)")

def digest_cdd(con: sqlite3.Connection, cdd_path: Path, log_cb):
    log_cb(f"CDD registered (no deep parse yet): {cdd_path.name}")

CAPL_SIGNALLIKE_RE = re.compile(r'\b([A-Za-z0-9_]+::[A-Za-z0-9_]+::[A-Za-z0-9_]+::[A-Za-z0-9_]+)\b')
CAPL_SYSVAR_RE = re.compile(r'(?:@?sysvar)::[A-Za-z0-9_:\\]+', re.IGNORECASE)
CAPL_HEX_RE = re.compile(r'\b0x[0-9A-Fa-f]{2,8}\b')

def digest_capl_refs(con: sqlite3.Connection, capl_path: Path, log_cb):
    txt = capl_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    rows = []
    for i, line in enumerate(txt, start=1):
        for m in CAPL_SIGNALLIKE_RE.finditer(line):
            rows.append((str(capl_path), "dbc_symbol", m.group(1), i, line.strip()))
        for m in CAPL_SYSVAR_RE.finditer(line):
            rows.append((str(capl_path), "sysvar", m.group(0), i, line.strip()))
        for m in CAPL_HEX_RE.finditer(line):
            rows.append((str(capl_path), "hex", m.group(0), i, line.strip()))

    con.executemany("""
        INSERT INTO capl_refs(capl_file, kind, symbol, line_no, line_text)
        VALUES (?,?,?,?,?)
    """, rows)

    log_cb(f"CAPL scanned: {capl_path.name} ({len(rows)} refs)")

class DigestWorker(QThread):
    progress = pyqtSignal(int)
    log = pyqtSignal(str)
    done = pyqtSignal(bool, str)

    def __init__(self, cfg_path: Path, ws: Path, resolved: List[ResolvedRef]):
        super().__init__()
        self.cfg_path = cfg_path
        self.ws = ws
        self.resolved = resolved

    def run(self):
        try:
            db_path = self.ws / "digest.sqlite"
            con = open_db(db_path)

            file_rows = []
            for rr in self.resolved:
                file_rows.append((
                    rr.ref.category,
                    rr.ref.base,
                    rr.ref.cfg_path,
                    str(rr.source_path) if rr.source_path else "",
                    rr.note
                ))
            con.executemany("""
                INSERT INTO files(category, base, cfg_path, resolved_path, note)
                VALUES (?,?,?,?,?)
            """, file_rows)
            con.commit()

            to_digest = [rr for rr in self.resolved if rr.status == "FOUND" and rr.source_path is not None]
            total = len(to_digest)
            if total == 0:
                self.done.emit(False, "No referenced files were FOUND. Put them in workspace, then re-scan.")
                return

            for idx, rr in enumerate(to_digest, start=1):
                p = rr.source_path
                cat = rr.ref.category

                self.log.emit(f"[{idx}/{total}] Digesting {cat}: {p.name}")
                if cat == "dbc":
                    digest_dbc(con, p, self.log.emit)
                elif cat == "ldf":
                    digest_ldf(con, p, self.log.emit)
                elif cat == "sysvar":
                    digest_vsysvar(con, p, self.log.emit)
                elif cat == "cdd":
                    digest_cdd(con, p, self.log.emit)
                elif cat == "capl":
                    digest_capl_refs(con, p, self.log.emit)
                else:
                    self.log.emit(f"Skipped (not digested): {p.name}")

                con.commit()
                self.progress.emit(int(idx * 100 / total))

            con.close()
            self.done.emit(True, f"Digest done. DB: {db_path}")
        except Exception:
            self.done.emit(False, traceback.format_exc())

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CANoe CFG Digest (DBC/LDF/SYSVAR/CDD/CAPL)")
        self.resize(1100, 720)

        self.cfg_path: Optional[Path] = None
        self.ws_path: Optional[Path] = None
        self.refs: List[FileRef] = []
        self.resolved: List[ResolvedRef] = []

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self._build_setup_tab()
        self._build_digest_tab()
        self._build_search_tab()

    def _build_setup_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        row = QHBoxLayout()
        row.addWidget(QLabel("CFG:"))
        self.cfg_edit = QLineEdit()
        self.cfg_edit.setPlaceholderText(r"C:\path\to\project.cfg")
        row.addWidget(self.cfg_edit, 1)

        browse = QPushButton("Browse")
        browse.clicked.connect(self.browse_cfg)
        row.addWidget(browse)

        parse = QPushButton("Parse CFG")
        parse.clicked.connect(self.parse_cfg_clicked)
        row.addWidget(parse)
        layout.addLayout(row)

        ws_row = QHBoxLayout()
        self.ws_label = QLabel("Workspace: (not created yet)")
        ws_row.addWidget(self.ws_label, 1)

        create_ws = QPushButton("Create Workspace + Folders")
        create_ws.clicked.connect(self.create_workspace_clicked)
        ws_row.addWidget(create_ws)

        copy_found = QPushButton("Copy Found Files into Workspace")
        copy_found.clicked.connect(self.copy_found_clicked)
        ws_row.addWidget(copy_found)

        rescan = QPushButton("Re-scan Workspace")
        rescan.clicked.connect(self.rescan_clicked)
        ws_row.addWidget(rescan)

        layout.addLayout(ws_row)

        self.files_table = QTableWidget(0, 6)
        self.files_table.setHorizontalHeaderLabels(["Category", "Base", "CFG Path", "Resolved Path", "Status", "Note"])
        self.files_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.files_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.files_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.files_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.files_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.files_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.files_table, 1)

        hint = QLabel("Tip: Put missing referenced files into workspace folders (dbc/ldf/sysvar/cdd/capl). Extras are ignored.")
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)

        self.tabs.addTab(tab, "1) Setup")

    def browse_cfg(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select CANoe CFG", "", "CANoe CFG (*.cfg);;All Files (*.*)")
        if path:
            self.cfg_edit.setText(path)

    def parse_cfg_clicked(self):
        p = self.cfg_edit.text().strip()
        if not p:
            QMessageBox.warning(self, "Missing", "Select a .cfg file first.")
            return
        cfg = Path(p)
        if not cfg.exists():
            QMessageBox.critical(self, "Not found", f"CFG not found:\n{cfg}")
            return

        self.cfg_path = cfg
        self.ws_path = workspace_for_cfg(cfg)
        self.ws_label.setText(f"Workspace: {self.ws_path}")

        self.refs = parse_cfg(cfg)
        self.resolved = resolve_refs(cfg, self.refs, self.ws_path)

        self.refresh_table()

        QMessageBox.information(
            self, "Parsed",
            f"Parsed {len(self.refs)} referenced files.\nWorkspace:\n{self.ws_path}\n\nCreate workspace folders, then digest."
        )

    def create_workspace_clicked(self):
        if not self.cfg_path:
            QMessageBox.warning(self, "Missing", "Parse a cfg first.")
            return
        ensure_workspace_folders(self.ws_path)
        QMessageBox.information(self, "Workspace", f"Workspace folders created:\n{self.ws_path}")

    def copy_found_clicked(self):
        if not self.cfg_path:
            QMessageBox.warning(self, "Missing", "Parse a cfg first.")
            return
        copied, skipped = copy_found_to_workspace(self.ws_path, self.resolved)
        self.resolved = resolve_refs(self.cfg_path, self.refs, self.ws_path)
        self.refresh_table()
        QMessageBox.information(self, "Copy", f"Copied: {copied}\nSkipped: {skipped}\n\nRe-scan complete.")

    def rescan_clicked(self):
        if not self.cfg_path:
            QMessageBox.warning(self, "Missing", "Parse a cfg first.")
            return
        self.resolved = resolve_refs(self.cfg_path, self.refs, self.ws_path)
        self.refresh_table()
        QMessageBox.information(self, "Re-scan", "Workspace re-scan done.")

    def refresh_table(self):
        self.files_table.setRowCount(0)
        for rr in self.resolved:
            row = self.files_table.rowCount()
            self.files_table.insertRow(row)
            self._set_cell(row, 0, rr.ref.category)
            self._set_cell(row, 1, rr.ref.base)
            self._set_cell(row, 2, rr.ref.cfg_path)
            self._set_cell(row, 3, str(rr.source_path) if rr.source_path else "")
            self._set_cell(row, 4, rr.status)
            self._set_cell(row, 5, rr.note)

    def _set_cell(self, r, c, text):
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() ^ Qt.ItemFlag.ItemIsEditable)
        self.files_table.setItem(r, c, item)

    def _build_digest_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        row = QHBoxLayout()
        self.start_btn = QPushButton("Start Digest")
        self.start_btn.clicked.connect(self.start_digest)
        row.addWidget(self.start_btn)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        row.addWidget(self.progress, 1)
        layout.addLayout(row)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        layout.addWidget(self.log_box, 1)

        self.tabs.addTab(tab, "2) Digest")

    def start_digest(self):
        if not self.cfg_path or not self.ws_path or not self.resolved:
            QMessageBox.warning(self, "Missing", "Parse cfg first in Setup tab.")
            return

        self.start_btn.setEnabled(False)
        self.progress.setValue(0)
        self.log_box.clear()

        self.worker = DigestWorker(self.cfg_path, self.ws_path, self.resolved)
        self.worker.progress.connect(self.progress.setValue)
        self.worker.log.connect(self._log)
        self.worker.done.connect(self.digest_done)
        self.worker.start()

    def _log(self, msg: str):
        self.log_box.appendPlainText(msg)

    def digest_done(self, ok: bool, msg: str):
        self.start_btn.setEnabled(True)
        if ok:
            QMessageBox.information(self, "Done", msg)
            self._log(msg)
        else:
            QMessageBox.critical(self, "Failed", msg)
            self._log(msg)

    def _build_search_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        row = QHBoxLayout()
        row.addWidget(QLabel("Search:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("signal name / message / sysvar / token")
        row.addWidget(self.search_edit, 1)
        btn = QPushButton("Go")
        btn.clicked.connect(self.search_clicked)
        row.addWidget(btn)
        layout.addLayout(row)

        self.search_table = QTableWidget(0, 5)
        self.search_table.setHorizontalHeaderLabels(["Source", "Type", "Name/Symbol", "File", "Extra"])
        self.search_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.search_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.search_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.search_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.search_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.search_table, 1)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        layout.addWidget(self.detail, 1)

        self.tabs.addTab(tab, "3) Search")

    def search_clicked(self):
        q = self.search_edit.text().strip()
        if not q:
            return
        if not self.ws_path:
            QMessageBox.warning(self, "Missing", "Parse cfg + digest first.")
            return
        db_path = self.ws_path / "digest.sqlite"
        if not db_path.exists():
            QMessageBox.warning(self, "Missing", f"No DB found yet:\n{db_path}\nRun Digest first.")
            return

        con = sqlite3.connect(str(db_path))
        like = f"%{q}%"
        results = []

        for row in con.execute("""
            SELECT 'DBC/LDF' AS src, 'signal' AS typ, name, dbc_file, message_name
            FROM dbc_signals
            WHERE name LIKE ?
            LIMIT 200
        """, (like,)):
            results.append(row)

        for row in con.execute("""
            SELECT 'DBC/LDF' AS src, 'message' AS typ, name, dbc_file, printf('0x%X', frame_id)
            FROM dbc_messages
            WHERE name LIKE ?
            LIMIT 200
        """, (like,)):
            results.append(row)

        for row in con.execute("""
            SELECT 'SYSVAR' AS src, 'sysvar' AS typ, full_name, vsysvar_file, var_type
            FROM sysvars
            WHERE full_name LIKE ?
            LIMIT 200
        """, (like,)):
            results.append(row)

        for row in con.execute("""
            SELECT 'CAPL' AS src, kind AS typ, symbol, capl_file, printf('line %d', line_no)
            FROM capl_refs
            WHERE symbol LIKE ? OR line_text LIKE ?
            LIMIT 300
        """, (like, like)):
            results.append(row)

        con.close()

        self.search_table.setRowCount(0)
        self.detail.clear()

        for r in results:
            row = self.search_table.rowCount()
            self.search_table.insertRow(row)
            for c, v in enumerate(r):
                item = QTableWidgetItem(str(v))
                item.setFlags(item.flags() ^ Qt.ItemFlag.ItemIsEditable)
                self.search_table.setItem(row, c, item)

        self.detail.setPlainText(f"Results: {len(results)} (showing limited rows)\nQuery: {q}")

def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()