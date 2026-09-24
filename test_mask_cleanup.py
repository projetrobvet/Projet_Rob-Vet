import os
import sys

import numpy as np

sys.path.insert(0, os.getcwd())
from stl_tools import clean_mask_for_stl

mask = np.zeros((30, 30, 30), dtype=np.uint8)
mask[10:21, 10:21, 10:21] = 1
mask[1:4, 1:4, 1:4] = 1
mask[25:27, 25:27, 25:27] = 1

cleaned = clean_mask_for_stl(mask)
assert np.any(cleaned), "Le masque propre doit contenir au moins un voxel."
assert cleaned[1:4, 1:4, 1:4].sum() == 0, "Les petits artefacts doivent être supprimés."
assert cleaned[25:27, 25:27, 25:27].sum() == 0, "Les petits artefacts doivent être supprimés."
assert cleaned[10:21, 10:21, 10:21].sum() > 0, "La structure principale doit être conservée."
print("TEST_MASK_CLEANUP_OK")
