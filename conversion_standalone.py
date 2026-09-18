#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

try:
    from tkinter import Tk, messagebox, simpledialog
except ImportError:
    Tk = None
    messagebox = None
    simpledialog = None

try:
    import SimpleITK as sitk
except ImportError as exc:
    raise SystemExit(
        "Erreur : le package 'SimpleITK' est requis. "
        "Installe-le avec : pip install SimpleITK"
    ) from exc

try:
    from skimage.measure import marching_cubes
except ImportError as exc:
    raise SystemExit(
        "Erreur : le package 'scikit-image' est requis. "
        "Installe-le avec : pip install scikit-image"
    ) from exc

try:
    import trimesh
except ImportError as exc:
    raise SystemExit(
        "Erreur : le package 'trimesh' est requis. "
        "Installe-le avec : pip install trimesh"
    ) from exc


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DICOM_DIR = BASE_DIR / "DICOM"
DEFAULT_OUTPUT_STL = BASE_DIR / "sortie" / "os_patient.stl"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convertit une série DICOM en STL en filtrant les voxels osseux."
    )
    parser.add_argument(
        "--dicom-dir",
        type=str,
        default=str(DEFAULT_DICOM_DIR),
        help="Dossier contenant les fichiers DICOM (défaut: ./DICOM)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=str(DEFAULT_OUTPUT_STL),
        help="Chemin du fichier STL de sortie (défaut: ./sortie/os_patient.stl)",
    )
    parser.add_argument(
        "--min",
        type=float,
        default=200.0,
        help="Seuil minimum des unités Hounsfield pour l'os (défaut: 200)",
    )
    parser.add_argument(
        "--max",
        type=float,
        default=3000.0,
        help="Seuil maximum des unités Hounsfield pour l'os (défaut: 3000)",
    )
    return parser.parse_args()


def ask_for_thresholds(default_min=200.0, default_max=3000.0):
    if Tk is None:
        return default_min, default_max

    root = Tk()
    root.withdraw()

    min_value = simpledialog.askfloat(
        "Seuil osseux",
        "Seuil minimum HU (ex: 200) :",
        initialvalue=default_min,
        minvalue=-1000,
        maxvalue=5000,
    )
    if min_value is None:
        return None, None

    max_value = simpledialog.askfloat(
        "Seuil osseux",
        "Seuil maximum HU (ex: 3000) :",
        initialvalue=default_max,
        minvalue=min_value,
        maxvalue=50000,
    )
    if max_value is None:
        return None, None

    return float(min_value), float(max_value)


def open_stl_with_free_software(stl_path: str):
    path = Path(stl_path)
    if not path.exists():
        return False

    try:
        os.startfile(str(path))
        return True
    except Exception:
        pass

    search_roots = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", os.path.expanduser(r"~\AppData\Local")),
    ]

    candidate_names = ["meshlab.exe", "blender.exe"]
    seen = set()

    for root in search_roots:
        if not root:
            continue
        for base, _, files in os.walk(root):
            for name in files:
                lower_name = name.lower()
                if lower_name not in candidate_names:
                    continue
                exe_path = os.path.join(base, name)
                if exe_path in seen:
                    continue
                seen.add(exe_path)
                try:
                    subprocess.Popen([exe_path, str(path)])
                    return True
                except Exception:
                    continue

    common_paths = [
        r"C:\Program Files\MeshLab\meshlab.exe",
        r"C:\Program Files\VCG\MeshLab\meshlab.exe",
        r"C:\Program Files (x86)\MeshLab\meshlab.exe",
        r"C:\Program Files (x86)\VCG\MeshLab\meshlab.exe",
        r"C:\Program Files\Blender Foundation\Blender\blender.exe",
        r"C:\Program Files (x86)\Blender Foundation\Blender\blender.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "MeshLab", "meshlab.exe"),
    ]

    for exe in common_paths:
        if not exe:
            continue
        if os.path.exists(exe):
            try:
                subprocess.Popen([exe, str(path)])
                return True
            except Exception:
                continue

    return False


def load_dicom_volume(dicom_dir: str):
    dicom_dir = Path(dicom_dir)
    if not dicom_dir.exists():
        raise FileNotFoundError(f"Le dossier DICOM est introuvable : {dicom_dir}")

    reader = sitk.ImageSeriesReader()
    series_ids = reader.GetGDCMSeriesIDs(str(dicom_dir))
    if not series_ids:
        raise FileNotFoundError(
            f"Aucun ensemble DICOM valide trouvé dans : {dicom_dir}"
        )

    dicom_files = reader.GetGDCMSeriesFileNames(str(dicom_dir), series_ids[0])
    if not dicom_files:
        raise FileNotFoundError(
            f"Aucune image DICOM valide trouvée dans : {dicom_dir}"
        )

    reader.SetFileNames(dicom_files)
    image = reader.Execute()

    if image is None:
        raise RuntimeError(f"Impossible de charger les images DICOM depuis : {dicom_dir}")

    return image


def create_bone_mask(volume, threshold_min: float, threshold_max: float):
    arr = sitk.GetArrayFromImage(volume)
    mask = (arr >= threshold_min) & (arr <= threshold_max)
    mask_uint8 = mask.astype(np.uint8)
    return mask_uint8


def mask_to_stl(mask_3d, output_stl: str):
    output_path = Path(output_stl)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if mask_3d.sum() == 0:
        raise ValueError(
            "Aucune structure osseuse détectée. Vérifiez la plage de seuil ou les données DICOM."
        )

    # Le masque est converti en voxels 3D; on extrait une surface avec marching cubes.
    verts, faces, normals, values = marching_cubes(mask_3d.astype(np.float32), level=0.5)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.export(str(output_path))

    return output_path


def main():
    args = parse_args()
    dicom_dir = Path(args.dicom_dir)
    output_stl_path = Path(args.output)

    min_hu, max_hu = ask_for_thresholds(args.min, args.max)
    if min_hu is None or max_hu is None:
        print("Aucune valeur de seuil saisie. Arrêt du programme.")
        return 0

    print("--- Début de la conversion automatique ---")
    print(f"Dossier DICOM : {dicom_dir}")
    print(f"Sortie STL    : {output_stl_path}")
    print(f"Seuil         : {min_hu} à {max_hu} HU")

    try:
        volume = load_dicom_volume(str(dicom_dir))
        mask = create_bone_mask(volume, min_hu, max_hu)
        output_file = mask_to_stl(mask, str(output_stl_path))
        print(f"Succès ! Fichier STL enregistré sous : {output_file}")

        if open_stl_with_free_software(str(output_file)):
            print("Visualiseur STL gratuit ouvert automatiquement.")
        else:
            print("Aucun logiciel gratuit détecté. Ouvre manuellement le STL exporté.")

        return 0
    except Exception as exc:
        print(f"Erreur : {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
