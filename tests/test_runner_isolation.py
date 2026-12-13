"""Exercise the runner's child environment before permitting any lock acquisition."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]

NOEXEC_PROBE = r'''
import json
import os
import stat
import subprocess
from pathlib import Path

def run_script(directory):
    script = directory / 'pz-noexec-probe.sh'
    script.write_text('#!/bin/sh\necho probe-ok\n')
    script.chmod(0o755)
    result = subprocess.run([str(script)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'probe-ok' in result.stdout

run_script(Path(os.environ['PZ_TEST_ROOT']))
tmpdir = Path(os.environ['TMPDIR']).resolve()
run_script(tmpdir)
assert not tmpdir.is_relative_to('/run'), f'TMPDIR sous /run : {tmpdir}'
assert tmpdir.stat().st_uid == 0, f'TMPDIR non root : {tmpdir}'
assert not tmpdir.stat().st_mode & stat.S_ISVTX, f'TMPDIR sticky : {tmpdir}'
Path(os.environ['FIXTURE_PROOF']).write_text(json.dumps({
    'tmpdir': str(tmpdir), 'uid': tmpdir.stat().st_uid,
    'sticky': bool(tmpdir.stat().st_mode & stat.S_ISVTX),
}))
'''

REFUSED_PROBE = r'''
import os
from pathlib import Path

Path(os.environ['FIXTURE_PROOF']).write_text('probe ran\n')
'''

PROBE = r'''
import json
import os
from pathlib import Path
import stat
import subprocess

base = Path(os.environ['TMPDIR']).resolve()
home = Path(os.environ['HOME']).resolve()
assert home != Path(os.environ['FIXTURE_CALLER_HOME']), 'HOME inherited from caller'
assert 'XDG_RUNTIME_DIR' in os.environ, 'private runtime missing'
runtime = Path(os.environ['XDG_RUNTIME_DIR']).resolve()
assert runtime != Path(os.environ['FIXTURE_CALLER_RUNTIME']), 'runtime inherited from caller'
assert home != runtime
for directory in (home, runtime):
    assert directory.is_relative_to(base), f'outside disposable tree: {directory}'
    assert directory.is_dir() and not directory.is_symlink()
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
for key in ('SSH_CLIENT', 'SSH_CONNECTION', 'SSH2_CLIENT', 'BASH_ENV', 'ENV'):
    assert key not in os.environ, f'caller startup environment inherited: {key}'

# All isolation assertions precede shell startup and any lock acquisition.
common = Path(__file__).resolve().parents[1] / 'data/scripts/lib/common.sh'
script = r"""
set -euo pipefail
source "$1"
world_path="$(world_lock_path)"
server_path="$(serverctl_lock_path)"
[[ "$world_path" == "$XDG_RUNTIME_DIR/pzmanager/world.lock" ]]
[[ "$server_path" == "$XDG_RUNTIME_DIR/pzmanager/serverctl.lock" ]]
acquire_world_lock
acquire_serverctl_lock_or_die
[[ "$world_path" -ef "/proc/self/fd/$PZ_WORLD_LOCK_FD" ]]
[[ "$server_path" -ef "/proc/self/fd/$SERVERCTL_LOCK_FD" ]]
bash -c '
    set -euo pipefail
    source "$1"
    acquire_world_lock
    acquire_serverctl_lock_or_die
    [[ "$PZ_WORLD_LOCK_DEPTH" == 2 ]]
    [[ "$SERVERCTL_LOCK_FILE" == "$XDG_RUNTIME_DIR/pzmanager/serverctl.lock" ]]
' inherited "$1"
"""
result = subprocess.run(['bash', '-c', script, 'probe', str(common)],
                        capture_output=True, text=True, timeout=10)
assert result.returncode == 0, result.stdout + result.stderr
for name in ('world.lock', 'serverctl.lock'):
    assert (runtime / 'pzmanager' / name).is_file()
Path(os.environ['FIXTURE_PROOF']).write_text(json.dumps({
    'home': str(home), 'runtime': str(runtime), 'base': str(base),
    'private_locks_and_inherited_fds': True,
}))
'''


class RunnerIsolation(unittest.TestCase):
    def test_children_have_private_home_runtime_and_no_ssh_startup(self):
        with tempfile.TemporaryDirectory(prefix='pz-runner-probe-') as temporary:
            base = Path(temporary)
            repository = base / 'mini-repository'
            tests = repository / 'tests'
            tests.mkdir(parents=True)
            shutil.copy2(ROOT / 'tests/run-isolated.py', tests / 'run-isolated.py')
            shutil.copytree(ROOT / 'data/scripts/lib', repository / 'data/scripts/lib')
            (tests / 'test_probe.py').write_text(textwrap.dedent(PROBE))
            subprocess.run(['git', 'init', '-q', str(repository)], check=True,
                           capture_output=True, text=True)
            home, runtime = base / 'caller-home', base / 'caller-runtime'
            home.mkdir(mode=0o700)
            runtime.mkdir(mode=0o700)
            (home / 'sentinel').write_text('preserve caller home\n')
            (runtime / 'sentinel').write_text('preserve caller runtime\n')
            startup = home / '.bashrc'
            startup.write_text('printf unsafe > ' + shlex.quote(str(home / 'sentinel')) + '\n')
            before = {path: path.read_bytes() for folder in (home, runtime)
                      for path in folder.iterdir()}
            proof = base / 'proof.json'
            results = base / 'results'
            env = dict(os.environ, HOME=str(home), XDG_RUNTIME_DIR=str(runtime),
                       SSH_CLIENT='fixture', SSH_CONNECTION='fixture', SSH2_CLIENT='fixture',
                       BASH_ENV=str(startup), ENV=str(startup),
                       FIXTURE_CALLER_HOME=str(home), FIXTURE_CALLER_RUNTIME=str(runtime),
                       FIXTURE_PROOF=str(proof))
            result = subprocess.run([sys.executable, str(tests / 'run-isolated.py'),
                                     '--results', str(results), '--only', 'test_probe.py'],
                                    env=env, capture_output=True, text=True, timeout=30)
            after = {path: path.read_bytes() for folder in (home, runtime)
                     for path in folder.iterdir()}
            self.assertEqual(before, after, 'caller home/runtime were modified')
            log_path = results / 'test_probe.py.log'
            log = log_path.read_text() if log_path.is_file() else ''
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr + log)
            evidence = json.loads(proof.read_text())
            self.assertTrue(evidence['private_locks_and_inherited_fds'])
            for key in ('home', 'runtime'):
                self.assertFalse(Path(evidence[key]).exists(), 'disposable tree was not removed')

    def _load_runner(self):
        spec = importlib.util.spec_from_file_location(
            'run_isolated_under_test', ROOT / 'tests/run-isolated.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _make_mini_repository(self, base, probe_name, probe_text):
        repository = base / 'mini-repository'
        tests = repository / 'tests'
        tests.mkdir(parents=True)
        shutil.copy2(ROOT / 'tests/run-isolated.py', tests / 'run-isolated.py')
        shutil.copytree(ROOT / 'data/scripts/lib', repository / 'data/scripts/lib')
        (tests / probe_name).write_text(textwrap.dedent(probe_text))
        subprocess.run(['git', 'init', '-q', str(repository)], check=True,
                       capture_output=True, text=True)
        return repository, tests

    def test_parent_validation_rejects_unsafe_parents(self):
        runner = self._load_runner()
        with tempfile.TemporaryDirectory(prefix='pz-parent-check-') as temporary:
            base = Path(temporary)
            sticky = base / 'sticky'
            sticky.mkdir()
            sticky.chmod(0o1755)
            group_writable = base / 'group-writable'
            group_writable.mkdir()
            group_writable.chmod(0o775)
            ancestor = base / 'ancestor'
            child = ancestor / 'child'
            child.mkdir(parents=True)
            ancestor.chmod(0o775)
            target = base / 'target'
            target.mkdir()
            (target / 'inside').mkdir()
            link = base / 'link'
            link.symlink_to(target, target_is_directory=True)
            a_file = base / 'file'
            a_file.write_text('not a directory\n')
            cases = {
                'sticky': sticky,
                'group-writable': group_writable,
                'writable-ancestor': child,
                'symlink': link,
                'symlink-component': link / 'inside',
                'absent': base / 'missing',
                'not-a-directory': a_file,
                'relative': Path('relative/parent'),
            }
            for name, path in cases.items():
                with self.subTest(name=name):
                    self.assertIsNotNone(
                        runner.unsafe_parent_reason(str(path), True),
                        f'parent accepted: {name}={path}')
            with self.subTest(name='non-root-owned'):
                if os.geteuid() != 0:
                    self.skipTest('NON VÉRIFIÉ : root requis pour chown vers 65533')
                foreign = base / 'foreign-owned'
                foreign.mkdir()
                foreign.chmod(0o755)
                try:
                    os.chown(foreign, 65533, -1)
                except PermissionError:
                    self.skipTest('NON VÉRIFIÉ : chown vers 65533 refusé')
                reason = runner.unsafe_parent_reason(str(foreign), True)
                self.assertIsNotNone(reason)
                self.assertIn('non root', reason)
                self.assertIn(str(foreign), reason)

    def test_parent_validation_rejects_noexec_when_available(self):
        runner = self._load_runner()
        candidates = ['/run']
        mounts = Path('/proc/mounts')
        if mounts.is_file():
            for line in mounts.read_text().splitlines():
                fields = line.split()
                if len(fields) > 3 and 'noexec' in fields[3].split(','):
                    candidates.append(fields[1].replace('\\040', ' '))
        rhada = Path('/run/rhada-bac')
        if rhada.is_dir():
            candidates.extend(str(path) for path in sorted(rhada.iterdir()))
        found = None
        for candidate in candidates:
            if Path(candidate).is_dir() and (
                    os.statvfs(candidate).f_flag & os.ST_NOEXEC):
                found = candidate
                break
        if found is None:
            self.skipTest('NON VÉRIFIÉ : aucun montage noexec disponible')
        reason = runner.unsafe_parent_reason(found, True)
        self.assertIsNotNone(reason)
        self.assertIn('noexec', reason)

    def test_parent_validation_accepts_safe_root_directory_when_available(self):
        if os.geteuid() != 0:
            self.skipTest('NON VÉRIFIÉ : root requis pour ce test')
        runner = self._load_runner()
        if not Path(runner.ROOT_PARENT).exists():
            self.skipTest('NON VÉRIFIÉ : ROOT_PARENT absent')
        reason = runner.unsafe_parent_reason(runner.ROOT_PARENT, True)
        self.assertIsNone(reason, f'ROOT_PARENT refusé : {reason}')

    def test_root_copy_runs_with_noexec_run_mount(self):
        if os.geteuid() != 0:
            self.skipTest('NON VÉRIFIÉ : root requis pour ce test')
        if shutil.which('unshare') is None:
            self.skipTest('NON VÉRIFIÉ : unshare absent')
        check = subprocess.run(
            ['unshare', '--mount', '--propagation', 'private', 'sh', '-c',
             'mount -o remount,bind,noexec /run && test -d /run'],
            capture_output=True, text=True, timeout=30)
        if check.returncode != 0:
            self.skipTest('NON VÉRIFIÉ : unshare/mount noexec indisponible : '
                          + (check.stdout + check.stderr).strip())
        with tempfile.TemporaryDirectory(prefix='pz-runner-noexec-') as temporary:
            base = Path(temporary)
            _repository, tests = self._make_mini_repository(
                base, 'test_noexec_probe.py', NOEXEC_PROBE)
            proof = base / 'proof.json'
            results = base / 'results'
            env = dict(os.environ, FIXTURE_PROOF=str(proof))
            result = subprocess.run(
                ['unshare', '--mount', '--propagation', 'private', 'sh', '-c',
                 'mount -o remount,bind,noexec /run && exec "$@"', 'sh',
                 sys.executable, str(tests / 'run-isolated.py'),
                 '--results', str(results), '--only', 'test_noexec_probe.py'],
                env=env, capture_output=True, text=True, timeout=60)
            log = ''
            log_path = results / 'test_noexec_probe.py.log'
            if log_path.is_file():
                log = log_path.read_text()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr + log)
            evidence = json.loads(proof.read_text())
            self.assertFalse(Path(evidence['tmpdir']).is_relative_to('/run'))
            self.assertEqual(evidence['uid'], 0)
            self.assertFalse(evidence['sticky'])
            self.assertFalse(Path(evidence['tmpdir']).exists(),
                             'disposable tree was not removed')

    def test_refused_root_parent_fails_before_any_copy(self):
        if os.geteuid() != 0:
            self.skipTest('NON VÉRIFIÉ : root requis pour ce test')
        with tempfile.TemporaryDirectory(prefix='pz-runner-refused-') as temporary:
            base = Path(temporary)
            refused = base / 'sticky-parent'
            refused.mkdir()
            refused.chmod(0o1755)
            _repository, tests = self._make_mini_repository(
                base, 'test_refused_probe.py', REFUSED_PROBE)
            runner_path = tests / 'run-isolated.py'
            text = runner_path.read_text()
            replaced = text.replace(
                "ROOT_PARENT = '/var/lib'", f'ROOT_PARENT = {str(refused)!r}')
            self.assertNotEqual(replaced, text, 'ROOT_PARENT not patched')
            runner_path.write_text(replaced)
            proof = base / 'proof.json'
            results = base / 'results'
            result = subprocess.run(
                [sys.executable, str(runner_path), '--results', str(results),
                 '--only', 'test_refused_probe.py'],
                env=dict(os.environ, FIXTURE_PROOF=str(proof)),
                capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('refusé', result.stderr)
            self.assertFalse(proof.exists(), 'probe suite was launched')
            self.assertEqual(list(refused.iterdir()), [], 'a copy was created in the refused parent')
            self.assertFalse((results / 'summary.json').exists())


if __name__ == '__main__':
    unittest.main()
