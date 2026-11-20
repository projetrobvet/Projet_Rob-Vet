import unittest

import numpy as np

from app.modules.scan_multivue import fusionner_vues


class TestValidationFusionVues(unittest.TestCase):
    def test_refuse_labsence_de_vue(self):
        with self.assertRaisesRegex(ValueError, "au moins une vue"):
            fusionner_vues([])

    def test_refuse_une_vue_invalide(self):
        with self.assertRaisesRegex(ValueError, "N × 3"):
            fusionner_vues([np.ones((10, 2))])

    def test_refuse_une_vue_avec_trop_peu_de_points_valides(self):
        points = np.full((30, 3), np.nan)

        with self.assertRaisesRegex(ValueError, "moins de 30 points"):
            fusionner_vues([points])


if __name__ == "__main__":
    unittest.main()
