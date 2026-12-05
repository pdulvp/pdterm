"""Point d'entrée : python3 -m pdterm [--config chemin]"""

import argparse
import locale
import os
import sys

from .store import Store
from .ui import App


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pdterm",
        description="Gestionnaire d'espaces de travail et d'agents "
                    "persistants, dans le terminal.")
    parser.add_argument("--config", metavar="CHEMIN",
                        help="fichier de configuration JSON "
                             "(défaut : ~/.config/pdterm/config.json)")
    args = parser.parse_args(argv)

    if args.config:
        os.environ["PDTERM_CONFIG"] = args.config

    # Indispensable pour l'affichage correct des caractères larges et
    # accentués dans curses.
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass

    store = Store()
    import curses
    curses.wrapper(lambda stdscr: App(stdscr, store).run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
