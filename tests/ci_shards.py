#!/usr/bin/env python3
"""Répartir les suites de CI en parts équilibrées (LPT déterministe).

Poids mesurés le 2027-01-01 : suites exécutées dans le bac par lots via
tests/run-isolated.py sur une copie jetable (results.json par lot), durées
ramenées à l'échelle du run GitHub 52068810977 (somme des suites ≈ 600 s,
facteur 0,2537 pour les suites hors horodatages GitHub). Les sept suites
horodatées dans le log GitHub gardent leur durée GitHub. Deux suites ont
atteint le timeout local de 180 s (test_accounts_safety.py,
test_maintenance_recovery.py) : leur poids plafonné est surestimé.

Une suite inconnue reçoit la médiane des poids connus.
"""
import argparse
import json
import re
import statistics
import subprocess
import sys
from pathlib import Path

SHARD_COUNT = 4

WEIGHTS = {
    'test_account_paths.py': 9.46,
    'test_accounts_safety.py': 45.66,
    'test_admin_password_start.sh': 0.01,
    'test_backup_publication.py': 11.64,
    'test_backup_retention.sh': 0.54,
    'test_backup_world_loss.sh': 34.83,
    'test_bot_action_queue.py': 0.99,
    'test_bot_cancel_cleanup.py': 1.17,
    'test_bot_delivery.py': 0.48,
    'test_bot_ini.py': 0.23,
    'test_bot_missing_metrics.py': 0.11,
    'test_bot_modcheck.py': 0.6,
    'test_bot_queue_order.py': 0.11,
    'test_c10_bot_timeout.py': 1.91,
    'test_c11_install.sh': 0.32,
    'test_c12_ufw.sh': 0.01,
    'test_c13_watchdog.sh': 1.27,
    'test_c14_jdk_matrix.sh': 0.72,
    'test_c15_root_boundary.sh': 0.11,
    'test_c16_backup_security.sh': 24.1,
    'test_c17_split_users.sh': 0.25,
    'test_c1_world_lock.sh': 4.61,
    'test_c2_data_backup.sh': 29.03,
    'test_c3_restore_character.sh': 1.04,
    'test_c4_purge.sh': 21.9,
    'test_c5_whitelist.sh': 6.38,
    'test_c6_full_backup.sh': 5.56,
    'test_c7_restore_staging.sh': 5.81,
    'test_c8_reset.sh': 0.71,
    'test_c9_maintenance.sh': 0.62,
    'test_capture_logs.py': 1.14,
    'test_character_data_safety.py': 4.52,
    'test_character_native_preflight.py': 0.11,
    'test_character_paths.py': 4.25,
    'test_ci_shards.py': 0.72,
    'test_console_identity.py': 0.6,
    'test_discord_setup.sh': 0.43,
    'test_enforce_closed_paths.py': 7.74,
    'test_failed_service_restart.py': 16.86,
    'test_full_restore_preflight.py': 2.2,
    'test_heap_restart_deadline.py': 2.69,
    'test_heapdump_retention.sh': 0.03,
    'test_install_existing.sh': 0.08,
    'test_install_guards.py': 0.12,
    'test_install_manager.sh': 9.4,
    'test_install_prerequisites.sh': 0.12,
    'test_install_staging.sh': 0.06,
    'test_jvm_memory_budget.py': 0.11,
    'test_maintenance_recovery.py': 45.66,
    'test_memory_budget.sh': 1.28,
    'test_memory_monitoring.py': 0.2,
    'test_modcheck_response.py': 0.51,
    'test_modcheck_world_lock.sh': 1.0,
    'test_monitoring_gc_fps.py': 0.23,
    'test_monitoring_render.py': 0.09,
    'test_native_configuration.py': 11.79,
    'test_native_handoff_configuration.py': 6.23,
    'test_native_startup_unit.py': 12.0,
    'test_native_stop_compatibility.py': 20.0,
    'test_notify_server_ready.py': 10.58,
    'test_private_state_test_isolation.py': 0.26,
    'test_reset_generator_proc.py': 0.14,
    'test_reset_stopped_admission.py': 48.0,
    'test_reset_wipe_safety.py': 25.94,
    'test_restore_exact.py': 0.96,
    'test_restore_zone.py': 1.18,
    'test_restore_zone_zip.py': 0.23,
    'test_runner_isolation.py': 0.41,
    'test_scope_compatibility.py': 0.28,
    'test_sec_markdown.py': 0.12,
    'test_sec_openfalse.sh': 2.18,
    'test_sec_private_creation.py': 0.7,
    'test_sec_privatestate.sh': 0.24,
    'test_sec_serverctl.sh': 0.58,
    'test_sec_steamlogin.sh': 23.0,
    'test_server_action_queue.py': 20.08,
    'test_server_readiness.py': 5.16,
    'test_server_status.py': 1.44,
    'test_shared_budget_routing.sh': 0.23,
    'test_shared_memory_budget.py': 0.2,
    'test_shared_writing_budget.py': 26.0,
    'test_sheet_versionning.py': 21.7,
    'test_silent_start.py': 7.88,
    'test_snapshot_consistency.py': 0.07,
    'test_ssh_authority_metadata.py': 0.03,
    'test_ssh_listener_authority.py': 0.03,
    'test_ssh_socket_activation.py': 0.03,
    'test_ssh_socket_supervisor.py': 0.05,
    'test_stallwatch.py': 1.89,
    'test_terrain_tiles.py': 0.09,
    'test_watchdog_recovery.py': 15.0,
    'test_whitelist_console.py': 5.88,
    'test_world_data_safety.py': 0.11,
    'test_world_mods.py': 0.06,
    'test_world_transaction.py': 0.06,
    'test_writing_apply_safety.py': 0.08,
    'test_writing_java_validator.py': 0.63,
    'test_writing_reader_agent.py': 0.03,
    'test_writing_restart_cleanup.py': 12.0,
    'test_writing_start_admission.py': 7.37,
    'test_writing_text_only.py': 0.09,
}

# Documents lus par les tests, hors ci_shards.py et test_ci_shards.py
# (exclus du scan). Le garde compare cet inventaire au scan de tests/.
READ_DOCS = {
    "docs/TROUBLESHOOTING.md",
    "docs/WHAT_IS_INSTALLED.md",
}

SCAN_EXCLUDED = {"ci_shards.py", "test_ci_shards.py"}
TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.md")


class PartitionError(ValueError):
    pass


def _weights_or_default(weights):
    return WEIGHTS if weights is None else weights


def median_weight(weights=None):
    return float(statistics.median(_weights_or_default(weights).values()))


def weight_of(name, weights=None):
    weights = _weights_or_default(weights)
    return float(weights.get(name, median_weight(weights)))


def assign_suites(suites, weights=None, shard_count=SHARD_COUNT):
    suites = list(suites)
    if not suites:
        return []
    count = max(1, min(shard_count, len(suites)))
    parts = [[] for _ in range(count)]
    totals = [0.0] * count
    for name in sorted(suites, key=lambda n: (-weight_of(n, weights), n)):
        index = min(range(count), key=lambda i: (totals[i], i))
        parts[index].append(name)
        totals[index] += weight_of(name, weights)
    return parts


def verify_partition(discovered, partition):
    discovered = list(discovered)
    flat = [name for part in partition for name in part]
    seen = set()
    for name in flat:
        if name in seen:
            raise PartitionError(f"suite en double dans la répartition : {name}")
        seen.add(name)
    missing = [name for name in discovered if name not in seen]
    if missing:
        raise PartitionError(f"suites découvertes absentes de la répartition : {missing}")
    extra = [name for name in flat if name not in set(discovered)]
    if extra:
        raise PartitionError(f"suites assignées non découvertes : {extra}")
    if any(not part for part in partition):
        raise PartitionError("part vide dans la répartition")
    if not partition:
        raise PartitionError("répartition vide")


def _git_ls_files(root, pathspec=None):
    command = ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    if pathspec:
        command.append(pathspec)
    output = subprocess.check_output(command, stderr=subprocess.DEVNULL)
    return [name for name in output.decode().split("\0") if name]


def discover_suites(root):
    names = []
    for name in _git_ls_files(root):
        path = Path(name)
        if path.parent == Path("tests") and path.name.startswith("test_") and path.suffix in {".py", ".sh"}:
            names.append(path.name)
    return sorted(names)


def _repo_md_files(root):
    try:
        names = _git_ls_files(root, "*.md")
    except Exception:
        names = []
    if names:
        return sorted(names)
    found = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        found.append(relative.as_posix())
    return found


def _resolve_token(token, md_files):
    candidate = token.lstrip("/")
    if candidate in md_files:
        return candidate
    suffix = [name for name in md_files if candidate.endswith("/" + name)]
    if len(suffix) == 1:
        return suffix[0]
    basename = candidate.rsplit("/", 1)[-1]
    matches = [name for name in md_files if name.rsplit("/", 1)[-1] == basename]
    if len(matches) == 1:
        return matches[0]
    return candidate


def scan_read_docs(root):
    root = Path(root)
    md_files = _repo_md_files(root)
    scanned = set()
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return scanned
    for path in sorted(tests_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.name in SCAN_EXCLUDED:
            continue
        text = path.read_text(errors="replace")
        for line in text.splitlines():
            if line.strip().startswith("#"):
                continue
            for match in TOKEN_RE.finditer(line):
                scanned.add(_resolve_token(match.group(0), md_files))
    return scanned


def guard_diff(root, declared=None):
    declared = set(READ_DOCS if declared is None else declared)
    scanned = scan_read_docs(root)
    missing = scanned - declared
    extra = declared - scanned
    return {"ok": not missing and not extra, "scanned": scanned, "declared": declared,
            "missing": missing, "extra": extra}


def decide_skip(changed_files, guard_ok=True, declared=None):
    if changed_files is None or not changed_files or not guard_ok:
        return False
    declared = READ_DOCS if declared is None else declared
    if any(not name.endswith(".md") for name in changed_files):
        return False
    return not any(name in declared for name in changed_files)


def build_plan(discovered, changed_files, guard_ok=True, weights=None, shard_count=SHARD_COUNT, declared=None):
    skip = decide_skip(changed_files, guard_ok, declared=declared)
    if skip:
        return {"skip": True, "matrix": {"include": []}}
    parts = assign_suites(discovered, weights, shard_count)
    verify_partition(discovered, parts)
    include = [{"shard": i, "suites": ",".join(part)} for i, part in enumerate(parts)]
    return {"skip": False, "matrix": {"include": include}}


def read_changed_file(path):
    try:
        text = Path(path).read_text()
    except (OSError, TypeError, ValueError):
        return None
    return [line.strip() for line in text.splitlines() if line.strip()]


def _read_suites_file(path):
    return [line.strip() for line in Path(path).read_text().splitlines() if line.strip()]


def _load_partition_file(path):
    data = json.loads(Path(path).read_text())
    if isinstance(data, dict):
        return [(entry.get("suites") or "").split(",") if entry.get("suites") else []
                for entry in data.get("include", [])]
    return [[str(name) for name in part] for part in data]


def _default_root():
    return Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=None, help="racine du dépôt")
    sub = parser.add_subparsers(dest="mode", required=True)

    plan_parser = sub.add_parser("plan", help="écrire skip/matrix pour $GITHUB_OUTPUT")
    plan_parser.add_argument("--changed-file", type=Path, default=None)
    plan_parser.add_argument("--suites-file", type=Path, default=None)
    plan_parser.add_argument("--root", type=Path, default=None)
    plan_parser.add_argument("--shards", type=int, default=SHARD_COUNT)

    verify_parser = sub.add_parser("verify", help="vérifier une répartition")
    verify_parser.add_argument("--partition-file", type=Path, required=True)
    verify_parser.add_argument("--suites-file", type=Path, default=None)
    verify_parser.add_argument("--root", type=Path, default=None)

    docs_parser = sub.add_parser("docs", help="comparer l'inventaire des documents lus au scan")
    docs_parser.add_argument("--root", type=Path, default=None)

    args = parser.parse_args(argv)
    root = Path(args.root) if getattr(args, "root", None) else _default_root()

    if args.mode == "docs":
        result = guard_diff(root)
        for name in sorted(result["missing"]):
            print(f"lu par un test mais non déclaré : {name}")
        for name in sorted(result["extra"]):
            print(f"déclaré mais non lu par un test : {name}")
        if not result["ok"]:
            return 1
        print(f"inventaire des documents lus : accord ({len(result['declared'])} documents)")
        return 0

    if args.mode == "plan":
        changed = read_changed_file(args.changed_file) if args.changed_file else None
        guard = guard_diff(root)
        if not guard["ok"]:
            print("garde des documents en désaccord : skip désactivé, tout est lancé",
                  file=sys.stderr)
        try:
            discovered = _read_suites_file(args.suites_file) if args.suites_file else discover_suites(root)
        except Exception as error:
            print(f"découverte des suites impossible : {error}", file=sys.stderr)
            return 1
        plan = build_plan(discovered, changed, guard_ok=guard["ok"], shard_count=args.shards)
        print(f"skip={'true' if plan['skip'] else 'false'}")
        print("matrix=" + json.dumps(plan["matrix"], separators=(",", ":")))
        return 0

    if args.mode == "verify":
        try:
            discovered = _read_suites_file(args.suites_file) if args.suites_file else discover_suites(root)
            partition = _load_partition_file(args.partition_file)
            verify_partition(discovered, partition)
        except Exception as error:
            print(f"répartition refusée : {error}", file=sys.stderr)
            return 1
        print(f"répartition valide : {len(discovered)} suites en {len(partition)} parts")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
