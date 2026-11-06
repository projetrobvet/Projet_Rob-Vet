"""Segmentation par seuillage HU : étape 2 de la génération du modèle 3D.

Comme dicom_loader, ce module n'importe ni PySide6 ni pyvista.
"""
import SimpleITK as sitk


def seuiller(image, seuil_bas=250, seuil_haut=3000):
    """Renvoie un masque binaire (uint8, 1 = os, 0 = fond).

    Les voxels dont la valeur HU est entre seuil_bas et seuil_haut
    (bornes incluses) passent à 1. Le masque garde l'espacement,
    l'origine et l'orientation de l'image d'origine.
    """
    if seuil_bas >= seuil_haut:
        raise ValueError("Le seuil bas doit être inférieur au seuil haut")
    return sitk.BinaryThreshold(
        image,
        lowerThreshold=seuil_bas,
        upperThreshold=seuil_haut,
        insideValue=1,
        outsideValue=0,
    )


def garder_plus_grande_composante(masque):
    """Ne garde que le plus gros bloc connecté du masque.

    Supprime les petits îlots (bruit, table, objets isolés).
    Attention : sur un volume très grand, cette opération est lourde
    en mémoire. Recadrez d'abord sur la zone utile si besoin.
    """
    composantes = sitk.ConnectedComponent(masque)
    triees = sitk.RelabelComponent(composantes, sortByObjectSize=True)
    return sitk.BinaryThreshold(triees, 1, 1, 1, 0)


def statistiques(masque):
    """Renvoie le nombre de voxels à 1 et leur volume en mm3."""
    filtre = sitk.StatisticsImageFilter()
    filtre.Execute(masque)
    nb_voxels = int(filtre.GetSum())
    sx, sy, sz = masque.GetSpacing()
    return {"voxels": nb_voxels, "volume_mm3": nb_voxels * sx * sy * sz}