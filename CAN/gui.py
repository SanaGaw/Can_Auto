"""
CDD to SQLite Converter – GUI
==============================
Tkinter front-end for cdd_to_sqlite.py.
Tabs:
  • Convert  – parse a .cdd file → SQLite
  • Search   – full-text search across every table / every column in the DB
"""

import sys
import os
import io
import sqlite3
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path


# ── stdout redirector ─────────────────────────────────────────────────────────

class _TextRedirector(io.TextIOBase):
    def __init__(self, widget: tk.Text):
        self._widget = widget

    def write(self, s: str) -> int:
        self._widget.after(0, self._append, s)
        return len(s)

    def _append(self, s: str):
        self._widget.configure(state="normal")
        self._widget.insert("end", s)
        self._widget.see("end")
        self._widget.configure(state="disabled")

    def flush(self):
        pass


# ══════════════════════════════════════════════════════════════════════════════
#  Convert tab  (unchanged)
# ══════════════════════════════════════════════════════════════════════════════

class ConvertTab(ttk.Frame):
    def __init__(self, parent, on_converted):
        super().__init__(parent)
        self._on_converted = on_converted
        self._build()

    def _build(self):
        pad = {"padx": 10, "pady": 6}

        top = ttk.LabelFrame(self, text="Files", padding=10)
        top.pack(fill="x", **pad)
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="Input .cdd file:").grid(row=0, column=0, sticky="w")
        self._input_var = tk.StringVar()
        ttk.Entry(top, textvariable=self._input_var).grid(
            row=0, column=1, sticky="ew", padx=(6, 4))
        ttk.Button(top, text="Browse…", command=self._browse_input).grid(row=0, column=2)

        ttk.Label(top, text="Output .db file:").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        self._output_var = tk.StringVar()
        ttk.Entry(top, textvariable=self._output_var).grid(
            row=1, column=1, sticky="ew", padx=(6, 4), pady=(6, 0))
        ttk.Button(top, text="Browse…", command=self._browse_output).grid(
            row=1, column=2, pady=(6, 0))
        ttk.Label(top, text="(leave blank to derive from input filename)",
                  foreground="grey").grid(row=2, column=1, sticky="w", padx=(6, 0))

        mid = ttk.Frame(self)
        mid.pack(fill="x", padx=10, pady=4)
        self._btn = ttk.Button(mid, text="Convert", command=self._start, width=14)
        self._btn.pack(side="left")
        self._progress = ttk.Progressbar(mid, mode="indeterminate", length=180)
        self._progress.pack(side="left", padx=(10, 0))
        self._status_var = tk.StringVar(value="Ready.")
        ttk.Label(mid, textvariable=self._status_var, foreground="grey").pack(
            side="left", padx=(10, 0))

        lf = ttk.LabelFrame(self, text="Log", padding=6)
        lf.pack(fill="both", expand=True, **pad)
        self._log = tk.Text(lf, state="disabled", wrap="word",
                            font=("Courier", 10), bg="#1e1e1e", fg="#d4d4d4")
        sb = ttk.Scrollbar(lf, command=self._log.yview)
        self._log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._log.pack(fill="both", expand=True)

        br = ttk.Frame(self)
        br.pack(fill="x", padx=10, pady=(0, 8))
        ttk.Button(br, text="Clear log", command=self._clear_log).pack(side="right")

    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="Select CDD file",
            filetypes=[("CANDELA CDD files", "*.cdd"), ("All files", "*.*")])
        if path:
            self._input_var.set(path)
            if not self._output_var.get():
                self._output_var.set(str(Path(path).with_suffix(".db")))

    def _browse_output(self):
        path = filedialog.asksaveasfilename(
            title="Save SQLite database as",
            defaultextension=".db",
            filetypes=[("SQLite databases", "*.db"), ("All files", "*.*")])
        if path:
            self._output_var.set(path)

    def _clear_log(self):
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")

    def _start(self):
        cdd_path = self._input_var.get().strip()
        if not cdd_path:
            messagebox.showwarning("Missing input", "Please select a .cdd input file.")
            return
        if not os.path.isfile(cdd_path):
            messagebox.showerror("File not found", f"Cannot find:\n{cdd_path}")
            return

        db_path = self._output_var.get().strip() or str(Path(cdd_path).with_suffix(".db"))
        self._output_var.set(db_path)

        self._btn.configure(state="disabled")
        self._progress.start(12)
        self._status_var.set("Converting…")
        self._clear_log()

        redirector = _TextRedirector(self._log)
        old_stdout = sys.stdout
        sys.stdout = redirector

        def run():
            try:
                from cdd_to_sqlite import CDDConverter
                CDDConverter(cdd_path, db_path).convert()
                self.after(0, self._on_done, True, db_path)
            except Exception:
                import traceback
                print(traceback.format_exc())
                self.after(0, self._on_done, False, "See log for details.")
            finally:
                sys.stdout = old_stdout

        threading.Thread(target=run, daemon=True).start()

    def _on_done(self, success: bool, detail: str):
        self._progress.stop()
        self._btn.configure(state="normal")
        if success:
            self._status_var.set(f"Done → {detail}")
            self._on_converted(detail)
            messagebox.showinfo("Conversion complete",
                                f"Database written to:\n{detail}")
        else:
            self._status_var.set("Error – see log.")
            messagebox.showerror("Conversion failed", detail)


# ══════════════════════════════════════════════════════════════════════════════
#  Universal DB search engine
# ══════════════════════════════════════════════════════════════════════════════

def _db_full_search(db_path: str, term: str) -> list[dict]:
    """
    Search every text/blob column of every table in db_path for term.
    Returns a list of dicts:
      {
        "table":       str,          # table name
        "matched_col": str,          # column where match was found
        "row_id":      int | None,
        "columns":     [str, ...],   # all column names
        "values":      [val, ...],   # all values for this row
      }
    Term may contain % already; it is NOT wrapped again here.
    """
    results = []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # get all real tables (skip sqlite_ internals and views)
    tables = [
        r[0] for r in
        conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]

    for table in tables:
        col_info = conn.execute(f"PRAGMA table_info(\"{table}\")").fetchall()
        all_cols   = [c[1] for c in col_info]
        # search in every column (cast to text so integers/blobs also match)
        text_cols = [c[1] for c in col_info if c[2].upper() not in ("BLOB",)]

        if not text_cols:
            continue

        where_parts = [f"CAST(\"{c}\" AS TEXT) LIKE ?" for c in text_cols]
        sql = (
            f'SELECT * FROM "{table}" WHERE '
            + " OR ".join(where_parts)
        )
        params = [term] * len(text_cols)

        try:
            rows = conn.execute(sql, params).fetchall()
        except Exception:
            continue

        for row in rows:
            values = list(row)
            # find which column(s) actually matched
            matched = [
                col for col, val in zip(all_cols, values)
                if val is not None and term.strip("%").lower() in str(val).lower()
            ]
            # row_id: use first column if it looks like an id
            row_id = values[0] if all_cols and all_cols[0] == "id" else None
            results.append({
                "table":       table,
                "matched_col": ", ".join(matched) if matched else "—",
                "row_id":      row_id,
                "columns":     all_cols,
                "values":      values,
            })

    conn.close()
    return results


# ── DID input parser ───────────────────────────────────────────────────────────

def _parse_did_input(raw: str):
    """
    Parse a DID from user input.  Returns an integer or None.
      "0x7027"  → explicit hex → 28711
      "7027"    → ≤4 hex chars → treated as hex → 28711
      "28711"   → decimal → 28711
    """
    raw = raw.strip()
    if not raw:
        return None
    lower = raw.lower()
    if lower.startswith("0x"):
        try:
            return int(lower, 16)
        except ValueError:
            return None
    hex_chars = set("0123456789abcdef")
    if 1 <= len(lower) <= 4 and all(c in hex_chars for c in lower):
        try:
            return int(lower, 16)
        except ValueError:
            pass
    try:
        return int(raw, 10)
    except ValueError:
        return None


def _db_did_search(db_path: str, code_int: int) -> list:
    """
    Look up a DID by integer code via diag_identifier.
    Returns a list of dicts (one per matching diag_instance) with
    services and response-field structure included.
    """
    results = []
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT di.id, di.qual, di.name, di.description,
               xi.code_int, xi.code_hex,
               dc.name AS class_name,
               dc.qual AS class_qual
        FROM diag_identifier xi
        JOIN diag_instance di ON di.id = xi.diag_instance_id
        LEFT JOIN diag_class dc ON dc.id = di.diag_class_id
        WHERE xi.id_kind = 'DID' AND xi.code_int = ?
        """,
        (code_int,),
    ).fetchall()

    for row in rows:
        di_id = row["id"]

        svcs = conn.execute(
            """SELECT semantic, shortcut_qual, qual, name
               FROM service WHERE diag_instance_id = ?""",
            (di_id,),
        ).fetchall()

        containers = conn.execute(
            """SELECT id FROM comp_container
               WHERE diag_instance_id = ? AND kind = 'data'""",
            (di_id,),
        ).fetchall()

        fields = []
        for cc in containers:
            rows2 = conn.execute(
                """
                SELECT dobj.position, dobj.name, dobj.qual, dobj.spec,
                       dt.kind  AS dt_kind,
                       dt.bit_length, dt.min_size, dt.max_size,
                       dt.encoding, dt.signed, dt.unit
                FROM data_object dobj
                LEFT JOIN data_type dt ON dt.id = dobj.datatype_id
                WHERE dobj.parent_type = 'comp_container'
                  AND dobj.parent_id = ?
                ORDER BY dobj.position
                """,
                (cc["id"],),
            ).fetchall()
            fields.extend([dict(f) for f in rows2])

        results.append({
            "type":       "did",
            "code_int":   row["code_int"],
            "code_hex":   row["code_hex"],
            "di_id":      di_id,
            "di_qual":    row["qual"] or "",
            "di_name":    row["name"] or "",
            "di_desc":    row["description"] or "",
            "class_name": row["class_name"] or "",
            "class_qual": row["class_qual"] or "",
            "services":   [dict(s) for s in svcs],
            "fields":     fields,
        })

    conn.close()
    return results


# ══════════════════════════════════════════════════════════════════════════════
#  Search tab
# ══════════════════════════════════════════════════════════════════════════════

# Label for each known table to show in the "Source" column
_TABLE_LABELS = {
    "diag_instance":              "Diagnostic Instance",
    "diag_class":                 "Diagnostic Class",
    "service":                    "Service",
    "data_object":                "Data Object",
    "data_type":                  "Data Type",
    "text_map":                   "Text Map (enum)",
    "struct_member":              "Struct Member",
    "muxdt_case":                 "MUX Case",
    "muxdt_case_member":          "MUX Case Member",
    "neg_response_code":          "NRC",
    "protocol_service":           "Protocol Service",
    "protocol_service_component": "Protocol Svc Component",
    "state_group":                "State Group",
    "state":                      "State",
    "target_group":               "Target Group",
    "dcl_template":               "DCL Template",
    "dcl_service_template":       "DCL Service Template",
    "ecu":                        "ECU",
    "ecu_variant":                "ECU Variant",
    "ecudoc":                     "ECU Document",
    "comp_container":             "Comp Container",
    "author":                     "Author",
    "history_item":               "History Item",
    "attr_category":              "Attribute Category",
    "external_storage_item":      "External Storage Item",
    "diag_static_value":          "Static Value (DID/param)",
    "diag_identifier":            "DID / DTC Identifier",
}

# For each table, which column to show as the "key" field in the results row
_TABLE_KEY = {
    "diag_instance":              ("qual", "name"),
    "diag_class":                 ("qual", "name"),
    "service":                    ("qual", "name"),
    "data_object":                ("qual", "name"),
    "data_type":                  ("qual", "name"),
    "text_map":                   ("label", "range_start"),
    "struct_member":              ("qual", "name"),
    "muxdt_case":                 ("oid", "range_start"),
    "muxdt_case_member":          ("qual", "name"),
    "neg_response_code":          ("qual", "hex_value"),
    "protocol_service":           ("qual", "name"),
    "protocol_service_component": ("comp_kind", "msg_type"),
    "state_group":                ("qual", "name"),
    "state":                      ("qual", "name"),
    "target_group":               ("qual", "name"),
    "dcl_template":               ("qual", "name"),
    "dcl_service_template":       ("qual", "name"),
    "ecu":                        ("qual", "name"),
    "ecu_variant":                ("qual", "name"),
    "ecudoc":                     ("oid", "doctype"),
    "author":                     ("qual", "name"),
    "attr_category":              ("qual", "name"),
    "external_storage_item":      ("name", "filename"),
    "diag_static_value":          ("shstaticref", "value_hex"),
    "diag_identifier":            ("id_kind", "code_hex"),
}


def _get_key(hit: dict) -> tuple[str, str]:
    """Return (key1, key2) display values for a search hit."""
    cols  = hit["columns"]
    vals  = hit["values"]
    table = hit["table"]
    key_fields = _TABLE_KEY.get(table, (cols[1] if len(cols) > 1 else cols[0], ""))
    def _pick(field):
        if field in cols:
            v = vals[cols.index(field)]
            return str(v) if v is not None else ""
        return ""
    return _pick(key_fields[0]), _pick(key_fields[1] if len(key_fields) > 1 else "")


class SearchTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self._db_var      = tk.StringVar()
        self._query_var   = tk.StringVar()
        self._search_mode = tk.StringVar(value="text")
        self._count_var   = tk.StringVar(value="")
        self._hits: list[dict] = []
        self._build()

    def set_db(self, path: str):
        self._db_var.set(path)

    # ── layout ────────────────────────────────────────────────────────────────

    def _build(self):
        pad = {"padx": 10, "pady": 6}

        # DB selector
        db_row = ttk.LabelFrame(self, text="Database", padding=8)
        db_row.pack(fill="x", **pad)
        db_row.columnconfigure(1, weight=1)
        ttk.Label(db_row, text=".db file:").grid(row=0, column=0, sticky="w")
        ttk.Entry(db_row, textvariable=self._db_var).grid(
            row=0, column=1, sticky="ew", padx=(6, 4))
        ttk.Button(db_row, text="Browse…", command=self._browse_db).grid(row=0, column=2)

        # Query bar
        q_row = ttk.Frame(self)
        q_row.pack(fill="x", padx=10, pady=(4, 2))
        q_row.columnconfigure(1, weight=1)

        ttk.Label(q_row, text="Search:").grid(row=0, column=0, sticky="w")
        self._entry = ttk.Entry(q_row, textvariable=self._query_var, font=("", 11))
        self._entry.grid(row=0, column=1, sticky="ew", padx=(8, 6))
        self._entry.bind("<Return>", lambda _: self._do_search())
        self._search_btn = ttk.Button(q_row, text="Search", command=self._do_search, width=12)
        self._search_btn.grid(row=0, column=2)

        ttk.Label(q_row,
                  text="Searches all tables and all columns  •  case-insensitive  •  * = wildcard",
                  foreground="grey").grid(row=1, column=1, sticky="w", padx=(8, 0), pady=(2, 0))

        # Search mode selector
        mode_frame = ttk.Frame(q_row)
        mode_frame.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(4, 2))
        ttk.Radiobutton(mode_frame, text="Full-text search",
                        variable=self._search_mode, value="text").pack(side="left")
        ttk.Radiobutton(mode_frame, text="Smart DID lookup",
                        variable=self._search_mode, value="did").pack(side="left", padx=(12, 0))
        ttk.Label(mode_frame, text="(hex: 0x7027 / 7027  or  dec: 28711)",
                  foreground="grey").pack(side="left", padx=(8, 0))

        # Progress bar (hidden until search runs)
        self._srch_progress = ttk.Progressbar(self, mode="indeterminate", length=300)
        self._srch_progress.pack(fill="x", padx=10, pady=2)
        self._srch_progress.pack_forget()   # hide initially

        # Results treeview
        res_frame = ttk.LabelFrame(self, text="Results", padding=6)
        res_frame.pack(fill="both", expand=True, **pad)
        res_frame.rowconfigure(0, weight=1)
        res_frame.columnconfigure(0, weight=1)

        COLS = ("Source Table", "Row ID", "Key / Qualifier", "Name / Value", "Matched In")
        self._tree = ttk.Treeview(res_frame, columns=COLS, show="headings",
                                  selectmode="browse")
        col_widths = {
            "Source Table":   160,
            "Row ID":          55,
            "Key / Qualifier": 160,
            "Name / Value":    220,
            "Matched In":      160,
        }
        for col in COLS:
            self._tree.heading(col, text=col,
                               command=lambda c=col: self._sort_tree(c))
            self._tree.column(col, width=col_widths[col], minwidth=50, stretch=True)

        vsb = ttk.Scrollbar(res_frame, orient="vertical",   command=self._tree.yview)
        hsb = ttk.Scrollbar(res_frame, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self._tree.bind("<<TreeviewSelect>>", self._on_select)

        self._count_var = tk.StringVar(value="")
        ttk.Label(res_frame, textvariable=self._count_var,
                  foreground="grey").grid(row=2, column=0, sticky="w", pady=(4, 0))

        # Detail panel
        detail_frame = ttk.LabelFrame(self, text="Full Row Detail", padding=6)
        detail_frame.pack(fill="x", padx=10, pady=(0, 8))

        self._detail = tk.Text(detail_frame, height=8, state="disabled",
                               wrap="none", font=("Courier", 9),
                               bg="#f8f8f8", relief="flat")
        dsb_v = ttk.Scrollbar(detail_frame, orient="vertical",   command=self._detail.yview)
        dsb_h = ttk.Scrollbar(detail_frame, orient="horizontal", command=self._detail.xview)
        self._detail.configure(yscrollcommand=dsb_v.set, xscrollcommand=dsb_h.set)
        dsb_v.pack(side="right",  fill="y")
        dsb_h.pack(side="bottom", fill="x")
        self._detail.pack(fill="both", expand=True)

    # ── helpers ───────────────────────────────────────────────────────────────

    def _browse_db(self):
        path = filedialog.askopenfilename(
            title="Select SQLite database",
            filetypes=[("SQLite databases", "*.db *.sqlite"), ("All files", "*.*")])
        if path:
            self._db_var.set(path)

    def _sort_tree(self, col):
        items = [(self._tree.set(i, col), i) for i in self._tree.get_children()]
        items.sort(key=lambda x: x[0].lower())
        for idx, (_, iid) in enumerate(items):
            self._tree.move(iid, "", idx)

    # ── search ────────────────────────────────────────────────────────────────

    def _do_search(self):
        db_path = self._db_var.get().strip()
        if not db_path:
            messagebox.showwarning("No database", "Please select or convert a .db file first.")
            return
        if not os.path.isfile(db_path):
            messagebox.showerror("File not found", f"Cannot find:\n{db_path}")
            return

        raw = self._query_var.get().strip()

        # DID mode – delegate before the full-text path
        if self._search_mode.get() == "did":
            self._do_did_search(db_path, raw)
            return

        # empty → match everything
        term = "%" if not raw else "%" + raw.replace("*", "%") + "%"

        # clear old results
        self._tree.delete(*self._tree.get_children())
        self._hits.clear()
        self._count_var.set("Searching…")
        self._search_btn.configure(state="disabled")
        self._srch_progress.pack(fill="x", padx=10, pady=2)
        self._srch_progress.start(10)

        def run():
            try:
                hits = _db_full_search(db_path, term)
            except Exception as exc:
                self.after(0, self._on_search_error, str(exc))
                return
            self.after(0, self._populate, hits)

        threading.Thread(target=run, daemon=True).start()

    def _on_search_error(self, msg: str):
        self._srch_progress.stop()
        self._srch_progress.pack_forget()
        self._search_btn.configure(state="normal")
        self._count_var.set("Error.")
        messagebox.showerror("Search error", msg)

    def _populate(self, hits: list[dict]):
        self._srch_progress.stop()
        self._srch_progress.pack_forget()
        self._search_btn.configure(state="normal")

        self._hits = hits
        for hit in hits:
            label   = _TABLE_LABELS.get(hit["table"], hit["table"])
            key1, key2 = _get_key(hit)
            row_id  = str(hit["row_id"]) if hit["row_id"] is not None else ""
            self._tree.insert("", "end", values=(
                label,
                row_id,
                key1,
                key2,
                hit["matched_col"],
            ))

        n = len(hits)
        self._count_var.set(f"{n} result{'s' if n != 1 else ''} found.")

    # ── DID lookup ───────────────────────────────────────────────────────────

    def _do_did_search(self, db_path: str, raw: str):
        code_int = _parse_did_input(raw)
        if code_int is None:
            messagebox.showwarning(
                "Invalid DID",
                f"Cannot parse '{raw}' as a DID.\n\n"
                "Accepted formats:\n"
                "  0x7027   (hex with prefix)\n"
                "  7027     (≤ 4 hex digits → treated as hex)\n"
                "  28711    (decimal)",
            )
            return

        self._tree.delete(*self._tree.get_children())
        self._hits.clear()
        self._count_var.set("Searching DID…")
        self._search_btn.configure(state="disabled")
        self._srch_progress.pack(fill="x", padx=10, pady=2)
        self._srch_progress.start(10)

        assert code_int is not None  # guarded above; helps type-checkers inside closure
        def run():
            try:
                hits = _db_did_search(db_path, code_int)
            except Exception as exc:
                self.after(0, self._on_search_error, str(exc))
                return
            self.after(0, self._populate_did, hits, code_int)

        threading.Thread(target=run, daemon=True).start()

    def _populate_did(self, hits: list, code_int: int):
        self._srch_progress.stop()
        self._srch_progress.pack_forget()
        self._search_btn.configure(state="normal")
        self._hits = hits

        if not hits:
            self._count_var.set(
                f"DID 0x{code_int:04X} ({code_int} dec): not found. "
                "Re-import the CDD to populate diag_identifier."
            )
            return

        for hit in hits:
            svc_summary = ", ".join(
                s.get("semantic") or s.get("qual") or "?"
                for s in hit["services"]
            ) or "—"
            self._tree.insert("", "end", values=(
                "DID Match",
                str(hit["di_id"]),
                hit["code_hex"],
                hit["di_qual"] or hit["di_name"],
                svc_summary,
            ))

        n = len(hits)
        self._count_var.set(
            f"DID 0x{code_int:04X} ({code_int} dec): "
            f"{n} instance{'s' if n != 1 else ''} found.  "
            "Click a row for structure."
        )

    def _format_did_detail(self, hit: dict) -> list:
        lines = []
        lines.append(f"  DID   : {hit['code_hex']}  ({hit['code_int']} dec)")
        lines.append(f"  Qual  : {hit['di_qual']}")
        lines.append(f"  Name  : {hit['di_name']}")
        if hit["di_desc"]:
            lines.append(f"  Desc  : {hit['di_desc']}")
        cls = hit["class_qual"] or hit["class_name"]
        if cls:
            lines.append(f"  Class : {cls}")
        lines.append("")

        if hit["services"]:
            lines.append("  Services:")
            for s in hit["services"]:
                sem   = s.get("semantic") or "—"
                squal = s.get("shortcut_qual") or s.get("qual") or "—"
                lines.append(f"    {sem:<24}  {squal}")
        else:
            lines.append("  Services: (none)")
        lines.append("")

        if hit["fields"]:
            lines.append("  Response fields (byte structure):")
            for f in hit["fields"]:
                pos  = f.get("position") if f.get("position") is not None else "?"
                name = f.get("name") or f.get("qual") or "—"
                kind = f.get("dt_kind") or "?"
                bl   = f.get("bit_length")
                unit = f.get("unit") or ""
                spec = f.get("spec") or ""
                parts = [kind]
                if bl:
                    parts.append(f"{bl} bit")
                if unit:
                    parts.append(unit)
                if spec:
                    parts.append(f"spec={spec}")
                lines.append(f"    [{pos:>3}]  {name:<30}  ({', '.join(parts)})")
        else:
            lines.append("  Response fields: (none – data objects not yet linked in DB)")

        return lines

    # ── detail panel ─────────────────────────────────────────────────────────

    def _on_select(self, _event=None):
        sel = self._tree.selection()
        if not sel:
            return
        idx = self._tree.index(sel[0])
        if idx >= len(self._hits):
            return
        hit = self._hits[idx]

        if hit.get("type") == "did":
            lines = self._format_did_detail(hit)
        else:
            lines = [f"  Table : {hit['table']}", ""]
            max_len = max((len(c) for c in hit["columns"]), default=10)
            for col, val in zip(hit["columns"], hit["values"]):
                marker = " ◀" if col in hit["matched_col"] else ""
                lines.append(f"  {col:<{max_len}}  {val}{marker}")

        self._detail.configure(state="normal")
        self._detail.delete("1.0", "end")
        self._detail.insert("end", "\n".join(lines))
        self._detail.configure(state="disabled")


# ══════════════════════════════════════════════════════════════════════════════
#  Main App window
# ══════════════════════════════════════════════════════════════════════════════

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CDD → SQLite Converter")
        self.resizable(True, True)
        self.minsize(700, 520)
        self._build_ui()
        self._center()

    def _center(self):
        self.update_idletasks()
        w, h = 960, 680
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{(sw-w)//2}+{(sh-h)//2}")

    def _build_ui(self):
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=6, pady=6)

        self._search_tab  = SearchTab(nb)
        self._convert_tab = ConvertTab(nb, on_converted=self._on_converted)

        nb.add(self._convert_tab, text="  Convert  ")
        nb.add(self._search_tab,  text="  Search   ")

    def _on_converted(self, db_path: str):
        self._search_tab.set_db(db_path)


# ── entry point ───────────────────────────────────────────────────────────────

def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
