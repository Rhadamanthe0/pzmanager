#!/usr/bin/env python3
"""Account mutations: real SQLite/flock/admission, disposable service fixture."""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import time
import unittest
from startup_bus_fixture import write_busctl

ROOT=Path(os.environ['PZ_TEST_ROOT'])

class Accounts(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='accounts-',dir=ROOT.parent)
        self.base=Path(self.tmp.name); self.repo=self.base/'repository'
        shutil.copytree(ROOT/'data/scripts',self.repo/'data/scripts')
        self.world=self.base/"world'世界";self.world.mkdir()
        self.db=self.world/"db/accounts'外.db";self.db.parent.mkdir();self.players=self.world/'Saves/Multiplayer/save/players.db';self.players.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("CREATE TABLE whitelist(id INTEGER PRIMARY KEY, username TEXT UNIQUE,password TEXT,steamid TEXT,lastConnection TEXT,role TEXT,displayName TEXT); CREATE TABLE allowedsteamid(steamid TEXT UNIQUE); INSERT INTO whitelist VALUES(1,'admin','a','76561198000000001','2000-01-01','admin','Admin'); INSERT INTO whitelist VALUES(2,'old','secret','76561198000000002','2000-01-01','user','Old'); INSERT INTO whitelist VALUES(3,'kept','x','76561198000000003',date('now'),'user','Kept'); INSERT INTO allowedsteamid VALUES('76561198000000002');")
            db.commit()
        with closing(sqlite3.connect(self.players)) as db:
            db.executescript("CREATE TABLE networkPlayers(id INTEGER PRIMARY KEY,username TEXT); INSERT INTO networkPlayers VALUES(1,'old');");db.commit()
        self.runtime=self.base/'runtime';self.runtime.mkdir(mode=0o700)
        self.bin=self.base/'bin';self.bin.mkdir();self.state=self.base/'state.json'
        write_busctl(self.bin,self.repo/'data/scripts/internal/startServer.sh','zomboid.service')
        self.set_state('inactive','dead',0,0)
        self.executable(self.bin/'systemctl', '''#!/usr/bin/env python3
import json,os,sys
s=json.load(open(os.environ['ACCOUNT_TEST_STATE']))
if 'is-active' in sys.argv:
 print(s['ActiveState']);sys.exit(0 if s['ActiveState']=='active' else 3)
keys=['ActiveState','SubState','MainPID','ControlPID'] if any(a.startswith('--property=') for a in sys.argv) else ['LoadState','ActiveState','SubState','MainPID','ControlPID','InvocationID']
for k in keys:print(k+'='+str(s.get(k,{'LoadState':'loaded','InvocationID':'fixture'}.get(k,''))))
''')
        self.executable(self.bin/'backup', '#!/bin/bash\nexit 0\n')
        vals=dict(PZ_SERVER_NAME="accounts'外",PZ_SOURCE_DIR=str(self.world),PZ_HOME=str(self.base),WHITELIST_LEDGER=str(self.base/'ledger.csv'),BACKUP_DIR=str(self.base/'backups'))
        (self.repo/'.env').write_text('\n'.join(k+'='+shlex.quote(v) for k,v in vals.items())+'\n')
        self.env=dict(os.environ,PATH=str(self.bin)+':'+os.environ['PATH'],ACCOUNT_TEST_STATE=str(self.state),XDG_RUNTIME_DIR=str(self.runtime),PZ_DATABACKUP_BIN=str(self.bin/'backup'))
    def tearDown(self):self.tmp.cleanup()
    def executable(self,p,s):p.write_text(s);p.chmod(0o700)
    def set_state(self,a,s,m,c):self.state.write_text(json.dumps(dict(ActiveState=a,SubState=s,MainPID=m,ControlPID=c)))
    def rows(self,path,table):
        with closing(sqlite3.connect(path)) as db:return db.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall()
    def invoke(self,script,*args,**kw):return subprocess.run(['bash',str(self.repo/'data/scripts/admin'/script),*args],env=self.env,text=True,capture_output=True,timeout=20,**kw)
    def check_pending_mutation(self,script,*args):
        staging=self.base/'staged';shutil.copytree(self.world,staging)
        helper=self.repo/'data/scripts/lib/world_transaction.py'
        def transaction(*arguments):
            return subprocess.run(['python3',str(helper),*arguments,'--world',str(self.world)],env=self.env,capture_output=True,text=True)
        prepared=transaction('begin','--kind','fixture','--recovery',str(self.base/'recovery'),'--after-tree',str(staging))
        self.assertEqual(prepared.returncode,0,prepared.stderr)
        before=self.rows(self.db,'whitelist');allowed=self.rows(self.db,'allowedsteamid')
        tree={str(p.relative_to(self.world)):p.read_bytes() for p in self.world.rglob('*') if p.is_file()}
        if script in {'dataBackup.sh','restoreCharacter.sh'}:
            result=subprocess.run(['bash',str(self.repo/'data/scripts/backup'/script),*args],env=dict(self.env,PZ_BACKUP_CPU_SCOPED='1'),capture_output=True,text=True,timeout=20)
        else:result=self.invoke(script,*args,input='oui\n')
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('unfinished',result.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertEqual(self.rows(self.db,'allowedsteamid'),allowed)
        self.assertEqual({str(p.relative_to(self.world)):p.read_bytes() for p in self.world.rglob('*') if p.is_file()},tree)
        reverted=transaction('finish','--token',prepared.stdout.strip(),'--state','reverted')
        self.assertEqual(reverted.returncode,0,reverted.stderr)
    def whitelist_cli(self,*args):
        shutil.copy2(ROOT/'pzm',self.repo/'pzm')
        return subprocess.run(['bash',str(self.repo/'pzm'),'whitelist',*args],env=self.env,
                              text=True,capture_output=True,timeout=20)

    def test_whitelist_reads_locked_database_report_failure(self):
        ledger=self.base/'ledger.csv'
        players=self.players.read_bytes()
        for bans in (False,True):
            if bans:
                with closing(sqlite3.connect(self.db)) as db:
                    db.executescript("CREATE TABLE bannedid(steamid TEXT,reason TEXT); INSERT INTO bannedid VALUES('76561198000000099','fixture');")
                    db.commit()
            before=self.db.read_bytes()
            for history in (None,b'# historical registry\nold;;1998-01-01\n'):
                if history is not None:ledger.write_bytes(history)
                with closing(sqlite3.connect(self.db)) as lock:
                    lock.execute('BEGIN EXCLUSIVE')
                    self.assertEqual(lock.execute('SELECT COUNT(*) FROM whitelist').fetchone()[0],3)
                    self.assertEqual(lock.execute("SELECT COUNT(*) FROM whitelist WHERE username<>'admin' AND lastConnection<date('now','-30 days')").fetchone()[0],1)
                    for args in (('list',),('purge','30j')):
                        with self.subTest(bannedid=bans,history=history is not None,args=args):
                            result=self.whitelist_cli(*args)
                            self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                            self.assertIn('Lecture SQLite impossible',result.stderr)
                            self.assertIn('locked',result.stderr)
                            self.assertNotIn('Total: 0',result.stdout)
                            self.assertNotIn('Aucun compte trouvé.',result.stdout)
                            self.assertEqual(ledger.read_bytes() if ledger.exists() else None,history)
                    help_result=self.whitelist_cli('help')
                    self.assertEqual(help_result.returncode,0,help_result.stdout+help_result.stderr)
                    self.assertIn('Usage:',help_result.stdout)
                    lock.rollback()
                self.assertEqual(self.db.read_bytes(),before)
                self.assertEqual(self.players.read_bytes(),players)
                if ledger.exists():ledger.unlink()

    def test_whitelist_reads_nominal_and_empty(self):
        ledger=self.base/'ledger.csv'
        history=b'# historical registry\nold;;1998-01-01\nadmin;;1998-01-01\nkept;;1998-01-01\n'
        ledger.write_bytes(history)
        for bans in (False,True):
            if bans:
                with closing(sqlite3.connect(self.db)) as db:
                    db.executescript("CREATE TABLE bannedid(steamid TEXT,reason TEXT); INSERT INTO bannedid VALUES('76561198000000099','fixture');")
                    db.commit()
            before=self.db.read_bytes();players=self.players.read_bytes()
            listed=self.whitelist_cli('list')
            self.assertEqual(listed.returncode,0,listed.stdout+listed.stderr)
            self.assertIn('Total: 1 SteamID autorisé(s)',listed.stdout)
            self.assertIn('Total: 3 compte(s)',listed.stdout)
            self.assertEqual('SteamID bannis (1)' in listed.stdout,bans)
            preview=self.whitelist_cli('purge','30j')
            self.assertEqual(preview.returncode,0,preview.stdout+preview.stderr)
            self.assertIn('Total: 1 compte(s)',preview.stdout)
            self.assertIn('old',preview.stdout)
            self.assertEqual(self.db.read_bytes(),before)
            self.assertEqual(self.players.read_bytes(),players)
            self.assertEqual(ledger.read_bytes(),history)
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript('DELETE FROM whitelist; DELETE FROM allowedsteamid; DELETE FROM bannedid;')
            db.commit()
        before=self.db.read_bytes()
        listed=self.whitelist_cli('list');preview=self.whitelist_cli('purge','30j')
        self.assertEqual(listed.returncode,0,listed.stdout+listed.stderr)
        self.assertIn('Total: 0 SteamID autorisé(s)',listed.stdout)
        self.assertIn('Total: 0 compte(s)',listed.stdout)
        self.assertEqual(preview.returncode,0,preview.stdout+preview.stderr)
        self.assertIn('Aucun compte trouvé.',preview.stdout)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(self.players.read_bytes(),players)
        self.assertEqual(ledger.read_bytes(),history)

    def test_ledger_lock_contention_preserves_bytes_and_aliases(self):
        ledger=self.base/'ledger.csv'
        history=b'# history\nlegacy;;1998-01-01\n'
        ledger.write_bytes(history)
        state=self.base/'pzmanager';state.mkdir(mode=0o700)
        import hashlib
        lock=state/('ledger-'+hashlib.sha256(os.fsencode(ledger.resolve())).hexdigest()+'.lock')
        alias=self.base/'alias.csv';alias.symlink_to(ledger)
        runtime=self.base/'other-runtime';runtime.mkdir(mode=0o700)
        before=self.db.read_bytes()
        with lock.open('w') as held:
            fcntl.flock(held,fcntl.LOCK_EX)
            inode=lock.stat().st_ino
            for target in (ledger,alias):
                with self.subTest(target=target):
                    with (self.repo/'.env').open('a') as config:
                        config.write('WHITELIST_LEDGER='+shlex.quote(str(target))+'\n')
                    result=subprocess.run(['bash',str(self.repo/'data/scripts/admin/creationDateInit.sh')],
                                          env=dict(self.env,XDG_RUNTIME_DIR=str(runtime)),text=True,capture_output=True,timeout=20)
                    self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('Verrou du registre',result.stderr)
                    self.assertEqual(ledger.read_bytes(),history)
                    self.assertEqual(self.db.read_bytes(),before)
        result=self.invoke('creationDateInit.sh')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertTrue(ledger.read_bytes().startswith(history))
        self.assertEqual(lock.stat().st_ino,inode)

    def test_ledger_private_lock_rejects_prepositioned_entries(self):
        import hashlib
        ledger=self.base/'ledger.csv';history=b'# immutable history\n'
        ledger.write_bytes(history)
        state=self.base/'pzmanager';state.mkdir(mode=0o700)
        lock=state/('ledger-'+hashlib.sha256(os.fsencode(ledger.resolve())).hexdigest()+'.lock')
        victim=self.base/'victim';victim.write_bytes(b'untouched')
        for kind in ('symlink','fifo','hardlink'):
            with self.subTest(kind=kind):
                if kind=='symlink':lock.symlink_to(victim)
                elif kind=='fifo':os.mkfifo(lock,0o600)
                else:os.link(victim,lock)
                try:
                    result=self.invoke('creationDateInit.sh')
                    self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('Verrou du registre non sûr',result.stderr)
                    self.assertEqual(ledger.read_bytes(),history)
                    self.assertEqual(victim.read_bytes(),b'untouched')
                finally:lock.unlink()

    def test_ledger_hardlink_refused_before_mutation(self):
        ledger=self.base/'ledger.csv';history=b'# immutable history\n'
        ledger.write_bytes(history);os.link(ledger,self.base/'hardlink.csv')
        result=self.invoke('creationDateInit.sh')
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('liens multiples',result.stderr)
        self.assertEqual(ledger.read_bytes(),history)

    def test_ledger_paths_preserve_final_newlines_and_exact_parents(self):
        import hashlib
        before=self.db.read_bytes()
        for name,nested,alias in (('ledger.csv\n',False,False),('ledger.csv\n\n',False,False),
                                  ('ledger.csv\n',False,True),('ledger.csv',True,False)):
            with self.subTest(name=name,nested=nested,alias=alias):
                case=Path(tempfile.mkdtemp(dir=self.base))
                parent=case/'parent\n' if nested else case
                parent.mkdir(exist_ok=True)
                target=parent/name;history=b'# exact configured history\n'
                target.write_bytes(history)
                sibling=parent/name.rstrip('\n') if name.endswith('\n') else case/'parent'
                if nested:sibling.mkdir()
                else:sibling.write_bytes(b'# unrelated file\n')
                configured=case/'alias.csv' if alias else target
                if alias:configured.symlink_to(target)
                with (self.repo/'.env').open('a') as config:
                    config.write('WHITELIST_LEDGER='+shlex.quote(str(configured))+'\n')
                result=self.invoke('creationDateInit.sh')
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertTrue(target.read_bytes().startswith(history))
                self.assertIn(b'old;76561198000000002;',target.read_bytes())
                if not nested:self.assertEqual(sibling.read_bytes(),b'# unrelated file\n')
                lock=parent/'pzmanager'/('ledger-'+hashlib.sha256(os.fsencode(target)).hexdigest()+'.lock')
                self.assertTrue(lock.is_file(),str(lock))
                self.assertEqual(self.db.read_bytes(),before)

    def test_ledger_rejects_exact_insecure_newline_ancestor(self):
        actual=self.base/'parent\n';actual.mkdir();actual.chmod(0o777)
        safe=self.base/'parent';safe.mkdir(mode=0o700)
        directory=actual/'inner';directory.mkdir()
        target=directory/'ledger.csv';history=b'# untouched\n';target.write_bytes(history)
        with (self.repo/'.env').open('a') as config:
            config.write('WHITELIST_LEDGER='+shlex.quote(str(target))+'\n')
        result=self.invoke('creationDateInit.sh')
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('Verrou du registre non sûr',result.stderr)
        self.assertEqual(target.read_bytes(),history)
        self.assertFalse((directory/'pzmanager').exists())

    def test_ledger_canonicalization_failure_rejects_partial_output(self):
        target=self.base/'partial.csv';history=b'# partial output is not a path\n';target.write_bytes(history)
        self.executable(self.bin/'readlink', '#!/bin/bash\nif [[ "${1:-}" == -m ]]; then\n'
                        +'printf "%s\\n" '+shlex.quote(str(target))+'\nexit 23\nfi\nexec /usr/bin/readlink "$@"\n')
        result=self.invoke('creationDateInit.sh')
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('Chemin du registre',result.stderr)
        self.assertEqual(target.read_bytes(),history)
        self.assertFalse((self.base/'ledger.csv').exists())
        self.assertFalse((self.base/'pzmanager').exists())

    def test_ledger_framing_keeps_distinct_unknown_account(self):
        self.check_ledger_framing()
    def test_ledger_new_file_and_interactive_purge_keep_unknown_account(self):
        self.check_ledger_framing(prior=False,manual=True)
    def check_ledger_framing(self,prior=True,manual=False):
        shutil.copy2(ROOT/'pzm',self.repo/'pzm')
        def rename(old,new):
            result=subprocess.run(['bash',str(self.repo/'pzm'),'whitelist','rename-account',old,new],env=self.env,text=True,capture_output=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        victim='new-player'
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('INSERT INTO whitelist VALUES(?,?,?,?,?,?,?)',(4,victim,'fixture','76561198000000004',None,'user','New'))
            db.execute('INSERT INTO allowedsteamid VALUES(?)',('76561198000000004',));db.commit()
        ledger=self.base/'ledger.csv'
        history=b'# historical registry\nhistoric;;1999-01-01 00:00:00\nold;76561198000000002;1998-01-01\n'
        if prior:ledger.write_bytes(history)
        else:history=b''
        players=self.rows(self.players,'networkPlayers')
        alias='prefix\n'+victim
        rename('old',alias)
        generated=self.invoke('creationDateInit.sh')
        self.assertEqual(generated.returncode,0,generated.stdout+generated.stderr)
        self.assertTrue(ledger.read_bytes().startswith(history))
        before_guard=self.rows(self.db,'whitelist')
        guard=self.invoke('purgeInactivePlayers.sh','--dry-run','--days','30')
        self.assertNotEqual(guard.returncode,0,guard.stdout+guard.stderr)
        self.assertIn('Registre incohérent',guard.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before_guard)
        rename(alias,'old')
        purged=(self.invoke('manageWhitelist.sh','purge','30j','--delete',input='oui\n')
                if manual else self.invoke('purgeInactivePlayers.sh','--days','30'))
        self.assertEqual(purged.returncode,0,purged.stdout+purged.stderr)
        self.assertIn(victim,[row[1] for row in self.rows(self.db,'whitelist')])
        self.assertIn(('76561198000000004',),self.rows(self.db,'allowedsteamid'))
        self.assertNotIn('old',[row[1] for row in self.rows(self.db,'whitelist')])
        self.assertEqual(self.rows(self.players,'networkPlayers'),players)
        self.assertTrue(ledger.read_bytes().startswith(history))
        self.assertNotIn(b'new-player;76561198000000002;',ledger.read_bytes())

    def test_ledger_select_failure_preserves_absence_or_history(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('ALTER TABLE whitelist RENAME TO unavailable');db.commit()
        before=self.db.read_bytes()
        ledger=self.base/'ledger.csv'
        for history in (None,b'# historic\nold;;1998-01-01\n'):
            with self.subTest(existing=history is not None):
                if history is not None:ledger.write_bytes(history)
                result=self.invoke('creationDateInit.sh')
                self.assertIn('registre inchangé',result.stdout+result.stderr)
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertEqual(ledger.read_bytes() if ledger.exists() else None,history)
                self.assertEqual(self.db.read_bytes(),before)

    def test_ledger_representable_names_and_first_appearance(self):
        ledger=self.base/'ledger.csv'
        history=b'# historic\r\nhistoric;;1999-01-01 00:00:00\r\nold;76561198000000002;1998-01-01\n'
        ledger.write_bytes(history)
        for alias in ('MabEira | Hannibal 世界','US-prefix\x1fUS-suffix'):
            with self.subTest(alias=alias):
                rename=self.invoke('manageWhitelist.sh','rename-account','old',alias)
                self.assertEqual(rename.returncode,0,rename.stdout+rename.stderr)
                before=self.db.read_bytes()
                result=self.invoke('creationDateInit.sh')
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                expected=(alias+';76561198000000002;2000-01-01\n').encode()
                self.assertIn(expected,ledger.read_bytes())
                self.assertEqual(self.db.read_bytes(),before)
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute('UPDATE whitelist SET lastConnection=? WHERE username=?',('2001-01-01',alias));db.commit()
                again=self.invoke('creationDateInit.sh')
                self.assertEqual(again.returncode,0,again.stdout+again.stderr)
                self.assertEqual(ledger.read_bytes().count(expected),1)
                self.assertNotIn((alias+';76561198000000002;2001-01-01').encode(),ledger.read_bytes())
                self.assertTrue(ledger.read_bytes().startswith(history))
                restored=self.invoke('manageWhitelist.sh','rename-account',alias,'old')
                self.assertEqual(restored.returncode,0,restored.stdout+restored.stderr)
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute('UPDATE whitelist SET lastConnection=? WHERE username=?',('2000-01-01','old'));db.commit()
        self.assertEqual(ledger.stat().st_mode & 0o777,0o600)

    def test_ledger_rejects_unrepresentable_fields_without_forged_rows(self):
        ledger=self.base/'ledger.csv'
        history=b'# historic\nhistoric;;1999-01-01 00:00:00\n'
        ledger.write_bytes(history)
        for field in ('username','steamid','lastConnection'):
            for delimiter in (';','\n','\r','\0'):
                with self.subTest(field=field,delimiter=repr(delimiter)):
                    with closing(sqlite3.connect(self.db)) as db:
                        db.execute('UPDATE whitelist SET username=?,steamid=?,lastConnection=? WHERE id=2',('old','76561198000000002','2000-01-01'))
                        db.execute('UPDATE whitelist SET '+field+'=? WHERE id=2',('prefix'+delimiter+'forged',));db.commit()
                    result=self.invoke('creationDateInit.sh')
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('AVERTISSEMENT',result.stderr)
                    content=ledger.read_bytes()
                    self.assertTrue(content.startswith(history))
                    self.assertNotIn(b'old;',content)
                    self.assertNotIn(b'prefix',content)
                    self.assertNotIn(b'forged',content)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE whitelist SET username=?,steamid=?,lastConnection=? WHERE id=2',('#comment','76561198000000002','2000-01-01'));db.commit()
        result=self.invoke('creationDateInit.sh')
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('AVERTISSEMENT',result.stderr)
        self.assertNotIn(b'#comment',ledger.read_bytes())

    def test_ledger_busy_read_preserves_absence(self):
        ledger=self.base/'ledger.csv'
        with closing(sqlite3.connect(self.db)) as lock:
            lock.execute('BEGIN EXCLUSIVE')
            before=lock.execute('SELECT * FROM whitelist ORDER BY id').fetchall()
            result=self.invoke('creationDateInit.sh')
            self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('registre inchangé',result.stdout)
            self.assertIn('locked',result.stderr)
            self.assertFalse(ledger.exists())
            self.assertEqual(lock.execute('SELECT * FROM whitelist ORDER BY id').fetchall(),before)
            lock.rollback()

    def test_pending_rename_refused(self):self.check_pending_mutation('manageWhitelist.sh','rename-account','old','new')
    def test_pending_remove_refused(self):self.check_pending_mutation('manageWhitelist.sh','remove-account','old')
    def test_pending_resetpassword_refused(self):self.check_pending_mutation('manageWhitelist.sh','resetpassword','old')
    def test_pending_interactive_purge_refused(self):self.check_pending_mutation('manageWhitelist.sh','purge','30j','--delete')
    def test_pending_wipe_refused(self):self.check_pending_mutation('wipeMapTile.sh','0','0')
    def test_pending_consistent_backup_refused(self):self.check_pending_mutation('dataBackup.sh','--consistent','--snapshot-only')
    def test_pending_character_restore_refused(self):
        source=self.base/'source-players.db';shutil.copy2(self.players,source)
        self.check_pending_mutation('restoreCharacter.sh','old',str(source))

    def test_remove_invalid_id_refused(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("ALTER TABLE whitelist RENAME TO original; CREATE TABLE whitelist AS SELECT * FROM original;")
            db.execute('UPDATE whitelist SET id=? WHERE username=?',('not-an-id','old'));db.commit()
        before=self.rows(self.db,'whitelist')
        p=self.invoke('manageWhitelist.sh','remove-account','old')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
    def test_rename_interruption_before_commit_preserves_both(self):
        helper=self.repo/'data/scripts/lib/account_safety.py'
        code='''import sys,sqlite3,os,signal
sys.path.insert(0,sys.argv[1]);import account_safety
original=account_safety.connect
def traced(path):
 db=original(path)
 def stop(sql):
  if sql=='COMMIT':os.kill(os.getpid(),signal.SIGKILL)
 db.set_trace_callback(stop)
 return db
account_safety.connect=traced
account_safety.rename(sys.argv[2],sys.argv[3],'old','new')
'''
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        p=subprocess.run(['python3','-c',code,str(helper.parent),str(self.db),str(self.players)],env=self.env,capture_output=True,text=True,timeout=10)
        self.assertEqual(p.returncode,-signal.SIGKILL,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before);self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_purge_read_error_before_backup(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('ALTER TABLE whitelist RENAME TO unreadable_whitelist');db.commit()
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Lecture SQLite impossible',p.stderr)
        self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
    def test_purge_read_and_write_lock_fail_closed(self):
        for transaction in ('BEGIN EXCLUSIVE','BEGIN IMMEDIATE'):
            with closing(sqlite3.connect(self.db)) as lock:
                lock.execute(transaction)
                before=lock.execute('SELECT * FROM whitelist ORDER BY 1').fetchall()
                p=self.invoke('purgeInactivePlayers.sh')
                self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                if transaction=='BEGIN EXCLUSIVE':
                    self.assertIn('Lecture SQLite impossible',p.stderr)
                    self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
                else:
                    self.assertIn('Écriture SQLite impossible',p.stderr)
                    files=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
                    self.assertEqual(len(files),1,p.stdout+p.stderr)
                    self.assertEqual(self.rows(files[0],'whitelist'),before)
                self.assertEqual(lock.execute('SELECT * FROM whitelist ORDER BY 1').fetchall(),before)
                lock.rollback()
    def test_purge_trigger_error_rolls_back_all(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO whitelist VALUES(4,'second','secret','76561198000000004','2000-01-01','user','Second')")
            db.execute("CREATE TRIGGER reject BEFORE DELETE ON whitelist WHEN old.id=4 BEGIN SELECT RAISE(ABORT,'fixture reject'); END");db.commit()
        before=self.rows(self.db,'whitelist')
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('ROLLBACK',p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
    def test_purge_shared_sid_unknown_age_and_empty_plan(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO whitelist VALUES(4,'shared','secret','76561198000000002',date('now'),'user','Shared')")
            db.execute("INSERT INTO whitelist VALUES(5,'unknown','secret','76561198000000005',NULL,'user','Unknown')");db.commit()
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept','shared','unknown'])
        self.assertEqual(self.rows(self.db,'allowedsteamid'),[('76561198000000002',)])
        backups=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(list(self.db.parent.glob(self.db.name+'.pre-purge-*')),backups)
    def test_purge_backup_error_prevents_delete(self):
        helper=self.repo/'data/scripts/lib/account_safety.py'
        helper.write_text(helper.read_text().replace('def backup(db_path):','def backup(db_path):\n    raise OSError("fixture disk unavailable")'))
        before=self.rows(self.db,'whitelist')
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Sauvegarde SQLite impossible',p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
    def wait_for_purge_backup(self,process,sentinel,timeout=5):
        deadline=time.monotonic()+timeout
        while not sentinel.exists() and process.poll() is None and time.monotonic()<deadline:
            time.sleep(.03)
        self.assertTrue(sentinel.exists(),'purge did not reach the durable-backup sentinel')
        self.assertIsNone(process.poll(),'purge exited before the pre-DELETE interruption')
    def test_term_precondition_rejects_unreached_backup(self):
        # A live process alone proves nothing: this guard must fail when backup
        # never publishes its explicit sentinel (the previous test passed here).
        class Alive:
            def poll(self):return None
        with self.assertRaisesRegex(AssertionError,'did not reach'):
            self.wait_for_purge_backup(Alive(),self.base/'never-published',timeout=0)
    def test_purge_term_before_delete_preserves_rows(self):
        temporary=self.base/'tmp';temporary.mkdir();self.env['TMPDIR']=str(temporary)
        sentinel=self.base/'backup-published';self.env['ACCOUNT_BACKUP_SENTINEL']=str(sentinel)
        helper=self.repo/'data/scripts/lib/account_safety.py'
        original=helper.read_text()
        publication='os.rename(temporary,final,src_dir_fd=parent,dst_dir_fd=parent);os.fsync(parent)'
        self.assertIn(publication,original)
        worker="elif a.action=='verify-worker':verify_worker()"
        self.assertIn(worker,original)
        # Pause injected into the disposable copy only, gated on the backup
        # sentinel: it fires at the standalone verify-worker call the purge
        # script makes just before its DELETE transaction (not at the earlier
        # admission call). The interruption still hits a real purge, at the
        # same moment as before, without any test seam in production.
        helper.write_text(original.replace(publication,publication+"\n        Path(os.environ['ACCOUNT_BACKUP_SENTINEL']).write_text(str(path.parent/final))")
                          .replace(worker,"elif a.action=='verify-worker':time.sleep(30) if Path(os.environ.get('ACCOUNT_BACKUP_SENTINEL','/nonexistent')).exists() else None;verify_worker()"))
        before=self.rows(self.db,'whitelist');allowed=self.rows(self.db,'allowedsteamid')
        p=subprocess.Popen(['bash',str(self.repo/'data/scripts/admin/purgeInactivePlayers.sh')],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
        try:
            self.wait_for_purge_backup(p,sentinel)
            backup=Path(sentinel.read_text())
            self.assertEqual(self.rows(backup,'whitelist'),before)
            deadline=time.monotonic()+5
            observed=None
            while time.monotonic()<deadline and p.poll() is None:
                for candidate in Path('/proc').iterdir():
                    if not candidate.name.isdigit():continue
                    try:
                        fields=(candidate/'stat').read_text().rsplit(')',1)[1].split()
                        argv=(candidate/'cmdline').read_bytes().split(b'\0')
                        if int(fields[2])==p.pid and any(b'account_safety.py' in a for a in argv) and b'verify-worker' in argv:
                            observed=int(candidate.name);break
                    except (OSError,ValueError):continue
                if observed:break
                time.sleep(.005)
            self.assertIsNotNone(observed,'verify-worker child not running in purge process')
            os.killpg(p.pid,signal.SIGTERM);out,err=p.communicate(timeout=10)
            self.assertNotEqual(p.returncode,0,out+err)
            self.assertEqual(self.rows(self.db,'whitelist'),before)
            self.assertEqual(self.rows(self.db,'allowedsteamid'),allowed)
            self.assertEqual(list(temporary.glob('pz-purge-*.sql')),[])
            lock=self.runtime/'pzmanager/world.lock'
            with lock.open('rb') as probe:
                fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
            helper.write_text(original)
            again=self.invoke('purgeInactivePlayers.sh')
            self.assertEqual(again.returncode,0,again.stdout+again.stderr)
            self.assertIn('Purge terminée : 1 compte(s) retiré(s), 1 SteamID',again.stdout)
            self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept'])
        finally:
            if p.poll() is None:os.killpg(p.pid,signal.SIGKILL);p.communicate()
    def test_term_guard_rejects_worker_before_backup(self):
        helper=self.repo/'data/scripts/lib/account_safety.py'
        helper.write_text(helper.read_text().replace('def backup(db_path):','def backup(db_path):\n    time.sleep(30)'))
        with self.assertRaisesRegex(AssertionError,'did not reach the durable-backup sentinel'):
            self.test_purge_term_before_delete_preserves_rows()
    def test_purge_nominal_without_sid_third_authorization_and_counts(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO whitelist VALUES(4,'shared-stale','secret','76561198000000003','2000-01-01','user','Shared')")
            db.execute("INSERT INTO whitelist VALUES(5,'without-sid','secret',NULL,'2000-01-01','user','No sid')")
            db.execute("INSERT INTO whitelist VALUES(6,'unknown','secret','76561198000000006',NULL,'user','Unknown')")
            db.execute("INSERT INTO allowedsteamid VALUES('76561198000000003')")
            db.execute("INSERT INTO allowedsteamid VALUES('76561198000000099')");db.commit()
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Purge terminée : 3 compte(s) retiré(s), 1 SteamID désautorisé(s).',p.stdout)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept','unknown'])
        self.assertEqual(self.rows(self.db,'allowedsteamid'),[('76561198000000003',),('76561198000000099',)])
        self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
        files=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
        self.assertEqual(len(files),1,p.stdout+p.stderr)
        self.assertEqual(self.rows(files[0],'whitelist'),before)
    def freeze_purge_date(self):
        # Only the clock boundary is substituted in this disposable fixture.
        # Reads/deletes still execute the production SQL using real sqlite3.
        self.env['TZ']='UTC'
        self.executable(self.bin/'date', '''#!/usr/bin/env python3
import subprocess,sys
args=sys.argv[1:]
if '-d' in args:
 i=args.index('-d');relative=args[i+1];args=args[:i]+args[i+2:]
 when='2030-06-30 12:00:00 UTC '+relative
else:when='2030-06-30 12:00:00'
sys.exit(subprocess.call(['/usr/bin/date','--date',when,*args]))
''')
        self.executable(self.bin/'sqlite3', '''#!/usr/bin/env python3
import os,sys
args=[a.replace("date('now'", "date('2030-06-30'") for a in sys.argv[1:]]
os.execv('/usr/bin/sqlite3',['/usr/bin/sqlite3',*args])
''')
    def test_purge_days_boundary_and_existing_ledger(self):
        self.freeze_purge_date()
        fixtures=[(1,'admin','2000-01-01'),(2,'connection-old','2030-05-30'),(3,'connection-boundary','2030-05-31'),(4,'connection-recent','2030-06-01'),(5,'ledger-old',None),(6,'ledger-boundary',None),(7,'ledger-recent',None),(8,'unknown-age',None)]
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('DELETE FROM whitelist');db.execute('DELETE FROM allowedsteamid')
            for identity,name,last in fixtures:
                db.execute('INSERT INTO whitelist VALUES(?,?,?,?,?,?,?)',(identity,name,'secret',None,last,'admin' if name=='admin' else 'user',name))
            db.commit()
        ledger=self.base/'ledger.csv'
        existing='# username;steamid;created_at\nledger-old;;2030-05-31 11:59:59\nledger-boundary;;2030-05-31 12:00:00\nledger-recent;;2030-05-31 12:00:01\n'
        ledger.write_text(existing)
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        default=self.invoke('purgeInactivePlayers.sh','--dry-run')
        self.assertEqual(default.returncode,0,default.stdout+default.stderr)
        self.assertIn('Aucun compte inactif',default.stdout)
        self.assertEqual(ledger.read_text(),existing)
        preview=self.invoke('purgeInactivePlayers.sh','--dry-run','--days','30')
        self.assertEqual(preview.returncode,0,preview.stdout+preview.stderr)
        self.assertIn('2 compte(s) inactif(s)',preview.stdout)
        self.assertIn('connection-old : compte supprimé',preview.stdout)
        self.assertIn('ledger-old : compte supprimé',preview.stdout)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertEqual(ledger.read_text(),existing)
        p=self.invoke('purgeInactivePlayers.sh','--days=30')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Purge terminée : 2 compte(s) retiré(s), 0 SteamID désautorisé(s).',p.stdout)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','connection-boundary','connection-recent','ledger-boundary','ledger-recent','unknown-age'])
        self.assertTrue(ledger.read_text().startswith(existing),'pre-existing ledger entries changed')
        self.assertIn('unknown-age;;2030-06-30 12:00:00',ledger.read_text())
        self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_purge_readonly_ledger_parent_skips_creation_date_init(self):
        # Production au démarrage confiné : data/ est en lecture seule
        # (ProtectSystem=strict), mais <parent>/pzmanager existe déjà.
        # La purge ne doit pas appeler creationDateInit.sh (son chmod du
        # verrou y échoue en EROFS) : elle le dit, et poursuit sans toucher
        # ni au registre ni à la base. Vrai montage lecture seule requis.
        ledger_parent=self.base/'ledger-data';ledger_parent.mkdir(mode=0o700)
        (ledger_parent/'pzmanager').mkdir(mode=0o700)
        ledger=ledger_parent/'whitelistLedger.csv'
        initial=b'# username;steamid;created_at (ne jamais modifier une ligne existante)\nadmin;76561198000000001;2000-01-01\n'
        ledger.write_bytes(initial);ledger.chmod(0o600)
        env_path=self.repo/'.env'
        env_path.write_text(env_path.read_text().replace(shlex.quote(str(self.base/'ledger.csv')),shlex.quote(str(ledger))))
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('DELETE FROM whitelist');db.execute('DELETE FROM allowedsteamid')
            db.execute("INSERT INTO whitelist VALUES(1,'admin','a','76561198000000001','2000-01-01','admin','Admin')")
            db.execute("INSERT INTO whitelist VALUES(2,'kept','x','76561198000000003',date('now'),'user','Kept')")
            db.execute("INSERT INTO whitelist VALUES(3,'never-connected','secret','76561198000000006',NULL,'user','Never')")
            db.commit()
        wrapper=self.base/'readonly-parent.sh'
        wrapper.write_text("#!/usr/bin/env bash\nset -u\nparent=\"$1\";shift\nmount --bind \"$parent\" \"$parent\" || exit 99\nmount -o remount,ro,bind \"$parent\" || exit 99\n[[ ! -w \"$parent\" ]] || exit 99\nexec \"$@\"\n")
        wrapper.chmod(0o700)
        def in_readonly_namespace(*command):
            return subprocess.run(['unshare','--mount','--propagation','private','bash',str(wrapper),str(ledger_parent),*command],env=self.env,text=True,capture_output=True,timeout=30)
        probe=in_readonly_namespace('true')
        if probe.returncode!=0:
            raison='montage lecture seule impossible ici, scénario non exécuté : '+(probe.stdout+probe.stderr).strip()
            print('SKIP: '+raison,flush=True)
            self.skipTest(raison)
        # Cas témoin, parent inscriptible : creationDateInit.sh est appelé
        # et complète le registre (le compte jamais connecté y entre).
        control=self.invoke('purgeInactivePlayers.sh')
        control_out=control.stdout+control.stderr
        self.assertEqual(control.returncode,0,control_out)
        self.assertIn('never-connected;',ledger.read_text())
        self.assertNotIn('Parent du registre non inscriptible ici',control_out)
        self.assertNotIn('Verrou du registre non sûr',control_out)
        self.assertNotIn('registre des dates non mis à jour',control_out)
        # Même état initial, parent du registre rendu en lecture seule par
        # un vrai montage : la purge saute la mise à jour du registre.
        ledger.write_bytes(initial)
        db_before=self.db.read_bytes();rows_before=self.rows(self.db,'whitelist')
        readonly=in_readonly_namespace('bash',str(self.repo/'data/scripts/admin/purgeInactivePlayers.sh'))
        readonly_out=readonly.stdout+readonly.stderr
        self.assertEqual(readonly.returncode,0,readonly_out)
        self.assertIn('Parent du registre non inscriptible ici',readonly_out)
        self.assertNotIn('Verrou du registre non sûr',readonly_out)
        self.assertNotIn('registre des dates non mis à jour',readonly_out)
        self.assertIn('Aucun compte inactif à purger.',readonly_out)
        self.assertEqual(ledger.read_bytes(),initial)
        self.assertEqual(self.db.read_bytes(),db_before)
        self.assertEqual(self.rows(self.db,'whitelist'),rows_before)
        # Même parent canonique en lecture seule, mais registre configuré
        # via un lien symbolique dans un répertoire inscriptible : c'est le
        # parent du registre résolu (readlink -m) qui doit être testé, pas
        # celui du lien — sinon creationDateInit.sh échouerait dans son
        # verrou malgré le lien inscriptible.
        link_dir=self.base/'ledger-link';link_dir.mkdir(mode=0o700)
        link=link_dir/'whitelistLedger.csv';link.symlink_to(ledger)
        env_path.write_text(env_path.read_text().replace(shlex.quote(str(ledger)),shlex.quote(str(link))))
        linked=in_readonly_namespace('bash',str(self.repo/'data/scripts/admin/purgeInactivePlayers.sh'))
        linked_out=linked.stdout+linked.stderr
        self.assertEqual(linked.returncode,0,linked_out)
        self.assertIn('Parent du registre non inscriptible ici',linked_out)
        self.assertNotIn('Verrou du registre non sûr',linked_out)
        self.assertNotIn('registre des dates non mis à jour',linked_out)
        self.assertEqual(ledger.read_bytes(),initial)
        self.assertEqual(self.db.read_bytes(),db_before)
        self.assertEqual(self.rows(self.db,'whitelist'),rows_before)
    def test_purge_keeps_invalid_dates_and_accepts_native_calendar_dates(self):
        self.check_purge_calendar_dates()
    def test_interactive_purge_keeps_invalid_calendar_dates(self):
        self.check_purge_calendar_dates(manual=True)
    def check_purge_calendar_dates(self,manual=False):
        self.freeze_purge_date()
        invalid=['0','1900-99-99','1900-02-29','2000-02-30','2001-04-31',
                 '2000-00-01','2000-01-00','2000-13-01','2000-01-32',
                 '2000-01-01 24:00:00','2000-01-01 12:60:00',
                 '2000-01-01 12:00:60','2000-1-01','2000-01-01 trailing',
                 '2000-01-01T12:00:00','2000-01-01 1:00:00']
        old=['1900-01-01','2000-02-29','2028-02-29 23:59:59','2000-01-01 00:00:00']
        kept=['2032-02-29','2032-02-29 23:59:59','2030-05-31','2030-05-31 12:00:00',None,'']
        fixtures=[('admin','1900-01-01')]
        ledger=['# username;steamid;created_at']
        for i,value in enumerate(invalid+old+kept):
            fixtures.append((f'connection-{i}',value))
            fixtures.append((f'ledger-{i}',None))
            ledger_value='2030-05-31 12:00:00' if value=='2030-05-31' else value
            ledger.append(f'ledger-{i};;{ledger_value or ""}')
        expected=[name for name,last in fixtures if name=='admin' or int(name.split('-')[1]) not in range(len(invalid),len(invalid)+len(old))]
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('DELETE FROM whitelist');db.execute('DELETE FROM allowedsteamid')
            for identity,(name,last) in enumerate(fixtures,1):
                db.execute('INSERT INTO whitelist VALUES(?,?,?,?,?,?,?)',(identity,name,'secret',None,last,'user',name))
            db.commit()
        ledger_path=self.base/'ledger.csv';existing='\n'.join(ledger)+'\n';ledger_path.write_text(existing)
        before=self.rows(self.db,'whitelist')
        preview=self.invoke('purgeInactivePlayers.sh','--dry-run','--days','30')
        self.assertEqual(preview.returncode,0,preview.stdout+preview.stderr)
        self.assertIn(f'{2*len(old)} compte(s) inactif(s)',preview.stdout)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertEqual(ledger_path.read_text(),existing)
        result=(self.invoke('manageWhitelist.sh','purge','30j','--delete',input='oui\n')
                if manual else self.invoke('purgeInactivePlayers.sh','--days','30'))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],expected)
        self.assertTrue(ledger_path.read_text().startswith(existing))

    def test_purge_invalid_days_and_benign_bad_record_refused(self):
        before=self.rows(self.db,'whitelist')
        invalid=self.invoke('purgeInactivePlayers.sh','--days','not-a-number')
        self.assertNotEqual(invalid.returncode,0,invalid.stdout+invalid.stderr)
        self.assertIn('--days attend un nombre de jours',invalid.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE whitelist SET username=? WHERE id=2',('benign\nmultiline',));db.commit()
        before=self.rows(self.db,'whitelist')
        malformed=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(malformed.returncode,0,malformed.stdout+malformed.stderr)
        self.assertRegex(malformed.stderr,'Registre incohérent|Ligne inattendue')
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
    def test_purge_wal_backup_includes_committed_pages(self):
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("INSERT INTO whitelist VALUES(4,'wal-old','secret','76561198000000004','2000-01-01','user','Wal')");writer.commit()
            before=self.rows(self.db,'whitelist')
            p=self.invoke('purgeInactivePlayers.sh')
            self.assertEqual(p.returncode,0,p.stdout+p.stderr)
            files=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
            self.assertEqual(len(files),1,p.stdout+p.stderr)
            self.assertEqual(self.rows(files[0],'whitelist'),before)
    def test_purge_pending_transaction_refused(self):
        staging=self.base/'staging';shutil.copytree(self.world,staging)
        helper=self.repo/'data/scripts/lib/world_transaction.py'
        p=subprocess.run(['python3',str(helper),'begin','--world',str(self.world),'--kind','fixture','--recovery',str(self.base/'recovery'),'--after-tree',str(staging)],env=self.env,capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
        before=self.rows(self.db,'whitelist')
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('unfinished',p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
    def test_start_pre_broker_preserves_parent_lock(self):
        self.run_start_pre_purge()
    def test_start_pre_backup_error_keeps_parent_lock_and_data(self):
        self.run_start_pre_purge(backup_fails=True)
    def run_start_pre_purge(self,backup_fails=False):
        before=self.rows(self.db,'whitelist')
        if backup_fails:
            helper=self.repo/'data/scripts/lib/account_safety.py'
            helper.write_text(helper.read_text().replace('def backup(db_path):','def backup(db_path):\n    raise OSError("fixture disk unavailable")'))
        private=self.runtime/'pzmanager';private.mkdir(mode=0o700)
        lock=private/'world.lock';ready=self.base/'ready';release=self.base/'release';token=self.base/'token'
        helper=self.repo/'data/scripts/internal/writing_start_admission.py'
        script='''set -euo pipefail
source "$(dirname "$2")/../lib/common.sh"
source_env
exec 201>"$1"
chmod 600 "$1"
flock -n 201
python3 "$2" prepare --lock-path "$1" --pid "$$" --fd 201 --unit zomboid.service > "$3"
touch "$4"
while [[ ! -f "$5" ]]; do sleep .02; done
python3 "$2" clear --lock-path "$1" --token "$(cat "$3")"
'''
        owner=subprocess.Popen(['bash','-c',script,'bash',str(lock),str(helper),str(token),str(ready),str(release)],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(150):
                if ready.exists():break
                if owner.poll() is not None:break
                time.sleep(.03)
            self.assertTrue(ready.exists(),'broker fixture failed')
            self.set_state('activating','start-pre',0,os.getpid())
            p=self.invoke('purgeInactivePlayers.sh')
            if backup_fails:
                self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertIn('Sauvegarde SQLite impossible',p.stderr)
                self.assertEqual(self.rows(self.db,'whitelist'),before)
                self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
            else:
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept'])
                backups=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
                self.assertEqual(len(backups),1,p.stdout+p.stderr)
                self.assertEqual(self.rows(backups[0],'whitelist'),before)
            with lock.open('rb') as probe:
                with self.assertRaises(BlockingIOError):fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
            release.touch();out,err=owner.communicate(timeout=8)
            self.assertEqual(owner.returncode,0,out+err)
        finally:
            if owner.poll() is None:
                release.touch()
                try:owner.communicate(timeout=8)
                except subprocess.TimeoutExpired:owner.kill();owner.communicate()
    def test_remove_read_error_fails_closed(self):
        before=self.rows(self.db,'whitelist')
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('ALTER TABLE whitelist RENAME TO unreadable_whitelist');db.commit()
        p=self.invoke('manageWhitelist.sh','remove-account','old','--dry-run')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'unreadable_whitelist'),before)
    def test_remove_benign_multiline_and_duplicate_targets(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE whitelist SET username=? WHERE id=2',('multi\nline',));db.commit()
        chars=self.rows(self.players,'networkPlayers')
        p=self.invoke('manageWhitelist.sh','remove-account','multi\nline','76561198000000002','multi\nline')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept'])
        self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_rename_atomic_second_update_error(self):
        with closing(sqlite3.connect(self.players)) as db:
            db.execute("CREATE TRIGGER reject BEFORE UPDATE ON networkPlayers BEGIN SELECT RAISE(ABORT,'fixture reject'); END");db.commit()
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        p=self.invoke('manageWhitelist.sh','rename-account','old',"new'世界")
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before);self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_rename_selects_configured_world_among_multiple(self):
        # The foreign save is created first, as it was for the legacy find|head.
        configured=self.world/'Saves/Multiplayer'/self.db.stem/'players.db'
        configured.parent.mkdir()
        with closing(sqlite3.connect(configured)) as db:
            db.executescript("CREATE TABLE networkPlayers(id INTEGER PRIMARY KEY,username TEXT); INSERT INTO networkPlayers VALUES(1,'old'); INSERT INTO networkPlayers VALUES(2,'configured-sentinel');");db.commit()
        foreign_before=self.rows(self.players,'networkPlayers')
        p=self.invoke('manageWhitelist.sh','rename-account','old','new')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist')[1][1],'new')
        self.assertEqual(self.rows(configured,'networkPlayers'),[(1,'new'),(2,'configured-sentinel')])
        self.assertEqual(self.rows(self.players,'networkPlayers'),foreign_before)
    def test_rename_ambiguous_world_refuses_all_mutations(self):
        another=self.world/'Saves/Multiplayer/another/players.db'
        another.parent.mkdir();shutil.copy2(self.players,another)
        before=self.rows(self.db,'whitelist')
        first=self.rows(self.players,'networkPlayers');second=self.rows(another,'networkPlayers')
        p=self.invoke('manageWhitelist.sh','rename-account','old','new')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('Multiple character databases',p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertEqual(self.rows(self.players,'networkPlayers'),first)
        self.assertEqual(self.rows(another,'networkPlayers'),second)
    def test_rename_without_character_database_keeps_account_only_case(self):
        self.players.unlink()
        p=self.invoke('manageWhitelist.sh','rename-account','old','new')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist')[1][1],'new')
        self.assertFalse(self.players.exists())
    def test_rename_nominal(self):
        p=self.invoke('manageWhitelist.sh','rename-account','old',"new'世界")
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist')[1][1],"new'世界")
        self.assertEqual(self.rows(self.players,'networkPlayers')[0][1],"new'世界")
    def test_rename_wal_refused(self):
        with closing(sqlite3.connect(self.players)) as db:db.execute('PRAGMA journal_mode=WAL')
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        p=self.invoke('manageWhitelist.sh','rename-account','old','new')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before);self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_force_active_dry_run_is_read_only(self):
        self.set_state('active','running',1234,0)
        before=self.rows(self.db,'whitelist')
        p=self.invoke('purgeInactivePlayers.sh','--force','--dry-run')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertFalse((self.base/'ledger.csv').exists())
        self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
    def test_force_active_cannot_mutate(self):
        self.set_state('active','running',1234,0)
        before=self.rows(self.db,'whitelist')
        p=self.invoke('purgeInactivePlayers.sh','--force')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
    def test_manual_purge_has_faithful_backup(self):
        before=self.rows(self.db,'whitelist');chars=self.rows(self.players,'networkPlayers')
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept'])
        files=list(self.db.parent.glob(self.db.name+'.pre-purge-*'))
        self.assertEqual(len(files),1,p.stdout+p.stderr)
        self.assertEqual(self.rows(files[0],'whitelist'),before)
        self.assertEqual(self.rows(self.players,'networkPlayers'),chars)
    def test_foreign_states_and_fake_fd_refused(self):
        before=self.rows(self.db,'whitelist')
        private=self.runtime/'pzmanager';private.mkdir(mode=0o700)
        self.held=(private/'world.lock').open('w')
        self.addCleanup(self.held.close)
        fcntl.flock(self.held,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for state in [('activating','start-pre',0,999999),('deactivating','stop',0,0),('inactive','dead',1234,0),('failed','failed',0,0)]:
            self.set_state(*state)
            p=self.invoke('purgeInactivePlayers.sh','--force')
            self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
            self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.set_state('inactive','dead',0,0)
        occupied=self.invoke('purgeInactivePlayers.sh')
        self.assertNotEqual(occupied.returncode,0,occupied.stdout+occupied.stderr)
        self.assertIn('world operation is already running',occupied.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)
        self.assertFalse(list(self.db.parent.glob(self.db.name+'.pre-purge-*')))
        self.env.update(PZ_WORLD_LOCK_FD='9999',PZ_WORLD_LOCK_DEPTH='1',PZ_WORLD_LOCK_FILE=str(private/'world.lock'))
        p=self.invoke('purgeInactivePlayers.sh','--admitted-worker')
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.rows(self.db,'whitelist'),before)

    def test_account_previews_hot_journal_preserve_sources(self):
        import hashlib
        for args,characters in [(('remove-account','old','--dry-run'),False),(('rename-account','old','new','--dry-run'),False),(('rename-account','old','new','--dry-run'),True)]:
            with self.subTest(args=args,characters=characters):
                case=Accounts();case.setUp()
                try:
                    path=case.players if characters else case.db
                    statement="UPDATE networkPlayers SET username=? WHERE id=1" if characters else "UPDATE whitelist SET password=? WHERE id=2"
                    code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('PRAGMA cache_size=1');d.execute('BEGIN IMMEDIATE');d.execute(sys.argv[2],('X'*200000,));os._exit(99)"
                    crashed=subprocess.run(['python3','-c',code,str(path),statement],env=case.env,capture_output=True,text=True,timeout=10)
                    self.assertEqual(crashed.returncode,99,crashed.stderr)
                    def image():
                        return {str(db)+suffix:hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for db in (case.db,case.players) for suffix in ('','-journal','-wal','-shm') for p in [Path(str(db)+suffix)]}
                    before=image();result=case.whitelist_cli(*args)
                    self.assertEqual(image(),before,'preview mutated SQLite source: '+result.stdout+result.stderr)
                    self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('recovery',result.stderr)
                    self.assertNotIn("Rien n'a été modifié",result.stdout)
                finally:case.tearDown()

    def test_account_previews_clean_cli(self):
        for args in [('remove-account','old','--dry-run'),('rename-account','old','new','--dry-run')]:
            before={p:p.read_bytes() for p in self.world.rglob('*') if p.is_file()}
            result=self.whitelist_cli(*args)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn("Rien n'a été modifié",result.stdout)
            self.assertEqual({p:p.read_bytes() for p in self.world.rglob('*') if p.is_file()},before)

    def preview_helper(self,code):
        prefix="import sys,os,sqlite3,subprocess,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import account_safety as a;db=Path(sys.argv[2]);players=Path(sys.argv[3]);"
        return subprocess.run(['python3','-c',prefix+code,str(self.repo/'data/scripts/lib'),str(self.db),str(self.players)],
            env=dict(self.env,PZ_SOURCE_DIR=str(self.world),TMPDIR=str(self.world)),capture_output=True,text=True,timeout=20)

    def preview_image(self):
        # Never open/close source in the SQLite lock holder: POSIX locks are per process.
        code="import sys,hashlib,json;from pathlib import Path;print(json.dumps({str(p):(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ctime_ns) if p.exists() else None for db in sys.argv[1:] for suffix in ('','-journal','-wal','-shm') for p in [Path(db+suffix)]}))"
        return subprocess.check_output(['python3','-c',code,str(self.db),str(self.players)],env=self.env,text=True,timeout=10)

    def test_account_previews_wal_commits_and_residual_tail(self):
        for missing_shm in (False,True):
            case=Accounts();case.setUp();connections=[]
            try:
                for path,table in [(case.db,'whitelist'),(case.players,'networkPlayers')]:
                    if missing_shm:
                        code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('PRAGMA journal_mode=WAL');d.execute('UPDATE '+sys.argv[2]+\" SET username='wal-old' WHERE username='old'\");d.commit();os._exit(99)"
                        result=subprocess.run(['python3','-c',code,str(path),table],env=case.env,capture_output=True,text=True,timeout=10)
                        self.assertEqual(result.returncode,99,result.stderr);Path(str(path)+'-shm').unlink(missing_ok=True)
                    else:
                        d=sqlite3.connect(path,timeout=0);connections.append(d);d.execute('PRAGMA journal_mode=WAL')
                        d.execute('UPDATE '+table+" SET username='wal-old' WHERE username='old'");d.commit()
                    with Path(str(path)+'-wal').open('ab') as tail:tail.write(b'residual-tail')
                before=case.preview_image()
                for args in [('remove-account','wal-old','--dry-run'),('rename-account','wal-old','new','--dry-run')]:
                    result=case.whitelist_cli(*args)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('wal-old',result.stdout)
                    if args[0]=='rename-account':self.assertIn('1 personnage(s)',result.stdout)
                    self.assertEqual(case.preview_image(),before)
            finally:
                for d in connections:d.close()
                case.tearDown()

    def test_account_preview_existing_locks_refused(self):
        for path in (self.db,self.players):
            for begin in ('BEGIN EXCLUSIVE','BEGIN IMMEDIATE'):
                with closing(sqlite3.connect(path,timeout=0)) as writer:
                    writer.execute(begin);before=self.preview_image()
                    result=self.whitelist_cli('rename-account','old','new','--dry-run')
                    self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('locked',result.stderr);self.assertEqual(self.preview_image(),before);writer.rollback()

    def _wal_guard_probe(self,late_open):
        connections=[]
        try:
            for path,table in [(self.db,'whitelist'),(self.players,'networkPlayers')]:
                d=sqlite3.connect(path,timeout=0);connections.append(d);d.execute('PRAGMA journal_mode=WAL')
                d.execute('UPDATE '+table+" SET username='old' WHERE username='old'");d.commit()
            code=r'''
import contextlib,io,select
late_open=LATE_OPEN
image_script="""import hashlib,json,sys
from pathlib import Path
result={}
for db in sys.argv[1:]:
 for suffix in ('','-journal','-wal','-shm'):
  p=Path(db+suffix)
  if not p.exists():result[str(p)]=None;continue
  s=p.stat()
  result[str(p)]=[hashlib.sha256(p.read_bytes()).hexdigest(),[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]]
print(json.dumps(result))
"""
actor_script="""import json,sqlite3,sys
with sqlite3.connect(sys.argv[1],timeout=0) as db:
 db.execute('SELECT COUNT(*) FROM sqlite_master').fetchall()
 print(json.dumps({'ready':True,'transaction':db.in_transaction}),flush=True)
 for line in sys.stdin:
  op=line.strip()
  if op=='quit':break
  try:
   if op=='begin':
    db.execute('BEGIN IMMEDIATE');db.rollback();result={'op':op,'status':'ok'}
   elif op=='checkpoint':result={'op':op,'rows':db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()}
   else:raise AssertionError('unknown operation: '+op)
  except sqlite3.Error as error:
   result={'op':op,'status':'error','code':error.sqlite_errorcode,'error':str(error)}
  result['transaction']=db.in_transaction
  print(json.dumps(result),flush=True)
"""
def image():
 result=subprocess.run([sys.executable,'-c',image_script,str(db),str(players)],capture_output=True,text=True,timeout=5,check=True)
 return json.loads(result.stdout)
def receive(process):
 assert select.select([process.stdout],[],[],5)[0],('actor timeout',process.poll())
 line=process.stdout.readline()
 assert line,('actor exited',process.poll())
 return json.loads(line)
def start(path):
 process=subprocess.Popen([sys.executable,'-c',actor_script,str(path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 actors.append(process)
 assert receive(process)=={'ready':True,'transaction':False}
 return process
def request(process,op):
 assert process.poll() is None,('actor died',process.returncode)
 process.stdin.write(op+'\n');process.stdin.flush()
 answer=receive(process)
 assert answer['op']==op and answer['transaction'] is False,answer
 return answer
def verify(answer,op,blocked):
 if op=='begin':
  if blocked:assert answer.get('status')=='error' and answer['code'] & 255 in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED),answer
  else:assert answer.get('status')=='ok',answer
 else:
  rows=answer.get('rows')
  assert isinstance(rows,list) and len(rows)==1 and len(rows[0])==3 and all(type(n) is int for n in rows[0]),answer
  assert rows[0][0]==(1 if blocked else 0),answer
actors=[];events=[];opens=0;final_seen=False
original=a.sqlite3.connect;check=a._check_preview_sources
output=io.StringIO();outcome=None
try:
 persistent=[] if late_open else [start(path) for path in (db,players)]
 # Opening/initializing persistent SQLite clients (including root fchown) is
 # complete before BOTH this baseline and the product's source inventory.
 baseline=image()
 def probe(phase,blocked=True):
  answers=[]
  for index,path in enumerate((db,players)):
   for op in ('begin','checkpoint'):
    before=image() if late_open else None
    process=start(path) if late_open else persistent[index]
    answer=request(process,op);verify(answer,op,blocked);answers.append(answer)
    if late_open:
     after=image()
     for name,old in before.items():
      new=after[name]
      assert (old is None and new is None) or (old is not None and new is not None and old[0]==new[0] and old[1][:-1]==new[1][:-1]),(name,old,new)
  assert len(answers)==4,answers
  events.append(phase)
 def connect(*args,**kwargs):
  global opens
  private=original(*args,**kwargs);opens+=1
  try:
   if not late_open or opens==1:probe('private-'+str(opens))
   return private
  except BaseException:
   private.close();raise
 def checked(sources):
  global final_seen
  # The production call after two successful private opens is the common
  # final validation; earlier copy validations occur with opens == 0 or 1.
  if not late_open and opens==2:
   assert not final_seen
   probe('final');final_seen=True
  return check(sources)
 a.sqlite3.connect=connect;a._check_preview_sources=checked
 with contextlib.redirect_stdout(output):
  try:a.rename_plan(db,players,'old','new')
  except ValueError as error:
   assert type(error) is ValueError,type(error)
   outcome=str(error)
 after=image()
 if late_open:
  changed={name for name in baseline if baseline[name]!=after[name]}
  for name,old in baseline.items():
   new=after[name]
   assert (old is None and new is None) or (old is not None and new is not None and old[0]==new[0] and old[1][:-1]==new[1][:-1]),(name,old,new)
  assert events==['private-1'],events
  if changed:
   assert outcome is not None and outcome.startswith('SQLite source changed during preview: '),outcome
   assert outcome.removeprefix('SQLite source changed during preview: ') in changed,(outcome,changed)
   assert output.getvalue()=='',output.getvalue()
  else:assert outcome is None and output.getvalue()=='1 1\n',(outcome,output.getvalue())
 else:
  assert outcome is None and output.getvalue()=='1 1\n',(outcome,output.getvalue())
  assert opens==2 and final_seen and events==['private-1','private-2','final'],(opens,final_seen,events)
  assert after==baseline,(baseline,after)
  probe('released',blocked=False)
 print(json.dumps({'late_open':late_open,'events':events,'private_opens':opens,'outcome':outcome or '1 1','metadata_changed':sorted(changed) if late_open else []}),flush=True)
finally:
 a.sqlite3.connect=original;a._check_preview_sources=check
 for process in actors:
  if process.poll() is None:process.terminate()
  try:process.communicate(timeout=5)
  except subprocess.TimeoutExpired:process.kill();process.communicate(timeout=5)
'''.replace('LATE_OPEN',repr(late_open))
            result=self.preview_helper(code)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            observation=json.loads(result.stdout)
            self.assertEqual(observation['late_open'],late_open)
            print('WAL_GUARD_OBSERVATION='+json.dumps(observation),flush=True)
            if not late_open:
                for path in (self.db,self.players):
                    with closing(sqlite3.connect(path,timeout=0)) as writer:
                        writer.execute('BEGIN IMMEDIATE')
                        refused=self.preview_helper("a.rename_plan(db,players,'old','new')")
                        self.assertNotEqual(refused.returncode,0,refused.stdout+refused.stderr)
                        self.assertIn('locked',refused.stderr);writer.rollback()
        finally:
            for d in connections:d.close()

    def test_account_preview_two_wal_guards_block_writers_and_checkpoints(self):
        self._wal_guard_probe(late_open=False)

    def test_account_preview_late_wal_clients_revalidate_metadata(self):
        self._wal_guard_probe(late_open=True)

    def test_account_preview_active_checkpoint_refused(self):
        with closing(sqlite3.connect(self.db,timeout=0)) as writer,closing(sqlite3.connect(self.db,timeout=0)) as reader:
            writer.execute('PRAGMA journal_mode=WAL');writer.execute("UPDATE whitelist SET password='first' WHERE id=2");writer.commit()
            reader.execute('BEGIN');reader.execute('SELECT * FROM whitelist').fetchall()
            writer.execute("UPDATE whitelist SET password='second' WHERE id=2");writer.commit()
            code="import sqlite3,sys;d=sqlite3.connect(sys.argv[1],timeout=10);print('ready',flush=True);print(d.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall())"
            checkpoint=subprocess.Popen(['python3','-c',code,str(self.db)],env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                self.assertEqual(checkpoint.stdout.readline().strip(),'ready')
                probe="import os,fcntl,sys;fd=os.open(sys.argv[1]+'-shm',os.O_RDONLY);fcntl.lockf(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)"
                for attempt in range(30):
                    observed=subprocess.run(['python3','-c',probe,str(self.db)],env=self.env,capture_output=True,text=True,timeout=10)
                    if observed.returncode and 'BlockingIOError' in observed.stderr:break
                else:self.fail('active checkpoint lock not observed')
                before=self.preview_image();result=self.whitelist_cli('rename-account','old','new','--dry-run')
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn('locked',result.stderr);self.assertEqual(self.preview_image(),before)
            finally:checkpoint.terminate();checkpoint.communicate(timeout=10);reader.rollback()

    def test_account_preview_existing_sidecar_changes_refused(self):
        for suffix in ('-wal','-shm'):
            for change in ('remove','replace'):
                case=Accounts();case.setUp()
                try:
                    sidecar=Path(str(case.db)+suffix);sidecar.write_bytes(b'initial')
                    hook="side=Path(str(db)+"+repr(suffix)+");side.unlink()"+('' if change=='remove' else ";side.write_bytes(b'replaced')")
                    code="original=a.os.pread\nchanged=False\ndef read(fd,size,offset):\n global changed\n if not changed:\n  changed=True\n  "+hook+"\n return original(fd,size,offset)\na.os.pread=read\na.remove(db,['old'],True)"
                    result=case.preview_helper(code);self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                    self.assertIn('changed',result.stderr);self.assertNotIn('plan',result.stdout)
                finally:case.tearDown()

    def test_account_preview_changes_and_aliases_refused(self):
        hooks=["Path(str(db)+'-shm').write_bytes(b'new')", "db.write_bytes(db.read_bytes())", "(db.parent.rename(str(db.parent)+'.old'),Path(db.parent).mkdir(),__import__('shutil').copyfile(Path(str(db.parent)+'.old')/db.name,db))"]
        for hook in hooks:
            case=Accounts();case.setUp()
            try:
                code='''
original=a.os.pread
changed=False
def read(fd,size,offset):
 global changed
 if not changed:
  changed=True
  HOOK
 return original(fd,size,offset)
a.os.pread=read
a.remove(db,['old'],True)
'''.replace('HOOK',hook)
                result=case.preview_helper(code);self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn('changed',result.stderr);self.assertNotIn('plan',result.stdout)
            finally:case.tearDown()
        result=self.preview_helper("a.rename_plan(db,db,'old','new')")
        self.assertNotEqual(result.returncode,0);self.assertIn('Aliased',result.stderr)
        Path(str(self.db)+'-wal').symlink_to(self.players)
        result=self.whitelist_cli('remove-account','old','--dry-run');self.assertNotEqual(result.returncode,0)
        Path(str(self.db)+'-wal').unlink()
        os.link(self.players,Path(str(self.db)+'-wal'))
        result=self.whitelist_cli('remove-account','old','--dry-run');self.assertNotEqual(result.returncode,0)
        Path(str(self.db)+'-wal').unlink()

    def test_account_preview_private_temp_short_writes_and_cleanup(self):
        before=self.preview_image()
        code='''
original=a.os.write
created=[]
connect=a.sqlite3.connect
root=Path(os.environ['PZ_SOURCE_DIR']).resolve()
def opened(path,*args,**kwargs):
 p=Path(path);assert not p.resolve().is_relative_to(root),p
 assert p.parent.stat().st_mode & 0o777==0o700
 assert p.stat().st_mode & 0o777==0o600
 created.append(p.parent)
 return connect(path,*args,**kwargs)
def short(fd,data):return original(fd,data[:7])
a.os.write=short;a.sqlite3.connect=opened
fds=len(list(Path('/proc/self/fd').iterdir()))
a.remove(db,['old'],True)
assert created and all(not p.exists() for p in created)
assert len(list(Path('/proc/self/fd').iterdir()))==fds
'''
        result=self.preview_helper(code);self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(self.preview_image(),before)
        for target,failure in [("a.os.write","OSError(28,'No space left on device')"),("a.os.write","KeyboardInterrupt()"),("a.sqlite3.connect","sqlite3.OperationalError('fixture read failed')")]:
            code='''
created=[]
original=a.tempfile.TemporaryDirectory
class Temporary(original):
 def __enter__(self):
  path=super().__enter__();created.append(Path(path));return path
a.tempfile.TemporaryDirectory=Temporary
def fail(*args,**kwargs):raise FAILURE
TARGET=fail
fds=len(list(Path('/proc/self/fd').iterdir()))
try:a.remove(db,['old'],True)
except (OSError,KeyboardInterrupt,sqlite3.Error):pass
else:raise AssertionError('expected failure')
assert created and all(not p.exists() for p in created)
assert len(list(Path('/proc/self/fd').iterdir()))==fds
'''.replace('FAILURE',failure).replace('TARGET',target)
            result=self.preview_helper(code);self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(self.preview_image(),before)

    def test_account_previews_persist_cold_and_active_fallback(self):
        with closing(sqlite3.connect(self.db)) as d:
            d.execute('PRAGMA journal_mode=PERSIST');d.execute("UPDATE whitelist SET password='persist' WHERE id=2");d.commit()
        self.assertGreater(Path(str(self.db)+'-journal').stat().st_size,0)
        for active in (False,True):
            if active:self.set_state('active','running',999999,0)
            for command in ('remove-account','rename-account'):
                args=[command,'old']+(['new'] if command=='rename-account' else [])+([] if active else ['--dry-run'])
                before=self.preview_image();result=self.whitelist_cli(*args)
                self.assertEqual(result.returncode==0,not active,result.stdout+result.stderr)
                self.assertIn('plan',result.stdout);self.assertEqual(self.preview_image(),before)

    def test_account_readers_hot_and_clean_sources_unchanged(self):
        for hot in (False,True):
            for surface in ('auto-active','auto-inactive','list','manual-purge'):
                with self.subTest(hot=hot,surface=surface):
                    case=Accounts();case.setUp()
                    try:
                        ledger=case.base/'ledger.csv';ledger.write_text('# historical\nadmin;;1998-01-01\nold;;1998-01-01\nkept;;1998-01-01\n');csv=ledger.read_bytes()
                        if surface!='auto-inactive':case.set_state('active','running',999999,0)
                        if hot:
                            code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('PRAGMA cache_size=1');d.execute('BEGIN IMMEDIATE');d.execute(\"UPDATE whitelist SET password=? WHERE id=2\",('X'*200000,));os._exit(99)"
                            crashed=subprocess.run(['python3','-c',code,str(case.db)],env=case.env,capture_output=True,text=True,timeout=10)
                            self.assertEqual(crashed.returncode,99,crashed.stderr)
                        before=case.preview_image()
                        if surface.startswith('auto'):
                            args=['--dry-run','--days','30']+(['--force'] if surface=='auto-active' else [])
                            result=case.invoke('purgeInactivePlayers.sh',*args)
                        else:result=case.whitelist_cli(*(['list'] if surface=='list' else ['purge','30j']))
                        self.assertEqual(case.preview_image(),before,'reader mutated SQLite source: '+result.stdout+result.stderr)
                        self.assertEqual(ledger.read_bytes(),csv)
                        self.assertEqual(result.returncode==0,not hot,result.stdout+result.stderr)
                        if hot:
                            self.assertIn('recovery',result.stderr)
                            self.assertNotIn('Aucune modification effectuée',result.stdout)
                    finally:case.tearDown()

    def test_account_reader_ledger_wal_source_unchanged(self):
        for surface in ('ledger','manual-purge'):
            with self.subTest(surface=surface):
                case=Accounts();case.setUp()
                try:
                    ledger=case.base/'ledger.csv';ledger.write_text('# historical\nadmin;;1998-01-01\nwal-visible;;1998-01-01\nkept;;1998-01-01\n');csv=ledger.read_bytes()
                    code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('PRAGMA journal_mode=WAL');d.execute(\"UPDATE whitelist SET username='wal-visible' WHERE id=2\");d.commit();os._exit(99)"
                    crashed=subprocess.run(['python3','-c',code,str(case.db)],env=case.env,capture_output=True,text=True,timeout=10)
                    self.assertEqual(crashed.returncode,99,crashed.stderr);Path(str(case.db)+'-shm').unlink(missing_ok=True)
                    before=case.preview_image()
                    result=case.invoke('creationDateInit.sh') if surface=='ledger' else case.whitelist_cli('purge','30j')
                    self.assertEqual(case.preview_image(),before,'ledger/prelude mutated SQLite source: '+result.stdout+result.stderr)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(ledger.read_bytes(),csv)
                    if surface=='manual-purge':self.assertIn('wal-visible',result.stdout)
                finally:case.tearDown()

    def read_sql_helper(self,sql,*options):
        return subprocess.run(['python3',str(self.repo/'data/scripts/lib/account_safety.py'),'read-sql','--db',str(self.db),'--sql',sql,'--',*options],
            env=dict(self.env,PZ_SOURCE_DIR=str(self.world),TMPDIR=str(self.world)),capture_output=True,timeout=20)

    def test_account_reader_cli_format_and_errors_exact(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('UPDATE whitelist SET displayName=? WHERE id=2',("世界 | O'Name",));db.commit()
        before=self.preview_image()
        with tempfile.TemporaryDirectory(dir=self.base) as tmp:
            reference=Path(tmp)/'reference.db';shutil.copyfile(self.db,reference)
            for options,sql in [(('-header','-column'),'SELECT id,username,displayName FROM whitelist ORDER BY id'),
                    ((),'SELECT username,steamid FROM whitelist ORDER BY id'),
                    (('-separator','\x1f'),"SELECT username,COALESCE(steamid,'') FROM whitelist ORDER BY id"),
                    (('-header','-column'),'SELECT username FROM whitelist WHERE 0'),
                    ((),'SELECT * FROM missing_table'),
                    ((),'SELECT username FROM whitelist; SELECT * FROM missing_table')]:
                with self.subTest(options=options,sql=sql):
                    expected=subprocess.run(['sqlite3',*options,str(reference),sql],env=self.env,capture_output=True,timeout=10)
                    observed=self.read_sql_helper(sql,*options)
                    self.assertEqual((observed.stdout,observed.stderr,observed.returncode),(expected.stdout,expected.stderr,expected.returncode))
        self.assertEqual(self.preview_image(),before)

    def test_account_reader_cli_guard_and_final_validation(self):
        actual=shutil.which('sqlite3');self.assertIsNotNone(actual)
        trace=self.base/'private-cli-path';self.env['ACCOUNT_CLI_TRACE']=str(trace)
        self.env['ACCOUNT_CLI_SOURCE']=str(self.db);self.env['ACCOUNT_CLI_REAL']=actual
        self.executable(self.bin/'sqlite3','''#!/usr/bin/env python3
import os,sys,subprocess
from pathlib import Path
source=Path(os.environ['ACCOUNT_CLI_SOURCE']);private=Path(sys.argv[-2])
assert private.resolve()!=source.resolve()
assert not private.resolve().is_relative_to(source.parent.parent.resolve())
Path(os.environ['ACCOUNT_CLI_TRACE']).write_text(str(private.parent))
code="import sqlite3,sys;d=sqlite3.connect(sys.argv[1],timeout=0);d.execute('BEGIN IMMEDIATE')"
writer=subprocess.run(['python3','-c',code,str(source)],capture_output=True,text=True)
assert writer.returncode!=0 and 'locked' in writer.stderr,writer.stderr
result=subprocess.run([os.environ['ACCOUNT_CLI_REAL'],*sys.argv[1:]],capture_output=True)
if os.environ.get('ACCOUNT_CLI_CHANGE')=='1':Path(str(source)+'-shm').write_bytes(b'concurrent')
sys.stdout.buffer.write(result.stdout);sys.stderr.buffer.write(result.stderr)
sys.stderr.write('fixture CLI diagnostic\\n')
sys.exit(result.returncode)
''')
        before=self.preview_image();result=self.read_sql_helper('SELECT username FROM whitelist')
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn(b'old',result.stdout)
        self.assertEqual(result.stderr,b'fixture CLI diagnostic\n');self.assertEqual(self.preview_image(),before)
        self.assertFalse(Path(trace.read_text()).exists())
        self.env['ACCOUNT_CLI_CHANGE']='1'
        result=self.read_sql_helper('SELECT username FROM whitelist')
        self.assertNotEqual(result.returncode,0);self.assertEqual(result.stdout,b'')
        self.assertIn(b'fixture CLI diagnostic',result.stderr);self.assertIn(b'changed',result.stderr)
        self.assertFalse(Path(trace.read_text()).exists())

    def test_account_reader_cli_signal_status(self):
        self.executable(self.bin/'sqlite3',"#!/usr/bin/env python3\nimport os,signal,sys\nsys.stderr.write('fixture interrupted\\n');sys.stderr.flush();os.kill(os.getpid(),signal.SIGTERM)\n")
        before=self.preview_image();result=self.read_sql_helper('SELECT 1')
        self.assertEqual(result.returncode,143);self.assertEqual(result.stdout,b'')
        self.assertEqual(result.stderr,b'fixture interrupted\n');self.assertEqual(self.preview_image(),before)

    def test_account_readers_wal_commits_and_cold_persist(self):
        for mode in ('wal-shm','wal-no-shm','persist'):
            for surface in ('auto-active','auto-inactive','list','manual-purge'):
                with self.subTest(mode=mode,surface=surface):
                    case=Accounts();case.setUp();keeper=None
                    try:
                        ledger=case.base/'ledger.csv';ledger.write_text('# historical\nadmin;;1998-01-01\nwal-visible;;1998-01-01\nkept;;1998-01-01\n');csv=ledger.read_bytes()
                        if surface!='auto-inactive':case.set_state('active','running',999999,0)
                        if mode=='wal-no-shm':
                            code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('PRAGMA journal_mode=WAL');d.execute(\"UPDATE whitelist SET username='wal-visible' WHERE id=2\");d.commit();os._exit(99)"
                            crashed=subprocess.run(['python3','-c',code,str(case.db)],env=case.env,capture_output=True,text=True,timeout=10)
                            self.assertEqual(crashed.returncode,99,crashed.stderr);Path(str(case.db)+'-shm').unlink(missing_ok=True)
                        else:
                            keeper=sqlite3.connect(case.db,timeout=0);keeper.execute('PRAGMA journal_mode='+('PERSIST' if mode=='persist' else 'WAL'))
                            keeper.execute("UPDATE whitelist SET username='wal-visible' WHERE id=2");keeper.commit()
                            if mode=='persist':keeper.close();keeper=None
                        before=case.preview_image()
                        if surface.startswith('auto'):
                            result=case.invoke('purgeInactivePlayers.sh','--dry-run','--days','30',*(['--force'] if surface=='auto-active' else []))
                        else:result=case.whitelist_cli(*(['list'] if surface=='list' else ['purge','30j']))
                        self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertIn('wal-visible',result.stdout)
                        self.assertEqual(case.preview_image(),before);self.assertEqual(ledger.read_bytes(),csv)
                    finally:
                        if keeper:keeper.close()
                        case.tearDown()

    def verify_worker(self,db=None):
        private=self.runtime/('pzmanager-'+str(len(list(self.runtime.iterdir()))));private.mkdir(mode=0o700)
        lock=private/'world.lock';lock.touch(mode=0o600)
        held=lock.open('rb');self.addCleanup(held.close)
        fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
        env=dict(self.env,PZ_DB_PATH=str(db or self.db),PZ_SOURCE_DIR=str(self.world),
                 PZ_SERVER_NAME="accounts'外",PZ_WORLD_LOCK_FD=str(held.fileno()),
                 PZ_WORLD_LOCK_DEPTH='1',PZ_WORLD_LOCK_FILE=str(lock),PZ_SERVICE_NAME='zomboid.service')
        return subprocess.run(['python3',str(self.repo/'data/scripts/lib/account_safety.py'),'verify-worker'],
            env=env,pass_fds=(held.fileno(),),capture_output=True,text=True,timeout=20)

    def test_worker_normalizes_world_database_mode_rewritten_by_game(self):
        # The game rewrites servertest.db as 0777 on every JVM start (incident
        # 2026-10-27); the admitted restart worker must restore a trusted mode.
        self.db.chmod(0o777)
        before=self.db.read_bytes()
        result=self.verify_worker()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o022,0)
        self.assertEqual(self.db.read_bytes(),before)

    def test_worker_still_refuses_linked_or_symlinked_database(self):
        self.db.chmod(0o777)
        os.link(self.db,self.world/'db/linked.db')
        result=self.verify_worker()
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('one link',result.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o777,0o777)
        os.unlink(self.world/'db/linked.db')
        alias=self.world/'db/alias.db';alias.symlink_to(self.db)
        result=self.verify_worker(alias)
        self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o777,0o777)

    def test_admitted_manual_purge_normalizes_game_rewritten_database(self):
        self.db.chmod(0o777)
        p=self.invoke('purgeInactivePlayers.sh')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o022,0)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','kept'])

    def test_offline_resetpassword_accepts_and_normalizes_game_mode(self):
        # Same game-rewritten 0777: the offline reset holds WORLD with the
        # server proven stopped, so it accepts and tightens like remove/rename.
        self.db.chmod(0o777)
        p=self.invoke('manageWhitelist.sh','resetpassword','old')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o022,0)
        self.assertEqual(self.rows(self.db,'whitelist')[1][2],'')

    def test_game_rewritten_database_mode_accepted_under_private_ancestor(self):
        # The game rewrites servertest.db as 0777 on every JVM start (incident
        # 2026-10-27). While it runs, another account cannot reach the file
        # because open_root found a private ancestor (the fixture base is 0700):
        # `list` must read it without normalizing the game's mode.
        self.db.chmod(0o777)
        listed=self.whitelist_cli('list')
        self.assertEqual(listed.returncode,0,listed.stdout+listed.stderr)
        self.assertIn('Total: 3 compte(s)',listed.stdout)
        self.assertEqual(self.db.stat().st_mode & 0o777,0o777)
        os.link(self.db,self.world/'db/linked.db')
        linked=self.whitelist_cli('list')
        self.assertNotEqual(linked.returncode,0,linked.stdout+linked.stderr)
        self.assertIn('one link',linked.stderr)
        os.unlink(self.world/'db/linked.db')
        alias=self.world/'db/alias.db';alias.symlink_to(self.db)
        linked=subprocess.run(['python3',str(self.repo/'data/scripts/lib/account_safety.py'),'validate-db','--db',str(alias)],
            env=self.env,capture_output=True,text=True,timeout=20)
        self.assertNotEqual(linked.returncode,0,linked.stdout+linked.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o777,0o777)

    def test_game_rewritten_database_mode_refused_without_private_ancestor(self):
        # Sticky shared /tmp plus 0755 directories: no private ancestor, so a
        # 0777 database stays reachable by another account and must be refused
        # by both validation and the read preview.
        shared=Path(tempfile.mkdtemp(prefix='accounts-shared-',dir='/tmp'));self.addCleanup(shutil.rmtree,shared,True)
        shared.chmod(0o755);world=shared/'world';world.mkdir();world.chmod(0o755)
        db=world/'servertest.db';shutil.copyfile(self.db,db);db.chmod(0o777)
        helper=str(self.repo/'data/scripts/lib/account_safety.py')
        for arguments in (('validate-db','--db',str(db)),('read-sql','--db',str(db),'--sql','SELECT COUNT(*) FROM whitelist')):
            refused=subprocess.run(['python3',helper,*arguments],env=self.env,capture_output=True,text=True,timeout=20)
            self.assertNotEqual(refused.returncode,0,refused.stdout+refused.stderr)
            self.assertIn('SQLite files must be trusted',refused.stderr)
        self.assertEqual(db.stat().st_mode & 0o777,0o777)

    def test_offline_rename_normalizes_players_database_rewritten_by_game(self):
        self.db.chmod(0o777);self.players.chmod(0o777)
        p=self.invoke('manageWhitelist.sh','rename-account','old','new')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.db.stat().st_mode & 0o022,0)
        self.assertEqual(self.players.stat().st_mode & 0o022,0)
        self.assertEqual(self.rows(self.players,'networkPlayers')[0][1],'new')

    def test_rename_preview_accepts_game_modes_without_normalizing(self):
        # The game's 0777 is accepted under the private ancestor, but an
        # aperçu must never tighten modes nor mutate the accounts.
        self.db.chmod(0o600);self.players.chmod(0o777)
        p=self.invoke('manageWhitelist.sh','rename-account','old','new','--dry-run')
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn('seraient renommés',p.stdout)
        self.assertEqual(self.db.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.players.stat().st_mode & 0o777,0o777)
        self.assertEqual([r[1] for r in self.rows(self.db,'whitelist')],['admin','old','kept'])

if __name__=='__main__':
    os.umask(0o077);unittest.main()
