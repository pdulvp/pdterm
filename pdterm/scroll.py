"""Défilement des listes : position bornée et barre de défilement.

Chaque liste de l'interface (lancements, notifications, file d'attente,
journal) garde sa position dans un `Scroller` ; la barre ░▓ qui l'accompagne se calcule d'après la même position, et la souris la
reconvertit en position (voir scrollbar_offset).
"""

# Barre de défilement : rail et poignée.
SCROLL_TRACK = "░"
SCROLL_THUMB = "▓"


def scrollbar_cells(height, total, visible, offset):
    """Cellules d'une barre de défilement verticale, de haut en bas.

    `height` : lignes de la barre ; `total` : éléments de la liste ;
    `visible` : éléments affichés ; `offset` : index du premier affiché.
    La poignée (▓) est proportionnelle à la part visible, au moins une
    cellule ; le rail (░) l'entoure. None quand tout tient à l'écran :
    pas de barre.
    """
    if height < 1 or visible < 1 or total <= visible:
        return None
    thumb = scrollbar_thumb(height, total, visible)
    top = scrollbar_top(height, total, visible, offset)
    return [SCROLL_THUMB if top <= i < top + thumb else SCROLL_TRACK
            for i in range(height)]


def scrollbar_thumb(height, total, visible):
    """Hauteur de la poignée : proportionnelle à la part visible, au
    moins une cellule, et un rail reste visible dès que la barre a deux
    lignes (sinon la poignée la remplirait sans qu'on puisse la bouger)."""
    thumb = max(1, round(height * visible / total))
    return min(thumb, max(1, height - 1))


def scrollbar_top(height, total, visible, offset):
    """Ligne (0 en haut de la barre) où commence la poignée."""
    thumb = scrollbar_thumb(height, total, visible)
    span = total - visible
    if span <= 0:
        return 0
    return round((height - thumb) * max(0, min(offset, span)) / span)


def scrollbar_offset(height, total, visible, top):
    """Décalage de la liste quand la poignée commence à la ligne `top` :
    l'inverse de scrollbar_top, borné à 0 … total − visible."""
    thumb = scrollbar_thumb(height, total, visible)
    room = height - thumb
    span = total - visible
    if room <= 0 or span <= 0:
        return 0
    top = max(0, min(top, room))
    return round(span * top / room)


def content_width(width, total, visible):
    """Largeur laissée au contenu d'une liste : la dernière colonne
    revient à la barre de défilement quand la liste déborde."""
    return width - 1 if total > visible else width


class Scroller:
    """Position de défilement d'une liste.

    `pos` est un décalage entier ≥ 0. Par défaut il compte les éléments
    cachés au-dessus de la fenêtre (liste lue depuis le haut). Avec
    `from_bottom`, il compte ceux cachés en dessous : la dernière ligne
    reste visible à décalage nul (le journal). Le décalage n'est borné
    qu'à l'appel de `clamp`, une fois connus la taille de la liste et de
    la fenêtre : un défilement trop grand est ramené à la dernière page.
    """

    def __init__(self, from_bottom=False):
        self.pos = 0
        self.from_bottom = from_bottom

    def clamp(self, total, visible):
        """Borne la position à la liste et la renvoie."""
        self.pos = max(0, min(self.pos, max(0, total - visible)))
        return self.pos

    def top(self, total, visible):
        """Indice du premier élément affiché (après bornage)."""
        self.clamp(total, visible)
        if self.from_bottom:
            return max(0, total - visible - self.pos)
        return self.pos

    def set_top(self, top, total, visible):
        """Affiche la liste à partir de l'élément `top`."""
        top = max(0, min(int(top), max(0, total - visible)))
        self.pos = (max(0, total - visible - top) if self.from_bottom
                    else top)

    def move(self, delta):
        """Défile de `delta` éléments : positif vers la fin de la liste,
        négatif vers son début. Pas de borne supérieure avant `clamp`."""
        self.pos = max(0, self.pos + (-delta if self.from_bottom
                                      else delta))

    def reveal(self, index, visible):
        """Défile au plus court pour que l'élément `index` soit visible.
        Liste lue depuis le haut seulement."""
        if self.from_bottom:
            raise ValueError("reveal : liste lue depuis le bas")
        if index < self.pos:
            self.pos = index
        elif index >= self.pos + visible:
            self.pos = index - visible + 1
