#!/usr/bin/env python3
"""Tests de ci_shards : répartition LPT, garde des documents, skip.

Les chemins de documents sont construits en morceaux : ce fichier est
scanné par le garde des documents, hors exclusion il polluerait l'inventaire.
"""
import json
import subprocess
from unittest import mock
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_shards

EXT = chr(46) + "md"


def doc(*parts):
    return "/".join(parts) + EXT


FOO = doc("docs", "FOO")
BAR = doc("docs", "BAR")
BAZ = doc("docs", "BAZ")
NOPE = doc("docs", "NOPE")


class AssignSuitesTest(unittest.TestCase):
    def test_lpt_deterministic(self):
        weights = {"a.py": 10, "b.py": 9, "c.py": 8, "d.py": 7, "e.py": 6}
        parts = ci_shards.assign_suites(list(weights), weights, shard_count=2)
        self.assertEqual(parts, [["a.py", "d.py", "e.py"], ["b.py", "c.py"]])

    def test_tie_breaker_by_name(self):
        weights = {"z.py": 5, "y.py": 5, "x.py": 5}
        parts = ci_shards.assign_suites(list(weights), weights, shard_count=2)
        self.assertEqual(parts, [["x.py", "z.py"], ["y.py"]])

    def test_unknown_suite_gets_median_and_is_assigned(self):
        weights = {"a.py": 2, "b.py": 4, "c.py": 9}
        self.assertEqual(ci_shards.weight_of("inconnue.py", weights), 4.0)
        parts = ci_shards.assign_suites(["a.py", "inconnue.py"], weights, shard_count=2)
        flat = [name for part in parts for name in part]
        self.assertEqual(sorted(flat), ["a.py", "inconnue.py"])

    def test_fewer_suites_than_shards_reduces_parts(self):
        parts = ci_shards.assign_suites(["a.py", "b.py"], {"a.py": 1, "b.py": 1}, shard_count=4)
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(parts))

    def test_own_suite_has_median_weight(self):
        self.assertEqual(ci_shards.weight_of("test_ci_shards.py"), ci_shards.median_weight())


class VerifyPartitionTest(unittest.TestCase):
    def test_missing_suite_fails(self):
        with self.assertRaises(ci_shards.PartitionError):
            ci_shards.verify_partition(["a.py", "b.py", "c.py"], [["a.py"], ["b.py"]])

    def test_duplicated_suite_fails(self):
        with self.assertRaises(ci_shards.PartitionError):
            ci_shards.verify_partition(["a.py", "b.py", "c.py"], [["a.py", "b.py"], ["b.py", "c.py"]])

    def test_unknown_assigned_suite_fails(self):
        with self.assertRaises(ci_shards.PartitionError):
            ci_shards.verify_partition(["a.py", "b.py"], [["a.py", "b.py", "fantome.py"]])

    def test_empty_part_fails(self):
        with self.assertRaises(ci_shards.PartitionError):
            ci_shards.verify_partition(["a.py", "b.py"], [["a.py", "b.py"], []])

    def test_valid_partition_passes(self):
        ci_shards.verify_partition(["a.py", "b.py"], [["b.py"], ["a.py"]])


class DecideSkipTest(unittest.TestCase):
    declared = {FOO}

    def test_read_doc_never_skips(self):
        self.assertFalse(ci_shards.decide_skip([FOO], guard_ok=True, declared=self.declared))

    def test_unread_doc_skips(self):
        self.assertTrue(ci_shards.decide_skip([BAR], guard_ok=True, declared=self.declared))

    def test_non_doc_file_never_skips(self):
        self.assertFalse(ci_shards.decide_skip([BAR, "scripts/x.sh"], guard_ok=True, declared=self.declared))

    def test_guard_disagreement_never_skips(self):
        self.assertFalse(ci_shards.decide_skip([BAR], guard_ok=False, declared=self.declared))

    def test_unreadable_or_empty_diff_never_skips(self):
        self.assertFalse(ci_shards.decide_skip(None, guard_ok=True, declared=self.declared))
        self.assertFalse(ci_shards.decide_skip([], guard_ok=True, declared=self.declared))


class ScanAndGuardTest(unittest.TestCase):
    def make_root(self, root):
        (root / "docs").mkdir(parents=True)
        for name in (FOO, BAR, BAZ):
            (root / name).write_text("contenu\n")
        tests = root / "tests"
        tests.mkdir()
        (tests / "test_fake.sh").write_text(
            '# commentaire : ' + BAR + ' ignore\n'
            'grep -q motif "${ROOT}/' + FOO + '"\n'
            'cat ' + BAZ.rsplit("/", 1)[-1] + '\n'
            'cat ' + NOPE + '\n'
        )
        (tests / "ci_shards.py").write_text('# x\nDOC = "' + BAR + '"\n')
        (tests / "test_ci_shards.py").write_text('# x\nDOC = "' + BAR + '"\n')
        cache = tests / "__pycache__"
        cache.mkdir()
        (cache / "mod.py").write_text('DOC = "' + BAR + '"\n')

    def test_scan_resolves_and_ignores_comments_and_excluded_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_root(root)
            scanned = ci_shards.scan_read_docs(root)
            self.assertEqual(scanned, {FOO, BAZ, NOPE})

    def test_guard_detects_wrong_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_root(root)
            ok = ci_shards.guard_diff(root, declared={FOO, BAZ, NOPE})
            self.assertTrue(ok["ok"])
            missing = ci_shards.guard_diff(root, declared={FOO})
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["missing"], {BAZ, NOPE})
            extra = ci_shards.guard_diff(root, declared={FOO, BAZ, NOPE, doc("docs", "EXTRA")})
            self.assertFalse(extra["ok"])
            self.assertEqual(extra["extra"], {doc("docs", "EXTRA")})


class PlanTest(unittest.TestCase):
    def test_build_plan_skip_and_matrix(self):
        weights = {"a.py": 3, "b.py": 1}
        plan = ci_shards.build_plan(["a.py", "b.py"], [BAR], guard_ok=True, weights=weights, declared={FOO})
        self.assertTrue(plan["skip"])
        self.assertEqual(plan["matrix"], {"include": []})
        plan = ci_shards.build_plan(["a.py", "b.py"], [FOO], guard_ok=True, weights=weights, declared={FOO})
        self.assertFalse(plan["skip"])
        self.assertEqual(plan["matrix"]["include"][0]["shard"], 0)
        joined = ",".join(e["suites"] for e in plan["matrix"]["include"])
        self.assertEqual(sorted(joined.split(",")), ["a.py", "b.py"])

    def test_build_plan_rejects_incomplete_assignment(self):
        # Une omission dans l'assignation doit faire échouer le plan (fail-closed).
        with mock.patch.object(ci_shards, "assign_suites", return_value=[["a.py"]]):
            with self.assertRaises(ci_shards.PartitionError):
                ci_shards.build_plan(["a.py", "b.py"], [FOO], guard_ok=True, declared={FOO})

    def test_read_changed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "absent.txt"
            self.assertIsNone(ci_shards.read_changed_file(missing))
            empty = Path(tmp) / "vide.txt"
            empty.write_text("")
            self.assertEqual(ci_shards.read_changed_file(empty), [])
            some = Path(tmp) / "liste.txt"
            some.write_text(BAR + "\n\n" + BAZ + "\n")
            self.assertEqual(ci_shards.read_changed_file(some), [BAR, BAZ])


class CliTest(unittest.TestCase):
    MODULE = str(Path(__file__).resolve().with_name("ci_shards.py"))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, self.MODULE, *args],
                              capture_output=True, text=True, timeout=60)

    def test_docs_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ScanAndGuardTest().make_root(root)
            proc = self.run_cli("docs", "--root", str(root))
            # La garde réelle doit être atteinte : code 1 et écart affiché,
            # jamais l'erreur 2 d'argparse (« unrecognized arguments »).
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            self.assertIn("non déclaré", proc.stdout)
            self.assertIn(BAZ, proc.stdout)

    def test_verify_cli_with_partition_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            suites = root / "suites.txt"
            suites.write_text("a.py\nb.py\n")
            partition = root / "partition.json"
            partition.write_text(json.dumps({"include": [{"shard": 0, "suites": "a.py,b.py"}]}))
            proc = self.run_cli("verify", "--root", str(root), "--suites-file", str(suites),
                                "--partition-file", str(partition))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            partition.write_text(json.dumps([["a.py"]]))
            proc = self.run_cli("verify", "--root", str(root), "--suites-file", str(suites),
                                "--partition-file", str(partition))
            self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
