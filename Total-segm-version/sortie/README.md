# Projet_Rob-Vet

Ce projet vise à convertir des volumes DICOM en STL osseux via les masques anatomiques TotalSegmentator. Le GUI combine uniquement les labels d’os et s’arrête si la segmentation osseuse IA n’est pas disponible ou exploitable.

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
3. Segmentation IA via TotalSegmentator en résolution normale, limitée aux classes osseuses nécessaires, avec rééchantillonnage de sortie haute qualité.
4. Fusion de tous les masques NIfTI dont le label désigne un os.
5. Conversion des masques osseux en STL avec l’espacement et l’orientation du scanner.
6. Ouverture du résultat.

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

- TotalSegmentator doit être installé pour générer le STL osseux. En cas d’absence ou d’échec, le GUI s’arrête au lieu d’exporter un masque HU qui pourrait inclure des tissus non osseux.
- Le GUI privilégie la qualité à la vitesse; sans GPU, la segmentation en résolution normale peut être longue.
- Référence TotalSegmentator : Wasserthal et al., *Radiology: Artificial Intelligence* (2023), https://doi.org/10.1148/ryai.230024.
- Le fichier STL est exporté dans le dossier `sortie/` par défaut.
