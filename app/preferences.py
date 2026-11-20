from PySide6.QtCore import QSettings


_RENDER_BACKEND_KEY = "render/backend"
_ORGANIZATION = "Projet_Rob-Vet"
_APPLICATION = "Projet_Rob-Vet"


def render_backend():
    mode = QSettings(_ORGANIZATION, _APPLICATION).value(
        _RENDER_BACKEND_KEY, "gpu"
    )
    return mode if mode in ("gpu", "cpu") else "gpu"


def set_render_backend(mode):
    if mode not in ("gpu", "cpu"):
        raise ValueError("Le mode de rendu doit être « gpu » ou « cpu ».")
    QSettings(_ORGANIZATION, _APPLICATION).setValue(_RENDER_BACKEND_KEY, mode)
