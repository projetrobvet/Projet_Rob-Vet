"""Simulation d'une caméra de profondeur virtuelle à partir d'un maillage Open3D."""
from dataclasses import dataclass
from typing import Optional

import numpy as np


@dataclass(frozen=True)
class CameraConfig:
    width: int = 640
    height: int = 360
    hfov: float = 87.0
    distance_mm: float = 150.0
    zmin_mm: float = 70.0
    zmax_mm: float = 500.0
    noise_mm: float = 0.5
    surface_tolerance_mm: float = 1.0
    correlated_noise_mm: float = 0.35
    frame_bias_mm: float = 0.3
    bias_mm: float = 0.0
    pixel_jitter: float = 0.15
    pose_translation_mm: float = 0.8
    pose_rotation_deg: float = 0.5
    dropout: float = 0.03
    clustered_dropout: float = 0.01
    hole_size: int = 12
    outliers: float = 0.001
    voxel_mm: float = 2.0
    trials: int = 1
    multistart_count: int = 150
    seed: int = 0
    compute_backend: str = "cpu"


@dataclass(frozen=True)
class CameraROI:
    """Boîte de sélection orientée dans le repère du modèle, distances en mètres."""
    origin: np.ndarray
    basis: np.ndarray
    minimum: np.ndarray
    maximum: np.ndarray
    camera_position: np.ndarray
    camera_up: np.ndarray
    selected_triangles: Optional[np.ndarray] = None


def _require_open3d():
    try:
        import open3d as o3d
    except ImportError as error:
        raise RuntimeError(
            "La simulation caméra/ICP nécessite Open3D. Installez-le avec "
            "`python -m pip install open3d` dans l'environnement du projet."
        ) from error
    return o3d


def valider_configuration(config: CameraConfig):
    if config.width < 2 or config.height < 2:
        raise ValueError("La résolution doit être d'au moins 2 × 2 pixels.")
    if not 0 < config.hfov < 180:
        raise ValueError("Le champ de vision horizontal doit être entre 0 et 180 degrés.")
    if config.zmin_mm <= 0 or config.zmax_mm <= config.zmin_mm:
        raise ValueError("La plage de profondeur doit respecter 0 < minimum < maximum.")
    if not config.zmin_mm <= config.distance_mm <= config.zmax_mm:
        raise ValueError("La distance caméra doit se trouver dans la plage de profondeur.")
    if config.noise_mm < 0 or not 0 <= config.dropout < 1:
        raise ValueError("Le bruit doit être positif et les pixels manquants dans [0, 1).")
    if config.surface_tolerance_mm <= 0 or config.voxel_mm <= 0:
        raise ValueError("La tolérance de surface et la taille de voxel doivent être positives.")
    if (config.correlated_noise_mm < 0 or config.frame_bias_mm < 0
            or config.bias_mm < 0 or config.pixel_jitter < 0
            or config.pose_translation_mm < 0 or config.pose_rotation_deg < 0):
        raise ValueError("Les écarts-types et amplitudes de bruit doivent être positifs ou nuls.")
    if not 0 <= config.clustered_dropout < 1 or config.hole_size < 1:
        raise ValueError("Les trous regroupés doivent être dans [0, 1) et leur taille positive.")
    if not 0 <= config.outliers < 1:
        raise ValueError("La proportion de points aberrants doit être dans [0, 1).")
    if config.trials < 1 or config.multistart_count < 1:
        raise ValueError("Le nombre d'essais et de départs ICP doit être supérieur à zéro.")
    if config.compute_backend not in ("cpu", "gpu"):
        raise ValueError("Le calcul doit utiliser le processeur (cpu) ou le GPU (gpu).")


def random_rotation(rng, max_degrees):
    o3d = _require_open3d()
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    angle = np.radians(rng.uniform(0, max_degrees))
    return o3d.geometry.get_rotation_matrix_from_axis_angle(axis * angle)


def _smooth_random_field(height, width, rng, grid=32):
    """Interpole un bruit basse résolution pour simuler des erreurs de profondeur corrélées."""
    coarse_h = max(2, int(np.ceil(height / grid)))
    coarse_w = max(2, int(np.ceil(width / grid)))
    coarse = rng.normal(size=(coarse_h, coarse_w))
    x_coarse = np.arange(coarse_w)
    x_full = np.linspace(0, coarse_w - 1, width)
    rows = np.stack([np.interp(x_full, x_coarse, row) for row in coarse])
    y_coarse = np.arange(coarse_h)
    y_full = np.linspace(0, coarse_h - 1, height)
    field = np.stack([
        np.interp(y_full, y_coarse, rows[:, col]) for col in range(width)
    ], axis=1)
    return (field - field.mean()) / max(field.std(), 1e-12)


def perturb_camera_pose(model_to_camera, rng, translation_sigma_mm, rotation_sigma_deg):
    """Ajoute une petite erreur de placement à la pose de la caméra virtuelle."""
    o3d = _require_open3d()
    camera_to_model = np.linalg.inv(model_to_camera)
    perturbation = np.eye(4)
    axis = rng.normal(size=3)
    axis /= np.linalg.norm(axis)
    angle = np.radians(rng.normal(0, rotation_sigma_deg))
    perturbation[:3, :3] = o3d.geometry.get_rotation_matrix_from_axis_angle(axis * angle)
    perturbation[:3, 3] = rng.normal(0, translation_sigma_mm * 1e-3, 3)
    return np.linalg.inv(camera_to_model @ perturbation)


def render_depth_scan(mesh, model_to_camera, config, rng):
    """Lance les rayons de la caméra et retourne le nuage simulé en mètres."""
    o3d = _require_open3d()
    transformed_mesh = o3d.geometry.TriangleMesh(mesh)
    transformed_mesh.transform(model_to_camera)
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(transformed_mesh))

    width, height = config.width, config.height
    focal = (width / 2) / np.tan(np.radians(config.hfov / 2))
    cx, cy = (width - 1) / 2, (height - 1) / 2
    u, v = np.meshgrid(np.arange(width), np.arange(height))
    u = u + rng.normal(0, config.pixel_jitter, (height, width))
    v = v + rng.normal(0, config.pixel_jitter, (height, width))
    x, y = (u - cx) / focal, (v - cy) / focal
    rays = np.zeros((height, width, 6), dtype=np.float32)
    rays[..., 3], rays[..., 4], rays[..., 5] = x, y, 1.0
    cast = scene.cast_rays(o3d.core.Tensor(rays))
    hit_depth = cast["t_hit"].numpy()
    hit = np.isfinite(hit_depth)
    depth = np.where(hit, hit_depth, 0.0).astype(np.float64)
    normals = cast["primitive_normals"].numpy().astype(np.float64)

    directions = np.stack((x, y, np.ones_like(x)), axis=-1)
    directions /= np.linalg.norm(directions, axis=-1, keepdims=True)
    incidence = np.nan_to_num(np.abs(np.sum(directions * normals, axis=-1)))
    valid = hit & (depth >= config.zmin_mm * 1e-3) & (depth <= config.zmax_mm * 1e-3)

    range_factor = (depth / (config.distance_mm * 1e-3)) ** 2
    sigma = config.noise_mm * 1e-3 * range_factor
    sigma /= np.maximum(incidence, 0.2)
    correlated = _smooth_random_field(height, width, rng)
    depth += (
        rng.normal(0.0, 1.0, depth.shape) * sigma
        + correlated * config.correlated_noise_mm * 1e-3 * range_factor
        + rng.normal(0.0, config.frame_bias_mm * 1e-3)
        + config.bias_mm * 1e-3
    )

    dropout_probability = np.clip(
        config.dropout + 0.15 * (1.0 - incidence) ** 2, 0.0, 0.95
    )
    valid &= rng.random(depth.shape) >= dropout_probability
    hole_h = max(1, int(np.ceil(height / config.hole_size)))
    hole_w = max(1, int(np.ceil(width / config.hole_size)))
    holes = rng.random((hole_h, hole_w)) < config.clustered_dropout
    clustered_holes = np.repeat(
        np.repeat(holes, config.hole_size, axis=0),
        config.hole_size,
        axis=1,
    )[:height, :width]
    valid &= ~clustered_holes
    valid &= (depth >= config.zmin_mm * 1e-3) & (depth <= config.zmax_mm * 1e-3)

    outlier_count = int(config.outliers * np.count_nonzero(valid))
    if outlier_count:
        indices = rng.choice(np.flatnonzero(valid), outlier_count, replace=False)
        depth.ravel()[indices] += rng.choice([-1.0, 1.0], outlier_count) * (
            rng.uniform(3.0, 15.0, outlier_count) * 1e-3
        )

    valid &= (depth >= config.zmin_mm * 1e-3) & (depth <= config.zmax_mm * 1e-3)
    camera_points = np.stack((
        x[valid] * depth[valid],
        y[valid] * depth[valid],
        depth[valid],
    ), axis=1)
    scan = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(camera_points))
    return scan, int(np.count_nonzero(hit)), int(np.count_nonzero(valid))


def camera_pose_from_selection(roi: CameraROI, target, distance):
    """Oriente la caméra virtuelle vers le centre de la zone sélectionnée."""
    forward = np.asarray(target, dtype=float) - roi.camera_position
    forward_length = np.linalg.norm(forward)
    if forward_length < 1e-8:
        raise ValueError("La direction de la caméra est indéfinie pour cette sélection.")
    forward /= forward_length
    right = np.cross(forward, roi.camera_up)
    right_length = np.linalg.norm(right)
    if right_length < 1e-8:
        raise ValueError(
            "La direction de vue est singulière. Réorientez le modèle et sélectionnez à nouveau."
        )
    right /= right_length
    up = np.cross(right, forward)
    camera_to_model = np.eye(4)
    camera_to_model[:3, :3] = np.column_stack((right, -up, forward))
    camera_to_model[:3, 3] = target - forward * distance
    return np.linalg.inv(camera_to_model)


def points_dans_roi(points, roi: CameraROI):
    """Renvoie le masque des points inclus dans la boîte orientée."""
    local_points = (np.asarray(points) - roi.origin) @ roi.basis
    return np.all(
        (local_points >= roi.minimum) & (local_points <= roi.maximum),
        axis=1,
    )


def simuler_scan(mesh, center, config: CameraConfig, rng, roi=None):
    """Génère une pose caméra et le scan correspondant pour un essai."""
    valider_configuration(config)
    if roi is not None:
        center = roi.origin + np.array([
            (roi.minimum[0] + roi.maximum[0]) / 2,
            (roi.minimum[1] + roi.maximum[1]) / 2,
            (roi.minimum[2] + roi.maximum[2]) / 2,
        ]) @ roi.basis.T
        model_to_camera = camera_pose_from_selection(
            roi, center, config.distance_mm * 1e-3
        )
    else:
        rotation = random_rotation(rng, 180.0)
        model_to_camera = np.eye(4)
        model_to_camera[:3, :3] = rotation
        model_to_camera[:3, 3] = (
            np.array([0.0, 0.0, config.distance_mm * 1e-3]) - rotation @ center
        )
    model_to_camera = perturb_camera_pose(
        model_to_camera,
        rng,
        config.pose_translation_mm,
        config.pose_rotation_deg,
    )
    scan, n_hits, n_valid = render_depth_scan(mesh, model_to_camera, config, rng)
    if len(scan.points) < 30:
        raise ValueError(
            f"La caméra simulée n'a produit que {len(scan.points)} points. "
            "Vérifiez la distance et la résolution, ou augmentez la taille du modèle."
        )
    return scan, model_to_camera, n_hits, n_valid
