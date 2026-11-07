# Projet_Rob-Vet



Activer l'environnement avec et les dépendances: 

git pull
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

La simulation de caméra virtuelle et le recalage ICP utilisent également Open3D :

```bash
python -m pip install open3d
```

Dans l'application, chargez ou générez d'abord un modèle 3D, puis ouvrez l'onglet
« Caméra + ICP » dans le panneau Outils. Cette simulation synthétique n'est pas
calibrée sur une caméra réelle.

Pour choisir la surface à scanner, orientez d'abord sa face vers la vue 3D, puis
cliquez sur « Tracer un rectangle » et faites glisser le rectangle sur cette face.
La surface sélectionnée est remplie en vert et délimitée par un contour vert foncé :
il s'agit de la surface à scanner, pas d'une boîte en volume. La marge agrandit
la surface sélectionnée autour du rectangle. « Effacer le cadrage » permet de
revenir au modèle entier. Après la simulation, l'onglet central « Scan / superposition ICP »
compare le scan simulé au modèle et le recalage ICP.