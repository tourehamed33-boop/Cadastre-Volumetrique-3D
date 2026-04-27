# -*- coding: utf-8 -*-
"""
bati_connector.py
Affiche dans INFORMATIONS FISCALES :
- Type bâti détaillé depuis resume_bati
- Superficie totale bâtie
- Nombre de bâtiments
- Tableau fiscal intranet
"""

from qgis.utils import iface
from qgis.PyQt.QtCore import Qt, QUrl, QTimer
from qgis.PyQt.QtWidgets import QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget, QHeaderView
from qgis.PyQt.QtGui import QFont, QColor
from qgis.PyQt.QtNetwork import QNetworkAccessManager, QNetworkRequest
import json

from .iscadastre_hook_bus import register_hook

BASE_URL = "http://172.16.0.116:8080"
API_KEY  = "c2lmIDEyXzIx"

FIELD_SECTION_CANDIDATES  = ["Section", "SECTION", "Nom_Sect", "NOM_SECTI", "NOM_SECT"]
FIELD_PARCELLE_CANDIDATES = ["Parcelles", "PARCELLES", "Parcelle", "PARCELLE", "NUM_PARC", "NUM_PARCEL"]

FIELD_STATUT_LOT = "statut_lot"
FIELD_SUP_BAT    = "sup_bat_tot"
FIELD_NB_BAT     = "nb_bat"
FIELD_RESUME     = "resume_bati"
FIELD_CLASSE_BAT = "classe_bat"


def _find_field(layer, candidates):
    for name in candidates:
        if layer.fields().indexFromName(name) >= 0:
            return name
    return None

def _to_float(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default

def _to_int(v, default=0):
    try:
        return int(v)
    except Exception:
        try:
            return int(float(v))
        except Exception:
            return default

def _fmt0(x):
    try:
        return f"{float(x):,.0f}".replace(",", " ")
    except Exception:
        return str(x)

def _type_bati_text(attr_map):
    statut = str(attr_map.get(FIELD_STATUT_LOT, "") or "").strip()
    nb = _to_int(attr_map.get(FIELD_NB_BAT, 0), 0)
    sup = _to_float(attr_map.get(FIELD_SUP_BAT, 0), 0.0)
    resume = str(attr_map.get(FIELD_RESUME, "") or "").strip()
    classe_simple = str(attr_map.get(FIELD_CLASSE_BAT, "") or "").strip()

    if statut.lower() == "terrain_nu" or nb == 0 or sup <= 0:
        return "Terrain nu"

    if resume and resume.lower() != "terrain_nu":
        return resume

    if classe_simple:
        return classe_simple

    return "Terrain bâti"

def bati_resume(attr_map):
    nb = _to_int(attr_map.get(FIELD_NB_BAT, 0), 0)
    sup = _to_float(attr_map.get(FIELD_SUP_BAT, 0), 0.0)
    type_bati = _type_bati_text(attr_map)

    if type_bati.lower() == "terrain nu":
        return "Type bâti : Terrain nu\nSuperficie totale bâtie : 0 m²\nNombre de bâtiments : 0"

    return (
        f"Type bâti : {type_bati}\n"
        f"Superficie totale bâtie : {_fmt0(sup)} m²\n"
        f"Nombre de bâtiments : {nb}"
    )

def compute_idparc(attr_map, sec_field=None, parc_field=None):
    for k in ("IDPARC", "IdParc", "idparc"):
        v = attr_map.get(k)
        if v not in (None, "", "NULL"):
            return str(v).strip()

    if sec_field and parc_field:
        sec = str(attr_map.get(sec_field, "") or "").strip().upper()
        parc = str(attr_map.get(parc_field, "") or "").strip()
        if sec and parc:
            return "102" + sec + parc

    return ""

def ensure_fiscal_ui(dialog):
    if getattr(dialog, "_isc_fiscal_ui", None) is not None:
        return dialog._isc_fiscal_ui

    fiscal_tab = dialog.tabs.widget(2)
    lay = fiscal_tab.layout()
    if lay is None:
        lay = QVBoxLayout(fiscal_tab)

    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 8, 0, 0)
    v.setSpacing(8)

    lab_bati = QLabel("")
    lab_bati.setWordWrap(True)
    lab_bati.setStyleSheet("""
        padding:14px; border:1px solid #d1d5db; border-radius:12px;
        background:#ffffff; font-weight:900; color:#111827;
    """)
    v.addWidget(lab_bati)

    lab_status = QLabel("")
    lab_status.setWordWrap(True)
    lab_status.setStyleSheet("color:#374151; font-size:12px;")
    v.addWidget(lab_status)

    table = QTableWidget(0, 15)
    headers = [
        "IDPARC", "NCC", "CONTRIBUABLE", "LOT", "ILOT", "COPRO-PRIÉTÉ",
        "ANNÉE\nIMPOSITION", "NATURE\nIMPOSITION", "VALEUR\nVENALE",
        "VALEUR\nLOCATIVE", "MONTANT\nDE BASE", "MONTANT\nD'ÉMISSION",
        "MONTANT\nDÉGRÈVEMENT", "MONTANT\nDE RÈGLEMENT", "RESTE\nA PAYER"
    ]
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.setEditTriggers(QTableWidget.NoEditTriggers)
    table.setSelectionBehavior(QTableWidget.SelectRows)
    table.setSelectionMode(QTableWidget.SingleSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    v.addWidget(table)

    try:
        lay.insertWidget(1, box)
    except Exception:
        lay.addWidget(box)

    dialog._isc_fiscal_ui = (lab_bati, lab_status, table)
    return dialog._isc_fiscal_ui

def fill_fiscal_table(table, rows):
    table.setRowCount(0)
    bold = QFont()
    bold.setBold(True)

    for r, row in enumerate(rows):
        table.insertRow(r)
        cols = [
            row.get("IdParc", ""),
            row.get("Ncc", ""),
            row.get("Contribuable", ""),
            row.get("Lot", ""),
            row.get("Ilot", ""),
            row.get("Copropriete", ""),
            row.get("AnneeImposition", ""),
            row.get("NatureImposition", ""),
            row.get("ValeurVenale", 0),
            row.get("ValeurLocative", 0),
            row.get("MontantBase", 0),
            row.get("MontantEmission", 0),
            row.get("MontantDegrevement", 0),
            row.get("MontantReglement", 0),
            row.get("ResteAPayer", 0),
        ]

        for c, val in enumerate(cols):
            it = QTableWidgetItem(str(val))
            if c >= 8:
                it.setText(_fmt0(val))
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            else:
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            table.setItem(r, c, it)

        reste = _to_float(row.get("ResteAPayer", 0), 0.0)
        it_rest = table.item(r, 14)
        if reste > 0:
            it_rest.setForeground(QColor("red"))
            it_rest.setFont(bold)

def _get_net_mgr(ctrl):
    if getattr(ctrl, "_isc_net_mgr_fiscal", None) is None:
        ctrl._isc_net_mgr_fiscal = QNetworkAccessManager(iface.mainWindow())
    return ctrl._isc_net_mgr_fiscal

def query_intranet_idparc(ctrl, idparc, on_done_safe):
    url = f"{BASE_URL}/lot/findByReferenceCadastrale?IDPARC={idparc}&KEY={API_KEY}"
    mgr = _get_net_mgr(ctrl)
    req = QNetworkRequest(QUrl(url))
    req.setRawHeader(b"Accept", b"application/json, text/plain, */*")

    try:
        req.setAttribute(QNetworkRequest.TransferTimeoutAttribute, 60000)
    except Exception:
        pass

    try:
        last = getattr(ctrl, "_isc_last_reply_fiscal", None)
        if last is not None:
            try:
                last.abort()
            except Exception:
                pass
    except Exception:
        pass

    reply = mgr.get(req)
    ctrl._isc_last_reply_fiscal = reply

    def _finished():
        try:
            if reply.error():
                err = f"Erreur réseau: {reply.errorString()}"
                QTimer.singleShot(0, lambda: on_done_safe([], err))
                return

            data = bytes(reply.readAll()).decode("utf-8", errors="replace")
            if not data.strip():
                QTimer.singleShot(0, lambda: on_done_safe([], "Réponse vide du serveur."))
                return

            root = json.loads(data)
            if not isinstance(root, list) or len(root) == 0:
                QTimer.singleShot(0, lambda: on_done_safe([], "Aucun lot trouvé pour cet IDPARC."))
                return

            fiscales = root[0].get("fiscales", []) or []
            if not fiscales:
                QTimer.singleShot(0, lambda: on_done_safe([], "Lot trouvé mais aucune donnée fiscale."))
                return

            rows = []
            seen = set()
            for f in fiscales:
                annee = f.get("emi_ANNEE", "")
                nat = f.get("emi_NAT", "")
                mtem = _to_float(f.get("emi_MTEM", 0), 0.0)
                mtdg = _to_float(f.get("emi_MTDG", 0), 0.0)
                mtrd = _to_float(f.get("emi_MTRD", 0), 0.0)

                key = f"{annee}|{nat}|{mtem}|{mtrd}"
                if key in seen:
                    continue
                seen.add(key)

                nature = "NORMALE" if nat == "N" else ("RAPPEL" if nat == "R" else str(nat))
                reste = mtem - mtdg - mtrd

                rows.append({
                    "IdParc": f.get("emi_IDPARC", idparc),
                    "Ncc": f.get("emi_NCC", ""),
                    "Contribuable": f.get("emi_NOM", ""),
                    "Lot": "Lt" + str(f.get("emi_BIEN_LOT", "")),
                    "Ilot": f.get("emi_BIEN_ILOT", ""),
                    "Copropriete": (f.get("emi_BIEN_NUMCOP", "") or "ND"),
                    "AnneeImposition": int(annee) if str(annee).isdigit() else 0,
                    "NatureImposition": nature,
                    "ValeurVenale": _to_float(f.get("emi_VAL_VEN", 0), 0.0),
                    "ValeurLocative": _to_float(f.get("emi_VAL_LOC", 0), 0.0),
                    "MontantBase": _to_float(f.get("emi_MTBASE", 0), 0.0),
                    "MontantEmission": mtem,
                    "MontantDegrevement": mtdg,
                    "MontantReglement": mtrd,
                    "ResteAPayer": reste,
                })

            QTimer.singleShot(0, lambda: on_done_safe(rows, None))

        except Exception as ex:
            QTimer.singleShot(0, lambda: on_done_safe([], f"Erreur parsing JSON: {ex}"))
        finally:
            try:
                reply.deleteLater()
            except Exception:
                pass

    reply.finished.connect(_finished)

def hook_bati(feat, layer, dialog, attr_map):
    mw = iface.mainWindow()
    ctrl = getattr(mw, "_fiche_controller", None)
    if ctrl is None:
        return

    lab_bati, lab_status, table = ensure_fiscal_ui(dialog)
    token = getattr(dialog, "_isc_fiscal_token", 0) + 1
    dialog._isc_fiscal_token = token

    lab_bati.setText(bati_resume(attr_map))

    sec_field = _find_field(layer, FIELD_SECTION_CANDIDATES)
    parc_field = _find_field(layer, FIELD_PARCELLE_CANDIDATES)
    idparc = compute_idparc(attr_map, sec_field, parc_field)

    if not idparc:
        lab_status.setText("⚠️ IDPARC introuvable (champ IDPARC ou Section+Parcelles).")
        table.setRowCount(0)
        return

    lab_status.setText(f"⏳ Connexion intranet… IDPARC = {idparc}")
    table.setRowCount(0)

    def on_done_safe(rows, error):
        if getattr(dialog, "_isc_fiscal_token", None) != token:
            return

        try:
            _ = dialog.windowTitle()
        except Exception:
            return

        if error:
            try:
                lab_status.setText("❌ " + error)
                table.setRowCount(0)
            except Exception:
                pass
        else:
            try:
                lab_status.setText(f"✅ {len(rows)} ligne(s) fiscale(s) trouvée(s).")
                fill_fiscal_table(table, rows)
            except Exception:
                pass

    query_intranet_idparc(ctrl, idparc, on_done_safe)

register_hook("bati_fiscal", hook_bati)
iface.messageBar().pushSuccess("IS-CADASTRE", "bati_connector chargé ✅")