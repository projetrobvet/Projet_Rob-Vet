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


def debug_mask_selection(mask: np.ndarray, min_voxels: int = 8000) -> dict:
    """Renvoie les statistiques des composants connexes avant le choix final."""
    if mask is None or mask.size == 0:
        return {"components": [], "selected_id": None, "selected_voxels": 0}

    binary = (mask > 0).astype(np.uint8)
    if not np.any(binary):
        return {"components": [], "selected_id": None, "selected_voxels": 0}

    labeled, n_components = ndimage.label(binary)
    center = np.array(binary.shape) / 2.0
    components = []

    for component_id in range(1, n_components + 1):
        component = labeled == component_id
        voxel_count = int(component.sum())
        coords = np.argwhere(component)
        centroid = coords.mean(axis=0) if coords.size else np.zeros(3, dtype=float)
        distance_to_center = float(np.linalg.norm(centroid - center))
        components.append({
            "id": component_id,
            "voxels": voxel_count,
            "centroid": centroid.tolist(),
            "distance_to_center": distance_to_center,
            "kept": voxel_count >= min_voxels,
        })

    if not components:
        return {"components": [], "selected_id": None, "selected_voxels": 0}

    sorted_components = sorted(components, key=lambda item: (item["distance_to_center"], -item["voxels"]))
    selected = None
    for item in sorted_components:
        if item["kept"]:
            selected = item
            break
    if selected is None:
        selected = sorted_components[0]

    return {
        "components": components,
        "selected_id": selected["id"],
        "selected_voxels": selected["voxels"],
        "selected_centroid": selected["centroid"],
        "selected_distance": selected["distance_to_center"],
    }


def select_significant_bone_components(mask: np.ndarray, min_voxels: int = 8000) -> np.ndarray:
    """Conserve tous les composants assez grands pour être des structures osseuses."""
    if mask is None or mask.size == 0:
        return np.zeros_like(mask, dtype=np.uint8)

    binary = (mask > 0).astype(np.uint8)
    if not np.any(binary):
        return binary

    labeled, n_components = ndimage.label(binary)
    if n_components == 0:
        return np.zeros_like(binary)

    component_sizes = np.bincount(labeled.ravel())
    keep_component = component_sizes >= min_voxels
    keep_component[0] = False
    return keep_component[labeled].astype(np.uint8)


def select_best_bone_component(mask: np.ndarray, min_voxels: int = 8000) -> np.ndarray:
    """Compatibilité historique: conserve maintenant tous les composants significatifs."""
    return select_significant_bone_components(mask, min_voxels=min_voxels)


def suggest_hu_bounds(volume: sitk.Image) -> tuple[float, float]:
    """Propose des seuils HU réalistes à partir du volume CT charge."""
    if volume is None:
        return 200.0, 3000.0

    array = sitk.GetArrayFromImage(volume)
    finite = array[np.isfinite(array)]
    if finite.size == 0:
        return 200.0, 3000.0

    nonzero = finite[finite != 0]
    if nonzero.size == 0:
        return 200.0, 3000.0

    p90 = float(np.percentile(nonzero, 90))
    p99 = float(np.percentile(nonzero, 99))
    min_hu = max(150.0, min(350.0, p90 * 0.35))
    max_hu = max(1500.0, p99 * 1.4)
    return float(min_hu), float(max_hu)


def clean_mask_for_stl(
    mask: np.ndarray,
    min_voxels: int = 8000,
    smooth: bool = True,
) -> np.ndarray:
    """Nettoie un masque volumique avant conversion vers STL.

    Cette variante est la plus robuste pour obtenir une forme osseuse moins cubique :
    - conservation de tous les composants assez grands,
    - suppression des artefacts de petite taille,
    - remplissage des trous internes,
    - conservation du composant principal,
    - lissage léger du volume avant la triangulation.
    """
    if mask is None or mask.size == 0:
        return np.zeros_like(mask, dtype=np.uint8)

    binary = (mask > 0).astype(np.uint8)
    if not np.any(binary):
        return binary

    binary = select_significant_bone_components(binary, min_voxels=min_voxels)
    if not np.any(binary):
        return binary

    if not smooth:
        return binary

    # 1) remplissage des trous internes pour éviter les surfaces brecées
    binary = ndimage.binary_fill_holes(binary).astype(np.uint8)

    # 2) fermeture puis ouverture légère pour lisser les contours sans écraser la structure
    binary = ndimage.binary_closing(binary, structure=np.ones((3, 3, 3))).astype(np.uint8)
    binary = ndimage.binary_opening(binary, structure=np.ones((3, 3, 3))).astype(np.uint8)

    # 3) lissage du volume avant triangulation pour réduire l’aspect voxelisé
    smoothed = ndimage.gaussian_filter(binary.astype(np.float32), sigma=(0.8, 0.8, 0.8))
    binary = (smoothed > 0.35).astype(np.uint8)

    # 4) nettoyage final sans éliminer les os séparés
    binary = ndimage.binary_fill_holes(binary).astype(np.uint8)
    binary = select_significant_bone_components(binary, min_voxels=min_voxels)

    return binary


def threshold_segmentation(volume: sitk.Image, min_hu: float = 200.0, max_hu: float = 3000.0) -> np.ndarray:
    """Crée un masque binaire à partir d’un volume CT en utilisant les seuils HU.

    Ce masque est ensuite nettoyé avant l’export STL pour éviter le très fameux rendu
    cubique ou plan, qui apparaît quand on exporte un volume brut sans sélection anatomique.

    Args:
        volume: image médicale chargée par SimpleITK.
        min_hu: seuil minimum en unités HU.
        max_hu: seuil maximum en unités HU.

    Returns:
        Masque binaire 3D (uint8) représentant les voxels candidats osseux.
    """
    array = sitk.GetArrayFromImage(volume)
    mask = (array >= min_hu) & (array <= max_hu)
    suggested = suggest_hu_bounds(volume)
    print(f"[HU_DEBUG] requested=({min_hu}, {max_hu}) suggested=({suggested[0]}, {suggested[1]})")
    return clean_mask_for_stl(mask.astype(np.uint8))


def smooth_mesh_for_stl(mesh: trimesh.Trimesh, iterations: int = 2, alpha: float = 0.5) -> trimesh.Trimesh:
    """Applique un lissage doux du maillage STL de façon compatible avec trimesh.

    Ce post-traitement réduit les facettes de type voxel en supprimant une partie du
    caractère cubique du maillage tout en conservant la forme osseuse globale.
    """
    if mesh is None or len(mesh.faces) == 0:
        return mesh

    smoothed = mesh.copy()

    # Paramètres souvent disponibles dans les versions récentes de trimesh.
    for _ in range(max(1, iterations)):
        try:
            if hasattr(trimesh, "smoothing") and hasattr(trimesh.smoothing, "filter_laplacian"):
                smoothed = trimesh.smoothing.filter_laplacian(smoothed, alpha=alpha, iterations=1)
                continue
        except Exception:
            pass

        try:
            if hasattr(smoothed, "smooth"):
                smoothed = smoothed.smooth(steps=1, relaxation=alpha)
                continue
        except Exception:
            pass

        break

    try:
        # Nettoyage léger sans modifier le volume de façon trop agressive.
        smoothed.remove_unreferenced_vertices()
        smoothed.remove_duplicate_faces()
    except Exception:
        pass

    try:
        if hasattr(smoothed, "simplify_quadratic_decimation"):
            smoothed = smoothed.simplify_quadratic_decimation(percentage=0.95)
        elif hasattr(smoothed, "simplify_quadric_decimation"):
            smoothed = smoothed.simplify_quadric_decimation(percentage=0.95)
    except Exception:
        pass

    return smoothed


def mask_to_stl(
    mask: np.ndarray,
    output_path: str | os.PathLike,
    spacing: tuple[float, float, float] = (1.0, 1.0, 1.0),
    direction: tuple[float, ...] = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0),
    min_component_voxels: int = 8000,
    smooth_mask: bool = True,
) -> str:
    """Convertit un masque 3D en fichier STL avec ``marching_cubes``.

    La méthode est conçue pour être plus robuste et plus naturelle visuellement :
    nettoyage du masque, sélection du composant principal, lissage du volume, puis
    triangulation sur la représentation lissée et un léger post-traitement du maillage.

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

    if len(spacing) != 3 or any(not np.isfinite(value) or value <= 0 for value in spacing):
        raise ValueError("L’espacement du volume doit contenir trois valeurs positives.")

    cleaned = clean_mask_for_stl(
        mask,
        min_voxels=min_component_voxels,
        smooth=smooth_mask,
    )
    if not np.any(cleaned):
        raise ValueError("Le masque nettoyé est vide : l’export STL est impossible.")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    # Le masque est filtré pour ne garder que le composant osseux principal avant
    # triangulation, ce qui évite le rendu cubique de volumes parasites.
    surface = cleaned.astype(np.float32)
    verts, faces, _, _ = marching_cubes(
        surface,
        level=0.5,
        spacing=tuple(reversed(spacing)),
    )

    if faces.size == 0 or verts.size == 0:
        raise ValueError("Le maillage STL généré est vide : la segmentation doit être revue.")

    direction_matrix = np.asarray(direction, dtype=np.float64).reshape(3, 3)
    vertices_xyz = verts[:, ::-1] @ direction_matrix.T
    mesh = trimesh.Trimesh(vertices=vertices_xyz, faces=faces, process=False)
    mesh = smooth_mesh_for_stl(mesh, iterations=2, alpha=0.5)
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
