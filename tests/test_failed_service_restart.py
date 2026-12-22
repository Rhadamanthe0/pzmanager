#!/usr/bin/env python3
"""Service « failed » : vrais pz.sh, dataBackup.sh et maintenance ; systemd simulé."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import test_maintenance_recovery as maintenance

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'data/scripts/lib'))
import service_process

# Un processus réel prend le nom du jeu, ou ses arguments Java.
GAME='''
import pathlib,sys,time
pathlib.Path('/proc/self/comm').write_text(sys.argv[1]);print('ready',flush=True);time.sleep(120)
'''


def spawn_game(case,name,*args):
    game=subprocess.Popen([sys.executable,'-c',GAME,name,*args],stdout=subprocess.PIPE,text=True)
    case.addCleanup(game.wait);case.addCleanup(game.kill);case.addCleanup(game.stdout.close)
    case.assertEqual(game.stdout.readline().strip(),'ready')
    return game


class FailedServiceRestart(unittest.TestCase):
    def setUp(self):
        self.case=maintenance.MaintenanceRecovery();self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.service=self.case.real_stop_backup_chain()
        (self.case.bin/'rsync').unlink()  # Vraie copie : la sauvegarde doit aboutir.
        self.backups=self.case.repo/'data/dataBackups'

    def set_state(self,**fields):
        self.service.write_text(json.dumps(dict(json.loads(self.service.read_text()),**fields)))

    def set_failed(self,**fields):
        self.set_state(**dict(dict(ActiveState='failed',SubState='failed',MainPID='0',ControlPID='0'),**fields))

    def restart(self,*args):
        return subprocess.run(['bash',str(self.case.repo/'data/scripts/core/pz.sh'),'restart','now',*args],
                              env=self.case.env,capture_output=True,text=True,timeout=30)

    def actions(self):
        return [e['action'] for e in self.case.recorded() if e['kind']=='service']

    def manifests(self):
        return [json.loads((path/'.pzm-snapshot.json').read_text())
                for path in self.backups.glob('backup_*') if (path/'db/servertest.db').is_file()]

    def assert_restarted(self,result,actions):
        output=result.stdout+result.stderr
        self.assertEqual(result.returncode,0,output)
        self.assertEqual(self.actions(),actions,output)
        self.assertEqual(json.loads(self.service.read_text())['ActiveState'],'active')
        manifests=self.manifests()
        self.assertEqual(len(manifests),1,output)
        # La copie précède le démarrage et ne se déclare pas cohérente.
        self.assertEqual(manifests[0]['after']['ActiveState'],'failed')
        self.assertEqual(manifests[0]['consistency'],'best-effort')

    def assert_refused(self,result,actions=()):
        output=result.stdout+result.stderr
        self.assertNotEqual(result.returncode,0,output)
        self.assertEqual(self.actions(),list(actions),output)
        self.assertEqual(self.manifests(),[],output)
        self.assertIn('État serveur non prouvé',output)

    def test_restart_after_stop_timeout_backs_up_then_starts(self):
        self.case.env['MAINT_TEST_STOP_STATE']='failed'
        result=self.restart()
        self.assert_restarted(result,['stop','start'])
        self.assertIn('arrêté en échec',self.case.messages())

    def test_restart_of_already_failed_service_starts(self):
        self.set_failed()
        self.assert_restarted(self.restart(),['start'])

    def test_maintenance_after_stop_timeout_restarts_service(self):
        self.case.env['MAINT_TEST_STOP_STATE']='failed'
        result=self.case.invoke('--no-reboot')
        self.assert_restarted(result,['stop','start'])
        self.assertEqual(self.case.state.read_text().strip(),'DONE')
        self.assertFalse(Path(str(self.case.state)+'.recovery_armed').exists())

    def test_maintenance_of_already_failed_service_restarts(self):
        self.set_failed()
        self.assert_restarted(self.case.invoke('--no-reboot'),['start'])

    def test_maintenance_rescue_starts_failed_service_after_error(self):
        self.set_failed();self.case.env['MAINT_TEST_STEAM_RC']='5'
        result=self.case.invoke('--no-reboot')
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.actions(),['start'],result.stdout+result.stderr)

    def test_remaining_game_process_blocks_both_paths(self):
        self.case.env['MAINT_TEST_STOP_STATE']='failed'
        for name,args in (('ProjectZomboid64',()),('java',('zombie.network.GameServer',))):
            for path in ('restart','maintenance'):
                with self.subTest(name=name,path=path):
                    game=spawn_game(self,name,*args)
                    try:
                        self.set_state(ActiveState='active',SubState='running',MainPID='1234',ControlPID='0')
                        self.case.events.write_text('')
                        self.case.state.unlink(missing_ok=True)
                        Path(str(self.case.state)+'.recovery_armed').unlink(missing_ok=True)
                        result=self.restart() if path=='restart' else self.case.invoke('--no-reboot')
                        self.assert_refused(result,['stop'])
                    finally:game.kill();game.wait()

    def test_stray_game_process_blocks_inactive_service(self):
        game=spawn_game(self,'ProjectZomboid64')
        try:
            self.set_state(ActiveState='inactive',SubState='dead',MainPID='0',ControlPID='0')
            self.assert_refused(self.restart(),[])
        finally:game.kill();game.wait()

    def test_failed_service_with_systemd_process_is_refused(self):
        for fields in (dict(MainPID='1234'),dict(ControlPID='999'),dict(LoadState='not-found')):
            with self.subTest(fields=fields):
                self.set_failed(**dict(dict(LoadState='loaded'),**fields));self.case.events.write_text('')
                self.assert_refused(self.restart())

    def test_populated_control_group_is_refused(self):
        # Un processus quelconque du service interdit aussi la relance.
        group=next(line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines() if line.startswith('0::'))
        self.set_failed(ControlGroup=group)
        self.assert_refused(self.restart())

    def test_pending_world_transaction_still_blocks_start(self):
        self.set_failed()
        staging=self.case.base/'staging';staging.mkdir()
        subprocess.run([sys.executable,str(self.case.repo/'data/scripts/lib/world_transaction.py'),'begin',
                        '--world',str(self.case.world),'--kind','fixture','--recovery',str(self.case.base/'recovery'),
                        '--after-tree',str(staging)],env=self.case.env,check=True,capture_output=True)
        result=self.restart()
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('unfinished',result.stdout+result.stderr)
        self.assertEqual(self.actions(),[],result.stdout+result.stderr)


class StoppedWithoutProcess(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);self.proc=self.root/'proc';self.proc.mkdir()
        self.group=self.root/'cg/app/zomboid.service';(self.group/'child').mkdir(parents=True)
        for path in (self.group,self.group/'child'):(path/'cgroup.procs').write_text('')
        self.state=dict(unit='zomboid.service',ok=True,LoadState='loaded',ActiveState='failed',
                        SubState='failed',MainPID='0',ControlPID='0',InvocationID='a'*32)
        self.now=dict(ActiveState='failed',MainPID='0',InvocationID='a'*32,ControlGroup='/app/zomboid.service')

    def verdict(self,state=None,**now):
        with patch.object(service_process,'properties',return_value=dict(self.now,**now)):
            return service_process.stopped_without_process(state or self.state,self.root/'cg',self.proc)

    def test_empty_or_removed_control_group_is_stopped(self):
        self.assertTrue(self.verdict())
        self.assertTrue(self.verdict(ControlGroup=''))
        self.assertTrue(self.verdict(ControlGroup='/app/absent.service'))

    def test_process_in_child_control_group_is_refused(self):
        (self.group/'child/cgroup.procs').write_text('42\n')
        self.assertFalse(self.verdict())

    def test_changed_or_invalid_observation_is_refused(self):
        for now in (dict(InvocationID='b'*32),dict(ActiveState='activating'),dict(MainPID='42'),
                    dict(ControlGroup='/'),dict(ControlGroup='/app/../x'),dict(ControlGroup='relatif')):
            with self.subTest(now=now):self.assertFalse(self.verdict(**now))
        self.assertFalse(self.verdict(dict(self.state,ok=False)))
        self.assertFalse(self.verdict(dict(self.state,ActiveState='deactivating')))

    def test_inactive_with_game_process_is_refused(self):
        inactive=dict(self.state,ActiveState='inactive',SubState='dead')
        proc=self.proc/'4242';proc.mkdir();(proc/'comm').write_text('ProjectZomboid64\n')
        self.assertFalse(service_process.stopped_without_process(inactive,self.root/'cg',self.proc))
        (proc/'comm').write_text('bash\n')
        self.assertTrue(service_process.stopped_without_process(inactive,self.root/'cg',self.proc))

    def test_unreadable_proof_is_refused(self):
        with patch.object(service_process,'properties',side_effect=ValueError('incomplet')):
            self.assertFalse(service_process.stopped_without_process(self.state,self.root/'cg',self.proc))
        (self.group/'cgroup.procs').unlink()
        self.assertFalse(self.verdict())


if __name__=='__main__':
    os.umask(0o077);unittest.main()
