"""Test de l'étape 2 : python test_segmentation.py [dossier] [seuil_bas] [seuil_haut]"""
import sys

from app.modules.dicom_loader import charger_serie
from app.modules.segmentation import seuiller, statistiques

dossier = sys.argv[1] if len(sys.argv) > 1 else r"data\dicom"
bas = float(sys.argv[2]) if len(sys.argv) > 2 else 250
haut = float(sys.argv[3]) if len(sys.argv) > 3 else 3000

image = charger_serie(dossier)
masque = seuiller(image, bas, haut)
stats = statistiques(masque)

total = image.GetSize()[0] * image.GetSize()[1] * image.GetSize()[2]
print(f"Seuil HU            : {bas} à {haut}")
print(f"Voxels segmentés    : {stats['voxels']} ({100 * stats['voxels'] / total:.2f} % du volume)")
print(f"Volume segmenté     : {stats['volume_mm3'] / 1000:.1f} cm3")