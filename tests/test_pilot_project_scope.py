import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock


PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
pkg = types.ModuleType('scope_test_runtime')
pkg.__path__ = [str(PILOT/'ui-workbench/runtime')]
sys.modules[pkg.__name__] = pkg
Projects = importlib.import_module(pkg.__name__ + '.projects').Projects
from checks.tool_registry import registered


class ProjectScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.folders = root/'repositories'
        self.folders.mkdir()
        config = root/'installation.json'
        config.write_text(json.dumps({'projects_enabled':True,'project_roots':[str(self.folders)],
                                      'operational_root':str(root/'protected'),'pilot_root':str(root/'pilot')}))
        self.events = []
        self.host = Projects(self.events.append, config_path=config)
        self.project = {'id':'p_fixture','revision':'approved-revision'}
        self.host.native = Mock(side_effect=self.native)
        self.task = {'title':'Model the fixture','goal':'Export a small plate','verification':['Check dimensions']}

    def native(self, args, authorized=False):
        if args['action']=='prepare':
            self.assertFalse(authorized)
            self.assertNotIn('first_task',args)
            return {'status':'needs_scope_approval'}
        if args['action']=='create':
            self.assertTrue(authorized)
            return self.project
        self.assertEqual(args, {'action':'task_create','project':self.project['id'],
                                'expected_revision':self.project['revision'],'start':True, **self.task})
        self.assertFalse(authorized)
        return {'id':'t_fixture','project_id':'p_fixture','dispatch':'native_claimed','current_run_id':1}

    def propose(self, **fields):
        return self.host.request({'action':'propose','brief':{'objective':'Test the fixture'}, **fields})

    def confirm(self, ident, approve=True, user=True):
        return self.host.request({'action':'confirm','proposal_id':ident,'approve':approve}, user=user)

    def test_recorded_shapes_prepare_one_native_scope(self):
        shapes = [{'title':'Fixture','slug':'fixture','present':True}, {'title':'Fixture'},
                  {'title':'Fixture','path':str(self.folders/'fixture'),'register':False,'slug':'fixture'},
                  {'project':'Fixture'}, {'name':'Fixture'}]
        reviews = [self.propose(**fields) for fields in shapes]
        self.assertEqual({r['status'] for r in reviews}, {'awaiting_user_scope'})
        self.assertEqual(len({r['id'] for r in reviews}), 1)
        result = self.confirm(reviews[0]['id'])
        self.assertEqual(result, {'status':'applied','project':self.project})
        self.assertFalse((self.folders/'fixture').exists())

    def test_review_binds_the_first_task_and_runs_it_once(self):
        setup = self.propose(name='Fixture')
        launch = self.propose(name='Fixture',first_task=self.task)
        self.assertNotEqual(setup['id'],launch['id'])
        self.assertEqual(json.loads(launch['content'])['first_task_on_approval'],self.task)
        with self.assertRaises(PermissionError): self.confirm(launch['id'],user=False)
        self.assertEqual(self.confirm(setup['id'],False)['status'],'cancelled')
        result=self.confirm(launch['id'])
        self.assertEqual(result['task']['current_run_id'],1)
        with self.assertRaises(ValueError): self.confirm(launch['id'])
        self.assertEqual([call.args[0]['action'] for call in self.host.native.call_args_list],
                         ['prepare','prepare','create','task_create'])

    def test_partial_result_keeps_created_project_and_does_not_replay(self):
        launch=self.propose(name='Fixture',first_task=self.task)
        self.host.native.side_effect=[self.project,RuntimeError('Owner outcome unknown')]
        result=self.confirm(launch['id'])
        self.assertEqual(result['status'],'project_created_task_unconfirmed')
        self.assertEqual(result['project'],self.project)
        with self.assertRaises(ValueError): self.confirm(launch['id'])

    def test_bad_scopes_and_tasks_never_prepare(self):
        for extra in ({'project':'Other'}, {'present':False}, {'start':True}, {'approve':True},
                      {'first_task':None}, {'first_task':{**self.task,'project':'Other'}},
                      {'first_task':{**self.task,'verification':[]}}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.propose(name='Fixture',**extra)
        self.host.native.assert_not_called()

    def test_registration_only_binds_reviewed_directory(self):
        path=self.folders/'fixture'
        path.mkdir()
        with self.assertRaisesRegex(ValueError,'already exists'):
            self.propose(name='Fixture')
        review=self.propose(name='Fixture',register=True)
        path.rename(self.folders/'original')
        path.mkdir()
        with self.assertRaisesRegex(PermissionError,'folder changed'):
            self.confirm(review['id'])

    def test_specialty_inventory_does_not_constrain_other_string_fields(self):
        selected=registered({'enabled':True,'specialists':['cad.parametric']})
        props=next(t for t in selected if t['name']=='projects')['inputSchema']['properties']
        first=props['first_task']['properties']
        self.assertEqual(first['capability']['enum'],['cad.parametric'])
        for item in (first['goal'],first['title'],props['name']):
            self.assertNotIn('enum',item)
