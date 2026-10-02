import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import trimesh
from skimage.measure import marching_cubes

sys.path.insert(0, os.getcwd())
from ai_tools import TOTAL_VERTEBRA_ROI_SUBSET, select_bone_mask_candidates
from stl_tools import clean_mask_for_stl, smooth_mesh_for_stl

mask = np.zeros((30, 30, 30), dtype=np.uint8)
mask[10:21, 10:21, 10:21] = 1
mask[3:9, 20:26, 3:9] = 1
mask[1:4, 1:4, 1:4] = 1
mask[25:27, 25:27, 25:27] = 1

cleaned = clean_mask_for_stl(mask, min_voxels=100)
assert np.any(cleaned), "Le masque propre doit contenir au moins un voxel."
assert cleaned[1:4, 1:4, 1:4].sum() == 0, "Les petits artefacts doivent être supprimés."
assert cleaned[25:27, 25:27, 25:27].sum() == 0, "Les petits artefacts doivent être supprimés."
assert cleaned[10:21, 10:21, 10:21].sum() > 0, "La structure principale doit être conservée."
assert cleaned[3:9, 20:26, 3:9].sum() > 0, "Le second os séparé doit aussi être conservé."

assert all(name.startswith("vertebrae_") for name in TOTAL_VERTEBRA_ROI_SUBSET)
with tempfile.TemporaryDirectory() as temp_dir:
	output_dir = Path(temp_dir)
	(output_dir / "vertebrae_T1.nii.gz").touch()
	(output_dir / "rib_left_1.nii.gz").touch()
	candidates = select_bone_mask_candidates(output_dir)
	assert [path.name for path in candidates] == ["vertebrae_T1.nii.gz"]

z, y, x = np.indices((64, 64, 64))
ellipsoid = (
	((x - 31.5) / 20) ** 2
	+ ((y - 31.5) / 14) ** 2
	+ ((z - 31.5) / 9) ** 2
) < 1
vertices, faces, _, _ = marching_cubes(ellipsoid.astype(np.uint8), level=0.5)
mesh = trimesh.Trimesh(vertices=vertices, faces=faces, process=False)
smoothed_mesh = smooth_mesh_for_stl(mesh)
assert smoothed_mesh.is_watertight, "Le lissage doit préserver un maillage fermé."
assert len(smoothed_mesh.faces) == len(mesh.faces), "Le lissage ne doit pas décimer les faces."
assert len(smoothed_mesh.vertices) == len(mesh.vertices), "Le lissage ne doit pas supprimer les sommets."
assert abs(smoothed_mesh.volume - mesh.volume) / mesh.volume < 0.01, "Le lissage ne doit pas modifier significativement le volume."
assert smoothed_mesh.area < mesh.area * 0.97, "Le lissage doit réduire visiblement les facettes."
print("TEST_MASK_CLEANUP_OK")
