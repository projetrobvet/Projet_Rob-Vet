# Projet_Rob-Vet

Ce projet vise à convertir des volumes DICOM en STL osseux, avec une voie d’exécution automatique via TotalSegmentator et une voie de secours basée sur un seuil HU.

## Structure du projet

- `dicom_tools.py` : validation, inspection et chargement des séries DICOM.
- `ai_tools.py` : détection et exécution de TotalSegmentator, ainsi que validation des masques NIfTI.
- `stl_tools.py` : conversion du masque vers STL, ouverture dans un visualiseur et seuil HU.
- `diagnostic_visual.py` : génération des vues DICOM, masque annoté et aperçu STL.
- `gui_app.py` : interface utilisateur principale et point d’entrée.
- `diagnostic_pipeline.py` : script de diagnostic pour isoler les problèmes de segmentation.

## Fonctionnement du pipeline

1. Vérification du dossier DICOM et sélection de la série CT la plus pertinente.
2. Chargement du volume 3D avec SimpleITK.
3. Tentative de segmentation IA via TotalSegmentator.
4. Validation du masque NIfTI généré.
5. Si l’IA ne donne rien de valide, fallback sur un masque HU spécifique aux os.
6. Conversion du masque en STL et ouverture du résultat.

Après chaque conversion, trois vues de contrôle sont enregistrées dans
`sortie/diagnostic_visual/` : le volume DICOM en vues orthogonales, une coupe
avec le masque et les informations géométriques, puis un aperçu du STL.

## Contrôle de debug

Les fonctions de debug sont explicites et affichent :
- nombre de fichiers DICOM détectés,
- série CT sélectionnée,
- shape et spacing du volume,
- nombre de voxels non nuls dans les masques générés,
- présence ou absence de sortie IA valide.

Cette logique aide à déterminer si le blocage vient de la source DICOM, de la segmentation IA ou de la conversion STL.

## Vérification IA avec des fichiers .dcm

Le pipeline accepte désormais :
- un dossier contenant des fichiers `.dcm`,
- un fichier `.dcm` unique.

La logique de validation identifie automatiquement la série CT la plus complète et l’envoie ensuite à TotalSegmentator.

## Lancement du GUI

Depuis le dossier du projet :

```bash
python gui_app.py
```

## Dépendances

```bash
pip install -r requirements.txt
```

## Remarques

- TotalSegmentator peut ne pas être présent localement ; dans ce cas, le GUI bascule automatiquement sur la segmentation HU.
- Le fichier STL est exporté dans le dossier `sortie/` par défaut.
