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

Pour activer l'option de recalage ICP sur GPU NVIDIA (CUDA), installez aussi :

```bash
python -m pip install -r requirements-gpu.txt
```

Dans « Caméra + ICP », choisissez ensuite « Carte graphique (GPU / CUDA) ».
L'ICP utilise alors CUDA; le lancer de rayons de la caméra reste sur CPU.

Dans l'application, chargez ou générez d'abord un modèle 3D, puis ouvrez l'onglet
« Caméra + ICP » dans le panneau Outils. Cette simulation synthétique n'est pas
calibrée sur une caméra réelle.

Pour utiliser la Xtion Pro Live en direct, installez les bindings Python :

```bash
python -m pip install -r requirements-camera.txt
```

Installez aussi le runtime OpenNI2 et le pilote de capteur compatible Xtion
(PrimeSense). Dans « Caméra + ICP », sélectionnez le mode « Caméra Xtion en
direct », choisissez si nécessaire le dossier contenant `OpenNI2.dll` sous
Windows ou `libOpenNI2.so` sous Linux, puis connectez la caméra. L'aperçu
couleur et profondeur s'affiche séparément.
Choisissez le nombre d'images, gardez la caméra et l'objet immobiles, puis
cliquez sur « Capturer (médiane de profondeur) ». Les pixels instables et les
mesures absentes sont écartés. « Convertir la capture en nuage PLY… » enregistre un nuage en
mètres et le charge automatiquement dans le mode d'import; cliquez ensuite
sur « Importer le scan et lancer l'ICP ».

Pour utiliser l'Intel RealSense L515, qui n'utilise pas OpenNI, installez plutôt
son wrapper librealsense :

```bash
python -m pip install -r requirements-camera-l515.txt
```

La L515 utilise un capteur LiDAR et le SDK librealsense, contrairement à la Xtion
qui utilise OpenNI. Sous Windows, installez aussi le [SDK RealSense 2.0 officiel
et ses pilotes](https://github.com/realsenseai/librealsense/blob/master/doc/distribution_windows.md).
Le wrapper Python librealsense prend en charge les versions Python 3.10 à 3.14
selon sa documentation actuelle. Branchez la L515 sur un port USB 3 et choisissez
directement « Intel RealSense L515 en direct » dans « Caméra + ICP » : l'application
communique elle-même avec la caméra via `pyrealsense2`. RealSense Viewer est
facultatif et n'est pas utilisé par l'application. Celle-ci utilise les intrinsèques
du flux de profondeur fournis par le SDK. La couleur du support n'est pas utilisée :
une table en bois convient si sa surface est plane et visible autour de l'objet.
Cadrez la banane avec un peu de table autour pour permettre la détection du plan,
puis utilisez « Aperçu 3D du nuage capturé » pour contrôler l'objet isolé avant
l'export PLY. Cet aperçu montre la géométrie des points, pas leur texture couleur.
Pour construire un nuage plus complet, capturez chaque
angle séparément : gardez la caméra immobile pendant la capture médiane, puis
déplacez-la entre les captures en conservant une large surface commune avec la vue
précédente. Gardez l'objet dans la ROI à chaque angle. Le bouton indique le nombre
de vues enregistrées; « Effacer les vues L515 » recommence une série. La fusion
recalibre les vues par géométrie et enregistre le PLY fusionné. Elle nécessite
Open3D et peut échouer si le recouvrement est faible ou la forme trop symétrique.
Chaque vue extrait l'objet par retrait géométrique du plan dominant puis conservation
du plus grand amas 3D. Le fond doit donc fournir une surface plane détectable.
Des surfaces transparentes, très brillantes ou des mesures de profondeur discontinues
peuvent dégrader le résultat. La prise en
charge librealsense est distincte de celle de la Xtion/OpenNI; voir aussi la
[documentation du wrapper Python](https://github.com/realsenseai/librealsense/tree/master/wrappers/python).
si l'application tourne sous Windows, ne laissez pas `usbipd list` indiquer
« Attached » pour la L515 : cela la réserve à WSL. Si l'application tourne dans WSL
et que `usbipd list` indique « Not shared », exécutez `usbipd bind --busid <BUSID>`
dans PowerShell administrateur, puis `usbipd attach --wsl --busid <BUSID>` dans
PowerShell normal. Vérifiez ensuite dans WSL `lsusb -d 8086:0b64`, puis
`rs-enumerate-devices`. Si `lsusb` voit la caméra mais pas librealsense, vérifiez
`lsusb -t` pour documenter la liaison vue par WSL; cette vitesse seule ne permet pas
de conclure que le port ou le câble physique est en cause. Le SDK Linux doit être
installé dans WSL; son guide précise toutefois que librealsense n'est pas officiellement
pris en charge en machine virtuelle. Pour un usage plus fiable, privilégiez
l'application Windows avec le SDK RealSense Windows.

Pour lancer l'application nativement sous Windows avec la L515, utilisez
PowerShell (et non le terminal Ubuntu/WSL). Détachez d'abord la caméra de WSL avec
le BUSID courant indiqué par `usbipd list` (par exemple `2-6`), puis créez un
environnement séparé hors du dépôt pour ne pas toucher au `.venv` Linux :

```powershell
Set-Location "$env:USERPROFILE\Documents\GitHub\Projet_Rob-Vet"
usbipd detach --busid 2-6
New-Item -ItemType Directory -Force "$env:USERPROFILE\venvs" | Out-Null
py -3.14 -m venv "$env:USERPROFILE\venvs\Projet-Rob-Vet-Windows"
$py = "$env:USERPROFILE\venvs\Projet-Rob-Vet-Windows\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -m pip install -r requirements-camera-l515.txt open3d
$env:PATH = "C:\Program Files (x86)\Intel RealSense SDK 2.0\bin\x64;$env:PATH"
& $py -c 'import pyrealsense2 as rs; print([(d.get_info(rs.camera_info.name), d.get_info(rs.camera_info.serial_number)) for d in rs.context().query_devices()])'
& $py main.py
```

Le test Python doit afficher la L515. Cette installation native est distincte de
l'environnement WSL; pour revenir ensuite à WSL, arrêtez l'application Windows et
réattachez la caméra avec `usbipd attach --wsl --busid 2-6` en remplaçant le BUSID
si nécessaire.

Le mode d'import accepte aussi les nuages PLY/PCD exportés par un autre outil.
Les images brutes RGB/profondeur ne sont pas des nuages 3D. Le script autonome
`simulation caméra+ICP` fourni utilise `pyrealsense2` pour une RealSense D405;
son profil de capture est configuré pour la D405; utilisez le mode intégré pour
la Xtion ou la L515.

Pipeline conseillée : (1) installer et tester le pilote Xtion/OpenNI2 ou
librealsense/L515; (2) charger le modèle DICOM/3D et connecter la caméra; (3) cadrer la zone, capturer
une ou plusieurs images sans bouger la caméra, puis convertir en PLY; pour la L515,
répéter la capture à plusieurs angles avec un large recouvrement avant de fusionner;
(4) lancer
l'ICP et vérifier visuellement le recouvrement, l'unité et les métriques. La
conversion utilise les intrinsèques du SDK (ou, pour OpenNI, le champ de vision
et le centre de l'image); elle ne remplace pas une calibration validée. Un faible
recouvrement, une unité incorrecte ou une géométrie symétrique peut produire un
recalage ambigu malgré un score apparemment acceptable. Ces résultats ne sont
pas une validation médicale.

Sous Ubuntu WSL, installez le runtime OpenNI2 et les modules PrimeSense/Xtion :

```bash
sudo apt update
sudo apt install libopenni2-0 libopenni2-dev openni2-utils
```

Le paquet `libopenni2-0` fournit notamment le pilote OpenNI2 `libPS1080`.
La caméra USB doit aussi être transmise depuis Windows avec `usbipd-win`.
Installez-le côté Windows :

```powershell
winget install --interactive --exact dorssel.usbipd-win
```

Dans PowerShell administrateur, repérez le `BUSID` de la Xtion puis partagez-la :

```powershell
usbipd list
usbipd bind --busid <BUSID>
```

Dans PowerShell normal, attachez-la à WSL :

```powershell
usbipd attach --wsl --busid <BUSID>
```

Sinon, utilisez un environnement Python Windows avec le runtime et le pilote
Windows de la Xtion.

Pour choisir la surface à scanner, orientez d'abord sa face vers la vue 3D, puis
cliquez sur « Tracer un rectangle » et faites glisser le rectangle sur cette face.
La surface sélectionnée est remplie en vert et délimitée par un contour vert foncé :
il s'agit de la surface à scanner, pas d'une boîte en volume. La marge agrandit
la surface sélectionnée autour du rectangle. « Effacer le cadrage » permet de
revenir au modèle entier. Après la simulation, l'import ou la capture Xtion,
l'onglet central « Scan / superposition ICP » compare le scan au modèle recalé.

Le menu « Paramètres > Rendu 3D » permet de choisir le rendu OpenGL matériel
(GPU) ou le rendu logiciel (CPU); un redémarrage est nécessaire. Le GPU matériel
est choisi par le pilote graphique, et ce réglage ne choisit pas directement une
carte graphique précise. Sous Windows, pour privilégier une carte dédiée, ajoutez
l'exécutable Python de l'application à Paramètres > Système > Affichage >
Graphiques et choisissez « Hautes performances ». Avec les bibliothèques actuelles,
la lecture DICOM, la segmentation, le maillage et le lancer de rayons caméra
restent calculés sur CPU. L'ICP est sur CPU par défaut, mais peut utiliser CUDA
avec l'installation GPU ci-dessus.