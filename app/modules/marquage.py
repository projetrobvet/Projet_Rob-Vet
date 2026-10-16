"""Marquage d'une zone sur le maillage (sans Qt)."""
import numpy as np
from scipy.spatial import cKDTree


class ZoneMarquee:
    """Sélection de triangles d'un maillage, avec annulation/rétablissement."""

    def __init__(self, maillage):
        self.maillage = maillage
        self.centres = maillage.cell_centers().points          # un point par triangle
        self.arbre = cKDTree(self.centres)                     # recherche rapide par rayon
        self.aires = maillage.compute_cell_sizes(length=False, volume=False)["Area"]
        self.masque = np.zeros(maillage.n_cells, dtype=bool)   # True = triangle marqué
        self._annuler = []
        self._retablir = []

    def _appliquer(self, point, rayon_mm, valeur):
        indices = self.arbre.query_ball_point(point, r=rayon_mm)
        if not indices:
            return 0
        indices = np.asarray(indices)
        changes = indices[self.masque[indices] != valeur]
        if len(changes) == 0:
            return 0
        self._annuler.append(changes)
        self._retablir.clear()
        self.masque[changes] = valeur
        return len(changes)

    def ajouter(self, point, rayon_mm):
        """Marque les triangles à moins de rayon_mm du point."""
        return self._appliquer(point, rayon_mm, True)

    def gommer(self, point, rayon_mm):
        """Démarque les triangles à moins de rayon_mm du point."""
        return self._appliquer(point, rayon_mm, False)

    def annuler(self):
        if not self._annuler:
            return False
        changes = self._annuler.pop()
        self.masque[changes] = ~self.masque[changes]
        self._retablir.append(changes)
        return True

    def retablir(self):
        if not self._retablir:
            return False
        changes = self._retablir.pop()
        self.masque[changes] = ~self.masque[changes]
        self._annuler.append(changes)
        return True

    def reinitialiser(self):
        self.masque[:] = False
        self._annuler.clear()
        self._retablir.clear()

    def aire_mm2(self):
        return float(self.aires[self.masque].sum())

    def indices(self):
        """Indices des triangles marqués (format d'échange avec le module trajectoire)."""
        return np.flatnonzero(self.masque)