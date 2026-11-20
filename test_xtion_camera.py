import unittest

import numpy as np

from app.modules.xtion_camera import (
    decouper_roi_profondeur,
    mediane_profondeur,
    nom_bibliotheque_openni,
    profondeur_vers_points,
    repertoires_runtime_openni,
)


class TestProfondeurVersPoints(unittest.TestCase):
    def test_nom_runtime_openni_selon_plateforme(self):
        self.assertEqual(nom_bibliotheque_openni("win32"), "OpenNI2.dll")
        self.assertEqual(nom_bibliotheque_openni("linux"), "libOpenNI2.so")
        self.assertEqual(nom_bibliotheque_openni("darwin"), "libOpenNI2.dylib")

    def test_recherche_linux_le_repertoire_multiarch(self):
        directories = repertoires_runtime_openni("linux", "x86_64-linux-gnu")
        self.assertIn("/usr/lib/x86_64-linux-gnu", directories)

    def test_projette_les_pixels_valides_en_metres(self):
        calibration = {
            "width": 2,
            "height": 2,
            "hfov_rad": np.pi / 2,
            "vfov_rad": np.pi / 2,
        }
        depth_mm = np.array([[1000, 0], [1000, 1000]], dtype=np.float32)

        points = profondeur_vers_points(depth_mm, calibration)

        np.testing.assert_allclose(
            points,
            [[-0.5, -0.5, 1.0], [-0.5, 0.5, 1.0], [0.5, 0.5, 1.0]],
        )

    def test_utilise_les_intrinseques_fournis_par_realsense(self):
        calibration = {
            "width": 2,
            "height": 2,
            "fx": 2.0,
            "fy": 4.0,
            "cx": 0.0,
            "cy": 0.0,
        }

        points = profondeur_vers_points(np.full((2, 2), 1000), calibration)

        np.testing.assert_allclose(
            points,
            [[0, 0, 1], [0.5, 0, 1], [0, 0.25, 1], [0.5, 0.25, 1]],
        )

    def test_refuse_une_calibration_de_resolution_differente(self):
        calibration = {
            "width": 3,
            "height": 2,
            "hfov_rad": np.pi / 2,
            "vfov_rad": np.pi / 2,
        }

        with self.assertRaisesRegex(ValueError, "résolution"):
            profondeur_vers_points(np.ones((2, 2)), calibration)

    def test_refuse_un_champ_de_vision_invalide(self):
        calibration = {
            "width": 1,
            "height": 1,
            "hfov_rad": 0,
            "vfov_rad": np.pi / 2,
        }

        with self.assertRaisesRegex(ValueError, "champ de vision"):
            profondeur_vers_points(np.ones((1, 1)), calibration)

    def test_mediane_supprime_une_position_temporelle_isolee(self):
        images = np.array([
            [[1000, 1000]],
            [[1000, 0]],
            [[2000, 0]],
        ], dtype=np.float32)

        stable = mediane_profondeur(images)

        np.testing.assert_array_equal(stable, [[1000, 0]])

    def test_decoupe_roi_et_ajuste_les_intrinseques(self):
        depth = np.arange(1600, dtype=np.float32).reshape(40, 40)
        calibration = {
            "width": 40,
            "height": 40,
            "fx": 30.0,
            "fy": 32.0,
            "cx": 20.0,
            "cy": 21.0,
        }

        cropped, cropped_calibration = decouper_roi_profondeur(
            depth, calibration, (0.25, 0.25, 0.75, 0.75)
        )

        self.assertEqual(cropped.shape, (20, 20))
        np.testing.assert_array_equal(cropped, depth[10:30, 10:30])
        self.assertEqual(cropped_calibration["cx"], 10.0)
        self.assertEqual(cropped_calibration["cy"], 11.0)
        self.assertEqual(calibration["cx"], 20.0)


if __name__ == "__main__":
    unittest.main()
