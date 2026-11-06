"""Lecture DICOM : étape 1 de la génération du modèle 3D.
 
Ce module n'importe ni PySide6 ni pyvista : il peut être testé seul
et sera appelé plus tard par le contrôleur.
"""
import os
 
import SimpleITK as sitk
 
 
def lister_series(dossier):
    """Renvoie la liste des identifiants de séries DICOM d'un dossier.
 
    Renvoie une liste vide si le dossier ne contient aucun DICOM.
    Lève ValueError si le dossier n'existe pas.
    """
    if not os.path.isdir(dossier):
        raise ValueError(f"Dossier introuvable : {dossier}")
    ids = sitk.ImageSeriesReader.GetGDCMSeriesIDs(dossier)
    return list(ids) if ids else []
 
 
def decrire_series(dossier):
    """Renvoie une liste de tuples (serie_id, nombre_de_coupes).
 
    Pratique pour remplir la liste de l'ImportPanel.
    """
    resultat = []
    for serie_id in lister_series(dossier):
        fichiers = sitk.ImageSeriesReader.GetGDCMSeriesFileNames(dossier, serie_id)
        resultat.append((serie_id, len(fichiers)))
    return resultat
 
 
def charger_serie(dossier, serie_id=None):
    """Lit une série DICOM et renvoie un volume 3D (sitk.Image).
 
    Si serie_id est None, on prend la série qui contient le plus de coupes
    (les séries "localizer" n'en ont que 2 ou 3).
    Les valeurs des voxels sont déjà en unités Hounsfield.
    """
    series = decrire_series(dossier)
    if not series:
        raise ValueError("Aucune série DICOM trouvée dans ce dossier")
 
    if serie_id is None:
        serie_id = max(series, key=lambda s: s[1])[0]
    elif serie_id not in [s[0] for s in series]:
        raise ValueError(f"Série inconnue dans ce dossier : {serie_id}")
 
    # Les fichiers sont renvoyés triés par position dans l'espace
    fichiers = sitk.ImageSeriesReader.GetGDCMSeriesFileNames(dossier, serie_id)
    lecteur = sitk.ImageSeriesReader()
    lecteur.SetFileNames(fichiers)
    return lecteur.Execute()