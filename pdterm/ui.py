"""Interface plein écran de pdterm, en curses.

Disposition : la colonne de gauche porte les workspaces en haut, les
agents au milieu et la planification en bas ; tout le reste de l'écran
rend le terminal de l'agent affiché ; une barre d'état occupe la
dernière ligne avec les actions et un bouton « Quitter » cliquable.

Les sections sont séparées par des filets en double trait (═ ║). Chaque
ligne de titre s'écrit ═ TITRE ═══, et les coins et jonctions (╦ ╩ ╠ ╣ ╬)
se déduisent des filets voisins : voir _draw_rules.

Ctrl+C et Ctrl+Z ne quittent jamais l'application (mode raw) : ils sont
transmis au PTY uniquement quand le terminal a le focus. La souris gère
la molette (historique ou application), la sélection et le collage.
"""

import base64
import curses
import os
import re
import shlex
import signal
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import deque

from . import vt
from .scroll import (SCROLL_THUMB, SCROLL_TRACK, Scroller,  # noqa: E402
                     content_width)
from .scroll import scrollbar_cells as _scrollbar_cells  # noqa: E402
from .scroll import scrollbar_offset as _scrollbar_offset  # noqa: E402
from .scroll import scrollbar_thumb as _scrollbar_thumb  # noqa: E402
from .scroll import scrollbar_top as _scrollbar_top  # noqa: E402
from .notify import (NotificationHub, default_path,  # noqa: E402
                     start_notify_server)
from .session import (Session, launch_exit_code, launch_log_dir,  # noqa: E402
                      list_launches, migrate_log_dir, read_launch_tail)

LEFT_WIDTH = 24
SCROLL_STEP = 3

# Écart maximal entre deux clics sur un agent pour un double clic.
DOUBLE_CLICK_DELAY = 0.4

# Fin de journal lue pour l'affichage : la molette défile dans ces
# lignes, au-delà il faut ouvrir le fichier.
JOURNAL_TAIL_BYTES = 262144

# Séquences d'échappement que curses ne traduit pas toujours : en mode
# clavier (smkx) il n'attend que les formes du mode application (\EOA…),
# mais certains terminaux envoient les formes normales (\E[A…). On les
# traduit soi-même vers les codes curses logiques.
# Attente (ms) de la suite d'une séquence après un Échap.
ESC_DELAY_MS = 50

ESCAPE_KEYS = {
    "\x1b[Z": curses.KEY_BTAB,
    "\x1b[A": curses.KEY_UP, "\x1bOA": curses.KEY_UP,
    "\x1b[B": curses.KEY_DOWN, "\x1bOB": curses.KEY_DOWN,
    "\x1b[C": curses.KEY_RIGHT, "\x1bOC": curses.KEY_RIGHT,
    "\x1b[D": curses.KEY_LEFT, "\x1bOD": curses.KEY_LEFT,
    "\x1b[H": curses.KEY_HOME, "\x1bOH": curses.KEY_HOME,
    "\x1b[F": curses.KEY_END, "\x1bOF": curses.KEY_END,
    "\x1b[2~": curses.KEY_IC,
    "\x1b[3~": curses.KEY_DC,
    "\x1b[5~": curses.KEY_PPAGE,
    "\x1b[6~": curses.KEY_NPAGE,
}

# Collage entre crochets (mode 2004) : marqueurs d'ouverture et de
# fermeture envoyés par le terminal autour du texte du presse-papiers.
PASTE_START = "\x1b[200~"
PASTE_END = "\x1b[201~"


# Touches modifiées (Ctrl, Alt…) que ncurses reconnaît grâce à terminfo
# (kLFT5 = Ctrl+Gauche…) et rend sous forme de codes sans nom fixe : on
# les retraduit en séquences xterm pour le PTY.
_MODIFIED_LETTERS = {"LFT": "D", "RIT": "C", "UP": "A", "DN": "B",
                     "HOM": "H", "END": "F"}
_MODIFIED_TILDE = {"IC": 2, "DC": 3, "PRV": 5, "NXT": 6}


def _modified_key_sequence(name):
    """Séquence xterm d'une touche terminfo modifiée (« kLFT5 »), ou
    None : \x1b[1;5D pour Ctrl+Gauche, \x1b[3;5~ pour Ctrl+Suppr…"""
    if isinstance(name, bytes):
        name = name.decode("ascii", "replace")
    m = re.fullmatch(r"k(LFT|RIT|UP|DN|HOM|END|IC|DC|PRV|NXT)([2-8])",
                     name or "")
    if not m:
        return None
    key, mod = m.groups()
    if key in _MODIFIED_LETTERS:
        return ("\x1b[1;%s%s" % (mod, _MODIFIED_LETTERS[key])).encode()
    return ("\x1b[%d;%s~" % (_MODIFIED_TILDE[key], mod)).encode()


def _word_move(text, pos, step):
    """Position du curseur après un saut d'un mot (step : -1 ou 1).

    Comme readline : on passe les séparateurs, puis les lettres et
    chiffres, jusqu'au début (à gauche) ou à la fin (à droite) du mot.
    """
    def alnum_at(p):
        return text[p if step > 0 else p - 1].isalnum()

    end = len(text) if step > 0 else 0
    while pos != end and not alnum_at(pos):
        pos += step
    while pos != end and alnum_at(pos):
        pos += step
    return pos


def _word_step(ch):
    """-1 pour Ctrl+Gauche, 1 pour Ctrl+Droite, 0 sinon. La touche
    arrive en code curses (kLFT5…) ou en séquence xterm brute."""
    if isinstance(ch, int):
        try:
            ch = _modified_key_sequence(curses.keyname(ch))
        except (curses.error, ValueError, OverflowError):
            return 0
    elif isinstance(ch, str):
        ch = ch.encode()
    return {b"\x1b[1;5D": -1, b"\x1b[1;5C": 1}.get(ch, 0)


def _paste_text(text):
    """Texte collé adapté à un champ de formulaire.

    Tabulations en espaces, caractères de contrôle retirés : coller ne
    doit ni valider la boîte (fin de ligne), ni l'annuler (échappement),
    ni y déclencher une commande. Les marqueurs résiduels du mode 2004
    sont retirés aussi (collage reçu sans négociation préalable).
    """
    text = text.replace(PASTE_START, "").replace(PASTE_END, "")
    text = text.replace("\t", " ")
    return "".join(c for c in text
                   if 32 <= ord(c) < 127 or ord(c) > 160)

# Les 16 couleurs de base, valeurs xterm, pour les terminaux 8 couleurs.
BASE_16 = [
    (0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0),
    (0, 0, 238), (205, 0, 205), (0, 205, 205), (229, 229, 229),
    (127, 127, 127), (255, 0, 0), (0, 255, 0), (255, 255, 0),
    (92, 92, 255), (255, 0, 255), (0, 255, 255), (255, 255, 255),
]


def _index_to_rgb(idx):
    """Couleur xterm 256 → (r, g, b)."""
    if idx is None:
        return None
    if idx < 16:
        return BASE_16[idx]
    if idx < 232:
        idx -= 16
        conv = lambda v: 0 if v == 0 else 55 + 40 * v
        return (conv(idx // 36), conv((idx // 6) % 6), conv(idx % 6))
    if idx < 256:
        v = 8 + (idx - 232) * 10
        return (v, v, v)
    return None


def _to_palette(idx, n):
    """Ramène un indice 256 couleurs à la palette disponible (8 ou 16)."""
    if idx is None:
        return -1
    if n >= 256 or idx < n:
        return idx
    rgb = _index_to_rgb(idx)
    base = BASE_16[:n]
    best = min(range(len(base)),
               key=lambda i: sum((rgb[k] - base[i][k]) ** 2 for k in range(3)))
    return best


def _parse_env(text):
    """Analyse des affectations « VAR=valeur » séparées par des espaces.

    Renvoie (dict, None) — dict vide ramené à None — ou (None, erreur).
    """
    env = {}
    for tok in text.split():
        key, sep, value = tok.partition("=")
        if not sep or not key:
            return None, "env : affectation invalide « %s »" % tok
        env[key] = value
    return (env or None), None


# Questions posées par un agent qui attend une réponse : invites y/n,
# menus de confirmation (claude, opencode, vibe…). Cherchées dans les
# dernières lignes non vides de l'écran, seulement quand l'agent est
# au repos.
WAITING_PATTERNS = re.compile(
    r"\(y/n\)|\[y/n\]|\(yes/no\)|\[yes/no\]|\by/n\b"
    r"|do you want to|would you like to|proceed\s*\?|continue\s*\?"
    r"|press enter|\ballow\b.*\?|\bapprove\b|\u276f\s*1\.",
    re.IGNORECASE)
WAITING_LINES = 12

# Activité des agents : un passage au repos n'est confirmé qu'après ce
# délai (la sortie arrive par rafales), et n'est notifié qu'après un
# travail d'au moins ACTIVITY_MIN_BUSY secondes.
ACTIVITY_IDLE_CONFIRM = 2.0
ACTIVITY_MIN_BUSY = 5.0


def _screen_waiting(lines):
    """Vrai si les dernières lignes non vides de l'écran posent une
    question à l'utilisateur. `lines` : lignes de cellules de
    l'émulateur (le premier champ d'une cellule est son caractère)."""
    texts = []
    for row in reversed(lines):
        text = "".join(c[0] for c in row).strip()
        if text:
            texts.append(text)
            if len(texts) >= WAITING_LINES:
                break
    return any(WAITING_PATTERNS.search(t) for t in texts)


# Liens du terminal : adresses reconnues dans le texte affiché, et
# chemins « fichier:ligne[:colonne] » (compilateurs, traces, grep…).
URL_RE = re.compile(r"(?:https?://|mailto:)[^\s<>\"'`]+")
URL_TRAIL = ".,;:!?)]}>'\""
PATH_RE = re.compile(
    r"(?<![\w/.~-])((?:~|\.{1,2})?/?(?:[\w.@+-]+/)*[\w.@+-]*[\w@+-]"
    r"(?:\.\w+)?)(?::(\d+))?(?::(\d+))?")
OPEN_SCHEMES = ("http://", "https://", "mailto:")


def _row_text(row, width):
    """Texte d'une ligne de cellules, une colonne par caractère (la
    seconde colonne d'un caractère large devient une espace)."""
    return "".join((c[0] or " ") if i < len(row) else " "
                   for i, c in enumerate(row[:width]))


# Caractères qui bornent un mot au double clic, en plus des blancs.
# « / . - _ ~ : » n'en sont pas : chemins et adresses restent entiers.
WORD_DELIMITERS = frozenset("\"'`()[]{}<>|;,=&\u2502")


def _word_span(row, col):
    """Colonnes (début, fin) du mot sous `col` dans une ligne de
    cellules, ou None sur un blanc ou un séparateur."""
    def in_word(i):
        cell = row[i]
        if cell[4]:                 # seconde colonne d'un caractère large
            return i > 0 and in_word(i - 1)
        ch = cell[0]
        return bool(ch.strip()) and ch not in WORD_DELIMITERS

    if not 0 <= col < len(row) or not in_word(col):
        return None
    start = end = col
    while start > 0 and in_word(start - 1):
        start -= 1
    while end + 1 < len(row) and in_word(end + 1):
        end += 1
    return start, end


def _link_in_text(text, col, resolve):
    """Lien sous la colonne `col` d'une ligne de texte.

    Renvoie ("url", adresse), ("file", chemin, ligne, colonne) ou None.
    `resolve(chemin)` donne le chemin absolu d'un fichier existant ou
    None : un mot n'est un chemin que s'il désigne un fichier.
    """
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip(URL_TRAIL)
        if m.start() <= col < m.start() + len(url):
            return ("url", url)
    for m in PATH_RE.finditer(text):
        if not m.start() <= col < m.end():
            continue
        path = resolve(m.group(1))
        if path is None:
            continue
        line = int(m.group(2)) if m.group(2) else None
        column = int(m.group(3)) if m.group(3) else None
        return ("file", path, line, column)
    return None


def _open_command(path, line, column, editor=None):
    """Commande qui ouvre `path` : le modèle de PDTERM_EDITOR
    ({file}, {line}, {column}) s'il est défini, sinon l'ouvreur du
    système (sans numéro de ligne)."""
    editor = os.environ.get("PDTERM_EDITOR") if editor is None else editor
    if editor:
        args = [a.replace("{file}", path).replace("{line}", str(line or 1))
                .replace("{column}", str(column or 1))
                for a in shlex.split(editor)]
        if not any("{file}" in a for a in shlex.split(editor)):
            args.append(path)
        return args
    if sys.platform == "darwin":
        return ["open", path]
    if sys.platform.startswith("win"):
        return None                 # os.startfile, voir _open_target
    return ["xdg-open", path]


def _clean_title(title, name=""):
    """Titre de fenêtre d'un agent (OSC 0/2) prêt à l'affichage : sans
    caractères de contrôle, espaces réduites ; vide s'il n'apporte rien
    (absent ou identique au nom de l'agent)."""
    text = "".join(c if c.isprintable() else " " for c in title or "")
    text = " ".join(text.split())
    return "" if text == name else text


def _separator_char(above, below):
    """Caractère de l'intercalaire entre deux éléments d'une liste.

    ▀ prolonge vers le bas l'élément surligné au-dessus, ▄ prolonge
    vers le haut celui d'en dessous, █ quand les deux le sont, espace
    sinon.
    """
    if above and below:
        return "\u2588"
    if above:
        return "\u2580"
    if below:
        return "\u2584"
    return " "


# Filets en double trait : caract\u00e8re d'une cellule selon les filets qui
# la touchent, dans l'ordre (haut, bas, gauche, droite). Les coins et les
# jonctions s'en d\u00e9duisent : \u2554 \u2557 \u255a \u255d pour un angle, \u2560 \u2563 \u2566 \u2569 pour un T,
# \u256c pour un croisement.
_BOX_CHARS = {
    (False, False, True, False): "\u2550",
    (False, False, False, True): "\u2550",
    (False, False, True, True): "\u2550",
    (True, False, False, False): "\u2551",
    (False, True, False, False): "\u2551",
    (True, True, False, False): "\u2551",
    (False, True, False, True): "\u2554",
    (False, True, True, False): "\u2557",
    (True, False, False, True): "\u255a",
    (True, False, True, False): "\u255d",
    (True, True, False, True): "\u2560",
    (True, True, True, False): "\u2563",
    (False, True, True, True): "\u2566",
    (True, False, True, True): "\u2569",
    (True, True, True, True): "\u256c",
}


def _box_char(up, down, left, right, vertical=False):
    """Caract\u00e8re double trait d'une cellule de filet.

    `up`, `down`, `left`, `right` : le voisin correspondant porte un
    filet qui rejoint cette cellule. Sans aucun voisin, la cellule est
    un bout de filet isol\u00e9 : \u2551 si elle appartient \u00e0 un filet vertical
    (`vertical`), \u2550 sinon.
    """
    key = (bool(up), bool(down), bool(left), bool(right))
    if key in _BOX_CHARS:
        return _BOX_CHARS[key]
    return "\u2551" if vertical else "\u2550"


def _parse_args_spec(text):
    """Analyse la définition des arguments d'un agent.

    Éléments séparés par des espaces, chacun « NOM » (valeur requise)
    ou « NOM=défaut » (défaut éventuellement vide). Les guillemets à la
    façon du shell permettent des défauts avec espaces :
    « CMD="ls -la" N=3 ». Renvoie ([(nom, défaut ou None)], None) ou
    (None, erreur).
    """
    try:
        tokens = shlex.split(text or "")
    except ValueError as e:
        return None, "arguments : %s" % e
    spec = []
    seen = set()
    for tok in tokens:
        name, sep, default = tok.partition("=")
        if not name:
            return None, "arguments : nom manquant dans « %s »" % tok
        if not re.fullmatch(r"\w+", name):
            return None, "arguments : nom invalide « %s »" % name
        if name in seen:
            return None, "arguments : « %s » défini deux fois" % name
        seen.add(name)
        spec.append((name, default if sep else None))
    return spec, None


def _args_spec(agent):
    """Arguments définis d'un agent ; liste vide si absente ou invalide."""
    spec, err = _parse_args_spec(agent.get("args") or "")
    return spec if err is None else []


def _arg_pattern(name):
    """Motif d'une référence « $NOM » ou « ${NOM} » dans la commande."""
    return re.compile(r"\$(?:\{%s\}|%s(?!\w))"
                      % (re.escape(name), re.escape(name)))


def _apply_args(command, values):
    """Commande effective : remplacement en ligne des arguments.

    `values` associe nom → valeur, dans l'ordre de la définition. Chaque
    « $NOM » ou « ${NOM} » de la commande est remplacé tel quel par la
    valeur (espaces compris, sans guillemets ajoutés) : c'est à la
    commande de citer si besoin, ex. bash -c '$CMD'. Les autres
    variables ($HOME…) restent au shell. Les arguments que la commande
    ne cite nulle part sont ajoutés à la fin, comme auparavant.
    """
    trailing = []
    for name, value in values.items():
        pat = _arg_pattern(name)
        if pat.search(command):
            command = pat.sub(lambda m: value, command)
        else:
            trailing.append(value)
    if trailing:
        command = command + " " + " ".join(trailing)
    return command


def _parse_hm(text):
    """Analyse une durée « h:min », « h min » ou des minutes seules.

    Renvoie (minutes, None) ou (None, message d'erreur).
    """
    parts = [p for p in re.split(r"[h:,;\s]+", text.strip()) if p]
    if not parts or len(parts) > 2 or not all(p.isdigit() for p in parts):
        return None, "durée : attendu « h:min », ex. 1:30 ou 90"
    if len(parts) == 1:
        return int(parts[0]), None
    return int(parts[0]) * 60 + int(parts[1]), None


def _fmt_hm(minutes):
    """Durée en minutes lisible : « 2h30 », « 45 min »."""
    h, m = divmod(minutes, 60)
    if h:
        return "%dh%02d" % (h, m)
    return "%d min" % m


def _fmt_prompt_hm(minutes):
    """Durée en minutes sous forme saisissable « h:min »."""
    h, m = divmod(minutes, 60)
    return "%d:%02d" % (h, m)


# Séquences d'échappement ANSI des journaux bruts du PTY : CSI, OSC et
# séquences simples. Retirées avant affichage dans l'interface.
ANSI_RE = re.compile(
    r"\x1b\[[0-9;?<=>!]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
    r"|\x1b[()*+#][0-~]"
    r"|\x1b[@-Z\\-_]"
)
# Contrôles restants, hors tabulation et saut de ligne : curses les
# afficherait sur un nombre de colonnes différent du texte.
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _strip_ansi(text):
    """Texte affichable d'un journal brut.

    Séquences ANSI et contrôles retirés, retours chariot ramenés à \n,
    tabulations développées : la sélection compte un caractère par
    colonne.
    """
    text = ANSI_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = CONTROL_RE.sub("", text)
    return "\n".join(line.expandtabs(8) for line in text.split("\n"))


def _columns(text):
    """Nombre de colonnes occupées à l'écran par `text`."""
    return sum(0 if unicodedata.combining(c)
               else 2 if unicodedata.east_asian_width(c) in ("W", "F")
               else 1 for c in text)


def _scroll_property(key):
    """Propriété `App.<liste>_scroll` : la position du Scroller `key`.

    Garde l'ancien nom d'attribut (lu et écrit partout, remis à zéro au
    changement de lancement) tandis que l'état vit dans le Scroller."""
    return property(lambda self: self._scrollers[key].pos,
                    lambda self, v: setattr(self._scrollers[key], "pos", v))


HELP_LINES = [
    "Focus :",
    "  Tab / Maj+Tab    espaces → agents → terminal ; Maj+Tab en sort",
    "  q                quitter pdterm (confirmation)",
    "",
    "Espaces :",
    "  a                ajouter un espace",
    "  r                renommer / régler l'espace",
    "  Suppr            supprimer l'espace",
    "  PgUp / PgDn      déplacer l'espace dans la liste",
    "  Entrée           passer aux agents",
    "",
    "Agents :",
    "  n                nouvel agent",
    "  r                réglages de l'agent",
    "  d                dupliquer l'agent",
    "  s                démarrer / arrêter",
    "  f                ajouter à la file d'attente",
    "  x                arrêter l'agent",
    "  Suppr            supprimer l'agent",
    "  PgUp / PgDn      déplacer l'agent dans la liste",
    "  Entrée           ouvrir le terminal",
    "",
    "Vue historique (agent arrêté) :",
    "  w                replier / déplier les lignes du journal",
    "  c                copier le chemin du journal (ou la sélection)",
    "  o                ouvrir le journal dans $EDITOR",
    "  Suppr            effacer le journal ou la notification sélectionné",
    "  clic             sélectionner un lancement, une notification, la file",
    "  PgUp / PgDn      déplacer le lancement de la file sélectionné",
    "  ?                cette aide",
    "",
    "Terminal d'un agent en cours :",
    "  toutes les touches partent vers l'agent (Ctrl+C compris)",
    "",
    "Souris :",
    "  molette          faire défiler la liste ou le terminal",
    "  glisser          sélectionner et copier",
    "  double clic      sélectionner un mot",
    "  clic milieu      coller",
    "  clic droit       historique de l'agent",
    "  Ctrl+clic        ouvrir un lien",
    "  barres ░▓        cliquer ou glisser pour défiler",
]


class App:
    # Positions de défilement de la vue historique : lancements et
    # notifications et file depuis le haut, journal depuis son bas
    # (dernières lignes à défilement nul).
    launch_scroll = _scroll_property("launch")
    notif_scroll = _scroll_property("notif")
    queue_scroll = _scroll_property("queue")
    journal_scroll = _scroll_property("journal")

    """Boucle principale : dessin, clavier, souris."""

    def __init__(self, stdscr, store):
        self.stdscr = stdscr
        self.store = store
        self.sessions = {}          # (workspace, agent) -> Session
        self.focus = "workspaces"   # workspaces | agents | terminal
        self.selected_ws = None
        self.selected_agent = None
        self.ws_cursor = 0
        self.agent_cursor = 0
        # Fenêtre visible des listes défilantes des panneaux : index du
        # premier élément affiché ; recalé à chaque dessin pour garder
        # le curseur à l'écran, et déplacé à la molette.
        self.ws_view = 0
        self.ag_view = 0
        # Agent (espace, nom) dont l'historique est affiché alors qu'il
        # tourne : clic droit dans la liste des agents. Revenir à son
        # terminal : clic gauche sur l'agent, Entrée ou Échap.
        self.history_forced = None
        # File d'attente des lancements : identifiant d'agent ->
        # [{"command", "label"}]. Un agent en cours qu'on relance (bouton
        # Démarrer, double clic, [f]) y range la nouvelle commande ; elle
        # part quand le lancement en cours se termine. En mémoire
        # seulement, comme les sessions.
        self.queue = {}
        # Lancement sélectionné dans le panneau de la file (l'élément
        # lui-même) : PgUp/PgDown le déplacent, Suppr le retire.
        self.queue_sel = None
        self.scroll_offset = 0
        self.clipboard = ""
        self.selection = None       # ((col, y_depuis_bas), (col, y_depuis_bas))
        self._drag_dir = 0          # défilement du glisser : -1, 0 ou +1
        # Bouton tenu transmis à un agent : (session, bouton) ou None.
        self._mouse_held = None
        self.message = ""
        self.message_until = 0.0
        self.running = True
        self.pair_cache = {}
        self.next_pair = 1
        self._view_start = 0
        self._view_total = 0
        self._buttons = []          # (x0, x1, action) de la barre d'état
        # Filets en double trait de l'image en cours : cellules (y, x)
        # horizontales et verticales, enregistrées pendant le dessin
        # puis tracées d'un coup (voir _draw_rules).
        self._rules_h = set()
        self._rules_v = set()
        # Barres de défilement de l'image en cours : clé -> géométrie,
        # pour la souris. `_bar_drag` : (clé, ligne saisie dans la
        # poignée) pendant un glisser.
        self._bars = {}
        self._bar_drag = None
        self._panel_buttons = []    # (y, x0, x1, action) des panneaux
        self._term_button = None    # (x0, x1) du bouton copier du terminal
        self._panel_consumed = False
        self._pending_keys = []     # touches traduites lues trop tôt
        self.next_run = {}          # (espace, agent) -> prochaine échéance
        # Dernières valeurs d'arguments saisies au lancement :
        # (espace, agent) -> {argument: valeur}. Préremplissage du
        # dialogue et démarrages planifiés silencieux.
        self.args_values = {}
        self.launch_sel = None      # lancement affiché dans l'historique
        # Défilement de la vue historique (voir scroll.Scroller).
        self._scrollers = {
            "launch": Scroller(),
            "notif": Scroller(),
            "queue": Scroller(),
            "journal": Scroller(from_bottom=True),
        }
        # Repli des lignes du journal à la largeur du panneau ([w]) :
        # inactif par défaut, les lignes trop longues sont tronquées.
        self.journal_wrap = False
        # Sélection du journal (vue historique) : ((colonne, ligne),
        # (colonne, ligne)), la ligne comptée depuis le haut du texte —
        # elle survit ainsi au défilement. Dernier état tracé :
        # lignes (après repli éventuel) et rectangle du panneau.
        self.jsel = None
        self._journal_lines = []
        self._journal_rect = None
        # File des popups de notifications (remplie par le fil du
        # serveur HTTP via le rappel du hub) : deque.append y est
        # atomique.
        self.popup_queue = deque(maxlen=10)
        self.notifications = NotificationHub(on_add=self._on_notification,
                                             path=default_path())
        self.notif_sel = None   # (id agent, horodatage, statut, message)
        # Notifications pas encore vues : signalées par ◆ à droite de
        # l'agent et de son espace jusqu'à leur sélection.
        self.new_notifications = deque()    # ids reçus, à répartir
        # Sessions dont le processus s'est terminé, empilées par le fil
        # qui l'attend et traitées par l'interface (_watch_activity).
        self.exit_events = deque()
        self.unread_agents = set()          # ids d'agents
        self.unread_ws = set()              # ids d'espaces
        self.notify_server = None
        self._word_held = False     # bouton tenu après un double clic
        self.notify_port = None
        # Popup affiché, une notification à la fois, cinq secondes :
        # (échéance, id agent, horodatage, statut, message) — l'échéance
        # vit sur l'horloge monotone.
        self.popup = None
        # Popup d'information générique (copie, etc.) : (échéance,
        # message), même durée et même coin que les notifications.
        self.info_popup = None

    # -- cycle de vie ------------------------------------------------------------

    def run(self):
        s = self.stdscr
        curses.raw(True)
        # Échap seul : ncurses attend par défaut 1 s la suite d'une
        # séquence, et fusionne avec elle les touches frappées entre
        # temps. 50 ms laissent de la marge à une liaison SSH ; la
        # variable ESCDELAY de l'utilisateur reste prioritaire.
        if hasattr(curses, "set_escdelay") and "ESCDELAY" not in os.environ:
            curses.set_escdelay(ESC_DELAY_MS)
        s.keypad(True)
        curses.noecho()
        curses.curs_set(0)
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
            except curses.error:
                pass
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS
                             | curses.REPORT_MOUSE_POSITION)
        except curses.error:
            pass
        # Suivi du mouvement bouton tenu (1002) : sans capacité XM dans
        # le terminfo, ncurses n'active que le 1000 et un glisser ne
        # produit alors aucun événement de mouvement. Comme le collage
        # 2004 plus bas, le mode est posé directement ; PDCurses sous
        # Windows lit la souris lui-même, la séquence n'y sert à rien.
        if sys.platform != "win32":
            try:
                os.write(sys.stdout.fileno(), b"\x1b[?1002h")
            except OSError:
                pass
        self.colors_n = curses.COLORS if curses.has_colors() else 8

        # Collage entre crochets : le terminal encadre le presse-papiers,
        # l'interface le reçoit d'un bloc au lieu d'une pluie de touches.
        try:
            os.write(sys.stdout.fileno(), b"\x1b[?2004h")
        except OSError:
            pass
        try:
            self._loop()
        finally:
            if self.notify_server is not None:
                self.notify_server.shutdown()
            try:
                os.write(sys.stdout.fileno(), b"\x1b[?2004l")
            except OSError:
                pass
            if sys.platform != "win32":
                try:
                    os.write(sys.stdout.fileno(), b"\x1b[?1002l")
                except OSError:
                    pass

    def _loop(self):
        s = self.stdscr
        if not self.store.names():
            self._add_workspace(initial=True)
        # Journaux d'avant les identifiants : rangés une fois pour toutes
        # dans les dossiers par identifiant.
        for ws in self.store.workspaces:
            for a in ws["agents"]:
                migrate_log_dir(ws["id"], ws["name"], a["id"], a["name"])
        # Notifications d'agents supprimés depuis : oubliées.
        self.notifications.prune({a["id"] for ws in self.store.workspaces
                                  for a in ws["agents"]})
        # Écoute des notifications d'agents : sans port libre, la
        # fonctionnalité est simplement absente, le reste marche.
        self.notify_server, self.notify_port = start_notify_server(
            self.notifications)
        s.timeout(80)
        while self.running:
            self._check_schedules()
            self._follow_finished_sessions()
            self._run_queues()
            self._watch_activity()
            self._send_focus_events()
            self._autoscroll()
            self._draw()
            ch = self._next_key(s)
            if ch is None:
                continue
            self._handle_key(ch)

    def _next_key(self, s):
        r"""Prochaine touche, séquences d'échappement réassemblées.

        curses laisse passer en caractères bruts les séquences qu'il ne
        traduit pas (flèches du mode normal, \E[Z selon les terminaux) :
        après un \x1b on relit sans attente ce qui suit, on traduit les
        séquences connues, et une séquence inconnue est renvoyée telle
        quelle pour être transmise au PTY. Une touche déjà traduite par
        curses rencontrée pendant la relecture est mise en attente.
        """
        if self._pending_keys:
            return self._pending_keys.pop(0)
        try:
            ch = s.get_wch()
        except curses.error:
            return None
        if not (isinstance(ch, str) and ch == "\x1b"):
            return ch
        seq = ch
        s.timeout(0)
        try:
            while len(seq) < 32:
                try:
                    nxt = s.get_wch()
                except curses.error:
                    break
                if not isinstance(nxt, str):
                    self._pending_keys.append(nxt)
                    break
                seq += nxt
                if seq == PASTE_START:
                    return self._read_paste(s)
        finally:
            s.timeout(80)
        return ESCAPE_KEYS.get(seq, seq)

    @staticmethod
    def _read_paste(s):
        r"""Lit un collage entre crochets jusqu'au marqueur de fin.

        Renvoie un événement (« paste », texte) : le contenu brut, sans
        les marqueurs 2004. Le marqueur de fin manque (collage coupé,
        terminal sans mode 2004) : ce qui est arrivé fait le texte.
        """
        s.timeout(50)
        seq = ""
        try:
            while True:
                try:
                    nxt = s.get_wch()
                except curses.error:
                    break
                if not isinstance(nxt, str):
                    continue
                seq += nxt
                if seq.endswith(PASTE_END):
                    seq = seq[:-len(PASTE_END)]
                    break
        finally:
            s.timeout(80)
        return ("paste", seq)

    # -- utilitaires ----------------------------------------------------------------

    def _layout(self):
        rows, cols = self.stdscr.getmaxyx()
        left = min(LEFT_WIDTH, max(16, cols // 4))
        # Colonne de séparation entre les panneaux et le terminal, si la
        # place le permet.
        sep = 1 if cols > left + 20 else 0
        # Répartition fixe : un quart de la colonne pour les espaces,
        # le reste aux agents (la planification est déduite plus bas).
        h_top = max(3, (rows - 1) // 4)
        # Section planification sous les agents ; masquée si l'écran
        # est trop bas pour garder trois lignes d'agents.
        sched_h = 4 if rows - 1 - h_top >= 7 else 0
        return {
            "rows": rows, "cols": cols,
            "ws": (0, 0, left - sep, h_top),
            "ag": (h_top, 0, left - sep, rows - 1 - h_top - sched_h),
            "sched": (rows - 1 - sched_h, 0, left - sep, sched_h)
                     if sched_h else None,
            "sep": (left - sep, rows - 1) if sep else None,
            "term": (0, left, cols - left, rows - 1),
            "status": (rows - 1, 0, cols, 1),
        }

    def _current_session(self):
        if self.selected_ws is None or self.selected_agent is None:
            return None
        return self.sessions.get((self.selected_ws, self.selected_agent))

    def _journal_view_visible(self):
        """Vrai si la vue historique (et son journal) est affichée :
        l'agent sélectionné n'a pas de session en cours."""
        sess = self._current_session()
        return (sess is None or not sess.is_running()
                or self._history_forced_here())

    def _history_forced_here(self):
        """Vrai si l'historique de l'agent affiché est forcé (clic droit)."""
        return (self.history_forced is not None and self.history_forced
                == (self.selected_ws, self.selected_agent))

    def _copy_system_clipboard(self, text):
        """Copie système : OSC 52 d'abord, outils natifs ensuite.

        La séquence OSC 52 est la seule voie quand pdterm tourne via
        SSH, mais tous les terminaux ne l'honorent pas (VTE la ignore,
        d'autres l'exigent en option) : les outils du serveur
        graphique sont tentés aussi. Les deux portent le même texte ;
        l'échec de l'un ne bloque pas l'autre.
        """
        try:
            payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
            os.write(sys.stdout.fileno(),
                     ("\x1b]52;c;%s\x07" % payload).encode("ascii"))
        except OSError:
            pass
        for cmd in self._clipboard_commands():
            try:
                subprocess.run(cmd, input=text.encode("utf-8"),
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=2)
                return
            except (OSError, subprocess.TimeoutExpired):
                continue

    @staticmethod
    def _clipboard_commands():
        """Commandes candidates du presse-papiers, selon l'environnement.

        Wayland d'abord (wl-copy), puis X11 (xclip, xsel) : seule la
        première commande disponible est exécutée.
        """
        cmds = []
        if os.environ.get("WAYLAND_DISPLAY"):
            wl = shutil.which("wl-copy")
            if wl:
                cmds.append([wl])
        if os.environ.get("DISPLAY"):
            xclip = shutil.which("xclip")
            if xclip:
                cmds.append([xclip, "-selection", "clipboard"])
            xsel = shutil.which("xsel")
            if xsel:
                cmds.append([xsel, "--clipboard", "--input"])
        return cmds

    def _copy_launch_path(self):
        """Chemin réel du journal sélectionné vers le presse-papiers.

        Sous ~/.local/state/pdterm/logs/…, tel quel pour un usage
        externe (tail -f, éditeur) ; sert aussi de copie interne.
        """
        if not self.launch_sel:
            return
        ws = self._ws()
        if ws is None:
            return
        agent_id, filename = self.launch_sel
        path = os.path.join(launch_log_dir(ws["id"], agent_id), filename)
        self.clipboard = path
        self._copy_system_clipboard(path)
        self._say("chemin du journal copié")
        self.info_popup = (time.monotonic() + self.POPUP_DELAY, path)

    def _edit_launch_log(self):
        """Ouvre le journal sélectionné dans $EDITOR ([o]).

        L'éditeur prend le terminal ; pdterm reprend la main quand il
        se ferme. Les agents continuent de tourner pendant ce temps.
        """
        if not self.launch_sel:
            return
        ws = self._ws()
        if ws is None:
            return
        agent_id, filename = self.launch_sel
        path = os.path.join(launch_log_dir(ws["id"], agent_id), filename)
        editor = shlex.split(os.environ.get("EDITOR", ""))
        if not editor:
            self._say("la variable EDITOR n'est pas définie")
            return
        if not os.path.exists(path):
            self._say("journal introuvable")
            return
        try:
            self._run_outside_curses(editor + [path])
        except OSError as e:
            self._say("impossible de lancer l'éditeur : %s" % e)

    def _run_outside_curses(self, cmd):
        """Lance une commande en avant-plan sur le terminal hôte, puis
        restaure l'interface."""
        def modes(state):
            # Posés à la main au démarrage (voir run) : curses ne les
            # connaît pas.
            suivi = b"" if sys.platform == "win32" else b"\x1b[?1002"
            seq = b"\x1b[?2004" + state + (suivi and suivi + state)
            try:
                os.write(sys.stdout.fileno(), seq)
            except OSError:
                pass

        curses.def_prog_mode()
        modes(b"l")
        curses.endwin()
        # Ctrl+C destiné à la commande ne doit pas arrêter pdterm. Un
        # gestionnaire vide, et non SIG_IGN qu'elle hériterait.
        previous = signal.signal(signal.SIGINT, lambda *args: None)
        try:
            subprocess.call(cmd)
        finally:
            signal.signal(signal.SIGINT, previous)
            curses.reset_prog_mode()
            modes(b"h")
            self._mouse_passthrough(True)
            self.stdscr.clear()

    def _term_size(self):
        lay = self._layout()
        _, _, w, h = lay["term"]
        # La ligne de titre du terminal prend la première rangée.
        return max(10, w), max(3, h - 1)

    def _say(self, msg):
        self.message = msg
        # Un message frais prend la place de l'aide dans la barre
        # d'état (voir _draw_status) ; au-delà, l'aide revient.
        self.message_until = time.monotonic() + 4

    def _ws(self):
        return self.store.get(self.selected_ws) if self.selected_ws else None

    def _agents(self):
        ws = self._ws()
        return ws["agents"] if ws else []

    def _select_ws(self, name):
        """Sélectionne un workspace et aligne le curseur de la liste.

        L'agent affiché est conservé s'il appartient au workspace ; sinon
        la sélection d'agent est remise à zéro, car il appartient à un
        autre workspace.
        """
        self.selected_ws = name
        names = self.store.names()
        if name in names:
            self.ws_cursor = names.index(name)
        if self.selected_agent is not None and \
                not any(a["name"] == self.selected_agent
                        for a in self._agents()):
            self.selected_agent = None
            self.agent_cursor = 0
            self.ag_view = 0

    def _sync_ws_cursor(self):
        """Le workspace de l'agent sélectionné reste l'espace sélectionné."""
        names = self.store.names()
        if self.selected_ws in names:
            self.ws_cursor = names.index(self.selected_ws)

    def _wheel_panel(self, which, rect, count, delta):
        """Molette sur un panneau : défile la liste.

        La fenêtre avance dans les bornes de la liste et le curseur la
        suit s'il en sortirait — sans changer la sélection, comme les
        flèches qui ne sélectionnent pas dans la liste des agents.
        """
        _, _, _, h = rect
        n_vis = max(1, self._panel_items_visible(
            h - (2 if which == "ag" else 1)))
        view = getattr(self, which + "_view") + delta
        view = max(0, min(view, max(0, count - n_vis)))
        setattr(self, which + "_view", view)
        cur_name = "ws_cursor" if which == "ws" else "agent_cursor"
        cur = min(max(getattr(self, cur_name), view), view + n_vis - 1)
        setattr(self, cur_name, min(max(0, cur), max(0, count - 1)))

    @staticmethod
    def _panel_items_visible(rows):
        """Éléments affichables sur `rows` lignes de liste.

        Un élément occupe deux lignes (intercalaire puis élément), plus
        l'intercalaire final : (rows - 1) // 2, au moins un élément dès
        que deux lignes sont libres (l'intercalaire final est alors
        sacrifié).
        """
        if rows < 2:
            return 0
        return max(1, (rows - 1) // 2)

    @staticmethod
    def _panel_view(view, cursor, count, visible):
        """Fenêtre visible d'une liste défilante.

        `view` est l'index du premier élément affiché ; il est ramené
        dans les bornes de la liste puis décalé pour que le curseur
        reste à l'écran. `visible` est le nombre de lignes d'éléments
        affichables.
        """
        if visible < 1:
            visible = 1
        view = max(0, min(view, max(0, count - visible)))
        if cursor < view:
            view = cursor
        elif cursor >= view + visible:
            view = cursor - visible + 1
        return max(0, min(view, max(0, count - visible)))

    # -- clavier ----------------------------------------------------------------------

    def _handle_key(self, ch):
        if isinstance(ch, tuple) and ch and ch[0] == "paste":
            self._handle_paste(ch[1])
            return
        if isinstance(ch, int):
            if ch == curses.KEY_MOUSE:
                self._handle_mouse()
                return
            if ch == curses.KEY_RESIZE:
                self._on_resize()
                return
        # [c] avec une sélection du journal active : recopie le texte
        # sélectionné, utile quand la copie du relâchement n'a pas été
        # honorée par le terminal hôte. Un texte vide (zone blanche)
        # laisse la place à la copie du chemin au lieu d'écraser le
        # presse-papiers interne. Dans le terminal d'un agent en cours,
        # la lettre part vers le PTY comme n'importe quelle autre.
        if ch == "c" and self.jsel is not None \
                and self._journal_selection_text():
            self._copy_journal_selection()
            return
        # Le terminal a le focus : tout part vers le PTY, Ctrl+C et
        # Ctrl+Z compris — c'est le seul endroit où ils sont actifs.
        # Maj+Tab est la seule touche gardée par l'application : elle
        # rend le focus à la liste des agents.
        if self.focus == "terminal":
            if isinstance(ch, int) and ch == curses.KEY_BTAB:
                self.focus = "agents"
                return
            # Notification sélectionnée : Suppr l'efface.
            if (isinstance(ch, int) and ch == curses.KEY_DC
                    and self.notif_sel and self._journal_view_visible()):
                self._delete_notification()
                return
            # Vue historique avec un lancement de la file sélectionné :
            # PgUp/PgDown le déplacent, Suppr le retire.
            if self._queue_key(ch):
                return
            # Aucun lancement de la file sélectionné : Suppr supprime le
            # journal sélectionné (demande de confirmation).
            if (isinstance(ch, int) and ch == curses.KEY_DC
                    and self._journal_view_visible() and self.launch_sel):
                self._delete_launch_log()
                return
            # Agent arrêté : [w] bascule le repli du journal.
            if ch == "w" and self._journal_view_visible():
                self.journal_wrap = not self.journal_wrap
                return
            # Vue historique : [?] affiche l'aide ; un agent en cours
            # reçoit la touche comme toutes les autres.
            if ch == "?" and self._journal_view_visible():
                self._help()
                return
            # [c] copie le chemin du journal sélectionné.
            if ch == "c" and self._journal_view_visible() and self.launch_sel:
                self._copy_launch_path()
                return
            # [o] ouvre ce journal dans $EDITOR.
            if ch == "o" and self._journal_view_visible() and self.launch_sel:
                self._edit_launch_log()
                return
            self._terminal_key(ch)
            return
        # Séquence d'échappement non traduite hors terminal : ignorée.
        if isinstance(ch, str) and ch.startswith("\x1b") and len(ch) > 1:
            return
        # Hors terminal, Ctrl+C et Ctrl+Z sont volontairement ignorés.
        if isinstance(ch, str) and ch in "\x03\x1a":
            return
        # Bascule du repli du journal ([w]) dès que la vue historique
        # est affichée (agent arrêté ou aucun agent), quel que soit le
        # focus ; un agent en cours reçoit la lettre normalement.
        if ch == "w" and self._journal_view_visible():
            self.journal_wrap = not self.journal_wrap
            # Le repli renumérote les lignes : la sélection ne veut
            # plus rien dire.
            self.jsel = None
            return
        # Copie du chemin du journal sélectionné ([c]), même condition.
        if ch == "c" and self._journal_view_visible() and self.launch_sel:
            self._copy_launch_path()
            return
        if ch == "o" and self._journal_view_visible() and self.launch_sel:
            self._edit_launch_log()
            return
        if ch == "\t":
            self.focus = {"workspaces": "agents", "agents": "terminal",
                          "terminal": "workspaces"}[self.focus]
            return
        if ch in ("Q", "q"):
            self._quit()
            return
        if ch == "?":
            self._help()
            return
        if self.focus == "workspaces":
            self._key_workspaces(ch)
        elif self.focus == "agents":
            self._key_agents(ch)

    def _key_workspaces(self, ch):
        names = self.store.names()
        if isinstance(ch, int) and ch == curses.KEY_UP:
            self.ws_cursor = max(0, self.ws_cursor - 1)
            if names:
                self._select_ws(names[self.ws_cursor])
        elif isinstance(ch, int) and ch == curses.KEY_DOWN:
            self.ws_cursor = min(max(0, len(names) - 1), self.ws_cursor + 1)
            if names:
                self._select_ws(names[self.ws_cursor])
        elif isinstance(ch, int) and ch == curses.KEY_PPAGE:
            if self.selected_ws:
                self.store.move_workspace(self.selected_ws, -1)
                self.ws_cursor = self.store.names().index(self.selected_ws)
        elif isinstance(ch, int) and ch == curses.KEY_NPAGE:
            if self.selected_ws:
                self.store.move_workspace(self.selected_ws, 1)
                self.ws_cursor = self.store.names().index(self.selected_ws)
        elif ch in ("\r", "\n") or (isinstance(ch, int)
                                    and ch == curses.KEY_ENTER):
            if names:
                self._select_ws(names[self.ws_cursor])
                self.focus = "agents"
        elif ch == "a":
            self._add_workspace()
        elif ch == "r":
            self._edit_workspace()
        elif isinstance(ch, int) and ch == curses.KEY_DC:
            self._delete_workspace()

    def _key_agents(self, ch):
        agents = self._agents()
        names = self.store.names()
        if self.selected_ws is None and names:
            self._select_ws(names[self.ws_cursor])
            agents = self._agents()
        if isinstance(ch, int) and ch == curses.KEY_UP:
            self.agent_cursor = max(0, self.agent_cursor - 1)
        elif isinstance(ch, int) and ch == curses.KEY_DOWN:
            self.agent_cursor = min(max(0, len(agents) - 1), self.agent_cursor + 1)
        elif isinstance(ch, int) and ch in (curses.KEY_PPAGE, curses.KEY_NPAGE):
            up = ch == curses.KEY_PPAGE
            if agents and self.selected_ws:
                name = agents[self.agent_cursor]["name"]
                at_edge = (self.agent_cursor == 0 if up else
                           self.agent_cursor == len(agents) - 1)
                if at_edge:
                    self._shift_agent_to_adjacent_ws(name, up)
                else:
                    self.store.move_agent(self.selected_ws, name,
                                          -1 if up else 1)
                    self.agent_cursor += -1 if up else 1
        elif ch in ("\r", "\n") or (isinstance(ch, int)
                                    and ch == curses.KEY_ENTER):
            if agents:
                self.selected_agent = agents[self.agent_cursor]["name"]
                self.history_forced = None
                self._sync_ws_cursor()
                self.focus = "terminal"
                self._fit_displayed()
        elif ch == "n":
            self._add_agent()
        elif ch == "r":
            self._edit_agent()
        elif ch == "d":
            self._duplicate_agent()
        elif ch == "f":
            self._enqueue_agent()
        elif isinstance(ch, int) and ch == curses.KEY_DC:
            self._delete_agent()
        elif ch == "s":
            self._toggle_agent()
        elif ch == "x":
            self._stop_agent()

    def _shift_agent_to_adjacent_ws(self, agent_name, up):
        """Envoie un agent au workspace adjacent et le garde sélectionné.

        PageUp sur le premier agent l'envoie à la fin du workspace
        précédent ; PageDown sur le dernier agent l'envoie au début du
        workspace suivant. Sans workspace adjacent, ou si l'agent a une
        session en cours (les sessions sont indexées par (workspace,
        agent), le déplacement le laisserait orphelin), rien ne se
        passe.
        """
        names = self.store.names()
        i = names.index(self.selected_ws)
        j = i - 1 if up else i + 1
        if not 0 <= j < len(names):
            return
        s = self.sessions.get((self.selected_ws, agent_name))
        if s is not None and s.is_running():
            self._say("agent en cours d'exécution — "
                      "arrêtez-le avant de changer d'espace")
            return
        target = names[j]
        index = len(self.store.get(target)["agents"]) if up else 0
        self.store.move_agent_to(self.selected_ws, agent_name, target, index)
        self.selected_agent = agent_name
        self._select_ws(target)
        self.agent_cursor = (len(self._agents()) - 1) if up else 0

    def _handle_paste(self, text):
        """Texte collé hors formulaires : vers le PTY si le terminal a le focus.

        Les fins de ligne deviennent des retours chariot, et le collage
        est re-encadré (mode 2004) si l'agent les a demandés — c'est le
        terminal de l'agent, pas pdterm, qui décide.
        """
        if self.focus != "terminal":
            return
        s = self._current_session()
        if s is None or not s.is_running() or self._history_forced_here():
            return
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        text = text.replace("\n", "\r")
        with s.view() as emu:
            if emu.bracketed_paste:
                text = PASTE_START + text + PASTE_END
        s.write(text.encode("utf-8"))

    def _terminal_key(self, ch):
        s = self._current_session()
        if s is not None and s.is_running() and self._history_forced_here():
            # Historique d'un agent en cours : la saisie ne part pas au
            # PTY ; Entrée ou Échap ramènent à son terminal.
            if ch in ("\r", "\n", "\x1b") or ch == curses.KEY_ENTER:
                self.history_forced = None
                self._fit_displayed()
            return
        if s is None or not s.is_running():
            # Agent arrêté : Entrée ou s le démarre, le reste rappelle
            # comment faire — mais ne quitte jamais ce focus.
            if ch in ("s", "S", "\r", "\n") or ch == curses.KEY_ENTER:
                self._start_agent()
            else:
                self._say("agent arrêté — [s] ou Entrée démarre, "
                          "[w] repli, [c] chemin, [o] éditer le journal")
            return
        self.scroll_offset = 0
        self.selection = None
        if isinstance(ch, str):
            if ch in "\r\n":
                s.write(b"\r")
            elif ch == "\x7f":
                s.write(b"\x7f")
            elif ch == "\x1b":
                s.write(b"\x1b")
            else:
                # Caractère, Ctrl+lettre (dont \x03 et \x1a) ou séquence
                # d'échappement inconnue de plusieurs caractères.
                s.write(ch.encode("utf-8"))
            return
        # Touches spéciales (get_wch renvoie un entier).
        with s.view() as emu:
            table = {
                curses.KEY_UP: emu.cursor_key("\x1b[A", "\x1bOA"),
                curses.KEY_DOWN: emu.cursor_key("\x1b[B", "\x1bOB"),
                curses.KEY_RIGHT: emu.cursor_key("\x1b[C", "\x1bOC"),
                curses.KEY_LEFT: emu.cursor_key("\x1b[D", "\x1bOD"),
                curses.KEY_HOME: b"\x1b[H",
                curses.KEY_END: b"\x1b[F",
                # Avec Maj : forme xterm « 1;2 » (haut et bas sont les
                # touches de défilement SR et SF de curses).
                curses.KEY_SR: b"\x1b[1;2A",
                curses.KEY_SF: b"\x1b[1;2B",
                curses.KEY_SRIGHT: b"\x1b[1;2C",
                curses.KEY_SLEFT: b"\x1b[1;2D",
                curses.KEY_SHOME: b"\x1b[1;2H",
                curses.KEY_SEND: b"\x1b[1;2F",
                curses.KEY_PPAGE: b"\x1b[5~",
                curses.KEY_NPAGE: b"\x1b[6~",
                curses.KEY_IC: b"\x1b[2~",
                curses.KEY_DC: b"\x1b[3~",
                curses.KEY_ENTER: b"\r",
            }
        # F1 à F12, séquences xterm : SS3 pour F1-F4, CSI n ~ ensuite.
        function_keys = (
            b"\x1bOP", b"\x1bOQ", b"\x1bOR", b"\x1bOS",
            b"\x1b[15~", b"\x1b[17~", b"\x1b[18~", b"\x1b[19~",
            b"\x1b[20~", b"\x1b[21~", b"\x1b[23~", b"\x1b[24~")
        table.update(enumerate(function_keys, curses.KEY_F0 + 1))
        if ch in (curses.KEY_BACKSPACE, 127, 8):
            s.write(b"\x7f")
        elif ch in table:
            s.write(table[ch])
        elif isinstance(ch, int):
            try:
                seq = _modified_key_sequence(curses.keyname(ch))
            except (curses.error, ValueError, OverflowError):
                seq = None
            if seq:
                s.write(seq)

    # -- souris -----------------------------------------------------------------------

    def mouse4(self, bstate):
        return bstate & getattr(curses, "BUTTON4_PRESSED", 0x10000 | 0x80000)
        
    def mouse5(self, bstate):
        return bstate & getattr(curses, "BUTTON5_PRESSED", 0x200000)

    def _handle_mouse(self):
        try:
            _, mx, my, _, bstate = curses.getmouse()
        except curses.error:
            return
        if self._forward_drag(mx, my, bstate):
            return
        if self._scrollbar_mouse(mx, my, bstate):
            return
        # Mouvement seul (REPORT_MOUSE_POSITION sans bit de bouton) :
        # hors du terminal, rien à faire — les panneaux ne réagissent
        # qu'aux boutons et à la molette, et un glisser qui les traverse
        # ne doit ni cliquer ni sélectionner.
        if self._motion_seule(bstate):
            # Glisser en cours : la barre d'état, sous le terminal ou
            # sous le journal, vaut « pointeur en dessous de la zone »
            # au lieu d'un survol de la barre.
            if my == self._layout()["status"][0] and (
                    self.selection is not None or self.jsel is not None):
                self._drag_dir = 1
            else:
                self._click_terminal(mx, my, bstate)
            return
        # Relâchement, clic, nouvelle pression : le glisser est fini,
        # le défilement qu'il provoquait s'arrête.
        self._drag_dir = 0
        if bstate & curses.BUTTON1_PRESSED:
            # Nouveau geste : l'ancienne sélection s'efface ; dans le
            # terminal ou le journal, la pression qui suit en pose une
            # autre. Exception : la pression sur le bouton [Copier] du
            # terminal, qui doit laisser la sélection courante à son
            # relâchement.
            if not self._pression_bouton_copier(mx, my):
                self.selection = None
                self.jsel = None
        elif (bstate & curses.BUTTON1_RELEASED
                and self.selection is not None):
            # Relâchement hors du terminal : le glisser s'achève tel
            # quel — son extrémité suit déjà le bord défilé. Dans le
            # terminal, _click_terminal l'étend au pointeur d'abord.
            ty, tx, tw, th = self._layout()["term"]
            if not (tx <= mx < tx + tw and ty <= my < ty + th):
                self._copy_selection()
                return
        elif bstate & curses.BUTTON1_RELEASED and self.jsel is not None:
            # Relâchement d'un glisser du journal : l'extrémité est
            # ramenée dans le panneau (bornée comme pendant le
            # glisser), puis la copie, quel que soit l'endroit.
            self._journal_extend(mx, my)
            self._copy_journal_selection()
            return
        lay = self._layout()
        sy, sx, sw, sh = lay["status"]
        if my == sy:
            self._click_status(mx)
            return
        wy, wx, ww, wh = lay["ws"]
        if wx <= mx < wx + ww and wy <= my < wy + wh:
            # Molette sur le panneau : défile la liste, sans sélection.
            if self.mouse4(bstate):
                self._wheel_panel("ws", lay["ws"],
                                  len(self.store.names()), -1)
                return
            if self.mouse5(bstate):
                self._wheel_panel("ws", lay["ws"],
                                  len(self.store.names()), +1)
                return
            self._click_panel_button(my, mx)
            if self._panel_consumed:
                return
            self._click_list(lay["ws"], self.store.names(), mx, my,
                             "ws", self.ws_view); return
        ay, ax, aw, ah = lay["ag"]
        if ax <= mx < ax + aw and ay <= my < ay + ah:
            if self.mouse4(bstate):
                self._wheel_panel("ag", lay["ag"],
                                  len(self._agents()), -1)
                return
            if self.mouse5(bstate):
                self._wheel_panel("ag", lay["ag"],
                                  len(self._agents()), +1)
                return
            if bstate & (curses.BUTTON3_PRESSED | curses.BUTTON3_CLICKED
                          | curses.BUTTON3_RELEASED):
                if not bstate & curses.BUTTON3_RELEASED:
                    self._right_click_agent(lay["ag"], mx, my)
                return
            self._click_panel_button(my, mx)
            if self._panel_consumed:
                return
            self._click_list(lay["ag"], [a["name"] for a in self._agents()],
                             mx, my, "ag", self.ag_view, bstate); return
        sched = lay.get("sched")
        if sched:
            cy, cx, cw, chh = sched
            if cx <= mx < cx + cw and cy <= my < cy + chh:
                self._click_panel_button(my, mx)
                return
        self._click_terminal(mx, my, bstate)

    def _pression_bouton_copier(self, mx, my):
        """Vrai si une pression touche le bouton [Copier] du terminal.

        La sélection courante doit alors lui survivre : c'est elle que
        le relâchement (ou le clic) recopie.
        """
        if self._term_button is None or not self.selection:
            return False
        ty = self._layout()["term"][0]
        return (my == ty
                and self._term_button[0] <= mx < self._term_button[1])

    def _click_panel_button(self, my, mx):
        """Action d'un bouton de panneau touché, sinon rien.

        Positionne _panel_consumed : vrai si un bouton a été actionné, au
        quel cas le clic ne doit pas être traité comme une sélection.
        """
        self._panel_consumed = False
        for by, x0, x1, action in self._panel_buttons:
            if my == by and x0 <= mx < x1:
                self._panel_consumed = True
                if action == "add_ws":
                    self._add_workspace()
                elif action == "add_agent":
                    self._add_agent()
                elif action == "start":
                    self._start_agent()
                elif action == "stop":
                    self._stop_agent()
                elif action == "sched_edit":
                    self._edit_schedule()
                elif action == "sched_del":
                    self._delete_schedule()
                return

    def _click_list(self, rect, names, mx, my, which, view=0, bstate=0):
        y, x, w, h = rect
        # Deux lignes par élément : l'intercalaire au-dessus d'un
        # élément lui appartient ; l'intercalaire final ne vise rien.
        r = my - y - 1
        idx = (r // 2 + view) if r >= 0 else -1
        if 0 <= idx < len(names):
            if which == "ws":
                self._select_ws(names[idx])
                self.focus = "workspaces"
            else:
                self.agent_cursor = idx
                self.selected_agent = names[idx]
                self.history_forced = None
                self._sync_ws_cursor()
                self._fit_displayed()
                # Cliquer un agent affiche son terminal ; le panneau
                # Agents prend le focus, pour agir sur l'agent (réglages…)
                # comme on le fait sur un espace. Le relâchement ne
                # reprend pas le focus donné par un double clic.
                if not bstate & curses.BUTTON1_RELEASED:
                    self.focus = "agents"
                # Double clic : démarre l'agent (sans effet s'il tourne)
                # et met le focus sur son terminal, comme Entrée.
                if self._agent_double_click(names[idx], bstate):
                    self.focus = "terminal"
                    agent = self._scheduled_agent()
                    if agent is not None:
                        self._start_agent(agent)
        else:
            self.focus = "workspaces" if which == "ws" else "agents"

    def _right_click_agent(self, rect, mx, my):
        """Clic droit sur un agent : le sélectionne et affiche son
        historique (lancements et journal), même s'il tourne.

        Pour un agent arrêté, c'est la vue habituelle. Le terminal de
        l'agent en cours revient par un clic gauche, Entrée ou Échap.
        """
        y = rect[0]
        r = my - y - 1
        names = [a["name"] for a in self._agents()]
        idx = (r // 2 + self.ag_view) if r >= 0 else -1
        if not 0 <= idx < len(names):
            return
        self.agent_cursor = idx
        self.selected_agent = names[idx]
        self._sync_ws_cursor()
        self.history_forced = (self.selected_ws, names[idx])
        self.selection = None
        self.focus = "terminal"

    def _agent_double_click(self, name, bstate, now=None):
        """Vrai si ce clic sur l'agent `name` complète un double clic.

        ncurses rapporte BUTTON1_DOUBLE_CLICKED quand les deux clics
        sont rapides ; sinon (pressions et relâchements séparés, ou
        intervalle de ncurses dépassé) on mesure nous-mêmes l'écart
        entre deux débuts de clic sur le même agent. Les relâchements
        et mouvements ne comptent pas.
        """
        now = time.monotonic() if now is None else now
        if bstate & getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0):
            self._last_agent_click = None
            return True
        if not bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
            return False
        last = getattr(self, "_last_agent_click", None)
        if (last is not None and last[0] == name
                and now - last[1] <= DOUBLE_CLICK_DELAY):
            self._last_agent_click = None
            return True
        self._last_agent_click = (name, now)
        return False

    def _click_status(self, mx):
        for x0, x1, action in self._buttons:
            if x0 <= mx < x1:
                if action == "quit":
                    self._quit()
                elif action == "ws":
                    self._add_workspace()
                elif action == "rename":
                    if self.focus != "workspaces":
                        self._edit_agent()
                    else:
                        self._edit_workspace()
                elif action == "delete":
                    if self.focus != "workspaces":
                        self._delete_agent()
                    else:
                        self._delete_workspace()
                elif action == "agent":
                    self._add_agent()
                elif action == "duplicate":
                    self._duplicate_agent()
                elif action == "start":
                    self._toggle_agent()
                elif action == "queue":
                    self._enqueue_agent()
                elif action == "help":
                    self._help()
                return

    def _click_terminal(self, mx, my, bstate):
        lay = self._layout()
        ty, tx, tw, th = lay["term"]
        # Glisser en cours : le pointeur au-delà d'un bord vertical du
        # terminal déclenche le défilement (voir _autoscroll) ; revenu
        # dans les bornes, il l'arrête. Hors de ces bornes, l'événement
        # n'entre pas dans la zone et ne doit pas y être perdu. La
        # ligne de titre (ty) compte comme un bord haut : le contenu
        # commence à ty + 1.
        if self._motion_seule(bstate) and self.selection is not None:
            row = my - ty - 1
            if row < 0 or row >= th - 1:
                self._drag_dir = -1 if row < 0 else 1
                return
            self._drag_dir = 0
        if not (tx <= mx < tx + tw and ty <= my < ty + th):
            return
        s = self._current_session()
        if self._journal_view_visible():
            # Vue historique : clics et glisser du journal (le mouvement
            # seul n'y a d'effet que pendant un glisser engagé).
            self._click_history(mx, my, bstate)
            return
        if my == ty:
            # Ligne de titre : rien n'y sélectionne ni ne se transmet
            # au PTY. Sur le bouton, le clic (ou le relâchement d'un
            # clic un peu lent pour ncurses) recopie la sélection
            # courante, comme [c].
            if (self._term_button is not None
                    and self._term_button[0] <= mx
                    < self._term_button[1]
                    and self.selection is not None
                    and bstate & (curses.BUTTON1_CLICKED
                                  | curses.BUTTON1_RELEASED)):
                self._copy_selection()
            return
        col = mx - tx
        row = my - ty - 1
        self.focus = "terminal"
        if bstate & getattr(curses, "BUTTON_CTRL", 0):
            # Ctrl+clic : ouvre le lien ou le fichier sous le pointeur.
            # Une pression seule ne fait rien (l'ouverture se fait au
            # clic ou au relâchement), et rien ne part au PTY.
            if bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                self._open_link_at(s, col, row)
            return
        with s.view() as emu:
            mouse_on = emu.mouse_enabled()
            in_alt = emu.alt is not None
        if mouse_on:
            self._forward_mouse(s, bstate, col, row)
            return
        # Molette : flèches en écran alternatif, historique sinon.
        if self.mouse4(bstate):
            if in_alt:
                s.write(b"\x1b[A")
            else:
                self._scroll(+SCROLL_STEP)
            return
        if self.mouse5(bstate):
            if in_alt:
                s.write(b"\x1b[B")
            else:
                self._scroll(-SCROLL_STEP)
            return
        yfb = self._view_total - 1 - (self._view_start + row)
        if bstate & curses.BUTTON1_PRESSED:
            self._word_held = False
        elif self._word_held:
            # Bouton tenu après un double clic : ni le mouvement ni le
            # relâchement ne doivent réduire le mot sélectionné.
            if bstate & curses.BUTTON1_RELEASED:
                self._word_held = False
                return
            if bstate & curses.REPORT_MOUSE_POSITION:
                return
        if self._agent_double_click((s, col, yfb), bstate):
            self._word_held = bool(bstate & curses.BUTTON1_PRESSED)
            self._select_word(s, col, row, yfb)
        elif bstate & curses.BUTTON1_PRESSED:
            self.selection = ((col, yfb), (col, yfb))
        elif bstate & curses.REPORT_MOUSE_POSITION:
            # La pression peut être absorbée par ncurses (mouvement
            # arrivé dans les 200 ms de mouseinterval) : le premier
            # mouvement ancre alors la sélection.
            if self.selection:
                self.selection = (self.selection[0], (col, yfb))
            else:
                self.selection = ((col, yfb), (col, yfb))
        elif bstate & curses.BUTTON1_RELEASED and self.selection:
            self.selection = (self.selection[0], (col, yfb))
            self._copy_selection()
        elif bstate & curses.BUTTON1_CLICKED:
            # Clic rapide : pression et relâchement en moins de
            # mouseinterval, ncurses ne rapporte que lui ; il efface la
            # sélection, comme dans un terminal ordinaire.
            self.selection = None
        elif bstate & curses.BUTTON2_CLICKED:
            if self.clipboard and s.is_running():
                with s.view() as emu:
                    s.write(emu.paste(self.clipboard))

    def _select_word(self, sess, col, row, yfb):
        """Double clic dans le terminal : sélectionne et copie le mot."""
        with sess.view() as emu:
            lines = emu.visible_lines(self.scroll_offset)
            idx = self._view_start + row
            span = (_word_span(lines[idx], col)
                    if 0 <= idx < len(lines) else None)
        if span is None:
            self.selection = None
            return
        self.selection = ((span[0], yfb), (span[1], yfb))
        self._copy_selection()

    def _link_at(self, sess, col, row):
        """Lien sous la cellule (col, row) du terminal affiché : adresse
        OSC 8 d'abord, sinon adresse ou chemin repéré dans le texte."""
        agent = self._scheduled_agent()
        ws = self._ws()
        # Dossier de travail de l'agent : son cwd, sinon l'espace.
        ws_path = (ws or {}).get("path") or os.getcwd()
        base = os.path.join(ws_path, os.path.expanduser(
            (agent or {}).get("cwd") or ""))

        def resolve(name):
            path = os.path.expanduser(name)
            if not os.path.isabs(path):
                path = os.path.join(base, path)
            return os.path.abspath(path) if os.path.isfile(path) else None

        with sess.view() as emu:
            lines = emu.visible_lines(self.scroll_offset)
            idx = self._view_start + row
            if not 0 <= idx < len(lines) or col < 0:
                return None
            line = lines[idx]
            if col < len(line):
                uri = emu.link_of(line[col])
                if uri:
                    return ("url", uri)
            text = _row_text(line, emu.cols)
        return _link_in_text(text, col, resolve)

    def _open_link_at(self, sess, col, row):
        """Ouvre le lien sous le pointeur ; sans lien, ne fait rien."""
        link = self._link_at(sess, col, row)
        if link is None:
            return
        if link[0] == "url":
            url = link[1]
            if url.startswith("file://"):
                path = os.path.abspath(url[len("file://"):].split("#")[0])
                link = ("file", path, None, None) if os.path.isfile(path) \
                    else None
            elif not url.lower().startswith(OPEN_SCHEMES):
                self._say("lien non ouvert (adresse non prise en charge)")
                return
        if link is None:
            return
        if link[0] == "url":
            ok = self._open_target(("url", link[1]))
            shown = link[1]
        else:
            ok = self._open_target(link)
            shown = link[1] + (":%d" % link[2] if link[2] else "")
        message = ("ouverture de %s" if ok else "ouverture impossible : %s"
                   ) % shown
        self._say(message)
        self.info_popup = (time.monotonic() + self.POPUP_DELAY, message)

    def _open_target(self, target):
        """Lance l'ouverture (navigateur ou éditeur) sans bloquer.
        Renvoie False si rien n'a pu être lancé."""
        try:
            if target[0] == "url":
                import webbrowser
                return bool(webbrowser.open(target[1]))
            _, path, line, column = target
            cmd = _open_command(path, line, column)
            if cmd is None:
                os.startfile(path)      # Windows
                return True
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
        except (OSError, AttributeError, ValueError):
            return False

    @staticmethod
    def _motion_seule(bstate):
        """Vrai pour un événement de mouvement sans bit de bouton."""
        return (bstate & curses.REPORT_MOUSE_POSITION
                and not bstate & ~curses.REPORT_MOUSE_POSITION)

    def _autoscroll(self):
        """Défilement provoqué par un glisser sorti d'un bord vertical.

        Terminal ou journal : un pas SCROLL_STEP par tour de boucle
        dans le sens du pointeur, et l'extrémité de la sélection suit
        la ligne visible du bord franchi. Sans passer par _scroll pour
        le terminal : celui-ci efface la sélection au retour à zéro, ce
        qui tuerait le glisser.
        """
        if not self._drag_dir:
            return
        if self.jsel is not None:
            self._journal_autoscroll()
            return
        if self.selection is None:
            return
        s = self._current_session()
        if s is None or not s.is_running():
            self._drag_dir = 0
            return
        offset = self.scroll_offset + self._drag_dir * SCROLL_STEP
        with s.view() as emu:
            offset = max(0, min(len(emu.scrollback), offset))
            total = len(emu.visible_lines(offset))
        self.scroll_offset = offset
        th = self._layout()["term"][3] - 1
        view_start = max(0, total - th)
        if self._drag_dir < 0:
            yfb = total - 1 - view_start
        else:
            yfb = total - 1 - min(view_start + th - 1, total - 1)
        self.selection = (self.selection[0], (self.selection[1][0], yfb))

    def _copy_selection(self):
        """Relâchement d'une sélection : presse-papiers interne et système.

        Le presse-papiers interne reste la source du clic milieu ; la
        copie système (OSC 52, puis outils natifs) rend le texte
        récupérable hors de pdterm.
        """
        self.clipboard = self._selection_text()
        if not self.clipboard:
            return
        self._copy_system_clipboard(self.clipboard)
        message = "sélection copiée (%d caractères)" % len(self.clipboard)
        self._say(message + " — clic milieu pour coller")
        self.info_popup = (time.monotonic() + self.POPUP_DELAY, message)

    # -- sélection du journal (vue historique) -----------------------------------

    def _journal_pos(self, mx, my):
        """Position dans le journal pour un point de l'écran, ou None.

        La ligne est un indice dans le texte du journal (après repli
        éventuel), compté depuis le haut : la sélection survit au
        défilement. Le point est borné au panneau, colonne et ligne.
        """
        if self._journal_rect is None or not self._journal_lines:
            return None
        jy, jx, jw, jh = self._journal_rect
        lines = self._journal_lines
        end = len(lines) - self.journal_scroll
        start = max(0, end - max(1, jh - 1))
        row = max(0, min(my - (jy + 1), jh - 2))
        idx = max(0, min(start + row, len(lines) - 1))
        col = max(0, min(mx - (jx + 1), jw - 2))
        return (col, idx)

    def _journal_anchor(self, mx, my):
        """Début d'un glisser du journal : la pression ancre l'origine."""
        pos = self._journal_pos(mx, my)
        if pos is not None:
            self.jsel = (pos, pos)

    def _journal_extend(self, mx, my):
        """Extension du glisser : l'extrémité suit le pointeur borné."""
        if self.jsel is None:
            return
        pos = self._journal_pos(mx, my)
        if pos is not None:
            self.jsel = (self.jsel[0], pos)

    @staticmethod
    def _jsel_span(sel, idx):
        """Colonnes surlignées de la ligne idx, None si hors sélection.

        Même sémantique en flux que le terminal, lignes comptées depuis
        le haut : la première ligne va de sa colonne à la fin, les
        intermédiaires entières, la dernière du début à sa colonne.
        Une borne de fin à None signifie « jusqu'à la fin de ligne ».
        """
        (c0, l0), (c1, l1) = sorted(sel, key=lambda p: (p[1], p[0]))
        if l0 == l1:
            return (min(c0, c1), max(c0, c1)) if idx == l0 else None
        if idx == l0:
            return (c0, None)
        if idx == l1:
            return (0, c1)
        return (0, None) if l0 < idx < l1 else None

    def _journal_selection_text(self):
        """Texte sélectionné du journal, même découpe que la
        surbrillance ; les espaces de fin de ligne sont retirés."""
        if self.jsel is None or not self._journal_lines:
            return ""
        lines = self._journal_lines
        (c0, l0), (c1, l1) = sorted(self.jsel, key=lambda p: (p[1], p[0]))
        if l0 >= len(lines):
            return ""
        out = []
        for idx in range(l0, min(l1, len(lines) - 1) + 1):
            row = lines[idx]
            if l0 == l1:
                cells = row[min(c0, c1):max(c0, c1) + 1]
            elif idx == l0:
                cells = row[c0:]
            elif idx == l1:
                cells = row[:c1 + 1]
            else:
                cells = row
            out.append(cells.rstrip())
        return "\n".join(out)

    def _copy_journal_selection(self):
        """Relâchement d'un glisser du journal : presse-papiers interne
        et système, message de statut et popup explicites."""
        self.clipboard = self._journal_selection_text()
        if not self.clipboard:
            return
        self._copy_system_clipboard(self.clipboard)
        message = "sélection copiée (%d caractères)" % len(self.clipboard)
        self._say(message + " — clic milieu pour coller")
        self.info_popup = (time.monotonic() + self.POPUP_DELAY, message)

    def _journal_autoscroll(self):
        """Défilement du journal pendant un glisser sorti du panneau.

        Au-dessus du panneau, la vue remonte vers les lignes plus
        anciennes et l'extrémité de la sélection suit la première ligne
        visible ; en dessous, elle descend vers les lignes plus
        récentes et suit la dernière ligne visible. La limite du texte
        arrête le défilement.
        """
        lines = self._journal_lines
        if self._journal_rect is None or not lines:
            self._drag_dir = 0
            return
        jh = self._journal_rect[3]
        vis = max(1, jh - 1)
        self._scrollers["journal"].move(self._drag_dir * SCROLL_STEP)
        self._scrollers["journal"].clamp(len(lines), vis)
        end = len(lines) - self.journal_scroll
        start = max(0, end - vis)
        if self._drag_dir < 0:
            idx = start
        else:
            idx = min(end - 1, len(lines) - 1)
        col = self.jsel[1][0]
        self.jsel = (self.jsel[0], (col, idx))

    def _click_history(self, mx, my, bstate=0):
        """Souris dans la vue d'historique.

        Vue agent ou vue espace, la liste porte des enregistrements
        (identifiant agent, fichier). La molette fait défiler la section
        visée : lancements (depuis le haut) ou journal (depuis le bas) ;
        la position du pointeur suffit, aucune notion de focus. Le
        journal se sélectionne comme le terminal : pression qui ancre,
        glisser qui étend, clic rapide qui efface — le relâchement est
        traité en amont, dans _handle_mouse. Un mouvement seul ancre la
        sélection dans le panneau (pression absorbée par ncurses),
        l'étend ensuite, et ne fait rien ailleurs. Un clic dans le
        panneau des notifications sélectionne la ligne (Suppr l'efface).
        """
        lay = self._layout()
        lstr, nstr, logr, qstr = self._history_panels(lay["term"])
        if self._motion_seule(bstate):
            jy, jx, jw, jh = logr
            if self.jsel is None:
                # La pression peut être absorbée par ncurses
                # (mouvement arrivé dans les 200 ms de mouseinterval) :
                # le premier mouvement ancre la sélection, comme dans
                # le terminal. Hors du panneau, un mouvement sans
                # sélection ne fait rien.
                if jx <= mx < jx + jw and jy <= my < jy + jh:
                    self._journal_anchor(mx, my)
                return
            row = my - (jy + 1)
            if jx <= mx < jx + jw and row < 0:
                # Au-dessus du panneau : défile vers les lignes plus
                # anciennes et étend par là (voir _autoscroll).
                self._drag_dir = -1
            elif jx <= mx < jx + jw and row >= jh - 1:
                # En dessous : défile vers les lignes plus récentes.
                self._drag_dir = 1
            else:
                self._drag_dir = 0
                if jx <= mx < jx + jw and jy <= my < jy + jh:
                    self._journal_extend(mx, my)
            return
        ny, nx, nw, nh = nstr
        if nx <= mx < nx + nw and ny <= my < ny + nh:
            if self._wheel_list("notif", bstate):
                return
            if bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                self._click_notification(my - ny - 1)
            return
        qy, qx, qw, qh = qstr
        if qx <= mx < qx + qw and qy <= my < qy + qh:
            if self._wheel_list("queue", bstate):
                return
            if bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
                self._click_queue(my - qy - 1)
            return
        jy, jx, jw, jh = logr
        if jx <= mx < jx + jw and jy <= my < jy + jh:
            if self._wheel_list("journal", bstate):
                return
            if bstate & curses.BUTTON1_PRESSED:
                self._journal_anchor(mx, my)
            elif bstate & curses.BUTTON1_CLICKED:
                # Clic rapide : pression et relâchement en moins de
                # mouseinterval, ncurses ne rapporte que lui.
                self.jsel = None
            return
        ly, lx, lw, lh = lstr
        if lx <= mx < lx + lw and ly <= my < ly + lh:
            if self._wheel_list("launch", bstate):
                return
            launches = self._launch_records(self._ws())
            idx = my - ly - 1 + self.launch_scroll
            if 0 <= idx < len(launches):
                # Choisir un journal le met au clavier, comme un clic
                # sur la file : [Suppr], [c], [o] et [w] agissent dessus,
                # et rien d'autre n'est sélectionné (Suppr retirerait
                # sinon le lancement de la file).
                self.focus = "terminal"
                self.queue_sel = None
                self.notif_sel = None
                if self.launch_sel != launches[idx]:
                    self.launch_sel = launches[idx]
                    self.journal_scroll = 0
                    # Le contenu du journal change : la sélection ne
                    # veut plus rien dire.
                    self.jsel = None
            return
        self._say("agent arrêté — [s] ou Entrée démarre")

    def _forward_drag(self, mx, my, bstate):
        """Suite d'un glisser commencé dans un agent suivant la souris.

        ncurses rapporte le mouvement sans le bouton tenu : il est
        mémorisé à la pression. Le mouvement et le relâchement vont à
        l'agent même hors de sa zone (position bornée), sans quoi il
        croirait le bouton toujours enfoncé. Renvoie True si l'événement
        est consommé.
        """
        if self._mouse_held is None:
            return False
        s, button = self._mouse_held
        motion = self._motion_seule(bstate)
        release = bstate & getattr(curses, "BUTTON%d_RELEASED" % (button + 1))
        if not (motion or release):
            return False
        if s is not self._current_session() or not s.is_running():
            self._mouse_held = None
            return False
        ty, tx, tw, th = self._layout()["term"]
        col = max(0, min(mx - tx, tw - 1))
        row = max(0, min(my - ty - 1, th - 2))
        with s.view() as emu:
            data = b""
            if emu.mouse_enabled():
                if release:
                    data = emu.encode_mouse(button, col, row, release=True)
                # Le mode 1000 seul ne demande pas le mouvement.
                elif emu.mouse_modes & {1002, 1003}:
                    data = emu.encode_mouse(button, col, row, motion=True)
        if release:
            self._mouse_held = None
        if data:
            s.write(data)
        return True

    def _forward_mouse(self, s, bstate, col, row):
        with s.view() as emu:
            # Clic rapide : ncurses fusionne pression et relâchement en un
            # seul événement ; l'application attend pourtant les deux.
            clicked = next((
                button for button, n in enumerate((1, 2, 3))
                if bstate & (getattr(curses, "BUTTON%d_CLICKED" % n)
                             | getattr(curses, "BUTTON%d_DOUBLE_CLICKED" % n)
                             | getattr(curses, "BUTTON%d_TRIPLE_CLICKED" % n))
            ), None)
            if clicked is not None:
                self._mouse_held = None
                click = (emu.encode_mouse(clicked, col, row)
                         + emu.encode_mouse(clicked, col, row, release=True))
                repeat = 1
                if bstate & getattr(curses, "BUTTON%d_DOUBLE_CLICKED"
                                    % (clicked + 1)):
                    repeat = 2
                elif bstate & getattr(curses, "BUTTON%d_TRIPLE_CLICKED"
                                      % (clicked + 1)):
                    repeat = 3
                data = click * repeat
            elif bstate & curses.BUTTON1_PRESSED:
                data = emu.encode_mouse(0, col, row)
                self._mouse_held = (s, 0)
            elif bstate & curses.BUTTON2_PRESSED:
                data = emu.encode_mouse(1, col, row)
                self._mouse_held = (s, 1)
            elif bstate & curses.BUTTON3_PRESSED:
                data = emu.encode_mouse(2, col, row)
                self._mouse_held = (s, 2)
            elif bstate & curses.BUTTON1_RELEASED:
                data = emu.encode_mouse(0, col, row, release=True)
            elif bstate & curses.BUTTON2_RELEASED:
                data = emu.encode_mouse(1, col, row, release=True)
            elif bstate & curses.BUTTON3_RELEASED:
                data = emu.encode_mouse(2, col, row, release=True)
            elif self.mouse4(bstate):
                data = emu.encode_mouse(64, col, row)
            elif self.mouse5(bstate):
                data = emu.encode_mouse(65, col, row)
            elif bstate & curses.REPORT_MOUSE_POSITION:
                if sys.platform == "win32":
                    # PDCurses rapporte aussi le simple survol, que seul
                    # le mode 1003 demande.
                    if 1003 not in emu.mouse_modes:
                        return
                    data = emu.encode_mouse(3, col, row, motion=True)
                else:
                    # Mode 1002 : un mouvement implique un bouton tenu.
                    # Glisser rapide, ncurses a absorbé la pression : elle
                    # est restituée ici, bouton gauche supposé.
                    data = emu.encode_mouse(0, col, row)
                    if emu.mouse_modes & {1002, 1003}:
                        data += emu.encode_mouse(0, col, row, motion=True)
                    self._mouse_held = (s, 0)
            else:
                return
        s.write(data)

    def _scroll(self, delta):
        s = self._current_session()
        if s is None:
            return
        with s.view() as emu:
            limit = len(emu.scrollback)
        self.scroll_offset = max(0, min(limit, self.scroll_offset + delta))
        if self.scroll_offset == 0:
            self.selection = None

    def _selection_text(self):
        s = self._current_session()
        if s is None or self.selection is None:
            return ""
        (c0, y0), (c1, y1) = self.selection
        if (y0, c0) > (y1, c1):
            (c0, y0), (c1, y1) = (c1, y1), (c0, y0)
        with s.view() as emu:
            lines = emu.visible_lines(self.scroll_offset)
            total = len(lines)
            # y_depuis_bas décroît quand l'indice de ligne croît : la
            # première ligne de la sélection (yfb le plus grand) a le
            # plus petit indice.
            i0 = max(0, total - 1 - y1)
            i1 = max(0, total - 1 - y0)
            out = []
            for i in range(i0, i1 + 1):
                if i >= total:
                    break
                row = lines[i]
                yfb = total - 1 - i
                if y0 == y1:
                    cells = row[min(c0, c1):max(c0, c1) + 1]
                elif yfb == y1:
                    # Première ligne : de sa colonne à la fin.
                    cells = row[c1:]
                elif yfb == y0:
                    # Dernière ligne : du début à sa colonne.
                    cells = row[:c0 + 1]
                else:
                    # Lignes intermédiaires : entières.
                    cells = row
                text = "".join(cell[0] for cell in cells
                               if not cell[4]).rstrip()
                out.append(text)
        return "\n".join(out)

    # -- actions -----------------------------------------------------------------------

    def _on_resize(self):
        curses.curs_set(0)
        self._fit_displayed()

    def _fit_displayed(self):
        s = self._current_session()
        if s is None or not s.is_running():
            return
        w, h = self._term_size()
        with s.view() as emu:
            same = (emu.cols, emu.rows) == (w, h)
        if not same:
            s.resize(w, h)

    def _spawn_session(self, ws, agent, command=None):
        """Crée la session d'un agent, en remplaçant une session existante.

        `command` remplace la commande des réglages : c'est ainsi que
        les arguments demandés au lancement parviennent au processus.
        Ne touche ni à la sélection ni au focus ; renvoie True si la
        session a pu être créée.
        """
        key = (ws["name"], agent["name"])
        old = self.sessions.get(key)
        if old is not None:
            old.kill()
            del self.sessions[key]
        # La vue historique disparaît : une sélection du journal ne
        # doit pas survivre, [c] doit de nouveau transmettre la lettre.
        self.jsel = None
        if self.history_forced == key:
            self.history_forced = None
        w, h = self._term_size()
        # Le port effectif de notification est exporté aux agents (une
        # variable d'environnement posée dans les réglages a priorité).
        notify_env = {}
        if self.notify_port is not None:
            notify_env["PDTERM_NOTIFY_PORT"] = str(self.notify_port)
            notify_env["PDTERM_NOTIFY_URL"] = ("http://localhost:%d/"
                                               % self.notify_port)
        env = dict(notify_env)
        env.update(agent.get("env") or {})
        try:
            # Journaux et notifications se raccrochent aux identifiants
            # stables : renommer l'espace ou l'agent ne perd rien.
            self.sessions[key] = Session(
                ws["name"], ws["path"], agent["name"],
                command if command is not None else agent["command"],
                cols=w, rows=h,
                cwd=os.path.expanduser(agent.get("cwd") or ""),
                extra_env=env,
                log_dir=launch_log_dir(ws["id"], agent["id"]),
                workspace_id=ws["id"], agent_id=agent["id"],
                on_exit=self.exit_events.append)
        except OSError as e:
            self._say("démarrage impossible : %s" % e)
            return False
        return True

    def _agent_command(self, ws, agent):
        """Commande effective d'un agent, arguments compris.

        Sans dialogue : les dernières valeurs saisies au lancement sont
        réutilisées, à défaut les valeurs par défaut des réglages ; s'il
        manque encore une valeur, l'agent part avec sa commande brute.
        C'est la voie des démarrages planifiés, qui ne peuvent pas poser
        de question.
        """
        spec = _args_spec(agent)
        if not spec:
            return agent["command"]
        last = self.args_values.get((ws["name"], agent["name"]), {})
        values = {}
        for name, default in spec:
            v = last.get(name, default)
            if v is None:
                return agent["command"]
            values[name] = v
        return _apply_args(agent["command"], values)

    def _ask_agent_args(self, ws, agent, spec):
        """Dialogue des arguments demandés au lancement d'un agent.

        Un champ par argument défini dans les réglages, prérempli du
        dernier usage, sinon de la valeur par défaut. Un argument sans
        défaut est requis ; avec un défaut (même vide), il peut rester
        vide. Renvoie la commande complète, ou None si annulé — le
        lancement est alors abandonné. `spec` : [(nom, défaut)] ; une
        simple liste de noms est acceptée.
        """
        spec = [s if isinstance(s, tuple) else (s, None) for s in spec]
        names = [n for n, _ in spec]
        title = "Lancement de « %s » — arguments" % agent["name"]
        last = self.args_values.get((ws["name"], agent["name"]), {})
        initials = [last.get(n, d if d is not None else "")
                    for n, d in spec]

        def validate(vals):
            values = [v[0].strip() for v in vals]
            for (label, default), v in zip(spec, values):
                if not v and default is None:
                    return ("« %s » est requis" % label, None)
            return (None, values)

        values = self._form(title, names, initials, validate)
        if values is None:
            return None
        chosen = dict(zip(names, values))
        self.args_values[(ws["name"], agent["name"])] = chosen
        return _apply_args(agent["command"], chosen)

    def _start_agent(self, agent=None):
        ws = self._ws()
        if ws is None:
            self._say("créez d'abord un espace de travail")
            return
        if agent is None:
            agents = self._agents()
            if not agents:
                self._say("aucun agent dans cet espace")
                return
            agent = agents[self.agent_cursor]
        key = (ws["name"], agent["name"])
        old = self.sessions.get(key)
        if old is not None and old.is_running():
            # Déjà en cours : le nouveau lancement attend son tour.
            self._enqueue_agent(ws, agent)
            return
        # Arguments demandés dans les réglages : le dialogue les
        # réclame avant chaque lancement manuel.
        command = agent["command"]
        spec = _args_spec(agent)
        if spec:
            command = self._ask_agent_args(ws, agent, spec)
            if command is None:
                return
        if not self._spawn_session(ws, agent, command=command):
            return
        self.selected_ws = ws["name"]
        self.selected_agent = agent["name"]
        self._sync_ws_cursor()
        self.scroll_offset = 0
        self._say("agent « %s » démarré" % agent["name"])

    def _enqueue_agent(self, ws=None, agent=None):
        """Ajoute un lancement de l'agent à sa file d'attente.

        Les arguments définis sont demandés comme pour un démarrage ; le
        lancement partira quand la session en cours sera terminée. Un
        agent arrêté démarre tout de suite, la file n'a pas lieu d'être.
        """
        ws = ws or self._ws()
        if ws is None:
            return
        if agent is None:
            agents = self._agents()
            if not agents:
                self._say("aucun agent dans cet espace")
                return
            agent = agents[min(self.agent_cursor, len(agents) - 1)]
        sess = self.sessions.get((ws["name"], agent["name"]))
        if sess is None or not sess.is_running():
            self._start_agent(agent)
            return
        command = agent["command"]
        label = command
        spec = _args_spec(agent)
        if spec:
            command = self._ask_agent_args(ws, agent, spec)
            if command is None:
                return
            values = self.args_values.get((ws["name"], agent["name"]), {})
            label = " ".join("%s=%s" % (n, values.get(n, ""))
                             for n, _ in spec)
        items = self.queue.setdefault(agent["id"], [])
        items.append({"command": command, "label": label})
        self._say("« %s » en file d'attente (%d en attente)"
                  % (agent["name"], len(items)))

    def _run_queues(self):
        """Démarre le lancement suivant des agents dont la session est
        finie. On attend que le journal du lancement fini soit finalisé :
        il reste ainsi consultable, et l'historique a pu le montrer."""
        for agent_id, items in list(self.queue.items()):
            found = None
            for ws in self.store.workspaces:
                for a in ws["agents"]:
                    if a["id"] == agent_id:
                        found = (ws, a)
            if found is None or not items:
                del self.queue[agent_id]
                continue
            ws, agent = found
            sess = self.sessions.get((ws["name"], agent["name"]))
            if sess is not None:
                if sess.is_running():
                    continue
                path = getattr(sess, "log_path", None)
                if path and not os.path.exists(path):
                    continue
            item = items.pop(0)
            if not items:
                del self.queue[agent_id]
            if self._spawn_session(ws, agent, command=item["command"]):
                if (ws["name"], agent["name"]) == (self.selected_ws,
                                                   self.selected_agent):
                    self.scroll_offset = 0
                self._say("agent « %s » relancé depuis la file d'attente"
                          % agent["name"])

    def _send_focus_events(self):
        """Mode 1004 : prévient les agents qui le demandent quand leur
        terminal gagne ou perd le focus (CSI I / CSI O). Il l'a quand il
        est affiché avec le focus clavier ; l'état est envoyé au premier
        passage si l'agent ne l'a pas, puis à chaque changement."""
        shown = None if self._journal_view_visible() \
            else self._current_session()
        for sess in list(self.sessions.values()):
            if not sess.is_running():
                continue
            with sess.view() as emu:
                wanted = emu.focus_events
            if not wanted:
                sess.focus_sent = None      # à renvoyer s'il le réactive
                continue
            has = sess is shown and self.focus == "terminal"
            last = getattr(sess, "focus_sent", None)
            if last == has or (last is None and has):
                sess.focus_sent = has
                continue
            sess.focus_sent = has
            sess.write(b"\x1b[I" if has else b"\x1b[O")

    def _watch_activity(self):
        """Suit l'activité des agents en cours : occupé, au repos, ou en
        attente d'une réponse (question à l'écran).

        Un agent qui a travaillé au moins ACTIVITY_MIN_BUSY secondes puis
        passe au repos, ou qui se met à attendre une réponse, produit
        une notification interne (panneau et popup) — sauf l'agent dont
        le terminal est affiché, qu'on a déjà sous les yeux. Le repos
        n'est confirmé qu'après ACTIVITY_IDLE_CONFIRM secondes de calme.
        """
        now = time.monotonic()
        shown = None if self._journal_view_visible() else \
            self._current_session()
        self._notify_exits(shown)
        for (ws_name, agent_name), sess in list(self.sessions.items()):
            if not sess.is_running():
                continue
            state = getattr(sess, "activity", None)
            if sess.is_busy():
                if state != "busy":
                    sess.activity = "busy"
                    sess.busy_since = now
                sess.quiet_since = None
                continue
            if getattr(sess, "quiet_since", None) is None:
                sess.quiet_since = now
            if now - sess.quiet_since < ACTIVITY_IDLE_CONFIRM:
                continue
            with sess.view() as emu:
                waiting = _screen_waiting(emu.visible_lines())
            new = "waiting" if waiting else "idle"
            if new == state:
                continue
            worked = (state == "busy" and now - getattr(
                sess, "busy_since", now) >= ACTIVITY_MIN_BUSY)
            sess.activity = new
            if sess is shown or not (new == "waiting" or worked):
                continue
            agent = None
            ws = self.store.get(ws_name)
            for a in (ws or {}).get("agents", []):
                if a["name"] == agent_name:
                    agent = a
            if agent is None:
                continue
            if new == "waiting":
                self.notifications.add(agent["id"], "attente",
                                       "attend une réponse")
            else:
                self.notifications.add(agent["id"], "repos",
                                       "a fini de travailler")

    def _notify_exits(self, shown):
        """Notifie les agents qui se sont terminés d'eux-mêmes.

        FIN pour une sortie à 0, ERREUR sinon (code de sortie ou signal).
        Rien pour un arrêt demandé (bouton, planification, fermeture de
        pdterm) ni pour l'agent dont le terminal est affiché : son titre
        dit déjà « terminé ». Les événements viennent d'une file car le
        processus est attendu par un autre fil ; une session remplacée
        entre-temps (lancement de la file d'attente) est notifiée aussi :
        l'arrêt demandé se juge à la mort du processus (ended_by_kill).
        """
        while self.exit_events:
            sess = self.exit_events.popleft()
            if (sess.ended_by_kill or sess is shown
                    or sess.exit_code is None):
                continue
            if not any(a["id"] == sess.agent_id
                       for ws in self.store.workspaces
                       for a in ws["agents"]):
                continue                    # agent supprimé entre-temps
            code = sess.exit_code
            if code == 0:
                status, message = "fin", "s'est terminé normalement"
            elif code > 0:
                status = "erreur"
                message = "s'est terminé avec le code %d" % code
            else:
                status = "erreur"
                message = "interrompu par le signal %d" % -code
            self.notifications.add(sess.agent_id, status, message)

    def _queue_items(self, ws, agent=None):
        """Lancements en attente : de l'agent, ou de tout l'espace.
        [(identifiant agent, rang, élément)]."""
        agents = [agent] if agent is not None else ws["agents"]
        out = []
        for a in agents:
            for i, item in enumerate(self.queue.get(a["id"], [])):
                out.append((a["id"], i, item))
        return out

    def _stop_agent(self):
        s = self._current_session()
        if s is None:
            return
        s.kill()
        self._say("agent « %s » arrêté" % self.selected_agent)

    def _toggle_agent(self):
        s = self._current_session()
        if s is not None and s.is_running():
            self._stop_agent()
        else:
            self._start_agent()

    # -- planification -----------------------------------------------------------------

    def _check_schedules(self):
        """Déclenche les démarrages planifiés, à chaque tour de boucle.

        Pas un cron : les échéances vivent en mémoire, initialisées à
        maintenant + intervalle — aucun rattrapage après un
        redémarrage de pdterm. Un agent qui tourne est tué puis
        relancé.
        """
        now = time.time()
        for ws in self.store.workspaces:
            for a in ws["agents"]:
                sched = a.get("schedule")
                if not sched:
                    continue
                key = (ws["name"], a["name"])
                nxt = self.next_run.get(key)
                if nxt is None:
                    self.next_run[key] = now + sched["every"] * 60
                elif now >= nxt:
                    if self._spawn_session(ws, a,
                                           command=self._agent_command(ws, a)):
                        self._say("planification : agent « %s » lancé"
                                  % a["name"])
                    self.next_run[key] = time.time() + sched["every"] * 60

    def _scheduled_agent(self):
        """L'agent sélectionné dans l'espace sélectionné, ou None."""
        for a in self._agents():
            if a["name"] == self.selected_agent:
                return a
        return None

    def _edit_schedule(self):
        """Formulaire de planification de l'agent sélectionné.

        Deux champs : délai avant le premier démarrage, puis intervalle
        entre deux lancements. L'enregistrement repart de maintenant.
        """
        if self.selected_ws is None or self.selected_agent is None:
            self._say("sélectionnez un agent")
            return
        agent = self._scheduled_agent()
        if agent is None:
            return
        sched = agent.get("schedule")
        if sched:
            title = "Planification de « %s »" % self.selected_agent
            first_init = _fmt_prompt_hm(sched["first"])
            every_init = _fmt_prompt_hm(sched["every"])
        else:
            title = "Nouvelle planification de « %s »" % self.selected_agent
            first_init = ""
            every_init = ""
        first_text = self._prompt(
            title + " — délai du premier démarrage", initial=first_init,
            hint="délai h:min ou minutes, ex. 0:10 ou 30")
        if first_text is None:
            return
        first, err = _parse_hm(first_text)
        if err:
            self._say(err)
            return
        every_text = self._prompt(
            title + " — intervalle entre deux lancements",
            initial=every_init, hint="intervalle h:min, ex. 2:00")
        if every_text is None:
            return
        every, err = _parse_hm(every_text)
        if err:
            self._say(err)
            return
        if every < 1:
            self._say("l'intervalle doit valoir au moins une minute")
            return
        try:
            self.store.set_schedule(self.selected_ws, self.selected_agent,
                                    first, every)
        except ValueError as e:
            self._say(str(e))
            return
        self.next_run[(self.selected_ws, self.selected_agent)] = \
            time.time() + first * 60
        self._say("planification enregistrée — premier démarrage "
                  "dans %s" % _fmt_hm(first))

    def _delete_schedule(self):
        """Retire la planification de l'agent sélectionné."""
        if self.selected_ws is None or self.selected_agent is None:
            self._say("sélectionnez un agent")
            return
        agent = self._scheduled_agent()
        if agent is None or not agent.get("schedule"):
            self._say("aucune planification pour cet agent")
            return
        self.store.clear_schedule(self.selected_ws, self.selected_agent)
        self.next_run.pop((self.selected_ws, self.selected_agent), None)
        self._say("planification supprimée")

    def _add_workspace(self, initial=False):
        title = "Nouvel espace de travail"
        if initial and not self.store.names():
            title += " (obligatoire pour commencer)"

        def validate(vals):
            name = vals[0][0].strip()
            path = vals[1][0].strip()
            if not name:
                return ("le nom est requis", None)
            if self.store.get(name):
                return ("un espace nommé « %s » existe déjà" % name, None)
            if not path:
                return ("le dossier est requis", None)
            if not os.path.isdir(os.path.abspath(os.path.expanduser(path))):
                return ("dossier introuvable : %s" % path, None)
            return (None, (name, path))

        # Formulaire à deux champs, comme les réglages d'agent : le
        # collage y passe par la gestion des presses bracketed, là où
        # l'ancienne invite mono-champ validait sur une fin de ligne
        # collée (chemin copié avec son retour à la ligne).
        res = self._form(title, ["Nom", "Dossier"], ["", ""], validate)
        if res is None:
            return
        name, path = res
        try:
            self.store.add_workspace(name, path)
        except ValueError as e:
            self._say(str(e))
            return
        self.ws_cursor = self.store.names().index(name)
        self.selected_ws = name
        self._sync_ws_cursor()
        self.focus = "agents"

    def _edit_workspace(self):
        """Formulaire des réglages de l'espace : nom et dossier.

        Le dossier sert de dossier courant aux agents sans dossier
        propre ; les sessions déjà lancées gardent leur dossier, seuls
        les prochains lancements utilisent le nouveau.
        """
        if self.selected_ws is None:
            names = self.store.names()
            if not names:
                self._say("créez d'abord un espace de travail")
                return
            self.selected_ws = names[self.ws_cursor]
        ws = self._ws()
        old = self.selected_ws

        def validate(vals):
            name = vals[0][0].strip()
            path = vals[1][0].strip()
            if not name:
                return ("le nom est requis", None)
            if name != old and self.store.get(name):
                return ("un espace nommé « %s » existe déjà" % name, None)
            if not path:
                return ("le dossier est requis", None)
            existant = os.path.isdir(os.path.abspath(
                os.path.expanduser(path)))
            if not existant:
                return ("dossier introuvable : %s" % path, None)
            return (None, (name, path))

        res = self._form("Réglages de l'espace « %s »" % old,
                         ["Nom", "Dossier"],
                         [old, ws.get("path") or ""], validate)
        if res is None:
            return
        new, path = res
        if new != old:
            old_sessions = {k: v for k, v in self.sessions.items()
                            if k[0] == old}
            try:
                self.store.rename_workspace(old, new)
            except ValueError as e:
                self._say(str(e))
                return
            for (w, a), sess in old_sessions.items():
                del self.sessions[(w, a)]
                self.sessions[(new, a)] = sess
            for (w, a) in list(self.next_run):
                if w == old:
                    self.next_run[(new, a)] = self.next_run.pop((w, a))
        try:
            self.store.set_workspace_path(new, path)
        except ValueError as e:
            self._say(str(e))
            return
        self.selected_ws = new
        self._sync_ws_cursor()

    def _delete_workspace(self):
        if self.selected_ws is None:
            self._say("sélectionnez un espace de travail")
            return
        ws = self._ws()
        n = len(ws["agents"]) if ws else 0
        if not self._confirm("Supprimer l'espace « %s » et ses %d agents ?"
                             % (self.selected_ws, n)):
            return
        for (w, a), sess in list(self.sessions.items()):
            if w == self.selected_ws:
                sess.kill()
                del self.sessions[(w, a)]
        self.next_run = {k: v for k, v in self.next_run.items()
                         if k[0] != self.selected_ws}
        try:
            self.store.remove_workspace(self.selected_ws)
        except ValueError as e:
            self._say(str(e))
            return
        self.selected_ws = None
        self.selected_agent = None
        self.ws_cursor = 0
        self.focus = "workspaces"

    def _add_agent(self):
        if self.selected_ws is None:
            names = self.store.names()
            if not names:
                self._say("créez d'abord un espace de travail")
                return
            self.selected_ws = names[self.ws_cursor]
        res = self._agent_form("Nouvel agent", {})
        if res is None:
            return
        try:
            self.store.add_agent(self.selected_ws, res["name"],
                                 res["command"], res["cwd"], res["env"],
                                 res["args"])
        except ValueError as e:
            self._say(str(e))
            return
        self.agent_cursor = len(self._agents()) - 1
        self.selected_agent = res["name"]
        self._sync_ws_cursor()
        self.focus = "agents"

    def _edit_agent(self):
        """Formulaire des réglages de l'agent sélectionné."""
        if self.selected_agent is None:
            self._say("sélectionnez un agent")
            return
        agent = None
        for a in self._agents():
            if a["name"] == self.selected_agent:
                agent = a
                break
        if agent is None:
            return
        saved_env = agent.get("env") or {}
        env_text = " ".join("%s=%s" % (k, v)
                            for k, v in sorted(saved_env.items()))
        res = self._agent_form(
            "Réglages de l'agent « %s »" % self.selected_agent,
            {"name": agent["name"], "command": agent["command"],
             "cwd": agent.get("cwd") or "", "env": env_text,
             "args": agent.get("args") or ""},
            original_name=agent["name"])
        if res is None:
            return
        old = self.selected_agent
        try:
            self.store.update_agent(self.selected_ws, old, res["name"],
                                    res["command"], res["cwd"], res["env"],
                                    res["args"])
        except ValueError as e:
            self._say(str(e))
            return
        key = (self.selected_ws, old)
        if old != res["name"] and key in self.sessions:
            self.sessions[(self.selected_ws, res["name"])] = \
                self.sessions.pop(key)
        if old != res["name"] and key in self.next_run:
            self.next_run[(self.selected_ws, res["name"])] = \
                self.next_run.pop(key)
        self.selected_agent = res["name"]
        self.agent_cursor = [a["name"] for a in self._agents()].index(res["name"])
        sess = self._current_session()
        if sess is not None and sess.is_running():
            self._say("réglages enregistrés — appliqués au prochain "
                      "démarrage")
        else:
            self._say("réglages enregistrés")

    def _duplicate_agent(self):
        """Duplique l'agent pointé et sélectionne la copie.

        La copie arrive juste sous l'original, arrêtée et sans
        planification ; [r] permet ensuite de la renommer ou de la régler.
        """
        agents = self._agents()
        if not agents or self.selected_ws is None:
            self._say("sélectionnez un agent")
            return
        name = agents[min(self.agent_cursor, len(agents) - 1)]["name"]
        try:
            new = self.store.duplicate_agent(self.selected_ws, name)
        except ValueError as e:
            self._say(str(e))
            return
        self.selected_agent = new
        self.agent_cursor = [a["name"] for a in self._agents()].index(new)
        self._sync_ws_cursor()
        self._say("agent « %s » dupliqué en « %s » — [r] pour le régler"
                  % (name, new))

    def _delete_agent(self):
        if self.selected_agent is None:
            self._say("sélectionnez un agent")
            return
        if not self._confirm("Supprimer l'agent « %s » ?"
                             % self.selected_agent):
            return
        key = (self.selected_ws, self.selected_agent)
        agent = self._scheduled_agent()
        if agent is not None:
            self.queue.pop(agent["id"], None)
        if key in self.sessions:
            self.sessions[key].kill()
            del self.sessions[key]
        self.next_run.pop(key, None)
        try:
            self.store.remove_agent(self.selected_ws, self.selected_agent)
        except ValueError as e:
            self._say(str(e))
            return
        self.selected_agent = None
        self.agent_cursor = 0

    def _quit(self):
        n = sum(1 for s in self.sessions.values() if s.is_running())
        msg = ("Quitter pdterm ? %d agent(s) en cours seront arrêtés."
               % n) if n else "Quitter pdterm ?"
        if self._confirm(msg):
            for sess in self.sessions.values():
                sess.kill()
            # Les threads d'escalade sont des démons : on les attend
            # (borné) pour que SIGTERM/SIGKILL partent avant la sortie.
            limit = time.monotonic() + 4.0
            for sess in self.sessions.values():
                sess.wait_stopped(max(0.0, limit - time.monotonic()))
            self.running = False

    # -- boîtes de dialogue ---------------------------------------------------------------

    def _prompt(self, title, initial="", hint=""):
        rows, cols = self.stdscr.getmaxyx()
        w = min(max(50, len(title) + 20), cols - 4)
        h = 6 if hint else 5
        y = (rows - h) // 2
        x = (cols - w) // 2
        win = curses.newwin(h, w, y, x)
        win.keypad(True)
        text = initial
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        self._mouse_passthrough(False)
        try:
            while True:
                win.erase()
                self._dialog_border(win)
                self._safe_addstr(win, 1, 2, title[:w - 4], curses.A_BOLD)
                shown = text[-(w - 6):]
                self._safe_addstr(win, 2, 2, shown)
                if hint:
                    self._safe_addstr(win, 3, 2, hint[:w - 4],
                                      curses.A_DIM)
                win.move(2, 2 + len(shown))
                win.refresh()
                ch = win.get_wch()
                if isinstance(ch, int):
                    if ch in (curses.KEY_BACKSPACE, 127, 8):
                        text = text[:-1]
                    elif ch in (curses.KEY_ENTER, 10, 13):
                        return text
                    elif ch == curses.KEY_RESIZE:
                        return self._prompt(title, text, hint)
                elif isinstance(ch, tuple) and ch and ch[0] == "paste":
                    room = max(0, w - 6 - len(text))
                    text += _paste_text(ch[1])[:room]
                else:
                    if ch in ("\r", "\n"):
                        return text
                    if ch == "\x1b":
                        return None
                    if ch == "\x7f" or ch == "\b":
                        text = text[:-1]
                    elif ord(ch) >= 32 and len(text) < w - 6:
                        text += ch
        finally:
            self._mouse_passthrough(True)
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def _confirm(self, question):
        rows, cols = self.stdscr.getmaxyx()
        w = min(max(46, len(question) + 8), cols - 4)
        h = 5
        y = (rows - h) // 2
        x = (cols - w) // 2
        win = curses.newwin(h, w, y, x)
        win.keypad(True)
        self._mouse_passthrough(False)
        try:
            while True:
                win.erase()
                self._dialog_border(win)
                self._safe_addstr(win, 1, 2, question[:w - 4], curses.A_BOLD)
                self._safe_addstr(win, 3, 2, "[o] oui   [n] non — Entrée : oui",
                                  curses.A_DIM)
                win.refresh()
                ch = win.get_wch()
                if isinstance(ch, str):
                    if ch in "oOyY":
                        return True
                    if ch in "nN" or ch == "\x1b":
                        return False
                    if ch in ("\r", "\n"):
                        return True
                elif ch in (curses.KEY_ENTER, 10, 13):
                    return True
                elif ch == curses.KEY_RESIZE:
                    return self._confirm(question)
        finally:
            self._mouse_passthrough(True)

    def _help(self):
        """Fenêtre d'aide modale : les touches et gestes de la souris.

        Défile avec les flèches, PgUp/PgDown, Début/Fin et la molette ;
        se ferme avec Échap, Entrée, q ou ?.
        """
        rows, cols = self.stdscr.getmaxyx()
        lines = HELP_LINES
        w = min(max(40, max(_columns(l) for l in lines) + 6), cols - 2)
        h = min(len(lines) + 4, rows - 2)
        if h < 5 or w < 20:
            return
        y = (rows - h) // 2
        x = (cols - w) // 2
        win = curses.newwin(h, w, y, x)
        win.keypad(True)
        view = h - 4
        top = 0
        self._mouse_passthrough(False)
        try:
            while True:
                top = max(0, min(top, max(0, len(lines) - view)))
                win.erase()
                self._dialog_border(win)
                self._safe_addstr(win, 0, 3, " Aide ", curses.A_BOLD)
                inner = w - 4
                cells = _scrollbar_cells(view, len(lines), view, top)
                if cells is not None:
                    inner -= 1
                for i, line in enumerate(lines[top:top + view]):
                    head = line.endswith(":")
                    self._safe_addstr(win, 2 + i, 2, line[:inner],
                                      curses.A_BOLD if head else 0)
                if cells is not None:
                    for i, c in enumerate(cells):
                        self._safe_addstr(win, 2 + i, w - 3, c,
                                          self._ui_orange_attr()
                                          | (curses.A_DIM
                                             if c == SCROLL_TRACK else 0))
                self._safe_addstr(win, h - 2, 2,
                                  "↑↓ PgUp/PgDn : défiler — Échap : fermer",
                                  curses.A_DIM)
                win.refresh()
                ch = win.get_wch()
                if isinstance(ch, str):
                    if ch in ("\x1b", "\r", "\n", "q", "Q", "?"):
                        return
                elif ch in (curses.KEY_ENTER, 10, 13):
                    return
                elif ch == curses.KEY_UP:
                    top -= 1
                elif ch == curses.KEY_DOWN:
                    top += 1
                elif ch == curses.KEY_PPAGE:
                    top -= view
                elif ch == curses.KEY_NPAGE:
                    top += view
                elif ch == curses.KEY_HOME:
                    top = 0
                elif ch == curses.KEY_END:
                    top = len(lines)
                elif ch == curses.KEY_RESIZE:
                    return self._help()
        finally:
            self._mouse_passthrough(True)

    def _form(self, title, labels, values, validate):
        """Formulaire modal générique : champs, curseur, collage.

        `values` donne la valeur initiale de chaque champ. `validate`
        reçoit les valeurs courantes (liste de listes d'un élément) et
        renvoie un couple (erreur, résultat) : une erreur non nulle est
        affichée et le formulaire reste ouvert, sinon le résultat est
        renvoyé — None si l'utilisateur a annulé (Échap).
        """
        rows, cols = self.stdscr.getmaxyx()
        vals = [[v] for v in values]
        labw = max(len(l) for l in labels)
        w = min(max(64, labw + 44), cols - 4)
        h = len(labels) + 7
        y = (rows - h) // 2
        x = (cols - w) // 2
        win = curses.newwin(h, w, y, x)
        win.keypad(True)
        cur = 0                  # champ actif
        pos = [0] * len(labels)  # curseur dans chaque champ
        error = ""
        prefix = labw + 5        # « Nom      : »
        visw = max(4, w - prefix - 4)

        def insert(c):
            """Insère un caractère à la position du curseur."""
            v = vals[cur][0]
            p = pos[cur]
            vals[cur][0] = v[:p] + c + v[p:]
            pos[cur] = p + 1

        def render():
            win.erase()
            self._dialog_border(win)
            self._safe_addstr(win, 1, 2, title[:w - 4], curses.A_BOLD)
            for i, label in enumerate(labels):
                self._safe_addstr(win, 2 + i, 2,
                                  ("%-*s : " % (labw, label)),
                                  curses.A_BOLD if i == cur else 0)
                val = vals[i][0]
                off = max(0, min(pos[i] - visw + 1, max(0, len(val) - visw)))
                self._safe_addstr(win, 2 + i, 2 + prefix, val[off:off + visw])
            if error:
                self._safe_addstr(win, h - 3, 2, error[:w - 4], curses.A_BOLD)
            self._safe_addstr(win, h - 2, 2,
                              "Entrée : valider — Échap : annuler — "
                              "Tab : champ suivant", curses.A_DIM)
            # Curseur sur la valeur du champ actif, APRÈS tous les
            # tracés : addstr avance le curseur de la fenêtre, un
            # déplacement antérieur serait écrasé par la ligne d'aide.
            val = vals[cur][0]
            off = max(0, min(pos[cur] - visw + 1, max(0, len(val) - visw)))
            cx = min(2 + prefix + (pos[cur] - off), w - 2)
            try:
                win.move(2 + cur, cx)
            except curses.error:
                pass
            win.refresh()

        def validate_now():
            """Vérifie les champs ; renseigne `error` ou renvoie le résultat."""
            nonlocal error
            err, res = validate(vals)
            if err:
                error = err
                return None
            return res

        def backspace():
            p = pos[cur]
            if p > 0:
                v = vals[cur][0]
                vals[cur][0] = v[:p - 1] + v[p:]
                pos[cur] = p - 1

        try:
            curses.curs_set(1)
        except curses.error:
            pass
        self._mouse_passthrough(False)
        try:
            while True:
                render()
                ch = self._next_key(win)
                if ch is None:
                    continue
                if isinstance(ch, tuple) and ch and ch[0] == "paste":
                    # Presse-papiers inséré au curseur : coller ne doit
                    # ni valider (fin de ligne) ni annuler (échappement).
                    for c in _paste_text(ch[1]):
                        insert(c)
                    error = ""
                    continue
                step = _word_step(ch)
                if step:
                    pos[cur] = _word_move(vals[cur][0], pos[cur], step)
                    continue
                if isinstance(ch, int):
                    if ch in (curses.KEY_ENTER, 10, 13):
                        res = validate_now()
                        if res is not None:
                            return res
                        continue
                    if ch in (curses.KEY_DOWN, curses.KEY_BTAB):
                        cur = (cur + 1) % len(labels)
                        pos[cur] = min(pos[cur], len(vals[cur][0]))
                    elif ch == curses.KEY_UP:
                        cur = (cur - 1) % len(labels)
                        pos[cur] = min(pos[cur], len(vals[cur][0]))
                    elif ch == curses.KEY_LEFT:
                        pos[cur] = max(0, pos[cur] - 1)
                    elif ch == curses.KEY_RIGHT:
                        pos[cur] = min(len(vals[cur][0]), pos[cur] + 1)
                    elif ch == curses.KEY_HOME:
                        pos[cur] = 0
                    elif ch == curses.KEY_END:
                        pos[cur] = len(vals[cur][0])
                    elif ch in (curses.KEY_BACKSPACE, 127, 8):
                        backspace()
                        error = ""
                    elif ch == curses.KEY_DC:
                        p = pos[cur]
                        v = vals[cur][0]
                        vals[cur][0] = v[:p] + v[p + 1:]
                    continue
                if ch == "\x1b":
                    return None
                if ch in ("\r", "\n"):
                    # Entrée peut arriver en caractère de contrôle : mêmes
                    # effets que la touche KEY_ENTER ci-dessus.
                    res = validate_now()
                    if res is not None:
                        return res
                    continue
                if ch in ("\x7f", "\b"):
                    backspace()
                    error = ""
                    continue
                if ch == "\t":
                    cur = (cur + 1) % len(labels)
                    pos[cur] = min(pos[cur], len(vals[cur][0]))
                    error = ""
                    continue
                if len(ch) == 1 and (32 <= ord(ch) < 127 or ord(ch) > 160):
                    insert(ch)
                    error = ""
        finally:
            self._mouse_passthrough(True)
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def _agent_form(self, title, values, original_name=None):
        """Formulaire modal des réglages d'un agent, création comme édition.

        `values` donne les valeurs initiales (name, command, cwd, env,
        args). Renvoie un dict validé {name, command, cwd, env, args}
        ou None si annulé. Une erreur (champ requis, nom déjà pris,
        affectation d'env invalide) s'affiche dans le formulaire sans
        le fermer.
        """
        def validate(vals):
            name = vals[0][0].strip()
            command = vals[1][0].strip()
            cwd = vals[2][0].strip()
            env, env_err = _parse_env(vals[3][0].strip())
            if env_err:
                return (env_err, None)
            # Arguments demandés au lancement : « NOM » ou « NOM=défaut »
            # séparés par des espaces (guillemets pour un défaut avec
            # espaces), cités dans la commande par $NOM ou ${NOM} ; vide
            # pour un agent sans paramètre.
            args = vals[4][0].strip()
            _, args_err = _parse_args_spec(args)
            if args_err:
                return (args_err, None)
            if not command:
                return ("la commande est requise", None)
            if not name:
                if command.split():
                    name = command.split()[0]
                else:
                    return ("le nom est requis", None)
            for a in self._agents():
                if a["name"] == name and name != original_name:
                    return ("un agent nommé « %s » existe déjà" % name, None)
            return (None, {"name": name, "command": command,
                           "cwd": cwd or None, "env": env,
                           "args": args or None})

        return self._form(
            title, ["Nom", "Commande", "Dossier", "Env", "Arguments"],
            [values.get(k, "")
             for k in ("name", "command", "cwd", "env", "args")],
            validate)

    def _mouse_passthrough(self, enabled):
        """Rend la souris au terminal hôte, ou la reprend.

        Pendant une boîte modale, la souris n'est plus capturée par
        pdterm : la sélection et la copie natives du terminal
        redeviennent possibles dans la boîte.
        """
        try:
            if enabled:
                curses.mousemask(curses.ALL_MOUSE_EVENTS
                                 | curses.REPORT_MOUSE_POSITION)
            else:
                curses.mousemask(0)
        except curses.error:
            pass

    def _safe_addstr(self, win_or_scr, y, x, text, attr=0):
        try:
            win_or_scr.addstr(y, x, text, attr)
        except curses.error:
            pass

    # -- dessin -----------------------------------------------------------------------

    def _draw(self):
        s = self.stdscr
        s.erase()
        lay = self._layout()
        self._buttons = []
        self._panel_buttons = []
        self._rules_h = set()
        self._rules_v = set()
        self._bars = {}
        self._tick_popup()
        self._update_unread()
        ws_names = self.store.names()
        self.ws_view = self._panel_view(self.ws_view, self.ws_cursor,
                                        len(ws_names),
                                        self._panel_items_visible(
                                            lay["ws"][3] - 1))
        self._draw_panel(lay["ws"], "Espaces", ws_names,
                         self.ws_cursor, self.selected_ws,
                         self.focus == "workspaces", self._ws_badge,
                         plus_action="add_ws", view=self.ws_view,
                         marker=self._ws_marker, bar_key="ws")
        agents = [a["name"] for a in self._agents()]
        self.ag_view = self._panel_view(self.ag_view, self.agent_cursor,
                                        len(agents),
                                        self._panel_items_visible(
                                            lay["ag"][3] - 2))
        self._draw_panel(lay["ag"], "Agents", agents, self.agent_cursor,
                         self.selected_agent, self.focus == "agents",
                         self._agent_badge, plus_action="add_agent",
                         bottom_buttons=[("Démarrer", "start"),
                                         ("Arrêter", "stop")],
                         view=self.ag_view, suffix=self._agent_title,
                         marker=self._agent_marker, bar_key="ag")
        if lay.get("sched"):
            self._draw_schedule(lay["sched"])
        self._draw_terminal(lay["term"])
        self._draw_separator(lay)
        self._draw_rules()
        self._draw_status(lay)
        self._draw_popup(lay)
        s.refresh()

    def _ws_badge(self, name):
        """● si au moins un agent de l'espace est en cours."""
        for (ws_name, _), sess in list(self.sessions.items()):
            if ws_name == name and sess.is_running():
                return "\u25cf"
        return " "

    # Frames du spinner affiché à côté d'un agent qui travaille : sortie
    # récente ou CPU actif (Session.is_busy). Tourné par l'horloge, la
    # boucle de dessin (~12 i/s) suffit à l'animer ; cinq images par
    # seconde pour que la cellule réécrite à chaque frame (transition
    # de couleurs complète dans le terminal hôte) scintille le moins
    # possible — un tour complet en deux secondes.
    SPINNER = ("\u280b\u2819\u2839\u2838\u283c\u2834"
               "\u2826\u2827\u2807\u280f")
    SPINNER_FPS = 5

    def _agent_title(self, name):
        """Titre de fenêtre envoyé par l'agent en cours (OSC 0/2), à
        afficher à côté de son nom ; vide sinon."""
        sess = self.sessions.get((self.selected_ws, name))
        if sess is None or not sess.is_running():
            return ""
        return _clean_title(getattr(sess, "title", ""), name)

    def _agent_marker(self, name):
        """À droite du nom d'un agent : ◷ s'il est planifié, ◆ s'il a
        une nouvelle notification."""
        for a in self._agents():
            if a["name"] == name:
                signs = []
                if a.get("schedule"):
                    signs.append("\u25f7")
                if a["id"] in self.unread_agents:
                    signs.append("\u25c6")
                return " ".join(signs)
        return ""

    def _agent_badge(self, name):
        """À gauche du nom d'un agent : son activité s'il tourne, sinon
        le résultat du dernier lancement (✓ ou ✗), vide s'il n'a jamais
        été lancé."""
        sess = self.sessions.get((self.selected_ws, name))
        if sess is not None and sess.is_running():
            if sess.is_busy():
                frame = (int(time.monotonic() * self.SPINNER_FPS)
                         % len(self.SPINNER))
                return self.SPINNER[frame]
            if getattr(sess, "activity", None) == "waiting":
                return "?"          # attend une réponse
            return "\u25cf"     # ● en cours, au repos
        if sess is not None:
            code = sess.exit_code
        else:
            # Pas de session (redémarrage de pdterm) : le journal le
            # plus récent de l'agent fait foi.
            ws = self._ws()
            agent = next((a for a in self._agents() if a["name"] == name),
                         None)
            if ws is None or agent is None:
                return " "
            launches = list_launches(ws["id"], agent["id"])
            if not launches:
                return " "          # jamais lancé
            code = launch_exit_code(ws["id"], agent["id"], launches[0])
        # Code inconnu : le succès n'est pas établi, donc ✗.
        return "\u2713" if code == 0 else "\u2717"

    def _draw_panel(self, rect, title, items, cursor, selected, focused,
                    badge=None, plus_action=None, bottom_buttons=None,
                    view=0, suffix=None, marker=None, bar_key=None):
        s = self.stdscr
        y, x, w, h = rect
        orange = self._ui_orange_attr()
        # Titre, filet, puis bouton « [New] » : un filet le sépare du
        # bord droit pour rejoindre le séparateur vertical.
        btn = "[New]" if plus_action else ""
        head = " %s " % title.upper()
        attr = self._ui_orange_attr(bold=focused)
        if btn:
            bx = x + w - len(btn) - 1
            self._title_row(y, x, bx, head, attr)
            self._rule_h(y, bx + len(btn), x + w)
            self._safe_addstr(s, y, bx, btn, self._ui_attr())
            self._panel_buttons.append((y, bx, bx + len(btn), plus_action))
        else:
            self._title_row(y, x, x + w, head, attr)
        # Lignes d'éléments : la dernière rangée du panneau reste
        # réservée aux boutons d'action quand il y en a. Chaque élément
        # est précédé d'une ligne d'intercalaire, et le dernier suivi
        # d'une : l'élément surligné s'y prolonge en demi-blocs (▄ au
        # dessus, ▀ en dessous), d'où un surlignage sur trois lignes.
        rows_avail = h - 2 if bottom_buttons else h - 1
        n_vis = self._panel_items_visible(rows_avail)
        # Liste plus longue que la fenêtre : la dernière colonne porte la
        # barre de défilement, le contenu s'arrête avant.
        cw = content_width(w, len(items), n_vis)
        shown = items[view:view + n_vis]
        highlighted = []
        for i, name in enumerate(shown):
            idx = view + i
            hl = (idx == cursor and focused) or name == selected
            highlighted.append(hl)
            mark = "\u203a" if name == selected else " "
            line = " %s %s " % (mark, name)
            if badge:
                line = " %s%s %s" % (mark, badge(name), name)
            sign = marker(name) if marker else ""
            if sign:
                # Le nom est tronqué au besoin : le signe reste visible.
                room = cw - len(sign) - 1
                if len(line) > room:
                    line = line[:room - 1] + "\u2026"
                line += " " + sign
            extra = suffix(name) if suffix else ""
            head = len(line)
            if extra:
                line += " " + extra
                if len(line) > cw:
                    line = line[:cw - 1] + "\u2026"
            line = line[:cw].ljust(cw)
            row = y + 2 + 2 * i
            if idx == cursor and focused:
                self._safe_addstr(s, row, x, line, self._ui_attr(True))
            elif name == selected:
                self._safe_addstr(s, row, x, line, self._ui_attr())
            else:
                self._safe_addstr(s, row, x, line[:head])
                # Titre de fenêtre de l'agent : estompé.
                self._safe_addstr(s, row, x + head, line[head:],
                                  curses.A_DIM)
        for k in range(len(shown) + 1):
            if 2 * k >= rows_avail:
                break
            above = k > 0 and highlighted[k - 1]
            below = k < len(shown) and highlighted[k]
            ch = _separator_char(above, below)
            if ch != " ":
                self._safe_addstr(s, y + 1 + 2 * k, x, ch * cw, orange)
        if cw < w:
            self._draw_scrollbar(bar_key, x + w - 1, y + 1, rows_avail,
                                 len(items), n_vis, view)
        # Boutons d'action sur la dernière ligne du panneau : le bouton
        # seul est orange, l'espace qui suit reste noir.
        if bottom_buttons and h >= 2:
            by = y + h - 1
            self._safe_addstr(s, by, x, " " * w)
            bx = x + 1
            for label, action in bottom_buttons:
                text = "[%s]" % label
                if bx + len(text) > x + w:
                    break
                self._safe_addstr(s, by, bx, text, self._ui_attr())
                self._panel_buttons.append((by, bx, bx + len(text), action))
                bx += len(text) + 1

    def _draw_schedule(self, rect):
        """Section planification : intervalle et prochain lancement."""
        s = self.stdscr
        y, x, w, h = rect
        orange = self._ui_orange_attr()
        self._title_row(y, x, x + w, " PLANIFICATION ", orange)
        agent = self._scheduled_agent() if self.selected_agent else None
        if agent is None:
            self._safe_addstr(s, y + 1, x, " (aucun agent sélectionné)"[:w],
                              curses.A_DIM)
        else:
            sched = agent.get("schedule")
            if sched:
                nxt = self.next_run.get((self.selected_ws, agent["name"]))
                heure = (time.strftime("%H:%M", time.localtime(nxt))
                         if nxt else "?")
                self._safe_addstr(s, y + 1, x,
                                  (" toutes les %s"
                                   % _fmt_hm(sched["every"]))[:w])
                self._safe_addstr(s, y + 2, x,
                                  (" prochain : %s" % heure)[:w])
            else:
                self._safe_addstr(s, y + 1, x, " (aucune)", curses.A_DIM)
        by = y + h - 1
        self._safe_addstr(s, by, x, " " * w)
        bx = x + 1
        # Deux boutons seulement : Régler ouvre le formulaire (creation
        # comme modification), Supprimer retire la planification. Trois
        # boutons ne tiennent pas dans la largeur du panneau, et
        # Supprimer — dessiné en dernier — était alors perdu.
        for label, action in (("Régler", "sched_edit"),
                              ("Supprimer", "sched_del")):
            text = "[%s]" % label
            if bx + len(text) > x + w:
                break
            self._safe_addstr(s, by, bx, text, self._ui_attr())
            self._panel_buttons.append((by, bx, bx + len(text), action))
            bx += len(text) + 1

    def _draw_terminal(self, rect):
        s = self.stdscr
        ty, tx, tw, th = rect
        sess = self._current_session()
        if self._journal_view_visible():
            # Agent arrêté, ou historique demandé par clic droit :
            # derniers lancements et journal.
            self._draw_history(rect)
            return
        # Ligne de titre : bouton [Copier] pour la sélection, comme [c]
        # dans les autres vues. Le contenu du terminal descend d'une
        # ligne, le PTY est dimensionné en conséquence (voir
        # _term_size).
        btn = "[Copier]"
        bx = tx + tw - len(btn)
        title = " TERMINAL "
        current = self._scheduled_agent()
        waiting = len(self.queue.get(current["id"], [])) if current else 0
        if waiting:
            title = " TERMINAL · %d EN ATTENTE " % waiting
        orange = self._ui_orange_attr()
        # Titre de fenêtre de l'agent, dans la place laissée au bouton.
        wtitle = self._agent_title(self.selected_agent) \
            if self.selected_agent else ""
        room = bx - tx - len(title) - 5
        if wtitle and room >= 4:
            title += "· %s " % (wtitle if len(wtitle) <= room
                                else wtitle[:room - 1] + "…")
        self._title_row(ty, tx, bx, title, orange)
        self._safe_addstr(s, ty, bx, btn,
                          self._ui_attr() | (0 if self.selection
                                             else curses.A_DIM))
        self._term_button = (bx, tx + tw)
        with sess.view() as emu:
            lines = emu.visible_lines(self.scroll_offset)
            self._view_total = len(lines)
            self._view_start = max(0, self._view_total - (th - 1))
            sel = self._norm_selection()
            total = self._view_total
            cursor_on = (self.focus == "terminal" and emu.cursor_visible
                         and self.scroll_offset == 0 and sess.is_running()
                         and not emu.syncing)
            cx, cy = emu.x, emu.y
            cursor_idx = len(emu.scrollback) + cy
            for py in range(th - 1):
                idx = self._view_start + py
                if idx >= total:
                    continue
                row = lines[idx]
                yfb = total - 1 - idx
                for px in range(min(tw, emu.cols)):
                    # Les lignes d'historique gardent leur ancienne
                    # largeur : au-delà, dessiner du vide.
                    cell = row[px] if px < len(row) else vt.BLANK_CELL
                    if cell[4]:
                        continue
                    ch, fg, bg, attrs, _ = cell
                    a = self._attr(fg, bg, attrs)
                    if attrs >> vt.LINK_SHIFT:
                        a |= curses.A_UNDERLINE
                    if sel and self._in_selection(sel, px, yfb):
                        a ^= curses.A_REVERSE
                    if cursor_on and idx == cursor_idx and px == cx:
                        a |= curses.A_REVERSE
                    if attrs & vt.INVISIBLE:
                        ch = " "
                    if ch == "" or ch is None:
                        ch = " "
                    self._safe_addstr(s, ty + 1 + py, tx + px, ch, a)

    @staticmethod
    def _launch_label(filename):
        """Horodatage lisible d'un nom de journal, sinon le nom brut."""
        parts = filename.split("-")
        if len(parts) >= 2:
            try:
                t = time.strptime("-".join(parts[:2]), "%Y%m%d-%H%M%S")
                return time.strftime("%Y-%m-%d %H:%M:%S", t)
            except ValueError:
                pass
        return filename

    @staticmethod
    def _wrap_lines(lines, width):
        """Repli des lignes à `width` colonnes, à coupure aux espaces.

        Un mot plus long que la largeur est coupé brutalement ; les
        lignes déjà assez courtes passent inchangées.
        """
        out = []
        for line in lines:
            while len(line) > width:
                cut = line.rfind(" ", 1, width + 1)
                if cut == -1:
                    cut = width
                out.append(line[:cut].rstrip(" "))
                line = line[cut:].lstrip(" ")
            out.append(line)
        return out

    def _history_rects(self, rect):
        """Deux panneaux dans la zone terminal : liste en haut, journal
        en bas."""
        ty, tx, tw, th = rect
        h1 = min(13, max(3, th // 3))
        return (ty, tx, tw, h1), (ty + h1, tx, tw, th - h1)

    def _history_panels(self, rect):
        """Quatre panneaux : en haut lancements, notifications et file
        d'attente côte à côte, séparés par une colonne de filet
        vertical ; journal en bas sur toute la largeur.
        Renvoie (lancements, notifications, journal, file)."""
        (ly, lx, lw, lh), logr = self._history_rects(rect)
        wl = lw * 2 // 5
        wn = (lw - wl - 2) // 2
        return ((ly, lx, wl, lh),
                (ly, lx + wl + 1, wn, lh),
                logr,
                (ly, lx + wl + wn + 2, lw - wl - wn - 2, lh))

    def _draw_history(self, rect):
        """Vue d'un agent arrêté, ou de l'espace sans agent sélectionné.

        Agent sélectionné : ses lancements et ses notifications. Sinon,
        la même vue pour tout l'espace : lancements de tous ses agents,
        du plus récent au plus ancien, et notifications reçues d'eux,
        avec le nom de l'agent sur chaque ligne.
        """
        s = self.stdscr
        lst, logr = self._history_rects(rect)
        ly, lx, lw, lh = lst
        if self.selected_ws is None:
            self._safe_addstr(s, ly + 1, lx + 1,
                              "Créez un espace de travail "
                              "([a] en haut à gauche)", curses.A_DIM)
            return
        ws = self._ws()
        agent = self._scheduled_agent() if self.selected_agent else None
        if ws is None:
            return
        launches = self._launch_records(ws)
        if launches and self.launch_sel not in launches:
            self.launch_sel = launches[0]
            self.launch_scroll = 0
            self.journal_scroll = 0
            self.jsel = None
        if not launches:
            self.launch_sel = None
            self.launch_scroll = 0
            self.journal_scroll = 0
            self.jsel = None
        lstr, nstr, logr, qstr = self._history_panels(rect)
        ly, lx, lw, lh = lstr
        # La fenêtre des lancements reste ancrée : un défilement au-delà
        # des bornes est ramené à la dernière page utile.
        vis = max(0, lh - 1)
        self._scrollers["launch"].clamp(len(launches), vis)
        # Barre de défilement dans la dernière colonne du panneau, si la
        # liste déborde : le contenu s'arrête avant.
        cw = content_width(lw, len(launches), vis)
        # Panneau du haut gauche : les derniers lancements.
        orange = self._ui_orange_attr()
        self._title_row(ly, lx, lx + lw, " LANCEMENTS ", orange)
        # Filets verticaux entre les trois panneaux du haut : ils vont
        # du titre au titre du journal, et se raccordent aux deux
        # filets horizontaux par ╦ en haut et ╩ en bas.
        for sep_x in (nstr[1] - 1, qstr[1] - 1):
            self._rule_h(ly, sep_x, sep_x + 1)
            self._rule_v(sep_x, ly + 1, logr[0])
        if not launches:
            self._safe_addstr(s, ly + 1, lx + 1,
                              "(aucun lancement enregistré)", curses.A_DIM)
        for i, (agent_id, name) in enumerate(
                launches[self.launch_scroll:self.launch_scroll + vis]):
            mark = "\u203a" if (agent_id, name) == self.launch_sel else " "
            label = self._launch_label(name)
            # Vue espace : le nom de l'agent précède la date.
            if agent is None:
                label = "%s  %s" % (self._agent_name(agent_id), label)
            # Étiquette du code de sortie : OK (vert), KO (rouge),
            # ? (gris) si inconnu — pdterm interrompu pendant la session.
            code = launch_exit_code(ws["id"], agent_id, name)
            if code is None:
                tag, tag_attr = "?", curses.A_DIM
            elif code == 0:
                tag, tag_attr = "OK", self._attr(2, None, vt.BOLD)
            else:
                tag, tag_attr = "KO", self._attr(1, None, vt.BOLD)
            # Le préfixe est borné pour que l'étiquette tombe exactement
            # en fin de ligne : la coloration couvre alors tout le tag.
            prefix = (" %s %s " % (mark, label))[:max(0, cw - len(tag))]
            plain = prefix.ljust(max(0, cw - len(tag)))
            x_tag = lx + len(plain)
            if (agent_id, name) == self.launch_sel:
                # Sélectionné : surlignage orange de l'interface, sans
                # couleur propre pour l'étiquette.
                self._safe_addstr(s, ly + 1 + i, lx, plain + tag,
                                  self._ui_attr())
            else:
                self._safe_addstr(s, ly + 1 + i, lx, plain)
                self._safe_addstr(s, ly + 1 + i, x_tag, tag, tag_attr)
        if cw < lw:
            self._draw_scrollbar("launch", lx + lw - 1, ly + 1, vis,
                                 len(launches), vis, self.launch_scroll)
        # Panneau du haut droit : les notifications.
        self._draw_notifications(nstr, agent)
        # À sa droite : la file d'attente.
        self._draw_queue(qstr, ws, agent)
        # Panneau du bas : journal du lancement choisi.
        jy, jx, jw, jh = logr
        if jh < 2:
            return
        sess = self._current_session()
        label = (self._launch_label(self.launch_sel[1])
                 if self.launch_sel else "aucun")
        if self.launch_sel and agent is None:
            label = "%s — %s" % (self._agent_name(self.launch_sel[0]),
                                 label)
        if sess is not None and not sess.is_running():
            label += " — terminé (code %s)" % sess.exit_code
        elif sess is not None and self._history_forced_here():
            label += " — agent en cours, Entrée : terminal"
        text = ""
        if self.launch_sel:
            text = _strip_ansi(read_launch_tail(ws["id"],
                                                self.launch_sel[0],
                                                self.launch_sel[1],
                                                nbytes=JOURNAL_TAIL_BYTES))
        lines = text.split("\n") if text else []
        # Un journal se termine par un saut de ligne : l'élément vide
        # qui le suit n'est pas une ligne.
        if lines and lines[-1] == "":
            lines.pop()
        # Repli optionnel ([w]) : la fenêtre de défilement compte alors
        # des lignes repliées, l'offset depuis le bas garde son sens.
        if self.journal_wrap:
            lines = self._wrap_lines(lines, max(4, jw - 2))
        # Défilement du journal : offset en lignes depuis le bas ; les
        # dernières lignes restent visibles à offset nul.
        self._scrollers["journal"].clamp(len(lines), jh - 1)
        if self.journal_scroll:
            label += " (−%d lignes)" % self.journal_scroll
        if self.journal_wrap:
            label += " (repli)"
        self._title_row(jy, jx, jx + jw, " JOURNAL %s " % label, orange)
        end = len(lines) - self.journal_scroll
        start = max(0, end - (jh - 1))
        # État du journal pour la souris : la sélection se repère par
        # l'indice de ligne dans ce texte (post-repli), pas à l'écran.
        self._journal_lines = lines
        self._journal_rect = logr
        for i, line in enumerate(lines[start:end]):
            idx = start + i
            texte = line[:jw - 2]
            span = (self._jsel_span(self.jsel, idx)
                    if self.jsel is not None else None)
            if span is None:
                self._safe_addstr(s, jy + 1 + i, jx + 1, texte)
                continue
            d0, d1 = span
            c0 = max(0, min(d0, len(texte)))
            c1 = len(texte) if d1 is None else max(
                c0, min(d1 + 1, len(texte)))
            self._safe_addstr(s, jy + 1 + i, jx + 1, texte[:c0])
            # Positions en colonnes : un caractère large en occupe deux.
            self._safe_addstr(s, jy + 1 + i, jx + 1 + _columns(texte[:c0]),
                              texte[c0:c1], curses.A_REVERSE)
            self._safe_addstr(s, jy + 1 + i, jx + 1 + _columns(texte[:c1]),
                              texte[c1:])
        # Barre de défilement dans la dernière colonne, laissée libre par
        # le texte (jw - 2 colonnes à partir de jx + 1). La poignée est en
        # haut sur les premières lignes du journal, en bas sur les
        # dernières ; le décalage compté depuis le haut est `start`.
        self._draw_scrollbar("journal", jx + jw - 1, jy + 1, jh - 1,
                             len(lines), jh - 1, start)

    def _follow_finished_sessions(self):
        """Affiche le journal d'un agent qui vient de se terminer.

        Quand une session de l'agent affiché (ou de l'espace affiché,
        vue de tous les agents) se termine, la sélection de l'historique
        passe sur son journal. On attend que le journal soit finalisé
        (renommé en .log), sans quoi la liste des lancements ne le
        connaît pas encore. Chaque session n'est suivie qu'une fois :
        l'utilisateur reste ensuite libre de choisir un autre journal.
        """
        for key, sess in list(self.sessions.items()):
            if sess.is_running() or getattr(sess, "log_followed", False):
                continue
            path = getattr(sess, "log_path", None)
            if path and not os.path.exists(path):
                continue            # journal pas encore finalisé
            sess.log_followed = True
            if not path:
                continue
            ws_name, agent_name = key
            if ws_name != self.selected_ws or self.selected_agent not in (
                    None, agent_name):
                continue
            ws = self.store.get(ws_name)
            agent = next((a for a in (ws or {}).get("agents", [])
                          if a["name"] == agent_name), None)
            if agent is None:
                continue
            sel = (agent["id"], os.path.basename(path))
            if self.launch_sel != sel:
                self.launch_sel = sel
                self.launch_scroll = 0
                self.journal_scroll = 0
                self.jsel = None

    def _launch_records(self, ws):
        """Lancements listés dans l'historique : ceux de l'agent
        sélectionné, sinon de tout l'espace ; plus récents d'abord."""
        if ws is None:
            return []
        agent = self._scheduled_agent() if self.selected_agent else None
        if agent is not None:
            return [(agent["id"], f)
                    for f in list_launches(ws["id"], agent["id"])]
        return self._ws_launches(ws)

    def _delete_launch_log(self):
        """Supprime le journal sélectionné ([Suppr]), après confirmation.

        Le fichier compagnon « .exit » part avec lui. La sélection passe
        au journal suivant (le plus ancien), ou au précédent si c'était
        le dernier. Un lancement en cours n'est pas concerné : il écrit
        dans « .log.part » et n'est listé qu'une fois terminé.
        """
        ws = self._ws()
        if ws is None or not self.launch_sel:
            return
        agent_id, filename = self.launch_sel
        if not self._confirm("Supprimer le journal « %s » ?" % filename):
            return
        records = self._launch_records(ws)
        try:
            idx = records.index(self.launch_sel)
        except ValueError:
            idx = 0
        directory = launch_log_dir(ws["id"], agent_id)
        try:
            os.unlink(os.path.join(directory, filename))
        except FileNotFoundError:
            pass                        # déjà parti : la liste se met à jour
        except OSError as e:
            self._say("suppression impossible : %s" % (e.strerror or e))
            return
        try:
            os.unlink(os.path.join(directory, filename + ".exit"))
        except OSError:
            pass
        if self.launch_sel in records:
            records.remove(self.launch_sel)
        self.launch_sel = records[min(idx, len(records) - 1)] \
            if records else None
        self.journal_scroll = 0
        self.jsel = None
        if self.launch_sel is not None:
            vis = max(1, self._history_panels(
                self._layout()["term"])[0][3] - 1)
            self._scrollers["launch"].reveal(min(idx, len(records) - 1), vis)
        self._say("journal supprimé")

    def _ws_launches(self, ws):
        """Tous les lancements de l'espace, agents confondus, du plus
        récent au plus ancien : [(identifiant agent, fichier)].

        Les noms de fichiers portent l'horodatage de lancement : l'ordre
        lexicographique est l'ordre chronologique, y compris entre
        agents.
        """
        records = []
        for a in ws["agents"]:
            for f in list_launches(ws["id"], a["id"]):
                records.append((a["id"], f))
        records.sort(key=lambda r: r[1], reverse=True)
        return records

    def _agent_name(self, agent_id):
        """Nom de l'agent portant cet identifiant, sinon l'identifiant."""
        agent = self._agent_by_id(agent_id)
        return agent["name"] if agent else agent_id

    def _draw_notifications(self, rect, agent=None):
        """Panneau des notifications de l'agent sélectionné, ou, sans
        agent, de tous les agents de l'espace (nom affiché sur chaque
        ligne).

        Chaque ligne porte la date de réception, le statut (10
        caractères au plus) et le message, tronqués à la largeur. Un
        clic sélectionne la ligne (›), Suppr l'efface.
        """
        s = self.stdscr
        y, x, w, h = rect
        orange = self._ui_orange_attr()
        self._title_row(y, x, x + w, " NOTIFICATIONS ", orange)
        # La notification cite l'identifiant stable de l'agent : un
        # renommage ne la perd pas.
        items = self._notification_items(agent)
        if not items:
            self._safe_addstr(s, y + 1, x + 1, "(aucune)", curses.A_DIM)
            return
        vis = max(0, h - 1)
        self._scrollers["notif"].clamp(len(items), vis)
        cw = content_width(w, len(items), vis)
        shown = items[self.notif_scroll:self.notif_scroll + vis]
        for i, (ts, status, message, name, agent_id) in enumerate(shown):
            sel = (agent_id, ts, status, message) == self.notif_sel
            mark = "\u203a" if sel else " "
            if name is None:
                line = "%s%s %-10s %s" % (
                    mark, time.strftime("%H:%M:%S", time.localtime(ts)),
                    status, message)
            else:
                line = "%s%s %-10s %-12s %s" % (
                    mark, time.strftime("%H:%M:%S", time.localtime(ts)),
                    status, name, message)
            if sel:
                self._safe_addstr(s, y + 1 + i, x, line[:cw].ljust(cw),
                                  self._ui_attr())
            else:
                self._safe_addstr(s, y + 1 + i, x, line[:cw])
        if cw < w:
            self._draw_scrollbar("notif", x + w - 1, y + 1, vis, len(items),
                                 vis, self.notif_scroll)

    def _notification_items(self, agent=None):
        """Lignes du panneau : [(horodatage, statut, message, nom ou
        None, id agent)], les plus récentes d'abord."""
        if agent is not None:
            return [(ts, st, msg, None, agent["id"]) for ts, st, msg
                    in self.notifications.for_agent(agent["id"])]
        ws = self._ws()
        return self._ws_notifications(ws) if ws else []

    def _current_notification_items(self):
        agent = self._scheduled_agent() if self.selected_agent else None
        return self._notification_items(agent)

    def _click_notification(self, row):
        """Clic sur la ligne `row` : sélectionne la notification (Suppr
        l'efface) ; rien d'autre n'est alors sélectionné."""
        items = self._current_notification_items()
        row += self.notif_scroll
        if 0 <= row < len(items):
            ts, st, msg, _, agent_id = items[row]
            self.notif_sel = (agent_id, ts, st, msg)
            self.queue_sel = None
            self.focus = "terminal"
        else:
            self.notif_sel = None

    def _delete_notification(self):
        """Efface la notification sélectionnée et sélectionne la
        suivante (la précédente si c'était la dernière)."""
        sel = self.notif_sel
        if not sel:
            return
        items = self._current_notification_items()
        keys = [(a, ts, st, m) for ts, st, m, _, a in items]
        idx = keys.index(sel) if sel in keys else None
        self.notifications.remove(*sel)
        if idx is not None:
            keys.pop(idx)
        self.notif_sel = keys[min(idx, len(keys) - 1)] \
            if keys and idx is not None else None

    def _click_queue(self, row):
        """Clic sur la ligne `row` de la file : sélectionne ce lancement
        (PgUp/PgDown pour le déplacer, Suppr pour le retirer)."""
        ws = self._ws()
        if ws is None:
            return
        agent = self._scheduled_agent() if self.selected_agent else None
        items = self._queue_items(ws, agent)
        row += self.queue_scroll
        if 0 <= row < len(items):
            self.queue_sel = items[row][2]
            self.notif_sel = None
            self.focus = "terminal"
        else:
            self.queue_sel = None

    def _queue_position(self):
        """(file de l'agent, rang) du lancement sélectionné, ou None."""
        if self.queue_sel is None:
            return None
        for items in self.queue.values():
            for i, item in enumerate(items):
                if item is self.queue_sel:
                    return items, i
        self.queue_sel = None       # parti ou retiré entre-temps
        return None

    def _queue_key(self, ch):
        """PgUp/PgDown/Suppr sur le lancement sélectionné de la file.

        Le déplacement reste dans la file de son agent. Renvoie True si
        la touche a été consommée.
        """
        if not isinstance(ch, int) or ch not in (
                curses.KEY_PPAGE, curses.KEY_NPAGE, curses.KEY_DC):
            return False
        if not self._journal_view_visible():
            return False
        pos = self._queue_position()
        if pos is None:
            return False
        items, i = pos
        if ch == curses.KEY_DC:
            items.pop(i)
            self.queue_sel = (items[min(i, len(items) - 1)]
                              if items else None)
            for agent_id, queued in list(self.queue.items()):
                if not queued:
                    del self.queue[agent_id]
            self._queue_reveal()
            return True
        j = i - 1 if ch == curses.KEY_PPAGE else i + 1
        if 0 <= j < len(items):
            items[i], items[j] = items[j], items[i]
        self._queue_reveal()
        return True

    def _queue_reveal(self):
        """Fait défiler la file pour que le lancement sélectionné reste
        à l'écran après un déplacement ou une suppression."""
        ws = self._ws()
        if ws is None or self.queue_sel is None:
            return
        agent = self._scheduled_agent() if self.selected_agent else None
        for i, (_, _, item) in enumerate(self._queue_items(ws, agent)):
            if item is self.queue_sel:
                vis = max(1, self._history_panels(
                    self._layout()["term"])[3][3] - 1)
                self._scrollers["queue"].reveal(i, vis)
                return

    def _draw_queue(self, rect, ws, agent=None):
        """Panneau de la file d'attente : lancements prévus après celui
        en cours, dans l'ordre. Un clic sur une ligne la retire."""
        s = self.stdscr
        y, x, w, h = rect
        orange = self._ui_orange_attr()
        self._title_row(y, x, x + w, " FILE D'ATTENTE ", orange)
        self._queue_position()      # oublie une sélection disparue
        items = self._queue_items(ws, agent)
        if not items:
            self._safe_addstr(s, y + 1, x + 1, "(vide)", curses.A_DIM)
            return
        vis = max(0, h - 1)
        self._scrollers["queue"].clamp(len(items), vis)
        cw = content_width(w, len(items), vis)
        shown = items[self.queue_scroll:self.queue_scroll + vis]
        for i, (agent_id, rank, item) in enumerate(shown):
            label = item["label"]
            if agent is None:
                label = "%s  %s" % (self._agent_name(agent_id), label)
            line = " %d. %s" % (rank + 1, label)
            if item is self.queue_sel:
                self._safe_addstr(s, y + 1 + i, x, line[:cw].ljust(cw),
                                  self._ui_attr())
            else:
                self._safe_addstr(s, y + 1 + i, x, line[:cw])
        if cw < w:
            self._draw_scrollbar("queue", x + w - 1, y + 1, vis, len(items),
                                 vis, self.queue_scroll)

    def _ws_notifications(self, ws):
        """Notifications de tous les agents de l'espace, les plus
        récentes d'abord : [(horodatage, statut, message, nom agent, id agent)]."""
        items = []
        for a in ws["agents"]:
            for ts, status, message in self.notifications.for_agent(a["id"]):
                items.append((ts, status, message, a["name"], a["id"]))
        items.sort(key=lambda it: it[0], reverse=True)
        return items

    # -- popup des notifications --------------------------------------------------------

    # Durée d'affichage d'un popup de notification.
    POPUP_DELAY = 5.0

    def _agent_by_id(self, agent_id):
        """L'agent portant cet identifiant, quel que soit son espace."""
        for ws in self.store.workspaces:
            for a in ws["agents"]:
                if a["id"] == agent_id:
                    return a
        return None

    def _on_notification(self, agent_id, ts, status, message):
        """Rappel du hub, depuis le fil du serveur HTTP : la
        notification rejoint la file des popups."""
        self.popup_queue.append((agent_id, ts, status, message))
        self.new_notifications.append(agent_id)

    def _update_unread(self):
        """Marque les notifications reçues, puis efface celles de
        l'espace et de l'agent sélectionnés : on les a sous les yeux.

        Appelée à chaque dessin, depuis le fil de l'interface.
        """
        while self.new_notifications:
            agent_id = self.new_notifications.popleft()
            for ws in self.store.workspaces:
                if any(a["id"] == agent_id for a in ws["agents"]):
                    self.unread_agents.add(agent_id)
                    self.unread_ws.add(ws["id"])
        ws = self.store.get(self.selected_ws)
        if ws is None:
            return
        self.unread_ws.discard(ws["id"])
        for a in ws["agents"]:
            if a["name"] == self.selected_agent:
                self.unread_agents.discard(a["id"])

    def _ws_marker(self, name):
        """◆ à droite d'un espace qui a une nouvelle notification."""
        ws = self.store.get(name)
        return "\u25c6" if ws and ws["id"] in self.unread_ws else ""

    def _tick_popup(self):
        """Retire le popup expiré, puis affiche le suivant de la file.

        Une seule notification à la fois : les suivantes attendent leur
        tour, les plus anciennes abandonnées si la file déborde.
        """
        now = time.monotonic()
        if self.popup is not None and now >= self.popup[0]:
            self.popup = None
        if self.info_popup is not None and now >= self.info_popup[0]:
            self.info_popup = None
        if self.popup is None and self.popup_queue:
            agent_id, ts, status, message = self.popup_queue.popleft()
            self.popup = (now + self.POPUP_DELAY,
                          agent_id, ts, status, message)

    def _draw_popup(self, lay):
        """Popups en bas à droite : notification reçue, information.

        Dessinés en dernier, par-dessus tout — terminal compris — et
        la frame suivante repeint l'écran : aucune trace après
        expiration.
        """
        if self.popup is None and self.info_popup is None:
            return
        s = self.stdscr
        rows, cols = s.getmaxyx()
        if rows < 6 or cols < 24:
            return
        orange = self._ui_orange_attr()
        if self.popup is not None:
            _, agent_id, ts, status, message = self.popup
            agent = self._agent_by_id(agent_id)
            name = agent["name"] if agent else agent_id
            l1 = " %s  %s %s" % (
                name, time.strftime("%H:%M:%S", time.localtime(ts)),
                status)
            w = min(max(len(l1) + 1, len(message) + 2),
                    max(24, cols // 2))
            x = cols - w - 1
            y = rows - 4
            title = " NOTIFICATION "
            self._safe_addstr(s, y, x, title, orange)
            self._safe_addstr(s, y, x + len(title),
                              "═" * (w - len(title)), orange)
            self._safe_addstr(s, y + 1, x, l1[:w].ljust(w))
            self._safe_addstr(s, y + 2, x, (" %s" % message)[:w].ljust(w))
        # Popup d'information générique : au-dessus d'une éventuelle
        # notification, sinon au même endroit. Le message n'y est pas
        # rogné à la demi-largeur : un chemin doit rester lisible.
        if self.info_popup is not None:
            _, message = self.info_popup
            w = min(len(message) + 2, cols - 2)
            x = cols - w - 1
            y = rows - 7 if self.popup is not None else rows - 4
            title = " PRESSE-PAPIERS "
            self._safe_addstr(s, y, x, title, orange)
            self._safe_addstr(s, y, x + len(title),
                              "═" * (w - len(title)), orange)
            self._safe_addstr(s, y + 1, x, (" %s" % message)[:w].ljust(w))

    def _norm_selection(self):
        if not self.selection:
            return None
        (c0, y0), (c1, y1) = self.selection
        if (y0, c0) > (y1, c1):
            return ((c1, y1), (c0, y0))
        return ((c0, y0), (c1, y1))

    @staticmethod
    def _in_selection(sel, col, yfb):
        # Triée par y_depuis_bas croissant : y0 est la ligne du bas de
        # la sélection, y1 celle du haut. La surbrillance suit la
        # sémantique d'un terminal : du haut, de sa colonne à la fin de
        # ligne ; du bas, du début à sa colonne.
        (c0, y0), (c1, y1) = sel
        if y0 == y1:
            return yfb == y0 and c0 <= col <= c1
        if yfb == y0:
            return col <= c0
        if yfb == y1:
            return col >= c1
        return y0 < yfb < y1

    def _attr(self, fg, bg, attrs):
        a = 0
        if fg is not None or bg is not None:
            f = _to_palette(vt.color_to_256(fg), self.colors_n)
            b = _to_palette(vt.color_to_256(bg), self.colors_n)
            key = (f, b)
            pair = self.pair_cache.get(key)
            if pair is None:
                if self.next_pair < getattr(curses, "COLOR_PAIRS", 256):
                    try:
                        curses.init_pair(self.next_pair, f, b)
                        pair = self.next_pair
                        self.next_pair += 1
                    except curses.error:
                        pair = 0
                else:
                    pair = 0
                self.pair_cache[key] = pair
            if pair:
                a |= curses.color_pair(pair)
        if attrs & vt.BOLD:
            a |= curses.A_BOLD
        if attrs & vt.DIM:
            a |= curses.A_DIM
        if attrs & vt.UNDERLINE:
            a |= curses.A_UNDERLINE
        if attrs & vt.BLINK:
            a |= curses.A_BLINK
        if attrs & vt.REVERSE:
            a |= curses.A_REVERSE
        if attrs & vt.ITALIC and hasattr(curses, "A_ITALIC"):
            a |= curses.A_ITALIC
        return a

    # Orange sur fond de section, texte noir ; réduit automatiquement à
    # la palette du terminal hôte par _to_palette (jaune en 8 couleurs).
    UI_FG = 0      # noir
    UI_BG = 208    # orange, palette xterm 256

    def _ui_attr(self, bold=False):
        return self._attr(self.UI_FG, self.UI_BG, vt.BOLD if bold else 0)

    def _ui_orange_attr(self, bold=False):
        """Orange sur fond noir : titres, boutons, filets."""
        return self._attr(self.UI_BG, None, vt.BOLD if bold else 0)

    def _draw_separator(self, lay):
        """Filet vertical entre les panneaux de gauche et le terminal."""
        sep = lay.get("sep")
        if sep is None:
            return
        x, bottom = sep
        self._rule_v(x, 0, bottom)

    # -- filets en double trait -------------------------------------------------------

    def _rule_h(self, y, x0, x1):
        """Enregistre un filet horizontal : cellules x0 … x1 − 1 de la
        rangée y. Il est tracé par _draw_rules."""
        for x in range(max(0, x0), x1):
            self._rules_h.add((y, x))

    def _rule_v(self, x, y0, y1):
        """Enregistre un filet vertical : cellules y0 … y1 − 1 de la
        colonne x. Il est tracé par _draw_rules."""
        for y in range(max(0, y0), y1):
            self._rules_v.add((y, x))

    def _title_row(self, y, x, end, text, attr):
        """Ligne de titre d'une section, de la colonne x à `end` (exclue).

        Un filet précède le titre et un autre le suit jusqu'au bout :
        ═ TITRE ═══════. Les filets passent par _rule_h, si bien qu'un
        séparateur vertical qui les touche s'y raccorde par le bon
        caractère de jonction. Le titre est rogné s'il déborde.
        """
        self._rule_h(y, x, x + 1)
        shown = text[:max(0, end - x - 1)]
        self._safe_addstr(self.stdscr, y, x + 1, shown, attr)
        self._rule_h(y, x + 1 + _columns(shown), end)

    def _draw_scrollbar(self, key, x, y, height, total, visible, offset):
        """Barre de défilement ░▓ dans la colonne x, de la ligne y sur
        `height` lignes ; rien si la liste tient en entier.

        `key` désigne la liste ("ws", "ag", "launch", "journal", "notif",
        "queue") : la géométrie est mémorisée pour que la souris puisse
        cliquer et glisser la barre (voir _scrollbar_mouse).
        """
        cells = _scrollbar_cells(height, total, visible, offset)
        if cells is None:
            return
        self._bars[key] = (x, y, height, total, visible, offset)
        orange = self._ui_orange_attr()
        for i, ch in enumerate(cells):
            self._safe_addstr(self.stdscr, y + i, x, ch,
                              orange | (curses.A_DIM
                                        if ch == SCROLL_TRACK else 0))

    def _wheel_list(self, key, bstate):
        """Molette sur la liste `key` : la fait défiler d'un pas vers le
        haut (mouse4) ou le bas (mouse5). Vrai si l'événement en était
        une."""
        if self.mouse4(bstate):
            self._scrollers[key].move(-SCROLL_STEP)
            return True
        if self.mouse5(bstate):
            self._scrollers[key].move(SCROLL_STEP)
            return True
        return False

    def _bar_set(self, key, offset):
        """Place la liste `key` à `offset` éléments depuis le haut.

        Le décalage vient de la barre : le Scroller de la liste le borne
        et le convertit (le journal compte depuis son bas).
        """
        offset = max(0, int(offset))
        if key in ("ws", "ag"):
            names = (self.store.names() if key == "ws"
                     else [a["name"] for a in self._agents()])
            self._wheel_panel(key, self._layout()[key], len(names),
                              offset - getattr(self, key + "_view"))
        elif key in self._scrollers:
            _, _, _, total, visible, _ = self._bars[key]
            self._scrollers[key].set_top(offset, total, visible)

    def _bar_at(self, mx, my):
        """Clé de la barre sous le point (mx, my), ou None."""
        for key, (x, y, height, _, _, _) in self._bars.items():
            if mx == x and y <= my < y + height:
                return key
        return None

    def _bar_move(self, key, my, grab):
        """Place la poignée de `key` pour que la ligne `grab` de la
        poignée soit sous le pointeur (ligne d'écran my)."""
        if key not in self._bars:
            return
        _, y, height, total, visible, _ = self._bars[key]
        self._bar_set(key, _scrollbar_offset(height, total, visible,
                                             my - y - grab))

    def _scrollbar_mouse(self, mx, my, bstate):
        """Clic et glisser sur une barre de défilement.

        Pression sur la poignée : on la saisit là où on l'a touchée.
        Pression sur le rail : la poignée saute sous le pointeur,
        centrée, et reste saisie. Un clic rapide (pression et
        relâchement fondus par ncurses) saute de même. Le mouvement
        suit alors le pointeur, même hors de la barre ; le relâchement
        finit le geste. Renvoie True si l'événement est consommé.
        """
        if self._bar_drag is not None:
            key, grab = self._bar_drag
            if self._motion_seule(bstate):
                self._bar_move(key, my, grab)
                return True
            if bstate & curses.BUTTON1_RELEASED:
                self._bar_move(key, my, grab)
                self._bar_drag = None
                return True
            self._bar_drag = None       # autre geste : le glisser est fini
            return False
        key = self._bar_at(mx, my)
        if (key is not None and bstate & curses.BUTTON1_RELEASED
                and self.selection is None and self.jsel is None):
            # Relâchement sans glisser en cours : la pression a été
            # absorbée par ncurses (mouvement arrivé dans le
            # mouseinterval), on n'a jamais saisi la poignée. Le laisser
            # passer sélectionnerait la ligne voisine (_click_list,
            # _click_queue) : on le consomme. Avec une sélection de texte
            # en cours, il lui appartient : _handle_mouse la copie.
            return True
        if not bstate & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
            return False
        if key is None:
            return False
        x, y, height, total, visible, offset = self._bars[key]
        top = _scrollbar_top(height, total, visible, offset)
        thumb = _scrollbar_thumb(height, total, visible)
        if top <= my - y < top + thumb:
            grab = my - y - top
        else:
            grab = thumb // 2
            self._bar_move(key, my, grab)
        if bstate & curses.BUTTON1_PRESSED:
            self._bar_drag = (key, grab)
        return True

    def _dialog_border(self, win):
        """Cadre en double trait d'une boîte de dialogue : ╔═╗ ║ ╚═╝.

        Tracé à la main : `win.border()` n'a que le simple trait. La
        dernière cellule (coin bas droit) s'écrit par insstr, qui
        n'avance pas le curseur — addstr y lèverait une erreur.
        """
        h, w = win.getmaxyx()
        if h < 2 or w < 2:
            return
        attr = self._ui_orange_attr()
        self._safe_addstr(win, 0, 0, "╔" + "═" * (w - 2) + "╗", attr)
        for y in range(1, h - 1):
            self._safe_addstr(win, y, 0, "║", attr)
            self._safe_addstr(win, y, w - 1, "║", attr)
        self._safe_addstr(win, h - 1, 0, "╚" + "═" * (w - 2), attr)
        try:
            win.insstr(h - 1, w - 1, "╝", attr)
        except curses.error:
            pass

    def _draw_rules(self):
        """Trace tous les filets enregistrés, en double trait.

        Le caractère de chaque cellule se déduit de ses voisins : ═ et ║
        pour un filet droit, ╔ ╗ ╚ ╝ pour un coin, ╠ ╣ ╦ ╩ pour une
        jonction en T et ╬ pour un croisement. Les cellules d'une même
        rangée qui se suivent sont écrites d'un seul appel.
        """
        hs, vs = self._rules_h, self._rules_v
        rows = {}
        for y, x in hs | vs:
            rows.setdefault(y, {})[x] = _box_char(
                (y - 1, x) in vs, (y + 1, x) in vs,
                (y, x - 1) in hs, (y, x + 1) in hs,
                vertical=(y, x) in vs and (y, x) not in hs)
        attr = self._ui_orange_attr()
        for y, cells in rows.items():
            run_x, run = None, []
            for x in sorted(cells):
                if run and x == run_x + len(run):
                    run.append(cells[x])
                    continue
                if run:
                    self._safe_addstr(self.stdscr, y, run_x, "".join(run),
                                      attr)
                run_x, run = x, [cells[x]]
            if run:
                self._safe_addstr(self.stdscr, y, run_x, "".join(run), attr)

    def _draw_status(self, lay):
        s = self.stdscr
        sy, sx, sw, sh = lay["status"]
        self._buttons = []
        msg = self.message
        if self.scroll_offset:
            msg = "(historique −%d) %s" % (self.scroll_offset, msg)
        if msg and time.monotonic() < self.message_until:
            # Message frais : il prend toute la barre — les boutons et
            # l'aide la remplissent déjà à 80 colonnes et le rognaient
            # jusqu'à le rendre illisible. Les clics sur la barre sont
            # ignorés pendant ce temps (_buttons vide).
            self._safe_addstr(s, sy, 1, msg[:sw - 2])
            return
        # Raccourcis du focus courant : ceux des espaces, sinon ceux de
        # l'agent sélectionné (le terminal les reprend, cliquables).
        if self.focus == "workspaces":
            buttons = [
                ("A", "jouter", "ws"),
                ("R", "enommer", "rename"),
                ("Suppr", "", "delete"),
                ("?", "", "help"),
                ("Q", "uitter", "quit"),
            ]
        else:
            buttons = [
                ("N", "ouveau", "agent"),
                ("R", "églages", "rename"),
                ("D", "upliquer", "duplicate"),
                ("Suppr", "", "delete"),
                ("S", "tart", "start"),
                ("F", "ile", "queue"),
                ("?", "", "help"),
                ("Q", "uitter", "quit"),
            ]
        x = 0
        for key, label, action in buttons:
            text = " [%s]%s " % (key, label)
            self._safe_addstr(s, sy, x, text, curses.A_REVERSE)
            self._buttons.append((x, x + len(text), action))
            x += len(text)
        if self.focus == "terminal":
            hint = "Maj+Tab : sortir du terminal"
            if self._journal_view_visible() and self.notif_sel:
                hint = "Suppr : effacer la notification — Maj+Tab : sortir"
            elif self._journal_view_visible() and self.launch_sel:
                hint = "Suppr : effacer le journal — Maj+Tab : sortir"
        elif self.focus == "workspaces":
            hint = "Tab : focus suivant — PgUp/PgDown : déplacer l'espace"
        else:
            hint = "Tab : focus suivant — PgUp/PgDown : déplacer l'agent"
        # L'aide cède la place aux boutons sur un écran étroit.
        avail = sw - x - 2
        tail = hint if len(hint) <= avail else ""
        if tail:
            self._safe_addstr(s, sy, sw - len(tail) - 1, tail, curses.A_DIM)
        if msg:
            self._safe_addstr(s, sy, x + 1, msg[:sw - x - len(tail) - 3])
