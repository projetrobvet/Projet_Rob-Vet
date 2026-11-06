"""Test de l'étape 1 : python test_dicom.py [dossier_dicom]"""
import sys

import SimpleITK as sitk

from app.modules.dicom_loader import charger_serie, decrire_series

dossier = sys.argv[1] if len(sys.argv) > 1 else r"data\dicom"

series = decrire_series(dossier)
print(f"{len(series)} série(s) trouvée(s) :")
for serie_id, nb in series:
    print(f"  - {serie_id} : {nb} coupes")

image = charger_serie(dossier)
tableau = sitk.GetArrayFromImage(image)

print("Taille (x, y, z)    :", image.GetSize())
print("Espacement (mm)     :", image.GetSpacing())
print("Origine (mm)        :", image.GetOrigin())
print("Valeurs min / max   :", tableau.min(), "/", tableau.max())

if tableau.min() > -500:
    print("Attention : le minimum est loin de -1000, vérifiez la conversion HU.")