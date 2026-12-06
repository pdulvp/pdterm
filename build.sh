#!/bin/sh
# Construit l'application en un seul fichier exécutable, sans sudo :
#
#   build/pdterm-<version>.pyz       Linux / macOS — copiable dans
#                                    ~/.local/bin et lancé directement
#   build-win/pdterm-<version>.zip   Windows — le même .pyz, un lanceur
#                                    pdt.bat et une notice (windows-curses
#                                    requis pour l'interface curses)
#
# Les artefacts reprennent la version du fichier VERSION.
set -e
cd "$(dirname "$0")"
VERSION=$(cat VERSION)

# Mise à plat des seuls .py (pas de __pycache__) : le zipapp copie
# l'arborescence telle quelle. La licence voyage dans le fichier unique.
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/pdterm"
cp pdterm/*.py "$STAGE/pdterm/"
cp LICENSE "$STAGE/"

# La version du fichier VERSION est injectée dans la copie embarquée
# de __init__.py : le fichier du dépôt n'est pas touché
sed "s/^__version__ = .*/__version__ = \"$VERSION\"/" \
    pdterm/__init__.py > "$STAGE/pdterm/__init__.py"

mkdir -p build
python3 -m zipapp "$STAGE" -o "build/pdterm-$VERSION.pyz" \
    -p "/usr/bin/env python3" -m "pdterm.__main__:main"

# Zip Windows : le même fichier unique, plus un lanceur qui appelle le
# lanceur Python officiel et une notice d'installation.
cp "build/pdterm-$VERSION.pyz" "$STAGE/"
mkdir -p build-win
cat > "$STAGE/pdt.bat" <<EOF
@echo off
py -3 "%~dp0pdterm-$VERSION.pyz" %*
EOF
cat > "$STAGE/LISEZMOI-Windows.txt" <<EOF
PDTerm $VERSION

L'application tient dans un seul fichier : pdterm-$VERSION.pyz.
Prerequis : Python 3 pour Windows (https://www.python.org/downloads/)
et le module windows-curses, requis par l'interface plein ecran :

    py -3 -m pip install windows-curses

Lancement : double-clic sur pdt.bat, ou en console :

    py -3 pdterm-$VERSION.pyz
EOF
python3 - "$STAGE" "$VERSION" <<'EOF'
import os, sys, zipfile
stage, version = sys.argv[1], sys.argv[2]
out = "build-win/pdterm-%s.zip" % version
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("pdterm-%s.pyz" % version, "pdt.bat",
                 "LISEZMOI-Windows.txt", "LICENSE"):
        z.write(os.path.join(stage, name), name)
print(out)
EOF

ls -l "build/pdterm-$VERSION.pyz"
