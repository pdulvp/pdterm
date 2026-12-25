"""Sessions agents : un processus lancé dans un PTY, persistant.

Une session vit indépendamment de l'affichage : tant que pdterm tourne,
l'agent continue de s'exécuter en tâche de fond quand on regarde un autre
agent. Un thread de lecture alimente en continu l'émulateur de terminal
(pdterm.vt), si bien qu'en revenant sur l'agent on retrouve son écran à
jour, historique compris.
"""

import fcntl
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import termios
import threading
import time
from contextlib import contextmanager

from .vt import Terminal

READ_CHUNK = 65536

# Nombre de lancements conservés par agent dans le dossier de journaux.
KEEP_LAUNCHES = 50

# Délais (secondes) avant de passer au signal suivant à l'arrêt d'un agent :
# SIGHUP, puis SIGTERM, puis SIGKILL sur tout le groupe de processus.
KILL_GRACE_HUP = 1.0
KILL_GRACE_TERM = 2.0
KILL_GRACE_KILL = 1.0


def _sanitize(name):
    """Rend un nom utilisable comme dossier de journal."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) or "_"


def launch_log_dir(ws_id, agent_id):
    """Dossier des journaux de lancement d'un agent.

    ~/.local/state/pdterm/logs/<id espace>/<id agent>, surchargeable par
    XDG_STATE_HOME comme le veut la convention. Les dossiers sont
    indexés par les identifiants stables du store : renommer un espace
    ou un agent ne perd pas ses journaux.
    """
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser(
        "~/.local/state")
    return os.path.join(base, "pdterm", "logs",
                        _sanitize(ws_id), _sanitize(agent_id))


def migrate_log_dir(ws_id, ws_name, agent_id, agent_name):
    """Rattache les anciens journaux nommés aux identifiants.

    Les versions antérieures rangeaient les journaux par noms ; au
    renommage, le contenu se perdait. Le dossier nommé est renommé une
    fois pour toutes vers le dossier par identifiant.
    """
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser(
        "~/.local/state")
    root = os.path.join(base, "pdterm", "logs")
    old = os.path.join(root, _sanitize(ws_name), _sanitize(agent_name))
    new = os.path.join(root, _sanitize(ws_id), _sanitize(agent_id))
    if not os.path.isdir(old) or os.path.exists(new):
        return
    try:
        os.makedirs(os.path.dirname(new), exist_ok=True)
        os.rename(old, new)
        # L'ancien dossier d'espace, désormais vide, disparaît.
        try:
            os.rmdir(os.path.dirname(old))
        except OSError:
            pass
    except OSError:
        pass


def _prune_logs(directory, keep=KEEP_LAUNCHES):
    """Ne garde que les `keep` journaux les plus récents du dossier.

    Les fichiers compagnons « .exit » (code de sortie) suivent leur
    journal.
    """
    try:
        logs = sorted(f for f in os.listdir(directory)
                      if f.endswith(".log"))
    except OSError:
        return
    for name in logs[:max(0, len(logs) - keep)]:
        for suffix in ("", ".exit"):
            try:
                os.unlink(os.path.join(directory, name + suffix))
            except OSError:
                pass


def launch_exit_code(ws_id, agent_id, filename):
    """Code de sortie d'un lancement, ou None s'il est inconnu.

    Écrit par le fil surveillant le processus dans un fichier
    compagnon « <journal>.exit ».
    """
    path = os.path.join(launch_log_dir(ws_id, agent_id),
                        filename + ".exit")
    try:
        with open(path, "r", encoding="ascii") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def list_launches(ws_id, agent_id, keep=KEEP_LAUNCHES):
    """Les `keep` derniers journaux d'un agent, plus récents d'abord."""
    directory = launch_log_dir(ws_id, agent_id)
    try:
        logs = sorted(f for f in os.listdir(directory)
                      if f.endswith(".log"))
    except OSError:
        return []
    return list(reversed(logs))[:keep]


def read_launch_tail(ws_id, agent_id, filename, nbytes=65536):
    """La fin d'un journal de lancement, décodée en texte.

    Les séquences d'échappement ANSI sont retirées : le journal brut
    du PTY n'est pas affichable tel quel dans l'interface.
    """
    path = os.path.join(launch_log_dir(ws_id, agent_id), filename)
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            data = f.read()
    except OSError:
        return ""
    return data.decode("utf-8", "replace")

# Durée de silence (sortie et CPU) avant de considérer un agent au repos,
# et période d'échantillonnage de la consommation CPU.
QUIET_DELAY = 1.0
CPU_SAMPLE = 0.5

# PATH du shell de login, interrogé au besoin et mis en cache : pdterm
# lancé depuis un IDE ou un service hérite parfois d'un PATH restreint
# qui ignore les outils de l'utilisateur (vibe dans ~/.local/bin,
# opencode, claude…).
_LOGIN_PATH_CACHE = None


def _login_shell_path():
    """PATH du shell de login de l'utilisateur, ou « » si indisponible.

    Seul un résultat positif est mis en cache : un échec passager (profile
    lent au premier appel) sera retenté au prochain démarrage d'agent.
    """
    global _LOGIN_PATH_CACHE
    if _LOGIN_PATH_CACHE:
        return _LOGIN_PATH_CACHE
    shell = os.environ.get("SHELL") or "/bin/bash"
    try:
        out = subprocess.run([shell, "-lc", 'printf %s "$PATH"'],
                             capture_output=True, text=True, timeout=5)
        path = out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        path = ""
    if path:
        _LOGIN_PATH_CACHE = path
    return path


class Session:
    """Un agent en cours d'exécution : PTY, émulateur, code de sortie.

    `state` vaut « running » tant que le processus vit, puis « exited » ;
    `exit_code` est alors renseigné. Les sessions ne sont pas relancées
    au démarrage de pdterm : seuls le nom et la commande sont persistés.
    """

    def __init__(self, workspace_name, workspace_path, agent_name, command,
                 cols=80, rows=24, cwd=None, extra_env=None, log_dir=None,
                 workspace_id=None, agent_id=None, on_exit=None):
        self.workspace_name = workspace_name
        self.workspace_id = workspace_id
        self.agent_id = agent_id
        # Rappel `on_exit(session)`, appelé depuis le fil surveillant le
        # processus quand il se termine. `killed` : un arrêt a été
        # demandé (kill) ; `ended_by_kill` : c'était déjà le cas à la
        # mort du processus, donc la fin ne vient pas de lui-même — un
        # kill() ultérieur sur une session finie n'y change rien.
        self.on_exit = on_exit
        self.killed = False
        self.ended_by_kill = None
        self.workspace_path = workspace_path
        self.agent_name = agent_name
        self.command = command
        self.state = "running"
        self.exit_code = None
        # Journal de lancement : chaque bloc lu du PTY y est appendu par
        # le thread lecteur ; finalisé (renommé) à la mort du processus.
        self.log_path = None
        self._log_file = None
        if log_dir:
            try:
                os.makedirs(log_dir, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                self.log_path = os.path.join(
                    log_dir, "%s-%d.log" % (stamp, os.getpid()))
                self._log_file = open(self.log_path + ".part", "wb")
            except OSError:
                self.log_path = None
                self._log_file = None

        self.master_fd, slave_fd = os.openpty()
        self._set_winsize(cols, rows)

        env = dict(os.environ)
        env.update({
            "TERM": "xterm-256color",
            "COLORTERM": "truecolor",
            "PDTERM_WORKSPACE_NAME": workspace_name,
            "PDTERM_WORKSPACE_PATH": workspace_path,
            "PDTERM_AGENT_NAME": agent_name,
        })
        # Identifiants stables : une notification envoyée par l'agent
        # cite l'identifiant, pas le nom, pour survivre aux renommages.
        if workspace_id:
            env["PDTERM_WORKSPACE_ID"] = workspace_id
        if agent_id:
            env["PDTERM_AGENT_ID"] = agent_id
        if extra_env:
            env.update(extra_env)
        # Commande absente du PATH hérité : repli sur le PATH du shell
        # de login, qui connaît les outils installés par l'utilisateur.
        first = command.split()[0] if command.split() else ""
        if first and shutil.which(first, path=env.get("PATH")) is None:
            login = _login_shell_path()
            if login:
                env["PATH"] = login + os.pathsep + env.get("PATH", "")
        self.proc = subprocess.Popen(
            command,
            shell=True,
            cwd=cwd or workspace_path,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            close_fds=True,
            preexec_fn=self._child_setup(slave_fd),
        )
        os.close(slave_fd)

        self.emulator = Terminal(cols, rows, reply=self._write_bytes,
                                 title_cb=self._set_title)
        self.title = agent_name
        self.last_output = time.monotonic()
        self._cpu_at = 0.0
        self._cpu_prev = None
        self._cpu_busy = False
        self._lock = threading.Lock()
        # Arrêt du lecteur : demandé par kill(), le thread lecteur ferme
        # lui-même le maître en sortant — fermer le fd avant sa mort
        # laisserait un select résiduel consommer les données d'une
        # session suivante qui aurait reçu le même numéro de fd.
        self._stop = threading.Event()
        self._master_closed = False
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        self._watcher = threading.Thread(target=self._wait, daemon=True)
        self._watcher.start()

    @staticmethod
    def _child_setup(slave_fd):
        """Dans l'enfant : nouvelle session, tty de contrôle, premier plan.

        Sans TIOCSPGRP explicite, le groupe de processus d'avant-plan du
        tty n'est pas garanti : les caractères générant un signal
        (Ctrl+C, Ctrl+Z) ne seraient alors pas délivrés à l'agent.
        """
        def setup():
            os.setsid()
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
            except OSError:
                pass
            try:
                fcntl.ioctl(slave_fd, termios.TIOCSPGRP,
                            struct.pack("i", os.getpgrp()))
            except OSError:
                pass
        return setup

    # -- lecture et fin de vie --------------------------------------------------

    def _pump(self):
        """Lit le PTY en boucle et nourrit l'émulateur."""
        try:
            self._pump_once()
        finally:
            self._close_master()
            self._finalize_log()

    def _log_write(self, data):
        """Append un bloc brut du PTY au journal du lancement."""
        f = self._log_file
        if f is None:
            return
        try:
            f.write(data)
            f.flush()
        except OSError:
            pass

    def _finalize_log(self):
        """Termine le journal : fermé, renommé, ancien purgé."""
        f = self._log_file
        if f is None:
            return
        self._log_file = None
        try:
            f.close()
        except OSError:
            pass
        if self.log_path:
            try:
                os.replace(self.log_path + ".part", self.log_path)
            except OSError:
                pass
            _prune_logs(os.path.dirname(self.log_path))

    def _pump_once(self):
        while True:
            if self._stop.is_set():
                break
            try:
                ready, _, _ = select.select([self.master_fd], [], [], 0.5)
                if not ready:
                    if self.proc.poll() is not None:
                        break
                    continue
                data = os.read(self.master_fd, READ_CHUNK)
            except OSError:
                break
            if not data:
                break
            self.last_output = time.monotonic()
            self._log_write(data)
            with self._lock:
                self.emulator.feed(data)
        with self._lock:
            # Dernier jet : tout ce qui reste à décoder.
            try:
                while True:
                    ready, _, _ = select.select([self.master_fd], [], [], 0)
                    if not ready:
                        break
                    data = os.read(self.master_fd, READ_CHUNK)
                    if not data:
                        break
                    self.last_output = time.monotonic()
                    self._log_write(data)
                    self.emulator.feed(data)
            except OSError:
                pass
        self._close_master()

    def _close_master(self):
        """Ferme le maître, une seule fois, depuis le seul utilisateur."""
        if not self._master_closed:
            self._master_closed = True
            try:
                os.close(self.master_fd)
            except OSError:
                pass

    def _wait(self):
        code = self.proc.wait()
        self.ended_by_kill = self.killed
        self.state = "exited"
        self.exit_code = code
        # Code de sortie en fichier compagnon du journal : la liste des
        # lancements l'affiche (OK / KO) même après redémarrage.
        if self.log_path:
            try:
                with open(self.log_path + ".exit", "w",
                          encoding="ascii") as f:
                    f.write("%d\n" % code)
            except OSError:
                pass
        if self.on_exit is not None:
            try:
                self.on_exit(self)
            except Exception:
                pass        # un rappel défaillant ne doit pas tuer le fil

    # -- écriture, redimensionnement, arrêt ---------------------------------------

    def _write_bytes(self, data):
        """Réponses de l'émulateur vers l'application hôte."""
        try:
            os.write(self.master_fd, data)
        except OSError:
            pass

    def _set_title(self, title):
        self.title = title or self.agent_name

    def write(self, data):
        """Envoie des octets saisis par l'utilisateur vers le PTY."""
        try:
            os.write(self.master_fd, data)
        except OSError:
            pass

    def _set_winsize(self, cols, rows):
        packed = struct.pack("HHHH", rows, cols, 0, 0)
        try:
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, packed)
        except OSError:
            pass

    def resize(self, cols, rows):
        """Redimensionne le PTY ; l'enfant reçoit SIGWINCH."""
        with self._lock:
            self.emulator.resize(cols, rows)
        self._set_winsize(cols, rows)
        try:
            os.kill(self.proc.pid, signal.SIGWINCH)
        except OSError:
            pass

    def _group_alive(self):
        """Vrai tant qu'un processus du groupe de l'agent existe encore."""
        try:
            os.killpg(self.proc.pid, 0)
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def _signal_group(self, sig):
        try:
            os.killpg(self.proc.pid, sig)
        except OSError:
            pass

    def _escalate(self):
        """SIGHUP déjà envoyé : SIGTERM puis SIGKILL si le groupe résiste."""
        for sig, grace in ((None, KILL_GRACE_HUP),
                           (signal.SIGTERM, KILL_GRACE_TERM),
                           (signal.SIGKILL, KILL_GRACE_KILL)):
            if sig is not None:
                self._signal_group(sig)
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                if not self._group_alive():
                    return
                time.sleep(0.02)

    def wait_stopped(self, timeout=None):
        """Attend la fin de l'escalade d'arrêt (bornée par `timeout`)."""
        t = getattr(self, "_reaper", None)
        if t is not None:
            t.join(timeout)

    def kill(self):
        """Termine l'agent : SIGHUP au groupe de processus, comme une
        fermeture de tty, puis SIGTERM et SIGKILL s'il résiste.

        Le groupe est visé en entier : un processus qui ignore SIGHUP, ou
        un fils resté après la mort du shell, ne survit plus. L'escalade
        tourne dans un thread à part pour ne pas bloquer l'interface.

        Le maître n'est pas fermé ici : le thread lecteur le fait en
        sortant, après un join bref — sinon un select résiduel sur le fd
        (peut-être réutilisé par la session suivante) volerait les
        données du nouvel agent.
        """
        self.killed = True
        if self._group_alive():
            self._signal_group(signal.SIGHUP)
            self._reaper = threading.Thread(target=self._escalate, daemon=True)
            self._reaper.start()
        self._stop.set()
        self._reader.join(timeout=2.0)
        self._close_master()

    # -- état pour l'interface ------------------------------------------------------

    def is_running(self):
        return self.state == "running"

    def _cpu_ticks(self):
        """Jiffies CPU du processus et de ses descendants vivants.

        Somme de utime+stime+cutime+cstime du fils direct et de
        utime+stime des processus dont le père est ce fils : une
        commande lancée par le shell se voit ainsi même si elle
        s'exécute silencieusement.
        """
        def jiffies(pid, with_children):
            try:
                with open("/proc/%d/stat" % pid) as f:
                    # comm peut contenir des espaces : couper après « ) »
                    rest = f.read().rpartition(")")[2].split()
                fields = (11, 12, 13, 14) if with_children else (11, 12)
                return sum(int(rest[i]) for i in fields)
            except (OSError, ValueError, IndexError):
                return 0
        total = jiffies(self.proc.pid, True)
        try:
            for name in os.listdir("/proc"):
                if not name.isdigit():
                    continue
                try:
                    with open("/proc/%s/stat" % name) as f:
                        data = f.read()
                    rest = data.rpartition(")")[2].split()
                    if int(rest[1]) == self.proc.pid:
                        total += jiffies(int(name), False)
                except (OSError, ValueError, IndexError):
                    continue
        except OSError:
            pass
        return total

    def is_busy(self):
        """Vrai si l'agent semble travailler.

        Occupé si une sortie du PTY date de moins de QUIET_DELAY, ou si
        la consommation CPU du processus (échantillonnée toutes les
        CPU_SAMPLE secondes) progresse.
        """
        if not self.is_running():
            return False
        now = time.monotonic()
        if now - self.last_output < QUIET_DELAY:
            return True
        if now - self._cpu_at >= CPU_SAMPLE:
            self._cpu_at = now
            ticks = self._cpu_ticks()
            if self._cpu_prev is not None:
                self._cpu_busy = ticks > self._cpu_prev
            self._cpu_prev = ticks
        return self._cpu_busy

    @contextmanager
    def view(self):
        """Accès verrouillé à l'émulateur, pour lire l'écran ou encoder."""
        with self._lock:
            yield self.emulator

    def has_output(self):
        """Vrai si l'émulateur a reçu du contenu depuis le dernier appel."""
        with self._lock:
            dirty = self.emulator.dirty
            self.emulator.dirty = False
            return dirty


def default_shell_command():
    shell = os.environ.get("SHELL") or "/bin/bash"
    return shell + " --login"
