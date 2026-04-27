# -*- coding: utf-8 -*-

from collections import defaultdict

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAction,
    QDockWidget,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QMessageBox,
    QFrame,
    QSplitter,
    QTextEdit,
    QHeaderView,
)

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from qgis.core import QgsProject


class FiscalDashboardManager:
    def __init__(self, iface, fiscal_tools):
        self.iface = iface
        self.fiscal_tools = fiscal_tools
        self.dock = None
        self.layer_name = self.fiscal_tools.LAYER_LOTS_NAME

        self.combo_section = None
        self.lbl_total_lots = None
        self.lbl_potentiel = None
        self.lbl_paye = None
        self.lbl_perte = None
        self.lbl_impayes = None
        self.table_sections = None
        self.table_suspects = None
        self.txt_resume = None
        self.fig = None
        self.canvas = None
        self.ax1 = None
        self.ax2 = None
        self.btn_dashboard = None
        self.btn_pdf = None
        self.btn_fraude = None

    def get_layer(self):
        layers = QgsProject.instance().mapLayersByName(self.layer_name)
        return layers[0] if layers else None

    def fmt_money(self, val):
        return self.fiscal_tools.fmt_money(val)

    def collect_data(self):
        layer = self.get_layer()
        if not layer:
            raise Exception("Couche INF introuvable")

        rows = []
        for f in layer.getFeatures():
            rows.append({
                "fid": f.id(),
                "section": self.fiscal_tools.safe_str(f[self.fiscal_tools.FIELD_SECTION]) if self.fiscal_tools.FIELD_SECTION in layer.fields().names() else "",
                "lot": self.fiscal_tools.safe_str(f[self.fiscal_tools.FIELD_LOT_ID]) if self.fiscal_tools.FIELD_LOT_ID in layer.fields().names() else "",
                "ilot": self.fiscal_tools.safe_str(f[self.fiscal_tools.FIELD_ILOT]) if self.fiscal_tools.FIELD_ILOT in layer.fields().names() else "",
                "parcelle": self.fiscal_tools.safe_str(f[self.fiscal_tools.FIELD_PARCELLE]) if self.fiscal_tools.FIELD_PARCELLE in layer.fields().names() else "",
                "imp_theo": self.fiscal_tools.safe_float(f[self.fiscal_tools.FIELD_IMPOT_THEO], 0.0) if self.fiscal_tools.FIELD_IMPOT_THEO in layer.fields().names() else 0.0,
                "imp_paye": self.fiscal_tools.safe_float(f[self.fiscal_tools.FIELD_IMPOT_PAYE], 0.0) if self.fiscal_tools.FIELD_IMPOT_PAYE in layer.fields().names() else 0.0,
                "emis": self.fiscal_tools.safe_float(f[self.fiscal_tools.FIELD_MONT_EMIS], 0.0) if self.fiscal_tools.FIELD_MONT_EMIS in layer.fields().names() else 0.0,
                "reste": self.fiscal_tools.safe_float(f[self.fiscal_tools.FIELD_RESTE], 0.0) if self.fiscal_tools.FIELD_RESTE in layer.fields().names() else 0.0,
                "perte": self.fiscal_tools.safe_float(f[self.fiscal_tools.FIELD_PERTE], 0.0) if self.fiscal_tools.FIELD_PERTE in layer.fields().names() else 0.0,
                "statut": self.fiscal_tools.safe_str(f[self.fiscal_tools.FIELD_STATUT_FISC]) if self.fiscal_tools.FIELD_STATUT_FISC in layer.fields().names() else "",
            })
        return rows

    def aggregate_by_section(self, rows):
        agg = defaultdict(lambda: {"lots": 0, "potentiel": 0.0, "paye": 0.0, "reste": 0.0, "perte": 0.0, "suspects": 0})
        for r in rows:
            sec = r["section"] or "Sans section"
            a = agg[sec]
            a["lots"] += 1
            a["potentiel"] += r["imp_theo"]
            a["paye"] += r["imp_paye"]
            a["reste"] += r["reste"]
            a["perte"] += r["perte"]
            if r["reste"] > 0 or r["perte"] > 0:
                a["suspects"] += 1
        return agg

    def build_card(self, title, value, bg, fg="#111827"):
        frame = QFrame()
        frame.setStyleSheet(f"""
        QFrame{{
            background:{bg};
            border:1px solid #d1d5db;
            border-radius:10px;
            padding:10px;
        }}
        """)
        layout = QVBoxLayout(frame)
        t = QLabel(title)
        t.setStyleSheet("font-weight:bold;color:#475569")
        v = QLabel(value)
        v.setStyleSheet(f"font-size:16px;color:{fg};font-weight:bold")
        layout.addWidget(t)
        layout.addWidget(v)
        return frame, v

    def ensure_dock(self):
        if self.dock:
            self.dock.show()
            self.dock.raise_()
            self.refresh_dashboard()
            return

        self.dock = QDockWidget("Dashboard fiscal", self.iface.mainWindow())
        root = QWidget()
        layout = QVBoxLayout(root)

        top = QHBoxLayout()
        top.addWidget(QLabel("Section"))
        self.combo_section = QComboBox()
        self.combo_section.currentIndexChanged.connect(self.refresh_dashboard)
        top.addWidget(self.combo_section)
        btn_refresh = QPushButton("Actualiser")
        btn_refresh.clicked.connect(self.refresh_dashboard)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        cards = QHBoxLayout()
        c1, self.lbl_total_lots = self.build_card("Lots", "0", "#F8FAFC", "#111827")
        c2, self.lbl_potentiel = self.build_card("Potentiel", "0", "#ECFDF5", "#047857")
        c3, self.lbl_paye = self.build_card("Payé", "0", "#EFF6FF", "#1D4ED8")
        c4, self.lbl_perte = self.build_card("Perte", "0", "#FEF2F2", "#B91C1C")
        c5, self.lbl_impayes = self.build_card("Impayés", "0", "#FFF7ED", "#C2410C")
        for c in (c1, c2, c3, c4, c5):
            cards.addWidget(c)
        layout.addLayout(cards)

        splitter = QSplitter(Qt.Vertical)
        upper = QWidget()
        upper_layout = QVBoxLayout(upper)

        self.txt_resume = QTextEdit()
        self.txt_resume.setReadOnly(True)
        self.txt_resume.setMinimumHeight(90)
        upper_layout.addWidget(self.txt_resume)

        self.fig = Figure()
        self.canvas = FigureCanvas(self.fig)
        self.ax1 = self.fig.add_subplot(121)
        self.ax2 = self.fig.add_subplot(122)
        upper_layout.addWidget(self.canvas)
        splitter.addWidget(upper)

        lower = QWidget()
        lower_layout = QHBoxLayout(lower)
        self.table_sections = QTableWidget()
        self.table_sections.setColumnCount(6)
        self.table_sections.setHorizontalHeaderLabels(["Section", "Lots", "Potentiel", "Payé", "Perte", "Suspects"])
        self.table_sections.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lower_layout.addWidget(self.table_sections)

        self.table_suspects = QTableWidget()
        self.table_suspects.setColumnCount(6)
        self.table_suspects.setHorizontalHeaderLabels(["Section", "Lot", "Îlot", "Théorique", "Payé", "Perte"])
        self.table_suspects.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        lower_layout.addWidget(self.table_suspects)
        splitter.addWidget(lower)
        layout.addWidget(splitter)

        self.dock.setWidget(root)
        self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.load_sections()
        self.refresh_dashboard()

    def load_sections(self):
        rows = self.collect_data()
        sections = sorted(set((r["section"] or "Sans section") for r in rows))
        self.combo_section.blockSignals(True)
        self.combo_section.clear()
        self.combo_section.addItem("Toutes")
        for s in sections:
            self.combo_section.addItem(s)
        self.combo_section.blockSignals(False)

    def refresh_dashboard(self):
        rows = self.collect_data()
        selected = self.combo_section.currentText() if self.combo_section else "Toutes"
        if selected and selected != "Toutes":
            rows = [r for r in rows if (r["section"] or "Sans section") == selected]

        agg = self.aggregate_by_section(rows)
        total_lots = len(rows)
        potentiel = sum(r["imp_theo"] for r in rows)
        paye = sum(r["imp_paye"] for r in rows)
        perte = sum(r["perte"] for r in rows)
        impayes = sum(r["reste"] for r in rows)

        self.lbl_total_lots.setText(str(total_lots))
        self.lbl_potentiel.setText(self.fmt_money(potentiel))
        self.lbl_paye.setText(self.fmt_money(paye))
        self.lbl_perte.setText(self.fmt_money(perte))
        self.lbl_impayes.setText(self.fmt_money(impayes))

        self.draw_charts(agg)
        self.fill_tables(rows, agg)
        self.fill_resume(rows, agg, potentiel, paye, perte, impayes)

    def fill_tables(self, rows, agg):
        section_items = sorted(agg.items(), key=lambda kv: kv[1]["perte"], reverse=True)
        self.table_sections.setRowCount(len(section_items))
        for r, (sec, data) in enumerate(section_items):
            vals = [sec, data["lots"], self.fmt_money(data["potentiel"]), self.fmt_money(data["paye"]), self.fmt_money(data["perte"]), data["suspects"]]
            for c, v in enumerate(vals):
                self.table_sections.setItem(r, c, QTableWidgetItem(str(v)))

        suspects = [r for r in rows if r["reste"] > 0 or r["perte"] > 0]
        suspects.sort(key=lambda x: x["perte"], reverse=True)
        suspects = suspects[:20]
        self.table_suspects.setRowCount(len(suspects))
        for r, row in enumerate(suspects):
            vals = [row["section"], row["lot"], row["ilot"], self.fmt_money(row["imp_theo"]), self.fmt_money(row["imp_paye"]), self.fmt_money(row["perte"])]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c == 5:
                    item.setForeground(Qt.red)
                self.table_suspects.setItem(r, c, item)

    def fill_resume(self, rows, agg, potentiel, paye, perte, impayes):
        if not rows:
            self.txt_resume.setPlainText("Aucune donnée disponible. Lance d’abord l’estimation fiscale.")
            return
        top_sec = None
        if agg:
            top_sec = max(agg.items(), key=lambda kv: kv[1]["perte"])
        suspects = sum(1 for r in rows if r["reste"] > 0 or r["perte"] > 0)
        taux = 0.0 if potentiel <= 0 else (paye / potentiel) * 100.0
        texte = (
            f"Lecture du dashboard :\n"
            f"- {len(rows)} lot(s) analysé(s).\n"
            f"- Potentiel fiscal estimé : {self.fmt_money(potentiel)}.\n"
            f"- Montant payé : {self.fmt_money(paye)}.\n"
            f"- Impayés : {self.fmt_money(impayes)}.\n"
            f"- Perte fiscale : {self.fmt_money(perte)}.\n"
            f"- Taux de recouvrement apparent : {taux:.1f} %.\n"
            f"- Lots suspects : {suspects}."
        )
        if top_sec:
            texte += f"\n- Section la plus sensible : {top_sec[0]} ({self.fmt_money(top_sec[1]['perte'])} de perte)."
        self.txt_resume.setPlainText(texte)

    def draw_charts(self, agg):
        self.ax1.clear()
        self.ax2.clear()
        sections = list(agg.keys())
        if not sections:
            self.canvas.draw()
            return

        potentiel = [agg[s]["potentiel"] for s in sections]
        paye = [agg[s]["paye"] for s in sections]
        perte = [agg[s]["perte"] for s in sections]
        suspects = [agg[s]["suspects"] for s in sections]
        x = list(range(len(sections)))
        width = 0.38

        self.ax1.bar([i - width/2 for i in x], potentiel, width=width, label="Potentiel", color="#2563EB")
        self.ax1.bar([i + width/2 for i in x], paye, width=width, label="Payé", color="#10B981")
        self.ax1.set_title("Potentiel vs payé par section")
        self.ax1.set_xticks(x)
        self.ax1.set_xticklabels(sections, rotation=30, ha="right")
        self.ax1.legend()
        for i, val in enumerate(paye):
            self.ax1.text(i + width/2, val, f"{int(val):,}".replace(",", " "), ha="center", va="bottom", fontsize=8)

        self.ax2.bar(x, perte, label="Perte", color="#DC2626")
        self.ax2.plot(x, suspects, label="Lots suspects", color="#F59E0B", marker="o")
        self.ax2.set_title("Perte fiscale et lots suspects")
        self.ax2.set_xticks(x)
        self.ax2.set_xticklabels(sections, rotation=30, ha="right")
        self.ax2.legend()
        for i, val in enumerate(perte):
            self.ax2.text(i, val, f"{int(val):,}".replace(",", " "), ha="center", va="bottom", fontsize=8)

        self.fig.tight_layout()
        self.canvas.draw()

    def open_dashboard(self):
        try:
            self.ensure_dock()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), "Dashboard fiscal", str(e))

    def export_pdf_report(self):
        layer = self.get_layer()
        if not layer:
            QMessageBox.critical(self.iface.mainWindow(), "Rapport fiscal", "Couche INF introuvable")
            return
        try:
            rows = self.fiscal_tools.collect_estimation_rows(layer)
            path = self.fiscal_tools.export_estimation_report_pdf(rows)
            if path:
                QMessageBox.information(self.iface.mainWindow(), "Rapport", f"Rapport exporté : {path}")
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), "Rapport fiscal", str(e))

    def show_only_suspects(self):
        try:
            self.fiscal_tools.run_detection_fraude()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), "Détection", str(e))

    def init_toolbar(self, toolbar):
        if self.btn_dashboard:
            return
        self.btn_dashboard = QAction("📊 Dashboard fiscal", self.iface.mainWindow())
        self.btn_dashboard.triggered.connect(self.open_dashboard)
        self.btn_pdf = QAction("📄 Rapport fiscal", self.iface.mainWindow())
        self.btn_pdf.triggered.connect(self.export_pdf_report)
        toolbar.addAction(self.btn_dashboard)
        toolbar.addAction(self.btn_pdf)

    def unload_toolbar(self, toolbar):
        if toolbar:
            if self.btn_dashboard:
                toolbar.removeAction(self.btn_dashboard)
            if self.btn_pdf:
                toolbar.removeAction(self.btn_pdf)
        self.btn_dashboard = None
        self.btn_pdf = None
        self.btn_fraude = None
