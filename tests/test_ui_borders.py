"""Filets en double trait : séparateurs verticaux et jonctions.

Les sections de l'écran sont bordées de ═ et ║ ; chaque point de
rencontre prend le caractère de jonction qui convient (╦ ╩ ╠ ╣ ╬ et les
coins), déduit des filets voisins. La vue historique sépare ses trois
panneaux du haut — lancements, notifications, file d'attente — par un
filet vertical qui se raccorde au titre du journal.
"""

import curses
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("XDG_STATE_HOME", tempfile.mkdtemp())

curses.init_pair = lambda n, f, b: None
curses.color_pair = lambda n: 0

from pdterm.store import Store  # noqa: E402
from pdterm.ui import (App, _box_char, _scrollbar_cells,  # noqa: E402
                       _scrollbar_offset, _scrollbar_thumb, _scrollbar_top)


class Grille:
    """Écran factice qui garde une cellule par caractère affiché."""

    def __init__(self, rows, cols):
        self.rows, self.cols = rows, cols
        self.erase()

    def erase(self):
        self.g = [[" "] * self.cols for _ in range(self.rows)]

    def getmaxyx(self):
        return (self.rows, self.cols)

    def addstr(self, y, x, text, attr=0):
        for i, ch in enumerate(str(text)):
            if 0 <= y < self.rows and 0 <= x + i < self.cols:
                self.g[y][x + i] = ch

    def refresh(self):
        pass

    def ligne(self, y):
        return "".join(self.g[y])

    def cellule(self, y, x):
        return self.g[y][x]


class TestCaractereDeFilet(unittest.TestCase):
    def test_filets_droits(self):
        self.assertEqual(_box_char(False, False, True, True), "═")
        self.assertEqual(_box_char(True, True, False, False), "║")

    def test_coins(self):
        self.assertEqual(_box_char(False, True, False, True), "╔")
        self.assertEqual(_box_char(False, True, True, False), "╗")
        self.assertEqual(_box_char(True, False, False, True), "╚")
        self.assertEqual(_box_char(True, False, True, False), "╝")

    def test_jonctions_en_t_et_croisement(self):
        self.assertEqual(_box_char(True, True, False, True), "╠")
        self.assertEqual(_box_char(True, True, True, False), "╣")
        self.assertEqual(_box_char(False, True, True, True), "╦")
        self.assertEqual(_box_char(True, False, True, True), "╩")
        self.assertEqual(_box_char(True, True, True, True), "╬")

    def test_bout_isole(self):
        # Sans voisin : ║ pour un filet vertical, ═ sinon.
        self.assertEqual(_box_char(False, False, False, False,
                                   vertical=True), "║")
        self.assertEqual(_box_char(False, False, False, False), "═")


class TestFiletsDeLEcran(unittest.TestCase):
    ROWS, COLS = 30, 120

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(self.ROWS, self.COLS)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.history_forced = ("ws1", "a1")
        self.app.focus = "terminal"
        self.app._draw()
        self.scr = self.app.stdscr
        self.lay = self.app._layout()

    def _panneaux(self):
        return self.app._history_panels(self.lay["term"])

    def test_aucun_filet_simple_ne_reste(self):
        texte = "".join(self.scr.ligne(y) for y in range(self.ROWS))
        for ch in "─│┌┐└┘├┤┬┴┼":
            self.assertNotIn(ch, texte)

    def test_les_panneaux_du_haut_ne_se_chevauchent_pas(self):
        (ly, lx, lw, lh), (ny, nx, nw, nh), (jy, jx, jw, jh), \
            (qy, qx, qw, qh) = self._panneaux()
        # Une colonne de filet entre deux panneaux voisins.
        self.assertEqual(nx, lx + lw + 1)
        self.assertEqual(qx, nx + nw + 1)
        # Et le tout remplit exactement la largeur de la zone.
        self.assertEqual(qx + qw, lx + jw)

    def test_filets_verticaux_entre_lancements_notifications_file(self):
        (ly, lx, lw, lh), (_, nx, nw, _), (jy, _, _, _), (_, qx, _, _) = \
            self._panneaux()
        for sep_x in (nx - 1, qx - 1):
            for y in range(ly + 1, jy):
                self.assertEqual(self.scr.cellule(y, sep_x), "║",
                                 "ligne %d, colonne %d" % (y, sep_x))

    def test_jonctions_du_haut_et_du_bas(self):
        (ly, _, _, _), (_, nx, _, _), (jy, _, _, _), (_, qx, _, _) = \
            self._panneaux()
        for sep_x in (nx - 1, qx - 1):
            self.assertEqual(self.scr.cellule(ly, sep_x), "╦")
            self.assertEqual(self.scr.cellule(jy, sep_x), "╩")

    def test_les_titres_sont_dans_leur_panneau(self):
        (ly, lx, _, _), (_, nx, _, _), (jy, jx, _, _), (_, qx, _, _) = \
            self._panneaux()
        haut = self.scr.ligne(ly)
        self.assertGreater(haut.index("LANCEMENTS"), lx)
        self.assertGreater(haut.index("NOTIFICATIONS"), nx)
        self.assertGreater(haut.index("FILE D'ATTENTE"), qx)
        self.assertIn("JOURNAL", self.scr.ligne(jy))
        # Chaque titre est précédé d'un filet : ═ TITRE ═══.
        self.assertEqual(self.scr.cellule(ly, lx), "═")
        self.assertEqual(self.scr.cellule(ly, nx), "═")
        self.assertEqual(self.scr.cellule(ly, qx), "═")
        self.assertEqual(self.scr.cellule(jy, jx), "═")

    def test_separateur_entre_la_colonne_de_gauche_et_le_terminal(self):
        sep_x, bottom = self.lay["sep"]
        ty, tx, _, _ = self.lay["term"]
        self.assertEqual(tx, sep_x + 1)
        # ╦ sur la ligne du haut : les titres des deux côtés le touchent.
        self.assertEqual(self.scr.cellule(0, sep_x), "╦")
        # ╣ sous les titres des panneaux de gauche : le terminal n'a
        # pas de filet à cette hauteur.
        ay = self.lay["ag"][0]
        self.assertEqual(self.scr.cellule(ay, sep_x), "╣")
        sy = self.lay["sched"][0]
        self.assertEqual(self.scr.cellule(sy, sep_x), "╣")
        # ╠ sur la ligne du journal, qui n'a pas de filet à gauche.
        jy = self._panneaux()[2][0]
        self.assertEqual(self.scr.cellule(jy, sep_x), "╠")
        # ║ partout ailleurs, jusqu'à la barre d'état exclue.
        speciales = {0, ay, sy, jy}
        for y in range(bottom):
            if y not in speciales:
                self.assertEqual(self.scr.cellule(y, sep_x), "║",
                                 "ligne %d" % y)
        # La barre d'état n'est pas bordée.
        self.assertNotIn(self.scr.cellule(self.ROWS - 1, sep_x),
                         "║╠╣╦╩╬")

    def test_croisement_et_coins_sur_un_cas_construit(self):
        # Deux filets horizontaux de part et d'autre d'un filet vertical
        # qui les traverse : ╬ au croisement, ╠ et ╣ quand un seul côté
        # a un filet, ╔ ╗ ╚ ╝ aux angles d'un cadre.
        app = self.app
        app.stdscr = Grille(10, 20)
        app._rules_h = set()
        app._rules_v = set()
        app._rule_h(2, 0, 10)
        app._rule_h(2, 11, 20)
        app._rule_v(10, 0, 10)
        app._rule_h(5, 11, 20)         # filet à droite seulement
        app._rule_h(7, 0, 10)          # filet à gauche seulement
        app._draw_rules()
        scr = app.stdscr
        self.assertEqual(scr.cellule(2, 10), "╬")
        self.assertEqual(scr.cellule(5, 10), "╠")
        self.assertEqual(scr.cellule(7, 10), "╣")
        self.assertEqual(scr.cellule(0, 10), "║")
        self.assertEqual(scr.cellule(9, 10), "║")
        # Cadre : les quatre angles.
        app.stdscr = Grille(10, 20)
        app._rules_h = set()
        app._rules_v = set()
        app._rule_h(1, 3, 9)
        app._rule_h(6, 3, 9)
        app._rule_v(3, 2, 6)
        app._rule_v(8, 2, 6)
        app._draw_rules()
        scr = app.stdscr
        self.assertEqual(scr.ligne(1)[3:9], "╔════╗")
        self.assertEqual(scr.ligne(6)[3:9], "╚════╝")
        self.assertEqual([scr.cellule(1, 3), scr.cellule(1, 8)],
                         ["╔", "╗"])
        self.assertEqual([scr.cellule(6, 3), scr.cellule(6, 8)],
                         ["╚", "╝"])


class TestFiletsDuTerminal(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        self.store.add_agent("ws1", "a1", "sleep 30")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(24, 100)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        ws = self.store.get("ws1")
        self.app._spawn_session(ws, ws["agents"][0])
        self.sess = self.app.sessions[("ws1", "a1")]

    def tearDown(self):
        self.sess.kill()

    def test_titre_terminal_raccorde_au_separateur(self):
        self.app._draw()
        scr = self.app.stdscr
        sep_x = self.app._layout()["sep"][0]
        ligne = scr.ligne(0)
        self.assertEqual(ligne[sep_x], "╦")
        # ═ TERMINAL ═══…═[Copier] : filet d'attaque, titre, filet.
        self.assertEqual(ligne[sep_x + 1], "═")
        self.assertIn(" TERMINAL ", ligne)
        self.assertTrue(ligne.rstrip().endswith("[Copier]"))
        self.assertEqual(ligne[ligne.index("[Copier]") - 1], "═")

    def test_le_filet_vertical_traverse_toute_la_hauteur(self):
        self.app._draw()
        scr = self.app.stdscr
        sep_x, bottom = self.app._layout()["sep"]
        for y in range(bottom):
            self.assertIn(scr.cellule(y, sep_x), "║╠╣╦╬", "ligne %d" % y)

    def test_le_bouton_new_laisse_un_filet_avant_le_separateur(self):
        self.app._draw()
        scr = self.app.stdscr
        sep_x = self.app._layout()["sep"][0]
        ligne = scr.ligne(0)
        self.assertEqual(ligne[sep_x - 1], "═")
        self.assertEqual(ligne[sep_x - 6:sep_x - 1], "[New]")
        # Le bouton cliquable est celui qui est dessiné.
        (y, x0, x1, action), *_ = [b for b in self.app._panel_buttons
                                   if b[3] == "add_ws"]
        self.assertEqual((y, x0, x1), (0, sep_x - 6, sep_x - 1))


class FenetreFactice(Grille):
    """Fenêtre de dialogue : addstr comme curses, insstr sans avance."""

    def addstr(self, y, x, text, attr=0):
        # Comme curses : écrire la dernière cellule lève une erreur.
        if y == self.rows - 1 and x + len(str(text)) >= self.cols:
            Grille.addstr(self, y, x, str(text)[:self.cols - 1 - x], attr)
            raise curses.error("coin bas droit")
        Grille.addstr(self, y, x, text, attr)

    def insstr(self, y, x, text, attr=0):
        Grille.addstr(self, y, x, text, attr)


class TestCadreDesDialogues(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        store = Store(os.path.join(self.dir, "config.json"))
        self.app = App(None, store)
        self.app.colors_n = 256

    def test_quatre_coins_et_bords_en_double_trait(self):
        win = FenetreFactice(7, 30)
        self.app._dialog_border(win)
        self.assertEqual(win.ligne(0), "╔" + "═" * 28 + "╗")
        self.assertEqual(win.ligne(6), "╚" + "═" * 28 + "╝")
        for y in range(1, 6):
            self.assertEqual(win.cellule(y, 0), "║")
            self.assertEqual(win.cellule(y, 29), "║")
            self.assertEqual(win.ligne(y)[1:29], " " * 28)

    def test_fenetre_minimale(self):
        win = FenetreFactice(2, 2)
        self.app._dialog_border(win)
        self.assertEqual(win.ligne(0), "╔╗")
        self.assertEqual(win.ligne(1), "╚╝")

    def test_les_dialogues_n_utilisent_plus_le_simple_trait(self):
        import inspect
        import re
        import pdterm.ui as ui
        # Aucun appel win.border() : les commentaires peuvent le citer.
        self.assertIsNone(re.search(r"(?m)^\s*win\.border\(\)",
                                    inspect.getsource(ui)))


class TestBarreDeDefilement(unittest.TestCase):
    def test_pas_de_barre_si_tout_tient(self):
        self.assertIsNone(_scrollbar_cells(10, 5, 10, 0))
        self.assertIsNone(_scrollbar_cells(10, 10, 10, 0))
        self.assertIsNone(_scrollbar_cells(0, 50, 10, 0))

    def test_poignee_proportionnelle(self):
        cells = _scrollbar_cells(10, 20, 10, 0)
        self.assertEqual("".join(cells), "▓" * 5 + "░" * 5)

    def test_poignee_suit_le_decalage(self):
        haut = "".join(_scrollbar_cells(10, 20, 10, 0))
        bas = "".join(_scrollbar_cells(10, 20, 10, 10))
        self.assertTrue(haut.startswith("▓"))
        self.assertTrue(bas.endswith("▓"))
        self.assertTrue(bas.startswith("░"))

    def test_poignee_au_moins_une_cellule_et_bornee(self):
        cells = _scrollbar_cells(8, 1000, 4, 999999)
        self.assertEqual(cells.count("▓"), 1)
        self.assertEqual(cells[-1], "▓")
        self.assertEqual(len(cells), 8)


class TestBarresDansLesPanneaux(unittest.TestCase):
    def setUp(self):
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "config.json"))
        self.store.add_workspace("ws1", self.dir)
        for i in range(12):
            self.store.add_agent("ws1", "a%d" % i, "true")
        self.app = App(None, self.store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(24, 120)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a0"
        self.ws = self.store.get("ws1")
        self.a0 = self.ws["agents"][0]
        self.app.history_forced = ("ws1", "a0")
        self.app.focus = "terminal"

    def _colonne(self, x, y0, y1):
        return "".join(self.app.stdscr.cellule(y, x) for y in range(y0, y1))

    def test_liste_des_agents_a_une_barre(self):
        self.app._draw()
        ay, ax, aw, ah = self.app._layout()["ag"]
        col = self._colonne(ax + aw - 1, ay + 1, ay + ah - 1)
        self.assertIn("▓", col)
        self.assertIn("░", col)

    def test_pas_de_barre_pour_une_liste_courte(self):
        self.app._draw()
        wy, wx, ww, wh = self.app._layout()["ws"]
        col = self._colonne(wx + ww - 1, wy + 1, wy + wh)
        self.assertNotIn("░", col)
        self.assertNotIn("▓", col)

    def test_notifications_et_file_ont_leur_barre(self):
        for i in range(30):
            self.app.notifications.add(self.a0["id"], "REPOS", "m%d" % i)
        self.app.queue[self.a0["id"]] = [{"label": "T=%d" % i}
                                         for i in range(30)]
        self.app._draw()
        _, nstr, logr, qstr = self.app._history_panels(
            self.app._layout()["term"])
        for (y, x, w, h) in (nstr, qstr):
            col = self._colonne(x + w - 1, y + 1, y + h)
            self.assertIn("▓", col)
            self.assertIn("░", col)
            self.assertTrue(col.startswith("▓"))

    def test_molette_fait_defiler_notifications_et_file(self):
        for i in range(30):
            self.app.notifications.add(self.a0["id"], "REPOS", "m%d" % i)
        self.app.queue[self.a0["id"]] = [{"label": "T=%d" % i}
                                         for i in range(30)]
        self.app._draw()
        _, nstr, _, qstr = self.app._history_panels(
            self.app._layout()["term"])
        original = curses.getmouse
        try:
            for (y, x, w, h), nom in ((nstr, "notif_scroll"),
                                      (qstr, "queue_scroll")):
                curses.getmouse = lambda x=x, y=y: (
                    0, x + 2, y + 2, 0, getattr(curses, "BUTTON5_PRESSED", 0x200000))
                self.app._handle_mouse()
                self.assertGreater(getattr(self.app, nom), 0, nom)
        finally:
            curses.getmouse = original
        # Le contenu suit : plus de « T=0 » en tête de file.
        self.app.stdscr.erase()
        self.app._draw()
        texte = "".join("".join(r) for r in self.app.stdscr.g)
        self.assertNotIn("1. T=0 ", texte)

    def test_clic_sur_la_file_tient_compte_du_defilement(self):
        self.app.queue[self.a0["id"]] = [{"label": "T=%d" % i}
                                         for i in range(30)]
        self.app.queue_scroll = 5
        self.app._click_queue(0)
        self.assertEqual(self.app.queue_sel["label"], "T=5")


class TestBarreDuJournal(unittest.TestCase):
    def setUp(self):
        from pdterm.session import launch_log_dir
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        store = Store(os.path.join(self.dir, "config.json"))
        store.add_workspace("ws1", self.dir)
        store.add_agent("ws1", "a1", "true")
        ws = store.get("ws1")
        self.agent = ws["agents"][0]
        d = launch_log_dir(ws["id"], self.agent["id"])
        os.makedirs(d, exist_ok=True)
        self.name = "20261216-130000-1.log"
        with open(os.path.join(d, self.name), "w") as f:
            f.write("".join("ligne %d\n" % i for i in range(80)))
        self.app = App(None, store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(24, 100)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a1"
        self.app.history_forced = ("ws1", "a1")
        self.app.focus = "terminal"
        self.app.launch_sel = (self.agent["id"], self.name)

    def _colonne(self):
        _, _, (jy, jx, jw, jh), _ = self.app._history_panels(
            self.app._layout()["term"])
        return "".join(self.app.stdscr.cellule(y, jx + jw - 1)
                       for y in range(jy + 1, jy + jh))

    def test_poignee_en_bas_sur_les_dernieres_lignes(self):
        self.app._draw()
        col = self._colonne()
        self.assertTrue(col.endswith("▓"))
        self.assertTrue(col.startswith("░"))

    def test_poignee_en_haut_quand_on_remonte(self):
        self.app.journal_scroll = 10 ** 6       # ramené à la limite
        self.app._draw()
        col = self._colonne()
        self.assertTrue(col.startswith("▓"))
        self.assertTrue(col.endswith("░"))

    def test_pas_de_barre_pour_un_journal_court(self):
        from pdterm.session import launch_log_dir
        ws = self.app.store.get("ws1")
        d = launch_log_dir(ws["id"], self.agent["id"])
        court = "20261216-140000-1.log"
        with open(os.path.join(d, court), "w") as f:
            f.write("une\ndeux\n")
        self.app.launch_sel = (self.agent["id"], court)
        self.app._draw()
        col = self._colonne()
        self.assertNotIn("░", col)
        self.assertNotIn("▓", col)


class TestGeometrieDeLaBarre(unittest.TestCase):
    def test_la_poignee_laisse_toujours_un_rail(self):
        # total à peine plus grand que visible : la poignée remplirait
        # la barre ; on garde une cellule de rail pour pouvoir la bouger.
        self.assertEqual(_scrollbar_thumb(10, 11, 10), 9)
        self.assertEqual(_scrollbar_thumb(1, 50, 5), 1)
        cells = _scrollbar_cells(10, 11, 10, 0)
        self.assertIn("░", cells)

    def test_offset_est_l_inverse_de_top(self):
        for height, total, visible in ((10, 40, 10), (7, 100, 6),
                                       (20, 21, 20), (3, 9, 2)):
            for offset in range(0, total - visible + 1):
                top = _scrollbar_top(height, total, visible, offset)
                back = _scrollbar_offset(height, total, visible, top)
                # La même poignée : on retombe sur la même position.
                self.assertEqual(
                    _scrollbar_top(height, total, visible, back), top,
                    (height, total, visible, offset))

    def test_offset_borne(self):
        self.assertEqual(_scrollbar_offset(10, 40, 10, -5), 0)
        self.assertEqual(_scrollbar_offset(10, 40, 10, 99), 30)
        self.assertEqual(_scrollbar_offset(1, 40, 10, 0), 0)


class TestSourisSurLesBarres(unittest.TestCase):
    def setUp(self):
        from pdterm.session import launch_log_dir
        os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp()
        self.dir = tempfile.mkdtemp()
        store = Store(os.path.join(self.dir, "config.json"))
        store.add_workspace("ws1", self.dir)
        for i in range(14):
            store.add_agent("ws1", "a%d" % i, "true")
        ws = store.get("ws1")
        self.a0 = ws["agents"][0]
        d = launch_log_dir(ws["id"], self.a0["id"])
        os.makedirs(d, exist_ok=True)
        self.name = "20261216-130000-1.log"
        with open(os.path.join(d, self.name), "w") as f:
            f.write("".join("ligne %d\n" % i for i in range(120)))
        self.app = App(None, store)
        self.app.colors_n = 256
        self.app.stdscr = Grille(24, 120)
        self.app._select_ws("ws1")
        self.app.selected_agent = "a0"
        self.app.history_forced = ("ws1", "a0")
        self.app.focus = "terminal"
        self.app.launch_sel = (self.a0["id"], self.name)
        for i in range(40):
            self.app.notifications.add(self.a0["id"], "REPOS", "m%d" % i)
        self.app.queue[self.a0["id"]] = [{"label": "T=%d" % i}
                                         for i in range(40)]
        self.app._draw()
        self._getmouse = curses.getmouse

    def tearDown(self):
        curses.getmouse = self._getmouse

    def _evt(self, x, y, bstate):
        curses.getmouse = lambda: (0, x, y, 0, bstate)
        self.app._handle_mouse()
        self.app.stdscr.erase()
        self.app._draw()           # comme la boucle : la géométrie suit

    def _bar(self, key):
        x, y, height, total, visible, offset = self.app._bars[key]
        return x, y, height, total, visible, offset

    def test_les_six_barres_sont_enregistrees(self):
        self.assertEqual(set(self.app._bars),
                         {"ag", "journal", "notif", "queue"} |
                         ({"launch"} & set(self.app._bars)))
        for key in ("notif", "queue", "journal", "ag"):
            x, y, height, total, visible, offset = self._bar(key)
            self.assertGreater(total, visible, key)

    def test_clic_sur_le_rail_saute_sous_le_pointeur(self):
        x, y, height, total, visible, offset = self._bar("notif")
        self._evt(x, y + height - 1, curses.BUTTON1_CLICKED)
        self.assertGreater(self.app.notif_scroll, 0)
        # La poignée est centrée sous le pointeur, bornée en bas.
        x, y, height, total, visible, offset = self._bar("notif")
        self.assertEqual(offset, total - visible)

    def test_clic_sur_la_barre_de_la_file_ne_selectionne_rien(self):
        x, y, height, total, visible, offset = self._bar("queue")
        self._evt(x, y + 1, curses.BUTTON1_PRESSED)
        self._evt(x, y + 1, curses.BUTTON1_RELEASED)
        self.assertIsNone(self.app.queue_sel)
        self.assertIsNone(self.app._bar_drag)

    def test_glisser_la_poignee_de_la_file(self):
        x, y, height, total, visible, offset = self._bar("queue")
        self._evt(x, y, curses.BUTTON1_PRESSED)          # sur la poignée
        self.assertEqual(self.app._bar_drag[0], "queue")
        # Mouvement seul jusqu'en bas, puis au-delà de la barre.
        self._evt(x, y + height - 1, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self._bar("queue")[5], total - visible)
        # Retour au milieu : la liste suit, hors de la colonne aussi.
        self._evt(x - 7, y + height // 2, curses.REPORT_MOUSE_POSITION)
        mid = self._bar("queue")[5]
        self.assertTrue(0 < mid < total - visible, mid)
        self._evt(x - 7, y, curses.BUTTON1_RELEASED)
        self.assertEqual(self._bar("queue")[5], 0)
        self.assertIsNone(self.app._bar_drag)
        self.assertIsNone(self.app.queue_sel)

    def test_glisser_le_journal(self):
        x, y, height, total, visible, offset = self._bar("journal")
        # Par défaut : dernières lignes, poignée en bas.
        self.assertEqual(offset, total - visible)
        self._evt(x, y + height - 1, curses.BUTTON1_PRESSED)
        self._evt(x, y, curses.REPORT_MOUSE_POSITION)
        self.assertEqual(self._bar("journal")[5], 0)
        self.assertEqual(self.app.journal_scroll, total - visible)
        self._evt(x, y, curses.BUTTON1_RELEASED)
        self.assertIsNone(self.app._bar_drag)
        # Le journal n'a pas gardé de sélection : le glisser sur la
        # barre n'a pas ancré de texte.
        self.assertIsNone(self.app.jsel)

    def test_la_barre_des_agents_fait_defiler_sans_changer_la_selection(self):
        x, y, height, total, visible, offset = self._bar("ag")
        agent = self.app.selected_agent
        self._evt(x, y + height - 1, curses.BUTTON1_CLICKED)
        self.assertGreater(self.app.ag_view, 0)
        self.assertEqual(self.app.selected_agent, agent)

    def test_barre_des_lancements(self):
        from pdterm.session import launch_log_dir
        ws = self.app.store.get("ws1")
        d = launch_log_dir(ws["id"], self.a0["id"])
        for i in range(30):
            with open(os.path.join(d, "202612%02d-100000-1.log" % (i + 1)),
                      "w") as f:
                f.write("x\n")
        self.app.stdscr.erase()
        self.app._draw()
        x, y, height, total, visible, offset = self._bar("launch")
        self.assertGreater(total, visible)
        self._evt(x, y + height - 1, curses.BUTTON1_PRESSED)
        self._evt(x, y + height - 1, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.launch_scroll, total - visible)
        # Le lancement affiché n'a pas changé : pas de clic sur une ligne.
        self.assertEqual(self.app.launch_sel, (self.a0["id"], self.name))
        # Relâchement orphelin sur la barre : pas de lancement sélectionné.
        self._evt(x, y + 2, curses.BUTTON1_RELEASED)
        self.assertEqual(self.app.launch_sel, (self.a0["id"], self.name))

    def test_relachement_orphelin_ne_selectionne_rien(self):
        # Pression absorbée par ncurses : seul le relâchement arrive sur
        # la barre. Il ne doit pas sélectionner la ligne voisine.
        for key, attr, row in (("queue", "queue_sel", 1),
                               ("ag", "agent_cursor", 4),   # 3e agent
                               ("notif", "notif_scroll", 1)):
            x, y, height, total, visible, offset = self._bar(key)
            avant = getattr(self.app, attr)
            self._evt(x, y + row, curses.BUTTON1_RELEASED)
            self.assertEqual(getattr(self.app, attr), avant, key)
        self.assertEqual(self.app.selected_agent, "a0")
        self.assertIsNone(self.app._bar_drag)

    def test_relachement_sur_la_barre_copie_la_selection_du_journal(self):
        # Un glisser de texte commencé dans le journal et relâché au-dessus
        # de la barre garde son comportement : extension puis copie.
        appels = []
        self.app.jsel = object()
        self.app._journal_extend = lambda mx, my: appels.append("extend")
        self.app._copy_journal_selection = lambda: appels.append("copy")
        x, y, height, total, visible, offset = self._bar("journal")
        curses.getmouse = lambda: (0, x, y + 2, 0, curses.BUTTON1_RELEASED)
        self.app._handle_mouse()
        self.assertEqual(appels, ["extend", "copy"])

    def test_hors_barre_le_clic_garde_son_comportement(self):
        # Un clic sur une ligne de la file, une colonne avant la barre,
        # sélectionne toujours le lancement.
        x, y, height, total, visible, offset = self._bar("queue")
        self._evt(x - 3, y + 1, curses.BUTTON1_PRESSED)
        self.assertIsNotNone(self.app.queue_sel)
        self.assertIsNone(self.app._bar_drag)

    def test_la_molette_sur_la_barre_defile_toujours(self):
        x, y, height, total, visible, offset = self._bar("notif")
        wheel = getattr(curses, "BUTTON5_PRESSED", 0x200000)
        self._evt(x, y + 1, wheel)
        self.assertGreater(self.app.notif_scroll, 0)

    def test_pas_de_barre_pas_de_geste(self):
        # Vue terminal d'un agent qui tourne : les barres de l'historique
        # ne sont pas dessinées, donc ne répondent pas à la souris.
        self.app.store.add_agent("ws1", "veille", "sleep 30")
        ws = self.app.store.get("ws1")
        ag = [a for a in ws["agents"] if a["name"] == "veille"][0]
        self.app.selected_agent = "veille"
        self.app.history_forced = None
        self.app._spawn_session(ws, ag)
        try:
            self.app.stdscr.erase()
            self.app._draw()
            for key in ("notif", "queue", "journal", "launch"):
                self.assertNotIn(key, self.app._bars)
            self.assertIsNone(self.app._bar_at(119, 5))
        finally:
            self.app.sessions[("ws1", "veille")].kill()


if __name__ == "__main__":
    unittest.main()
