#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scan_l515.py - Scan 3D d'un objet avec une Intel RealSense L515 -> .ply propre
(version avec interface amelioree : remplace RealSense Viewer pour ce besoin)

INSTALLATION (Windows, Python 3.11 dans un venv)
    pip install numpy opencv-python open3d
    pip install pyrealsense2==2.54.2.5684      # derniere version a gerer la L515
    Camera en USB 3 obligatoire pour 1024x768. Fermer RealSense Viewer avant.

UTILISATION
    python scan_l515.py --out scan_tasse                # capture + fusion
    python scan_l515.py --out scan_tasse --loop         # tour complet (fermeture de boucle)
    python scan_l515.py --out scan_tasse --merge-only   # refusionner sans camera (ex. WSL)
    python scan_l515.py --out scan_tasse --delay 3      # minuteur de 3 s avant chaque capture

INTERFACE
    Gauche : image couleur | Droite : carte de profondeur (rouge = loin).
    Les zones assombries sont ignorees (hors ROI ou hors near/far).
    Barre du bas : boutons cliquables. Bandeau du bas : miniatures des vues prises.

    SOURIS
      glisser sur une image   definir la ROI (zone de recadrage)
      clic droit              effacer la ROI
      survol                  affiche la distance en cm sous le curseur

    CLAVIER
      ESPACE  capturer une vue (annule le compte a rebours s'il est en cours)
      u       annuler la derniere vue
      m       fusionner toutes les vues -> <out>/objet_final.ply
      v       voir le modele fusionne en 3D
      d       droite : masque seul (ce qui sera vraiment capture) / profondeur complete
      c       effacer la ROI
      t       minuteur 0 / 3 / 5 s avant capture
      1-4     preset L515 : 1 court / 2 faible lumiere / 3 sans lumiere / 4 longue portee
      q / ESC quitter
    Curseurs "near cm" / "far cm" : ne garde que les points entre ces distances.

CONSEILS
    - Objet a 40-70 cm (l'indicateur vert/orange/rouge te le dit), matiere mate,
      pas de soleil direct (infrarouge).
    - 12 a 18 vues, 20-30 deg entre deux vues, au moins 30 % de recouvrement.
    - Prends les vues dans l'ordre du tour : la fusion enchaine les vues une a une.
"""
import argparse
import glob
import math
import os
import sys
import time
import warnings

import cv2
import numpy as np
import open3d as o3d
import pyrealsense2 as rs

reg = o3d.pipelines.registration
WIN = "Scan L515"
FONT = cv2.FONT_HERSHEY_SIMPLEX

# Geometrie de l'interface
PW, PH = 640, 480          # taille d'un panneau (4:3, comme la L515)
HEAD, BAR, THUMB_H = 52, 52, 96
CW = PW * 2
CH = HEAD + PH + BAR + THUMB_H
TARGET_VIEWS = 15

# (depth_w, depth_h, color_w, color_h) : on essaie du meilleur au plus faible
MODES = [
    (1024, 768, 1280, 720),
    (640, 480, 960, 540),
    (320, 240, 640, 480),
]

PRESETS = {
    ord("1"): ("Court (short range)", "short_range"),
    ord("2"): ("Faible lumiere", "low_ambient"),
    ord("3"): ("Sans lumiere", "no_ambient"),
    ord("4"): ("Longue portee", "max_range"),
}


# --------------------------------------------------------------------------
# Camera
# --------------------------------------------------------------------------
def set_preset(sensor, attr):
    try:
        val = getattr(rs.l500_visual_preset, attr)
        sensor.set_option(rs.option.visual_preset, float(int(val)))
        return True
    except Exception as e:  # noqa
        print(f"(preset {attr} non applique : {e})")
        return False


def start_camera(fps, use_preset=True):
    if len(rs.context().query_devices()) == 0:
        sys.exit("Aucune camera RealSense detectee (cable, port USB 3, Viewer ferme ?).")

    for dw, dh, cw, ch in MODES:
        pipe = rs.pipeline()
        cfg = rs.config()
        cfg.enable_stream(rs.stream.depth, dw, dh, rs.format.z16, fps)
        cfg.enable_stream(rs.stream.color, cw, ch, rs.format.rgb8, fps)
        try:
            profile = pipe.start(cfg)
        except RuntimeError as e:
            print(f"Mode depth {dw}x{dh} indisponible : {e}")
            continue

        dev = profile.get_device()
        usb = "?"
        if dev.supports(rs.camera_info.usb_type_descriptor):
            usb = dev.get_info(rs.camera_info.usb_type_descriptor)
        info = f"{dev.get_info(rs.camera_info.name)} | USB {usb} | depth {dw}x{dh}"
        print("Camera : " + info)
        if dw < 1024:
            print("ATTENTION : resolution reduite (cable/port USB 2 ?). La qualite sera moindre.")
            info += "  [RESOLUTION REDUITE : USB 2 ?]"

        sensor = dev.first_depth_sensor()
        ds = sensor.get_depth_scale()
        preset = "defaut"
        if use_preset and set_preset(sensor, "short_range"):
            preset = PRESETS[ord("1")][0]

        for _ in range(30):  # chauffe / auto-exposition
            pipe.wait_for_frames()
        return pipe, ds, sensor, info, preset

    sys.exit("Impossible de demarrer la camera dans aucun mode.")


def temporal_median(depths, min_ratio=0.5):
    """Mediane par pixel sur N images (ignore les zeros), tres efficace contre le bruit."""
    st = np.stack(depths).astype(np.float32)
    st[st == 0] = np.nan
    cnt = np.sum(~np.isnan(st), axis=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        med = np.nanmedian(st, axis=0)
    med[cnt < len(depths) * min_ratio] = 0
    return np.nan_to_num(med).astype(np.uint16)


def acquire(pipe, align, n):
    depths, color, intr = [], None, None
    while len(depths) < n:
        fs = align.process(pipe.wait_for_frames())
        d, c = fs.get_depth_frame(), fs.get_color_frame()
        if not d or not c:
            continue
        depths.append(np.asanyarray(d.get_data()).copy())
        color = np.asanyarray(c.get_data()).copy()  # RGB
        i = d.profile.as_video_stream_profile().intrinsics
        intr = o3d.camera.PinholeCameraIntrinsic(i.width, i.height, i.fx, i.fy, i.ppx, i.ppy)
    return temporal_median(depths), color, intr


# --------------------------------------------------------------------------
# Traitement d'une vue
# --------------------------------------------------------------------------
def make_mask(depth, roi, near_cm, far_cm, ds):
    mask = np.zeros(depth.shape, bool)
    if roi is None:
        mask[:] = True
    else:
        x, y, w, h = roi
        mask[y:y + h, x:x + w] = True
    near = near_cm / 100.0 / ds
    far = far_cm / 100.0 / ds
    return mask & (depth > 0) & (depth >= near) & (depth <= far)


def remove_flying_pixels(depth, ds, thresh_mm):
    """Supprime les 'pixels volants' aux bords d'objets (artefact typique du LiDAR)."""
    t = thresh_mm / 1000.0 / ds
    k = np.ones((3, 3), np.uint8)
    tmp = depth.copy()
    tmp[depth == 0] = 65535
    dmax = cv2.dilate(depth, k)
    dmin = cv2.erode(tmp, k)
    bad = (dmax.astype(np.int32) - dmin.astype(np.int32)) > t
    out = depth.copy()
    out[bad] = 0
    return out


def clean_cloud(pcd, args):
    if len(pcd.points) == 0:
        return None
    pcd = pcd.voxel_down_sample(args.voxel)

    # Retire le plan dominant (table) s'il represente une grosse partie des points
    if not args.keep_table and len(pcd.points) > 500:
        _, inl = pcd.segment_plane(distance_threshold=0.004, ransac_n=3, num_iterations=800)
        if len(inl) > 0.3 * len(pcd.points):
            pcd = pcd.select_by_index(inl, invert=True)
    if len(pcd.points) < 200:
        return None

    pcd, _ = pcd.remove_statistical_outlier(nb_neighbors=30, std_ratio=2.0)

    # Garde le plus gros amas de points (l'objet), retire les ilots parasites
    labels = np.array(pcd.cluster_dbscan(eps=max(args.voxel * 5, 0.004), min_points=15))
    if labels.size and labels.max() >= 0:
        biggest = np.argmax(np.bincount(labels[labels >= 0]))
        pcd = pcd.select_by_index(np.where(labels == biggest)[0])

    pcd.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=args.voxel * 5, max_nn=30))
    pcd.orient_normals_towards_camera_location(np.zeros(3))
    return pcd


def build_view(depth, color, intr, ds, mask, far_cm, args):
    depth = remove_flying_pixels(depth, ds, args.flying)
    depth[~mask] = 0
    rgbd = o3d.geometry.RGBDImage.create_from_color_and_depth(
        o3d.geometry.Image(np.ascontiguousarray(color)),
        o3d.geometry.Image(np.ascontiguousarray(depth)),
        depth_scale=1.0 / ds,
        depth_trunc=far_cm / 100.0 + 0.01,
        convert_rgb_to_intensity=False,
    )
    pcd = o3d.geometry.PointCloud.create_from_rgbd_image(rgbd, intr)
    return clean_cloud(pcd, args)


def view_files(out):
    return sorted(glob.glob(os.path.join(out, "vue_*.ply")))


# --------------------------------------------------------------------------
# Recalage multi-vues + fusion
# --------------------------------------------------------------------------
def multiscale_icp(src, tgt, init):
    T = init
    for v, it in [(0.008, 50), (0.004, 40), (0.002, 30)]:
        s, t = src.voxel_down_sample(v), tgt.voxel_down_sample(v)
        T = reg.registration_icp(
            s, t, v * 2.0, T,
            reg.TransformationEstimationPointToPlane(),
            reg.ICPConvergenceCriteria(max_iteration=it),
        ).transformation
    return T


def pairwise(src, tgt):
    """Transformation src -> tgt : essaie identite et RANSAC/FPFH, garde la meilleure."""
    v = 0.006
    s, t = src.voxel_down_sample(v), tgt.voxel_down_sample(v)
    cands = [np.eye(4)]
    try:
        fp = o3d.geometry.KDTreeSearchParamHybrid(radius=v * 5, max_nn=100)
        fs = reg.compute_fpfh_feature(s, fp)
        ft = reg.compute_fpfh_feature(t, fp)
        r = reg.registration_ransac_based_on_feature_matching(
            s, t, fs, ft, True, v * 1.5,
            reg.TransformationEstimationPointToPoint(False), 3,
            [reg.CorrespondenceCheckerBasedOnEdgeLength(0.9),
             reg.CorrespondenceCheckerBasedOnDistance(v * 1.5)],
            reg.RANSACConvergenceCriteria(100000, 0.999),
        )
        cands.append(r.transformation)
    except Exception as e:  # noqa
        print(f"  (RANSAC ignore : {e})")

    sd, td = src.voxel_down_sample(0.003), tgt.voxel_down_sample(0.003)
    best_T, best_fit = None, -1.0
    for init in cands:
        T = multiscale_icp(src, tgt, init)
        fit = reg.evaluate_registration(sd, td, 0.003, T).fitness
        if fit > best_fit:
            best_T, best_fit = T, fit
    info = reg.get_information_matrix_from_point_clouds(sd, td, 0.006, best_T)
    return best_T, info, best_fit


def fuse(files, args):
    """Fusionne les vues. Retourne un court message de resultat (affiche dans l'interface)."""
    if not files:
        print("Aucune vue a fusionner.")
        return "Aucune vue a fusionner"
    pcds = [o3d.io.read_point_cloud(f) for f in files]
    n = len(pcds)
    print(f"Fusion de {n} vues...")
    weak = 0

    if n > 1:
        pg = reg.PoseGraph()
        odometry = np.identity(4)
        pg.nodes.append(reg.PoseGraphNode(odometry))
        for i in range(n - 1):
            T, info, fit = pairwise(pcds[i], pcds[i + 1])
            flag = ""
            if fit < 0.3:
                flag = "  <-- FAIBLE : vues trop eloignees ou fond parasite ?"
                weak += 1
            print(f"  vue {i} -> {i + 1} : recouvrement {fit:.0%}{flag}")
            odometry = T @ odometry
            pg.nodes.append(reg.PoseGraphNode(np.linalg.inv(odometry)))
            pg.edges.append(reg.PoseGraphEdge(i, i + 1, T, info, uncertain=False))

        if args.loop and n > 2:  # fermeture de boucle : derniere vue ~ premiere vue
            T, info, fit = pairwise(pcds[0], pcds[n - 1])
            print(f"  fermeture de boucle 0 -> {n - 1} : recouvrement {fit:.0%}")
            pg.edges.append(reg.PoseGraphEdge(0, n - 1, T, info, uncertain=True))

        reg.global_optimization(
            pg,
            reg.GlobalOptimizationLevenbergMarquardt(),
            reg.GlobalOptimizationConvergenceCriteria(),
            reg.GlobalOptimizationOption(max_correspondence_distance=0.008,
                                         edge_prune_threshold=0.25, reference_node=0),
        )
        for p, node in zip(pcds, pg.nodes):
            p.transform(node.pose)

    merged = o3d.geometry.PointCloud()
    for p in pcds:
        merged += p
    merged = merged.voxel_down_sample(args.voxel)
    merged, _ = merged.remove_statistical_outlier(nb_neighbors=30, std_ratio=2.0)
    merged.normalize_normals()

    out_path = os.path.join(args.out, "objet_final.ply")
    o3d.io.write_point_cloud(out_path, merged, write_ascii=False)
    ext = merged.get_axis_aligned_bounding_box().get_extent() * 100
    msg = (f"{out_path} | {len(merged.points)} points | "
           f"boite {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} cm")
    print("OK : " + msg)
    short = f"Fusion OK : {len(merged.points)} pts, boite {ext[0]:.0f}x{ext[1]:.0f}x{ext[2]:.0f} cm"
    if weak:
        short += f" ({weak} paire(s) faible(s), voir console)"
    return short


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------
def put(img, text, org, color=(255, 255, 255), scale=0.55, thick=1, bg=False):
    """Texte ; bg=True dessine un fond noir derriere (lisible sur une image)."""
    x, y = org
    if bg:
        (tw, th), base = cv2.getTextSize(text, FONT, scale, thick)
        cv2.rectangle(img, (x - 3, y - th - 4), (x + tw + 3, y + base + 2), (0, 0, 0), -1)
    cv2.putText(img, text, (x, y), FONT, scale, color, thick, cv2.LINE_AA)


def new_state(args):
    return {
        "out": args.out, "roi": None, "drag0": None, "drag1": None, "dp": 0,
        "mouse": (-1, -1), "pending": [], "buttons": [],
        "status": "Pret. Cadre l'objet, regle near/far, puis ESPACE.",
        "banner": "", "job": None, "job_at": 0.0, "job_running": False,
        "delay": args.delay, "only_mask": False, "quit": False,
        "thumbs": [], "nviews": 0, "preset": "defaut", "cam_info": "", "fps": 0.0,
    }


def refresh_thumbs(S):
    files = view_files(S["out"])
    S["nviews"] = len(files)
    th = []
    for i, f in enumerate(files):
        img = cv2.imread(f.replace(".ply", ".png"))
        if img is None:
            img = np.full((90, 120, 3), 60, np.uint8)
        else:
            img = cv2.resize(img, (120, 90), interpolation=cv2.INTER_AREA)
        put(img, str(i), (5, 16), (0, 255, 255), 0.5, bg=True)
        th.append(img)
    S["thumbs"] = th


def on_mouse(event, x, y, flags, S):
    S["mouse"] = (x, y)
    if event == cv2.EVENT_LBUTTONDOWN:
        for b in S["buttons"]:
            bx, by, bw, bh = b["rect"]
            if bx <= x < bx + bw and by <= y < by + bh:
                S["pending"].append(b["action"])
                return
        if HEAD <= y < HEAD + PH and 0 <= x < CW:
            S["dp"] = 0 if x < PW else 1
            p = (int(np.clip(x - S["dp"] * PW, 0, PW - 1)), int(np.clip(y - HEAD, 0, PH - 1)))
            S["drag0"], S["drag1"] = p, p
    elif event == cv2.EVENT_MOUSEMOVE:
        if S["drag0"] is not None and (flags & cv2.EVENT_FLAG_LBUTTON):
            S["drag1"] = (int(np.clip(x - S["dp"] * PW, 0, PW - 1)),
                          int(np.clip(y - HEAD, 0, PH - 1)))
    elif event == cv2.EVENT_LBUTTONUP:
        if S["drag0"] is not None:
            (x0, y0), (x1, y1) = S["drag0"], S["drag1"]
            xa, xb, ya, yb = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
            if xb - xa > 10 and yb - ya > 10:
                S["roi"] = (xa, ya, xb - xa, yb - ya)
                S["status"] = "ROI definie (clic droit ou 'c' pour l'effacer)."
            S["drag0"] = S["drag1"] = None
    elif event == cv2.EVENT_RBUTTONDOWN:
        S["roi"] = None
        S["status"] = "ROI effacee."


def roi_depth(S, sx, sy):
    if S["roi"] is None:
        return None
    x, y, w, h = S["roi"]
    return int(x * sx), int(y * sy), max(1, int(w * sx)), max(1, int(h * sy))


def distance_info(depth, mask, ds):
    n = int(mask.sum())
    if n < 200:
        return n, None
    return n, float(np.median(depth[mask])) * ds * 100.0


def render(S, color_bgr, depth, mask, ds, far):
    sx, sy = depth.shape[1] / PW, depth.shape[0] / PH
    canvas = np.full((CH, CW, 3), 30, np.uint8)

    # --- panneaux image ---------------------------------------------------
    mp = cv2.resize(mask.astype(np.uint8), (PW, PH), interpolation=cv2.INTER_NEAREST).astype(bool)
    left = cv2.resize(color_bgr, (PW, PH), interpolation=cv2.INTER_AREA)
    a = 255.0 / max(far / 100.0 / ds, 1.0)
    dc = cv2.applyColorMap(cv2.convertScaleAbs(depth, alpha=a), cv2.COLORMAP_JET)
    dc[depth == 0] = 0
    right = cv2.resize(dc, (PW, PH), interpolation=cv2.INTER_NEAREST)
    m3 = mp[..., None]
    left = np.where(m3, left, left // 4).astype(np.uint8)
    dim = np.zeros_like(right) if S["only_mask"] else right // 4
    right = np.where(m3, right, dim).astype(np.uint8)

    for panel in (left, right):
        if S["roi"] is not None:
            x, y, w, h = S["roi"]
            cv2.rectangle(panel, (x, y), (x + w, y + h), (0, 255, 0), 2)
        if S["drag0"] is not None:
            cv2.rectangle(panel, S["drag0"], S["drag1"], (0, 255, 255), 1)

    put(left, "Couleur", (10, 22), bg=True)
    put(right, "Masque seul" if S["only_mask"] else "Profondeur (rouge = loin)", (10, 22), bg=True)

    # --- survol : distance sous le curseur ---------------------------------
    mx, my = S["mouse"]
    if HEAD <= my < HEAD + PH and 0 <= mx < CW:
        px, py = mx % PW, my - HEAD
        ix = int(np.clip(px * sx, 0, depth.shape[1] - 1))
        iy = int(np.clip(py * sy, 0, depth.shape[0] - 1))
        patch = depth[max(0, iy - 3):iy + 4, max(0, ix - 3):ix + 4]
        nz = patch[patch > 0]
        txt = f"{np.median(nz) * ds * 100:.1f} cm" if nz.size else "pas de mesure"
        for panel in (left, right):
            cv2.drawMarker(panel, (px, py), (255, 255, 255), cv2.MARKER_CROSS, 14, 1)
            put(panel, txt, (min(px + 10, PW - 140), max(py - 10, 40)), (255, 255, 255), 0.55, bg=True)

    # --- indicateur de distance de l'objet ---------------------------------
    n_valid, dist = distance_info(depth, mask, ds)
    cv2.rectangle(left, (0, PH - 32), (PW, PH), (0, 0, 0), -1)
    if dist is None:
        put(left, "Aucun objet dans la zone (regle near/far/ROI)", (10, PH - 10), (60, 60, 255))
    else:
        if 40 <= dist <= 70:
            col, tip = (80, 200, 80), "OK"
        elif dist < 30:
            col, tip = (60, 60, 255), "TROP PRES"
        elif dist > 90:
            col, tip = (60, 60, 255), "TROP LOIN"
        else:
            col, tip = (0, 165, 255), "limite (ideal 40-70 cm)"
        put(left, f"Objet a {dist:.0f} cm - {tip}   |   {n_valid // 1000}k points valides",
            (10, PH - 10), col)

    canvas[HEAD:HEAD + PH, :PW] = left
    canvas[HEAD:HEAD + PH, PW:] = right
    cv2.line(canvas, (PW, HEAD), (PW, HEAD + PH), (30, 30, 30), 2)

    # --- en-tete -----------------------------------------------------------
    cv2.rectangle(canvas, (0, 0), (CW, HEAD), (45, 45, 45), -1)
    put(canvas, f"{S['cam_info']} | preset: {S['preset']} | {S['fps']:.0f} fps", (10, 20), (220, 220, 220), 0.5)
    put(canvas, S["status"], (10, 42), (0, 255, 255), 0.55)
    n = S["nviews"]
    put(canvas, f"Vues : {n}  (12-18 conseillees)", (CW - 330, 20), (255, 255, 255), 0.5)
    cv2.rectangle(canvas, (CW - 330, 30), (CW - 10, 44), (90, 90, 90), 1)
    fill = int(320 * min(n / float(TARGET_VIEWS), 1.0))
    if fill > 0:
        cv2.rectangle(canvas, (CW - 330, 30), (CW - 330 + fill, 44),
                      (80, 200, 80) if n >= 12 else (0, 165, 255), -1)

    # --- boutons -----------------------------------------------------------
    specs = [
        ("Capturer (Esp)", "capture"), ("Annuler (u)", "undo"), ("Fusionner (m)", "merge"),
        ("Voir 3D (v)", "view"), ("Masque seul (d)", "mask"), ("Effacer ROI (c)", "roi_clear"),
        (f"Minuteur {S['delay']}s (t)", "timer"), ("Quitter (q)", "quit"),
    ]
    gap = 8
    bw = (CW - gap * (len(specs) + 1)) // len(specs)
    by, bh = HEAD + PH + 6, BAR - 12
    S["buttons"] = []
    for i, (label, action) in enumerate(specs):
        bx = gap + i * (bw + gap)
        hover = bx <= mx < bx + bw and by <= my < by + bh
        base = (40, 140, 40) if action == "capture" else (70, 70, 70)
        if action == "quit":
            base = (60, 60, 140)
        c = tuple(min(255, v + 30) for v in base) if hover else base
        cv2.rectangle(canvas, (bx, by), (bx + bw, by + bh), c, -1)
        cv2.rectangle(canvas, (bx, by), (bx + bw, by + bh), (120, 120, 120), 1)
        (tw, th), _ = cv2.getTextSize(label, FONT, 0.45, 1)
        put(canvas, label, (bx + (bw - tw) // 2, by + (bh + th) // 2), (255, 255, 255), 0.45)
        S["buttons"].append({"rect": (bx, by, bw, bh), "action": action})

    # --- miniatures --------------------------------------------------------
    y0 = HEAD + PH + BAR
    cv2.rectangle(canvas, (0, y0), (CW, CH), (38, 38, 38), -1)
    if not S["thumbs"]:
        put(canvas, "Aucune vue pour l'instant : appuie sur ESPACE pour capturer.",
            (10, y0 + 54), (180, 180, 180), 0.55)
    for k, im in enumerate(S["thumbs"][-10:]):
        x = 4 + k * 128
        canvas[y0 + 3:y0 + 93, x:x + 120] = im

    # --- bandeau central (capture / fusion / compte a rebours) -------------
    if S["banner"]:
        cy = HEAD + PH // 2
        cv2.rectangle(canvas, (0, cy - 32), (CW, cy + 32), (0, 0, 0), -1)
        (tw, th), _ = cv2.getTextSize(S["banner"], FONT, 0.95, 2)
        put(canvas, S["banner"], ((CW - tw) // 2, cy + th // 2), (0, 255, 255), 0.95, 2)
    return canvas


def do_capture(S, pipe, align, ds, near, far, args):
    dpt, col, intr = acquire(pipe, align, args.frames)
    sx, sy = dpt.shape[1] / PW, dpt.shape[0] / PH
    m = make_mask(dpt, roi_depth(S, sx, sy), near, far, ds)
    pcd = build_view(dpt, col, intr, ds, m, far, args)
    if pcd is None or len(pcd.points) < 500:
        S["status"] = "Capture vide : ajuste ROI / near / far puis recommence."
        print(S["status"])
        return
    idx = len(view_files(args.out))
    path = os.path.join(args.out, f"vue_{idx:02d}.ply")
    o3d.io.write_point_cloud(path, pcd, write_ascii=False)
    cv2.imwrite(path.replace(".ply", ".png"), cv2.cvtColor(col, cv2.COLOR_RGB2BGR))
    refresh_thumbs(S)
    S["status"] = f"vue_{idx:02d} enregistree : {len(pcd.points)} pts ({S['nviews']} vue(s) au total)"
    print(S["status"])


def handle_action(S, act, sensor):
    if act == "quit":
        S["quit"] = True
    elif act == "capture":
        if S["job"] == "capture" and not S["job_running"]:
            S["job"] = None
            S["banner"] = ""
            S["status"] = "Capture annulee."
        elif S["job"] is None:
            S["job"], S["job_at"] = "capture", time.time() + S["delay"]
    elif act == "merge":
        if S["job"] is None:
            S["job"], S["job_at"] = "merge", time.time()
    elif act == "undo":
        files = view_files(S["out"])
        if files:
            os.remove(files[-1])
            png = files[-1].replace(".ply", ".png")
            if os.path.exists(png):
                os.remove(png)
            refresh_thumbs(S)
            S["status"] = f"Derniere vue supprimee. {S['nviews']} vue(s)."
    elif act == "view":
        path = os.path.join(S["out"], "objet_final.ply")
        if os.path.exists(path):
            S["status"] = "Fenetre 3D ouverte (ferme-la pour revenir)."
            o3d.visualization.draw_geometries([o3d.io.read_point_cloud(path)],
                                              window_name="Modele fusionne")
            S["status"] = "Retour a la capture."
        else:
            S["status"] = "Pas encore d'objet_final.ply : fusionne d'abord (m)."
    elif act == "mask":
        S["only_mask"] = not S["only_mask"]
    elif act == "roi_clear":
        S["roi"] = None
        S["status"] = "ROI effacee."
    elif act == "timer":
        S["delay"] = {0: 3, 3: 5}.get(S["delay"], 0)
        S["status"] = f"Minuteur : {S['delay']} s avant chaque capture."
    elif act.startswith("preset:"):
        key = int(act.split(":")[1])
        name, attr = PRESETS[key]
        if set_preset(sensor, attr):
            S["preset"] = name
            S["status"] = f"Preset : {name}"
        else:
            S["status"] = "Preset non applique (voir console)."


KEYMAP = {
    32: "capture", ord("u"): "undo", ord("m"): "merge", ord("v"): "view",
    ord("d"): "mask", ord("c"): "roi_clear", ord("t"): "timer",
    ord("q"): "quit", 27: "quit",
}


def scan(args):
    os.makedirs(args.out, exist_ok=True)
    pipe, ds, sensor, info, preset = start_camera(args.fps, not args.no_preset)
    align = rs.align(rs.stream.depth)  # couleur recalee sur la depth (garde la resolution depth)

    S = new_state(args)
    S["cam_info"], S["preset"] = info, preset
    refresh_thumbs(S)

    cv2.namedWindow(WIN, cv2.WINDOW_AUTOSIZE)
    cv2.createTrackbar("near cm", WIN, args.near, 300, lambda v: None)
    cv2.createTrackbar("far cm", WIN, args.far, 300, lambda v: None)
    cv2.setMouseCallback(WIN, on_mouse, S)

    t_prev = time.time()
    try:
        while not S["quit"]:
            try:
                fs = align.process(pipe.wait_for_frames())
            except RuntimeError as e:
                S["status"] = f"Pas d'image de la camera : {e}"
                print(S["status"])
                if cv2.waitKey(100) & 0xFF in (27, ord("q")):
                    break
                continue
            d, c = fs.get_depth_frame(), fs.get_color_frame()
            if not d or not c:
                continue
            depth = np.asanyarray(d.get_data())
            color_bgr = cv2.cvtColor(np.asanyarray(c.get_data()), cv2.COLOR_RGB2BGR)

            now = time.time()
            S["fps"] = 0.9 * S["fps"] + 0.1 / max(now - t_prev, 1e-3)
            t_prev = now

            near = cv2.getTrackbarPos("near cm", WIN)
            far = max(cv2.getTrackbarPos("far cm", WIN), near + 1)
            sx, sy = depth.shape[1] / PW, depth.shape[0] / PH
            mask = make_mask(depth, roi_depth(S, sx, sy), near, far, ds)

            # Planification : compte a rebours puis execution apres affichage du bandeau
            if S["job"] and not S["job_running"]:
                if now >= S["job_at"]:
                    S["job_running"] = True
                    S["banner"] = ("CAPTURE EN COURS - NE BOUGE PAS" if S["job"] == "capture"
                                   else "FUSION EN COURS - voir la console")
                else:
                    S["banner"] = f"Capture dans {int(math.ceil(S['job_at'] - now))} s - positionne la camera"

            cv2.imshow(WIN, render(S, color_bgr, depth, mask, ds, far))
            k = cv2.waitKey(1) & 0xFF

            if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                break
            if k in PRESETS:
                handle_action(S, f"preset:{k}", sensor)
            elif k in KEYMAP:
                handle_action(S, KEYMAP[k], sensor)
            while S["pending"]:
                handle_action(S, S["pending"].pop(0), sensor)

            if S["job_running"]:
                try:
                    if S["job"] == "capture":
                        print("Capture... ne bouge pas.")
                        do_capture(S, pipe, align, ds, near, far, args)
                    else:
                        S["status"] = fuse(view_files(args.out), args)
                except Exception as e:  # noqa
                    S["status"] = f"Erreur : {e}"
                    print(S["status"])
                S["job"], S["job_running"], S["banner"] = None, False, ""
    finally:
        pipe.stop()
        cv2.destroyAllWindows()


def main():
    ap = argparse.ArgumentParser(description="Scan 3D RealSense L515 -> .ply")
    ap.add_argument("--out", default="scans", help="dossier de sortie (un par objet)")
    ap.add_argument("--frames", type=int, default=15, help="images moyennees par vue")
    ap.add_argument("--voxel", type=float, default=0.001, help="taille de voxel en m (0.001 = 1 mm)")
    ap.add_argument("--near", type=int, default=25, help="distance min en cm")
    ap.add_argument("--far", type=int, default=80, help="distance max en cm")
    ap.add_argument("--flying", type=float, default=10.0, help="seuil pixels volants en mm")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--delay", type=int, default=0, help="minuteur avant capture en secondes")
    ap.add_argument("--keep-table", action="store_true", help="ne pas retirer le plan de la table")
    ap.add_argument("--no-preset", action="store_true", help="ne pas appliquer le preset short_range")
    ap.add_argument("--loop", action="store_true", help="tour complet : fermeture de boucle")
    ap.add_argument("--merge-only", action="store_true", help="fusionner les vues existantes et quitter")
    args = ap.parse_args()

    if args.merge_only:
        fuse(view_files(args.out), args)
    else:
        scan(args)


if __name__ == "__main__":
    main()