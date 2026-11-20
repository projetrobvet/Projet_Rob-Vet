"""Lecture des archives de profondeur enregistrées avec la L515."""

import numpy as np


_PARAMETRES_CALIBRATION = ("width", "height", "fx", "fy", "cx", "cy")


def lire_capture_l515(chemin):
    """Charge une capture NPZ et sa calibration, sans charger d'objets pickle."""
    try:
        with np.load(chemin, allow_pickle=False) as archive:
            if "depth_mm" not in archive:
                raise ValueError("L'archive ne contient pas la matrice depth_mm.")
            absents = [key for key in _PARAMETRES_CALIBRATION if key not in archive]
            if absents:
                raise ValueError(
                    "Calibration L515 absente : " + ", ".join(absents) + "."
                )
            depth = np.asarray(archive["depth_mm"], dtype=np.float32)
            calibration = {
                "width": int(archive["width"]),
                "height": int(archive["height"]),
                "fx": float(archive["fx"]),
                "fy": float(archive["fy"]),
                "cx": float(archive["cx"]),
                "cy": float(archive["cy"]),
            }
    except (OSError, EOFError) as error:
        raise ValueError(f"Impossible de lire la capture L515 : {error}") from error

    if depth.ndim != 2 or not depth.size:
        raise ValueError("La capture L515 doit contenir une image depth_mm 2D non vide.")
    if (calibration["height"], calibration["width"]) != depth.shape:
        raise ValueError("La calibration ne correspond pas à la résolution de profondeur.")
    if (
        not np.isfinite(
            [calibration["fx"], calibration["fy"], calibration["cx"], calibration["cy"]]
        ).all()
        or calibration["fx"] <= 0
        or calibration["fy"] <= 0
    ):
        raise ValueError("Les paramètres intrinsèques de la capture L515 sont invalides.")
    return depth.copy(), calibration
