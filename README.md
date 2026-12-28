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

Un agent arrêté affiche le résultat de son dernier lancement, conservé
après redémarrage de pdterm : « ✓ » s'il s'est terminé avec le code 0,
« ✗ » sinon (erreur, signal, arrêt ou code inconnu). Un agent jamais
lancé n'a pas de badge.

Un agent au repos dont l'écran pose une question (« (y/n) », « Do you
want to proceed? », menu « ❯ 1. Yes »…) affiche « ? » : il attend une
réponse. Quand un agent passe en attente, ou se met au repos après au
moins cinq secondes de travail, une notification **ATTENTE** ou
**REPOS** apparaît en popup et dans le panneau des notifications — sauf
pour l'agent dont le terminal est affiché.

Les notifications (les 50 dernières de chaque agent) sont enregistrées
dans `~/.local/state/pdterm/notifications.json` et retrouvées au
lancement suivant, sans popup. Un clic sur une ligne du panneau la
sélectionne (›) ; `Suppr` l'efface et sélectionne la suivante. Celles
d'un agent supprimé sont oubliées au démarrage.

L'arrêt d'un agent vise tout son groupe de processus : SIGHUP, puis
SIGTERM après 1 s et SIGKILL après 2 s de plus si des processus
résistent (y compris des fils restés après la mort du shell). À la
fermeture de pdterm, l'attente de cette escalade est bornée à 4 s.

Un agent qui se termine de lui-même produit une notification **FIN**
(sortie à 0) ou **ERREUR** (code de sortie non nul, ou signal), avec le
code dans le message. Un arrêt demandé — `[Arrêter]`, planification,
fermeture de pdterm — n'en produit pas, pas plus que l'agent dont le
terminal est affiché.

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
═ ESPACES ══════[New]═╦═ TERMINAL ═════════════════════════════════[Copier]
 › projet             ║
═ AGENTS ═══════[New]═╣
 ›● claude            ║   terminal de l'agent affiché
    bash              ║
 [Démarrer] [Arrêter] ║
═ PLANIFICATION ══════╣
 (aucune)             ║
 [Régler] [Supprimer] ║
 [N]ouveau  [R]églages  [D]upliquer  [Suppr]  [S]tart  [F]ile  [Q]uitter
```

Les sections sont séparées par des filets en double trait. Les coins et
les jonctions (╦ ╩ ╠ ╣ ╬) sont choisis d'après les filets voisins.

Quand une liste déborde de son panneau (espaces, agents, lancements,
notifications, file d'attente, journal), une barre de défilement `░▓`
occupe sa dernière colonne ; la molette fait défiler chaque panneau.
Les barres se manipulent à la souris : un clic sur le rail place la
poignée sous le pointeur, et la poignée se glisse (le glisser continue
même si le pointeur sort de la colonne).

Un clic droit sur un agent, ou un agent arrêté, remplace le terminal
par la vue historique : lancements, notifications et file d'attente
côte à côte, séparés par des filets verticaux, au-dessus du journal.

```
═ ESPACES ══════[New]═╦═ LANCEMENTS ═════════╦═ NOTIFICATIONS ══════╦═ FILE D'ATTENTE ═══════
 › projet             ║ › 2026-12-15 22:14:33║ 22:14:21 ATTENTE Do  ║ 1. T=1
═ AGENTS ═══════[New]═╣                      ║ 22:14:21 REPOS   ok  ║ 2. T=2
 ›● claude            ╠═ JOURNAL 22:14:33 ═══╩══════════════════════╩════════════════════════
```

<img width="1298" height="680" alt="image" src="https://github.com/user-attachments/assets/35b98fd0-73d7-45c5-b2ef-838557b6f050" />

- **Tab** fait tourner le focus : espaces → agents → terminal ;
  depuis le terminal, **Maj+Tab** rend le focus à la liste des agents
  (c'est la seule touche que l'application garde dans le terminal).
- **Cliquer un agent** le sélectionne et affiche son terminal, le focus
  restant sur le panneau Agents (`r`, `d`, `s`… agissent sur lui).
  **Entrée**, un clic dans le terminal ou un double clic y mettent le
  focus : la saisie va alors dans l'agent. Si l'agent est arrêté, la vue
  terminal affiche une invite ; **Entrée** ou `s` le démarre. Les flèches sont
  reconnues quel que soit le mode du terminal (normal `\E[A` ou
  application `\EOA`).
- **Clic droit sur un agent** affiche ses derniers lancements et son
  journal même s'il tourne. La saisie ne part pas à l'agent dans cette
  vue ; **Entrée**, **Échap** ou un clic gauche sur l'agent ramènent à
  son terminal. Dans cette vue, `c` copie le chemin du journal
  sélectionné et `o` l'ouvre dans `$EDITOR`. Un clic sur un lancement le
  sélectionne et donne le clavier au panneau ; **Suppr** supprime alors
  son journal (avec son code de sortie), après confirmation, et la
  sélection passe au journal suivant. Si un lancement de la file est
  sélectionné, **Suppr** retire celui-ci à la place.
- **File d'attente** : démarrer un agent qui tourne déjà (bouton
  `[Démarrer]`, double clic, ou `f` dans la liste des agents) demande
  ses arguments et range ce lancement dans sa file ; il part dès que le
  lancement en cours se termine, les suivants l'un après l'autre. Le
  panneau **FILE D'ATTENTE**, à droite des notifications dans la vue
  historique (clic droit sur l'agent), liste les lancements prévus ; un
  clic sur une ligne la sélectionne ;
  **PgUp**/**PgDown** la déplacent dans la file, **Suppr** la retire. Le titre du terminal indique le nombre
  de lancements en attente. La file vit en mémoire, comme les sessions.
- Les titres des sections et les lignes sélectionnées des panneaux
  Espaces et Agents sont en orange sur noir (réduit à la palette du
  terminal hôte s'il n'a pas 256 couleurs). Sélectionner un agent
  conserve son workspace sélectionné ; naviguer dans les Espaces
  sélectionne immédiatement le workspace pointé.
- Dans les listes : flèches pour naviguer, **Entrée** pour afficher,
  `a` ajouter, `r` renommer, **Suppr** supprimer ; dans les agents, `n`
  nouvel agent, `r` réglages, `d` dupliquer (copie arrêtée et sans
  planification, placée sous l'original), `s` démarrer/arrêter.
- **Formulaire d'agent** : la création (`n`, bouton `+New`) et l'édition
  (`r`, bouton `[R]églages`) ouvrent le même dialogue présentant tous
  les réglages d'un coup : **Nom** (vide = dérivé de la commande),
  **Commande**, **Dossier** (vide = dossier de l'espace de travail) et
  **Env** (affectations `VAR=valeur` séparées par des espaces). Haut/Bas
  ou Tab changent de champ, `Ctrl+Gauche`/`Ctrl+Droite` sautent d'un
  mot, Entrée valide, Échap annule ; une erreur
  s'affiche dans le formulaire sans le fermer. Si l'agent tourne, les
  réglages s'appliquent au prochain démarrage.
- **Boutons cliquables** : `+New` à droite du titre de chaque panneau
  (Espaces et Agents) ouvre la même création que les touches `a` et
  `n` ; les boutons `[Démarrer]` et `[Arrêter]` en bas du panneau
  Agents lancent et stoppent l'agent sélectionné.
- **Aide** : `?` (ou le bouton `[?]` de la barre d'état) ouvre une
  fenêtre qui liste les touches et les gestes de la souris. Elle défile
  (flèches, PgUp/PgDn, molette de la barre) et se ferme avec Échap,
  Entrée, `q` ou `?`. Dans le terminal d'un agent en cours, `?` part
  vers l'agent comme toute autre touche.
- **Ctrl+C et Ctrl+Z ne quittent jamais l'application.** Ils sont
  transmis au PTY uniquement quand le terminal a le focus — sinon ils
  sont ignorés. Pour quitter : `q`, ou le bouton `[Q]uitter` de la
  barre d'état, cliquable.
- **Touches modifiées** : Ctrl, Alt et Maj avec les flèches, Début, Fin,
  Suppr, Inser, Page préc./suiv. sont transmises à l'agent en séquences
  xterm (`Ctrl+Gauche` = `\e[1;5D`…), donc le déplacement par mot de
  bash, vim ou claude fonctionne comme dans un terminal ordinaire.
- **Titre de fenêtre** : le titre que l'agent définit (OSC 0/2, par
  exemple la tâche en cours de claude) s'affiche, estompé, à côté de son
  nom dans la liste et dans la ligne de titre du terminal. Il disparaît
  quand l'agent s'arrête ; un titre identique au nom n'est pas répété.
- **Nouvelle notification** : un « ◆ » s'affiche à droite de l'agent et
  de son espace de travail. Il disparaît quand on les sélectionne.
- **Liens** : **Ctrl+clic** ouvre ce qui est sous le pointeur. Les
  liens OSC 8 (soulignés) émis par l'agent, les adresses `http(s)://`
  et `mailto:` du texte s'ouvrent dans le navigateur ; un chemin de
  fichier existant, avec ou sans `:ligne[:colonne]` (traces, compilateur,
  grep…), s'ouvre avec l'ouvreur du système, ou avec la commande de la
  variable d'environnement `PDTERM_EDITOR` : `{file}`, `{line}` et
  `{column}` y sont remplacés, par exemple
  `PDTERM_EDITOR='code -g {file}:{line}:{column}'`. Les chemins relatifs
  se résolvent depuis le dossier de l'agent. Seuls `http`, `https`,
  `mailto` et `file:` sont ouverts. Il faut que le terminal transmette
  les clics avec Ctrl (la plupart le font).
- **Souris** : molette pour l'historique (flèches envoyées à
  l'application en écran alternatif), glisser pour sélectionner (copie
  à la fin du glisser), double clic pour sélectionner et copier un mot,
  clic milieu pour coller. Quand l'application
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
- `PDTERM_NOTIFY_URL` et `PDTERM_NOTIFY_PORT` — adresse et port du
  serveur de notifications local ;
- `TERM=xterm-256color`, `COLORTERM=truecolor` ;
- les affectations saisies dans le champ **Env** du formulaire d'agent.

### Envoyer une notification depuis un agent

`pdterm-notify`, à côté de `pdt`, est un simple `curl` qui utilise ces
variables :

```bash
pdterm-notify OK "Build terminé"
make && pdterm-notify OK build || pdterm-notify CRITICAL "build cassé"
```

Le premier argument est le statut (10 caractères au plus, mis en
majuscules), le reste est le message. Sans le script :
`curl -G "$PDTERM_NOTIFY_URL" --data-urlencode "agent=$PDTERM_AGENT_ID"
--data-urlencode "status=OK" --data-urlencode "message=Terminé"`.

## Compatibilité de l'émulateur

L'émulateur répond aux requêtes de capacités des TUI modernes : DA1 et
DA2, XTVERSION, DSR et DECXCPR, DECRQM (état des modes), couleurs par
défaut OSC 10/11, taille en cellules (`CSI 18 t`). Il gère la sortie
synchronisée (mode 2026 : pas d'image à moitié dessinée), le suivi du
focus (mode 1004, selon le focus de pdterm), le collage entre crochets,
la souris SGR, REP, les styles et couleurs de soulignement (reconnus,
dessinés en simple soulignement) et les liens OSC 8. Non pris en charge
et déclarés comme tels (réponse « inconnu » ou aucune réponse) : le
protocole clavier kitty, les graphèmes groupés (mode 2027), la souris en
pixels (1016), les images (kitty, sixel) et la taille en pixels.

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
