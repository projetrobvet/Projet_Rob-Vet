"""Helpers pour la validation, l’inspection et le chargement des fichiers DICOM.

Ce module centralise tout ce qui touche au côté DICOM :
- validation du chemin fourni par l’utilisateur,
- détection des fichiers .dcm,
- choix de la série CT pertinente,
- lecture du volume SimpleITK pour le pipeline de segmentation.

Les fonctions de debug sont conçues pour être explicites dans la console et aider
à diagnostiquer rapidement un problème de source, de série ou de format.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List

import pydicom
import SimpleITK as sitk


def collect_dicom_files(dicom_input: str | Path) -> list[Path]:
    """Retourne la liste des fichiers DICOM .dcm présents dans une entrée.

    L’entrée peut être soit:
    - un dossier contenant des fichiers .dcm,
    - un fichier unique .dcm.

    Args:
        dicom_input: chemin du dossier DICOM ou du fichier DICOM.

    Returns:
        Liste triée des fichiers .dcm.

    Raises:
        FileNotFoundError: si le chemin n’existe pas.
        ValueError: si l’entrée n’est pas exploitable ou ne contient pas de .dcm.
    """
    path = Path(dicom_input).expanduser().resolve()
    if path.is_file():
        if path.suffix.lower() == ".dcm":
            return [path]
        raise ValueError(f"Le fichier fourni n’est pas un DICOM : {path}")

    if path.is_dir():
        files = sorted(path.rglob("*.dcm"), key=lambda item: str(item).lower())
        if not files:
            raise ValueError(f"Aucun fichier .dcm trouvé dans : {path}")
        return files

    raise FileNotFoundError(f"Dossier DICOM introuvable : {path}")


def select_ct_series(files: Iterable[Path]) -> list[Path]:
    """Choisit la série CT la plus probable parmi plusieurs séries DICOM.

    La stratégie utilisée est simple et robuste : on groupe les fichiers par
    SeriesInstanceUID et on conserve la série CT la plus longue (plus de coupes).

    Args:
        files: itérable de fichiers .dcm.

    Returns:
        Liste triée des fichiers de la série CT retenue.

    Raises:
        ValueError: si aucune série CT n’est identifiée.
    """
    grouped: dict[str, list[Path]] = {}

    for file_path in files:
        try:
            ds = pydicom.dcmread(str(file_path), stop_before_pixels=True)
        except Exception:
            continue

        modality = str(getattr(ds, "Modality", "")).upper()
        series_uid = str(getattr(ds, "SeriesInstanceUID", "")).strip()
        if modality == "CT" and series_uid:
            grouped.setdefault(series_uid, []).append(file_path)

    if not grouped:
        raise ValueError("Aucune série CT valide n’a été détectée dans les fichiers DICOM.")

    chosen_uid = max(grouped, key=lambda uid: len(grouped[uid]))
    return sorted(grouped[chosen_uid], key=lambda item: str(item).lower())


def load_volume(dicom_input: str | Path) -> sitk.Image:
    """Charge la série DICOM sélectionnée sous forme de volume SimpleITK.

    Cette fonction gère un dossier DICOM ou un fichier .dcm unique. Elle choisit
    automatiquement la série CT la plus complète, puis lit le volume volumique.

    Args:
        dicom_input: dossier DICOM ou fichier .dcm.

    Returns:
        Image 3D SimpleITK chargée depuis la série CT.

    Raises:
        ValueError: si aucune série exploitable n’est trouvée.
    """
    files = collect_dicom_files(dicom_input)
    selected_series = select_ct_series(files)

    reader = sitk.ImageSeriesReader()
    reader.SetFileNames([str(path) for path in selected_series])
    volume = reader.Execute()
    if volume is None or sitk.GetArrayFromImage(volume).size == 0:
        raise ValueError("Le volume DICOM chargé est vide ou invalide.")
    return volume


def debug_dicom_summary(dicom_input: str | Path) -> dict:
    """Fournit un résumé de debug très lisible sur la source DICOM.

    Cette fonction est utile pour confirmer rapidement :
    - si des fichiers .dcm ont bien été trouvés,
    - si le dossier contient une série CT,
    - quel est le nombre de coupes dans la série principale.

    Args:
        dicom_input: dossier DICOM ou fichier .dcm.

    Returns:
        Dictionnaire avec les informations clés de debug.
    """
    files = collect_dicom_files(dicom_input)
    sample = pydicom.dcmread(str(files[0]), stop_before_pixels=True)
    selected = select_ct_series(files)

    summary = {
        "input": str(dicom_input),
        "dcm_count": len(files),
        "modality": getattr(sample, "Modality", "?"),
        "study_description": getattr(sample, "StudyDescription", "?"),
        "series_description": getattr(sample, "SeriesDescription", "?"),
        "selected_series_count": len(selected),
        "selected_series_path": str(selected[0].parent),
    }

    try:
        volume = load_volume(dicom_input)
        arr = sitk.GetArrayFromImage(volume)
        summary["shape"] = tuple(arr.shape)
        summary["spacing"] = tuple(volume.GetSpacing())
        summary["min_max_hu"] = (float(arr.min()), float(arr.max()))
    except Exception as exc:  # pragma: no cover - diagnostic only
        summary["load_error"] = str(exc)

    return summary


def validate_dicom_input(dicom_input: str | Path) -> bool:
    """Valide que l’entrée utilisateur correspond bien à des fichiers DICOM.

    Cette fonction est utilisée par le GUI pour empêcher un traitement sur un
    dossier vide, sur un mauvais format, ou sur un dossier sans fichier .dcm.

    Args:
        dicom_input: entrée utilisateur.

    Returns:
        True si l’entrée contient bien des fichiers DICOM exploitables.
    """
    try:
        files = collect_dicom_files(dicom_input)
        select_ct_series(files)
        return True
    except (FileNotFoundError, ValueError):
        return False
