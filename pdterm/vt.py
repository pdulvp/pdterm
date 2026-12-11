"""Émulateur de terminal (sous-ensemble xterm) rendu dans une grille de cellules.

C'est la pièce centrale de pdterm : la sortie des agents est décodée ici
pour être ensuite dessinée par l'interface curses. Ce que couvre
l'émulateur suffit à opencode, vibe, claude et bash :

- décoding UTF-8 incrémental, caractères larges et combinaisants ;
- SGR : gras, dim, italique, souligné, clignotant, inversé, invisible,
  barré ; couleurs 0-15, 16-255 et truecolor (ramenée plus tard à la
  palette de curses par l'interface) ;
- curseur : CUP, HVP, CUU/CUD/CUF/CUB, CHA, VPA, CNL, CPL, CHT, CBT,
  sauvegarde et restauration, DECOM (origine), visibilité ;
- effacements et éditions : ED, EL, IL, DL, DCH, ICH, ECH, SU, SD ;
- régions de défilement (DECSTBM) et défilement avec historique ;
- écran alternatif (47, 1047, 1048, 1049) ;
- tabulations (HTS, TBC), jeu de caractères DEC (graphiques), DECALN ;
- modes DEC usuels : retour à la ligne automatique, touches de curseur
  applicatives, modes de suivi de souris (1000/1002/1003/1006), collage
  entre crochets (2004) ;
- réponses attendues par les applications : DSR (dont DECXCPR), DA1/DA2,
  XTVERSION, DECRQM (état des modes), OSC 10/11, taille de fenêtre
  (CSI 18 t). Le protocole clavier kitty n'est pas pris en charge : la
  requête CSI ? u reste sans réponse, ce qui le déclare absent ;
- sortie synchronisée (mode 2026) : l'écran affiché reste celui du début
  du bloc jusqu'à sa fin (ou SYNC_TIMEOUT), sans images à moitié
  dessinées ; suivi du focus (mode 1004, voir `focus_events`) ; REP.

Une cellule est un tuple immuable :
    (caractère, fg, bg, attributs, suite)
où fg et bg valent None (couleur par défaut), un entier 0-255 ou un tuple
truecolor (r, g, b), et « suite » vaut True pour la seconde moitié d'un
caractère large (cellule vide à dessiner comme la première).
"""

import codecs
import time
import unicodedata

# Attributs de rendu, combinables par OU binaire.
BOLD = 1
DIM = 2
ITALIC = 4
UNDERLINE = 8
BLINK = 16
REVERSE = 32
INVISIBLE = 64
STRIKE = 128

# Lien hypertexte (OSC 8) : l'identifiant du lien occupe les bits
# au-dessus de LINK_SHIFT dans les attributs de la cellule ; 0 = aucun.
# `Emulator.links` associe identifiant -> adresse.
LINK_SHIFT = 16
LINK_MAX = 1 << 15

# Durée maximale d'un bloc synchronisé (mode 2026) : au-delà, l'écran
# courant est affiché même si l'application n'a pas fermé le bloc.
SYNC_TIMEOUT = 1.0

# État des modes interrogeables par DECRQM qui ne sont pas des
# bascules simples : les autres modes reconnus sont lus dans l'objet.

# Cellule vide standard.
BLANK_CELL = (" ", None, None, 0, False)

# Caractères graphiques DEC (jeu « 0 ») vers Unicode.
DEC_SPECIAL = {
    0x60: "\u25c6", 0x61: "\u2592", 0x62: "\u2409", 0x63: "\u240c",
    0x64: "\u240d", 0x65: "\u240a", 0x66: "\u00b0", 0x67: "\u00b1",
    0x68: "\u2424", 0x69: "\u240b", 0x6a: "\u2518", 0x6b: "\u2510",
    0x6c: "\u250c", 0x6d: "\u2514", 0x6e: "\u253c", 0x6f: "\u23ba",
    0x70: "\u23bb", 0x71: "\u2500", 0x72: "\u23bc", 0x73: "\u23bd",
    0x74: "\u251c", 0x75: "\u2524", 0x76: "\u2534", 0x77: "\u252c",
    0x78: "\u2502", 0x79: "\u2264", 0x7a: "\u2265", 0x7b: "\u03c0",
    0x7c: "\u2260", 0x7d: "\u00a3", 0x7e: "\u00b7",
}


def truecolor_to_256(rgb):
    """Ramène une couleur (r, g, b) à la palette xterm 256 couleurs."""
    r, g, b = rgb
    if r > 239 and g > 239 and b > 239:
        return 231
    if r < 6 and g < 6 and b < 6:
        return 16
    # Rampe de gris 232-255, quand les trois canaux sont proches.
    if abs(r - g) < 8 and abs(g - b) < 8 and abs(r - b) < 8:
        if 9 <= r <= 246:
            return 232 + (r - 9) * 24 // 238
    ri = min(5, round(r * 5 / 255))
    gi = min(5, round(g * 5 / 255))
    bi = min(5, round(b * 5 / 255))
    return 16 + 36 * ri + 6 * gi + bi


def color_to_256(color):
    """Couleur quelconque (None, 0-255 ou truecolor) vers 0-255 ou None."""
    if color is None or isinstance(color, int):
        return color
    return truecolor_to_256(color)


class Terminal:
    """Écran émulé alimenté par les octets bruts du PTY.

    `reply` est appelé avec des octets quand l'application hôte attend une
    réponse (DSR, DA, interrogation de couleur) ; `title_cb` reçoit le
    titre quand l'application le change (OSC 0/1/2).
    """

    def __init__(self, cols=80, rows=24, scrollback=5000, reply=None,
                 title_cb=None):
        self.cols = cols
        self.rows = rows
        self.scrollback_limit = scrollback
        self.reply = reply or (lambda data: None)
        self.title_cb = title_cb

        self.grid = self._blank_grid()   # écran principal
        self.alt = None                  # écran alternatif, None si inactif
        self.scrollback = []             # lignes sorties par le haut

        self.x = 0
        self.y = 0
        self.fg = None
        self.bg = None
        self.attrs = 0
        self.links = {}             # identifiant -> adresse (OSC 8)
        self._link_ids = {}         # adresse -> identifiant
        self._link_next = 1
        self._link_bits = 0         # identifiant courant décalé
        self.wrap_pending = False
        self.cursor_visible = True
        self.top = 0                     # région de défilement
        self.bottom = rows - 1
        self.origin_mode = False
        self.wraparound = True
        self.app_cursor = False          # touches de curseur applicatives
        self.bracketed_paste = False
        self.mouse_modes = set()         # 1000, 1002, 1003, 1005, 1006, 1015
        self.focus_events = False        # mode 1004 : CSI I / CSI O
        self._sync = None                # (instant, instantané) en mode 2026
        self._last_char = ""             # dernier caractère affiché (REP)

        self.saved = (0, 0, None, None, 0)
        self.tabstops = set(range(8, cols, 8))

        self.g0 = "B"
        self.g1 = "B"
        self.shift = 0                   # 0 : G0, 1 : G1

        self.title = ""
        self.dirty = True

        # Machine à états du parseur.
        self.state = "ground"
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._csi_private = ""
        self._csi_params = ""
        self._csi_inter = ""
        self._str_buffer = ""
        self._osc_seen_esc = False

    # -- construction de la grille ------------------------------------------

    def _blank_grid(self):
        return [[BLANK_CELL for _ in range(self.cols)]
                for _ in range(self.rows)]

    def _blank_row(self):
        return [BLANK_CELL for _ in range(self.cols)]

    # -- alimentation ---------------------------------------------------------

    def feed(self, data):
        """Décode des octets du PTY et fait avancer la machine à états."""
        text = self.decoder.decode(data)
        for ch in text:
            self._step(ch)
        self.dirty = True

    def _step(self, ch):
        state = self.state
        if state == "ground":
            if ch == "\x1b":
                self.state = "esc"
            elif ch < " ":
                self._control(ch)
            elif ch == "\x7f":
                pass
            else:
                self._print(ch)
        elif state == "esc":
            self._esc_dispatch(ch)
        elif state == "charset":
            # ESC ( X / ESC ) X : choix de jeu de caractères.
            if ch == "0":
                if self._charset_target == 0:
                    self.g0 = "0"
                else:
                    self.g1 = "0"
            elif ch in "B":
                if self._charset_target == 0:
                    self.g0 = "B"
                else:
                    self.g1 = "B"
            self.state = "ground"
        elif state == "esc_hash":
            if ch == "8":            # DECALN : remplissage de test
                self._decaln()
            self.state = "ground"
        elif state == "csi":
            self._csi_char(ch)
        elif state == "osc":
            if self._osc_seen_esc:
                self._osc_seen_esc = False
                if ch == "\\":
                    self._osc_end()
                    self.state = "ground"
                else:
                    self._str_buffer += "\x1b" + ch
            elif ch == "\x07":
                self._osc_end()
                self.state = "ground"
            elif ch == "\x1b":
                self._osc_seen_esc = True
            else:
                self._str_buffer += ch
        elif state == "str":
            # DCS, SOS, PM, APC : tout avaler jusqu'à ST (ESC \).
            if self._osc_seen_esc:
                self._osc_seen_esc = False
                if ch == "\\":
                    self.state = "ground"
            elif ch == "\x1b":
                self._osc_seen_esc = True
        # CAN et SUB interrompent toute séquence en cours.
        if ch in "\x18\x1a":
            self.state = "ground"
            self._osc_seen_esc = False

    # -- caractères et contrôles ---------------------------------------------

    def _translate(self, ch):
        charset = self.g1 if self.shift else self.g0
        if charset == "0" and 0x60 <= ord(ch) <= 0x7e:
            return DEC_SPECIAL[ord(ch)]
        return ch

    def _print(self, ch):
        # Caractère combinaisant : il se colle au précédent.
        if unicodedata.combining(ch):
            row = self._buffer()[self.y]
            cell = row[self.x]
            row[self.x] = (cell[0] + ch, cell[1], cell[2], cell[3], cell[4])
            return

        if self.wrap_pending:
            self.wrap_pending = False
            self.x = 0
            self._linefeed()
        if self.x >= self.cols:
            if self.wraparound:
                self.x = 0
                self._linefeed()
            else:
                self.x = self.cols - 1

        ch = self._translate(ch)
        self._last_char = ch
        wide = unicodedata.east_asian_width(ch) in ("W", "F")
        cell = (ch, self.fg, self.bg, self.attrs | self._link_bits,
                False)
        row = self._buffer()[self.y]
        row[self.x] = cell
        if wide:
            if self.x == self.cols - 1:
                # Pas la place d'un caractère large ici.
                row[self.x] = BLANK_CELL
                if self.wraparound:
                    self.x = 0
                    self._linefeed()
                    row = self._buffer()[self.y]
                    row[self.x] = cell
                else:
                    return
            row[self.x + 1] = ("", self.fg, self.bg,
                               self.attrs | self._link_bits, True)
            self.x += 2
        else:
            self.x += 1
        if self.x >= self.cols:
            if self.wraparound:
                self.wrap_pending = True
                self.x = self.cols - 1
            else:
                self.x = self.cols - 1

    def _control(self, ch):
        if ch == "\x07":            # BEL
            pass
        elif ch == "\x08":          # BS
            if self.x > 0:
                self.x -= 1
            self.wrap_pending = False
        elif ch == "\t":            # HT
            self._tab_forward()
        elif ch in "\n\v\f":        # LF, VT, FF
            self._linefeed()
        elif ch == "\r":            # CR
            self.x = 0
            self.wrap_pending = False
        elif ch == "\x0e":          # SO : G1
            self.shift = 1
        elif ch == "\x0f":          # SI : G0
            self.shift = 0

    def _tab_forward(self):
        stops = sorted(s for s in self.tabstops if s > self.x)
        if stops:
            self.x = min(stops[0], self.cols - 1)
        else:
            self.x = self.cols - 1
        self.wrap_pending = False

    def _tab_backward(self, n=1):
        for _ in range(n):
            stops = sorted(s for s in self.tabstops if s < self.x)
            self.x = stops[-1] if stops else 0
        self.wrap_pending = False

    def _buffer(self):
        return self.alt if self.alt is not None else self.grid

    # -- défilement -----------------------------------------------------------

    def _linefeed(self):
        if self.y == self.bottom:
            self._scroll_up(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def _scroll_up(self, n, region=None):
        top, bottom = region or (self.top, self.bottom)
        buf = self._buffer()
        n = min(n, bottom - top + 1)
        removed = buf[top:top + n]
        del buf[top:top + n]
        for _ in range(n):
            buf.insert(bottom, self._blank_row())
        # L'historique ne garde que l'écran principal.
        if self.alt is None and region is None:
            for row in removed:
                self.scrollback.append(row)
            if len(self.scrollback) > self.scrollback_limit:
                del self.scrollback[:len(self.scrollback) - self.scrollback_limit]

    def _scroll_down(self, n, region=None):
        top, bottom = region or (self.top, self.bottom)
        buf = self._buffer()
        n = min(n, bottom - top + 1)
        del buf[bottom + 1 - n:bottom + 1]
        for _ in range(n):
            buf.insert(top, self._blank_row())

    # -- séquences ESC ----------------------------------------------------------

    def _esc_dispatch(self, ch):
        self.state = "ground"
        if ch == "[":
            self.state = "csi"
            self._csi_private = ""
            self._csi_params = ""
            self._csi_inter = ""
        elif ch == "]":
            self.state = "osc"
            self._str_buffer = ""
            self._osc_seen_esc = False
        elif ch in "PX^_":
            self.state = "str"
            self._str_buffer = ""
            self._osc_seen_esc = False
        elif ch in "()*+":
            self.state = "charset"
            self._charset_target = "()*+".index(ch) if ch in "()" else 0
        elif ch == "7":             # DECSC : sauvegarde du curseur
            self._save_cursor()
        elif ch == "8":             # DECRC : restauration
            self._restore_cursor()
        elif ch == "D":             # IND
            self._linefeed()
        elif ch == "E":             # NEL
            self.x = 0
            self._linefeed()
        elif ch == "M":             # RI : ligne précédente
            if self.y == self.top:
                self._scroll_down(1)
            elif self.y > 0:
                self.y -= 1
        elif ch == "H":             # HTS
            self.tabstops.add(self.x)
        elif ch == "c":             # RIS : réinitialisation complète
            self._reset()
        elif ch == "Z":             # DECID : identification
            self.reply(b"\x1b[?1;2c")
        elif ch == "#":
            self.state = "esc_hash"
        elif ch in "=>":            # pavé numérique : sans effet ici
            pass

    def _reset(self):
        self.grid = self._blank_grid()
        self.alt = None
        self.scrollback = []
        self.x = 0
        self.y = 0
        self.fg = None
        self.bg = None
        self.attrs = 0
        self._link_bits = 0
        self.wrap_pending = False
        self.cursor_visible = True
        self.top = 0
        self.bottom = self.rows - 1
        self.origin_mode = False
        self.wraparound = True
        self.g0 = "B"
        self.g1 = "B"
        self.shift = 0
        self.tabstops = set(range(8, self.cols, 8))

    def _decaln(self):
        for row in self._buffer():
            for i in range(self.cols):
                row[i] = ("E", None, None, 0, False)

    def _save_cursor(self):
        self.saved = (self.x, self.y, self.fg, self.bg, self.attrs)

    def _restore_cursor(self):
        self.x, self.y, self.fg, self.bg, self.attrs = self.saved
        self.x = min(self.x, self.cols - 1)
        self.y = min(self.y, self.rows - 1)
        self.wrap_pending = False

    # -- séquences CSI ----------------------------------------------------------

    def _csi_char(self, ch):
        if ch in "<=>?":
            if not self._csi_params:
                self._csi_private = ch
            return
        if ch.isdigit() or ch in ";:":
            self._csi_params += ch
            return
        if "\x20" <= ch <= "\x2f":
            self._csi_inter += ch
            return
        if "\x40" <= ch <= "\x7e":
            self.state = "ground"
            self._csi_dispatch(ch)

    def _params(self, default=0):
        """Liste des paramètres numériques, séparés par « ; »."""
        if not self._csi_params:
            return [default]
        out = []
        for part in self._csi_params.split(";"):
            head = part.split(":")[0]
            if head == "":
                out.append(default)
            else:
                try:
                    out.append(int(head))
                except ValueError:
                    out.append(default)
        return out

    def _sgr_groups(self):
        """Paramètres SGR découpés en groupes, les « : » conservés.

        Chaque groupe est une liste d'entiers, le premier étant la valeur
        principale et les suivants ses sous-paramètres (38:5:n, 4:3…).
        """
        if not self._csi_params:
            return [[0]]
        groups = []
        current = []
        for part in self._csi_params.split(";"):
            if part == "":
                current.append(0)
            else:
                for sub in part.split(":"):
                    try:
                        current.append(int(sub))
                    except ValueError:
                        current.append(0)
            groups.append(current)
            current = []
        return groups

    def _csi_dispatch(self, ch):
        params = self._params(1)
        buf = self._buffer()

        if ch == "@" and not self._csi_private:      # ICH
            n = min(params[0], self.cols - self.x)
            row = buf[self.y]
            row[self.x + n:] = row[self.x:self.cols - n]
            row[self.x:self.x + n] = [BLANK_CELL] * n
        elif ch == "A":                              # CUU
            n = params[0]
            if self.y >= self.top:
                self.y = max(self.top, self.y - n)
            else:
                self.y = max(0, self.y - n)
            self.wrap_pending = False
        elif ch in "Be":                             # CUD
            n = params[0]
            if self.y <= self.bottom:
                self.y = min(self.bottom, self.y + n)
            else:
                self.y = min(self.rows - 1, self.y + n)
            self.wrap_pending = False
        elif ch == "C" or ch == "a":                 # CUF
            self.x = min(self.cols - 1, self.x + params[0])
            self.wrap_pending = False
        elif ch == "D":                              # CUB
            self.x = max(0, self.x - params[0])
            self.wrap_pending = False
        elif ch == "E":                              # CNL
            self.x = 0
            self.y = min(self.bottom, self.y + params[0])
        elif ch == "F":                              # CPL
            self.x = 0
            self.y = max(self.top, self.y - params[0])
        elif ch in "G`":                             # CHA
            self.x = min(self.cols - 1, max(0, params[0] - 1))
            self.wrap_pending = False
        elif ch == "H" or ch == "f":                 # CUP / HVP
            row = params[0] if len(params) > 0 else 1
            col = params[1] if len(params) > 1 else 1
            self._move_to(row, col)
        elif ch == "I":                              # CHT
            for _ in range(params[0]):
                self._tab_forward()
        elif ch == "Z":                              # CBT
            self._tab_backward(params[0])
        elif ch == "d":                              # VPA
            row = params[0]
            if self.origin_mode:
                self.y = min(self.bottom, max(self.top, self.top + row - 1))
            else:
                self.y = min(self.rows - 1, max(0, row - 1))
            self.wrap_pending = False
        elif ch == "J":                              # ED
            self._erase_display(self._params(0)[0])
        elif ch == "K":                              # EL
            self._erase_line(self._params(0)[0])
        elif ch == "L":                              # IL
            n = min(params[0], self.bottom - self.y + 1)
            if self.top <= self.y <= self.bottom:
                buf[self.bottom + 1 - n:] = []
                buf[self.y:self.y] = [self._blank_row() for _ in range(n)]
                self.x = 0
                self.wrap_pending = False
        elif ch == "M":                              # DL
            n = min(params[0], self.bottom - self.y + 1)
            if self.top <= self.y <= self.bottom:
                del buf[self.y:self.y + n]
                buf[self.bottom + 1 - n:self.bottom + 1] = \
                    [self._blank_row() for _ in range(n)]
                self.x = 0
                self.wrap_pending = False
        elif ch == "P":                              # DCH
            n = min(params[0], self.cols - self.x)
            row = buf[self.y]
            row[self.x:self.cols - n] = row[self.x + n:]
            row[self.cols - n:] = [BLANK_CELL] * n
        elif ch == "S":                              # SU
            self._scroll_up(params[0])
        elif ch == "T":                              # SD
            self._scroll_down(params[0])
        elif ch == "X":                              # ECH
            n = min(params[0], self.cols - self.x)
            row = buf[self.y]
            row[self.x:self.x + n] = [BLANK_CELL] * n
        elif ch == "g":                              # TBC
            mode = self._params(0)[0]
            if mode == 0:
                self.tabstops.discard(self.x)
            elif mode == 3:
                self.tabstops.clear()
        elif ch == "h" or ch == "l":
            self._set_modes(self._params(0), ch == "h")
        elif ch == "m" and not self._csi_private:    # SGR
            self._sgr(self._sgr_groups())
        elif ch == "n":                              # DSR
            mode = self._params(0)[0]
            private = self._csi_private == "?"
            if mode == 5 and not private:
                self.reply(b"\x1b[0n")
            elif mode == 6:
                # DSR 6 : CSI l;c R ; DECXCPR (CSI ? 6 n) : CSI ? l;c R.
                # Avec DECOM, la ligne est relative à la région.
                row = self.y - (self.top if self.origin_mode else 0) + 1
                self.reply(("\x1b[%s%d;%dR" % ("?" if private else "", row,
                                                self.x + 1)).encode())
            elif private and mode == 15:
                self.reply(b"\x1b[?13n")            # pas d'imprimante
            elif private and mode == 25:
                self.reply(b"\x1b[?20n")            # touches non définies
            elif private and mode == 26:
                self.reply(b"\x1b[?27;1;0;0n")      # clavier nord-américain
        elif ch == "r":                              # DECSTBM
            top = params[0] if params and params[0] else 1
            bottom = params[1] if len(params) > 1 and params[1] else self.rows
            if 1 <= top < bottom <= self.rows:
                self.top = top - 1
                self.bottom = bottom - 1
                self._move_to(1, 1)
        elif ch == "s" and not self._csi_private:    # sauvegarde ANSI
            self._save_cursor()
        elif ch == "u" and not self._csi_private:    # restauration ANSI
            self._restore_cursor()
        elif ch == "c":                              # DA1 / DA2
            if self._csi_private == ">":
                self.reply(b"\x1b[>0;95;0c")
            elif not self._csi_params:
                self.reply(b"\x1b[?1;2c")
        elif ch == "t":                              # manœuvres de fenêtre
            mode = self._params(0)[0]
            if mode == 18:
                self.reply(
                    ("\x1b[8;%d;%dt" % (self.rows, self.cols)).encode()
                )
        elif ch == "q":
            if self._csi_private == ">" and self._params(0)[0] == 0:
                self.reply(b"\x1bP>|pdterm\x1b\\")    # XTVERSION
            # DECSCUSR (style de curseur) : ignoré
        elif ch == "p" and self._csi_inter == "$":   # DECRQM
            ps = self._params(0)[0]
            self.reply(("\x1b[%s%d;%d$y" % (
                "?" if self._csi_private == "?" else "", ps,
                self._mode_state(ps, self._csi_private == "?"))).encode())
        elif ch == "b" and not self._csi_private:    # REP
            if self._last_char:
                n = min(params[0], self.cols * self.rows)
                for _ in range(n):
                    self._print(self._last_char)

    def _move_to(self, row, col):
        if self.origin_mode:
            self.y = min(self.bottom,
                         max(self.top, self.top + row - 1))
        else:
            self.y = min(self.rows - 1, max(0, row - 1))
        self.x = min(self.cols - 1, max(0, col - 1))
        self.wrap_pending = False

    def _erase_display(self, mode):
        buf = self._buffer()
        if mode == 0:
            self._erase_line(0)
            for row in buf[self.y + 1:]:
                for i in range(self.cols):
                    row[i] = BLANK_CELL
        elif mode == 1:
            self._erase_line(1)
            for row in buf[:self.y]:
                for i in range(self.cols):
                    row[i] = BLANK_CELL
        elif mode in (2, 3):
            for row in buf:
                for i in range(self.cols):
                    row[i] = BLANK_CELL
            if mode == 3 and self.alt is None:
                self.scrollback = []

    def _erase_line(self, mode):
        row = self._buffer()[self.y]
        if mode == 0:
            for i in range(self.x, self.cols):
                row[i] = BLANK_CELL
        elif mode == 1:
            for i in range(self.x + 1):
                row[i] = BLANK_CELL
        elif mode == 2:
            for i in range(self.cols):
                row[i] = BLANK_CELL

    # -- modes DEC ----------------------------------------------------------------

    def _set_modes(self, params, on):
        if self._csi_private == "?":
            for p in params:
                self._dec_mode(p, on)
            return
        # SM/RM ANSI : rien d'indispensable pour nos clients.

    def _dec_mode(self, p, on):
        if p == 1:                 # touches de curseur applicatives
            self.app_cursor = on
        elif p == 6:               # DECOM : origine dans la région
            self.origin_mode = on
            if on:
                self._move_to(1, 1)
        elif p == 7:               # retour à la ligne automatique
            self.wraparound = on
        elif p == 25:              # visibilité du curseur
            self.cursor_visible = on
        elif p == 47:
            self._alt_screen(enter=on)
        elif p == 1047:
            self._alt_screen(enter=on)
        elif p == 1048:
            if on:
                self._save_cursor()
            else:
                self._restore_cursor()
        elif p == 1049:
            if on:
                self._save_cursor()
                self._alt_screen(enter=True)
            else:
                self._alt_screen(enter=False)
                self._restore_cursor()
        elif p == 2004:            # collage entre crochets
            self.bracketed_paste = on
        elif p == 1004:            # suivi du focus : CSI I / CSI O
            self.focus_events = on
        elif p == 2026:            # sortie synchronisée
            if on:
                if self._sync is None:
                    buf = self._buffer()
                    self._sync = (time.monotonic(),
                                  [list(r) for r in buf],
                                  self.alt is not None,
                                  len(self.scrollback))
                else:
                    self._sync = (time.monotonic(),) + self._sync[1:]
            else:
                self._sync = None
        elif p in (1000, 1002, 1003, 1005, 1006, 1015):
            if on:
                self.mouse_modes.add(p)
            else:
                self.mouse_modes.discard(p)
        # Autres modes : ignorés.

    def _mode_state(self, p, dec):
        """Réponse DECRQM : 1 actif, 2 inactif, 0 mode inconnu.

        Seuls les modes réellement pris en charge sont déclarés : un
        mode ignoré (par exemple 2027, regroupement des graphèmes, ou
        1016, souris en pixels) répond 0, pour que l'application s'en
        passe plutôt que de supposer un comportement absent.
        """
        if not dec:
            return 0
        states = {
            1: self.app_cursor, 6: self.origin_mode, 7: self.wraparound,
            25: self.cursor_visible, 47: self.alt is not None,
            1047: self.alt is not None, 1049: self.alt is not None,
            1004: self.focus_events, 2004: self.bracketed_paste,
            2026: self._sync is not None,
        }
        for m in (1000, 1002, 1003, 1005, 1006, 1015):
            states[m] = m in self.mouse_modes
        if p not in states:
            return 0
        return 1 if states[p] else 2

    @property
    def syncing(self):
        """Vrai pendant un bloc synchronisé (mode 2026) non expiré."""
        return (self._sync is not None
                and time.monotonic() - self._sync[0] < SYNC_TIMEOUT)

    def _alt_screen(self, enter):
        """Bascule entre l'écran principal et l'écran alternatif.

        L'écran alternatif démarre vide et ne garde pas d'historique ; sa
        fermeture redonne la main à l'écran principal tel qu'il était.
        """
        if enter:
            if self.alt is None:
                self.alt = self._blank_grid()
                self.top = 0
                self.bottom = self.rows - 1
                self.wrap_pending = False
        else:
            if self.alt is not None:
                self.alt = None
                self.top = 0
                self.bottom = self.rows - 1
                self.wrap_pending = False

    # -- SGR ------------------------------------------------------------------------

    def _sgr(self, groups):
        if not groups:
            groups = [[0]]
        i = 0
        while i < len(groups):
            g = groups[i]
            p = g[0]
            if p == 0:
                self.fg = None
                self.bg = None
                self.attrs = 0
            elif p == 1:
                self.attrs |= BOLD
            elif p == 2:
                self.attrs |= DIM
            elif p == 3:
                self.attrs |= ITALIC
            elif p == 4:
                if len(g) > 1:
                    if g[1] == 0:
                        self.attrs &= ~UNDERLINE
                    else:
                        self.attrs |= UNDERLINE
                else:
                    self.attrs |= UNDERLINE
            elif p == 5:
                self.attrs |= BLINK
            elif p == 7:
                self.attrs |= REVERSE
            elif p == 8:
                self.attrs |= INVISIBLE
            elif p == 9:
                self.attrs |= STRIKE
            elif p == 21:
                self.attrs |= UNDERLINE
            elif p == 22:
                self.attrs &= ~(BOLD | DIM)
            elif p == 23:
                self.attrs &= ~ITALIC
            elif p == 24:
                self.attrs &= ~UNDERLINE
            elif p == 25:
                self.attrs &= ~BLINK
            elif p == 27:
                self.attrs &= ~REVERSE
            elif p == 28:
                self.attrs &= ~INVISIBLE
            elif p == 29:
                self.attrs &= ~STRIKE
            elif 30 <= p <= 37:
                self.fg = p - 30
            elif p == 38:
                self.fg, i = self._extended_color(groups, i)
            elif p == 39:
                self.fg = None
            elif 40 <= p <= 47:
                self.bg = p - 40
            elif p == 48:
                self.bg, i = self._extended_color(groups, i)
            elif p == 49:
                self.bg = None
            elif p == 58:
                # Couleur de soulignement : lue pour consommer ses
                # paramètres, mais non rendue.
                _, i = self._extended_color(groups, i)
            elif p in (53, 55, 59):
                pass                 # surlignage, couleur de soulignement
            elif 90 <= p <= 97:
                self.fg = p - 90 + 8
            elif 100 <= p <= 107:
                self.bg = p - 100 + 8
            i += 1

    def _extended_color(self, groups, i):
        """Couleur étendue 38/48 : rend (couleur, dernier indice consommé).

        Les deux écritures sont acceptées : « 38;5;n » et « 38:5:n » (de
        même pour « 2;r;g;b »), les sous-paramètres étant alors soit dans
        le même groupe, soit dans les groupes suivants.
        """
        g = groups[i]
        if len(g) >= 2 and g[1] == 5 and len(g) >= 3:
            return min(255, max(0, g[2])), i
        if len(g) >= 2 and g[1] == 2:
            if len(g) >= 6:      # 38:2:cs:r:g:b — espace ignoré
                return (min(255, g[3]), min(255, g[4]), min(255, g[5])), i
            if len(g) >= 5:
                return (min(255, g[2]), min(255, g[3]), min(255, g[4])), i
            return None, i
        # Écriture à points-virgules : les paramètres suivants sont des
        # groupes indépendants qu'il faut consommer ici.
        if i + 1 < len(groups) and groups[i + 1][0] == 5:
            if i + 2 < len(groups):
                return min(255, max(0, groups[i + 2][0])), i + 2
            return None, i + 1
        if i + 1 < len(groups) and groups[i + 1][0] == 2:
            if i + 4 < len(groups):
                rgb = tuple(min(255, max(0, groups[i + 2 + k][0]))
                            for k in range(3))
                return rgb, i + 4
            if i + 5 < len(groups):   # avec espace colorimétrique
                rgb = tuple(min(255, max(0, groups[i + 3 + k][0]))
                            for k in range(3))
                return rgb, i + 5
            return None, i + 1
        return None, i

    # -- OSC ------------------------------------------------------------------------

    def _osc_end(self):
        text = self._str_buffer
        self._str_buffer = ""
        if ";" in text:
            code, _, arg = text.partition(";")
        else:
            code, arg = text, ""
        try:
            num = int(code)
        except ValueError:
            return
        if num in (0, 1, 2):
            self.title = arg
            if self.title_cb:
                self.title_cb(arg)
        elif num in (10, 11) and arg == "?":
            if num == 10:
                self.reply(b"\x1b]10;rgb:ffff/ffff/ffff\x1b\\")
            else:
                self.reply(b"\x1b]11;rgb:0000/0000/0000\x1b\\")
        elif num == 8:
            # OSC 8 ; params ; adresse — adresse vide : fin du lien.
            self._set_link(arg.partition(";")[2])
        # OSC 52 (presse-papiers) et autres : ignorés.

    def _set_link(self, uri):
        """Lien courant des caractères suivants (vide : aucun).

        Les adresses sont numérotées ; au-delà de LINK_MAX liens
        distincts la numérotation reprend au début (un vieux lien perd
        alors son adresse, il n'est simplement plus cliquable).
        """
        uri = uri.strip()
        if not uri or len(uri) > 2048:
            self._link_bits = 0
            return
        ident = self._link_ids.get(uri)
        if ident is None:
            ident = self._link_next
            self._link_next = ident % (LINK_MAX - 1) + 1
            old = self.links.get(ident)
            if old is not None:
                self._link_ids.pop(old, None)
            self.links[ident] = uri
            self._link_ids[uri] = ident
        self._link_bits = ident << LINK_SHIFT

    def link_of(self, cell):
        """Adresse OSC 8 de la cellule, ou None."""
        ident = cell[3] >> LINK_SHIFT
        return self.links.get(ident) if ident else None

    # -- redimensionnement ------------------------------------------------------------

    def resize(self, cols, rows):
        if cols == self.cols and rows == self.rows:
            return
        buffers = (self.grid, self.alt) if self.alt is not None else (self.grid,)
        for buf in buffers:
            for row in buf:
                if cols < self.cols:
                    del row[cols:]
                else:
                    row.extend(BLANK_CELL for _ in range(cols - self.cols))
            if rows < len(buf):
                del buf[rows:]
            else:
                # Nouvelles lignes à la NOUVELLE largeur : self.cols n'est
                # pas encore mis à jour, _blank_row() serait trop court.
                while len(buf) < rows:
                    buf.append([BLANK_CELL for _ in range(cols)])
        self.cols = cols
        self.rows = rows
        self.x = min(self.x, cols - 1)
        self.y = min(self.y, rows - 1)
        self.top = 0
        self.bottom = rows - 1
        self.saved = (min(self.saved[0], cols - 1),
                      min(self.saved[1], rows - 1)) + self.saved[2:]
        self.tabstops = set(range(8, cols, 8))
        self.dirty = True

    # -- accès pour l'interface ---------------------------------------------------------

    def visible_lines(self, offset=0):
        """Lignes affichables : historique puis écran courant.

        offset vaut 0 pour l'écran vivant, n pour remonter de n lignes
        dans l'historique. En écran alternatif, il n'y a pas d'historique.
        """
        if self.syncing:
            # Bloc synchronisé : l'écran tel qu'il était à son début.
            _, grid, alt, n_scroll = self._sync
            if alt:
                return list(grid)
            lines = list(self.scrollback[:n_scroll]) + list(grid)
            return lines[:-offset] if offset > 0 else lines
        if self.alt is not None:
            return list(self.alt)
        lines = list(self.scrollback) + list(self.grid)
        if offset > 0:
            lines = lines[:-offset]
        return lines

    def cell(self, x, y, offset=0):
        """Cellule affichée en (x, y), offset d'historique compris."""
        lines = self.visible_lines(offset)
        if y < 0 or y >= len(lines) or x < 0 or x >= self.cols:
            return BLANK_CELL
        line = lines[y]
        # Les lignes d'historique gardent leur ancienne largeur : au-delà,
        # c'est du vide.
        return line[x] if x < len(line) else BLANK_CELL

    def row_text(self, y, offset=0):
        """Texte de la ligne y (sans les cellules de continuation)."""
        lines = self.visible_lines(offset)
        if y < 0 or y >= len(lines):
            return ""
        return "".join(c[0] for c in lines[y] if not c[4])

    # -- entrée -----------------------------------------------------------------------------

    def paste(self, text):
        """Texte collé, enveloppé si le mode 2004 est actif."""
        if self.bracketed_paste:
            return ("\x1b[200~" + text + "\x1b[201~").encode()
        return text.encode()

    def cursor_key(self, base, app_base):
        """Séquence d'une touche de curseur, selon le mode applicatif."""
        return (app_base if self.app_cursor else base).encode()

    def mouse_enabled(self):
        return bool(self.mouse_modes & {1000, 1002, 1003})

    def encode_mouse(self, button, col, row, release=False, motion=False):
        """Encode un événement souris pour l'application hôte.

        `button` vaut 0-2 (boutons), 3 (mouvement sans bouton) ou 64/65
        (molette). Utilise le format SGR (1006), sinon urxvt (1015), sinon
        le format X10.
        """
        col = max(1, min(col + 1, self.cols))
        row = max(1, min(row + 1, self.rows))
        if 1006 in self.mouse_modes:
            b = button + (32 if motion else 0)
            final = "m" if release else "M"
            return ("\x1b[<%d;%d;%d%s" % (b, col, row, final)).encode()
        if 1015 in self.mouse_modes:
            b = button + (32 if motion else 0)
            if release and button <= 2:
                b = 3
            return ("\x1b[<%d;%d;%dM" % (b, col, row)).encode()
        b = button + (32 if motion else 0)
        if release:
            b = 3
        return ("\x1b[M" + chr(32 + b) + chr(32 + col) + chr(32 + row)).encode()
