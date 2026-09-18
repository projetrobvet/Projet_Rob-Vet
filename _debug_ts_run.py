import os
import sys

sys.path.insert(0, r"C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet")
import gui_auto

dicom = r"C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\DICOM"
out = r"C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\sortie\ai_segmentation_check"
os.makedirs(out, exist_ok=True)
result = gui_auto.run_ai_segmentation(dicom, out, roi_subset=["vertebrae"])
print("RESULT:", result)
if os.path.exists(out):
    files = sorted(os.listdir(out))
    print("FILES:", files[:20])
    if len(files) > 20:
        print("TOTAL_FILES:", len(files))
