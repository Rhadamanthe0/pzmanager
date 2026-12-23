#!/usr/bin/env python3
"""Real maintenance entrypoint/state/trap; package, game and reboot boundaries stubbed."""
from contextlib import closing
import json
import os
from pathlib import Path
import shlex
import sqlite3
import shutil
import subprocess
import tempfile
import unittest
from startup_bus_fixture import write_busctl

ROOT=Path(os.environ['PZ_TEST_ROOT'])
# Tient un verrou flock réel (argv 1) pendant argv 2 secondes, puis journalise
# sa libération dans le fichier d'événements (argv 3) avant de le relâcher.
HOLD_LOCK = '''
import fcntl,json,os,sys,time
fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600);fcntl.flock(fd,fcntl.LOCK_EX)
print('held',flush=True);time.sleep(float(sys.argv[2]))
with open(sys.argv[3],'a') as out:out.write(json.dumps(dict(kind='released',lock=os.path.basename(sys.argv[1])))+'\\n')
fcntl.flock(fd,fcntl.LOCK_UN)
'''

# Tue le processus principal : le plus haut de la chaîne contiguë d'ancêtres
# qui exécutent performFullMaintenance.sh (sous-shells).
CUT_MAINTENANCE = '''#!/usr/bin/env python3
import os,signal
pid,target=os.getppid(),None
while pid>1:
 if b'performFullMaintenance.sh' in open(f'/proc/{pid}/cmdline','rb').read():target=pid
 elif target:break
 pid=int(open(f'/proc/{pid}/stat').read().rsplit(') ',1)[1].split()[1])
os.kill(target,signal.SIGKILL)
'''


class MaintenanceRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='maintenance-recovery-',dir=ROOT.parent)
        self.base=Path(self.tmp.name);self.repo=self.base/'repository'
        shutil.copytree(ROOT/'data/scripts',self.repo/'data/scripts')
        self.runtime=self.base/'runtime';self.runtime.mkdir(mode=0o700)
        self.bin=self.base/'bin';self.bin.mkdir()
        write_busctl(self.bin,self.repo/'data/scripts/internal/startServer.sh','zomboid.service')
        self.game=self.base/'game';self.game.mkdir()
        self.java=self.base/'java';self.java.mkdir()
        self.world=self.base/'world';self.world.mkdir()
        # Double du contrôle budget piloté par MAINT_TEST_BUDGET_RC : 0 (défaut)
        # accepte, ≠0 refuse avec un message sur stderr. identity/inside
        # acceptent toujours : ils ne portent pas le verdict du plafond.
        # Hors double, le vrai shared_memory_budget.py refuse dans ce banc
        # (aucun processus dans pz.slice) : voir restore_real_budget().
        self.executable(self.repo/'data/scripts/lib/shared_memory_budget.py', '''#!/usr/bin/env python3
import os,sys
command=sys.argv[1] if len(sys.argv)>1 else ''
if command=='check' and os.environ.get('MAINT_TEST_BUDGET_CRASH')=='1':
 print('Traceback (most recent call last):',file=sys.stderr);sys.exit(2)
if command=='check' and os.environ.get('MAINT_TEST_BUDGET_RC','0')!='0':
 print('Budget partagé PZ refusé : double de banc (MAINT_TEST_BUDGET_RC).',file=sys.stderr);sys.exit(1)
sys.exit(0)
''')
        self.progress=self.runtime/'pzmanager/maintenance.in_progress';self.events=self.base/'events.jsonl'
        self.notes=self.base/'notifications'
        self.events.touch()
        self.executable(self.bin/'sudo', '''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
step=Path(os.environ['XDG_RUNTIME_DIR'])/'pzmanager/maintenance.in_progress'
with open(os.environ['MAINT_TEST_EVENTS'],'a') as out:
 out.write(json.dumps(dict(kind='sudo',args=sys.argv[1:],step=step.read_text().strip() if step.exists() else None))+'\\n')
sys.exit(int(os.environ.get('MAINT_TEST_REBOOT_RC','0')) if sys.argv[1:] and sys.argv[1]=='/sbin/reboot' else 0)
''')
        self.executable(self.repo/'data/scripts/core/pz.sh', '''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
step=Path(os.environ['XDG_RUNTIME_DIR'])/'pzmanager/maintenance.in_progress';events=Path(os.environ['MAINT_TEST_EVENTS'])
starts=sum(e['kind']=='pz' and e['args'][0]=='start' for e in map(json.loads,events.read_text().splitlines())) if events.exists() else 0
with events.open('a') as out:out.write(json.dumps(dict(kind='pz',args=sys.argv[1:],step=step.read_text().strip() if step.exists() else None))+'\\n')
rc=int(os.environ.get('MAINT_TEST_FIRST_START_RC','0')) if sys.argv[1]=='start' and starts==0 else 0
if rc==0 and not (sys.argv[1]=='stop' and os.environ.get('MAINT_TEST_FAKE_STOP_NO_STATE_CHANGE')=='1'):
 service=Path(os.environ['MAINT_TEST_SERVER_STATE']);data=json.loads(service.read_text())
 data.update(ActiveState='inactive' if sys.argv[1]=='stop' else 'active',SubState='dead' if sys.argv[1]=='stop' else 'running',MainPID='0' if sys.argv[1]=='stop' else '1234',ControlPID='0')
 service.write_text(json.dumps(data))
sys.exit(rc)
''')
        for relative in ('internal/linkJvm.sh','internal/configureJvm.sh','backup/fullBackup.sh'):
            self.executable(self.repo/'data/scripts'/relative,'#!/bin/bash\nexit 0\n')
        self.executable(self.bin/'steamcmd','#!/bin/bash\nexit "${MAINT_TEST_STEAM_RC:-0}"\n')
        self.executable(self.bin/'pgrep','#!/bin/bash\nexit "${MAINT_TEST_JVM_RC:-0}"\n')
        self.executable(self.bin/'systemctl', '''#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
if os.environ.get('MAINT_TEST_BUS_REFUSED')=='1':sys.exit(1)
path=Path(os.environ['MAINT_TEST_SERVER_STATE']) if os.environ.get('MAINT_TEST_SERVER_STATE') else None
state=json.loads(path.read_text()) if path else dict(LoadState='loaded',ActiveState='active' if os.environ.get('MAINT_TEST_ACTIVE','1')=='1' else 'inactive',SubState='running',MainPID='1234',ControlPID='0',InvocationID='0123456789abcdef0123456789abcdef',ControlGroup='')
args=sys.argv[1:]
if path and os.environ.get('MAINT_TEST_ACTIVATE_ON_SHOW')=='1' and 'show' in args and state['ActiveState']=='activating':
 count=path.with_suffix('.shows');n=int(count.read_text())+1 if count.exists() else 1;count.write_text(str(n))
 if n>1:
  state.update(ActiveState='active',SubState='running',MainPID='1234',ControlPID='0');path.write_text(json.dumps(state))
if 'is-active' in args:sys.exit(0 if state['ActiveState']=='active' else 3)
for action in ('stop','start'):
 if action in args:
  with open(os.environ['MAINT_TEST_EVENTS'],'a') as out:out.write(json.dumps(dict(kind='service',action=action))+'\\n')
  if action=='start' and os.environ.get('MAINT_TEST_REAL_START_RC'):sys.exit(int(os.environ['MAINT_TEST_REAL_START_RC']))
  state.update(ActiveState=os.environ.get('MAINT_TEST_STOP_STATE','inactive') if action=='stop' else 'active',MainPID='0' if action=='stop' else '1234',ControlPID=os.environ.get('MAINT_TEST_STOP_CONTROL_PID','0') if action=='stop' else '0',SubState='dead' if action=='stop' else 'running')
  path.write_text(json.dumps(state));sys.exit(0)
requested=[key for i,a in enumerate(args) if a=='-p' and i+1<len(args) for key in args[i+1].split(',')]
keys=('ActiveState','SubState','MainPID','ControlPID') if any(a.startswith('--property=') for a in args) else tuple(key for key in state if key in requested) if '--value' not in args and requested else tuple(state)
for key in keys:print(key+'='+str(state[key]))
''')
        # Game readiness/notifications are external service boundaries. The
        # production main, EXIT trap, filesystem state and all locks stay real.
        common=self.repo/'data/scripts/lib/common.sh'
        with common.open('a') as out:
            out.write('\nnotify() { printf "%s\\n" "$*" >> "$MAINT_TEST_NOTES"; }\nwait_for_server_ready() { if [[ "$0" == */core/pz.sh ]]; then return "${MAINT_TEST_STOP_READY_RC:-0}"; fi; return "${MAINT_TEST_READY_RC:-0}"; }\n')
        # /usr/lib/jvm est une frontière de ce banc de récupération.
        # Remapper son seul chemin OS dans SA copie du résolveur.
        matrix=self.repo/'data/scripts/lib/jdk_matrix.sh'
        os_path='JAVA_PATH="/usr/lib/jvm/java-${v}-openjdk-amd64"'
        self.assertIn(os_path,matrix.read_text())
        matrix.write_text(matrix.read_text().replace(os_path,'JAVA_PATH='+shlex.quote(str(self.java))))
        vals=dict(PZ_HOME=str(self.base),PZ_SOURCE_DIR=str(self.world),PZ_INSTALL_DIR=str(self.game),JAVA_PATH=str(self.java),STEAMCMD_PATH=str(self.bin/'steamcmd'),PZ_MAINT_SELF_UPDATE='0')
        (self.repo/'.env').write_text('\n'.join(k+'='+shlex.quote(v) for k,v in vals.items())+'\n')
        self.env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],XDG_RUNTIME_DIR=str(self.runtime),MAINT_TEST_EVENTS=str(self.events),MAINT_TEST_NOTES=str(self.notes),MAINT_TEST_BUDGET_RC='0')
        service=self.base/'service.json'
        service.write_text(json.dumps(dict(LoadState='loaded',ActiveState='active',SubState='running',MainPID='1234',ControlPID='0',InvocationID='0123456789abcdef0123456789abcdef',ControlGroup='')))
        self.env['MAINT_TEST_SERVER_STATE']=str(service)
    def tearDown(self):self.tmp.cleanup()
    def executable(self,path,text):path.write_text(text);path.chmod(0o700)
    def invoke(self,*args,timeout=20):
        return subprocess.run(['bash',str(self.repo/'data/scripts/admin/performFullMaintenance.sh'),'now',*args],env=self.env,capture_output=True,text=True,timeout=timeout)
    def recorded(self):return [json.loads(line) for line in self.events.read_text().splitlines()]
    def interrupted(self,step):
        # Fichier laissé par une maintenance coupée à cette étape.
        self.progress.parent.mkdir(mode=0o700,exist_ok=True);self.progress.write_text(step+'\n')
    def assert_failure_recovered(self,p,code,expected_starts,*,ready):
        # Référentiel §3 : le fichier reste tant que le démarrage n'est pas validé.
        self.assertEqual(p.returncode,code,p.stdout+p.stderr)
        self.assertEqual(self.progress.exists(),not ready,p.stdout+p.stderr)
        starts=[event for event in self.recorded() if event['kind']=='pz' and event['args'][0]=='start']
        self.assertEqual(len(starts),expected_starts,p.stdout+p.stderr)
        self.assertIn('Reprise après échec de la maintenance',starts[-1]['args'])
        self.assertIsNotNone(starts[-1]['step'])
        logs=list((self.repo/'logs/maintenance').glob('*.log'))
        self.assertEqual(len(logs),1,p.stdout+p.stderr)
        self.assertIn('ÉCHEC de la maintenance',logs[0].read_text())
    def messages(self):
        return self.notes.read_text() if self.notes.exists() else ''
    def real_stop_backup_chain(self):
        shutil.copy2(ROOT/'data/scripts/core/pz.sh',self.repo/'data/scripts/core/pz.sh')
        state=self.base/'service.json'
        state.write_text(json.dumps(dict(LoadState='loaded',ActiveState='active',SubState='running',MainPID='1234',ControlPID='0',InvocationID='0123456789abcdef0123456789abcdef',ControlGroup='')))
        self.env.update(MAINT_TEST_SERVER_STATE=str(state),PZ_BACKUP_CPU_SCOPED='1')
        self.executable(self.bin/'sleep','#!/bin/bash\nexit 0\n')
        self.executable(self.repo/'data/scripts/internal/sendCommand.sh','#!/bin/bash\necho "Players connected (0)"\n')
        self.executable(self.bin/'rsync','''#!/usr/bin/env python3
import json,os,sys
with open(os.environ['MAINT_TEST_EVENTS'],'a') as out:out.write(json.dumps(dict(kind='rsync',code=23))+'\\n')
sys.exit(23)
''')
        (self.world/'db').mkdir()
        with closing(sqlite3.connect(self.world/'db/servertest.db')) as db:
            db.execute('CREATE TABLE fixture(value TEXT)');db.commit()
        return state
    def test_backup_failure_after_real_stop_recovers(self):
        state=self.real_stop_backup_chain()
        p=self.invoke('--no-reboot')
        events=self.recorded()
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertTrue(any(e['kind']=='rsync' and e['code']==23 for e in events),p.stdout+p.stderr)
        self.assertEqual([e['action'] for e in events if e['kind']=='service'],['stop','start'],p.stdout+p.stderr)
        self.assertEqual(json.loads(state.read_text())['ActiveState'],'active')
        self.assertFalse(self.progress.exists())
        self.assertIn('prêt',self.messages())
    def test_bus_refusal_with_successful_rsync_never_reaches_system_phases(self):
        state=self.real_stop_backup_chain();self.env['MAINT_TEST_BUS_REFUSED']='1'
        (self.bin/'rsync').unlink()  # Genuine successful copy must not mask bus refusal.
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind']=='service'],p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind']=='sudo'],p.stdout+p.stderr)
        self.assertNotIn('Étape maintenance : SYSTEM',p.stdout)
        self.assertEqual(json.loads(state.read_text())['ActiveState'],'active')
        self.assertEqual(json.loads(state.read_text())['MainPID'],'1234')
    def test_zero_stop_status_without_stopped_proof_blocks_maintenance(self):
        self.env['MAINT_TEST_FAKE_STOP_NO_STATE_CHANGE']='1'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertNotIn('Étape maintenance : SYSTEM',p.stdout)
        self.assertFalse([e for e in self.recorded() if e['kind']=='sudo'],p.stdout+p.stderr)
        self.assertEqual([e['args'][0] for e in self.recorded() if e['kind']=='pz'],['stop'])
    def test_activation_is_waited_until_active_before_real_stop(self):
        state=self.real_stop_backup_chain();data=json.loads(state.read_text())
        data.update(ActiveState='activating',SubState='start-pre',MainPID='0',ControlPID='999')
        state.write_text(json.dumps(data));self.env['MAINT_TEST_ACTIVATE_ON_SHOW']='1'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)  # rsync23 after a real stop.
        self.assertGreater(int(state.with_suffix('.shows').read_text()),1)
        self.assertEqual([e['action'] for e in self.recorded() if e['kind']=='service'],['stop','start'])
        self.assertTrue(any(e['kind']=='rsync' for e in self.recorded()),p.stdout+p.stderr)
    def test_ambiguous_initial_states_never_stop_or_mutate(self):
        state=self.real_stop_backup_chain()
        original=json.loads(state.read_text())
        for active,main,control in [('failed','1234','0'),('deactivating','1234','999'),('active','0','0'),('active','1234','999')]:
            with self.subTest(active=active,main=main,control=control):
                self.progress.unlink(missing_ok=True)
                state.write_text(json.dumps(dict(original,ActiveState=active,MainPID=main,ControlPID=control)))
                self.events.write_text('')
                p=self.invoke('--no-reboot')
                self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertFalse([e for e in self.recorded() if e['kind'] in {'service','sudo','rsync'}],p.stdout+p.stderr)
                self.assertIn('État serveur non prouvé',p.stdout+p.stderr)
    def test_boot_stop_refusal_does_not_start_recovery(self):
        state=self.real_stop_backup_chain();self.env['MAINT_TEST_STOP_READY_RC']='1'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Arrêt annulé',p.stdout)
        self.assertFalse([e for e in self.recorded() if e['kind'] in {'service','rsync'}])
        self.assertEqual(json.loads(state.read_text())['ActiveState'],'active')
        self.assertNotIn('serveur a été redémarré',self.messages())
    def test_bus_refusal_does_not_start_recovery(self):
        self.real_stop_backup_chain();self.env['MAINT_TEST_BUS_REFUSED']='1'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind']=='service'])
        self.assertNotIn('serveur a été redémarré',self.messages())
    def test_ambiguous_post_stop_pid_blocks_recovery(self):
        state=self.real_stop_backup_chain();self.env['MAINT_TEST_STOP_CONTROL_PID']='999'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        events=self.recorded()
        self.assertFalse([e for e in events if e['kind']=='rsync'],p.stdout+p.stderr)
        self.assertIn('État serveur non prouvé',p.stdout+p.stderr)
        self.assertEqual([e['action'] for e in events if e['kind']=='service'],['stop'])
        self.assertEqual(json.loads(state.read_text())['ControlPID'],'999')
        self.assertIn('reprise refusée',self.messages())
    def test_interrupted_validated_recovery_resumes_then_disarms(self):
        self.interrupted('SELF')
        p=self.invoke('--no-reboot')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        calls=[e['args'][0] for e in self.recorded() if e['kind']=='pz']
        self.assertEqual(calls,['start','stop','start'])
        self.assertIn('Maintenance précédente interrompue (SELF) — serveur prêt',self.messages())
        self.assertFalse(self.progress.exists())
    def test_failed_rescue_start_never_claims_restarted(self):
        self.env.update(MAINT_TEST_REBOOT_RC='7',MAINT_TEST_FIRST_START_RC='7')
        p=self.invoke()
        self.assert_failure_recovered(p,7,1,ready=False)
        self.assertIn('échec',self.messages())
        self.assertNotIn('a été redémarré',self.messages())
        self.assertNotIn('serveur prêt',self.messages())
    def test_failed_rescue_readiness_never_claims_ready(self):
        self.env.update(MAINT_TEST_REBOOT_RC='7',MAINT_TEST_READY_RC='1')
        p=self.invoke()
        self.assert_failure_recovered(p,7,1,ready=False)
        self.assertIn('non vérifiée',self.messages())
        self.assertNotIn('a été redémarré',self.messages())
        self.assertNotIn('serveur prêt',self.messages())
    def test_interrupted_start_failure_stops_maintenance_honestly(self):
        self.interrupted('SELF')
        self.env['MAINT_TEST_FIRST_START_RC']='7'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.progress.read_text().strip(),'SELF')
        calls=[e for e in self.recorded() if e['kind']=='pz']
        self.assertEqual(len(calls),1,p.stdout+p.stderr)
        self.assertEqual(calls[0]['args'][0],'start')
        self.assertNotIn('serveur redémarré',self.messages())
        self.assertIn('échec',self.messages())
    def test_interrupted_ready_failure_stops_maintenance_honestly(self):
        self.interrupted('SELF')
        self.env['MAINT_TEST_READY_RC']='1'
        p=self.invoke('--no-reboot')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.progress.read_text().strip(),'SELF')
        self.assertIn('non vérifiée',self.messages())
        self.assertNotIn('serveur redémarré',self.messages())
    def test_pending_world_blocks_rescue_before_start(self):
        staging=self.base/'staging';staging.mkdir()
        record=subprocess.run(['python3',str(self.repo/'data/scripts/lib/world_transaction.py'),'begin','--world',str(self.world),'--kind','fixture','--recovery',str(self.base/'recovery'),'--after-tree',str(staging)],env=self.env,capture_output=True,text=True)
        self.assertEqual(record.returncode,0,record.stderr)
        self.env['MAINT_TEST_REBOOT_RC']='7'
        p=self.invoke()
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertNotIn('Étape maintenance : SYSTEM',p.stdout)
        # Le redémarrage forcé est tenté ; refusé, il ne débloque aucune reprise.
        self.assertEqual(self.reboots(),['STOP'],p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind']=='pz' and e['args'][0]=='start'],p.stdout+p.stderr)
        self.assertIn('unfinished',p.stdout+p.stderr)
        self.assertEqual(self.progress.read_text().strip(),'STOP')
    def test_reboot_refusal_recovers_then_removes_progress_file(self):
        self.env['MAINT_TEST_REBOOT_RC']='7'
        p=self.invoke()
        self.assert_failure_recovered(p,7,1,ready=True)
        reboot=[e for e in self.recorded() if e['kind']=='sudo' and e['args']==['/sbin/reboot']]
        self.assertEqual(len(reboot),1)
        self.assertEqual(reboot[0]['step'],'SELF')
    def test_accepted_reboot_disarms_after_command_without_rescue(self):
        p=self.invoke()
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        reboot=[e for e in self.recorded() if e['kind']=='sudo' and e['args']==['/sbin/reboot']]
        self.assertEqual(len(reboot),1)
        self.assertEqual(reboot[0]['step'],'SELF')
        self.assertFalse(self.progress.exists())
        self.assertFalse([e for e in self.recorded() if e['kind']=='pz' and e['args'][0]=='start'])
    def test_service_start_failure_recovers(self):
        self.env['MAINT_TEST_FIRST_START_RC']='9'
        p=self.invoke('--no-reboot')
        self.assert_failure_recovered(p,9,2,ready=True)
    def test_service_validation_failure_recovers(self):
        self.env['MAINT_TEST_READY_RC']='1'
        p=self.invoke('--no-reboot')
        self.assert_failure_recovered(p,1,2,ready=False)
    def real_final_readiness(self, fault=''):
        # Exercise the actual helper; only bus, journal, JVM and notify transports
        # are private doubles. Every test owns and removes its complete state.
        common=self.repo/'data/scripts/lib/common.sh'
        shutil.copy2(ROOT/'data/scripts/lib/common.sh',common)
        with common.open('a') as out:
            out.write('\nnotify() { printf "%s\\n" "$*" >> "$MAINT_TEST_NOTES"; }\n')
        self.env['MAINT_TEST_FINAL_FAULT']=fault
        bus=self.bin/'systemctl';source=bus.read_text()
        needle="if 'is-active' in args:sys.exit(0 if state['ActiveState']=='active' else 3)"
        replacement='''starts=Path(os.environ['MAINT_TEST_EVENTS']).read_text().count('"args": ["start"')
fault=os.environ.get('MAINT_TEST_FINAL_FAULT','')
marker=path.with_suffix('.ready-proof')
if starts==1:  # La faute touche seulement le premier démarrage demandé.
 if fault=='disappear-before-wait' and 'is-active' in args and state['ActiveState']=='active':
  state.update(ActiveState='inactive',SubState='dead',MainPID='0');path.write_text(json.dumps(state));sys.exit(0)
 if marker.exists() and 'InvocationID' in args:
  count=path.with_suffix('.proof-reads');n=int(count.read_text())+1 if count.exists() else 1;count.write_text(str(n))
  # First read is readiness's own revalidation; change only AFTER that proof.
  if n>1:
   if fault=='unknown-after-proof':sys.exit(1)
   if fault=='replace-after-proof':
    state['InvocationID']='fedcba9876543210fedcba9876543210';path.write_text(json.dumps(state))
   if fault=='disappear-after-proof':
    state.update(ActiveState='inactive',SubState='dead',MainPID='0');path.write_text(json.dumps(state))
if 'ActiveEnterTimestamp' in args:
 print('2026-10-25 00:00:00 UTC');sys.exit(0)
if 'is-active' in args:sys.exit(0 if state['ActiveState']=='active' else 3)'''
        self.assertIn(needle,source);bus.write_text(source.replace(needle,replacement))
        self.executable(self.bin/'journalctl','''#!/usr/bin/env python3
import os
from pathlib import Path
Path(os.environ['MAINT_TEST_SERVER_STATE']).with_suffix('.ready-proof').touch()
print('LOG  : General f:1> native game loop')
''')

    def test_real_readiness_jvm_loss_keeps_recovery(self):
        self.real_final_readiness()
        self.executable(self.bin/'pgrep','''#!/usr/bin/env python3
import os,sys
from pathlib import Path
sys.exit(1 if Path(os.environ['MAINT_TEST_SERVER_STATE']).with_suffix('.ready-proof').exists() else 0)
''')
        p=self.invoke('--no-reboot')
        self.assert_failure_recovered(p,1,2,ready=False)
        self.assertNotIn('serveur prêt',self.messages())

    def test_real_readiness_nominal_disarms(self):
        self.real_final_readiness()
        p=self.invoke('--no-reboot')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.progress.exists())

    def test_real_readiness_disappearance_before_wait_keeps_recovery(self):
        self.real_final_readiness('disappear-before-wait')
        p=self.invoke('--no-reboot')
        self.assert_failure_recovered(p,1,2,ready=True)
        # A new, genuinely ready recovery may succeed; main must still fail.
        self.assertEqual(json.loads(Path(self.env['MAINT_TEST_SERVER_STATE']).read_text())['ActiveState'],'active')

    def test_real_readiness_rejects_lost_final_proof(self):
        # Separate fixture per fault, including all counters and service state.
        for fault in ('unknown-after-proof','replace-after-proof','disappear-after-proof'):
            with self.subTest(fault=fault):
                case=MaintenanceRecovery();case.setUp()
                try:
                    case.real_final_readiness(fault)
                    p=case.invoke('--no-reboot')
                    case.assert_failure_recovered(p,1,2,ready=True)
                finally:case.tearDown()

    def test_real_recovery_disappearance_never_claims_ready(self):
        self.real_final_readiness('disappear-before-wait')
        self.env['MAINT_TEST_REBOOT_RC']='7'
        p=self.invoke()
        self.assert_failure_recovered(p,7,1,ready=False)
        self.assertNotIn('serveur prêt',self.messages())
        self.assertIn('non vérifiée',self.messages())

    def test_service_validated_start_disarms_without_rescue(self):
        p=self.invoke('--no-reboot')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.progress.exists())
        starts=[e for e in self.recorded() if e['kind']=='pz' and e['args'][0]=='start']
        self.assertEqual(len(starts),1)
        self.assertEqual(starts[0]['step'],'SELF')

    # --- Redémarrage machine forcé (référentiel §2 Maintenance, décision 364) ---
    def reboots(self):
        return [e['step'] for e in self.recorded() if e['kind']=='sudo' and e['args']==['/sbin/reboot']]
    def assert_forced_reboot(self,p,step):
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[step],p.stdout+p.stderr)
        self.assertFalse(self.progress.exists())
        self.assertFalse([e for e in self.recorded() if e['kind']=='pz' and e['args'][0]=='start'],p.stdout+p.stderr)
        self.assertIn('redémarrage machine quand même',self.messages())
    def hold_lock(self,name,seconds):
        # Verrou flock réel du dossier runtime ; écrit l'événement de libération.
        directory=self.runtime/'pzmanager';directory.mkdir(mode=0o700,exist_ok=True)
        holder=subprocess.Popen(['python3','-c',HOLD_LOCK,str(directory/name),str(seconds),str(self.events)],stdout=subprocess.PIPE,text=True)
        self.addCleanup(holder.wait);self.addCleanup(holder.kill);self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(),'held')
    def test_failed_service_without_process_still_reboots(self):
        # Cas du 16/12 : unité « failed » sans processus. Elle vaut arrêtée ;
        # l'échec de la sauvegarde garde le redémarrage machine.
        state=self.real_stop_backup_chain()
        state.write_text(json.dumps(dict(json.loads(state.read_text()),ActiveState='failed',SubState='failed',MainPID='0',ControlPID='0')))
        p=self.invoke()
        self.assertTrue(any(e['kind']=='rsync' for e in self.recorded()),p.stdout+p.stderr)
        self.assert_forced_reboot(p,'STOP')
        self.assertNotIn('Étape maintenance : SYSTEM',p.stdout)
    def test_unproven_stop_still_reboots(self):
        self.env['MAINT_TEST_FAKE_STOP_NO_STATE_CHANGE']='1'
        p=self.invoke()
        self.assert_forced_reboot(p,'STOP')
        self.assertNotIn('Étape maintenance : SYSTEM',p.stdout)
    def test_steamcmd_failure_still_reboots(self):
        self.env['MAINT_TEST_STEAM_RC']='5'
        p=self.invoke()
        self.assert_forced_reboot(p,'STEAM')
        self.assertIn('Étape maintenance : STEAM',p.stdout)
        self.assertNotIn('Étape maintenance : MODS',p.stdout)
    def test_missing_java_still_reboots(self):
        self.java.rmdir()
        p=self.invoke()
        self.assertIn('Java absent',p.stdout+p.stderr)
        self.assert_forced_reboot(p,'SYSTEM')
    def test_refused_interrupted_recovery_still_reboots(self):
        self.interrupted('SELF')
        self.env['MAINT_TEST_FIRST_START_RC']='7'
        p=self.invoke()
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),['SELF'],p.stdout+p.stderr)
        self.assertFalse(self.progress.exists())
        self.assertEqual([e['args'][0] for e in self.recorded() if e['kind']=='pz'],['start'])
    def test_refused_forced_reboot_falls_back_to_service_recovery(self):
        self.env.update(MAINT_TEST_STEAM_RC='5',MAINT_TEST_REBOOT_RC='7')
        p=self.invoke()
        self.assertEqual(self.reboots(),['STEAM'],p.stdout+p.stderr)
        self.assert_failure_recovered(p,5,1,ready=True)
    def test_world_lock_postpones_then_reboots(self):
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='60'
        self.hold_lock('world.lock',2)
        p=self.invoke(timeout=90)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('maintenance reportée (60 s au plus)',p.stdout)
        self.assertEqual([e['kind'] for e in self.recorded()][0],'released')
        self.assertEqual(self.reboots(),['SELF'],p.stdout+p.stderr)
        self.assertFalse(self.progress.exists())
    def test_maintenance_lock_postpones_then_reboots(self):
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='60'
        self.hold_lock('maintenance.lock',2)
        p=self.invoke(timeout=90)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('maintenance reportée',p.stdout)
        self.assertEqual([e['kind'] for e in self.recorded()][0],'released')
        self.assertEqual(self.reboots(),['SELF'],p.stdout+p.stderr)
    def test_lock_held_past_grace_reboots_without_maintenance(self):
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='3'
        self.hold_lock('world.lock',60)
        p=self.invoke(timeout=60)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('maintenance non faite, redémarrage machine',p.stdout)
        self.assertEqual(self.reboots(),[None],p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind'] in {'pz','service','released'}])
        # Décision 365 : alerte au directeur quand le redémarrage coupe l'opération.
        self.assertIn("délai de grâce écoulé, l'opération en cours est coupée par le redémarrage machine",self.messages())
    def test_refused_reboot_after_grace_fails_loudly(self):
        self.env.update(PZ_MAINT_REBOOT_GRACE_SECONDS='1',MAINT_TEST_REBOOT_RC='7')
        self.hold_lock('world.lock',60)
        p=self.invoke(timeout=60)
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[None])
        self.assertFalse([e for e in self.recorded() if e['kind']=='pz'])
        self.assertIn('intervention manuelle requise',self.messages())
    def test_service_only_mode_still_skips_on_world_lock(self):
        # Question encore ouverte au directeur : comportement historique conservé.
        self.hold_lock('world.lock',60)
        p=self.invoke('--no-reboot')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('maintenance ignorée',p.stdout)
        self.assertFalse([e for e in self.recorded() if e['kind'] in {'pz','sudo'}])
    def test_usage_error_never_reboots(self):
        p=subprocess.run(['bash',str(self.repo/'data/scripts/admin/performFullMaintenance.sh'),'--reason'],env=self.env,capture_output=True,text=True,timeout=20)
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertIn('--reason attend un texte',p.stderr)
        self.assertFalse(self.recorded())

    # --- Coupure brutale (SIGKILL) puis maintenance suivante (référentiel §3) ---
    CUTS=dict(STOP='STOP',SYSTEM='SYSTEM',STEAM='STEAM',MODS='MODS',BACKUP='BACKUP',SELF='SELF',REBOOT='SELF',START='SELF')
    def cut_during(self,cut):
        """Coupe la maintenance pendant l'étape demandée, sans filet EXIT."""
        self.executable(self.bin/'cut-maintenance',CUT_MAINTENANCE)
        scripts=self.repo/'data/scripts'
        def hook(path,when,before=False):
            double=path.with_name(path.name+'.double');path.rename(double)
            line='if [[ "${MAINT_TEST_CUT:-}" == '+cut+' ]] && '+when+'; then cut-maintenance; fi\n'
            run='rc=0; "$0.double" "$@" || rc=$?\n'
            self.executable(path,'#!/bin/bash\n'+(line+run if before else run+line)+'exit "$rc"\n')
        if cut=='STOP':hook(scripts/'core/pz.sh','[[ "$1" == stop ]]')
        elif cut=='START':hook(scripts/'core/pz.sh','[[ "$1" == start ]]')
        elif cut=='REBOOT':hook(self.bin/'sudo','[[ "$1" == /sbin/reboot ]]',before=True)
        elif cut=='SYSTEM':
            with (scripts/'lib/jdk_matrix.sh').open('a') as out:
                out.write('\nif [[ "${MAINT_TEST_CUT:-}" == SYSTEM ]]; then cut-maintenance; fi\n')
        elif cut=='BACKUP':hook(scripts/'backup/fullBackup.sh','true')
        elif cut=='STEAM':hook(self.bin/'steamcmd','true')
        elif cut=='MODS':
            (self.world/'Server').mkdir()
            (self.world/'Server/servertest.ini').write_text('WorkshopItems=123\n')
            with (self.repo/'.env').open('a') as out:out.write('STEAM_LOGIN=compte-test\nPZ_INI_PATH='+shlex.quote(str(self.world/'Server/servertest.ini'))+'\n')
            hook(self.bin/'steamcmd','[[ -e "$0.first" ]] || ! touch "$0.first"')
        elif cut=='SELF':
            env=self.repo/'.env';env.write_text(env.read_text().replace('PZ_MAINT_SELF_UPDATE=0','PZ_MAINT_SELF_UPDATE=1'))
            self.executable(self.bin/'git','#!/bin/bash\nif [[ "${MAINT_TEST_CUT:-}" == SELF ]]; then cut-maintenance; fi\nexit 1\n')
        self.env['MAINT_TEST_CUT']=cut
        p=self.invoke(*(() if cut=='REBOOT' else ('--no-reboot',)))
        del self.env['MAINT_TEST_CUT']
        self.assertEqual(p.returncode,-9,p.stdout+p.stderr)
        self.assertEqual(self.progress.read_text().strip(),self.CUTS[cut],p.stdout+p.stderr)
        service=json.loads(Path(self.env['MAINT_TEST_SERVER_STATE']).read_text())
        self.assertEqual(service['ActiveState'],'active' if cut=='START' else 'inactive')
        self.assertEqual(self.messages(),'' if cut!='REBOOT' else 'Maintenance terminée - Redémarrage machine\n')
        self.events.write_text('')
    def each_cut(self):
        for cut in self.CUTS:
            with self.subTest(cut=cut):
                case=MaintenanceRecovery();case.setUp()
                try:
                    case.cut_during(cut)
                    yield case,self.CUTS[cut]
                finally:case.tearDown()
    def test_cut_at_each_step_restarts_game_first(self):
        for case,step in self.each_cut():
            p=case.invoke('--no-reboot')
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            self.assertEqual([e['args'][0] for e in case.recorded() if e['kind']=='pz'],['start','stop','start'])
            self.assertIn(f'Maintenance précédente interrompue ({step}) — serveur prêt',case.messages())
            self.assertFalse(case.progress.exists())
            self.assertEqual(json.loads(Path(case.env['MAINT_TEST_SERVER_STATE']).read_text())['ActiveState'],'active')
    def test_cut_then_failed_restart_alerts_and_stops(self):
        for case,step in self.each_cut():
            case.env['MAINT_TEST_FIRST_START_RC']='7'
            p=case.invoke('--no-reboot')
            self.assertEqual(p.returncode,1,p.stdout+p.stderr)
            self.assertEqual([e['args'][0] for e in case.recorded() if e['kind']=='pz'],['start'])
            self.assertIn(f'interrompue ({step}) — redémarrage en échec, intervention manuelle requise',case.messages())
            self.assertEqual(case.progress.read_text().strip(),step)
    def test_cut_then_forbidden_restart_alerts_and_stops(self):
        for case,step in self.each_cut():
            case.env['MAINT_TEST_BUS_REFUSED']='1'
            p=case.invoke('--no-reboot')
            self.assertEqual(p.returncode,1,p.stdout+p.stderr)
            self.assertFalse([e for e in case.recorded() if e['kind']=='pz'],p.stdout+p.stderr)
            self.assertIn(f'interrompue ({step}) — reprise refusée, intervention manuelle requise',case.messages())
            self.assertEqual(case.progress.read_text().strip(),step)
    def test_reboot_guard_removes_progress_file(self):
        # Maintenance tuée : l'ExecStopPost redémarre la machine, le fichier part.
        self.interrupted('STEAM')
        p=self.stop_post('signal')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),['STEAM'])
        self.assertFalse(self.progress.exists())
    def test_refused_guard_reboot_keeps_progress_file(self):
        self.interrupted('STEAM');self.env['MAINT_TEST_REBOOT_RC']='7'
        p=self.stop_post('signal')
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertEqual(self.progress.read_text().strip(),'STEAM')
    def test_reboot_after_grace_removes_progress_file(self):
        self.interrupted('STEAM');self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='1'
        self.hold_lock('world.lock',60)
        p=self.invoke(timeout=60)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),['STEAM'])
        self.assertFalse(self.progress.exists())
    def test_progress_file_refused_blocks_stop(self):
        # Sans fichier « maintenance en cours », le jeu n'est pas arrêté.
        self.progress.mkdir(mode=0o700,parents=True)
        p=self.invoke('--no-reboot')
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertIn('« maintenance en cours » non sûr ou inaccessible',p.stdout+p.stderr)
        self.assertFalse([e for e in self.recorded() if e['kind']=='pz'],p.stdout+p.stderr)

    # --- Échec avant la prise en charge du redémarrage (référentiel §2) ---
    INVOCATION='feedfacefeedfacefeedfacefeedface'
    BUDGET_REFUSED_LINE='Maintenance PZ non faite : budget memoire partage pz.slice refuse, pas de redemarrage machine'
    def stop_post(self,result='exit-code',invocation=INVOCATION,timeout=20):
        """Lance l'ExecStopPost comme systemd : SERVICE_RESULT et INVOCATION_ID."""
        env=dict(self.env)
        if result is not None:env['SERVICE_RESULT']=result
        if invocation is not None:env['INVOCATION_ID']=invocation
        return subprocess.run([str(self.repo/'data/scripts/lib/maintenance_reboot_guard.sh')],env=env,capture_output=True,text=True,timeout=timeout)
    def restore_real_budget(self):
        """Restaure le shared_memory_budget.py tel que copié, sans le double.
        Sous run-isolated, ce fichier est la variante du banc dont le chemin
        /proc/self/cgroup pointe vers un fichier cgroup PRIVÉ mais PARTAGÉ
        entre toutes les suites du même appel run-isolated : le réécrire
        polluerait les suites suivantes (leur contrôle inside échouerait).
        On pointe donc la copie du banc vers un fichier privé à ce test,
        hors de pz.slice, ce qui obtient un refus du contrôle réel."""
        import re
        source=ROOT/'data/scripts/lib/shared_memory_budget.py'
        target=self.repo/'data/scripts/lib/shared_memory_budget.py'
        text=source.read_text()
        match=re.search(r'proc_cgroup=Path\((.*?)\)',text)
        if match:
            raw=match.group(1).strip().strip('\'"')
            if raw!='/proc/self/cgroup' and os.path.isfile(raw):
                private=self.base/'proc-cgroup-real-budget'
                private.write_text('0::/user.slice/user-1005.slice/session-3.scope\n')
                target.write_text(text.replace(repr(raw),repr(str(private))))
                return
        shutil.copy2(source,target)
    def unit_run(self,check_rc,**stop):
        """Séquence de pz-maintenance.service : ExecStartPre (garde budget,
        frontière simulée par le double), ExecStart si le garde passe, puis
        ExecStopPost. Le double garde le même verdict pour le nouveau
        contrôle du garde, comme le même cgroup en production."""
        self.env['MAINT_TEST_BUDGET_RC']=str(check_rc)
        start=None
        if check_rc==0:
            self.env['INVOCATION_ID']=self.INVOCATION
            start=self.invoke()
            del self.env['INVOCATION_ID']
        result='success' if start is not None and start.returncode==0 else 'exit-code'
        return start,self.stop_post(result,**stop)
    def owner_file(self):return self.runtime/'pzmanager/maintenance.reboot_owner'
    def test_unit_runs_reboot_guard_after_failed_start(self):
        unit=(ROOT/'data/setupTemplates/pz-maintenance.service').read_text().splitlines()
        self.assertIn('ExecStopPost=%h/pzmanager/data/scripts/lib/maintenance_reboot_guard.sh',unit)
        self.assertIn('TimeoutStopSec=35min',unit)
        self.assertTrue(os.access(ROOT/'data/scripts/lib/maintenance_reboot_guard.sh',os.X_OK))
    def test_refused_budget_does_not_reboot(self):
        # Décision 370 : budget refusé = ni maintenance ni redémarrage,
        # ligne fixe au journal, aucun notify (sendDiscord.sh bloqué par le
        # même garde).
        _,p=self.unit_run(1)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn(self.BUDGET_REFUSED_LINE,p.stdout)
        self.assertIn(' — Budget partagé PZ refusé : double de banc',p.stdout)
        self.assertFalse(self.recorded(),p.stdout+p.stderr)
        self.assertEqual(self.messages(),'')
    def test_refused_budget_real_script_does_not_reboot(self):
        # Vrai shared_memory_budget.py (copie non remplacée par le double),
        # réécrit hors de pz.slice par restore_real_budget().
        self.restore_real_budget()
        _,p=self.unit_run(1)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn(self.BUDGET_REFUSED_LINE,p.stdout)
        self.assertIn('Budget partagé PZ refusé',p.stdout)
        self.assertFalse(self.recorded(),p.stdout+p.stderr)
        self.assertEqual(self.messages(),'')
    def test_budget_control_crash_without_verdict_still_reboots(self):
        # Crash du contrôle (code 2, traceback) : aucun verdict émis, donc
        # pas la branche décision 370. Le redémarrage dû a lieu, une fois.
        self.env['MAINT_TEST_BUDGET_CRASH']='1'
        (self.repo/'.env').unlink()
        p=self.stop_post()
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertNotIn(self.BUDGET_REFUSED_LINE,p.stdout)
        self.assertIn('sans verdict (code retour 2)',p.stdout)
        self.assertIn('Traceback',p.stdout)
        self.assertEqual(self.reboots(),[None],p.stdout+p.stderr)
    def test_refused_budget_does_not_wait_for_lock(self):
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='60'
        self.hold_lock('world.lock',60)
        _,p=self.unit_run(1,timeout=30)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn(self.BUDGET_REFUSED_LINE,p.stdout)
        self.assertFalse([e for e in self.recorded() if e['kind'] in {'sudo','released'}],p.stdout+p.stderr)
    def test_accepted_budget_reboots_once(self):
        start,p=self.unit_run(0)
        self.assertEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertEqual(self.owner_file().read_text().strip(),self.INVOCATION)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(len(self.reboots()),1,start.stdout+p.stdout)
    def test_offsite_failure_is_notified_without_stopping_maintenance(self):
        for silent in ((),('--silent',)):
            with self.subTest(silent=silent):
                self.executable(self.repo/'data/scripts/backup/fullBackup.sh','#!/bin/bash\nexit 1\n')
                if self.notes.exists():self.notes.write_text('')
                p=self.invoke('--no-reboot',*silent)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertEqual(self.messages().count('Copie hors-site en échec'),1,self.messages())
    def test_failed_maintenance_reboots_once(self):
        self.env['MAINT_TEST_STEAM_RC']='5'
        start,p=self.unit_run(0)
        self.assertNotEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(len(self.reboots()),1,start.stdout+p.stdout)
    def test_shutdown_after_accepted_reboot_does_not_reboot_again(self):
        self.env['INVOCATION_ID']=self.INVOCATION
        start=self.invoke()
        del self.env['INVOCATION_ID']
        self.assertEqual(start.returncode,0,start.stdout+start.stderr)
        p=self.stop_post('signal')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(len(self.reboots()),1)
    def test_killed_maintenance_still_reboots(self):
        # SIGKILL (OOM) : ni filet EXIT ni marqueur, l'ExecStopPost redémarre.
        self.executable(self.bin/'steamcmd',CUT_MAINTENANCE)
        start,p=self.unit_run(0)
        self.assertEqual(start.returncode,-9,start.stdout+start.stderr)
        self.assertFalse(self.owner_file().exists())
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(len(self.reboots()),1,start.stdout+p.stdout)
    def test_refused_reboot_is_retried_by_stop_post(self):
        # Filet : reboot refusé puis reprise du service ; l'ExecStopPost retente.
        self.env.update(MAINT_TEST_STEAM_RC='5',MAINT_TEST_REBOOT_RC='7')
        start,p=self.unit_run(0)
        self.assertNotEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertFalse(self.owner_file().exists())
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertEqual(len(self.reboots()),2,start.stdout+p.stdout)
        self.assertIn('intervention manuelle requise',self.messages())
    def test_invalid_env_still_reboots(self):
        with (self.repo/'.env').open('a') as out:out.write('PZ_DB_PATH=/elsewhere.db\n')
        start,p=self.unit_run(0)
        self.assertNotEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertFalse(self.owner_file().exists())
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[None],p.stdout+p.stderr)
    def test_missing_env_still_reboots(self):
        # Échec avant prise en charge, budget accepté (double) : le
        # redémarrage de secours reste dû, décision 370 inchangée ici.
        (self.repo/'.env').unlink()
        start,p=self.unit_run(0)
        self.assertNotEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[None],p.stdout+p.stderr)
        self.assertNotIn(self.BUDGET_REFUSED_LINE,p.stdout)
    def test_other_invocation_marker_does_not_suppress_reboot(self):
        self.owner_file().parent.mkdir(parents=True,exist_ok=True)
        self.owner_file().write_text('0'*32+'\n')
        (self.repo/'.env').unlink()
        start,p=self.unit_run(0)
        self.assertNotEqual(start.returncode,0,start.stdout+start.stderr)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[None],p.stdout+p.stderr)
    def test_reboot_guard_ignores_success_and_manual_runs(self):
        for result in ('success',None):
            p=self.stop_post(result)
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.recorded())
    def test_refused_budget_service_only_mode_still_logs_line(self):
        # Décision 370 : la ligne fixe est écrite dans les deux modes, avant
        # même la lecture de REBOOT_ON_MAINTENANCE.
        with (self.repo/'.env').open('a') as out:out.write('REBOOT_ON_MAINTENANCE=false\n')
        _,p=self.unit_run(1)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn(self.BUDGET_REFUSED_LINE,p.stdout)
        self.assertFalse(self.recorded())
        self.assertEqual(self.messages(),'')
    def test_accepted_budget_waits_for_lock_then_reboots(self):
        # Attente de verrou puis reboot, budget accepté, échec avant prise
        # en charge (.env absent) : couverture conservée.
        (self.repo/'.env').unlink()
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='60'
        self.hold_lock('world.lock',2)
        p=self.stop_post(timeout=90)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual([e['kind'] for e in self.recorded()],['released','sudo'],p.stdout+p.stderr)
        self.assertNotIn(self.BUDGET_REFUSED_LINE,p.stdout)
    def test_accepted_budget_lock_past_grace_still_reboots(self):
        (self.repo/'.env').unlink()
        self.env['PZ_MAINT_REBOOT_GRACE_SECONDS']='2'
        self.hold_lock('world.lock',60)
        p=self.stop_post(timeout=60)
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Verrou toujours occupé après 2 s',p.stdout)
        self.assertEqual(self.reboots(),[None])
        self.assertIn("l'opération en cours est coupée par le redémarrage machine",self.messages())
    def test_accepted_budget_refused_reboot_fails_loudly(self):
        (self.repo/'.env').unlink()
        self.env['MAINT_TEST_REBOOT_RC']='7'
        p=self.stop_post()
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        self.assertEqual(self.reboots(),[None])
        self.assertIn('intervention manuelle requise',self.messages())

if __name__=='__main__':
    os.umask(0o077);unittest.main()
