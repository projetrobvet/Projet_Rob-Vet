import open3d as o3d
import numpy as np

chemin_brut = r"C:\Users\denis\Documents\colmap\projet_reconstruction\dense\0\fused.ply"
chemin_propre = r"C:\Users\denis\Documents\colmap\projet_reconstruction\dense\0\cropped_1.ply"

print("Chargement du scan")
pcd = o3d.io.read_point_cloud(chemin_brut)

# Calcul de la taille de la scène pour adapter la sensibilité
taille_scene = np.max(pcd.get_max_bound() - pcd.get_min_bound())

print("Suppression de la table (RANSAC)")
plane_model, inliers = pcd.segment_plane(distance_threshold=taille_scene * 0.01, ransac_n=3, num_iterations=1000)
pcd_sans_table = pcd.select_by_index(inliers, invert=True)

print("Isolation de la vertèbre (DBSCAN)")
labels = np.array(pcd_sans_table.cluster_dbscan(eps=taille_scene * 0.02, min_points=50, print_progress=False))
labels_valides = labels[labels >= 0]

if len(labels_valides) == 0:
    print("Erreur : Aucun objet trouvé")
else:
    # On cherche le plus gros paquet de points
    valeurs, comptes = np.unique(labels_valides, return_counts=True)
    id_plus_gros_groupe = valeurs[np.argmax(comptes)]
    
    idx_vertebre = np.where(labels == id_plus_gros_groupe)[0]
    vertebre = pcd_sans_table.select_by_index(idx_vertebre)
    
    print("Nettoyage final")
    vertebre, _ = vertebre.remove_statistical_outlier(nb_neighbors=10, std_ratio=4.0)
    
    print(" Sauvegarde automatique du fichier 'cropped_1.ply'")
    o3d.io.write_point_cloud(chemin_propre, vertebre)
    
    print("Affichage de la vertèbre nettoyée")
    o3d.visualization.draw_geometries([vertebre])