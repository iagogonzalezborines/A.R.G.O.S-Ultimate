"""Profile selection and image grounding on the ordinary ARGOS conversation path."""
import importlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch


PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
package = types.ModuleType('argos_responsive_conversation_tests')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
runtime = importlib.import_module(package.__name__ + '.conversation')


class ResponsiveConversationTests(unittest.IsolatedAsyncioTestCase):
    def host(self, folder, workspace=None):
        with patch.object(runtime, 'ROOT', Path(folder)):
            host = runtime.Conversation(lambda event: None, workspace=workspace, text_only=True)
        host.append_latency = lambda row: None
        self.addCleanup(host.loop.close)
        return host

    async def test_auto_chat_uses_luna_and_only_deeper_requests_add_reasoning(self):
        with tempfile.TemporaryDirectory() as folder:
            host = self.host(folder)
            host.model = types.SimpleNamespace(call=AsyncMock(return_value={
                'ok': True, 'speech': 'All good, sir.',
            }))
            await host.accept('How are you feeling?', direct=True)
            quick = host.model.call.await_args.args[0]
            self.assertTrue(quick['quick_reply'])
            self.assertEqual(quick['runtime_observation']['reasoning']['model'], 'gpt-6-luna')
            self.assertEqual(quick['runtime_observation']['reasoning']['effort_this_turn'], 'none')
            self.assertEqual(quick['turn_effort'], 'none')
            self.assertEqual(host.status['conversation_mode'], 'auto')
            self.assertEqual(host.status['reasoning_effort'], 'none')
            host.status.update(ready=True, codex_availability='ready')
            await host.accept('Are you operative?', direct=True)
            status = host.model.call.await_args.args[0]
            self.assertTrue(status['quick_reply'])
            self.assertEqual(status['turn_effort'], 'none')
            self.assertTrue(status['runtime_observation']['conversation_ready'])
            self.assertEqual(status['runtime_observation']['codex_availability'], 'ready')
            await host.accept('Hello, and build a desktop application.', direct=True)
            work = host.model.call.await_args.args[0]
            self.assertNotIn('quick_reply', work)
            self.assertEqual(work['runtime_observation']['reasoning']['model'], 'gpt-6-luna')
            self.assertEqual(work['turn_effort'], 'low')

    def test_explicit_profiles_and_quick_workspace_shortcuts(self):
        self.assertEqual(runtime.select_profile('ultra', 'how are you'), ('gpt-6.2-sol', 'ultra'))
        self.assertEqual(runtime.select_profile('fast', 'analyse the design'), ('gpt-6-luna', 'none'))
        self.assertEqual(runtime.select_profile('auto', 'what do you think about the design'), ('gpt-6-luna', 'none'))
        self.assertEqual(runtime.select_profile('auto', 'que es la ingenieria inversa'), ('gpt-6-luna', 'none'))
        self.assertEqual(runtime.select_profile('auto', 'podrias analizar las medidas'), ('gpt-6-luna', 'low'))
        self.assertEqual(runtime.select_profile('auto', 'show how to handle these notes'), ('gpt-6-luna', 'none'))
        self.assertTrue(runtime.quick_dialogue('hola argos'))
        self.assertTrue(runtime.quick_dialogue('estas funcionando ahora'))
        self.assertFalse(runtime.quick_dialogue('what do you think and build it afterwards'))
        self.assertFalse(runtime.quick_dialogue('are you operative and can you open the project'))
        self.assertEqual(runtime.workspace_shortcut('muestra mis diagramas'), {'type':'artifact.library', 'kind':'diagram'})
        self.assertEqual(runtime.workspace_shortcut('show my 3d models'), {'type':'artifact.library', 'kind':'model'})
        self.assertEqual(runtime.workspace_shortcut('open my notes')['intent']['kind'], 'notes')
        self.assertIsNone(runtime.workspace_shortcut('show my diagrams and close all windows'))

    async def test_interface_opinion_gets_live_image_in_first_model_call(self):
        jpeg = 'data:image/jpeg;base64,/9j/2Q=='
        events = []

        def capture(request, *, model, workspace_request_id):
            self.assertTrue(model)
            self.assertEqual(request['arguments'], {'action': 'workspace_observe'})
            self.assertEqual(workspace_request_id, 'f' * 32)
            events.append('capture')
            return {'ok': True, 'status': 'captured', 'source': 'argos_window', 'data_url': jpeg}

        from argos_responsive_conversation_tests.workspace_observation import WorkspaceObservation
        observation = WorkspaceObservation(lambda scope: None)
        broker = types.SimpleNamespace(
            workspace_observation=observation, windows=[], epoch=0, visual={'displays': [{}]},
            registered_tools=('workspace', 'desktop'), request=capture,
            begin_turn=lambda ident, *, text: observation.begin(ident, text), end_turn=observation.end,
        )
        with tempfile.TemporaryDirectory() as folder:
            host = self.host(folder, broker)

            async def answer(value, *, on_event):
                events.append('model')
                self.assertTrue(value['quick_reply'])
                self.assertEqual(value['workspace_frame'], {'data_url': jpeg, 'source': 'argos_window'})
                self.assertTrue(value['runtime_observation']['image_attached_this_turn'])
                self.assertEqual(value['runtime_observation']['registered_capabilities'], ['workspace', 'desktop'])
                return {'ok': True, 'speech': 'I can see the interface in the attached image.'}

            host.model = types.SimpleNamespace(call=answer)
            await host.accept('What do you think of the new interface?', direct=True, request_id='f' * 32)
            self.assertEqual(events, ['capture', 'model'])

    def test_wire_override_is_per_turn_and_does_not_change_model(self):
        base = types.ModuleType('agent.transports.codex_app_server')

        class StubClient:
            def __init__(self, **options):
                pass

            def request(self, method, params, timeout):
                return params

        base.CodexAppServerClient = StubClient
        spec = importlib.util.spec_from_file_location('test_workspace_client', PILOT / 'checks/workspace_codex.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'agent.transports.codex_app_server': base}):
            spec.loader.exec_module(module)
        client = module.WorkspaceClient()
        payload = {'model': 'gpt-6.2-sol', 'effort': 'xhigh'}
        self.assertEqual(client.request('turn/start', payload), payload)
        context = module.foreground_effort.set('ultra')
        events = []
        report_context = module.foreground_report.set(events.append)
        try:
            self.assertEqual(client.request('turn/start', payload), {'model': 'gpt-6.2-sol', 'effort': 'ultra'})
            self.assertEqual(client.request('thread/start', payload), payload)
        finally:
            module.foreground_report.reset(report_context)
            module.foreground_effort.reset(context)
        self.assertEqual(client.request('turn/start', payload), payload)
        self.assertEqual(events, [{'event': 'codex.turn_rpc', 'stage': stage} for stage in ('submitted', 'acknowledged')])
        for binding, model, expected in (
            (None, 'gpt-6-luna', 'old'),
            ({'thread_id': 'old', 'model': 'gpt-6.2-sol'}, 'gpt-6-luna', None),
            ({'thread_id': 'old', 'model': 'gpt-6-luna'}, 'gpt-6-luna', 'old'),
            ({'thread_id': 'other', 'model': 'gpt-6-luna'}, 'gpt-6-luna', None),
        ):
            session = types.SimpleNamespace(_client=None, _resume_thread_id='old', history_seed='context')
            module.attach_at_startup(session, model, binding)
            self.assertIs(session._client_factory, module.WorkspaceClient)
            self.assertEqual(session._resume_thread_id, expected)
            self.assertEqual(session.history_seed, 'context')
