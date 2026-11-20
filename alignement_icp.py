import copy
import sys

import numpy as np
import open3d as o3d

reg = o3d.pipelines.registration
o3d.utility.random.seed(0)  # résultats reproductibles


# Paramètres
CHEMIN_SCAN = r"C:\Users\denis\Documents\colmap\projet_reconstruction\dense\0\cropped_1.ply"
CHEMIN_STL = r"C:\Users\denis\Documents\colmap\vertebres.stl"

if len(sys.argv) >= 3:
    CHEMIN_SCAN, CHEMIN_STL = sys.argv[1], sys.argv[2]

N_POINTS_STL = 100_000
DIVISION_VOXEL = 50          # voxel = diagonale du STL / 50 (~2 %)
PLAGE_ECHELLE = (0.3, 1.5)   # facteurs testés autour de l'estimation de départ
N_ECHELLES_GROSSIER = 15
N_ECHELLES_FIN = 11
LARGEUR_FINE = 0.2           # +/- 20 % autour du meilleur candidat
RANSAC_ITER = 100_000



# Chargement, nettoyage, centrage
print("Chargement...")
scan = o3d.io.read_point_cloud(CHEMIN_SCAN)
scan, _ = scan.remove_statistical_outlier(nb_neighbors=20, std_ratio=2.0)
mesh = o3d.io.read_triangle_mesh(CHEMIN_STL)
ref = mesh.sample_points_uniformly(number_of_points=N_POINTS_STL)

scan.translate(-scan.get_center())
ref.translate(-ref.get_center())

ext_scan = scan.get_axis_aligned_bounding_box().get_extent()
ext_ref = ref.get_axis_aligned_bounding_box().get_extent()
print("Extent scan :", ext_scan)
print("Extent STL  :", ext_ref)

diag_scan = np.linalg.norm(ext_scan)
diag_ref = np.linalg.norm(ext_ref)
echelle_base = diag_ref / diag_scan   # estimation de départ uniquement
voxel = diag_ref / DIVISION_VOXEL


# Fonctions
def preparer(pcd):
    """Sous-échantillonne, estime les normales et calcule les descripteurs FPFH."""
    d = pcd.voxel_down_sample(voxel)
    d.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2, max_nn=30))
    f = reg.compute_fpfh_feature(
        d, o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 5, max_nn=100))
    return d, f


ref_d, ref_f = preparer(ref)


def evaluer_echelle(s):
    """Pour une échelle s : alignement global + ICP rapide.
    Retourne (couverture du STL, transformation)."""
    scan_s = copy.deepcopy(scan).scale(s, center=(0, 0, 0))
    scan_d, scan_f = preparer(scan_s)

    ransac = reg.registration_ransac_based_on_feature_matching(
        scan_d, ref_d, scan_f, ref_f, True, voxel * 1.5,
        reg.TransformationEstimationPointToPoint(False), 3,
        [reg.CorrespondenceCheckerBasedOnEdgeLength(0.9),
         reg.CorrespondenceCheckerBasedOnDistance(voxel * 1.5)],
        reg.RANSACConvergenceCriteria(RANSAC_ITER, 0.999))

    icp = reg.registration_icp(
        scan_d, ref_d, voxel, ransac.transformation,
        reg.TransformationEstimationPointToPlane(),
        reg.ICPConvergenceCriteria(max_iteration=50))

    corr = np.asarray(icp.correspondence_set)
    couverture = len(np.unique(corr[:, 1])) if len(corr) else 0
    return couverture, icp.transformation


def chercher_echelle():
    """Recherche en deux passes : grossière (log) puis fine autour du meilleur."""
    resultats = []
    ks = np.logspace(np.log10(PLAGE_ECHELLE[0]), np.log10(PLAGE_ECHELLE[1]),
                     N_ECHELLES_GROSSIER)
    for k in ks:
        s = echelle_base * k
        cov, T = evaluer_echelle(s)
        resultats.append((cov, s, T, k))
        print(f"[grossier] x{s:.6f}  couverture={cov}")
    cov0, s0, T0, k0 = max(resultats, key=lambda r: r[0])

    meilleur = (cov0, s0, T0)
    for s in np.linspace(s0 * (1 - LARGEUR_FINE), s0 * (1 + LARGEUR_FINE), N_ECHELLES_FIN):
        cov, T = evaluer_echelle(s)
        print(f"[fin]      x{s:.6f}  couverture={cov}")
        if cov > meilleur[0]:
            meilleur = (cov, s, T)

    # Indicateurs de confiance
    covs = sorted([r[0] for r in resultats], reverse=True)
    if len(covs) > 1 and covs[0] < 1.3 * covs[1]:
        print("ATTENTION : pic de couverture peu net, l'échelle est peut-être fausse.")
    if k0 <= PLAGE_ECHELLE[0] * 1.05 or k0 >= PLAGE_ECHELLE[1] * 0.95:
        print("ATTENTION : meilleure échelle au bord de la plage testée, élargis PLAGE_ECHELLE.")

    return dict(s=meilleur[1], T=meilleur[2], cov=meilleur[0])



# Recherche de l'échelle
print("\nRecherche de l'échelle...")
meilleur = chercher_echelle()
print(f"\n>>> Échelle retenue : x{meilleur['s']:.6f}  (couverture {meilleur['cov']})")

# Application de l'échelle + ICP 
scan.scale(meilleur["s"], center=(0, 0, 0))
scan.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2, max_nn=30))
ref.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 2, max_nn=30))

T = meilleur["T"]
# On utilise PointToPoint avec with_scaling=True sur les passes larges pour affiner la taille
for r, scaling in [(2.0, True), (1.0, True), (0.5, False)]:
    estimation = (reg.TransformationEstimationPointToPoint(with_scaling=True) 
                  if scaling else reg.TransformationEstimationPointToPlane())
    res = reg.registration_icp(
        scan, ref, voxel * r, T,
        estimation,
        reg.ICPConvergenceCriteria(relative_fitness=1e-7,
                                   relative_rmse=1e-7,
                                   max_iteration=200))
    T = res.transformation
    print(f"ICP seuil={voxel * r:.4f} (scale={scaling})  fitness={res.fitness:.3f}  rmse={res.inlier_rmse:.5f}")

scan.transform(T)

distances = np.asarray(scan.compute_point_cloud_distance(ref))
masque_valide = np.where(distances <= 1.2)[0]  # Garde uniquement les points à moins de 1.2 mm
scan = scan.select_by_index(masque_valide)
distances = distances[masque_valide]


# Sauvegarde
np.save("transformation_icp.npy", T)
np.savetxt("echelle_scan.txt", [meilleur["s"]])
o3d.io.write_point_cloud("scan_aligne.ply", scan)

# Bilan métrique (en mm)
distances = np.asarray(scan.compute_point_cloud_distance(ref))
rmse_final = np.sqrt(np.mean(distances**2))
mediane = np.median(distances)

print("BILAN DE PRÉCISION (en unités du STL / mm)")
print(f"Taux de chevauchement : {res.fitness * 100:.1f} %")
print(f"Erreur moyenne (RMSE)           : {rmse_final:.3f} mm")
print(f"Erreur médiane : {mediane:.3f} mm")
print(f"90% des points sont à moins de  : {np.percentile(distances, 90):.3f} mm")

if res.fitness < 0.70 or mediane > 2.0:
    print("\n Alignement faux")
else:
    print("\nAlignement reussi ")

# Coloration Heatmap (Vert = 0 mm d'écart, Rouge = >= 2 mm d'écart)
seuil_rouge = 2.0  # Fixé à 2 mm pour avoir une échelle de lecture constante
ratios = np.clip(distances / seuil_rouge, 0, 1)
couleurs = np.zeros((len(distances), 3))
couleurs[:, 0] = ratios        # Rouge
couleurs[:, 1] = 1.0 - ratios  # Vert
scan.colors = o3d.utility.Vector3dVector(couleurs)

ref.paint_uniform_color([0.75, 0.75, 0.75]) # STL en gris neutre
o3d.visualization.draw_geometries([scan, ref], window_name="Précision : Vert < 0.5mm | Rouge > 2mm")

"""
# affichage final
np.save("transformation_icp.npy", T)
np.savetxt("echelle_scan.txt", [meilleur["s"]])
o3d.io.write_point_cloud("scan_aligne.ply", scan)
print("Sauvegardé : transformation_icp.npy, echelle_scan.txt, scan_aligne.ply")

scan.paint_uniform_color([0, 0.651, 0.929])  # bleu = scan
ref.paint_uniform_color([1, 0.706, 0])       # jaune = STL
o3d.visualization.draw_geometries([scan, ref], window_name="Résultat final")
"""