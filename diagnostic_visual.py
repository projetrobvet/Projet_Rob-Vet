"""Création de vues visuelles pour contrôler la cohérence DICOM -> masque -> STL."""

from __future__ import annotations

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import SimpleITK as sitk
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import trimesh


def _window_ct(array: np.ndarray) -> np.ndarray:
    windowed = np.clip(array, -300.0, 1200.0)
    return (windowed + 300.0) / 1500.0


def create_diagnostic_views(
    volume: sitk.Image,
    mask: np.ndarray,
    stl_path: str | os.PathLike,
    output_dir: str | os.PathLike,
    source_label: str,
) -> list[Path]:
    """Enregistre trois images de contrôle pour une conversion."""
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    array = sitk.GetArrayFromImage(volume)
    if array.ndim != 3 or not np.any(array):
        raise ValueError("Le volume de diagnostic doit être 3D et non vide.")
    if mask.shape != array.shape:
        raise ValueError(f"Le masque {mask.shape} ne correspond pas au volume {array.shape}.")

    z, y, x = (size // 2 for size in array.shape)
    spacing = volume.GetSpacing()
    size = volume.GetSize()
    extent_x = (0, size[0] * spacing[0])
    extent_y = (size[1] * spacing[1], 0)

    volume_path = output / "01_volume_dicom.png"
    figure, axes = plt.subplots(1, 3, figsize=(15, 5), constrained_layout=True)
    axes[0].imshow(_window_ct(array[z]), cmap="gray", extent=(*extent_x, *extent_y))
    axes[0].set_title(f"Axial - coupe {z + 1}/{array.shape[0]}")
    axes[1].imshow(_window_ct(array[:, y, :]), cmap="gray", aspect="auto")
    axes[1].set_title("Vue sagittale")
    axes[2].imshow(_window_ct(array[:, :, x]), cmap="gray", aspect="auto")
    axes[2].set_title("Vue coronale")
    for axis in axes:
        axis.set_xlabel("Position voxel / mm")
        axis.set_ylabel("Position voxel / mm")
    figure.suptitle(f"01 - Volume DICOM reconstruit\n{source_label}")
    figure.savefig(volume_path, dpi=140)
    plt.close(figure)

    overlay_path = output / "02_masque_et_tags.png"
    figure, axis = plt.subplots(figsize=(8, 7), constrained_layout=True)
    axis.imshow(_window_ct(array[z]), cmap="gray", extent=(*extent_x, *extent_y))
    overlay = np.ma.masked_where(mask[z] == 0, mask[z])
    axis.imshow(overlay, cmap="autumn", alpha=0.42, extent=(*extent_x, *extent_y))
    tags = (
        f"Source: {source_label}\n"
        f"Volume: {array.shape[2]} x {array.shape[1]} x {array.shape[0]} voxels\n"
        f"Spacing: {spacing[0]:.3f} x {spacing[1]:.3f} x {spacing[2]:.3f} mm\n"
        f"Voxels masque: {int(np.count_nonzero(mask)):,}\n"
        f"Direction: {tuple(round(value, 3) for value in volume.GetDirection())}"
    )
    axis.text(
        0.01,
        0.01,
        tags,
        transform=axis.transAxes,
        color="white",
        fontsize=8,
        va="bottom",
        bbox={"facecolor": "black", "alpha": 0.72, "pad": 5},
    )
    axis.set_title("02 - Coupe DICOM avec masque et tags géométriques")
    axis.set_xlabel("X (mm)")
    axis.set_ylabel("Y (mm)")
    figure.savefig(overlay_path, dpi=140)
    plt.close(figure)

    preview_path = output / "03_stl_apercu.png"
    mesh = trimesh.load(str(stl_path), force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or mesh.faces.size == 0:
        raise ValueError("Le STL de diagnostic est vide ou invalide.")
    vertices = mesh.vertices
    faces = mesh.faces
    if len(faces) > 30000:
        faces = faces[np.linspace(0, len(faces) - 1, 30000, dtype=int)]
    figure = plt.figure(figsize=(9, 7), constrained_layout=True)
    axis = figure.add_subplot(111, projection="3d")
    axis.add_collection3d(Poly3DCollection(vertices[faces], alpha=0.75, linewidths=0.08))
    axis.auto_scale_xyz(vertices[:, 0], vertices[:, 1], vertices[:, 2])
    axis.set_title(f"03 - Aperçu STL\n{len(mesh.vertices):,} sommets / {len(mesh.faces):,} triangles")
    axis.set_xlabel("X")
    axis.set_ylabel("Y")
    axis.set_zlabel("Z")
    figure.savefig(preview_path, dpi=140)
    plt.close(figure)

    return [volume_path, overlay_path, preview_path]


def open_diagnostic_folder(output_dir: str | os.PathLike) -> bool:
    """Ouvre le dossier des vues de diagnostic dans l'explorateur Windows."""
    try:
        os.startfile(str(Path(output_dir).resolve()))
        return True
    except (AttributeError, OSError):
        return False
