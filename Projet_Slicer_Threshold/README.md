# Projet Rob-Vet Threshold avec 3D Slicer

Cette application reprend le flux du GUI Rob-Vet d'origine, dans un projet séparé, et remplace TotalSegmentator par un seuillage HU piloté par les API de 3D Slicer. Le panneau Rob-Vet s'ouvre dans Slicer à côté des vues CT et 3D.

## Fonctions

- Import d'un dossier DICOM et sélection automatique du plus grand volume chargé.
- Réglage interactif des seuils HU minimum et maximum.
- Mise à jour du masque et de l'aperçu de surface 3D après chaque changement de seuil.
- Réglage du facteur de lissage de surface Slicer.
- Suivi par étapes, progression et journal de traitement.
- Enregistrement du masque éditable en `.seg.nrrd`.
- Export STL, puis chargement du STL dans la vue 3D de Slicer.

Le seuil d'intensité n'identifie pas à lui seul une structure anatomique. Il peut inclure du métal, du contraste ou d'autres objets denses. Il faut contrôler le masque et l'aperçu avant de créer le STL.

## Prérequis

- 3D Slicer installé sous Windows (version 5.6 ou plus récente recommandée).
- Aucune installation `pip` n'est requise; toutes les opérations médicales et géométriques passent par les API de Slicer.

## Lancement

Double-clique sur `Lancer_Projet_Slicer.bat`. Le script cherche Slicer dans les emplacements Windows habituels et ouvre directement le panneau Rob-Vet.

Si Slicer est installé ailleurs, définis la variable d'environnement `SLICER_EXE` avec le chemin complet vers `Slicer.exe`, puis relance le `.bat`.

## Utilisation

1. Dans le panneau **Rob-Vet | DICOM vers STL**, choisis le dossier DICOM, puis clique **Charger la série CT**.
2. Ajuste **Minimum (HU)** et **Maximum (HU)**. Le masque et la surface 3D se recalculent automatiquement; le bouton d'application force aussi une mise à jour immédiate.
3. Règle **Lissage de surface** et contrôle les vues 2D et 3D.
4. Choisis le chemin STL, puis clique **Créer le STL et l'ouvrir**. Le fichier est écrit sur disque et chargé dans la vue 3D.
5. Le bouton **Enregistrer le masque** conserve aussi une segmentation rééditable `.seg.nrrd`.

## Fichiers

- `ThresholdSTL.py` : interface Rob-Vet et pipeline DICOM, seuillage, aperçu, export STL via l'environnement Python de Slicer.
- `Lancer_Projet_Slicer.bat` : démarre Slicer avec cette application.
- `README.md` : prérequis et mode d'emploi.

Documentation API :

- [Slicer Script Repository: Segmentations](https://slicer.readthedocs.io/en/latest/developer_guide/script_repository.html#segmentations)
- [Slicer Segment Editor effect parameters](https://slicer.readthedocs.io/en/latest/developer_guide/modules/segmenteditor.html#effect-parameters)
- [vtkSlicerSegmentationsModuleLogic API](https://apidocs.slicer.org/main/classvtkSlicerSegmentationsModuleLogic.html)