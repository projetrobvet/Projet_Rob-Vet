$ErrorActionPreference = 'Stop'
$python = 'C:\Users\beyad\AppData\Local\Python\pythoncore-3.14-64\python.exe'
$base = 'C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\__tmp_debug_ai'
Remove-Item -Recurse -Force $base -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Path $base -Force | Out-Null

python - <<'PY'
import os
import numpy as np
import SimpleITK as sitk
base = r'C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\__tmp_debug_ai'
arr1 = np.zeros((20, 20, 20), dtype=np.uint8)
arr2 = np.zeros((20, 20, 20), dtype=np.uint8)
arr1[5:15, 5:15, 5:15] = 1
arr2[2:8, 2:8, 2:8] = 2
sitk.WriteImage(sitk.GetImageFromArray(arr1), os.path.join(base, 'vertebrae_T9.nii.gz'))
sitk.WriteImage(sitk.GetImageFromArray(arr2), os.path.join(base, 'brain.nii.gz'))
print('PREPARED')
PY

& $python -c "import os, sys, shutil, numpy as np, SimpleITK as sitk; sys.path.insert(0, r'C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet'); import gui_auto; base = r'C:\Users\beyad\Documents\GitHub\Projet_Rob-Vet\__tmp_debug_ai'; out = os.path.join(base, 'out', 'result.stl'); res = gui_auto.nifti_to_stl_from_ai(base, out); print('RESULT', res); print('EXISTS', os.path.exists(res)); shutil.rmtree(base, ignore_errors=True)"
