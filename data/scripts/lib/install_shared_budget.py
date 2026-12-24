"""Pose seulement la slice et ses drop-ins, avec écriture atomique."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

UNITS = ["zomboid.service", "zomboid_logger.service", "pz-discord-bot.service",
         "pz-backup.service", "pz-maintenance.service", "pz-modcheck.service",
         "pz-heapcheck.service", "pz-stallwatch.service", "pz-creation-date-init.service"]
GUARD = ("[Service]\nSlice=pz.slice\n"
         "ExecStartPre=/usr/bin/python3 %h/pzmanager/data/scripts/lib/shared_memory_budget.py check\n")
# Maintenance seule : un garde refusé ne doit pas annuler le redémarrage machine
# (référentiel §2). La ligne vide remet la liste ExecStopPost à zéro : le
# drop-in reste idempotent si l'unité de base porte déjà la ligne du modèle.
MAINTENANCE_REBOOT = ("ExecStopPost=\n"
                      "ExecStopPost=%h/pzmanager/data/scripts/lib/maintenance_reboot_guard.sh\n"
                      "TimeoutStopSec=35min\n")


def _existing(path):
    """Stat d'un fichier cible existant, ou None s'il est absent.

    Refuse un lien symbolique, un fichier non régulier ou un fichier d'un
    autre propriétaire : ces cas ne sont jamais écrasés par la pose.
    """
    if not path.exists() and not path.is_symlink():
        return None
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError(f"Fichier non régulier ou propriétaire inattendu : {path}")
    return info


def install(templates, unit_dir):
    # Refuser AVANT toute écriture, pas tenter de déplacer un processus vivant.
    for unit in [*UNITS, "zomboid.socket"]:
        result = subprocess.run(["systemctl", "--user", "show", unit, "-p", "ActiveState", "--value"],
                                capture_output=True, text=True, timeout=5, check=True)
        if result.stdout.strip() not in {"inactive", "failed"}:
            raise ValueError(f"Arrêter le service/socket avant pose du budget : {unit}")
    if not (unit_dir / "zomboid.service").is_file():
        raise ValueError("Unité jeu absente : effectuer d'abord le bootstrap serveur.")
    targets = {unit_dir / "pz.slice": (templates / "pz.slice").read_bytes()}
    for unit in UNITS:
        if (unit_dir / unit).exists():
            guard = GUARD + (MAINTENANCE_REBOOT if unit == "pz-maintenance.service" else "")
            targets[unit_dir / (unit + ".d") / "90-pz-shared-budget.conf"] = guard.encode()
    if (unit_dir / "zomboid.socket").exists():
        targets[unit_dir / "zomboid.socket.d" / "90-pz-shared-budget.conf"] = b"[Socket]\nSlice=pz.slice\n"
    # Valider chaque fichier cible avant la première écriture : aucun refus
    # pour cible invalide ne doit laisser une pose à moitié appliquée.
    # Le contrôle du répertoire parent, lui, reste dans la boucle d'écriture.
    existing = {path: _existing(path) for path in targets}
    for path, data in targets.items():
        if path.parent.is_symlink():
            raise ValueError("Répertoire drop-in symbolique refusé.")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
            tmp = Path(staged.name)
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
        try:
            info = existing[path]
            if info is not None and (info.st_uid, info.st_gid) != (os.getuid(), os.getgid()):
                os.chown(tmp, info.st_uid, info.st_gid)
            tmp.chmod(stat.S_IMODE(info.st_mode) if info is not None else 0o644)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        if os.getuid() == 0:
            raise ValueError("Exécuter comme manager PZ, pas root.")
        install(*(Path(arg) for arg in sys.argv[1:]))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Pose du budget PZ refusée : {error}", file=sys.stderr)
        sys.exit(1)
