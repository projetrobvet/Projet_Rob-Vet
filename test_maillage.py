import sys

from app.modules.dicom_loader import charger_serie
from app.modules.segmentation import seuiller
from app.modules.maillage import recadrer, masque_vers_maillage
from app.modules.maillage import sauvegarder_maillage, charger_maillage

dossier = sys.argv[1] if len(sys.argv) > 1 else r"data\dicom"

image = charger_serie(dossier)
masque = seuiller(image, 250, 3000)

# Zone à mailler : à ajuster pour viser la colonne
zone = recadrer(masque, debut=(0, 0, 500), taille=(512, 512, 200))

maillage = masque_vers_maillage(zone)
print("Points    :", maillage.n_points)
print("Triangles :", maillage.n_cells)
print("Limites mm:", maillage.bounds)

sauvegarder_maillage(maillage, r"data\sorties\modele.vtp")
relu = charger_maillage(r"data\sorties\modele.vtp")
print("Relu :", relu.n_points, "points,", relu.n_cells, "triangles")
print("Limites identiques :", relu.bounds == maillage.bounds)

maillage.plot(color="ivory")