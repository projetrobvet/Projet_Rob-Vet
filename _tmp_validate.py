import os
import shutil
import sys

import numpy as np
import SimpleITK as sitk

sys.path.insert(0, r"C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet")
import gui_auto

base = r"C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\__tmp_debug_ai"
shutil.rmtree(base, ignore_errors=True)
os.makedirs(base, exist_ok=True)

arr1 = np.zeros((20, 20, 20), dtype=np.uint8)
arr2 = np.zeros((20, 20, 20), dtype=np.uint8)
arr1[5:15, 5:15, 5:15] = 1
arr2[2:8, 2:8, 2:8] = 2

sitk.WriteImage(sitk.GetImageFromArray(arr1), os.path.join(base, "vertebrae_T9.nii.gz"))
sitk.WriteImage(sitk.GetImageFromArray(arr2), os.path.join(base, "brain.nii.gz"))
out = os.path.join(base, "out", "result.stl")
res = gui_auto.nifti_to_stl_from_ai(base, out)
print("RESULT", res)
print("EXISTS", os.path.exists(res))
shutil.rmtree(base, ignore_errors=True)
