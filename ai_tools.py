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
from pathlib import Path

import numpy as np
import SimpleITK as sitk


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
    bone_keywords = (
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
        "os_",
    )

    preferred = []
    for file_path in files:
        name = file_path.name.lower()
        if any(keyword in name for keyword in bone_keywords):
            preferred.append(file_path)

    return preferred if preferred else files


def run_total_segmentator(
    dicom_input: str | os.PathLike,
    output_dir: str | os.PathLike,
    roi_subset: str | None = None,
    fast: bool = True,
    verbose: bool = False,
) -> str | None:
    """Lance TotalSegmentator sur une entrée DICOM ou un dossier DICOM.

    Cette fonction autorise un dossier contenant des .dcm ou un fichier .dcm unique.
    Elle vérifie l’existence de TotalSegmentator dans l’environnement et lance la bonne
    commande, avec un mode ``--fast`` par défaut pour aller plus vite.

    Args:
        dicom_input: dossier DICOM ou fichier DICOM.
        output_dir: dossier où placer les sorties NIfTI.
        roi_subset: liste de régions optionnelle, par exemple ``"vertebrae,rib"``.
        fast: active le mode rapide si disponible.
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
    if roi_subset:
        cmd.extend(["--roi_subset", str(roi_subset)])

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
