"""Marquage d'une zone sur le maillage (sans Qt)."""
import numpy as np
from scipy.spatial import cKDTree
import pyvista as pv


class ZoneMarquee:
    """Sélection de triangles d'un maillage, avec annulation/rétablissement."""

    def __init__(self, maillage):
        self.maillage = maillage
        self.centres = maillage.cell_centers().points
        self.arbre = cKDTree(self.centres)
        self.aires = maillage.compute_cell_sizes(length=False, volume=False)["Area"]
        self.masque = np.zeros(maillage.n_cells, dtype=bool)
        self._annuler = []
        self._retablir = []
        self._en_trait = False
        self._trait = []

    def _appliquer(self, points, rayon_mm, valeur):
        points = np.atleast_2d(np.asarray(points, dtype=float))
        listes = self.arbre.query_ball_point(points, r=rayon_mm)
        morceaux = [np.asarray(l, dtype=np.int64) for l in listes if len(l)]
        if not morceaux:
            return 0
        indices = np.unique(np.concatenate(morceaux))
        changes = indices[self.masque[indices] != valeur]
        if len(changes) == 0:
            return 0
        self.masque[changes] = valeur
        if self._en_trait:
            self._trait.append(changes)
        else:
            self._annuler.append(changes)
            self._retablir.clear()
        return len(changes)

    def ajouter(self, points, rayon_mm):
        """Marque les triangles à moins de rayon_mm d'un point (ou d'une liste de points)."""
        return self._appliquer(points, rayon_mm, True)

    def gommer(self, points, rayon_mm):
        """Démarque les triangles à moins de rayon_mm d'un point (ou d'une liste de points)."""
        return self._appliquer(points, rayon_mm, False)

    def commencer_trait(self):
        """Début d'un glisser : toutes les modifications forment une seule action."""
        self._en_trait = True
        self._trait = []

    def terminer_trait(self):
        """Fin du glisser : enregistre le trait entier comme une action annulable."""
        self._en_trait = False
        if self._trait:
            self._annuler.append(np.concatenate(self._trait))
            self._retablir.clear()
        self._trait = []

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
        self._trait = []

    def aire_mm2(self):
        return float(self.aires[self.masque].sum())

    def indices(self):
        """Indices des triangles marqués (format d'échange avec le module trajectoire)."""
        return np.flatnonzero(self.masque)

    
    def definir_indices(self, indices):
        """Remplace la zone par une liste de triangles (annulable en une action)."""
        nouveau = np.zeros_like(self.masque)
        nouveau[np.asarray(indices, dtype=np.int64)] = True
        changes = np.flatnonzero(nouveau != self.masque)
        self.masque[:] = nouveau
        if len(changes):
            self._annuler.append(changes)
            self._retablir.clear()

def extraire_zone(maillage, masque):
    """Renvoie un maillage contenant uniquement les triangles marqués.

    Géométrie, coordonnées (mm, repère du scanner) et normales sont celles du modèle
    complet. Chaque triangle garde l'indice qu'il avait dans le modèle d'origine.
    """
    indices = np.flatnonzero(masque)
    if len(indices) == 0:
        raise ValueError("Aucune zone marquée")
    aires = maillage.compute_cell_sizes(length=False, volume=False)["Area"]

    grille = maillage.extract_cells(indices)
    try:
        sous = grille.extract_surface(algorithm=None)   # PyVista récent
    except TypeError:
        sous = grille.extract_surface()                 # PyVista plus ancien
    if "zone" in sous.cell_data:
        del sous.cell_data["zone"]
    sous.cell_data["indice_origine"] = indices
    sous.field_data["n_cellules_modele"] = np.array([maillage.n_cells])
    sous.field_data["aire_mm2"] = np.array([float(aires[indices].sum())])
    sous.field_data["bornes_modele"] = np.array(maillage.bounds, dtype=float)
    return sous


def lire_indices_zone(chemin, maillage):
    """Relit une zone enregistrée et renvoie les indices de triangles du modèle complet."""
    sous = pv.read(chemin)
    if "indice_origine" not in sous.cell_data:
        raise ValueError("Ce fichier n'est pas une zone enregistrée par l'application "
                         "(format .vtp requis)")
    n = int(sous.field_data["n_cellules_modele"][0])
    bornes = np.asarray(sous.field_data["bornes_modele"], dtype=float)
    if n != maillage.n_cells or not np.allclose(bornes, maillage.bounds, atol=0.01):
        raise ValueError("Cette zone ne correspond pas au modèle chargé "
                         "(nombre de triangles ou position différents)")
    return np.asarray(sous.cell_data["indice_origine"], dtype=np.int64)