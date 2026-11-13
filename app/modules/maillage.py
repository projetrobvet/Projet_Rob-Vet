"""Conversion d'un masque binaire en maillage 3D : étape 3.

Comme les autres modules, pas de PySide6 ici.
"""
import pyvista as pv
import SimpleITK as sitk
import os


def recadrer(image, debut, taille):
    """Découpe une zone du volume. debut et taille sont en voxels (x, y, z).

    L'origine est mise à jour : le maillage obtenu reste à la bonne
    position en mm.
    """
    return sitk.RegionOfInterest(image, size=list(taille), index=list(debut))


def masque_vers_maillage(masque, lissage=True, n_iter=20, pass_band=0.1,
                         plus_grande_composante=True):
    """Transforme un masque binaire (sitk.Image) en maillage PyVista.

    - Flying Edges extrait la surface à la valeur 0.5.
    - plus_grande_composante supprime les petits îlots de surface.
    - lissage applique un filtre de Taubin (lisse sans faire rétrécir l'os).
    Les coordonnées du maillage sont en mm, dans le repère du scanner.
    """
    tableau = sitk.GetArrayFromImage(masque)  # ordre (z, y, x)

    grille = pv.ImageData(
        dimensions=masque.GetSize(),
        spacing=masque.GetSpacing(),
        origin=masque.GetOrigin(),
    )
    # ravel() en ordre C : x varie le plus vite, comme l'attend VTK
    grille.point_data["masque"] = tableau.ravel()

    maillage = grille.contour([0.5], scalars="masque", method="flying_edges")
    if maillage.n_points == 0:
        raise ValueError("Le masque est vide : aucun maillage généré")

    if plus_grande_composante:
        maillage = maillage.extract_largest()
    if lissage:
        maillage = maillage.smooth_taubin(n_iter=n_iter, pass_band=pass_band)

    return maillage.clean().compute_normals()

def volume_vers_maillage(image, seuil=250, lissage=True, n_iter=20,
                         pass_band=0.1, plus_grande_composante=True):
    """Surface extraite directement sur le volume en HU (précision sous le voxel)."""
    grille = pv.ImageData(dimensions=image.GetSize(),
                          spacing=image.GetSpacing(),
                          origin=image.GetOrigin())
    grille.point_data["hu"] = sitk.GetArrayFromImage(image).ravel()
    maillage = grille.contour([seuil], scalars="hu", method="flying_edges")
    if maillage.n_points == 0:
        raise ValueError(f"Aucune surface au seuil de {seuil} HU : maillage vide")
    if plus_grande_composante:
        maillage = maillage.extract_largest()
    if lissage:
        maillage = maillage.smooth_taubin(n_iter=n_iter, pass_band=pass_band)
    return maillage.clean().compute_normals()


def sauvegarder_maillage(maillage, chemin):
    """Enregistre le maillage en .vtp (recommandé) ou .stl."""
    ext = os.path.splitext(chemin)[1].lower()
    if ext not in (".vtp", ".stl"):
        raise ValueError("Format non géré : utilisez .vtp ou .stl")
    dossier = os.path.dirname(chemin)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    maillage.save(chemin)
    return chemin


def charger_maillage(chemin):
    """Relit un maillage enregistré (.vtp ou .stl)."""
    if not os.path.isfile(chemin):
        raise ValueError(f"Fichier introuvable : {chemin}")
    return pv.read(chemin)