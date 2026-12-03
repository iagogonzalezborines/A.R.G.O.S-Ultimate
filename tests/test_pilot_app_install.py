import fcntl
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

WORKBENCH=Path(__file__).resolve().parents[1]/'experiments/hermes-pilot/ui-workbench'
sys.path.insert(0, str(WORKBENCH))
from runtime import app_install, apps
from runtime.apps import Apps


class AppInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.apps = Apps()
        original = self.apps.path_for
        self.apps.path_for = lambda app: self.home/'bin'/app if app in ('obsidian','krita') else original(app)
        self.apps.installs = app_install.AppInstalls(self.apps.path_for,self.home)
        plan=patch.object(app_install.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'extra/obsidian 1.0',''))
        self.addCleanup(plan.stop); self.plan=plan.start()
        support=patch.object(app_install,'installable',return_value=['obsidian','krita'])
        self.addCleanup(support.stop); support.start()
        self.present = Mock(return_value={'ok':True})

    def req(self, action, user=False, **args):
        return self.apps.installation({'action':action,**args},user,self.present)

    def test_install_requires_real_review_and_reports_cancel(self):
        first = self.req('install',id='obsidian')
        self.assertEqual(first['status'],'needs_approval')
        self.assertEqual(first['proposal_id'],self.req('install',id='obsidian')['proposal_id'])
        self.assertEqual(self.req('install_status',id='obsidian')['status'],'needs_approval')
        with patch.object(app_install.subprocess,'Popen') as run:
            with self.assertRaises(PermissionError):
                self.req('confirm',proposal_id=first['proposal_id'],approve=True)
            self.assertEqual(self.req('confirm',user=True,proposal_id=first['proposal_id'],approve=False)['status'],'cancelled')
            self.req('confirm',user=True,proposal_id=first['proposal_id'],approve=True)
            run.assert_not_called()
        self.assertEqual(self.req('install_status',id='obsidian')['status'],'not_installed')

    def test_unconfirmed_panel_unknown_id_and_no_caller_installer(self):
        self.present.return_value={'ok':False}
        self.assertEqual(self.req('install',id='obsidian')['status'],'review_not_displayed')
        for args in ({'id':'--sysupgrade'}, {'id':'obsidian','url':'https://example.com/installer'}):
            with self.assertRaises(ValueError):self.req('install',**args)

    def test_existing_install_and_pending_terminal_survive_reinitialization(self):
        installer = app_install.AppInstalls(self.apps.path_for,self.home)
        with installer.lock_path('obsidian').open('w') as held:
            fcntl.flock(held,fcntl.LOCK_EX)
            self.assertEqual(installer.status('obsidian')['status'],'awaiting_system_install')
            self.assertEqual(installer.propose('obsidian','Obsidian')['status'],'awaiting_system_install')
        self.assertEqual(installer.status('obsidian')['status'],'not_installed')
        path=self.apps.path_for('obsidian');path.parent.mkdir();path.touch(mode=0o755)
        result=installer.propose('obsidian','Obsidian')
        self.assertTrue(result['installed'])
        self.assertEqual(result['status'],'installed')

    def test_unresolvable_package_never_creates_review(self):
        self.plan.return_value=subprocess.CompletedProcess([],1,'','')
        with self.assertRaises(ValueError):self.req('install',id='obsidian')
        self.present.assert_not_called()

    def test_slow_version_lookup_keeps_verified_installation(self):
        path = self.apps.path_for('obsidian')
        path.parent.mkdir()
        path.touch(mode=0o755)
        self.plan.side_effect = subprocess.TimeoutExpired('pacman', 1)
        result = self.req('install_status', id='obsidian')
        self.assertEqual(result['status'], 'installed')
        self.assertTrue(result['installed'])
        self.assertNotIn('package', result)

    def test_distro_installer_waits_for_os_and_never_claims_early_success(self):
        with patch.object(app_install,'installable',return_value=['krita']),patch.object(app_install.subprocess,'Popen') as popen:
            child=popen.return_value;child.poll.return_value=None
            ident=self.req('install',id='krita')['proposal_id']
            self.assertEqual(self.req('confirm',user=True,proposal_id=ident,approve=True)['status'],'awaiting_system_install')
            self.assertEqual(self.req('install',id='krita')['status'],'awaiting_system_install')
            self.assertEqual(popen.call_count,1)
            self.assertEqual(popen.call_args.args[0][-5:],['/usr/bin/pacman','-S','--needed','--','extra/krita'])
            child.poll.return_value=1
            self.assertEqual(self.req('install_status',id='krita')['status'],'not_installed')

    def test_native_app_discovery_accepts_trusted_package_entries_only(self):
        catalogue = self.home/'applications'
        catalogue.mkdir()
        for identifier, name, extra in (
            ('dbeaver','DBeaver','Exec=/usr/bin/dbeaver %U'),
            ('shell','Shell wrapper','Exec=/usr/bin/sh -c "some-command"'),
            ('terminal','Terminal wrapper','Exec=/usr/bin/fixture\nTerminal=true'),
            ('hidden','Hidden','Exec=/usr/bin/fixture\nNoDisplay=true'),
            ('obsidian-other','Obsidian','Exec=/usr/bin/obsidian'),
        ):
            (catalogue/(identifier+'.desktop')).write_text(f'[Desktop Entry]\nType=Application\nName={name}\n{extra}\n')
        (catalogue/'linked.desktop').symlink_to(catalogue/'dbeaver.desktop')
        fstat=apps.os.fstat
        def installed_stat(fd):
            original=fstat(fd)
            return SimpleNamespace(st_mode=original.st_mode,st_size=original.st_size,st_uid=0)
        with patch.object(apps,'SYSTEM_APPLICATIONS',catalogue), patch.object(apps,'trusted_package_path',return_value=True), patch.object(apps.os,'fstat',side_effect=installed_stat), patch.object(self.apps,'_launch',return_value={'status':'launch_dispatched'}) as launch:
            self.assertEqual([x for x in self.apps.list()['applications'] if x['id'].startswith('desktop:')],
                             [{'id':'desktop:dbeaver','name':'DBeaver'}])
            for requested in ('desktop:../../command','desktop:shell','desktop:terminal','desktop:linked','desktop:obsidian-other'):
                with self.assertRaises(ValueError):self.apps.open(requested)
            with self.assertRaises(ValueError):self.apps.open('desktop:dbeaver','https://example.test')
            self.assertEqual(self.apps.open('desktop:dbeaver')['status'],'launch_dispatched')
            launch.assert_called_once_with('desktop:dbeaver',['/usr/bin/gio','launch',str(catalogue/'dbeaver.desktop')],name='DBeaver')
