"""Helpers pour la conversion vers STL et le post-traitement des masques.

Ce module centralise tout le côté STL :
- création de masque binaire à partir d’un volume CT,
- export vers fichier .stl,
- conversion depuis NIfTI et validation de données segmentées,
- ouverture des résultats dans un visualiseur si disponible.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import numpy as np
import SimpleITK as sitk
from scipy import ndimage
from skimage.measure import marching_cubes
import trimesh


def clean_mask_for_stl(mask: np.ndarray, min_voxels: int = 5000) -> np.ndarray:
    """Nettoie un masque volumique avant conversion vers STL.

    Cette variante est plus stricte et ciblée pour la colonne vertébrale et les formes
    osseuses principales. Elle élimine les micro-artefacts, les amas trop petits ou trop
    fragmentés, et préserve le cœur anatomique du masque.

    Args:
        mask: masque 3D binaire de type uint8/bool.
        min_voxels: taille minimale d’un composant connexe à conserver.

    Returns:
        Masque nettoyé, binaire et plus stable pour l’export STL.
    """
    if mask is None or mask.size == 0:
        return np.zeros_like(mask, dtype=np.uint8)

    binary = (mask > 0).astype(np.uint8)
    if not np.any(binary):
        return binary

    # 1) suppression des petits artefacts parasites
    labeled, n_components = ndimage.label(binary)
    component_sizes = np.bincount(labeled.ravel())
    kept = np.zeros_like(binary, dtype=np.uint8)
    for component_id in range(1, n_components + 1):
        if component_sizes[component_id] >= min_voxels:
            kept[labeled == component_id] = 1

    if not np.any(kept):
        kept = binary

    # 2) fermeture morphologique légère pour lissser les bords sans écraser la structure
    kept = ndimage.binary_closing(kept, structure=np.ones((3, 3, 3))).astype(np.uint8)

    # 3) garde seulement le composant principal si le masque contient plusieurs masses
    if np.any(kept):
        labeled_main, n_labels = ndimage.label(kept)
        if n_labels > 1:
            sizes = np.bincount(labeled_main.ravel())
            main_id = np.argmax(sizes[1:]) + 1
            selected = (labeled_main == main_id).astype(np.uint8)
            kept = selected

    return kept


def threshold_segmentation(volume: sitk.Image, min_hu: float = 200.0, max_hu: float = 3000.0) -> np.ndarray:
    """Crée un masque binaire à partir d’un volume CT en utilisant les seuils HU.

    Args:
        volume: image médicale chargée par SimpleITK.
        min_hu: seuil minimum en unités HU.
        max_hu: seuil maximum en unités HU.

    Returns:
        Masque binaire 3D (uint8) représentant les voxels candidats osseux.
    """
    array = sitk.GetArrayFromImage(volume)
    mask = (array >= min_hu) & (array <= max_hu)
    return mask.astype(np.uint8)


def mask_to_stl(mask: np.ndarray, output_path: str | os.PathLike) -> str:
    """Convertit un masque 3D en fichier STL avec ``marching_cubes``.

    Avant export, le masque est nettoyé pour enlever les artefacts parasites qui donnent
    des surfaces très irrégulières lors du rendu STL.

    Args:
        mask: masque 3D binaire.
        output_path: chemin du fichier STL à exporter.

    Returns:
        Chemin du STL généré.

    Raises:
        ValueError: si le masque est vide.
    """
    if mask is None or not np.any(mask):
        raise ValueError("Le masque est vide : aucun voxel segmenté à exporter en STL.")

    cleaned = clean_mask_for_stl(mask)
    if not np.any(cleaned):
        raise ValueError("Le masque nettoyé est vide : l’export STL est impossible.")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    verts, faces, _, _ = marching_cubes(cleaned.astype(np.float32), level=0.5)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.export(str(output))
    return str(output)


def nifti_to_mask(file_path: str | os.PathLike) -> np.ndarray:
    """Lit un fichier NIfTI et renvoie un masque binaire de voxels non nuls."""
    image = sitk.ReadImage(str(file_path))
    array = sitk.GetArrayFromImage(image)
    return (array > 0).astype(np.uint8)


def nifti_to_stl(file_path: str | os.PathLike, output_path: str | os.PathLike) -> str:
    """Exporte un masque NIfTI vers un STL valide.

    La fonction lit le fichier NIfTI, vérifie qu’il contient bien des voxels non nuls,
    puis le transforme en mesh triangulée.

    Args:
        file_path: chemin d’un fichier NIfTI ou d’un dossier contenant des NIfTI.
        output_path: chemin cible de sortie du STL.

    Returns:
        Chemin du fichier STL créé.

    Raises:
        ValueError: si le fichier NIfTI ne contient aucun voxel segmenté.
    """
    entry = Path(file_path)
    mask = None

    if entry.is_dir():
        candidates = []
        for pattern in ("*.nii.gz", "*.nii"):
            candidates.extend(sorted(entry.rglob(pattern), key=lambda p: str(p).lower()))
        if not candidates:
            raise ValueError(f"Aucun fichier NIfTI trouvé dans : {entry}")
        for candidate in candidates:
            try:
                candidate_mask = nifti_to_mask(candidate)
                if np.any(candidate_mask):
                    if mask is None:
                        mask = candidate_mask
                    else:
                        mask |= candidate_mask
            except Exception:
                continue
    else:
        mask = nifti_to_mask(entry)

    if mask is None or not np.any(mask):
        raise ValueError(f"Aucun masque segmenté exploitable dans : {file_path}")

    cleaned = clean_mask_for_stl(mask)
    return mask_to_stl(cleaned, output_path)


def open_visualizer(stl_path: str | os.PathLike) -> bool:
    """Ouvre le STL dans 3D Slicer, MeshLab ou l’associe au système d’exploitation."""
    stl_file = Path(stl_path)
    slicer_candidates = [
        r"C:\Program Files\Slicer 5.6.2\slicer.exe",
        r"C:\Program Files\Slicer 5.6.1\slicer.exe",
        r"C:\Program Files\Slicer 5.6.0\slicer.exe",
        r"C:\Program Files\Slicer 5.5.0\slicer.exe",
        r"C:\Program Files\Slicer 5.4.0\slicer.exe",
    ]
    for exe in slicer_candidates:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, str(stl_file)])
                return True
            except Exception:
                pass

    meshlab_candidates = [
        r"C:\Program Files\MeshLab\meshlab.exe",
        r"C:\Program Files (x86)\MeshLab\meshlab.exe",
        r"C:\Program Files\VCG\MeshLab\meshlab.exe",
    ]
    for exe in meshlab_candidates:
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, str(stl_file)])
                return True
            except Exception:
                pass

    try:
        os.startfile(str(stl_file))
        return True
    except Exception:
        return False
