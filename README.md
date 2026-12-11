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

Pour utiliser l'Intel RealSense L515, installez son wrapper librealsense :

```bash
python -m pip install -r requirements-camera-l515.txt
```

Sous Windows, installez aussi le [SDK RealSense 2.0 officiel
et ses pilotes](https://github.com/realsenseai/librealsense/blob/master/doc/distribution_windows.md).
Le wrapper Python librealsense prend en charge les versions Python 3.10 à 3.14
selon sa documentation actuelle. Branchez la L515 sur un port USB 3 et choisissez
directement « Intel RealSense L515 en direct » dans « Caméra + ICP » : l'application
communique elle-même avec la caméra via `pyrealsense2`. RealSense Viewer est
facultatif et n'est pas utilisé par l'application. Celle-ci utilise les intrinsèques
du flux de profondeur fournis par le SDK. La couleur du support n'est pas utilisée :
une table en bois convient si sa surface est plane et visible autour de l'objet.
Dans le scanner autonome `scan_l515.py`, le profil demandé privilégie la profondeur
en 1024 × 768 à 30 i/s. La profondeur reste sur sa grille native; l'image couleur est
alignée sur cette grille et l'aperçu est réduit à 640 × 480 pour l'interface. La ROI
dessinée dans l'aperçu est remappée vers la résolution de profondeur, sans agrandir
artificiellement les détails. La résolution réellement utilisée est affichée dans
l'état de connexion. Le scanner essaie aussi les profils 640 × 480 puis 320 × 240,
avec un flux couleur explicite. Si l'état indique 320 × 240 et USB 2.x, la connexion
USB limite les profils disponibles : branchez la caméra directement sur un port USB
3.x. Un connecteur USB-C ne garantit pas une liaison USB 3.x : le câble, le port,
l'adaptateur ou le hub peuvent négocier en USB 2.x. Fiez-vous à la version USB
inscrite dans le journal de l'application. L'aperçu peut être agrandi à l'écran,
mais cela ne crée pas de détail 3D.
Le scanner autonome peut aussi charger un enregistrement RealSense `.bag` contenant
les flux synchronisés de couleur et de profondeur. La vidéo se lit à vitesse réelle :
mets-la en pause, recule ou avance image par image. Ajuste la ROI et les paramètres
d'isolation, puis clique sur « Traiter l'image en pause » pour ajouter uniquement
l'image choisie à la liste de fusion. La ROI est mémorisée pour chaque image visitée
sur laquelle tu l'as réglée, puis restaurée lorsque tu y reviens. Sur une nouvelle
image, tu peux la repositionner manuellement. Si des captures existent déjà, le
scanner propose de les remplacer ou de conserver les captures et d'ajouter les vues
vidéo. Une vidéo MP4/AVI couleur seule ne contient pas la profondeur métrique
nécessaire et n'est pas prise en charge par ce mode.
Cadrez la banane avec un peu de table autour pour permettre la détection du plan,
puis utilisez « Aperçu 3D du nuage capturé » pour contrôler l'objet isolé avant
l'export PLY. Cet aperçu montre la géométrie des points, pas leur texture couleur.
Pour construire un nuage plus complet, capturez chaque
angle séparément : gardez la caméra immobile pendant la capture médiane, puis
déplacez-la de 15 à 25° entre les prises en conservant une zone géométriquement
distinctive commune. Une fois la pose calculée à partir de cette zone, la fusion
ajoute toute la vue, y compris les parties nouvelles. Elle compare maintenant chaque
vue dans les deux sens, accepte par défaut 15 % de recouvrement avec un minimum de
correspondances et réessaie contre des vues déjà alignées si la voisine échoue. Si
aucune zone commune ne permet d'estimer la pose, la vue est ignorée plutôt que placée
au hasard. Pour une vidéo, marque une pause lorsque la caméra est immobile; le scanner
médiane les dernières images seulement si leur profondeur reste stable. Les vues en
mouvement sont traitées avec la dernière image seule et signalées. Gardez l'objet dans
la ROI à chaque angle. La fusion nécessite Open3D; vérifie le journal pour confirmer
le nombre de vues acceptées avant d'exporter. Une forme trop symétrique ou trop peu
distinctive peut toujours rendre le recalage ambigu. Le bouton « Exporter .PLY »
enregistre le résultat dans le dossier choisi.
Chaque vue extrait l'objet par retrait géométrique du plan dominant puis conservation
du plus grand amas 3D. Le fond doit donc fournir une surface plane détectable.
Le résultat est un nuage de points de surface, pas un volume plein : le maillage
Ball-Pivoting relie les surfaces observées, mais ne reconstitue pas les parties
cachées.
Des surfaces transparentes, très brillantes ou des mesures de profondeur discontinues
peuvent dégrader le résultat. Voir aussi la
[documentation du wrapper Python](https://github.com/realsenseai/librealsense/tree/master/wrappers/python).
si l'application tourne sous Windows, ne laissez pas `usbipd list` indiquer
« Attached » pour la L515 : cela la réserve à WSL. Si l'application tourne dans WSL
et que `usbipd list` indique « Not shared », exécutez `usbipd bind --busid <BUSID>`
dans PowerShell administrateur, puis `usbipd attach --wsl --busid <BUSID>` dans
PowerShell normal. Vérifiez ensuite dans WSL `lsusb -d 8086:0b64`, puis
`rs-enumerate-devices`. Si `lsusb` voit la caméra mais pas librealsense, vérifiez
`lsusb -t` pour documenter la liaison vue par WSL; cette vitesse seule ne permet pas
de conclure que le port ou le câble physique est en cause. Dans ce projet, si
`lsusb` voit la L515 mais pas `rs-enumerate-devices`, le mode caméra en direct de
l'application WSL ne peut pas l'utiliser. Le SDK Linux doit être installé dans WSL;
librealsense n'est toutefois pas officiellement pris en charge en machine virtuelle.

Pour garder l'application sous Linux/WSL, capturez les profondeurs avec le petit
outil Windows (aucun Viewer requis), puis chargez les fichiers calibrés dans l'application
WSL. Après avoir créé l'environnement Windows ci-dessous et détaché la caméra de WSL,
exécutez dans PowerShell, depuis le dépôt. Important : sur la machine testée, le
`realsense2.dll` du SDK Windows annonçait l'API 2.50 (`25000`), alors que le binding
Python du projet est `pyrealsense2 2.59.2.11152`. `rs-enumerate-devices.exe` voyait
la caméra, mais ce binding Python ne la détectait pas. Mettez donc à jour le SDK
Windows vers la version 2.59.2 correspondante avant de lancer la capture; la seule
détection par `rs-enumerate-devices.exe` ne suffit pas à valider le binding Python.
Le [SDK librealsense 2.59.2](https://github.com/realsenseai/librealsense/releases/tag/v2.59.2)
est publié par RealSense.

```powershell
$py = "$env:USERPROFILE\venvs\Projet-Rob-Vet-Windows\Scripts\python.exe"
$env:PATH = "C:\Program Files (x86)\Intel RealSense SDK 2.0\bin\x64;$env:PATH"
& $py -c 'import pyrealsense2 as rs; print([(d.get_info(rs.camera_info.name), d.get_info(rs.camera_info.serial_number)) for d in rs.context().query_devices()])'
```

Cette commande doit afficher la L515. Si la liste est vide, arrêtez-vous là :
le script de capture ne peut pas fonctionner tant que le binding Python ne voit
pas la caméra. Une fois la L515 détectée, lancez :

```powershell
& $py .\capture_l515_windows.py --output .\captures_l515 --images 5
```

Appuyez sur Entrée pour chaque angle, caméra immobile; déplacez-la entre les prises
et tapez `q` pour terminer. Chaque fichier NPZ contient une profondeur médiane et
ses intrinsèques. Dans Ubuntu/WSL, lancez `python main.py`, sélectionnez « Intel
RealSense L515 en direct » sans appuyer sur « Connecter », cliquez sur « Charger des
captures L515 (.npz)… », puis choisissez les fichiers créés dans `captures_l515`.
Sélectionnez éventuellement la ROI sur l'aperçu profondeur, ouvrez « Aperçu 3D du
nuage capturé », puis enregistrez le PLY. Le nuage issu de ces captures est
monochrome; les captures ne contiennent pas la texture couleur.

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
Les images de profondeur doivent être accompagnées de leurs intrinsèques pour être
projetées correctement en 3D. Le script autonome
`simulation caméra+ICP` fourni utilise `pyrealsense2` pour une RealSense D405;
son profil de capture est configuré pour la D405; utilisez le mode intégré pour
la L515.

Pipeline conseillée : (1) installer et tester librealsense/L515; (2) charger le modèle DICOM/3D et connecter la caméra; (3) cadrer la zone, capturer
une ou plusieurs images sans bouger la caméra, puis convertir en PLY; pour la L515,
répéter la capture à plusieurs angles avec un large recouvrement avant de fusionner;
(4) lancer
l'ICP et vérifier visuellement le recouvrement, l'unité et les métriques. La
conversion utilise les intrinsèques du SDK; elle ne remplace pas une calibration
validée. Un faible
recouvrement, une unité incorrecte ou une géométrie symétrique peut produire un
recalage ambigu malgré un score apparemment acceptable. Ces résultats ne sont
pas une validation médicale.

Pour choisir la surface à scanner, orientez d'abord sa face vers la vue 3D, puis
cliquez sur « Tracer un rectangle » et faites glisser le rectangle sur cette face.
La surface sélectionnée est remplie en vert et délimitée par un contour vert foncé :
il s'agit de la surface à scanner, pas d'une boîte en volume. La marge agrandit
la surface sélectionnée autour du rectangle. « Effacer le cadrage » permet de
revenir au modèle entier. Après la simulation ou l'import du scan,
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