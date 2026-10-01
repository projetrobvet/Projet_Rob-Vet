"""Helpers pour la segmentation IA avec TotalSegmentator.

Ce module est dédié au côté intelligence artificielle et évite de mélanger la
logique de segmentation avec le code DICOM ou STL. Il expose notamment :
- détection de TotalSegmentator,
- exécution de la segmentation sur un dossier DICOM,
- validation des sorties NIfTI générées,
- utilitaires de debug pour savoir si le masque contient bien des voxels.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import SimpleITK as sitk


TOTAL_BONE_ROI_SUBSET = (
    "sacrum",
    *(f"vertebrae_C{level}" for level in range(1, 8)),
    *(f"vertebrae_T{level}" for level in range(1, 13)),
    *(f"vertebrae_L{level}" for level in range(1, 6)),
    "vertebrae_S1",
    *(f"rib_left_{number}" for number in range(1, 13)),
    *(f"rib_right_{number}" for number in range(1, 13)),
    "sternum",
    "skull",
    "humerus_left",
    "humerus_right",
    "scapula_left",
    "scapula_right",
    "clavicula_left",
    "clavicula_right",
    "femur_left",
    "femur_right",
    "hip_left",
    "hip_right",
)


def detect_total_segmentator() -> str | list[str] | None:
    """Detecte l’installation locale de TotalSegmentator.

    La détection couvre plusieurs cas :
    - exécutable dans le PATH,
    - exécutable dans le dossier Scripts Python local,
    - installation Python accessible via ``python -m totalsegmentator.bin.TotalSegmentator``.

    Returns:
        Chemin du binaire ou commande Python si l’outil est détecté ; sinon None.
    """
    candidates = [
        "TotalSegmentator",
        "totalsegmentator",
        "TotalSegmentator.exe",
        "totalsegmentator.exe",
    ]

    for candidate in candidates:
        exe = shutil.which(candidate)
        if exe:
            return exe

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        python_root = Path(local_app_data) / "Python"
        if python_root.exists():
            for item in python_root.iterdir():
                if not item.is_dir():
                    continue
                scripts_dir = item / "Scripts"
                if scripts_dir.exists():
                    for candidate in candidates:
                        exe_path = scripts_dir / candidate
                        if exe_path.exists():
                            return str(exe_path)

    python_cmd = shutil.which("python") or shutil.which("py")
    if python_cmd:
        try:
            result = subprocess.run(
                [python_cmd, "-m", "totalsegmentator.bin.TotalSegmentator", "--help"],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                return [python_cmd, "-m", "totalsegmentator.bin.TotalSegmentator"]
        except Exception:
            pass

    return None


def prepare_environment() -> dict:
    """Ajoute les dossiers Scripts Python au PATH pour TotalSegmentator.

    Returns:
        Un dictionnaire d’environnement prêt à être transmis à subprocess.run.
    """
    env = os.environ.copy()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        python_root = Path(local_app_data) / "Python"
        if python_root.exists():
            for item in python_root.iterdir():
                if not item.is_dir():
                    continue
                scripts_dir = item / "Scripts"
                if scripts_dir.exists():
                    current = env.get("PATH", "")
                    paths = current.split(os.pathsep) if current else []
                    if str(scripts_dir) not in paths:
                        env["PATH"] = str(scripts_dir) + os.pathsep + current
    return env


def list_generated_nifti(output_dir: str | os.PathLike) -> list[Path]:
    """Retourne tous les fichiers NIfTI produits dans un dossier de sortie IA."""
    output_path = Path(output_dir)
    if not output_path.exists():
        return []
    files = []
    for pattern in ("*.nii.gz", "*.nii"):
        files.extend(sorted(output_path.rglob(pattern), key=lambda p: str(p).lower()))
    return files


def debug_ai_outputs(output_dir: str | os.PathLike) -> list[dict]:
    """Fournit un résumé de debug sur les masques segmentés générés.

    Chaque élément contient le nom du fichier, le nombre de voxels non nuls,
    les valeurs uniques, et un indicateur d’éligibilité pour conversion STL.
    """
    details: list[dict] = []
    for file_path in list_generated_nifti(output_dir):
        try:
            image = sitk.ReadImage(str(file_path))
            array = sitk.GetArrayFromImage(image)
            unique = np.unique(array)
            nonzero = int(np.count_nonzero(array))
            details.append(
                {
                    "file": str(file_path),
                    "name": file_path.name,
                    "unique_values": unique[:20].tolist(),
                    "nonzero_voxels": nonzero,
                    "valid_for_stl": nonzero > 0,
                }
            )
        except Exception as exc:  # pragma: no cover - diagnostic only
            details.append({"file": str(file_path), "name": file_path.name, "error": str(exc)})
    return details


def select_bone_mask_candidates(output_dir: str | os.PathLike) -> list[Path]:
    """Sélectionne les masques osseux dans un dossier de sortie IA.

    Les noms typiques de TotalSegmentator sont utilisés pour prioriser les structures
    osseuses (vertèbres, côtes, crâne, bassin, etc.).
    """
    files = list_generated_nifti(output_dir)
    bone_prefixes = (
        "vertebrae_",
        "rib_",
        "sternum",
        "skull",
        "sacrum",
        "scapula_",
        "clavicula_",
        "humerus_",
        "femur_",
        "hip_",
        "pelvis",
        "mandible",
        "maxilla",
        "tibia_",
        "fibula_",
        "ulna_",
        "radius_",
        "patella_",
    )

    preferred = []
    for file_path in files:
        name = file_path.name.lower()
        if name.endswith(".nii.gz"):
            name = name[:-7]
        elif name.endswith(".nii"):
            name = name[:-4]
        if name.startswith(bone_prefixes):
            preferred.append(file_path)

    return preferred


def run_total_segmentator(
    dicom_input: str | os.PathLike,
    output_dir: str | os.PathLike,
    roi_subset: Sequence[str] | str | None = None,
    fast: bool = True,
    higher_order_resampling: bool = False,
    verbose: bool = False,
) -> str | None:
    """Lance TotalSegmentator sur une entrée DICOM ou un dossier DICOM.

    Cette fonction autorise un dossier contenant des .dcm ou un fichier .dcm unique.
    Elle vérifie l’existence de TotalSegmentator dans l’environnement et lance la bonne
    commande, avec un mode ``--fast`` par défaut pour aller plus vite.

    Args:
        dicom_input: dossier DICOM ou fichier DICOM.
        output_dir: dossier où placer les sorties NIfTI.
        roi_subset: noms des classes à segmenter, transmis à TotalSegmentator.
        fast: active le mode rapide si disponible.
        higher_order_resampling: améliore le rééchantillonnage des masques de sortie.
        verbose: si True, affiche plus de détails dans la console.

    Returns:
        Chemin du dossier de sortie si des NIfTI ont bien été produits ; sinon None.
    """
    total_seg = detect_total_segmentator()
    if total_seg is None:
        if verbose:
            print("TotalSegmentator indisponible dans cet environnement.")
        return None

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = prepare_environment()

    cmd: list[str] = []
    if isinstance(total_seg, list):
        cmd = list(total_seg)
    else:
        cmd = [str(total_seg)]

    cmd.extend(["-i", str(dicom_input), "-o", str(out_dir)])
    if fast:
        cmd.append("--fast")
    if higher_order_resampling:
        cmd.append("--higher_order_resampling")
    if roi_subset:
        if isinstance(roi_subset, str):
            roi_names = roi_subset.replace(",", " ").split()
        else:
            roi_names = list(roi_subset)
        if roi_names:
            cmd.extend(["--roi_subset", *roi_names])

    if verbose:
        print("Commande TotalSegmentator :", " ".join(cmd))

    try:
        subprocess.run(cmd, check=True, env=env)
        nifti_files = list_generated_nifti(out_dir)
        if nifti_files:
            return str(out_dir)
        if verbose:
            print("TotalSegmentator exécuté mais aucune sortie NIfTI détectée.")
        return None
    except Exception as exc:
        if verbose:
            print(f"Erreur TotalSegmentator : {exc}")
        return None


def validate_nifti_mask(file_path: str | os.PathLike) -> bool:
    """Vérifie qu’un masque NIfTI contient bien des voxels non nuls."""
    path = Path(file_path)
    if not path.exists():
        return False
    try:
        image = sitk.ReadImage(str(path))
        array = sitk.GetArrayFromImage(image)
        return bool(np.count_nonzero(array) > 0)
    except Exception:
        return False


def find_valid_ai_mask(output_dir: str | os.PathLike) -> Path | None:
    """Retourne le premier masque valide généré par TotalSegmentator."""
    for file_path in select_bone_mask_candidates(output_dir):
        if validate_nifti_mask(file_path):
            return file_path
    return None


def combine_bone_masks(
    output_dir: str | os.PathLike,
    reference_image: sitk.Image | None = None,
) -> tuple[np.ndarray, tuple[float, float, float], tuple[float, ...], list[str]]:
    """Fusionne uniquement les masques TotalSegmentator correspondant à des os."""
    candidates = select_bone_mask_candidates(output_dir)
    if not candidates:
        raise ValueError("Aucun masque osseux TotalSegmentator n’a été généré.")

    reference_geometry = None
    reference_name = None
    target_image = reference_image
    if target_image is not None:
        reference_geometry = (
            target_image.GetSize(),
            target_image.GetOrigin(),
            target_image.GetSpacing(),
            target_image.GetDirection(),
        )
        reference_name = "volume DICOM"
        spacing = target_image.GetSpacing()
        direction = target_image.GetDirection()
        combined = np.zeros(tuple(reversed(target_image.GetSize())), dtype=np.uint8)
    else:
        combined = None
        spacing = None
        direction = None
    included_files = []

    for file_path in candidates:
        image = sitk.ReadImage(str(file_path))
        if image.GetDimension() != 3:
            raise ValueError(f"Le masque osseux n’est pas 3D : {file_path.name}")

        geometry = (
            image.GetSize(),
            image.GetOrigin(),
            image.GetSpacing(),
            image.GetDirection(),
        )
        if reference_geometry is None:
            reference_geometry = geometry
            reference_name = file_path.name
            spacing = image.GetSpacing()
            direction = image.GetDirection()
            combined = np.zeros(tuple(reversed(image.GetSize())), dtype=np.uint8)
        elif geometry != reference_geometry:
            if target_image is None:
                raise ValueError(
                    f"Les masques osseux n’ont pas la même géométrie que "
                    f"{reference_name} : {file_path.name}"
                )
            image = sitk.Resample(
                image,
                target_image,
                sitk.Transform(),
                sitk.sitkNearestNeighbor,
                0,
                sitk.sitkUInt8,
            )

        array = sitk.GetArrayFromImage(image)
        if array.shape != combined.shape:
            raise ValueError(f"Dimensions incompatibles pour le masque : {file_path.name}")
        if np.any(array):
            combined |= (array > 0).astype(np.uint8)
            included_files.append(file_path.name)

        del array, image

    if combined is None or not np.any(combined):
        raise ValueError("Les masques osseux TotalSegmentator sont tous vides.")

    return combined, spacing, direction, included_files
