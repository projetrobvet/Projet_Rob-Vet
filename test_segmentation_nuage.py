import importlib.util
import unittest

import numpy as np

from app.modules.segmentation_nuage import isoler_objet


class TestValidationIsolationObjet(unittest.TestCase):
    def test_refuse_un_nuage_trop_petit(self):
        with self.assertRaisesRegex(ValueError, "Pas assez de points"):
            isoler_objet(np.ones((50, 3)))

    def test_refuse_une_forme_invalide(self):
        with self.assertRaisesRegex(ValueError, "N × 3"):
            isoler_objet(np.ones((100, 2)))


@unittest.skipUnless(importlib.util.find_spec("open3d"), "Open3D non installé")
class TestIsolationObjet(unittest.TestCase):
    def test_retire_le_plan_et_garde_lobjet_unique(self):
        x, y = np.meshgrid(np.linspace(-0.06, 0.06, 50), np.linspace(-0.06, 0.06, 50))
        fond = np.column_stack((x.ravel(), y.ravel(), np.ones(x.size)))

        top_x, top_y = np.meshgrid(
            np.linspace(-0.02, 0.02, 12), np.linspace(-0.02, 0.02, 12)
        )
        dessus = np.column_stack((
            top_x.ravel(), top_y.ravel(), np.full(top_x.size, 0.96)
        ))
        hauteur = np.linspace(0.962, 0.998, 10)
        cote_x = np.column_stack((
            np.full(10 * 12, -0.02),
            np.tile(np.linspace(-0.02, 0.02, 12), 10),
            np.repeat(hauteur, 12),
        ))
        cote_y = np.column_stack((
            np.tile(np.linspace(-0.02, 0.02, 12), 10),
            np.full(10 * 12, -0.02),
            np.repeat(hauteur, 12),
        ))
        points = np.vstack((fond, dessus, cote_x, cote_y))

        objet = isoler_objet(points)

        self.assertGreater(len(objet), 100)
        self.assertLess(float(objet[:, 2].max()), 0.999)
        self.assertGreaterEqual(float(objet[:, 2].min()), 0.959)


if __name__ == "__main__":
    unittest.main()
