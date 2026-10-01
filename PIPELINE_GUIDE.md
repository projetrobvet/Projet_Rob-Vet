# Guide de compréhension du pipeline DICOM -> STL

Ce document a pour objectif d’expliquer précisément ce qui se passe à chaque étape du programme, quels sont les points critiques, et ce que le système est censé produire à chaque niveau.

Il est conçu pour aider à diagnostiquer les erreurs sans essayer de deviner la cause à l’aveugle.

---

## 1. Objectif du pipeline

Le programme vise à transformer une série de coupes DICOM d’un scanner CT en un fichier STL représentant la structure osseuse.

Le flux attendu est :

1. lire les fichiers DICOM
2. construire un volume 3D CT
3. segmenter les voxels osseux
4. nettoyer le masque
5. extraire une surface 3D
6. exporter un STL
7. ouvrir le fichier dans un visualiseur

Le GUI utilise les labels anatomiques osseux de TotalSegmentator et fusionne les masques osseux générés. Si l’IA échoue ou ne fournit aucun masque osseux exploitable, le traitement s’arrête sans produire de STL. Le seuil HU reste disponible comme utilitaire de diagnostic, mais ne garantit pas une segmentation composée uniquement d’os.

---

## 2. Architecture générale

Le projet est séparé en 3 grandes zones :

- `dicom_tools.py` : lecture des fichiers DICOM, validation, sélection de la série CT
- `ai_tools.py` : détection de TotalSegmentator, exécution, validation des masques NIfTI
- `stl_tools.py` : nettoyage du masque, sélection du bon composant, génération STL, ouverture visualiseur

Le GUI dans `gui_app.py` orchestre tout cela et affiche les étapes à l’utilisateur.

---

## 3. Étape 1 : validation DICOM

### Rôle
Cette étape confirme que le dossier fourni est bien exploitable.

### Ce que le code fait
- parcourt le dossier et trouve les fichiers `.dcm`
- accepte soit un dossier contenant des DICOM, soit un fichier `.dcm` unique
- sélectionne la série CT la plus grande
- vérifie que la Modalité est bien `CT`

### Points critiques
- si le dossier ne contient pas de `.dcm`, le pipeline échoue immédiatement
- si plusieurs séries sont présentes, le programme doit choisir la bonne
- si un dossier contient des fichiers de scanner, mais aussi des autres modélisations, il faut identifier la série CT principale

### Résultat attendu
Le programme doit trouver :
- un nombre de fichiers DICOM > 0
- au moins une série CT
- un volume 3D utilisable

### Exemple de problème
Si la série choisie est mauvaise, tout le pipeline est contaminé : segmentation, masque, STL, résultat final.

---

## 4. Étape 2 : chargement du volume CT

### Rôle
Construire un objet 3D à partir des coupes DICOM.

### Ce que le code fait
- lit la série DICOM choisie
- utilise `SimpleITK.ImageSeriesReader`
- reconstruit la scène volumique en 3D

### Points critiques
- si les fichiers DICOM sont incohérents, l’image 3D est invalide
- si les coupes ne sont pas correctement ordonnées, la structure est altérée
- si la série CT est mauvaise, le signe est souvent un résultat “carré” ou “tordu”

### Résultat attendu
Un volume 3D avec une forme cohérente, avec un espace voxel défini et des valeurs HU pouvant être interprétées.

### Exemple de problème
Une mauvaise série peut produire un volume qui ne correspond pas à un os anatomique.

---

## 5. Étape 3 : segmentation IA (TotalSegmentator)

### Rôle
Tenter de segmenter automatiquement les structures osseuses grâce à un modèle IA.

### Ce que le code fait
- détecte si TotalSegmentator est installé localement
- exécute TotalSegmentator en résolution normale (sans `--fast`), avec une liste explicite de labels osseux via `--roi_subset`
- active le rééchantillonnage de sortie haute qualité pour limiter l’aspect voxelisé
- n’enregistre que les masques des régions osseuses demandées
- fusionne uniquement les masques osseux non vides

### Points critiques
- seuls les fichiers dont le label correspond à une structure osseuse sont combinés
- tous les masques osseux non vides sont fusionnés, au lieu de retenir le premier fichier trouvé
- les masques d’organes non osseux ne sont ni enregistrés ni relus par le GUI
- en l’absence de GPU, la résolution normale privilégie la fidélité au détriment de la vitesse
- une sortie absente ou invalide arrête le pipeline sans fallback HU

### Résultat attendu
Un masque NIfTI contenant la structure osseuse ou au moins une portion anatomique exploitable.

### Exemple de problème
Un masque IA vide ou trop large peut produire un STL en bloc, même si le scanner est correct.

---

## 6. Seuil HU historique (non utilisé par le GUI)

### Rôle
La fonction de seuil HU est conservée pour les essais et diagnostics, mais le GUI ne l’utilise plus pour exporter le STL final. Un seuil d’intensité peut aussi retenir du métal, du contraste ou d’autres voxels denses et ne permet donc pas de garantir un résultat osseux.

### Ce que le code fait
- prend le volume CT brut
- garde les voxels dont la valeur HU est dans une plage définie
- par défaut : environ 200 à 3000 HU pour un os potentiel
- applique ensuite un nettoyage morphologique

### Points critiques
- si le seuil est trop large, on garde trop de voxels
- si le seuil est trop petit, on perd l’os
- le seuil HU seul ne suffit pas ; il faut ensuite isoler le bon composant

### Résultat attendu
Un masque 3D binaire de voxels denses candidats, à vérifier visuellement; cette méthode ne certifie pas qu’ils sont tous osseux.

### Exemple de problème
Le seuil trop large donne un objet volumineux et cubique, typique du mauvais rendu visible dans les captures.

---

## 7. Étape 5 : sélection du bon composant anatomique

### Rôle
Cette étape est probablement la plus critique du pipeline.

### Problème réel
Le masque peut contenir plusieurs composants connexes :
- os principal
- petits artefacts
- zones en dehors de l’os
- morceaux de tissus/structures adjacentes

Si on exporte tout, le STL est mauvais.

### Ce que le code essaye de faire
- labelise tous les composants connectés
- élimine les petites structures
- conserve tous les composants au-dessus du seuil de taille
- supprime les petites îles susceptibles d’être des artefacts

### Pourquoi c’est critique
C’est le point où un mauvais choix transforme un bon scan en mauvais STL.

### Résultat attendu
Un masque binaire réunissant les os sélectionnés, y compris lorsqu’ils sont séparés dans le volume.

### Exemple de problème
Si le code garde un composant parasite large mais hors cible, le STL ressemble à un objet en barre, en bloc ou en “cube allongé”.

---

## 8. Étape 6 : nettoyage morphologique du masque

### Rôle
Nettoyer les formes pour enlever le bruit, les trous et les artefacts.

### Techniques utilisées
- `binary_fill_holes`
- `binary_closing`
- `binary_opening`
- filtrage gaussien
- sélection du composant principal final

### Pourquoi c’est nécessaire
Sans cela, la surface générée à partir du masque est trop “escalier” et trop massive.

### Résultat attendu
Une surface plus continue, plus lisse, moins cubique, plus proche d’une vraie structure anatomique.

### Exemple de problème
Le rendu “voxelisé” est la signature d’un masque brut non nettoyé.

---

## 9. Étape 7 : conversion du masque vers surface 3D

### Rôle
Fabriquer un maillage triangulé à partir du masque.

### Technique utilisée
Le code utilise `marching_cubes` depuis `skimage.measure`.

### Ce que cela fait
Il lit un masque volumique 3D et construit une surface triangulée représentant la limite de l’objet.

### Points critiques
- le masque doit être propre
- le masque doit être bien choisi
- le masque ne doit pas être trop large
- le masque ne doit pas contenir des restes parasites

### Résultat attendu
Un maillage avec une surface cohérente, qui ne ressemble pas à un bloc rectangulaire.

### Exemple de problème
Si la surface a un aspect “marches”, “cubes”, “barres épaisses”, cela signifie que le masque est trop brut et trop peu nettoyé.

---

## 10. Étape 8 : post-traitement du maillage STL

### Rôle
Adoucir le maillage et réduire le caractère cubique.

### Objectif
Le calcul de `marching_cubes` sur un masque binaire produit un maillage qui peut rester “voxelisé” ; un léger post-traitement aide à réduire cet effet.

### Risques
- trop de lissage peut écraser les détails anatomiques
- trop peu de lissage laisse le rendu cubique
- simplification trop agressive peut changer la forme réelle

### Résultat attendu
Le STL reste lisible et anatomiquement crédible sans perdre la forme générale.

---

## 11. Étape 9 : export STL et ouverture visualiseur

### Rôle
Sauvegarder le résultat final et tenter de l’ouvrir dans un logiciel de visualisation.

### Ce que le code fait
- exporte vers le chemin demandé
- essaie d’ouvrir avec 3D Slicer ou MeshLab si disponible
- sinon ouvre le fichier avec le système d’exploitation

### Résultat attendu
Un fichier STL utilisable pour visualisation, impression ou comparaison.

---

## 12. Les points critiques réels du pipeline

### Point critique 1 : mauvaise série CT
Si la série DICOM est mauvaise, toutes les étapes suivantes sont fausses.

### Point critique 2 : mauvais masque IA
Si le masque IA est vide ou trop large, le fallback ou le STL final est mauvais.

### Point critique 3 : mauvaise sélection du composant
C’est probablement le point le plus important. Le programme doit choisir le bon os, pas n’importe quel composant connexe.

### Point critique 4 : masque trop large avant triangulation
Cela donne directement une forme en bloc, cubique ou trop massive.

### Point critique 5 : manque de nettoyage morphologique
Le voxel devient un “escalier” dans le maillage final.

---

## 13. Ce que le code doit produire en théorie

À chaque étape, le système doit faire :

- DICOM validé -> oui
- volume CT chargé -> oui
- masque binaire non vide -> oui
- composant principal isolé -> oui
- STL généré -> oui
- résultat visible -> oui

Le mauvais rendu n’est pas un signe que le scanner est altéré ; c’est généralement le signe que :
- la mauvaise structure a été gardée,
- ou la mauvaise plage de voxels a été conservée,
- ou l’export a été fait sur un masque pas assez filtré.

---

## 14. Ce qu’il faut observer pour diagnostiquer

Les éléments à surveiller dans les logs :

- nombre de fichiers DICOM trouvés
- série CT choisie
- nombre de voxels non nuls dans le masque
- nombre de composants détectés
- composant retenu
- taille du composant sélectionné
- distance du composant au centre du volume
- éventuel passage en fallback HU

Si on voit un composant très volumineux ou trop éloigné du centre, cela explique souvent le mauvais rendu.

---

## 15. Conclusion

Le pipeline n’est pas “faux” dans son idée générale :
- validation DICOM
- chargement CT
- segmentation IA
- fallback HU
- nettoyage
- STL

Le problème vient surtout du fait que le masque final avant STL doit être sélectionné et nettoyé très strictement. Si cette étape est faible, le maillage final est mauvais même si le scan et les outils sont corrects.

Cette étape est donc la clé de la robustesse du système.
