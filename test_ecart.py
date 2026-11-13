import numpy as np
import pyvista as pv
import SimpleITK as sitk

from app.modules.pipeline import serie_principale, lire_plage
from app.modules.segmentation import seuiller
from app.modules.maillage import masque_vers_maillage, volume_vers_maillage

DOSSIER = r"data/dicom"   # à adapter
SEUIL = 250
Z_DEBUT, Z_FIN = 0, 200                   # plage de coupes (comme dans l'interface)

serie_id, nb = serie_principale(DOSSIER)
image = lire_plage(DOSSIER, serie_id, Z_DEBUT, Z_FIN)


def surface_de_reference(image, seuil):
    """Surface déduite directement des HU, sans filtre ni lissage."""
    grille = pv.ImageData(dimensions=image.GetSize(),
                          spacing=image.GetSpacing(),
                          origin=image.GetOrigin())
    grille.point_data["hu"] = sitk.GetArrayFromImage(image).ravel()
    return grille.contour([seuil], scalars="hu", method="flying_edges")


def distances(modele, reference):
    """Distance de chaque sommet du modèle à la surface de référence (en mm)."""
    pts = np.asarray(modele.points)
    _, proches = reference.find_closest_cell(pts, return_closest_point=True)
    return np.linalg.norm(pts - proches, axis=1)


ref = surface_de_reference(image, SEUIL)

candidats = {
    "masque (ancienne méthode)": masque_vers_maillage(seuiller(image, SEUIL, 3000), lissage=False),
    "HU direct, sans lissage": volume_vers_maillage(image, SEUIL, lissage=False),
    "HU direct, avec lissage (modèle final)": volume_vers_maillage(image, SEUIL),
}

for nom, maillage in candidats.items():
    d = distances(maillage, ref)
    print(f"{nom:42s} moyenne {d.mean():.3f}  95 % {np.percentile(d, 95):.3f}  max {d.max():.3f} mm")