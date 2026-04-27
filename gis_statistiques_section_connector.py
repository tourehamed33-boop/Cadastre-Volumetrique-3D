# -*- coding: utf-8 -*-
"""
gis_statistiques_section_connector.py
Statistiques cohérentes basées sur resume_bati.
"""

from qgis.utils import iface
from qgis.PyQt.QtCore import Qt, QUrl, QTimer, QObject
from qgis.PyQt.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton, QProgressBar, QHBoxLayout
from qgis.PyQt.QtNetwork import QNetworkAccessManager, QNetworkRequest
from qgis.core import QgsFeatureRequest
import json

from .iscadastre_hook_bus import register_hook

BASE_URL = "http://172.16.0.116:8080"
API_KEY  = "c2lmIDEyXzIx"

FIELD_SECTION_CANDIDATES  = ["Section", "SECTION", "Nom_Sect", "NOM_SECTI", "NOM_SECT"]
FIELD_PARCELLE_CANDIDATES = ["Parcelles", "PARCELLES", "Parcelle", "PARCELLE", "NUM_PARC", "NUM_PARCEL"]

FIELD_STATUT_LOT = "statut_lot"
FIELD_NB_BAT     = "nb_bat"
FIELD_RESUME     = "resume_bati"


def _find_field(layer, candidates):
    for name in candidates:
        if layer.fields().indexFromName(name) >= 0:
            return name
    return None

def _compute_idparc(attr_map, sec_field, parc_field):
    for k in ("IDPARC", "IdParc", "idparc"):
        v = attr_map.get(k)
        if v not in (None, "", "NULL"):
            return str(v).strip()

    sec = str(attr_map.get(sec_field, "") or "").strip().upper()
    parc = str(attr_map.get(parc_field, "") or "").strip()
    if sec and parc:
        return "102" + sec + parc
    return ""

def _classify_lot(attr_map):
    statut = str(attr_map.get(FIELD_STATUT_LOT, "") or "").strip().lower()
    nb_bat = attr_map.get(FIELD_NB_BAT, 0) or 0
    resume = str(attr_map.get(FIELD_RESUME, "") or "").strip().lower()

    try:
        nb_bat = int(nb_bat)
    except Exception:
        nb_bat = 0

    if "terrain_nu" in statut or nb_bat == 0 or resume == "terrain_nu" or resume == "":
        return "NU"

    has_maison = "maison_basse" in resume
    has_rplus = "r+" in resume

    if has_maison and has_rplus:
        return "MIXTE"
    if has_maison:
        return "MAISON_BASSE"
    if has_rplus:
        return "RPLUS"

    return "BATI_INDEFINI"

def _ensure_stats_tab(dialog):
    if getattr(dialog, "_isc_stats_ui", None) is not None:
        return dialog._isc_stats_ui

    tab = QWidget()
    v = QVBoxLayout(tab)
    v.setContentsMargins(12, 12, 12, 12)
    v.setSpacing(10)

    title = QLabel("STATISTIQUES DE LA SECTION")
    title.setStyleSheet("font-weight:900; font-size:14px; color:#111827;")
    v.addWidget(title)

    lab_local = QLabel("")
    lab_local.setWordWrap(True)
    lab_local.setStyleSheet("""
        padding:12px; border:1px solid #e5e7eb; border-radius:12px;
        background:#ffffff; font-weight:800; color:#111827;
    """)
    v.addWidget(lab_local)

    row = QHBoxLayout()
    lab_intra = QLabel("Intranet : non calculé.")
    lab_intra.setWordWrap(True)
    lab_intra.setStyleSheet("color:#374151; font-size:12px;")
    btn_calc = QPushButton("Calculer via intranet")
    row.addWidget(lab_intra, 1)
    row.addWidget(btn_calc, 0)
    v.addLayout(row)

    prog = QProgressBar()
    prog.setRange(0, 100)
    prog.setValue(0)
    prog.setVisible(False)
    v.addWidget(prog)

    v.addStretch(1)

    dialog.tabs.addTab(tab, "STATISTIQUE")
    dialog._isc_stats_ui = (tab, lab_local, lab_intra, btn_calc, prog)
    return dialog._isc_stats_ui

def _get_mgr(ctrl):
    if getattr(ctrl, "_isc_net_mgr_stats", None) is None:
        ctrl._isc_net_mgr_stats = QNetworkAccessManager(iface.mainWindow())
    return ctrl._isc_net_mgr_stats

def _get_cache(ctrl):
    if getattr(ctrl, "_isc_stats_cache", None) is None:
        ctrl._isc_stats_cache = {}
    return ctrl._isc_stats_cache

def _to_float(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default

def _fetch_fiscales(ctrl, idparc, on_done_safe):
    url = f"{BASE_URL}/lot/findByReferenceCadastrale?IDPARC={idparc}&KEY={API_KEY}"
    mgr = _get_mgr(ctrl)
    req = QNetworkRequest(QUrl(url))
    req.setRawHeader(b"Accept", b"application/json, text/plain, */*")
    try:
        req.setAttribute(QNetworkRequest.TransferTimeoutAttribute, 60000)
    except Exception:
        pass

    reply = mgr.get(req)

    def _finished():
        try:
            if reply.error():
                QTimer.singleShot(0, lambda: on_done_safe(None, f"Erreur réseau: {reply.errorString()}"))
                return

            data = bytes(reply.readAll()).decode("utf-8", errors="replace")
            root = json.loads(data) if data.strip() else None

            if not isinstance(root, list) or len(root) == 0:
                QTimer.singleShot(0, lambda: on_done_safe({"impose": False, "impaye": False}, None))
                return

            fiscales = root[0].get("fiscales", []) or []
            if not fiscales:
                QTimer.singleShot(0, lambda: on_done_safe({"impose": False, "impaye": False}, None))
                return

            impaye = False
            for f in fiscales:
                mtem = _to_float(f.get("emi_MTEM", 0), 0.0)
                mtdg = _to_float(f.get("emi_MTDG", 0), 0.0)
                mtrd = _to_float(f.get("emi_MTRD", 0), 0.0)
                if (mtem - mtdg - mtrd) > 0:
                    impaye = True
                    break

            QTimer.singleShot(0, lambda: on_done_safe({"impose": True, "impaye": impaye}, None))

        except Exception as ex:
            QTimer.singleShot(0, lambda: on_done_safe(None, f"Erreur JSON: {ex}"))
        finally:
            try:
                reply.deleteLater()
            except Exception:
                pass

    reply.finished.connect(_finished)

class _Runner(QObject):
    def __init__(self, ctrl, idparcs, ui_setter, token_getter):
        super().__init__(iface.mainWindow())
        self.ctrl = ctrl
        self.idparcs = idparcs
        self.ui_setter = ui_setter
        self.token_getter = token_getter
        self.cache = _get_cache(ctrl)
        self.i = 0
        self.imposes = 0
        self.impayes = 0
        self.errors = 0

    def start(self):
        self._next()

    def _next(self):
        if not self.token_getter():
            return

        if self.i >= len(self.idparcs):
            self.ui_setter(True, self.imposes, self.impayes, self.errors, 100)
            return

        idp = self.idparcs[self.i]

        if idp in self.cache:
            res = self.cache[idp]
            if res.get("impose"):
                self.imposes += 1
            if res.get("impaye"):
                self.impayes += 1

            self.i += 1
            self.ui_setter(False, self.imposes, self.impayes, self.errors,
                           int(100 * self.i / max(1, len(self.idparcs))))
            QTimer.singleShot(0, self._next)
            return

        def done(res, err):
            if not self.token_getter():
                return

            if err:
                self.errors += 1
            else:
                self.cache[idp] = res
                if res.get("impose"):
                    self.imposes += 1
                if res.get("impaye"):
                    self.impayes += 1

            self.i += 1
            self.ui_setter(False, self.imposes, self.impayes, self.errors,
                           int(100 * self.i / max(1, len(self.idparcs))))
            QTimer.singleShot(0, self._next)

        _fetch_fiscales(self.ctrl, idp, done)

def _compute_section_stats_local(layer, section_value, sec_field, parc_field):
    sec_val = section_value.replace("'", "''")
    req = QgsFeatureRequest().setFilterExpression(f"\"{sec_field}\" = '{sec_val}'")

    total = nu = maison = rplus = mixte = indef = 0
    idparcs = []
    flds = layer.fields()

    for f in layer.getFeatures(req):
        total += 1
        attrs = f.attributes()
        a = {flds[i].name(): attrs[i] for i in range(len(flds))}

        c = _classify_lot(a)
        if c == "NU":
            nu += 1
        elif c == "MAISON_BASSE":
            maison += 1
        elif c == "RPLUS":
            rplus += 1
        elif c == "MIXTE":
            mixte += 1
        else:
            indef += 1

        idp = _compute_idparc(a, sec_field, parc_field)
        if idp:
            idparcs.append(idp)

    idparcs = list(dict.fromkeys(idparcs))
    return {
        "total": total,
        "nu": nu,
        "maison": maison,
        "rplus": rplus,
        "mixte": mixte,
        "indef": indef,
        "idparcs": idparcs
    }

def hook_stats(feat, layer, dialog, attr_map):
    mw = iface.mainWindow()
    ctrl = getattr(mw, "_fiche_controller", None)
    if ctrl is None:
        return

    tab, lab_local, lab_intra, btn_calc, prog = _ensure_stats_tab(dialog)

    sec_field = _find_field(layer, FIELD_SECTION_CANDIDATES)
    parc_field = _find_field(layer, FIELD_PARCELLE_CANDIDATES)

    if not sec_field or not parc_field:
        lab_local.setText("⚠️ Champs Section/Parcelle introuvables dans la couche.")
        btn_calc.setEnabled(False)
        prog.setVisible(False)
        return

    section_value = str(attr_map.get(sec_field, "") or "").strip()
    if not section_value:
        lab_local.setText("⚠️ Valeur SECTION vide sur le lot cliqué.")
        btn_calc.setEnabled(False)
        prog.setVisible(False)
        return

    s = _compute_section_stats_local(layer, section_value, sec_field, parc_field)

    lab_local.setText(
        f"Section : {section_value}\n"
        f"Total lots : {s['total']}\n"
        f"• Terrains nus : {s['nu']}\n"
        f"• Terrains bâtis (Maison basse seule) : {s['maison']}\n"
        f"• Terrains bâtis (R+ seul) : {s['rplus']}\n"
        f"• Terrains bâtis mixtes (Maison basse + R+) : {s['mixte']}\n"
        + (f"• Terrains bâtis indéfinis : {s['indef']}\n" if s['indef'] else "")
    )

    idparcs = s["idparcs"]
    if not idparcs:
        lab_intra.setText("⚠️ Aucun IDPARC calculable dans cette section.")
        btn_calc.setEnabled(False)
        prog.setVisible(False)
        return

    token = getattr(dialog, "_isc_stats_token", 0) + 1
    dialog._isc_stats_token = token

    def token_ok():
        try:
            _ = dialog.windowTitle()
        except Exception:
            return False
        return getattr(dialog, "_isc_stats_token", None) == token

    btn_calc.setEnabled(True)
    lab_intra.setText(f"Intranet : prêt. Lots à vérifier = {len(idparcs)}")
    prog.setVisible(False)
    prog.setValue(0)

    def ui_setter(done, imposes, impayes, errors, progress):
        if not token_ok():
            return
        prog.setVisible(True)
        prog.setValue(progress)

        if done:
            lab_intra.setText(
                f"✅ Intranet terminé.\n"
                f"• Lots imposés : {imposes}\n"
                f"• Lots avec impayés : {impayes}\n"
                + (f"⚠️ Erreurs réseau : {errors}" if errors else "")
            )
            btn_calc.setEnabled(True)
        else:
            lab_intra.setText(
                f"⏳ Intranet… {progress}%\n"
                f"• Imposés : {imposes}   • Impayés : {impayes}"
                + (f"   • Erreurs : {errors}" if errors else "")
            )

    def start_intranet():
        if not token_ok():
            return
        btn_calc.setEnabled(False)
        lab_intra.setText("⏳ Démarrage intranet…")
        prog.setVisible(True)
        prog.setValue(0)

        runner = _Runner(ctrl, idparcs, ui_setter, token_ok)
        dialog._isc_stats_runner = runner
        runner.start()

    try:
        btn_calc.clicked.disconnect()
    except Exception:
        pass
    btn_calc.clicked.connect(start_intranet)

register_hook("stats_section", hook_stats)
iface.messageBar().pushSuccess("IS-CADASTRE", "gis_statistiques_section_connector chargé ✅")