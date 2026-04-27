# -*- coding: utf-8 -*-

import os
import json
import traceback
import urllib.request
import html

from qgis.PyQt.QtCore import Qt, QVariant, QMetaType
from qgis.PyQt.QtWidgets import (
    QAction,
    QMessageBox,
    QDialog,
    QVBoxLayout,
    QFormLayout,
    QLabel,
    QPushButton,
    QFileDialog,
    QTableWidget,
    QTableWidgetItem,
    QHBoxLayout,
    QHeaderView,
    QProgressDialog,
    QApplication,
)
from qgis.PyQt.QtGui import QTextDocument, QCursor, QColor
from qgis.PyQt.QtPrintSupport import QPrinter

from qgis.core import (
    QgsProject,
    QgsField,
    QgsGraduatedSymbolRenderer,
    QgsRendererRange,
    QgsFillSymbol,
    QgsApplication,
    QgsTask,
    QgsPrintLayout,
    QgsLayoutItemMap,
    QgsLayoutItemLegend,
    QgsLayoutItemLabel,
    QgsLayoutExporter,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsUnitTypes,
    QgsLayerTreeLayer,
    QgsCategorizedSymbolRenderer,
    QgsRendererCategory,
)
from qgis.gui import QgsMapToolIdentifyFeature


class LotIdentifyTool(QgsMapToolIdentifyFeature):
    def __init__(self, canvas, layer, callback):
        super().__init__(canvas)
        self.setLayer(layer)
        self.layer = layer
        self.callback = callback
        try:
            self.featureIdentified.connect(self._on_feature_identified)
        except Exception:
            pass

    def _on_feature_identified(self, feature):
        if feature and self.callback:
            self.callback(feature)


class ProgressHelper:
    def __init__(self, parent, title, maximum=100):
        self.dialog = QProgressDialog(title, None, 0, maximum, parent)
        self.dialog.setWindowTitle("IS-CADASTRE")
        self.dialog.setWindowModality(Qt.WindowModal)
        self.dialog.setMinimumDuration(0)
        self.dialog.setValue(0)
        QApplication.processEvents()

    def update(self, value, text=None):
        if text:
            self.dialog.setLabelText(text)
        self.dialog.setValue(value)
        QApplication.processEvents()

    def close(self):
        try:
            self.dialog.close()
        except Exception:
            pass
        QApplication.processEvents()


class EstimationResultsDialog(QDialog):
    def __init__(self, parent, rows, fmt_money_func):
        super().__init__(parent)
        self.rows = rows
        self.fmt_money = fmt_money_func

        self.setWindowTitle("Résultats de l’estimation fiscale")
        self.resize(1700, 780)

        layout = QVBoxLayout(self)

        title = QLabel("Tableau récapitulatif des estimations fiscales")
        title.setStyleSheet("font-size:16px; font-weight:bold;")
        layout.addWidget(title)

        self.table = QTableWidget()
        self.table.setColumnCount(18)
        self.table.setHorizontalHeaderLabels([
            "Section", "Îlot", "Lot", "Parcelle", "Type bâti",
            "Superficie lot (m²)", "Superficie bâtie (m²)", "Pièces estimées",
            "Niveaux", "Loyer mensuel estimé", "Impôt théorique",
            "Montant émis", "Montant payé", "Reste à payer",
            "Perte fiscale", "Statut fiscal", "NCC", "Contribuable"
        ])
        self.table.setRowCount(len(rows))

        for r, row in enumerate(rows):
            values = [
                row.get("section", ""), row.get("ilot", ""), row.get("lot", ""),
                row.get("parcelle", ""), row.get("resume", ""), str(row.get("sup_lot", "")),
                str(row.get("sup_bat", "")), str(row.get("pieces", "")), str(row.get("niveaux", "")),
                self.fmt_money(row.get("loyer_mensuel", 0)), self.fmt_money(row.get("imp_theo", 0)),
                self.fmt_money(row.get("mt_emis", 0)), self.fmt_money(row.get("imp_paye", 0)),
                self.fmt_money(row.get("reste", 0)), self.fmt_money(row.get("perte", 0)),
                row.get("statut", ""), row.get("ncc", ""), row.get("contribuable", "")
            ]
            for c, v in enumerate(values):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))

        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

        btns = QHBoxLayout()
        self.btn_pdf = QPushButton("Exporter en PDF")
        self.btn_close = QPushButton("Fermer")
        self.btn_pdf.clicked.connect(self.export_pdf)
        self.btn_close.clicked.connect(self.accept)
        btns.addWidget(self.btn_pdf)
        btns.addStretch()
        btns.addWidget(self.btn_close)
        layout.addLayout(btns)

    def build_html_report(self):
        html_parts = []
        html_parts.append("<html><head><meta charset='utf-8'>")
        html_parts.append("""
        <style>
        body { font-family: Segoe UI, Arial, sans-serif; margin: 18px; color: #111827; }
        h1 { font-size: 18px; }
        table { border-collapse: collapse; width: 100%; font-size: 10px; }
        th, td { border: 1px solid #cbd5e1; padding: 5px; text-align: left; }
        th { background: #f1f5f9; }
        tr:nth-child(even) { background: #f8fafc; }
        </style>
        """)
        html_parts.append("</head><body><h1>Résultats de l’estimation fiscale</h1><table>")
        html_parts.append("""
        <tr>
            <th>Section</th><th>Îlot</th><th>Lot</th><th>Parcelle</th><th>Type bâti</th>
            <th>Superficie lot</th><th>Superficie bâtie</th><th>Pièces</th><th>Niveaux</th>
            <th>Loyer mensuel</th><th>Impôt théorique</th><th>Montant émis</th><th>Montant payé</th>
            <th>Reste à payer</th><th>Perte fiscale</th><th>Statut</th><th>NCC</th><th>Contribuable</th>
        </tr>
        """)
        for row in self.rows:
            html_parts.append(
                "<tr>"
                f"<td>{html.escape(str(row.get('section', '')))}</td>"
                f"<td>{html.escape(str(row.get('ilot', '')))}</td>"
                f"<td>{html.escape(str(row.get('lot', '')))}</td>"
                f"<td>{html.escape(str(row.get('parcelle', '')))}</td>"
                f"<td>{html.escape(str(row.get('resume', '')))}</td>"
                f"<td>{row.get('sup_lot', '')}</td>"
                f"<td>{row.get('sup_bat', '')}</td>"
                f"<td>{row.get('pieces', '')}</td>"
                f"<td>{row.get('niveaux', '')}</td>"
                f"<td>{self.fmt_money(row.get('loyer_mensuel', 0))}</td>"
                f"<td>{self.fmt_money(row.get('imp_theo', 0))}</td>"
                f"<td>{self.fmt_money(row.get('mt_emis', 0))}</td>"
                f"<td>{self.fmt_money(row.get('imp_paye', 0))}</td>"
                f"<td>{self.fmt_money(row.get('reste', 0))}</td>"
                f"<td>{self.fmt_money(row.get('perte', 0))}</td>"
                f"<td>{html.escape(str(row.get('statut', '')))}</td>"
                f"<td>{html.escape(str(row.get('ncc', '')))}</td>"
                f"<td>{html.escape(str(row.get('contribuable', '')))}</td>"
                "</tr>"
            )
        html_parts.append("</table></body></html>")
        return "".join(html_parts)

    def export_pdf(self):
        output_path, _ = QFileDialog.getSaveFileName(
            self,
            "Enregistrer le tableau d’estimation fiscale en PDF",
            "resultats_estimation_fiscale.pdf",
            "Fichier PDF (*.pdf)"
        )
        if not output_path:
            return
        if not output_path.lower().endswith(".pdf"):
            output_path += ".pdf"

        doc = QTextDocument()
        doc.setHtml(self.build_html_report())
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(output_path)
        printer.setPageMargins(10, 10, 10, 10, QPrinter.Millimeter)
        doc.print_(printer)
        QMessageBox.information(self, "Export PDF", f"Le tableau a été exporté avec succès :\n{output_path}")


class SimulationDialog(QDialog):
    def __init__(self, parent, data, fmt_money_func, export_callback):
        super().__init__(parent)
        self.data = data
        self.fmt_money = fmt_money_func
        self.export_callback = export_callback

        self.setWindowTitle("Simulateur fiscal d’un lot")
        self.resize(760, 560)

        layout = QVBoxLayout(self)
        title = QLabel("Simulation fiscale détaillée")
        title.setStyleSheet("font-size:16px;font-weight:bold;color:#111827;")
        layout.addWidget(title)

        explain = QLabel(
            "Cette simulation compare l’impôt théorique calculé à partir du bâti détecté avec les données issues de l’intranet fiscal."
        )
        explain.setWordWrap(True)
        explain.setStyleSheet("color:#374151;")
        layout.addWidget(explain)

        form = QFormLayout()
        form.addRow("Section :", QLabel(data.get("section", "")))
        form.addRow("Îlot :", QLabel(data.get("ilot", "")))
        form.addRow("Lot :", QLabel(data.get("lot", "")))
        form.addRow("Parcelle :", QLabel(data.get("parcelle", "")))
        form.addRow("Superficie lot :", QLabel(f"{data.get('area', 0.0):.2f} m²"))
        form.addRow("Type réel détecté :", QLabel(data.get("type_reel", "")))
        form.addRow("Nombre de bâtiments :", QLabel(str(data.get("nb_bat", 0))))
        form.addRow("Superficie bâtie :", QLabel(f"{data.get('sup_bat', 0.0):.2f} m²"))
        form.addRow("Pièces estimées :", QLabel(str(data.get("pieces", 0))))
        form.addRow("Niveaux estimés :", QLabel(str(data.get("levels", 0))))
        form.addRow("Loyer mensuel simulé :", QLabel(self.fmt_money(data.get("monthly_rent", 0))))
        form.addRow("IDPARC :", QLabel(data.get("idparc", "")))
        form.addRow("NCC :", QLabel(data.get("ncc", "Non trouvé")))
        form.addRow("Contribuable :", QLabel(data.get("contribuable", "Non trouvé")))
        form.addRow("Montant émis (intranet) :", QLabel(self.fmt_money(data.get("mt_emis", 0))))
        form.addRow("Montant payé (intranet) :", QLabel(self.fmt_money(data.get("imp_paye", 0))))
        form.addRow("Reste à payer (intranet) :", QLabel(self.fmt_money(data.get("reste", 0))))
        form.addRow("Impôt théorique (simulation) :", QLabel(self.fmt_money(data.get("imp_theorique", 0))))

        perte_label = QLabel(self.fmt_money(data.get("perte", 0)))
        perte_label.setStyleSheet("color:#b91c1c;font-weight:bold;")
        form.addRow("Perte fiscale estimée :", perte_label)
        form.addRow("Diagnostic :", QLabel(data.get("diagnostic", "")))
        layout.addLayout(form)

        btns = QHBoxLayout()
        btn_export = QPushButton("Exporter en PDF")
        btn_close = QPushButton("Fermer")
        btn_export.clicked.connect(self._export)
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_export)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

    def _export(self):
        if self.export_callback:
            self.export_callback(self.data)


class FiscalEstimationTask(QgsTask):
    def __init__(self, manager, features_data):
        super().__init__("Estimation fiscale IS-CADASTRE", QgsTask.CanCancel)
        self.manager = manager
        self.features_data = features_data
        self.results = []
        self.error_message = None

    def run(self):
        try:
            total = len(self.features_data)
            cache_intranet = {}
            for i, item in enumerate(self.features_data, start=1):
                if self.isCanceled():
                    return False
                attrs = item["attrs"]
                feat_id = item["id"]
                details = self.manager.estimate_lot_details_from_attrs(attrs)
                imp_theo = details["tax"]
                idparc = self.manager.compute_idparc_from_attrs(attrs)
                if not idparc:
                    intra = {"idparc": "", "exists": False, "montant_emis": 0.0, "montant_regle": 0.0,
                             "reste_a_payer": 0.0, "ncc": "", "contribuable": ""}
                elif idparc in cache_intranet:
                    intra = cache_intranet[idparc]
                else:
                    intra = self.manager.fetch_intranet_sync_by_idparc(idparc)
                    cache_intranet[idparc] = intra

                imp_paye = intra.get("montant_regle", 0.0)
                mt_emis = intra.get("montant_emis", 0.0)
                reste = intra.get("reste_a_payer", 0.0)
                perte = max(0.0, imp_theo - imp_paye)
                statut = self.manager.build_status_label(imp_theo, imp_paye, mt_emis, reste)
                self.results.append({
                    "feat_id": feat_id,
                    "section": attrs.get(self.manager.FIELD_SECTION, ""),
                    "ilot": attrs.get(self.manager.FIELD_ILOT, ""),
                    "lot": attrs.get(self.manager.FIELD_LOT_ID, ""),
                    "parcelle": attrs.get(self.manager.FIELD_PARCELLE, ""),
                    "resume": attrs.get(self.manager.FIELD_RESUME_BATI, "Terrain_nu"),
                    "sup_lot": self.manager.safe_float(attrs.get(self.manager.FIELD_AREA, 0.0), 0.0),
                    "sup_bat": self.manager.safe_float(attrs.get(self.manager.FIELD_SUP_BAT, 0.0), 0.0),
                    "pieces": details["pieces"],
                    "niveaux": details["levels"],
                    "loyer_mensuel": details["monthly_rent"],
                    "imp_theo": round(imp_theo, 2),
                    "imp_paye": round(imp_paye, 2),
                    "mt_emis": round(mt_emis, 2),
                    "reste": round(reste, 2),
                    "perte": round(perte, 2),
                    "statut": statut,
                    "ncc": intra.get("ncc", ""),
                    "contribuable": intra.get("contribuable", ""),
                })
                self.setProgress(int((i / total) * 100))
            return True
        except Exception as e:
            self.error_message = str(e) + "\n\n" + traceback.format_exc()
            return False


class FiscalToolsManager:
    def __init__(self, iface):
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.toolbar = None
        self.action_estimation = None
        self.action_heatmap = None
        self.action_simulateur = None
        self.action_heatmap_pdf = None
        self.action_fraude = None
        self.action_fraude_pdf = None
        self.identify_tool = None
        self.current_task = None
        self.last_heatmap_layer = None
        self.last_fraude_layer = None
        self.last_simulation_data = None

        self.BASE_URL = "http://172.16.0.116:8080"
        self.API_KEY = "c2lmIDEyXzIx"

        self.LAYER_LOTS_NAME = "INF"
        self.FIELD_SECTION = "Section"
        self.FIELD_LOT_ID = "Numero_Lot"
        self.FIELD_ILOT = "Numero_Ilo"
        self.FIELD_PARCELLE = "Parcelles"
        self.FIELD_AREA = "Superficie"
        self.FIELD_RESUME_BATI = "resume_bati"
        self.FIELD_NB_BAT = "nb_bat"
        self.FIELD_SUP_BAT = "sup_bat_tot"

        self.FIELD_IMPOT_THEO = "imp_theo"
        self.FIELD_IMPOT_PAYE = "imp_paye"
        self.FIELD_MONT_EMIS = "mt_emis"
        self.FIELD_RESTE = "reste_pay"
        self.FIELD_PERTE = "perte_fisc"
        self.FIELD_POTENTIEL = "potentiel"
        self.FIELD_STATUT_FISC = "statut_fis"
        self.FIELD_FRAUDE = "fraude_cat"

        self.VALEUR_VENALE_M2 = 10000.0
        self.TAUX_TERRAIN_NU = 0.01
        self.TAUX_BATI = 0.12

    def get_layer_by_name(self, name):
        layers = QgsProject.instance().mapLayersByName(name)
        return layers[0] if layers else None

    def safe_float(self, value, default=0.0):
        try:
            if value is None:
                return default
            if isinstance(value, str):
                value = value.replace(",", ".").strip()
            return float(value)
        except Exception:
            return default

    def safe_int(self, value, default=0):
        try:
            if value is None:
                return default
            return int(float(value))
        except Exception:
            return default

    def safe_str(self, value, default=""):
        if value is None:
            return default
        return str(value).strip()

    def fmt_money(self, val):
        try:
            return f"{float(val):,.0f} FCFA".replace(",", " ")
        except Exception:
            return f"{val} FCFA"

    def _qgis_field(self, field_name, field_type=QVariant.Double, length=30, precision=2):
        try:
            if field_type == QVariant.String:
                return QgsField(field_name, QMetaType.Type.QString, len=length, prec=precision)
            if field_type == QVariant.Int:
                return QgsField(field_name, QMetaType.Type.Int, len=length, prec=precision)
            return QgsField(field_name, QMetaType.Type.Double, len=length, prec=precision)
        except Exception:
            return QgsField(field_name, field_type, len=length, prec=precision)

    def ensure_field(self, layer, field_name, field_type=QVariant.Double, length=30, precision=2):
        if field_name not in layer.fields().names():
            layer.startEditing()
            layer.dataProvider().addAttributes([self._qgis_field(field_name, field_type, length, precision)])
            layer.updateFields()
            layer.commitChanges()

    def show_error(self, title, message, detail=None):
        msg = QMessageBox(self.iface.mainWindow())
        msg.setIcon(QMessageBox.Critical)
        msg.setWindowTitle(title)
        txt = message
        if detail:
            txt += "\n\n" + str(detail)
        msg.setText(txt)
        msg.exec_()

    def show_info(self, title, message):
        QMessageBox.information(self.iface.mainWindow(), title, message)

    def export_layout_map_pdf(self, output_path, title, subtitle="", map_layers=None):
        project = QgsProject.instance()
        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName("IS_CADASTRE_EXPORT_TEMP")

        title_item = QgsLayoutItemLabel(layout)
        title_item.setText(title)
        title_item.attemptMove(QgsLayoutPoint(10, 8, QgsUnitTypes.LayoutMillimeters))
        title_item.adjustSizeToText()
        layout.addLayoutItem(title_item)

        if subtitle:
            sub_item = QgsLayoutItemLabel(layout)
            sub_item.setText(subtitle)
            sub_item.attemptMove(QgsLayoutPoint(10, 16, QgsUnitTypes.LayoutMillimeters))
            sub_item.adjustSizeToText()
            layout.addLayoutItem(sub_item)

        map_item = QgsLayoutItemMap(layout)
        map_item.attemptMove(QgsLayoutPoint(10, 28, QgsUnitTypes.LayoutMillimeters))
        map_item.attemptResize(QgsLayoutSize(190, 135, QgsUnitTypes.LayoutMillimeters))
        map_item.setExtent(self.canvas.extent())
        if map_layers:
            map_item.setLayers(map_layers)
        layout.addLayoutItem(map_item)

        legend = QgsLayoutItemLegend(layout)
        legend.setTitle("Légende")
        legend.attemptMove(QgsLayoutPoint(205, 28, QgsUnitTypes.LayoutMillimeters))
        legend.attemptResize(QgsLayoutSize(70, 100, QgsUnitTypes.LayoutMillimeters))
        if map_layers:
            root = QgsProject.instance().layerTreeRoot().clone()
            legend.model().setRootGroup(root)
        layout.addLayoutItem(legend)

        exporter = QgsLayoutExporter(layout)
        res = exporter.exportToPdf(output_path, QgsLayoutExporter.PdfExportSettings())
        return res == QgsLayoutExporter.Success

    def export_html_pdf(self, html_content, default_name, title_success):
        output_path, _ = QFileDialog.getSaveFileName(
            self.iface.mainWindow(),
            title_success,
            os.path.expanduser("~/" + default_name),
            "Fichier PDF (*.pdf)"
        )
        if not output_path:
            return None
        if not output_path.lower().endswith(".pdf"):
            output_path += ".pdf"
        doc = QTextDocument()
        doc.setHtml(html_content)
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(output_path)
        printer.setPageMargins(12, 12, 12, 12, QPrinter.Millimeter)
        doc.print_(printer)
        return output_path

    def ensure_estimation_fields(self, layer):
        self.ensure_field(layer, self.FIELD_IMPOT_THEO, QVariant.Double)
        self.ensure_field(layer, self.FIELD_IMPOT_PAYE, QVariant.Double)
        self.ensure_field(layer, self.FIELD_MONT_EMIS, QVariant.Double)
        self.ensure_field(layer, self.FIELD_RESTE, QVariant.Double)
        self.ensure_field(layer, self.FIELD_PERTE, QVariant.Double)
        self.ensure_field(layer, self.FIELD_POTENTIEL, QVariant.Double)
        self.ensure_field(layer, self.FIELD_STATUT_FISC, QVariant.String, length=40, precision=0)
        self.ensure_field(layer, self.FIELD_FRAUDE, QVariant.String, length=40, precision=0)

    def get_field_index_map(self, layer):
        return {
            "theo": layer.fields().indexOf(self.FIELD_IMPOT_THEO),
            "paye": layer.fields().indexOf(self.FIELD_IMPOT_PAYE),
            "emis": layer.fields().indexOf(self.FIELD_MONT_EMIS),
            "reste": layer.fields().indexOf(self.FIELD_RESTE),
            "perte": layer.fields().indexOf(self.FIELD_PERTE),
            "pot": layer.fields().indexOf(self.FIELD_POTENTIEL),
            "statut": layer.fields().indexOf(self.FIELD_STATUT_FISC),
            "fraude": layer.fields().indexOf(self.FIELD_FRAUDE),
        }

    def build_status_label(self, imp_theo, imp_paye, mt_emis, reste):
        if imp_theo <= 0 and imp_paye <= 0 and mt_emis <= 0:
            return "Non documenté"
        if imp_paye <= 0 and imp_theo > 0:
            return "Non payé"
        if reste > 0 and imp_paye > 0:
            return "Paiement partiel"
        if mt_emis > 0 and imp_theo > mt_emis:
            return "Sous-évalué"
        if imp_theo > imp_paye:
            return "Sous-recouvré"
        return "Conforme"

    def build_fraude_category(self, imp_theo, imp_paye, mt_emis, reste):
        if imp_theo <= 0 and mt_emis <= 0 and imp_paye <= 0:
            return "Non documenté"
        if imp_theo > 0 and mt_emis <= 0:
            return "Non imposé"
        if mt_emis > 0 and reste > 0 and imp_paye <= 0:
            return "Impayé"
        if mt_emis > 0 and reste > 0 and imp_paye > 0:
            return "Paiement partiel"
        if imp_theo > mt_emis:
            return "Sous-évalué"
        return "Conforme"

    def compute_idparc(self, feature):
        fields = feature.fields().names()
        for k in ("IDPARC", "IdParc", "idparc"):
            if k in fields:
                v = feature[k]
                if v not in (None, "", "NULL"):
                    return str(v).strip()
        sec = self.safe_str(feature[self.FIELD_SECTION]) if self.FIELD_SECTION in fields else ""
        parc = self.safe_str(feature[self.FIELD_PARCELLE]) if self.FIELD_PARCELLE in fields else ""
        if sec and parc:
            return "102" + sec.upper() + parc
        return ""

    def compute_idparc_from_attrs(self, attrs):
        for k in ("IDPARC", "IdParc", "idparc"):
            if k in attrs:
                v = attrs.get(k)
                if v not in (None, "", "NULL"):
                    return str(v).strip()
        sec = self.safe_str(attrs.get(self.FIELD_SECTION, ""))
        parc = self.safe_str(attrs.get(self.FIELD_PARCELLE, ""))
        if sec and parc:
            return "102" + sec.upper() + parc
        return ""

    def fetch_intranet_sync_by_idparc(self, idparc):
        if not idparc:
            return {"idparc": "", "exists": False, "montant_emis": 0.0, "montant_regle": 0.0,
                    "reste_a_payer": 0.0, "ncc": "", "contribuable": ""}

        url = f"{self.BASE_URL}/lot/findByReferenceCadastrale?IDPARC={idparc}&KEY={self.API_KEY}"
        req = urllib.request.Request(url)
        req.add_header("Accept", "application/json, text/plain, */*")
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                data = response.read().decode("utf-8", errors="replace")
                root = json.loads(data) if data.strip() else []
                if not isinstance(root, list) or len(root) == 0:
                    return {"idparc": idparc, "exists": False, "montant_emis": 0.0, "montant_regle": 0.0,
                            "reste_a_payer": 0.0, "ncc": "", "contribuable": ""}
                fiscales = root[0].get("fiscales", []) or []
                total_emis = total_regle = total_deg = 0.0
                ncc = contribuable = ""
                for f in fiscales:
                    total_emis += self.safe_float(f.get("emi_MTEM", 0), 0.0)
                    total_regle += self.safe_float(f.get("emi_MTRD", 0), 0.0)
                    total_deg += self.safe_float(f.get("emi_MTDG", 0), 0.0)
                    if not ncc:
                        ncc = self.safe_str(f.get("emi_NCC", ""))
                    if not contribuable:
                        contribuable = self.safe_str(f.get("emi_NOM", ""))
                reste = max(0.0, total_emis - total_deg - total_regle)
                return {"idparc": idparc, "exists": True, "montant_emis": total_emis, "montant_regle": total_regle,
                        "reste_a_payer": reste, "ncc": ncc, "contribuable": contribuable}
        except Exception:
            return {"idparc": idparc, "exists": False, "montant_emis": 0.0, "montant_regle": 0.0,
                    "reste_a_payer": 0.0, "ncc": "", "contribuable": ""}

    def fetch_intranet_sync(self, feature):
        return self.fetch_intranet_sync_by_idparc(self.compute_idparc(feature))

    def infer_nb_pieces_from_area(self, area_m2):
        a = self.safe_float(area_m2, 0.0)
        if a < 35:
            return 1
        if a <= 60:
            return 2
        if a <= 90:
            return 3
        return 4

    def get_monthly_rent_from_pieces(self, nb_pieces):
        if nb_pieces <= 1:
            return 35000.0
        if nb_pieces == 2:
            return 60000.0
        if nb_pieces == 3:
            return 90000.0
        return 140000.0

    def infer_levels_from_label(self, label):
        s = self.safe_str(label).lower()
        if "r+4" in s:
            return 5
        if "r+3" in s:
            return 4
        if "r+2" in s:
            return 3
        if "r+1" in s:
            return 2
        if "maison_basse" in s or "maison basse" in s:
            return 1
        if "terrain_nu" in s or "terrain nu" in s:
            return 0
        return 1

    def estimate_one_building_tax(self, building_area, building_label):
        area = self.safe_float(building_area, 0.0)
        label = self.safe_str(building_label)
        if area <= 0:
            return {"pieces": 0, "levels": 0, "monthly_rent": 0.0, "annual_rental_value": 0.0, "tax": 0.0}
        levels = self.infer_levels_from_label(label)
        pieces = self.infer_nb_pieces_from_area(area)
        monthly_rent = self.get_monthly_rent_from_pieces(pieces)
        annual_tax_per_level = (monthly_rent * 12.0) * self.TAUX_BATI
        total_tax = annual_tax_per_level * levels
        return {"pieces": pieces, "levels": levels, "monthly_rent": monthly_rent,
                "annual_rental_value": monthly_rent * 12.0 * levels, "tax": total_tax}

    def parse_resume_bati(self, txt):
        s = self.safe_str(txt).strip()
        if not s or s.lower() == "terrain_nu":
            return [(1, "terrain_nu")]
        parts = [p.strip() for p in s.split("+") if p.strip()]
        parsed = []
        for part in parts:
            tokens = part.split()
            count = 1
            label = part
            if tokens:
                try:
                    count = int(tokens[0])
                    label = " ".join(tokens[1:])
                except Exception:
                    pass
            parsed.append((count, label))
        return parsed if parsed else [(1, s)]

    def estimate_lot_details_from_attrs(self, attrs):
        lot_area = self.safe_float(attrs.get(self.FIELD_AREA, 0.0), 0.0)
        sup_bat_tot = self.safe_float(attrs.get(self.FIELD_SUP_BAT, 0.0), 0.0)
        resume = self.safe_str(attrs.get(self.FIELD_RESUME_BATI, "Terrain_nu"))
        if not resume or resume.lower() == "terrain_nu":
            tax = self.VALEUR_VENALE_M2 * lot_area * self.TAUX_TERRAIN_NU
            return {"is_built": False, "pieces": 0, "levels": 0, "monthly_rent": 0.0, "tax": tax}

        buildings = self.parse_resume_bati(resume)
        total_declared_buildings = sum(count for count, label in buildings if "terrain" not in label.lower()) or 1
        area_per_building = sup_bat_tot / float(total_declared_buildings) if total_declared_buildings > 0 else 0.0
        total_tax = total_pieces = total_levels = 0
        total_monthly_rent = 0.0
        for count, label in buildings:
            if "terrain" in label.lower():
                continue
            for _ in range(count):
                result = self.estimate_one_building_tax(area_per_building, label)
                total_tax += result["tax"]
                total_pieces += result["pieces"]
                total_levels += result["levels"]
                total_monthly_rent += result["monthly_rent"]
        return {"is_built": True, "pieces": total_pieces, "levels": total_levels,
                "monthly_rent": total_monthly_rent, "tax": total_tax}

    def collect_estimation_rows(self, layer):
        rows = []
        cache = {}
        for feat in layer.getFeatures():
            attrs = {f.name(): feat[f.name()] for f in feat.fields()}
            details = self.estimate_lot_details_from_attrs(attrs)
            imp_theo = self.safe_float(attrs.get(self.FIELD_IMPOT_THEO, 0.0), 0.0)
            imp_paye = self.safe_float(attrs.get(self.FIELD_IMPOT_PAYE, 0.0), 0.0)
            mt_emis = self.safe_float(attrs.get(self.FIELD_MONT_EMIS, 0.0), 0.0)
            reste = self.safe_float(attrs.get(self.FIELD_RESTE, 0.0), 0.0)
            perte = self.safe_float(attrs.get(self.FIELD_PERTE, 0.0), 0.0)
            statut = self.safe_str(attrs.get(self.FIELD_STATUT_FISC, ""))
            idparc = self.compute_idparc_from_attrs(attrs)
            intra = cache.get(idparc)
            if intra is None:
                intra = self.fetch_intranet_sync_by_idparc(idparc)
                cache[idparc] = intra
            rows.append({
                "fid": feat.id(),
                "section": self.safe_str(attrs.get(self.FIELD_SECTION, "")),
                "ilot": self.safe_str(attrs.get(self.FIELD_ILOT, "")),
                "lot": self.safe_str(attrs.get(self.FIELD_LOT_ID, "")),
                "parcelle": self.safe_str(attrs.get(self.FIELD_PARCELLE, "")),
                "resume": self.safe_str(attrs.get(self.FIELD_RESUME_BATI, "Terrain_nu")),
                "sup_lot": round(self.safe_float(attrs.get(self.FIELD_AREA, 0.0), 0.0), 2),
                "sup_bat": round(self.safe_float(attrs.get(self.FIELD_SUP_BAT, 0.0), 0.0), 2),
                "pieces": details["pieces"],
                "niveaux": details["levels"],
                "loyer_mensuel": details["monthly_rent"],
                "imp_theo": imp_theo,
                "imp_paye": imp_paye,
                "mt_emis": mt_emis,
                "reste": reste,
                "perte": perte,
                "statut": statut,
                "ncc": intra.get("ncc", ""),
                "contribuable": intra.get("contribuable", "")
            })
        return rows

    def _build_general_report_html(self, rows, title="Rapport fiscal détaillé - IS-CADASTRE", intro=""):
        total_theorique = sum(r.get("imp_theo", 0) for r in rows)
        total_paye = sum(r.get("imp_paye", 0) for r in rows)
        total_emis = sum(r.get("mt_emis", 0) for r in rows)
        total_reste = sum(r.get("reste", 0) for r in rows)
        total_perte = sum(r.get("perte", 0) for r in rows)
        html_parts = ["<html><head><meta charset='utf-8'>",
        """
        <style>
        body { font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #111827; }
        h1, h2 { color: #0f172a; }
        table { border-collapse: collapse; width: 100%; margin-top: 10px; margin-bottom: 24px; font-size: 10px; }
        th, td { border: 1px solid #d1d5db; padding: 5px; text-align: left; }
        th { background: #f3f4f6; }
        .kpi { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px; padding: 12px; margin-bottom: 12px; }
        .red { color: #b91c1c; font-weight: 700; }
        .orange { color: #b45309; font-weight: 700; }
        </style>
        """, "</head><body>"]
        html_parts.append(f"<h1>{html.escape(title)}</h1>")
        if intro:
            html_parts.append(f"<p>{html.escape(intro)}</p>")
        html_parts.append("<div class='kpi'>")
        html_parts.append(f"<p><b>Potentiel fiscal théorique :</b> {self.fmt_money(total_theorique)}</p>")
        html_parts.append(f"<p><b>Montant émis :</b> {self.fmt_money(total_emis)}</p>")
        html_parts.append(f"<p><b>Montant payé :</b> {self.fmt_money(total_paye)}</p>")
        html_parts.append(f"<p><b>Reste à payer :</b> <span class='orange'>{self.fmt_money(total_reste)}</span></p>")
        html_parts.append(f"<p><b>Perte fiscale :</b> <span class='red'>{self.fmt_money(total_perte)}</span></p>")
        html_parts.append("</div><h2>Détail des lots</h2><table>")
        html_parts.append("""
        <tr><th>Section</th><th>Îlot</th><th>Lot</th><th>Parcelle</th><th>Type bâti</th><th>Superficie lot</th>
        <th>Superficie bâtie</th><th>Pièces</th><th>Niveaux</th><th>Loyer mensuel</th><th>Impôt théorique</th>
        <th>Montant émis</th><th>Montant payé</th><th>Reste à payer</th><th>Perte fiscale</th><th>Statut</th><th>NCC</th><th>Contribuable</th></tr>
        """)
        for row in rows:
            html_parts.append(
                "<tr>"
                f"<td>{html.escape(str(row.get('section', '')))}</td>"
                f"<td>{html.escape(str(row.get('ilot', '')))}</td>"
                f"<td>{html.escape(str(row.get('lot', '')))}</td>"
                f"<td>{html.escape(str(row.get('parcelle', '')))}</td>"
                f"<td>{html.escape(str(row.get('resume', '')))}</td>"
                f"<td>{row.get('sup_lot', '')}</td>"
                f"<td>{row.get('sup_bat', '')}</td>"
                f"<td>{row.get('pieces', '')}</td>"
                f"<td>{row.get('niveaux', '')}</td>"
                f"<td>{self.fmt_money(row.get('loyer_mensuel', 0))}</td>"
                f"<td>{self.fmt_money(row.get('imp_theo', 0))}</td>"
                f"<td>{self.fmt_money(row.get('mt_emis', 0))}</td>"
                f"<td>{self.fmt_money(row.get('imp_paye', 0))}</td>"
                f"<td>{self.fmt_money(row.get('reste', 0))}</td>"
                f"<td>{self.fmt_money(row.get('perte', 0))}</td>"
                f"<td>{html.escape(str(row.get('statut', '')))}</td>"
                f"<td>{html.escape(str(row.get('ncc', '')))}</td>"
                f"<td>{html.escape(str(row.get('contribuable', '')))}</td>"
                "</tr>"
            )
        html_parts.append("</table></body></html>")
        return "".join(html_parts)

    def export_estimation_report_pdf(self, rows, output_path=None):
        html_content = self._build_general_report_html(rows)
        if output_path:
            if not output_path.lower().endswith('.pdf'):
                output_path += '.pdf'
            doc = QTextDocument()
            doc.setHtml(html_content)
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(output_path)
            printer.setPageMargins(12, 12, 12, 12, QPrinter.Millimeter)
            doc.print_(printer)
            return output_path
        return self.export_html_pdf(html_content, "rapport_fiscal_detaille.pdf", "Enregistrer le rapport fiscal PDF")

    def run_estimation_recettes(self):
        if self.current_task is not None:
            self.show_info("IS-CADASTRE", "Une estimation est déjà en cours.")
            return
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            self.show_error("Erreur", f"Couche '{self.LAYER_LOTS_NAME}' introuvable.")
            return
        self.ensure_estimation_fields(layer)
        features_data = [{"id": feat.id(), "attrs": {f.name(): feat[f.name()] for f in feat.fields()}} for feat in layer.getFeatures()]
        if not features_data:
            self.show_error("Erreur", "Aucun lot trouvé dans la couche INF.")
            return
        self.current_task = FiscalEstimationTask(self, features_data)
        self.current_task.progressChanged.connect(self._on_estimation_progress)
        self.current_task.taskCompleted.connect(self._on_estimation_finished_ok)
        self.current_task.taskTerminated.connect(self._on_estimation_finished_ko)
        QgsApplication.taskManager().addTask(self.current_task)
        self.iface.messageBar().pushInfo("Estimation fiscale", "Le calcul a démarré. Suis la progression dans la barre d’état.")

    def _on_estimation_progress(self, progress):
        try:
            self.iface.mainWindow().statusBar().showMessage(f"IS-CADASTRE - Estimation fiscale : {int(progress)} %")
        except Exception:
            pass

    def _apply_estimation_results_to_layer(self, results):
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            raise Exception("Couche INF introuvable au moment d’écrire les résultats.")
        self.ensure_estimation_fields(layer)
        idx = self.get_field_index_map(layer)
        layer.startEditing()
        for row in results:
            feat_id = row["feat_id"]
            layer.changeAttributeValue(feat_id, idx["theo"], row["imp_theo"])
            layer.changeAttributeValue(feat_id, idx["paye"], row["imp_paye"])
            layer.changeAttributeValue(feat_id, idx["emis"], row["mt_emis"])
            layer.changeAttributeValue(feat_id, idx["reste"], row["reste"])
            layer.changeAttributeValue(feat_id, idx["perte"], row["perte"])
            layer.changeAttributeValue(feat_id, idx["pot"], row["imp_theo"])
            layer.changeAttributeValue(feat_id, idx["statut"], row["statut"])
            layer.changeAttributeValue(feat_id, idx["fraude"], self.build_fraude_category(row["imp_theo"], row["imp_paye"], row["mt_emis"], row["reste"]))
        ok = layer.commitChanges()
        if not ok:
            layer.rollBack()
            raise Exception("Impossible d’enregistrer les résultats dans la couche INF.")

    def _on_estimation_finished_ok(self):
        try:
            task = self.current_task
            if task is None:
                return
            self._apply_estimation_results_to_layer(task.results)
            try:
                self.iface.mainWindow().statusBar().clearMessage()
            except Exception:
                pass
            dlg = EstimationResultsDialog(self.iface.mainWindow(), task.results, self.fmt_money)
            dlg.exec_()
        except Exception as e:
            self.show_error("Erreur", "Erreur à la fin de l’estimation fiscale.", str(e))
        finally:
            self.current_task = None

    def _on_estimation_finished_ko(self):
        try:
            try:
                self.iface.mainWindow().statusBar().clearMessage()
            except Exception:
                pass
            if self.current_task and self.current_task.error_message:
                self.show_error("Erreur estimation fiscale", "Le traitement n’a pas pu se terminer.", self.current_task.error_message)
            else:
                self.show_error("Estimation fiscale", "Le traitement a été interrompu ou annulé.")
        finally:
            self.current_task = None

    def move_layer_below(self, layer_to_move, reference_layer):
        try:
            root = QgsProject.instance().layerTreeRoot()
            ref_node = root.findLayer(reference_layer.id())
            move_node = root.findLayer(layer_to_move.id())
            if not ref_node or not move_node:
                return
            parent = ref_node.parent()
            children = parent.children()
            ref_index = children.index(ref_node)
            clone = move_node.clone()
            parent.insertChildNode(ref_index + 1, clone)
            parent.removeChildNode(move_node)
        except Exception:
            pass

    def run_carte_thermique(self):
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            self.show_error("Erreur", f"Couche '{self.LAYER_LOTS_NAME}' introuvable.")
            return
        if self.FIELD_PERTE not in layer.fields().names():
            self.show_error("Champ manquant", f"Le champ '{self.FIELD_PERTE}' est absent. Lance d’abord l’estimation fiscale.")
            return
        for lyr in QgsProject.instance().mapLayersByName("Carte_thermique_fiscale"):
            QgsProject.instance().removeMapLayer(lyr.id())

        progress = ProgressHelper(self.iface.mainWindow(), "Création de la carte thermique fiscale...")
        try:
            progress.update(10, "Duplication de la couche fiscale...")
            heat_layer = layer.clone()
            heat_layer.setName("Carte_thermique_fiscale")
            QgsProject.instance().addMapLayer(heat_layer)
            self.last_heatmap_layer = heat_layer

            progress.update(35, "Analyse des pertes fiscales...")
            values = [self.safe_float(f[self.FIELD_PERTE], 0.0) for f in heat_layer.getFeatures()]
            if not values:
                raise Exception("Aucune valeur disponible pour la carte thermique.")
            values_sorted = sorted(values)
            n = len(values_sorted)
            def q(p):
                idx = int((n - 1) * p) if n else 0
                return values_sorted[idx] if n else 0.0

            classes = [
                (q(0.00), q(0.20), "#2E7D32", "Très faible perte"),
                (q(0.20), q(0.40), "#8BC34A", "Faible perte"),
                (q(0.40), q(0.60), "#FDD835", "Perte modérée"),
                (q(0.60), q(0.80), "#FB8C00", "Perte élevée"),
                (q(0.80), q(1.00) + 0.0001, "#C62828", "Perte critique"),
            ]

            progress.update(65, "Application de la symbologie thermique...")
            ranges = []
            for lower, upper, color, label in classes:
                symbol = QgsFillSymbol.createSimple({
                    "color": color,
                    "outline_color": "70,70,70,120",
                    "outline_width": "0.2",
                    "style": "solid"
                })
                symbol.setOpacity(0.48)
                txt_label = f"{label} ({int(lower):,} - {int(upper):,} FCFA)".replace(",", " ")
                ranges.append(QgsRendererRange(lower, upper, symbol, txt_label))
            renderer = QgsGraduatedSymbolRenderer(self.FIELD_PERTE, ranges)
            renderer.setMode(QgsGraduatedSymbolRenderer.Custom)
            heat_layer.setRenderer(renderer)
            heat_layer.triggerRepaint()
            self.move_layer_below(heat_layer, layer)

            progress.update(100, "Carte thermique prête.")
            self.iface.messageBar().pushSuccess(
                "Carte thermique fiscale",
                "La couche Carte_thermique_fiscale a été créée. Utilise maintenant le bouton PDF Carte thermique pour l’export."
            )
        except Exception as e:
            self.show_error("Carte thermique fiscale", "Impossible de créer la carte thermique.", str(e))
        finally:
            progress.close()

    def export_heatmap_pdf(self):
        if not self.last_heatmap_layer:
            self.show_error("Carte thermique fiscale", "Crée d’abord la carte thermique avant de l’exporter.")
            return
        output_path, _ = QFileDialog.getSaveFileName(
            self.iface.mainWindow(), "Exporter la carte thermique en PDF",
            os.path.expanduser("~/carte_thermique_fiscale.pdf"), "Fichier PDF (*.pdf)"
        )
        if not output_path:
            return
        if not output_path.lower().endswith(".pdf"):
            output_path += ".pdf"
        ok = self.export_layout_map_pdf(
            output_path,
            "Carte thermique fiscale",
            "Visualisation des pertes fiscales calculées à partir des données du bâti et de l’intranet.",
            [self.last_heatmap_layer]
        )
        if ok:
            self.show_info("Export PDF", f"Carte thermique exportée :\n{output_path}")
        else:
            self.show_error("Export PDF", "Échec de l’export de la carte thermique.")

    def activate_simulateur_lot(self):
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            self.show_error("Erreur", f"Couche '{self.LAYER_LOTS_NAME}' introuvable.")
            return
        self.identify_tool = LotIdentifyTool(self.canvas, layer, self.show_simulation_dialog)
        self.canvas.setMapTool(self.identify_tool)
        try:
            self.canvas.setCursor(QCursor(Qt.CrossCursor))
        except Exception:
            pass
        self.iface.messageBar().pushInfo("Simulateur fiscal", "Clique maintenant sur un lot pour afficher sa simulation fiscale détaillée.")

    def _build_simulation_data(self, feature, progress=None):
        attrs = {f.name(): feature[f.name()] for f in feature.fields()}
        if progress:
            progress.update(15, "Lecture des attributs du lot...")
        lot_id = self.safe_str(attrs.get(self.FIELD_LOT_ID, "?"))
        section = self.safe_str(attrs.get(self.FIELD_SECTION, "?"))
        ilot = self.safe_str(attrs.get(self.FIELD_ILOT, "?"))
        parcelle = self.safe_str(attrs.get(self.FIELD_PARCELLE, "?"))
        area = self.safe_float(attrs.get(self.FIELD_AREA, 0.0), 0.0)
        nb_bat = self.safe_int(attrs.get(self.FIELD_NB_BAT, 0), 0)
        sup_bat = self.safe_float(attrs.get(self.FIELD_SUP_BAT, 0.0), 0.0)
        type_reel = self.safe_str(attrs.get(self.FIELD_RESUME_BATI, "Terrain_nu"))

        if progress:
            progress.update(45, "Calcul de la simulation fiscale...")
        details = self.estimate_lot_details_from_attrs(attrs)
        imp_theorique = details["tax"]

        if progress:
            progress.update(70, "Interrogation de l’intranet fiscal...")
        intra = self.fetch_intranet_sync(feature)
        imp_paye = intra["montant_regle"]
        mt_emis = intra["montant_emis"]
        reste = intra["reste_a_payer"]
        perte = max(0.0, imp_theorique - imp_paye)
        diagnostic = self.build_fraude_category(imp_theorique, imp_paye, mt_emis, reste)

        if progress:
            progress.update(100, "Simulation terminée.")
        return {
            "section": section, "ilot": ilot, "lot": lot_id, "parcelle": parcelle,
            "area": area, "type_reel": type_reel, "nb_bat": nb_bat, "sup_bat": sup_bat,
            "pieces": details["pieces"], "levels": details["levels"],
            "monthly_rent": details["monthly_rent"], "idparc": intra["idparc"],
            "ncc": intra["ncc"] or "Non trouvé", "contribuable": intra["contribuable"] or "Non trouvé",
            "mt_emis": mt_emis, "imp_paye": imp_paye, "reste": reste,
            "imp_theorique": imp_theorique, "perte": perte, "diagnostic": diagnostic
        }

    def show_simulation_dialog(self, feature):
        progress = ProgressHelper(self.iface.mainWindow(), "Simulation fiscale du lot...")
        try:
            data = self._build_simulation_data(feature, progress)
            self.last_simulation_data = data
            dlg = SimulationDialog(self.iface.mainWindow(), data, self.fmt_money, self.export_simulation_pdf)
            dlg.exec_()
        except Exception:
            self.show_error("Erreur", "Erreur pendant la simulation du lot.", traceback.format_exc())
        finally:
            progress.close()

    def export_simulation_pdf(self, data=None):
        data = data or self.last_simulation_data
        if not data:
            self.show_error("Simulation fiscale", "Aucune simulation disponible à exporter.")
            return
        html_content = f"""
        <html><head><meta charset='utf-8'>
        <style>
        body {{ font-family: Segoe UI, Arial, sans-serif; margin:24px; }}
        h1 {{ color:#111827; }}
        table {{ border-collapse: collapse; width:100%; }}
        td {{ border:1px solid #d1d5db; padding:8px; }}
        .alert {{ color:#b91c1c; font-weight:bold; }}
        </style></head><body>
        <h1>Simulation fiscale du lot {html.escape(str(data.get('lot', '')))}</h1>
        <table>
        <tr><td>Section</td><td>{html.escape(str(data.get('section', '')))}</td></tr>
        <tr><td>Îlot</td><td>{html.escape(str(data.get('ilot', '')))}</td></tr>
        <tr><td>Lot</td><td>{html.escape(str(data.get('lot', '')))}</td></tr>
        <tr><td>Parcelle</td><td>{html.escape(str(data.get('parcelle', '')))}</td></tr>
        <tr><td>Type réel détecté</td><td>{html.escape(str(data.get('type_reel', '')))}</td></tr>
        <tr><td>Superficie lot</td><td>{data.get('area', 0.0):.2f} m²</td></tr>
        <tr><td>Superficie bâtie</td><td>{data.get('sup_bat', 0.0):.2f} m²</td></tr>
        <tr><td>Pièces estimées</td><td>{data.get('pieces', 0)}</td></tr>
        <tr><td>Niveaux estimés</td><td>{data.get('levels', 0)}</td></tr>
        <tr><td>Loyer mensuel simulé</td><td>{self.fmt_money(data.get('monthly_rent', 0))}</td></tr>
        <tr><td>IDPARC</td><td>{html.escape(str(data.get('idparc', '')))}</td></tr>
        <tr><td>NCC</td><td>{html.escape(str(data.get('ncc', '')))}</td></tr>
        <tr><td>Contribuable</td><td>{html.escape(str(data.get('contribuable', '')))}</td></tr>
        <tr><td>Montant émis</td><td>{self.fmt_money(data.get('mt_emis', 0))}</td></tr>
        <tr><td>Montant payé</td><td>{self.fmt_money(data.get('imp_paye', 0))}</td></tr>
        <tr><td>Reste à payer</td><td>{self.fmt_money(data.get('reste', 0))}</td></tr>
        <tr><td>Impôt théorique</td><td>{self.fmt_money(data.get('imp_theorique', 0))}</td></tr>
        <tr><td class='alert'>Perte fiscale estimée</td><td class='alert'>{self.fmt_money(data.get('perte', 0))}</td></tr>
        <tr><td>Diagnostic</td><td>{html.escape(str(data.get('diagnostic', '')))}</td></tr>
        </table></body></html>
        """
        path = self.export_html_pdf(html_content, f"simulation_lot_{data.get('lot', 'x')}.pdf", "Exporter la simulation fiscale en PDF")
        if path:
            self.show_info("Export PDF", f"Simulation exportée :\n{path}")

    def run_detection_fraude(self):
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            self.show_error("Erreur", f"Couche '{self.LAYER_LOTS_NAME}' introuvable.")
            return
        if self.FIELD_PERTE not in layer.fields().names():
            self.show_error("Détection fraude", "Lance d’abord l’estimation fiscale pour remplir les champs d’analyse.")
            return
        self.ensure_estimation_fields(layer)
        idx = self.get_field_index_map(layer)

        layer.startEditing()
        for feat in layer.getFeatures():
            imp_theo = self.safe_float(feat[self.FIELD_IMPOT_THEO], 0.0)
            imp_paye = self.safe_float(feat[self.FIELD_IMPOT_PAYE], 0.0)
            mt_emis = self.safe_float(feat[self.FIELD_MONT_EMIS], 0.0)
            reste = self.safe_float(feat[self.FIELD_RESTE], 0.0)
            fraud = self.build_fraude_category(imp_theo, imp_paye, mt_emis, reste)
            layer.changeAttributeValue(feat.id(), idx["fraude"], fraud)
        if not layer.commitChanges():
            layer.rollBack()
            self.show_error("Détection fraude", "Impossible d’écrire la catégorie de fraude dans la couche.")
            return

        for lyr in QgsProject.instance().mapLayersByName("Detection_fraude_fiscale"):
            QgsProject.instance().removeMapLayer(lyr.id())
        fraud_layer = layer.clone()
        fraud_layer.setName("Detection_fraude_fiscale")
        QgsProject.instance().addMapLayer(fraud_layer)
        self.last_fraude_layer = fraud_layer

        categories = []
        defs = [
            ("Conforme", QColor("#4CAF50"), "Conforme"),
            ("Sous-évalué", QColor("#FB8C00"), "Sous-évalué"),
            ("Non imposé", QColor("#C62828"), "Non imposé"),
            ("Impayé", QColor("#8E24AA"), "Impayé"),
            ("Paiement partiel", QColor("#FDD835"), "Paiement partiel"),
            ("Non documenté", QColor("#90A4AE"), "Non documenté"),
        ]
        for value, color, label in defs:
            symbol = QgsFillSymbol.createSimple({
                "color": f"{color.red()},{color.green()},{color.blue()},160",
                "outline_color": "60,60,60,180",
                "outline_width": "0.3",
                "style": "solid"
            })
            categories.append(QgsRendererCategory(value, symbol, label))
        renderer = QgsCategorizedSymbolRenderer(self.FIELD_FRAUDE, categories)
        fraud_layer.setRenderer(renderer)
        fraud_layer.triggerRepaint()
        self.move_layer_below(fraud_layer, layer)

        count_suspects = sum(1 for f in fraud_layer.getFeatures() if self.safe_str(f[self.FIELD_FRAUDE], "") != "Conforme")
        self.iface.messageBar().pushSuccess(
            "Détection fraude",
            f"Couche Detection_fraude_fiscale créée avec légende. {count_suspects} lot(s) non conformes détecté(s)."
        )

    def export_fraude_pdf(self):
        if not self.last_fraude_layer:
            self.show_error("Détection fraude", "Lance d’abord la détection de fraude avant l’export PDF.")
            return
        output_path, _ = QFileDialog.getSaveFileName(
            self.iface.mainWindow(), "Exporter la détection de fraude en PDF",
            os.path.expanduser("~/detection_fraude_fiscale.pdf"), "Fichier PDF (*.pdf)"
        )
        if not output_path:
            return
        if not output_path.lower().endswith(".pdf"):
            output_path += ".pdf"
        ok = self.export_layout_map_pdf(
            output_path,
            "Détection de fraude fiscale",
            "Classification des lots selon le niveau d’anomalie fiscale.",
            [self.last_fraude_layer]
        )
        if ok:
            self.show_info("Export PDF", f"Détection de fraude exportée :\n{output_path}")
        else:
            self.show_error("Export PDF", "Échec de l’export de la détection de fraude.")

    def export_full_rapport_fiscal(self):
        layer = self.get_layer_by_name(self.LAYER_LOTS_NAME)
        if not layer:
            self.show_error("Rapport fiscal", "La couche INF est introuvable.")
            return
        try:
            rows = self.collect_estimation_rows(layer)
            if not rows:
                self.show_error("Rapport fiscal", "Aucune donnée fiscale à exporter.")
                return
            path = self.export_estimation_report_pdf(rows)
            if path:
                self.show_info("Rapport fiscal", f"Rapport exporté :\n{path}")
        except Exception as e:
            self.show_error("Rapport fiscal", "Le rapport fiscal n’a pas pu être généré.", str(e))

    def init_toolbar(self, toolbar):
        self.toolbar = toolbar
        if self.action_estimation or self.action_heatmap or self.action_simulateur:
            return

        self.action_estimation = QAction("💰 Estimation fiscale", self.iface.mainWindow())
        self.action_estimation.setToolTip("Estimation fiscale en arrière-plan")
        self.action_estimation.triggered.connect(self.run_estimation_recettes)

        self.action_heatmap = QAction("🌡 Carte thermique fiscale", self.iface.mainWindow())
        self.action_heatmap.setToolTip("Créer une couche thermique transparente des pertes fiscales")
        self.action_heatmap.triggered.connect(self.run_carte_thermique)

        self.action_heatmap_pdf = QAction("🧾 PDF Carte thermique", self.iface.mainWindow())
        self.action_heatmap_pdf.setToolTip("Exporter la carte thermique fiscale en PDF")
        self.action_heatmap_pdf.triggered.connect(self.export_heatmap_pdf)

        self.action_simulateur = QAction("🧮 Simulateur fiscal lot", self.iface.mainWindow())
        self.action_simulateur.setToolTip("Cliquer sur un lot pour afficher sa simulation fiscale détaillée")
        self.action_simulateur.triggered.connect(self.activate_simulateur_lot)

        self.action_fraude = QAction("🚨 Détection fraude", self.iface.mainWindow())
        self.action_fraude.setToolTip("Créer une couche catégorisée des anomalies fiscales")
        self.action_fraude.triggered.connect(self.run_detection_fraude)

        self.action_fraude_pdf = QAction("📕 PDF Fraude", self.iface.mainWindow())
        self.action_fraude_pdf.setToolTip("Exporter la carte de fraude fiscale en PDF")
        self.action_fraude_pdf.triggered.connect(self.export_fraude_pdf)

        toolbar.addSeparator()
        toolbar.addAction(self.action_estimation)
        toolbar.addAction(self.action_heatmap)
        toolbar.addAction(self.action_heatmap_pdf)
        toolbar.addAction(self.action_simulateur)
        toolbar.addAction(self.action_fraude)
        toolbar.addAction(self.action_fraude_pdf)

    def unload_toolbar(self):
        if self.toolbar:
            for action in [
                self.action_estimation, self.action_heatmap, self.action_heatmap_pdf,
                self.action_simulateur, self.action_fraude, self.action_fraude_pdf
            ]:
                if action:
                    self.toolbar.removeAction(action)
        self.action_estimation = None
        self.action_heatmap = None
        self.action_heatmap_pdf = None
        self.action_simulateur = None
        self.action_fraude = None
        self.action_fraude_pdf = None
