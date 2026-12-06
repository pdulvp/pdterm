# PDTerm

<img width="1300" height="680" alt="image" src="https://github.com/user-attachments/assets/cd4791fd-71c2-4acf-ab28-ac4ce1576cf1" />

Gestionnaire d'espaces de travail et d'agents persistants, entièrement
dans le terminal. Application Python 3 qui n'utilise que la bibliothèque
standard : rien à installer, pas de `.venv`, pas de navigateur.

Un **espace de travail** est un nom et un dossier. Un **agent** est un
terminal persistant lancé dans ce dossier sur une ligne de commande au
choix (`opencode`, `vibe`, `claude`, un bash coloré, ou toute autre
commande) : il tourne dans un PTY réel et continue de s'exécuter en
tâche de fond quand on affiche un autre agent. Les espaces et les agents
sont persistés dans `~/.config/pdterm/config.json` (surcharge :
`PDTERM_CONFIG` ou `--config`) ; les agents ne sont jamais démarrés
automatiquement, l'affichage d'un agent arrêté propose de le lancer.

Un agent qui travaille est signalé par un badge animé (spinner braille)
à côté de son nom : le badge tourne tant que l'agent produit une sortie
récente ou consomme du CPU (détection par `/proc`, sans dépendance), et
revient à « ● » au repos. Une commande silencieuse et sans calcul (un
`sleep`, une attente réseau) reste au repos.

Si la commande d'un agent n'existe pas dans le PATH hérité par pdterm
(lancement depuis un IDE, par exemple), son PATH de login est récupéré
auprès du shell de connexion et placé devant — les outils installés
dans `~/.local/bin` ou via nvm restent ainsi accessibles.

## Lancement

```bash
./pdt                # ou : python3 -m pdterm
python3 -m pdterm --config /chemin/vers/config.json
```

## Installation sans droits administrateur

`./build.sh` assemble toute l'application dans **un seul fichier
exécutable**, un zipapp Python : `build/pdterm-<version>.pyz`. Aucune
installation n'est nécessaire — le fichier se copie où l'on veut et se
lance directement :

```bash
cp build/pdterm-*.pyz ~/.local/bin/pdterm && chmod +x ~/.local/bin/pdterm
pdterm
```

Le même script produit `build-win/pdterm-<version>.zip` pour Windows
(lanceur `pdt.bat` et notice inclus ; le module `windows-curses` est
requis). `./build.sh` sert aussi de commande de build de `prel`.


## Interface

```
┌──────────────┬────────────────────────────────────────┐
│ Espaces      │                                        │
│ (haut)       │        terminal de l'agent             │
├──────────────┤        affiché                         │
│ Agents       │                                        │
│ (bas)        │                                        │
├──────────────┴────────────────────────────────────────┤
│ [A]espace [R]églages [D]supprimer [N]agent [S]tart [Q] │
└────────────────────────────────────────────────────────┘
```

<img width="1298" height="680" alt="image" src="https://github.com/user-attachments/assets/35b98fd0-73d7-45c5-b2ef-838557b6f050" />

- **Tab** fait tourner le focus : espaces → agents → terminal ;
  depuis le terminal, **Maj+Tab** rend le focus à la liste des agents
  (c'est la seule touche que l'application garde dans le terminal).
- **Cliquer un agent** sélectionne, affiche son terminal et y met le
  focus : la saisie va directement dans l'agent, comme avec Entrée dans
  la liste. Si l'agent est arrêté, la vue terminal affiche une invite ;
  **Entrée** ou `s` le démarre, et la saisie reprend. Les flèches sont
  reconnues quel que soit le mode du terminal (normal `\E[A` ou
  application `\EOA`).
- Les titres des sections et les lignes sélectionnées des panneaux
  Espaces et Agents sont en orange sur noir (réduit à la palette du
  terminal hôte s'il n'a pas 256 couleurs). Sélectionner un agent
  conserve son workspace sélectionné ; naviguer dans les Espaces
  sélectionne immédiatement le workspace pointé.
- Dans les listes : flèches pour naviguer, **Entrée** pour afficher,
  `a` ajouter, `r` renommer, `d` supprimer ; dans les agents, `n`
  nouvel agent, `r` réglages, `s` démarrer/arrêter.
- **Formulaire d'agent** : la création (`n`, bouton `+New`) et l'édition
  (`r`, bouton `[R]églages`) ouvrent le même dialogue présentant tous
  les réglages d'un coup : **Nom** (vide = dérivé de la commande),
  **Commande**, **Dossier** (vide = dossier de l'espace de travail) et
  **Env** (affectations `VAR=valeur` séparées par des espaces). Haut/Bas
  ou Tab changent de champ, Entrée valide, Échap annule ; une erreur
  s'affiche dans le formulaire sans le fermer. Si l'agent tourne, les
  réglages s'appliquent au prochain démarrage.
- **Boutons cliquables** : `+New` à droite du titre de chaque panneau
  (Espaces et Agents) ouvre la même création que les touches `a` et
  `n` ; les boutons `[Démarrer]` et `[Arrêter]` en bas du panneau
  Agents lancent et stoppent l'agent sélectionné.
- **Ctrl+C et Ctrl+Z ne quittent jamais l'application.** Ils sont
  transmis au PTY uniquement quand le terminal a le focus — sinon ils
  sont ignorés. Pour quitter : `q`, ou le bouton `[Q]uitter` de la
  barre d'état, cliquable.
- **Souris** : molette pour l'historique (flèches envoyées à
  l'application en écran alternatif), glisser pour sélectionner (copie
  à la fin du glisser), clic milieu pour coller. Quand l'application
  hôte demande le suivi de souris (opencode, claude…), les événements
  lui sont transmis directement.
- L'émulateur interne gère les couleurs 256 et truecolor, le gras, le
  souligné, l'inversion, les caractères larges, l'écran alternatif et
  les régions de défilement — de quoi afficher proprement les
  interfaces de `opencode`, `vibe`, `claude` et un bash coloré, curseur
  compris ; la touche Entrée est transmise telle quelle (`\r`).

## Variables d'environnement des agents

Chaque agent est lancé avec :

- `PDTERM_WORKSPACE_NAME` — nom de l'espace de travail ;
- `PDTERM_WORKSPACE_PATH` — chemin du dossier ;
- `PDTERM_AGENT_NAME` — nom de l'agent ;
- `PDTERM_WORKSPACE_ID` et `PDTERM_AGENT_ID` — identifiants stables de
  l'espace et de l'agent : une notification qui les cite survit aux
  renommages, contrairement aux noms ;
- `TERM=xterm-256color`, `COLORTERM=truecolor` ;
- les affectations saisies dans le champ **Env** du formulaire d'agent.

## Organisation du code

- `pdterm/vt.py` — émulateur de terminal (grille de cellules).
- `pdterm/session.py` — sessions PTY persistantes (un thread de lecture
  nourrit l'émulateur en continu, même agent non affiché).
- `pdterm/store.py` — persistance JSON des espaces et des agents.
- `pdterm/ui.py` — interface curses.
- `tests/` — tests unitaires : `python3 -m unittest discover tests`.

## Limites connues

- Les sessions meurent avec le processus pdterm : seuls les espaces et
  agents (nom + commande) persistent, comme les onglets d'un terminal.
- Les couleurs truecolor sont ramenées à la palette du terminal hôte
  (256 puis 8/16 couleurs) — c'est l'émulateur qui décide, pas l'agent.

## Licence

MIT — voir le fichier `LICENSE`. La licence est embarquée dans
l'application distribuée : à la racine du `.pyz` et dans le zip
Windows.
