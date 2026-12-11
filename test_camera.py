import numpy as np
from app.modules.scan_robot import CameraL515

cam = CameraL515()
h, w = 768, 1024
for i in range(5):
    profondeur, couleur, intr = cam.capturer(n=3)
    m = profondeur.astype(float) * cam.echelle
    valide = m[m > 0]
    centre = m[h // 2 - 10:h // 2 + 10, w // 2 - 10:w // 2 + 10]
    if valide.size == 0:
        print("Aucune mesure valide")
    else:
        print(f"valides {100 * valide.size / m.size:.0f} % | "
              f"min {valide.min():.3f} m | médiane {np.median(valide):.3f} m | "
              f"centre {np.median(centre):.3f} m")
    input("Déplacez l'objet, puis Entrée... ")
cam.fermer()