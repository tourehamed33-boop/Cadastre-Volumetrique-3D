from qgis.core import *
from qgis.PyQt.QtCore import QMetaType

# ==========================================================
# PARAMÈTRES (à ajuster si besoin)
# ==========================================================
LOTS_LAYER_NAME = "INF"
BATS_LAYER_NAME = "hauteur_batiment"
ROADS_LAYER_NAME = None   # ex: "ROUTES" ou "Route"  (mets None si tu n'as pas)

MIN_BAT_AREA = 9.0        # m² : ignore déchets
MIN_INTER_AREA = 1.0      # m² : intersection minimale pour compter
MIN_LOT_RATIO = 0.30      # 30% : si moins que ça dans un lot → Non_cadastré (cas route/gap)
ROAD_REJECT_RATIO = 0.70  # 70% sur route → on ignore le bâtiment (terrain nu possible)
TOL_BUFFER = 0.20         # m : tolérance lots (corrige petites imprécisions)

# ==========================================================
# CHARGER COUCHES
# ==========================================================
proj = QgsProject.instance()
layer_lots = proj.mapLayersByName(LOTS_LAYER_NAME)[0]
layer_bat  = proj.mapLayersByName(BATS_LAYER_NAME)[0]
layer_roads = proj.mapLayersByName(ROADS_LAYER_NAME)[0] if ROADS_LAYER_NAME else None

# ==========================================================
# AJOUT CHAMPS BÂTIMENTS
# ==========================================================
layer_bat.startEditing()
need_bat_fields = [
    QgsField("statut_bat", QMetaType.Type.QString),  # Cadastré / Non_cadastré
    QgsField("lot_id", QMetaType.Type.Int),          # fid lot attribué
    QgsField("lot_ratio", QMetaType.Type.Double),    # % dans le lot retenu
    QgsField("road_ratio", QMetaType.Type.Double),   # % sur route
]
existing = [f.name() for f in layer_bat.fields()]
for f in need_bat_fields:
    if f.name() not in existing:
        layer_bat.addAttribute(f)
layer_bat.updateFields()

idx_b_statut = layer_bat.fields().indexOf("statut_bat")
idx_b_lotid  = layer_bat.fields().indexOf("lot_id")
idx_b_lratio = layer_bat.fields().indexOf("lot_ratio")
idx_b_rratio = layer_bat.fields().indexOf("road_ratio")

# ==========================================================
# AJOUT CHAMPS LOTS (résumé)
# ==========================================================
layer_lots.startEditing()
need_lot_fields = [
    QgsField("nb_bat", QMetaType.Type.Int),
    QgsField("sup_bat_tot", QMetaType.Type.Double),
    QgsField("resume_bati", QMetaType.Type.QString),  # ex: "2 Maison_basse + 1 R+2"
]
existing_l = [f.name() for f in layer_lots.fields()]
for f in need_lot_fields:
    if f.name() not in existing_l:
        layer_lots.addAttribute(f)
layer_lots.updateFields()

idx_l_nb   = layer_lots.fields().indexOf("nb_bat")
idx_l_sup  = layer_lots.fields().indexOf("sup_bat_tot")
idx_l_res  = layer_lots.fields().indexOf("resume_bati")

# ==========================================================
# INDEX SPATIAL LOTS + ROUTES
# ==========================================================
lots = list(layer_lots.getFeatures())
lots_dict = {f.id(): f for f in lots}
idx_lots = QgsSpatialIndex()
idx_lots.addFeatures(lots)

idx_roads = None
roads_feats = None
if layer_roads:
    roads_feats = list(layer_roads.getFeatures())
    idx_roads = QgsSpatialIndex()
    idx_roads.addFeatures(roads_feats)

# ==========================================================
# ATTRIBUTION ROBUSTE : MAX INTERSECTION
# ==========================================================
lot_to_bats = {fid: [] for fid in lots_dict.keys()}

for bat in layer_bat.getFeatures():
    g = bat.geometry()
    if not g or g.isEmpty():
        continue

    area_b = g.area()
    if area_b <= 0 or area_b < MIN_BAT_AREA:
        layer_bat.changeAttributeValue(bat.id(), idx_b_statut, "Non_cadastré")
        layer_bat.changeAttributeValue(bat.id(), idx_b_lotid, NULL)
        layer_bat.changeAttributeValue(bat.id(), idx_b_lratio, NULL)
        layer_bat.changeAttributeValue(bat.id(), idx_b_rratio, NULL)
        continue

    # --------- ratio route (si couche route dispo)
    road_ratio = 0.0
    if idx_roads:
        cand_r = idx_roads.intersects(g.boundingBox())
        a_road = 0.0
        for rid in cand_r:
            rg = roads_feats[rid].geometry() if rid < len(roads_feats) else None
            if not rg:
                continue
            inter = g.intersection(rg)
            if inter and not inter.isEmpty():
                a_road += inter.area()
        road_ratio = a_road / area_b if area_b > 0 else 0.0

    # si >70% sur route => on ignore ce bâtiment
    if road_ratio >= ROAD_REJECT_RATIO:
        layer_bat.changeAttributeValue(bat.id(), idx_b_statut, "Non_cadastré")
        layer_bat.changeAttributeValue(bat.id(), idx_b_lotid, NULL)
        layer_bat.changeAttributeValue(bat.id(), idx_b_lratio, 0.0)
        layer_bat.changeAttributeValue(bat.id(), idx_b_rratio, round(road_ratio * 100, 2))
        continue

    # --------- candidats lots
    cand = idx_lots.intersects(g.boundingBox())
    best_lot = None
    best_area = 0.0

    for lf in cand:
        lot_geom = lots_dict[lf].geometry()
        if not lot_geom or lot_geom.isEmpty():
            continue

        # tolérance
        lot_tol = lot_geom.buffer(TOL_BUFFER, 1)
        inter = g.intersection(lot_tol)

        if inter and not inter.isEmpty():
            a = inter.area()
            if a > best_area:
                best_area = a
                best_lot = lf

    lot_ratio = best_area / area_b if area_b > 0 else 0.0

    # si moins de 30% dans un lot => bâtiment ignoré (cas route/gap)
    if (best_lot is None) or (best_area < MIN_INTER_AREA) or (lot_ratio < MIN_LOT_RATIO):
        layer_bat.changeAttributeValue(bat.id(), idx_b_statut, "Non_cadastré")
        layer_bat.changeAttributeValue(bat.id(), idx_b_lotid, NULL)
        layer_bat.changeAttributeValue(bat.id(), idx_b_lratio, round(lot_ratio * 100, 2))
        layer_bat.changeAttributeValue(bat.id(), idx_b_rratio, round(road_ratio * 100, 2))
        continue

    # OK cadastré
    layer_bat.changeAttributeValue(bat.id(), idx_b_statut, "Cadastré")
    layer_bat.changeAttributeValue(bat.id(), idx_b_lotid, int(best_lot))
    layer_bat.changeAttributeValue(bat.id(), idx_b_lratio, round(lot_ratio * 100, 2))
    layer_bat.changeAttributeValue(bat.id(), idx_b_rratio, round(road_ratio * 100, 2))

    lot_to_bats[best_lot].append(bat)

layer_bat.commitChanges()

# ==========================================================
# MISE À JOUR LOTS : NB + SOMME SUP + RÉSUMÉ MIXTE
# ==========================================================
def _nice_label(classe):
    if classe is None:
        return "Non_classe"
    s = str(classe).strip()
    if s == "":
        return "Non_classe"
    return s

for lot_fid, bats in lot_to_bats.items():
    if not bats:
        layer_lots.changeAttributeValue(lot_fid, idx_l_nb, 0)
        layer_lots.changeAttributeValue(lot_fid, idx_l_sup, NULL)
        layer_lots.changeAttributeValue(lot_fid, idx_l_res, "Terrain_nu")
        continue

    # somme superficie
    sup_list = []
    for b in bats:
        v = b["superficie"]
        if v is not None:
            try:
                sup_list.append(float(v))
            except:
                pass
    sup_tot = sum(sup_list) if sup_list else None

    # comptage par classe_niveau (Maison_basse, R+1, R+2, etc.)
    counts = {}
    for b in bats:
        c = _nice_label(b["classe_niveau"])
        counts[c] = counts.get(c, 0) + 1

    # ordre : Maison_basse d'abord, puis R+ croissant, puis le reste
    def sort_key(k):
        if k == "Maison_basse":
            return (0, 0, k)
        if k.startswith("R+"):
            try:
                n = int(k.split("R+")[1])
                return (1, n, k)
            except:
                return (2, 999, k)
        return (2, 999, k)

    parts = [f"{counts[k]} {k}" for k in sorted(counts.keys(), key=sort_key)]
    resume = " + ".join(parts)

    layer_lots.changeAttributeValue(lot_fid, idx_l_nb, len(bats))
    layer_lots.changeAttributeValue(lot_fid, idx_l_sup, round(sup_tot, 2) if sup_tot is not None else NULL)
    layer_lots.changeAttributeValue(lot_fid, idx_l_res, resume)

layer_lots.commitChanges()

# ==========================================================
# RÉSUMÉ CONSOLE
# ==========================================================
total_b = layer_bat.featureCount()
non_cad = sum(1 for f in layer_bat.getFeatures() if f["statut_bat"] == "Non_cadastré")
cad = total_b - non_cad
print("✅ Terminé (MAX INTERSECTION + ROUTE).")
print(f"   Bâtiments total        : {total_b}")
print(f"   Bâtiments Cadastré     : {cad}")
print(f"   Bâtiments Non_cadastré : {non_cad}")
print("   Règle route : si >=70% sur route => ignoré")
print("   Règle lot   : si <30% dans un lot => ignoré")