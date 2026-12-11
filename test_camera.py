import numpy as np
from app.modules.scan_robot import CameraL515

cam = CameraL515()
profondeur, couleur, intr = cam.capturer()
metres = profondeur.astype(float) * cam.echelle
h, w = metres.shape
centre = metres[h // 2 - 10:h // 2 + 10, w // 2 - 10:w // 2 + 10]
print("Taille de l'image de profondeur :", profondeur.shape)
print("Distance au centre (m)          :", round(float(np.median(centre)), 3))
cam.fermer()