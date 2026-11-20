import subprocess
import open3d as o3d
import os
import shutil


chemin_colmap = r"C:\Users\denis\Downloads\colmap-x64-windows-cuda\COLMAP.bat"


dossier_images = "images_pour_colmap"
dossier_projet = "projet_reconstruction"
fichier_ply = r"projet_reconstruction\dense\0\fused.ply"

# Nettoyage automatique pour éviter que COLMAP bloque sur un ancien calcul
if os.path.exists(dossier_projet):
    shutil.rmtree(dossier_projet)
os.makedirs(dossier_projet)


commande = [
    chemin_colmap, "automatic_reconstructor",
    "--image_path", dossier_images,
    "--workspace_path", dossier_projet,
    "--data_type", "video",
    "--quality", "low" 
]

print("Lancement de COLMAP en arrière-plan ...")
subprocess.run(commande, check=True)

#  Visualisation, ouverture de la fenêtre 3D...")
nuage = o3d.io.read_point_cloud(fichier_ply)
o3d.visualization.draw_geometries([nuage])