"""
CAN Knowledge DB — GUI
PyQt6 tab-based interface for building, browsing, and searching the CAN knowledge database.
"""
import sys
import io
import json
import sqlite3
from pathlib import Path

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView,
    QPushButton, QLineEdit, QTextEdit, QLabel, QFileDialog,
    QSplitter, QStatusBar, QGroupBox, QListWidget, QListWidgetItem,
    QAbstractItemView, QMessageBox, QComboBox
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QColor

# Backend imports from CAN_Test.py
from CAN_Test import (
    connect_db, init_schema, scan_and_build, query_signal,
    rebuild_fts, heuristic_links
)

# ─────────────────────────────────────────────
# Stylesheet (matches CANLab design language)
# ─────────────────────────────────────────────
STYLESHEET = """
QWidget {
    font-family: Arial;
    font-size: 13px;
}
QMainWindow {
    background-color: #F5F5F5;
}
QTabWidget::pane {
    border: 1px solid #BDBDBD;
    border-radius: 4px;
    background-color: #FFFFFF;
}
QTabBar::tab {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F6F6F6, stop:1 #E0E0E0);
    border: 1px solid #888;
    border-bottom: none;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    padding: 6px 18px;
    margin-right: 2px;
    min-width: 100px;
    font-weight: bold;
}
QTabBar::tab:selected {
    background: #FFFFFF;
    border-bottom: 1px solid #FFFFFF;
    color: #0078D7;
}
QTabBar::tab:hover:!selected {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EAF6FF, stop:1 #D9F0FF);
}
QGroupBox {
    background-color: #F0F0F0;
    border: 1px solid #BDBDBD;
    border-radius: 5px;
    margin-top: 1.2ex;
    padding-top: 10px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 5px;
    font-weight: bold;
    color: #333;
}
QPushButton {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F6F6F6, stop:1 #E0E0E0);
    border: 1px solid #888888;
    border-radius: 3px;
    min-height: 25px;
    min-width: 80px;
    padding: 3px 12px;
    font-weight: bold;
}
QPushButton:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EAF6FF, stop:1 #D9F0FF);
    border-color: #0078D7;
}
QPushButton:pressed {
    background-color: #D9D9D9;
    border-style: inset;
}
QPushButton#buildBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #5cb85c, stop:1 #449d44);
    color: white;
    border-color: #398439;
    min-width: 120px;
    font-size: 14px;
}
QPushButton#buildBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #6fcf6f, stop:1 #55b855);
}
QPushButton#lookupBtn {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0078D7, stop:1 #005A9E);
    color: white;
    border-color: #004578;
    min-width: 100px;
    font-size: 13px;
}
QPushButton#lookupBtn:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1A8FE8, stop:1 #0078D7);
}
QLineEdit {
    background-color: white;
    border: 1px solid #ACACAC;
    border-radius: 3px;
    min-height: 24px;
    padding: 2px 6px;
}
QLineEdit:focus {
    border: 1px solid #0078D7;
}
QTextEdit#logPanel {
    background-color: #1E1E1E;
    color: #D4D4D4;
    font-family: Consolas, 'Courier New', monospace;
    font-size: 12px;
    border: 1px solid #333;
    border-radius: 3px;
}
QTextEdit#detailPanel {
    background-color: #1E1E2E;
    color: #CDD6F4;
    font-family: Consolas, 'Courier New', monospace;
    font-size: 12px;
    border: 1px solid #45475A;
    border-radius: 3px;
}
QTableWidget {
    gridline-color: #E0E0E0;
    alternate-background-color: #F7F9FC;
    selection-background-color: #CCE5FF;
    selection-color: #000;
}
QHeaderView::section {
    background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #F0F0F0, stop:1 #DCDCDC);
    border: 1px solid #C0C0C0;
    padding: 4px 8px;
    font-weight: bold;
    font-size: 12px;
    color: #333;
}
QListWidget {
    background-color: white;
    border: 1px solid #ACACAC;
    border-radius: 3px;
}
QListWidget::item {
    padding: 4px 8px;
}
QListWidget::item:selected {
    background-color: #CCE5FF;
    color: #000;
}
QStatusBar {
    background-color: #E8E8E8;
    border-top: 1px solid #BDBDBD;
}
QStatusBar::item {
    border: none;
}
QLabel#statsLabel {
    font-weight: bold;
    color: #0078D7;
    padding: 2px 8px;
}
QLabel#sectionTitle {
    font-weight: bold;
    font-size: 13px;
    color: #333;
    padding: 6px 4px 2px 4px;
    border-bottom: 2px solid #0078D7;
    margin-bottom: 4px;
}
"""

DB_PATH = Path(__file__).parent / "can_knowledge.db"

DEFAULT_FOLDERS = [
    r"C:\Users\mibnouba\OneDrive - Capgemini\Bureau\dbc",
    r"C:\Users\mibnouba\OneDrive - Capgemini\Bureau\sysvar",
    r"C:\Users\mibnouba\OneDrive - Capgemini\Bureau",  # Excel/DTC files
]


# ─────────────────────────────────────────────
# Worker thread for DB build (non-blocking)
# ─────────────────────────────────────────────
class BuildWorker(QThread):
    log = pyqtSignal(str)
    finished_ok = pyqtSignal()
    finished_err = pyqtSignal(str)

    def __init__(self, folders: list[Path], db_path: Path):
        super().__init__()
        self.folders = folders
        self.db_path = db_path

    def run(self):
        old_stdout = sys.stdout
        sys.stdout = _SignalWriter(self.log)
        try:
            scan_and_build(self.folders, self.db_path, do_links=True)
            self.finished_ok.emit()
        except Exception as e:
            self.finished_err.emit(str(e))
        finally:
            sys.stdout = old_stdout


class _SignalWriter(io.TextIOBase):
    """Redirect writes to a Qt signal."""
    def __init__(self, signal):
        super().__init__()
        self._signal = signal

    def write(self, text):
        if text and text.strip():
            self._signal.emit(text.rstrip())
        return len(text) if text else 0

    def flush(self):
        pass


# ─────────────────────────────────────────────
# Main Window
# ─────────────────────────────────────────────
class KnowledgeGUI(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CAN Knowledge DB")
        self.setGeometry(80, 80, 1300, 850)
        self.setStyleSheet(STYLESHEET)
        self._worker = None
        self._db_con = None

        self._build_ui()
        self._create_status_bar()

        # Auto-load DB if it exists
        if DB_PATH.exists():
            self._open_db()
            self._refresh_all_tables()

    # ── UI construction ──────────────────────
    def _build_ui(self):
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.tabs.addTab(self._build_sources_tab(), "📂  Sources")
        self.tabs.addTab(self._build_lookup_tab(), "🔎  Signal Lookup")
        self.tabs.addTab(self._build_messages_tab(), "📡  Messages && Signals")
        self.tabs.addTab(self._build_sysvars_tab(), "⚙  System Variables")
        self.tabs.addTab(self._build_search_tab(), "🔍  Search")

    # ── Tab 1: Sources ───────────────────────
    def _build_sources_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)

        # Folder list
        grp = QGroupBox("Source Folders  (DBC, VSYSVAR, and Excel/DTC)")
        grp_layout = QVBoxLayout(grp)

        self.folder_list = QListWidget()
        self.folder_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for f in DEFAULT_FOLDERS:
            if Path(f).exists():
                self.folder_list.addItem(f)
        grp_layout.addWidget(self.folder_list)

        btn_row = QHBoxLayout()
        btn_add = QPushButton("Add Folder")
        btn_add.clicked.connect(self._add_folder)
        btn_remove = QPushButton("Remove")
        btn_remove.clicked.connect(self._remove_folder)
        btn_row.addWidget(btn_add)
        btn_row.addWidget(btn_remove)
        btn_row.addStretch()

        self.build_btn = QPushButton("▶  Build / Refresh DB")
        self.build_btn.setObjectName("buildBtn")
        self.build_btn.clicked.connect(self._start_build)
        btn_row.addWidget(self.build_btn)
        grp_layout.addLayout(btn_row)

        layout.addWidget(grp)

        # Log panel
        log_grp = QGroupBox("Ingestion Log")
        log_layout = QVBoxLayout(log_grp)
        self.log_text = QTextEdit()
        self.log_text.setObjectName("logPanel")
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 11))
        log_layout.addWidget(self.log_text)
        layout.addWidget(log_grp, stretch=1)

        # Stats bar
        self.stats_label = QLabel("")
        self.stats_label.setObjectName("statsLabel")
        layout.addWidget(self.stats_label)

        return w

    # ── Tab 2: Signal Lookup ─────────────────
    def _build_lookup_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)

        # Search bar
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Signal Name:"))
        self.lookup_input = QLineEdit()
        self.lookup_input.setPlaceholderText("Enter a signal name to lookup across DBC, Sysvars, DTC/Cal...")
        self.lookup_input.returnPressed.connect(self._do_lookup)
        search_row.addWidget(self.lookup_input, stretch=1)
        btn_lookup = QPushButton("🔎  Lookup")
        btn_lookup.setObjectName("lookupBtn")
        btn_lookup.clicked.connect(self._do_lookup)
        search_row.addWidget(btn_lookup)
        layout.addLayout(search_row)

        # Autocomplete suggestion combo
        suggest_row = QHBoxLayout()
        suggest_row.addWidget(QLabel("Suggestions:"))
        self.lookup_suggestions = QComboBox()
        self.lookup_suggestions.setMinimumWidth(400)
        self.lookup_suggestions.activated.connect(self._on_suggestion_selected)
        suggest_row.addWidget(self.lookup_suggestions, stretch=1)
        suggest_row.addStretch()
        layout.addLayout(suggest_row)

        self.lookup_input.textChanged.connect(self._update_suggestions)

        # Results area — splitter with 3 sections
        splitter = QSplitter(Qt.Orientation.Vertical)

        # 1) DBC Signal Info table
        dbc_container = QWidget()
        dbc_layout = QVBoxLayout(dbc_container)
        dbc_layout.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel("📡  DBC Signal Details")
        lbl.setObjectName("sectionTitle")
        dbc_layout.addWidget(lbl)

        self.lookup_sig_table = QTableWidget()
        self.lookup_sig_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lookup_sig_table.setAlternatingRowColors(True)
        self.lookup_sig_table.setSortingEnabled(True)
        self.lookup_sig_table.setColumnCount(18)
        self.lookup_sig_table.setHorizontalHeaderLabels([
            "DBC File", "Message", "Frame ID", "DLC", "Cycle (ms)", "Sender",
            "Signal", "Start Bit", "Length", "Byte Order", "Signed",
            "Scale", "Offset", "Min", "Max", "Unit", "Comment", "Choices"
        ])
        hdr = self.lookup_sig_table.horizontalHeader()
        for i in range(18):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(16, QHeaderView.ResizeMode.Stretch)
        splitter.addWidget(dbc_container)
        dbc_layout.addWidget(self.lookup_sig_table)

        # 2) Linked Sysvars table
        sv_container = QWidget()
        sv_layout = QVBoxLayout(sv_container)
        sv_layout.setContentsMargins(0, 0, 0, 0)
        lbl2 = QLabel("⚙  Linked System Variables")
        lbl2.setObjectName("sectionTitle")
        sv_layout.addWidget(lbl2)

        self.lookup_sysvar_table = QTableWidget()
        self.lookup_sysvar_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lookup_sysvar_table.setAlternatingRowColors(True)
        self.lookup_sysvar_table.setSortingEnabled(True)
        self.lookup_sysvar_table.setColumnCount(8)
        self.lookup_sysvar_table.setHorizontalHeaderLabels([
            "File", "Full Path", "Name", "Data Type", "Unit",
            "Comment", "Confidence", "Evidence"
        ])
        sv_hdr = self.lookup_sysvar_table.horizontalHeader()
        sv_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        sv_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        sv_hdr.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        sv_layout.addWidget(self.lookup_sysvar_table)

        # --- Sysvar children / measurements (details when clicking a sysvar row) ---
        self.lookup_sysvar_detail_label = QLabel("📈  Measurements / Children")
        self.lookup_sysvar_detail_label.setStyleSheet("font-weight: bold; color: #555; padding: 4px;")
        sv_layout.addWidget(self.lookup_sysvar_detail_label)

        self.lookup_sysvar_detail_table = QTableWidget()
        self.lookup_sysvar_detail_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lookup_sysvar_detail_table.setAlternatingRowColors(True)
        self.lookup_sysvar_detail_table.setSortingEnabled(True)
        self.lookup_sysvar_detail_table.setColumnCount(5)
        self.lookup_sysvar_detail_table.setHorizontalHeaderLabels([
            "Full Path", "Name", "Data Type", "Unit", "Comment"
        ])
        d_hdr = self.lookup_sysvar_detail_table.horizontalHeader()
        d_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, 5):
            d_hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)

        sv_layout.addWidget(self.lookup_sysvar_detail_table)

        # when selecting a sysvar row, show its children measurements
        self.lookup_sysvar_table.itemSelectionChanged.connect(self._on_lookup_sysvar_selected)

        splitter.addWidget(sv_container)

        # 3) Linked Cal / DTC table
        cal_container = QWidget()
        cal_layout = QVBoxLayout(cal_container)
        cal_layout.setContentsMargins(0, 0, 0, 0)
        lbl3 = QLabel("📋  Linked DTC / Calibration Data")
        lbl3.setObjectName("sectionTitle")
        cal_layout.addWidget(lbl3)

        self.lookup_cal_table = QTableWidget()
        self.lookup_cal_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lookup_cal_table.setAlternatingRowColors(True)
        self.lookup_cal_table.setColumnCount(3)
        self.lookup_cal_table.setHorizontalHeaderLabels([
            "Cal / DTC Key", "Confidence", "Evidence"
        ])
        cal_hdr = self.lookup_cal_table.horizontalHeader()
        cal_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        cal_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        cal_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        cal_layout.addWidget(self.lookup_cal_table)
        splitter.addWidget(cal_container)

        splitter.setSizes([300, 200, 200])
        layout.addWidget(splitter, stretch=1)

        # Status
        self.lookup_status = QLabel("")
        self.lookup_status.setStyleSheet("color: #555; padding: 4px; font-style: italic;")
        layout.addWidget(self.lookup_status)

        return w

    # ── Tab 3: Messages & Signals ────────────
    def _build_messages_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)

        # Filter
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter:"))
        self.msg_filter = QLineEdit()
        self.msg_filter.setPlaceholderText("Type to filter messages by name, ID, or sender...")
        self.msg_filter.textChanged.connect(self._filter_messages)
        filter_row.addWidget(self.msg_filter)
        layout.addLayout(filter_row)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # Messages table
        self.msg_table = QTableWidget()
        self.msg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.msg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.msg_table.setAlternatingRowColors(True)
        self.msg_table.setSortingEnabled(True)
        self.msg_table.setColumnCount(7)
        self.msg_table.setHorizontalHeaderLabels([
            "Message Name", "Frame ID (hex)", "Frame ID (dec)", "DLC",
            "Cycle Time (ms)", "Sender", "DBC File"
        ])
        hdr = self.msg_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, 7):
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.msg_table.itemSelectionChanged.connect(self._on_message_selected)
        splitter.addWidget(self.msg_table)

        # Signals table
        sig_container = QWidget()
        sig_layout = QVBoxLayout(sig_container)
        sig_layout.setContentsMargins(0, 0, 0, 0)
        self.sig_label = QLabel("Signals — select a message above")
        self.sig_label.setStyleSheet("font-weight: bold; color: #555; padding: 4px;")
        sig_layout.addWidget(self.sig_label)

        self.sig_table = QTableWidget()
        self.sig_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sig_table.setAlternatingRowColors(True)
        self.sig_table.setSortingEnabled(True)
        self.sig_table.setColumnCount(11)
        self.sig_table.setHorizontalHeaderLabels([
            "Signal Name", "Start Bit", "Length", "Byte Order", "Signed",
            "Scale", "Offset", "Min", "Max", "Unit", "Choices"
        ])
        sig_hdr = self.sig_table.horizontalHeader()
        sig_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, 11):
            sig_hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)

        # Double-click signal to lookup
        self.sig_table.doubleClicked.connect(self._signal_double_click_lookup)

        sig_layout.addWidget(self.sig_table)
        splitter.addWidget(sig_container)

        splitter.setSizes([400, 300])
        layout.addWidget(splitter)
        return w

    # ── Tab 4: System Variables ──────────────
    def _build_sysvars_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter:"))
        self.sysvar_filter = QLineEdit()
        self.sysvar_filter.setPlaceholderText("Type to filter system variables...")
        self.sysvar_filter.textChanged.connect(self._filter_sysvars)
        filter_row.addWidget(self.sysvar_filter)
        layout.addLayout(filter_row)

        self.sysvar_table = QTableWidget()
        self.sysvar_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sysvar_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sysvar_table.setAlternatingRowColors(True)
        self.sysvar_table.setSortingEnabled(True)
        self.sysvar_table.setColumnCount(5)
        self.sysvar_table.setHorizontalHeaderLabels([
            "File", "Full Path", "Name", "Data Type", "Unit"
        ])
        hdr = self.sysvar_table.horizontalHeader()
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i in [0, 2, 3, 4]:
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.sysvar_table)
        return w

    # ── Tab 5: Search ────────────────────────
    def _build_search_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Search:"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Enter signal name, sysvar path, or keyword...")
        self.search_input.returnPressed.connect(self._do_search)
        search_row.addWidget(self.search_input)
        btn_search = QPushButton("Search")
        btn_search.clicked.connect(self._do_search)
        search_row.addWidget(btn_search)
        layout.addLayout(search_row)

        self.search_table = QTableWidget()
        self.search_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.search_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.search_table.setAlternatingRowColors(True)
        self.search_table.setSortingEnabled(True)
        self.search_table.setColumnCount(5)
        self.search_table.setHorizontalHeaderLabels([
            "Type", "Source", "Name / Path", "Detail", "Extra"
        ])
        hdr = self.search_table.horizontalHeader()
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for i in [0, 1, 3, 4]:
            hdr.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.search_table)

        self.search_status = QLabel("")
        self.search_status.setStyleSheet("color: #666; padding: 2px;")
        layout.addWidget(self.search_status)
        return w

    # ── Status bar ───────────────────────────
    def _create_status_bar(self):
        sb = QStatusBar()
        self.setStatusBar(sb)
        self.sb_label = QLabel("Ready")
        self.sb_label.setStyleSheet("font-weight: bold;")
        sb.addPermanentWidget(self.sb_label)

    # ── DB helpers ───────────────────────────
    def _open_db(self):
        if self._db_con:
            try:
                self._db_con.close()
            except Exception:
                pass
        self._db_con = sqlite3.connect(str(DB_PATH))

    def _db(self) -> sqlite3.Connection:
        if not self._db_con:
            self._open_db()
        return self._db_con

    # ── Sources tab actions ──────────────────
    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Source Folder")
        if folder:
            for i in range(self.folder_list.count()):
                if self.folder_list.item(i).text() == folder:
                    return
            self.folder_list.addItem(folder)

    def _remove_folder(self):
        row = self.folder_list.currentRow()
        if row >= 0:
            self.folder_list.takeItem(row)

    def _start_build(self):
        if self._worker and self._worker.isRunning():
            return

        folders = []
        for i in range(self.folder_list.count()):
            p = Path(self.folder_list.item(i).text())
            if p.exists():
                folders.append(p)

        if not folders:
            QMessageBox.warning(self, "No Folders", "Please add at least one source folder.")
            return

        self.log_text.clear()
        self.build_btn.setEnabled(False)
        self.build_btn.setText("⏳  Building...")
        self.sb_label.setText("Building database...")

        self._worker = BuildWorker(folders, DB_PATH)
        self._worker.log.connect(self._on_build_log)
        self._worker.finished_ok.connect(self._on_build_ok)
        self._worker.finished_err.connect(self._on_build_err)
        self._worker.start()

    def _on_build_log(self, text: str):
        if text.startswith("[DBC]"):
            self.log_text.append(f'<span style="color:#6CB4EE;">{text}</span>')
        elif text.startswith("[VSYSVAR]"):
            self.log_text.append(f'<span style="color:#B0E57C;">{text}</span>')
        elif text.startswith("[XLSX]"):
            self.log_text.append(f'<span style="color:#FFD580;">{text}</span>')
        elif "ERROR" in text:
            self.log_text.append(f'<span style="color:#FF6B6B;">{text}</span>')
        elif text.startswith("Done"):
            self.log_text.append(f'<span style="color:#50FA7B; font-weight:bold;">{text}</span>')
        else:
            self.log_text.append(f'<span style="color:#D4D4D4;">{text}</span>')

    def _on_build_ok(self):
        self.build_btn.setEnabled(True)
        self.build_btn.setText("▶  Build / Refresh DB")
        self.sb_label.setText("Build complete!")
        self._open_db()
        self._refresh_all_tables()
        self._update_stats()

    def _on_build_err(self, err: str):
        self.build_btn.setEnabled(True)
        self.build_btn.setText("▶  Build / Refresh DB")
        self.sb_label.setText("Build failed!")
        self.log_text.append(f'<span style="color:#FF6B6B; font-weight:bold;">BUILD ERROR: {err}</span>')

    def _update_stats(self):
        try:
            con = self._db()
            msgs = con.execute("SELECT count(*) FROM messages").fetchone()[0]
            sigs = con.execute("SELECT count(*) FROM signals").fetchone()[0]
            dbcs = con.execute("SELECT count(*) FROM dbc_files").fetchone()[0]
            svs = con.execute("SELECT count(*) FROM sysvars").fetchone()[0]
            cals = 0
            try:
                cals = con.execute("SELECT count(*) FROM cal_rows").fetchone()[0]
            except Exception:
                pass
            self.stats_label.setText(
                f"📊  {dbcs} DBC files  |  {msgs} messages  |  {sigs} signals  |  {svs} sysvars  |  {cals} cal/DTC rows"
            )
        except Exception:
            self.stats_label.setText("")

    # ── Refresh all data tables ──────────────
    def _refresh_all_tables(self):
        self._load_messages()
        self._load_sysvars()
        self._update_stats()

    # ── Signal Lookup tab ────────────────────
    def _update_suggestions(self, text: str):
        """Live autocomplete from signal names in the DB."""
        self.lookup_suggestions.clear()
        if len(text) < 2:
            return
        try:
            con = self._db()
            rows = con.execute("""
                SELECT DISTINCT s.name
                FROM signals s
                WHERE s.name LIKE ?
                ORDER BY s.name
                LIMIT 30
            """, (f"%{text}%",)).fetchall()
            for (name,) in rows:
                self.lookup_suggestions.addItem(name)
        except Exception:
            pass

    def _on_suggestion_selected(self, index: int):
        name = self.lookup_suggestions.currentText()
        if name:
            self.lookup_input.setText(name)
            self._do_lookup()

    def _do_lookup(self):
        """Full cross-domain lookup for a signal name."""
        signal_name = self.lookup_input.text().strip()
        if not signal_name:
            return

        self.lookup_sig_table.setRowCount(0)
        self.lookup_sysvar_table.setRowCount(0)
        self.lookup_cal_table.setRowCount(0)

        try:
            con = self._db()

            # --- 1) Find signal(s) in DBC ---
            self.lookup_sig_table.setSortingEnabled(False)
            sig_rows = con.execute("""
                SELECT d.name AS dbc_name, m.name AS msg_name,
                    m.frame_id, m.dlc, m.cycle_time_ms, m.sender_node,
                    s.name, s.start_bit, s.bit_length,
                    s.byte_order, s.is_signed,
                    s.scale, s.offset, s.min_val, s.max_val,
                    s.unit, COALESCE(s.comment, ''), s.sig_id
                FROM signals s
                JOIN messages m ON m.msg_id = s.msg_id
                JOIN dbc_files d ON d.dbc_id = m.dbc_id
                WHERE s.name = ? OR s.name LIKE ?
                ORDER BY d.name, m.name
                LIMIT 50
            """, (signal_name, f"%{signal_name}%")).fetchall()

            for row_data in sig_rows:
                (dbc_name, msg_name, frame_id, dlc, cycle, sender,
                sig, start, blen, byte_order, is_signed,
                scale, offset, min_val, max_val,
                unit, comment, sig_id) = row_data
                r = self.lookup_sig_table.rowCount()
                self.lookup_sig_table.insertRow(r)

                self.lookup_sig_table.setItem(r, 0, QTableWidgetItem(dbc_name or ""))
                self.lookup_sig_table.setItem(r, 1, QTableWidgetItem(msg_name or ""))
                self.lookup_sig_table.setItem(r, 2, QTableWidgetItem(f"0x{frame_id:X}" if frame_id is not None else ""))
                self.lookup_sig_table.setItem(r, 3, QTableWidgetItem(str(dlc) if dlc is not None else ""))
                self.lookup_sig_table.setItem(r, 4, QTableWidgetItem(f"{cycle:.1f}" if cycle is not None else ""))
                self.lookup_sig_table.setItem(r, 5, QTableWidgetItem(sender or ""))
                self.lookup_sig_table.setItem(r, 6, QTableWidgetItem(sig or ""))
                self.lookup_sig_table.setItem(r, 7, QTableWidgetItem(str(start) if start is not None else ""))
                self.lookup_sig_table.setItem(r, 8, QTableWidgetItem(str(blen) if blen is not None else ""))
                self.lookup_sig_table.setItem(r, 9, QTableWidgetItem(str(byte_order) if byte_order else ""))
                self.lookup_sig_table.setItem(r, 10, QTableWidgetItem("Yes" if is_signed else "No"))
                self.lookup_sig_table.setItem(r, 11, QTableWidgetItem(str(scale) if scale is not None else ""))
                self.lookup_sig_table.setItem(r, 12, QTableWidgetItem(str(offset) if offset is not None else ""))
                self.lookup_sig_table.setItem(r, 13, QTableWidgetItem(str(min_val) if min_val is not None else ""))
                self.lookup_sig_table.setItem(r, 14, QTableWidgetItem(str(max_val) if max_val is not None else ""))
                self.lookup_sig_table.setItem(r, 15, QTableWidgetItem(unit or ""))
                self.lookup_sig_table.setItem(r, 16, QTableWidgetItem(comment or ""))

                # Choices
                try:
                    choices = con.execute("""
                        SELECT value, label FROM signal_choices
                        WHERE sig_id = ? ORDER BY value
                    """, (sig_id,)).fetchall()
                    choice_str = ", ".join(f"{v}={l}" for v, l in choices[:6]) if choices else ""
                    if len(choices) > 6:
                        choice_str += f"... (+{len(choices)-6})"
                    self.lookup_sig_table.setItem(r, 17, QTableWidgetItem(choice_str))
                except Exception:
                    self.lookup_sig_table.setItem(r, 17, QTableWidgetItem(""))

                # Highlight exact matches
                if sig == signal_name:
                    for c in range(18):
                        item = self.lookup_sig_table.item(r, c)
                        if item:
                            item.setBackground(QColor("#E3F2FD"))

            self.lookup_sig_table.setSortingEnabled(True)

            # --- 2) Find linked sysvars ---
            self.lookup_sysvar_table.setSortingEnabled(False)

            # Use the heuristic links table
            sysvar_links = con.execute("""
                SELECT sysvar_key, confidence, evidence
                FROM links_signal_sysvar
                WHERE sig_key LIKE ?
                ORDER BY confidence DESC
                LIMIT 30
            """, (f"%{signal_name}%",)).fetchall()

            # Also do a direct name match in sysvars
            direct_svs = con.execute("""
                SELECT f.name || '::' || v.full_path, 1.0, 'direct_name_match'
                FROM sysvars v
                JOIN sysvar_files f ON f.svf_id = v.svf_id
                WHERE v.full_path LIKE ? OR v.name LIKE ?
                LIMIT 30
            """, (f"%{signal_name}%", f"%{signal_name}%")).fetchall()

            # Merge (dedup by key) and resolve full sysvar details
            seen_sv = set()
            all_svs = list(sysvar_links) + list(direct_svs)
            for key, conf, evidence in all_svs:
                if key in seen_sv:
                    continue
                seen_sv.add(key)

                # Parse sysvar_key "<file_name>::<full_path>"
                sv_file = ""
                sv_full_path = ""
                sv_name = ""
                sv_dtype = ""
                sv_unit = ""
                sv_comment = ""

                if "::" in key:
                    parts = key.split("::", 1)
                    sv_file = parts[0]
                    sv_full_path = parts[1] if len(parts) > 1 else ""
                else:
                    sv_file = key

                # Query full details from DB
                try:
                    detail_row = con.execute("""
                        SELECT f.name, v.full_path, v.name, v.data_type,
                            COALESCE(v.unit, ''), COALESCE(v.comment, '')
                        FROM sysvars v
                        JOIN sysvar_files f ON f.svf_id = v.svf_id
                        WHERE f.name = ? AND v.full_path = ?
                    """, (sv_file, sv_full_path)).fetchone()
                    if detail_row:
                        sv_file, sv_full_path, sv_name, sv_dtype, sv_unit, sv_comment = detail_row
                except Exception:
                    pass

                r = self.lookup_sysvar_table.rowCount()
                self.lookup_sysvar_table.insertRow(r)
                self.lookup_sysvar_table.setItem(r, 0, QTableWidgetItem(sv_file))
                self.lookup_sysvar_table.setItem(r, 1, QTableWidgetItem(sv_full_path))
                self.lookup_sysvar_table.setItem(r, 2, QTableWidgetItem(sv_name))
                self.lookup_sysvar_table.setItem(r, 3, QTableWidgetItem(sv_dtype))
                self.lookup_sysvar_table.setItem(r, 4, QTableWidgetItem(sv_unit))
                self.lookup_sysvar_table.setItem(r, 5, QTableWidgetItem(sv_comment))
                conf_pct = f"{conf*100:.0f}%"
                self.lookup_sysvar_table.setItem(r, 6, QTableWidgetItem(conf_pct))
                self.lookup_sysvar_table.setItem(r, 7, QTableWidgetItem(evidence or ""))

                # Color confidence column by value
                if conf >= 0.8:
                    self.lookup_sysvar_table.item(r, 6).setBackground(QColor("#C8E6C9"))
                elif conf >= 0.5:
                    self.lookup_sysvar_table.item(r, 6).setBackground(QColor("#FFF9C4"))
                else:
                    self.lookup_sysvar_table.item(r, 6).setBackground(QColor("#FFECB3"))

            self.lookup_sysvar_table.setSortingEnabled(True)

            # --- 3) Find linked cal/DTC rows ---
            cal_links = con.execute("""
                SELECT cal_key, confidence, evidence
                FROM links_signal_cal
                WHERE sig_key LIKE ?
                ORDER BY confidence DESC
                LIMIT 30
            """, (f"%{signal_name}%",)).fetchall()

            # Also search cal_rows directly by key_guess
            direct_cals = con.execute("""
                SELECT cf.name || '::' || r.sheet || '::row' || r.row_index,
                    1.0, 'direct_key_match: ' || COALESCE(r.key_guess, '')
                FROM cal_rows r
                JOIN cal_files cf ON cf.calf_id = r.calf_id
                WHERE r.key_guess LIKE ? OR r.data_json LIKE ?
                LIMIT 30
            """, (f"%{signal_name}%", f"%{signal_name}%")).fetchall()

            seen_cal = set()
            all_cals = list(cal_links) + list(direct_cals)
            for key, conf, evidence in all_cals:
                if key in seen_cal:
                    continue
                seen_cal.add(key)
                r = self.lookup_cal_table.rowCount()
                self.lookup_cal_table.insertRow(r)
                self.lookup_cal_table.setItem(r, 0, QTableWidgetItem(key))
                conf_pct = f"{conf*100:.0f}%"
                self.lookup_cal_table.setItem(r, 1, QTableWidgetItem(conf_pct))
                self.lookup_cal_table.setItem(r, 2, QTableWidgetItem(evidence or ""))

                if conf >= 0.8:
                    self.lookup_cal_table.item(r, 1).setBackground(QColor("#C8E6C9"))
                elif conf >= 0.5:
                    self.lookup_cal_table.item(r, 1).setBackground(QColor("#FFF9C4"))

            # Status
            n_sig = self.lookup_sig_table.rowCount()
            n_sv = self.lookup_sysvar_table.rowCount()
            n_cal = self.lookup_cal_table.rowCount()
            self.lookup_status.setText(
                f"'{signal_name}' → {n_sig} signal(s) in DBC, "
                f"{n_sv} linked sysvar(s), {n_cal} linked DTC/cal row(s)"
            )

        except Exception as e:
            self.lookup_status.setText(f"Error: {e}")

    
    def _on_lookup_sysvar_selected(self):
        """When a sysvar row is selected in Signal Lookup, show its child measurements (Avg, DutyCycle, Frequency, ...)."""
        # Clear details
        if hasattr(self, "lookup_sysvar_detail_table"):
            self.lookup_sysvar_detail_table.setRowCount(0)
        if hasattr(self, "lookup_sysvar_detail_label"):
            self.lookup_sysvar_detail_label.setText("📈  Measurements / Children")

        # No selection
        if not hasattr(self, "lookup_sysvar_table"):
            return
        sel = self.lookup_sysvar_table.selectedItems()
        if not sel:
            return

        row = sel[0].row()

        # Columns: 0 File | 1 Full Path | 2 Name | 3 Data Type | 4 Unit | 5 Comment | 6 Confidence | 7 Evidence
        file_name = self.lookup_sysvar_table.item(row, 0).text().strip() if self.lookup_sysvar_table.item(row, 0) else ""
        parent_fp = self.lookup_sysvar_table.item(row, 1).text().strip() if self.lookup_sysvar_table.item(row, 1) else ""
        parent_name = self.lookup_sysvar_table.item(row, 2).text().strip() if self.lookup_sysvar_table.item(row, 2) else ""

        if not file_name or not parent_fp:
            return

        try:
            con = self._db()
            # Prefer strict children paths: parent::child
            like1 = parent_fp.replace("%", "\\%").replace("_", "\\_") + "::%"
            # Some projects use dot notation
            like2 = parent_fp.replace("%", "\\%").replace("_", "\\_") + ".%"

            rows = con.execute("""
                SELECT v.full_path, COALESCE(v.name,''), COALESCE(v.data_type,''), 
                    COALESCE(v.unit,''), COALESCE(v.comment,'')
                FROM sysvars v
                JOIN sysvar_files f ON f.svf_id = v.svf_id
                WHERE f.name = ?
                AND (v.full_path LIKE ? ESCAPE '\\' OR v.full_path LIKE ? ESCAPE '\\')
                ORDER BY v.full_path
                LIMIT 300
            """, (file_name, like1, like2)).fetchall()

            # Fallback: search by parent_name token (if DB stored shorter paths)
            if not rows and parent_name:
                rows = con.execute("""
                    SELECT v.full_path, COALESCE(v.name,''), COALESCE(v.data_type,''), 
                        COALESCE(v.unit,''), COALESCE(v.comment,'')
                    FROM sysvars v
                    JOIN sysvar_files f ON f.svf_id = v.svf_id
                    WHERE f.name = ?
                    AND (v.full_path LIKE ? OR v.full_path LIKE ?)
                    ORDER BY v.full_path
                    LIMIT 300
                """, (file_name, f"%{parent_name}::%", f"%{parent_name}.%")).fetchall()

        except Exception:
            return

        if not hasattr(self, "lookup_sysvar_detail_table"):
            return

        self.lookup_sysvar_detail_table.setSortingEnabled(False)
        for fp, nm, dt, unit, cmt in rows:
            r = self.lookup_sysvar_detail_table.rowCount()
            self.lookup_sysvar_detail_table.insertRow(r)
            self.lookup_sysvar_detail_table.setItem(r, 0, QTableWidgetItem(fp or ""))
            self.lookup_sysvar_detail_table.setItem(r, 1, QTableWidgetItem(nm or ""))
            self.lookup_sysvar_detail_table.setItem(r, 2, QTableWidgetItem(dt or ""))
            self.lookup_sysvar_detail_table.setItem(r, 3, QTableWidgetItem(unit or ""))
            self.lookup_sysvar_detail_table.setItem(r, 4, QTableWidgetItem(cmt or ""))

        self.lookup_sysvar_detail_table.setSortingEnabled(True)

        if hasattr(self, "lookup_sysvar_detail_label"):
            self.lookup_sysvar_detail_label.setText(f"📈  Measurements / Children ({len(rows)})")

def _signal_double_click_lookup(self, index):
        """Double-click a signal in the Messages tab to jump to lookup."""
        row = index.row()
        sig_name_item = self.sig_table.item(row, 0)
        if sig_name_item:
            self.lookup_input.setText(sig_name_item.text())
            self._do_lookup()
            self.tabs.setCurrentIndex(1)  # Switch to Lookup tab

    # ── Messages tab ─────────────────────────
    def _load_messages(self):
        try:
            con = self._db()
            rows = con.execute("""
                SELECT m.name, m.frame_id, m.dlc, m.cycle_time_ms, m.sender_node,
                    d.name AS dbc_name, m.msg_id
                FROM messages m
                JOIN dbc_files d ON d.dbc_id = m.dbc_id
                ORDER BY m.name
            """).fetchall()
        except Exception:
            return

        self.msg_table.setSortingEnabled(False)
        self.msg_table.setRowCount(0)
        self._msg_ids = []

        for row_data in rows:
            name, frame_id, dlc, cycle, sender, dbc_name, msg_id = row_data
            r = self.msg_table.rowCount()
            self.msg_table.insertRow(r)
            self._msg_ids.append(msg_id)

            self.msg_table.setItem(r, 0, QTableWidgetItem(name or ""))
            self.msg_table.setItem(r, 1, QTableWidgetItem(f"0x{frame_id:X}" if frame_id is not None else ""))
            self.msg_table.setItem(r, 2, QTableWidgetItem(str(frame_id) if frame_id is not None else ""))
            self.msg_table.setItem(r, 3, QTableWidgetItem(str(dlc) if dlc is not None else ""))
            self.msg_table.setItem(r, 4, QTableWidgetItem(f"{cycle:.1f}" if cycle is not None else ""))
            self.msg_table.setItem(r, 5, QTableWidgetItem(sender or ""))
            self.msg_table.setItem(r, 6, QTableWidgetItem(dbc_name or ""))

        self.msg_table.setSortingEnabled(True)

    def _on_message_selected(self):
        rows = self.msg_table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        msg_name = self.msg_table.item(row, 0).text()
        dbc_name = self.msg_table.item(row, 6).text()
        try:
            con = self._db()
            msg_row = con.execute("""
                SELECT m.msg_id FROM messages m
                JOIN dbc_files d ON d.dbc_id = m.dbc_id
                WHERE m.name = ? AND d.name = ?
            """, (msg_name, dbc_name)).fetchone()
            if not msg_row:
                return
            msg_id = msg_row[0]
        except Exception:
            return

        self.sig_label.setText(f"Signals for: {msg_name}   (double-click a signal to lookup)")
        self._load_signals(msg_id)

    def _load_signals(self, msg_id: int):
        try:
            con = self._db()
            rows = con.execute("""
                SELECT s.name, s.start_bit, s.bit_length, s.byte_order, s.is_signed,
                    s.scale, s.offset, s.min_val, s.max_val, s.unit, s.sig_id
                FROM signals s
                WHERE s.msg_id = ?
                ORDER BY s.start_bit
            """, (msg_id,)).fetchall()
        except Exception:
            return

        self.sig_table.setSortingEnabled(False)
        self.sig_table.setRowCount(0)

        for row_data in rows:
            name, start, blen, bo, signed, scale, offset, mn, mx, unit, sig_id = row_data
            r = self.sig_table.rowCount()
            self.sig_table.insertRow(r)

            self.sig_table.setItem(r, 0, QTableWidgetItem(name or ""))
            self.sig_table.setItem(r, 1, QTableWidgetItem(str(start) if start is not None else ""))
            self.sig_table.setItem(r, 2, QTableWidgetItem(str(blen) if blen is not None else ""))
            self.sig_table.setItem(r, 3, QTableWidgetItem(str(bo) if bo else ""))
            self.sig_table.setItem(r, 4, QTableWidgetItem("Yes" if signed else "No"))
            self.sig_table.setItem(r, 5, QTableWidgetItem(str(scale) if scale is not None else ""))
            self.sig_table.setItem(r, 6, QTableWidgetItem(str(offset) if offset is not None else ""))
            self.sig_table.setItem(r, 7, QTableWidgetItem(str(mn) if mn is not None else ""))
            self.sig_table.setItem(r, 8, QTableWidgetItem(str(mx) if mx is not None else ""))
            self.sig_table.setItem(r, 9, QTableWidgetItem(unit or ""))

            try:
                choices = con.execute("""
                    SELECT value, label FROM signal_choices
                    WHERE sig_id = ? ORDER BY value
                """, (sig_id,)).fetchall()
                if choices:
                    choice_str = ", ".join(f"{v}={l}" for v, l in choices[:8])
                    if len(choices) > 8:
                        choice_str += f"... (+{len(choices)-8})"
                    self.sig_table.setItem(r, 10, QTableWidgetItem(choice_str))
                else:
                    self.sig_table.setItem(r, 10, QTableWidgetItem(""))
            except Exception:
                self.sig_table.setItem(r, 10, QTableWidgetItem(""))

        self.sig_table.setSortingEnabled(True)

    def _filter_messages(self, text: str):
        text = text.lower()
        for row in range(self.msg_table.rowCount()):
            match = False
            for col in range(self.msg_table.columnCount()):
                item = self.msg_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.msg_table.setRowHidden(row, not match)

    # ── Sysvars tab ──────────────────────────
    def _load_sysvars(self):
        try:
            con = self._db()
            rows = con.execute("""
                SELECT f.name, v.full_path, v.name, v.data_type, v.unit
                FROM sysvars v
                JOIN sysvar_files f ON f.svf_id = v.svf_id
                ORDER BY f.name, v.full_path
            """).fetchall()
        except Exception:
            return

        self.sysvar_table.setSortingEnabled(False)
        self.sysvar_table.setRowCount(0)

        for row_data in rows:
            file_name, full_path, name, dtype, unit = row_data
            r = self.sysvar_table.rowCount()
            self.sysvar_table.insertRow(r)

            self.sysvar_table.setItem(r, 0, QTableWidgetItem(file_name or ""))
            self.sysvar_table.setItem(r, 1, QTableWidgetItem(full_path or ""))
            self.sysvar_table.setItem(r, 2, QTableWidgetItem(name or ""))
            self.sysvar_table.setItem(r, 3, QTableWidgetItem(dtype or ""))
            self.sysvar_table.setItem(r, 4, QTableWidgetItem(unit or ""))

        self.sysvar_table.setSortingEnabled(True)

    def _filter_sysvars(self, text: str):
        text = text.lower()
        for row in range(self.sysvar_table.rowCount()):
            match = False
            for col in range(self.sysvar_table.columnCount()):
                item = self.sysvar_table.item(row, col)
                if item and text in item.text().lower():
                    match = True
                    break
            self.sysvar_table.setRowHidden(row, not match)

    # ── Search tab ───────────────────────────
    def _do_search(self):
        query = self.search_input.text().strip()
        if not query:
            return

        self.search_table.setSortingEnabled(False)
        self.search_table.setRowCount(0)
        total = 0

        try:
            con = self._db()

            # Search signals FTS
            try:
                sig_rows = con.execute("""
                    SELECT dbc_name, msg_name, sig_name, sig_comment, msg_comment
                    FROM signals_fts
                    WHERE signals_fts MATCH ?
                    LIMIT 100
                """, (query,)).fetchall()
                for dbc, msg, sig, sc, mc in sig_rows:
                    r = self.search_table.rowCount()
                    self.search_table.insertRow(r)
                    self.search_table.setItem(r, 0, QTableWidgetItem("Signal"))
                    self.search_table.setItem(r, 1, QTableWidgetItem(dbc))
                    self.search_table.setItem(r, 2, QTableWidgetItem(sig))
                    self.search_table.setItem(r, 3, QTableWidgetItem(f"Message: {msg}"))
                    self.search_table.setItem(r, 4, QTableWidgetItem(sc or mc or ""))
                    self.search_table.item(r, 0).setBackground(QColor("#E3F2FD"))
                    total += 1
            except Exception:
                pass

            # Search sysvars FTS
            try:
                sv_rows = con.execute("""
                    SELECT file_name, full_path, name, comment
                    FROM sysvars_fts
                    WHERE sysvars_fts MATCH ?
                    LIMIT 100
                """, (query,)).fetchall()
                for fname, fp, name, comment in sv_rows:
                    r = self.search_table.rowCount()
                    self.search_table.insertRow(r)
                    self.search_table.setItem(r, 0, QTableWidgetItem("Sysvar"))
                    self.search_table.setItem(r, 1, QTableWidgetItem(fname))
                    self.search_table.setItem(r, 2, QTableWidgetItem(fp))
                    self.search_table.setItem(r, 3, QTableWidgetItem(name))
                    self.search_table.setItem(r, 4, QTableWidgetItem(comment or ""))
                    self.search_table.item(r, 0).setBackground(QColor("#E8F5E9"))
                    total += 1
            except Exception:
                pass

            # Search cal/DTC FTS
            try:
                cal_rows = con.execute("""
                    SELECT file_name, sheet, key_guess, data_json
                    FROM cal_fts
                    WHERE cal_fts MATCH ?
                    LIMIT 100
                """, (query,)).fetchall()
                for fname, sheet, key, data in cal_rows:
                    r = self.search_table.rowCount()
                    self.search_table.insertRow(r)
                    self.search_table.setItem(r, 0, QTableWidgetItem("DTC/Cal"))
                    self.search_table.setItem(r, 1, QTableWidgetItem(fname))
                    self.search_table.setItem(r, 2, QTableWidgetItem(key or ""))
                    self.search_table.setItem(r, 3, QTableWidgetItem(f"Sheet: {sheet}"))
                    self.search_table.setItem(r, 4, QTableWidgetItem(data[:120] if data else ""))
                    self.search_table.item(r, 0).setBackground(QColor("#FFF3E0"))
                    total += 1
            except Exception:
                pass

            # Fallback: LIKE search on signal names
            if total == 0:
                try:
                    exact = con.execute("""
                        SELECT d.name, m.name, s.name, s.unit, COALESCE(s.comment,'')
                        FROM signals s
                        JOIN messages m ON m.msg_id = s.msg_id
                        JOIN dbc_files d ON d.dbc_id = m.dbc_id
                        WHERE s.name LIKE ?
                        LIMIT 100
                    """, (f"%{query}%",)).fetchall()
                    for dbc, msg, sig, unit, comment in exact:
                        r = self.search_table.rowCount()
                        self.search_table.insertRow(r)
                        self.search_table.setItem(r, 0, QTableWidgetItem("Signal"))
                        self.search_table.setItem(r, 1, QTableWidgetItem(dbc))
                        self.search_table.setItem(r, 2, QTableWidgetItem(sig))
                        self.search_table.setItem(r, 3, QTableWidgetItem(f"Message: {msg}"))
                        self.search_table.setItem(r, 4, QTableWidgetItem(f"{unit or ''} {comment}".strip()))
                        self.search_table.item(r, 0).setBackground(QColor("#E3F2FD"))
                        total += 1
                except Exception:
                    pass

        except Exception as e:
            self.search_status.setText(f"Error: {e}")
            return

        self.search_table.setSortingEnabled(True)
        self.search_status.setText(f"Found {total} result(s) for '{query}'")

    # ── Cleanup ──────────────────────────────
    def closeEvent(self, event):
        if self._db_con:
            try:
                self._db_con.close()
            except Exception:
                pass
        if self._worker and self._worker.isRunning():
            self._worker.quit()
            self._worker.wait(3000)
        super().closeEvent(event)


# ─────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = KnowledgeGUI()
    window.show()
    sys.exit(app.exec())
