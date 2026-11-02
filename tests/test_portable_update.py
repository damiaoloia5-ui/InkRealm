import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from engine.update_protocol import (Manifest, PROGRAMS, UpdateError, canonical, sha256_file, verify_policy, verify_manifest, validate_archive)
from engine.portable_update import PortableUpdate, file_lock


def envelope(value,key,key_id):return {'signed':value,'signatures':{key_id:key.sign(canonical(value)).hex()}}


class UpdateFixture:
    def __init__(self,root):
        self.root=root;root.mkdir();self.now=int(time.time())
        self.root_key=Ed25519PrivateKey.generate();self.key=Ed25519PrivateKey.generate()
        self.roots={'offline':self.root_key.public_key().public_bytes_raw().hex()}
        self.policy=envelope({'protocol':'inkrealm-trust-1','sequence':1,'published_at':self.now-10,'expires_at':self.now+10000,
                              'keys':{'release':self.key.public_key().public_bytes_raw().hex()},'revoked':[]},self.root_key,'offline')
        self.old={name:b'MZ-old-'+name.encode() for name in PROGRAMS}
        self.new={name:b'MZ-new-'+name.encode() for name in PROGRAMS}
        for name,raw in self.old.items():(root/name).write_bytes(raw)
        (root/'portable.json').write_text(json.dumps({'product':'InkRealm','format':1}))
        (root/'inkrealm-update.exe').write_bytes(b'MZ-synthetic-helper-not-executed')
        (root/'UserData').mkdir();(root/'UserData'/'private.enc').write_bytes(os.urandom(100))
        self.private=(root/'UserData'/'private.enc').read_bytes()
        self.archive=root/'package.zip'
        with zipfile.ZipFile(self.archive,'w') as bundle:
            for name,raw in self.new.items():bundle.writestr(name,raw)
        self.value={'protocol':'inkrealm-update-1','sequence':2,'release_id':'test-release','version':'0.3.0','channel':'stable',
                    'platform':'windows-x86_64','package_kind':'portable','size':self.archive.stat().st_size,'sha256':sha256_file(self.archive),
                    'files':{name:{'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()} for name,raw in self.new.items()},
                    'published_at':self.now-1,'expires_at':self.now+5000,'min_updater':1,'engine_protocol':1,
                    'data_schema_min':1,'data_schema_max':1,'notes':'Synthetic release only'}
        self.manifest=envelope(self.value,self.key,'release')
        self.updater=PortableUpdate(root,self.roots)

    def prepare(self,hook=lambda name:None):return self.updater.prepare(self.archive,self.manifest,self.policy,'0.2.0',now=self.now,hook=hook)


class PortableUpdateTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def fixture(self,name='fixture'):return UpdateFixture(self.base/name)

    def test_signed_pair_install_requires_real_unlocked_health(self):
        f=self.fixture();f.prepare();f.updater.install(now=f.now)
        self.assertEqual(f.updater.state()['state'],'pending_health')
        with self.assertRaises(UpdateError):f.updater.accept_health('0.3.0','0.3.0',unlocked=False)
        with self.assertRaises(UpdateError):f.updater.accept_health('0.3.0','0.2.0',unlocked=True)
        self.assertTrue(f.updater.accept_health('0.3.0','0.3.0',unlocked=True))
        self.assertEqual(f.updater.recover(),'committed')
        self.assertEqual((f.root/'UserData/private.enc').read_bytes(),f.private)

    def test_signature_expiry_revocation_replay_and_compatibility(self):
        f=self.fixture();policy=verify_policy(f.policy,f.roots,f.now)
        for change in ({'expires_at':f.now-1},{'published_at':f.now+100},{'min_updater':2},{'engine_protocol':2},
                       {'data_schema_min':2,'data_schema_max':2},{'channel':'preview'},{'version':'0.2.0'},{'sequence':1}):
            with self.subTest(change=change),self.assertRaises(UpdateError):
                verify_manifest(envelope(f.value|change,f.key,'release'),policy,f.now,channel='stable',current_version='0.2.0',minimum_sequence=2)
        with self.assertRaises(UpdateError):verify_policy(f.policy,{},f.now)
        with self.assertRaises(UpdateError):verify_policy(f.policy,f.roots,f.now,minimum_sequence=2)
        revoked=policy.model_copy(update={'revoked':['release']})
        with self.assertRaises(UpdateError):verify_manifest(f.manifest,revoked,f.now,channel='stable',current_version='0.2.0')
        bad=json.loads(json.dumps(f.manifest));bad['signed']['notes']='tampered'
        with self.assertRaises(UpdateError):verify_manifest(bad,policy,f.now,channel='stable',current_version='0.2.0')

    def test_archive_rejects_traversal_userdata_duplicate_and_symlink(self):
        f=self.fixture()
        for name in ('../inkrealm.exe','UserData/private.enc','inkrealm.exe'):
            path=f.root/('bad-'+str(len(name))+'.zip')
            with zipfile.ZipFile(path,'w') as bundle:
                for program,raw in f.new.items():bundle.writestr(program,raw)
                bundle.writestr(name,b'MZ-extra')
            value=Manifest.model_validate(f.value|{'sha256':sha256_file(path),'size':path.stat().st_size})
            with self.assertRaises(UpdateError):validate_archive(path,value)
        path=f.root/'link.zip'
        with zipfile.ZipFile(path,'w') as bundle:
            for name,raw in f.new.items():
                info=zipfile.ZipInfo(name);info.create_system=3;info.external_attr=(0o120777<<16)
                bundle.writestr(info,raw)
        value=Manifest.model_validate(f.value|{'sha256':sha256_file(path),'size':path.stat().st_size})
        with self.assertRaises(UpdateError):validate_archive(path,value)

    def test_each_install_interruption_recovers_idempotently_without_touching_userdata(self):
        for index,point in enumerate(['before_replace:inkrealm.exe','after_replace:inkrealm.exe','before_replace:inkrealm-engine.exe','after_replace:inkrealm-engine.exe','pending_health']):
            f=self.fixture(str(index));f.prepare()
            def crash(name):
                if name==point:raise RuntimeError('synthetic interruption')
            with self.assertRaises(RuntimeError):f.updater.install(now=f.now,hook=crash)
            self.assertEqual(f.updater.recover(),'rolled_back');self.assertEqual(f.updater.recover(),'rolled_back')
            for name,raw in f.old.items():self.assertEqual((f.root/name).read_bytes(),raw)
            self.assertEqual((f.root/'UserData/private.enc').read_bytes(),f.private)

    def test_interrupted_recovery_and_folder_move(self):
        f=self.fixture();f.prepare();f.updater.install(now=f.now)
        def crash(name):
            if name=='after_restore:inkrealm.exe':raise RuntimeError('synthetic interruption')
        with self.assertRaises(RuntimeError):f.updater.recover(hook=crash)
        moved=self.base/'中文目录';f.root.rename(moved)
        self.assertEqual(PortableUpdate(moved,f.roots).recover(),'rolled_back')
        self.assertEqual((moved/'UserData/private.enc').read_bytes(),f.private)

    def test_corrupt_backup_unknown_change_disk_full_and_lock_stop_safely(self):
        f=self.fixture()
        with patch('engine.portable_update.shutil.disk_usage',return_value=type('Disk',(),{'free':1})()):
            with self.assertRaises(UpdateError):f.prepare()
        f.prepare()
        with file_lock(f.updater.area/'update.lock'):
            with self.assertRaises(UpdateError):f.updater.install(now=f.now)
        (f.root/'inkrealm.exe').write_bytes(b'MZ-unknown-user-change')
        with self.assertRaises(UpdateError):f.updater.install(now=f.now)
        with self.assertRaises(UpdateError):f.updater.recover()
        (f.root/'inkrealm.exe').write_bytes(f.old['inkrealm.exe'])
        (f.updater.area/'backup/inkrealm.exe').write_bytes(b'MZ-corrupt')
        with self.assertRaises(UpdateError):f.updater.recover()
        for name,raw in f.old.items():self.assertEqual((f.root/name).read_bytes(),raw)

    def test_package_tampering_and_incompatible_policy_never_replaces_files(self):
        f=self.fixture();f.archive.write_bytes(f.archive.read_bytes()+b'tampered')
        with self.assertRaises(UpdateError):f.prepare()
        self.assertFalse((f.updater.area/'transaction.json').exists())
        for name,raw in f.old.items():self.assertEqual((f.root/name).read_bytes(),raw)

    @unittest.skipUnless(os.name=='nt','Windows read-only executable semantics')
    def test_read_only_program_refuses_replacement_and_preserves_contents(self):
        import stat
        f=self.fixture();f.prepare();path=f.root/'inkrealm.exe'
        path.chmod(stat.S_IREAD)
        try:
            with self.assertRaises(OSError):f.updater.install(now=f.now)
            self.assertEqual(path.read_bytes(),f.old['inkrealm.exe'])
            self.assertEqual((f.root/'UserData/private.enc').read_bytes(),f.private)
        finally:path.chmod(stat.S_IWRITE|stat.S_IREAD)
        self.assertEqual(f.updater.recover(),'rolled_back')
