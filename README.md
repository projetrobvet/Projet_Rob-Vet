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
« Caméra + ICP » dans le panneau Outils. Le scan simulé est superposé au modèle
dans la vue 3D. Cette simulation synthétique n'est pas calibrée sur une caméra réelle.