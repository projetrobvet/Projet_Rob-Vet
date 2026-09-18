from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pydicom
import SimpleITK as sitk

BASE_DIR = Path(__file__).resolve().parent
DICOM_DIR = BASE_DIR / "DICOM"
OUTPUT_DIR = BASE_DIR / "sortie" / "diagnostic_test"


def detect_total_segmentator():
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
                if item.is_dir():
                    scripts_dir = item / "Scripts"
                    if scripts_dir.exists():
                        for candidate in candidates:
                            exe_path = scripts_dir / candidate
                            if exe_path.exists():
                                return str(exe_path)

    python_cmd = shutil.which("python") or shutil.which("py")
    if python_cmd:
        try:
            result = subprocess.run([python_cmd, "-m", "totalsegmentator", "--help"], capture_output=True, text=True)
            if result.returncode == 0:
                return [python_cmd, "-m", "totalsegmentator"]
        except Exception:
            pass
    return None


def step_1_check_dicom_series(dicom_dir: Path):
    print("\n=== ETAPE 1: Vérification du dossier DICOM ===")
    if not dicom_dir.exists():
        raise FileNotFoundError(f"Dossier DICOM introuvable: {dicom_dir}")

    files = sorted(dicom_dir.glob("*.dcm"))
    print(f"Fichiers .dcm trouvés: {len(files)}")
    if not files:
        raise ValueError("Aucun fichier DICOM trouvé dans le dossier.")

    first = pydicom.dcmread(str(files[0]), stop_before_pixels=True)
    modality = getattr(first, "Modality", "?")
    study = getattr(first, "StudyDescription", "?")
    series = getattr(first, "SeriesDescription", "?")
    print(f"Modality: {modality}")
    print(f"StudyDescription: {study}")
    print(f"SeriesDescription: {series}")

    reader = sitk.ImageSeriesReader()
    series_ids = reader.GetGDCMSeriesIDs(str(dicom_dir))
    print(f"Series IDs trouvés: {len(series_ids) if series_ids else 0}")
    if not series_ids:
        raise ValueError("Aucune série DICOM exploitable détectée.")

    filenames = reader.GetGDCMSeriesFileNames(str(dicom_dir), series_ids[0])
    reader.SetFileNames(filenames)
    image = reader.Execute()
    arr = sitk.GetArrayFromImage(image)
    print(f"Shape (z,y,x): {arr.shape}")
    print(f"Spacing: {image.GetSpacing()}")
    print(f"Direction: {image.GetDirection()[:6]}")
    print(f"Min/Max voxel: {np.min(arr)} / {np.max(arr)}")
    return image


def step_2_test_total_segmentator(dicom_dir: Path, output_dir: Path):
    print("\n=== ETAPE 2: Test TotalSegmentator ciblé ===")
    total_seg = detect_total_segmentator()
    print(f"TotalSegmentator détecté: {total_seg}")
    if total_seg is None:
        print("Aucun binaire TotalSegmentator détecté.")
        return None

    env = os.environ.copy()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        python_root = Path(local_app_data) / "Python"
        if python_root.exists():
            for item in python_root.iterdir():
                if item.is_dir():
                    scripts_dir = item / "Scripts"
                    if scripts_dir.exists():
                        path_value = env.get("PATH", "")
                        if str(scripts_dir) not in path_value.split(os.pathsep):
                            env["PATH"] = str(scripts_dir) + os.pathsep + path_value

    cmd = []
    if isinstance(total_seg, list):
        cmd = total_seg + ["-i", str(dicom_dir), "-o", str(output_dir), "--fast", "--roi_subset", "vertebrae,rib,skull"]
    else:
        cmd = [total_seg, "-i", str(dicom_dir), "-o", str(output_dir), "--fast", "--roi_subset", "vertebrae,rib,skull"]

    print("Commande: ", " ".join(cmd))
    try:
        result = subprocess.run(cmd, check=True, env=env)
        print(f"Résultat TotalSegmentator: {result.returncode}")
        return output_dir
    except subprocess.CalledProcessError as exc:
        print(f"TotalSegmentator a échoué: {exc}")
        return None


def step_3_check_generated_masks(output_dir: Path):
    print("\n=== ETAPE 3: Vérification des masques NIfTI générés ===")
    outputs = sorted(output_dir.rglob("*.nii.gz"))
    print(f"Fichiers NIfTI générés: {len(outputs)}")
    if not outputs:
        print("Aucun fichier NIfTI généré.")
        return []

    valid = []
    for file in outputs:
        try:
            image = sitk.ReadImage(str(file))
            arr = sitk.GetArrayFromImage(image)
            unique_vals = np.unique(arr)
            count_nonzero = int(np.count_nonzero(arr))
            print(f"{file.name} -> unique={unique_vals[:10].tolist()} size={unique_vals.size} nonzero={count_nonzero}")
            if count_nonzero > 0:
                valid.append(file)
        except Exception as exc:
            print(f"{file.name} -> lecture impossible: {exc}")
    print(f"Fichiers avec voxels non nuls: {len(valid)}")
    return valid


def step_4_select_bone_mask(output_dir: Path):
    print("\n=== ETAPE 4: Sélection du masque osseux ===")
    all_files = list(output_dir.rglob("*.nii.gz"))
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
    )
    selected = []
    for f in all_files:
        name = f.name.lower()
        if any(keyword in name for keyword in bone_keywords):
            selected.append(f)
    print(f"Fichiers osseux potentiels: {len(selected)}")
    for f in selected[:10]:
        print(f" - {f.name}")
    return selected if selected else all_files


def step_5_fallback_hu_threshold(dicom_dir: Path, output_stl: Path):
    print("\n=== ETAPE 5: Fallback seuil HU ===")
    reader = sitk.ImageSeriesReader()
    series_ids = reader.GetGDCMSeriesIDs(str(dicom_dir))
    if not series_ids:
        print("Pas de série DICOM exploitable pour le fallback HU.")
        return None

    filenames = reader.GetGDCMSeriesFileNames(str(dicom_dir), series_ids[0])
    reader.SetFileNames(filenames)
    image = reader.Execute()
    arr = sitk.GetArrayFromImage(image)

    mask = (arr >= 200) & (arr <= 3000)
    if not np.any(mask):
        print("Fallback HU: masque vide, aucun os détecté.")
        return None

    output_stl.parent.mkdir(parents=True, exist_ok=True)
    from skimage.measure import marching_cubes
    import trimesh

    verts, faces, _, _ = marching_cubes(mask.astype(np.float32), level=0.5)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.export(str(output_stl))
    print(f"Fallback HU exporté: {output_stl}")
    return output_stl


def main():
    print("Démarrage du diagnostic complet du pipeline.")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    image = step_1_check_dicom_series(DICOM_DIR)
    output_dir = step_2_test_total_segmentator(DICOM_DIR, OUTPUT_DIR)
    if output_dir is not None:
        valid = step_3_check_generated_masks(output_dir)
        if not valid:
            print("Aucun masque non nul dans les NIfTI, on passe au fallback HU.")
            step_5_fallback_hu_threshold(DICOM_DIR, BASE_DIR / "sortie" / "fallback_hu.stl")
        else:
            step_4_select_bone_mask(output_dir)
    else:
        print("TotalSegmentator absent ou non fonctionnel; test du fallback HU.")
        step_5_fallback_hu_threshold(DICOM_DIR, BASE_DIR / "sortie" / "fallback_hu.stl")


if __name__ == "__main__":
    main()
