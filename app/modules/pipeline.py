"""Génération complète du modèle 3D : DICOM -> seuillage -> maillage -> fichier."""
import SimpleITK as sitk

from app.modules.dicom_loader import decrire_series
from app.modules.segmentation import seuiller
from app.modules.maillage import masque_vers_maillage, sauvegarder_maillage


def serie_principale(dossier):
    """Renvoie (serie_id, nb_coupes) de la série la plus fournie."""
    series = decrire_series(dossier)
    if not series:
        raise ValueError("Aucune série DICOM trouvée dans ce dossier")
    return max(series, key=lambda s: s[1])


def lire_plage(dossier, serie_id, z_debut, z_fin):
    """Lit uniquement les coupes z_debut à z_fin-1."""
    fichiers = sitk.ImageSeriesReader.GetGDCMSeriesFileNames(dossier, serie_id)
    if not 0 <= z_debut < z_fin <= len(fichiers):
        raise ValueError(
            f"Plage de coupes invalide : {z_debut} à {z_fin} "
            f"(la série en compte {len(fichiers)})"
        )
    lecteur = sitk.ImageSeriesReader()
    lecteur.SetFileNames(fichiers[z_debut:z_fin])
    return lecteur.Execute()


def generer_modele(dossier, chemin_sortie, seuil_bas=250, seuil_haut=3000,
                   z_debut=0, z_fin=None, progression=None):
    """DICOM -> seuillage HU -> maillage lissé -> fichier. Renvoie le chemin.

    progression est une fonction facultative appelée avec (pourcentage, message).
    """
    def etape(pct, message):
        if progression:
            progression(pct, message)

    etape(5, "Lecture du DICOM...")
    serie_id, nb = serie_principale(dossier)
    if z_fin is None:
        z_fin = nb
    image = lire_plage(dossier, serie_id, z_debut, z_fin)

    etape(40, "Seuillage HU...")
    masque = seuiller(image, seuil_bas, seuil_haut)

    etape(55, "Maillage et lissage...")
    maillage = masque_vers_maillage(masque)

    etape(90, "Sauvegarde...")
    sauvegarder_maillage(maillage, chemin_sortie)

    etape(100, "Terminé")
    return chemin_sortie