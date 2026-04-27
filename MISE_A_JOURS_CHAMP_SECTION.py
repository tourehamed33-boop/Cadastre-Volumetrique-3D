from qgis.core import *
from qgis.PyQt.QtCore import QVariant

# -----------------------------
# Couches
# -----------------------------
inf = QgsProject.instance().mapLayersByName("INF")[0]
sec_poly = QgsProject.instance().mapLayersByName("Limite_section")[0]   # polygones sections
sec_txt  = QgsProject.instance().mapLayersByName("NOM_SECT")[0]         # textes EK/EW/...

# -----------------------------
# Noms des champs
# -----------------------------
SEC_POLY_FIELD = "nom_sect"   # dans Limite_section
TXT_FIELD      = "Text"       # dans NOM_SECT
INF_FIELD      = "Section"    # dans INF

# -----------------------------
# Vérifs champs (crée si manque)
# -----------------------------
sec_poly.startEditing()
if sec_poly.fields().indexOf(SEC_POLY_FIELD) == -1:
    sec_poly.addAttribute(QgsField(SEC_POLY_FIELD, QVariant.String))
sec_poly.updateFields()
idx_sec_poly = sec_poly.fields().indexOf(SEC_POLY_FIELD)

inf.startEditing()
if inf.fields().indexOf(INF_FIELD) == -1:
    inf.addAttribute(QgsField(INF_FIELD, QVariant.String))
inf.updateFields()
idx_inf = inf.fields().indexOf(INF_FIELD)

# -----------------------------
# Index spatial des textes
# -----------------------------
txt_feats = list(sec_txt.getFeatures())
txt_index = QgsSpatialIndex()
txt_index.addFeatures(txt_feats)

txt_dict = {f.id(): f for f in txt_feats}

# -----------------------------
# 1) Remplir Limite_section.nom_sect depuis NOM_SECT.Text
#    Règle: on prend le texte le plus proche du point interne du polygone
# -----------------------------
filled_sections = 0

for p in sec_poly.getFeatures():
    g = p.geometry()
    if not g or g.isEmpty():
        continue

    # point garanti dans le polygone
    pin = g.pointOnSurface()

    # candidats proches
    cand_ids = txt_index.nearestNeighbor(pin.asPoint(), 10)  # cherche 10 textes proches
    best_val = None
    best_dist = None

    for cid in cand_ids:
        tf = txt_dict.get(cid)
        if tf is None:
            continue
        tg = tf.geometry()
        if not tg or tg.isEmpty():
            continue

        # si le texte est dans le polygone (ou touche), on priorise
        inside = g.contains(tg) or g.intersects(tg)

        d = pin.distance(tg)
        # On choisit le plus proche, en privilégiant ceux dans le polygone
        score = (0 if inside else 1, d)

        if best_dist is None or score < best_dist:
            best_dist = score
            best_val = tf[TXT_FIELD]

    if best_val is not None:
        sec_poly.changeAttributeValue(p.id(), idx_sec_poly, str(best_val))
        filled_sections += 1
    else:
        sec_poly.changeAttributeValue(p.id(), idx_sec_poly, NULL)

sec_poly.commitChanges()
print(f"✅ Limite_section.nom_sect rempli pour {filled_sections} polygones.")

# -----------------------------
# 2) Mettre à jour INF.Section depuis Limite_section.nom_sect
# -----------------------------
# Index spatial des polygones de section
sec_feats = list(sec_poly.getFeatures())
sec_index = QgsSpatialIndex()
sec_index.addFeatures(sec_feats)
sec_dict = {f.id(): f for f in sec_feats}

updated_lots = 0
null_lots = 0

for lot in inf.getFeatures():
    g = lot.geometry()
    if not g or g.isEmpty():
        continue

    p = g.pointOnSurface()
    candidates = sec_index.intersects(p.boundingBox())

    val = None
    for sid in candidates:
        sg = sec_dict[sid].geometry()
        if sg and (sg.contains(p) or sg.intersects(p)):
            val = sec_dict[sid][SEC_POLY_FIELD]
            break

    if val is None or val == NULL:
        inf.changeAttributeValue(lot.id(), idx_inf, NULL)
        null_lots += 1
    else:
        inf.changeAttributeValue(lot.id(), idx_inf, str(val))
        updated_lots += 1

inf.commitChanges()
print("✅ INF.Section mis à jour.")
print(f"   Lots mis à jour : {updated_lots}")
print(f"   Lots NULL       : {null_lots}")