import os
import platform
import threading
import time

import numpy as np
from PySide6.QtCore import QThread, Signal

from app.modules.pipeline import generer_modele
from app.modules.icp import maillage_open3d, recaler_scan_fichier, simuler_et_recaler
from app.modules.segmentation_nuage import isoler_objet
from app.modules.scan_multivue import fusionner_vues


class GenerationThread(QThread):
    """Exécute generer_modele hors du thread de l'interface."""
    progression = Signal(int, str)
    termine = Signal(str)   # chemin du fichier créé
    erreur = Signal(str)

    def __init__(self, **parametres):
        super().__init__()
        self.parametres = parametres

    def run(self):
        try:
            chemin = generer_modele(
                **self.parametres, progression=self.progression.emit
            )
            self.termine.emit(chemin)
        except Exception as e:
            self.erreur.emit(str(e))


class SimulationThread(QThread):
    """Simule la caméra et calcule le recalage ICP hors du thread Qt."""
    progression = Signal(int, str)
    termine = Signal(object)
    erreur = Signal(str)

    def __init__(self, points, triangles, config, roi=None):
        super().__init__()
        self.points = points
        self.triangles = triangles
        self.config = config
        self.roi = roi

    def run(self):
        try:
            mesh = maillage_open3d(self.points, self.triangles)
            result = simuler_et_recaler(
                mesh, self.config, roi=self.roi, progression=self.progression.emit
            )
            self.termine.emit(result)
        except Exception as error:
            self.erreur.emit(str(error))


class RegistrationThread(QThread):
    """Recale un nuage de points importé hors du thread de l'interface."""
    progression = Signal(int, str)
    termine = Signal(object)
    erreur = Signal(str)

    def __init__(
        self,
        points,
        triangles,
        chemin_scan,
        unite,
        voxel_mm,
        n_starts,
        compute_backend,
    ):
        super().__init__()
        self.points = points
        self.triangles = triangles
        self.chemin_scan = chemin_scan
        self.unite = unite
        self.voxel_mm = voxel_mm
        self.n_starts = n_starts
        self.compute_backend = compute_backend

    def run(self):
        try:
            mesh = maillage_open3d(self.points, self.triangles)
            result = recaler_scan_fichier(
                mesh,
                self.chemin_scan,
                self.unite,
                self.voxel_mm,
                self.n_starts,
                self.compute_backend,
                progression=self.progression.emit,
            )
            self.termine.emit(result)
        except Exception as error:
            self.erreur.emit(str(error))




class RealSenseL515CameraThread(QThread):
    """Lit les flux RGB-D de la L515 et stabilise les captures par médiane."""
    apercu_disponible = Signal(object, object)
    pret = Signal(str)
    statut = Signal(str)
    capture_terminee = Signal(object, object)
    erreur = Signal(str)

    def __init__(self):
        super().__init__()
        self._capture_lock = threading.Lock()
        self._capture_target = None
        self._capture_frames = []
        self._capture_roi = None

    def demander_capture(self, nombre_images, roi=None):
        if nombre_images < 1:
            raise ValueError("Le nombre d'images à capturer doit être positif.")
        with self._capture_lock:
            if self._capture_target is not None:
                return False
            self._capture_target = int(nombre_images)
            self._capture_frames = []
            self._capture_roi = roi
        return True

    def run(self):
        pipeline = None
        pipeline_started = False
        failure = None
        try:
            try:
                import pyrealsense2 as rs
            except ImportError as error:
                raise RuntimeError(
                    "Le paquet RealSense Python est absent. Installez-le avec "
                    "`python -m pip install -r requirements-camera-l515.txt`."
                ) from error

            context = rs.context()
            l515 = next(
                (
                    device for device in context.query_devices()
                    if "L515" in device.get_info(rs.camera_info.name).upper()
                ),
                None,
            )
            if l515 is None:
                detected = [
                    device.get_info(rs.camera_info.name)
                    for device in context.query_devices()
                ]
                detail = (
                    " Caméras détectées : " + ", ".join(detected)
                    if detected else " Aucune caméra RealSense détectée."
                )
                if "microsoft" in platform.release().lower():
                    guidance = (
                        " Sous WSL, vérifiez d'abord `usbipd list` dans PowerShell. "
                        "Si la L515 n'est pas partagée, exécutez `usbipd bind --busid "
                        "<BUSID>` dans PowerShell administrateur, puis `usbipd attach "
                        "--wsl --busid <BUSID>` dans PowerShell normal. Vérifiez ensuite "
                        "`lsusb -d 8086:0b64` et `rs-enumerate-devices` dans WSL. "
                        "Si `lsusb` voit la caméra mais pas librealsense, vérifiez "
                        "`lsusb -t` pour documenter la liaison vue par WSL; cette "
                        "vitesse seule ne permet pas de conclure que le port ou le câble "
                        "physique est en cause. "
                        "L'installation Linux librealsense doit aussi être présente; "
                        "son usage en environnement virtualisé n'est pas officiellement "
                        "pris en charge. Si elle reste invisible au SDK, essayez "
                        "l'application Windows native avec le SDK RealSense Windows."
                    )
                else:
                    guidance = (
                        " Si `usbipd list` indique « Attached », la caméra est "
                        "attribuée à WSL et n'est plus disponible pour l'application "
                        "Windows. Détachez-la avec `usbipd detach --busid <BUSID>` "
                        "pour utiliser le SDK Windows."
                    )
                raise RuntimeError(
                    "Aucune Intel RealSense L515 détectée par librealsense. "
                    "Vérifiez la détection USB dans l'environnement qui exécute "
                    "l'application et testez `rs-enumerate-devices`." + detail + guidance
                )

            pipeline = rs.pipeline(context)
            config = rs.config()
            config.enable_device(l515.get_info(rs.camera_info.serial_number))
            config.enable_stream(rs.stream.depth, rs.format.z16, 30)
            config.enable_stream(rs.stream.color, rs.format.bgr8, 30)
            profile = pipeline.start(config)
            pipeline_started = True
            depth_scale = profile.get_device().first_depth_sensor().get_depth_scale()
            depth_profile = profile.get_stream(
                rs.stream.depth
            ).as_video_stream_profile()
            color_profile = profile.get_stream(
                rs.stream.color
            ).as_video_stream_profile()
            name = l515.get_info(rs.camera_info.name)
            self.pret.emit(f"Connectée : {name}")
            self.statut.emit(
                f"Flux profondeur {depth_profile.width()}×{depth_profile.height()} "
                f"et couleur {color_profile.width()}×{color_profile.height()}. "
                "Placez un seul objet sur une surface plane visible autour de "
                "l'objet et gardez la caméra immobile."
            )

            for _ in range(15):
                if self.isInterruptionRequested():
                    return
                pipeline.wait_for_frames()

            last_preview = 0.0
            while not self.isInterruptionRequested():
                frames = pipeline.wait_for_frames()
                depth_frame = frames.get_depth_frame()
                color_frame = frames.get_color_frame()
                if not depth_frame or not color_frame:
                    continue

                depth = (
                    np.asanyarray(depth_frame.get_data()).astype(np.float32)
                    * depth_scale * 1000
                )
                color = np.asanyarray(color_frame.get_data())[:, :, ::-1].copy()
                intrinsics = depth_frame.profile.as_video_stream_profile().intrinsics
                calibration = {
                    "width": intrinsics.width,
                    "height": intrinsics.height,
                    "fx": intrinsics.fx,
                    "fy": intrinsics.fy,
                    "cx": intrinsics.ppx,
                    "cy": intrinsics.ppy,
                }

                now = time.monotonic()
                if now - last_preview >= 0.1:
                    self.apercu_disponible.emit(color, depth.copy())
                    last_preview = now

                capture = None
                with self._capture_lock:
                    if self._capture_target is not None:
                        self._capture_frames.append(depth)
                        if len(self._capture_frames) >= self._capture_target:
                            stable_depth = mediane_profondeur(self._capture_frames)
                            roi = self._capture_roi
                            if roi is not None:
                                stable_depth, capture_calibration = (
                                    decouper_roi_profondeur(
                                        stable_depth, calibration, roi
                                    )
                                )
                            else:
                                capture_calibration = calibration.copy()
                            capture = stable_depth, capture_calibration
                            self._capture_target = None
                            self._capture_frames = []
                            self._capture_roi = None
                if capture is not None:
                    self.capture_terminee.emit(*capture)
        except Exception as error:
            failure = str(error)
        finally:
            if pipeline_started:
                try:
                    pipeline.stop()
                except Exception as error:
                    message = f"Erreur lors de la fermeture RealSense : {error}"
                    failure = f"{failure}\n{message}" if failure else message
            if failure:
                self.erreur.emit(failure)


class L515FusionThread(QThread):
    """Extrait chaque capture L515, recale les vues et enregistre le PLY fusionné."""
    progression = Signal(str)
    nuage_termine = Signal(object)
    termine = Signal(str)
    erreur = Signal(str)

    def __init__(self, captures, chemin_sortie=None):
        super().__init__()
        self.captures = captures
        self.chemin_sortie = chemin_sortie

    def run(self):
        try:
            clouds = []
            total = len(self.captures)
            for index, (depth_mm, calibration) in enumerate(self.captures, start=1):
                self.progression.emit(
                    f"Extraction de la vue {index}/{total}…"
                )
                points = profondeur_vers_points(depth_mm, calibration)
                clouds.append(isoler_objet(points, exiger_plan=False))
            self.progression.emit("Recalage et fusion des vues…")
            points = fusionner_vues(
                clouds,
                progression=lambda index, count: self.progression.emit(
                    f"Fusion de la vue {index}/{count}…"
                ),
            )
            self.nuage_termine.emit(points)
            if self.chemin_sortie is None:
                return
            self.progression.emit("Enregistrement du nuage PLY fusionné…")
            chemin = sauvegarder_nuage(points, self.chemin_sortie)
            self.termine.emit(chemin)
        except Exception as error:
            self.erreur.emit(str(error))