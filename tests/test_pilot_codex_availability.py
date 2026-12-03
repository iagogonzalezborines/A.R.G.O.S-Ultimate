"""Subscription quota handling without network, foreground tasks or playback."""
import importlib
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import AsyncMock, patch

PILOT = Path(__file__).resolve().parents[1] / 'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
package = types.ModuleType('argos_quota_tests')
package.__path__ = [str(PILOT / 'ui-workbench/runtime')]
sys.modules[package.__name__] = package
runtime = importlib.import_module('argos_quota_tests.conversation')
from checks.codex_availability import public_usage, quota_error, quota_notification
from argos_quota_tests.owner_context import read_owner_profile
from pilot import DEFAULT_CONVERSATION_MODE, conversation_profile


class CodexAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    def test_only_confirmed_subscription_limit_counts(self):
        def completed(code, status='failed'):
            return {'method': 'turn/completed', 'params': {'turn': {
                'status': status, 'error': {'codexErrorInfo': code},
            }}}
        self.assertTrue(quota_notification(completed('usageLimitExceeded')))
        self.assertFalse(quota_notification(completed('rateLimitExceeded')))
        self.assertFalse(quota_notification(completed('usageLimitExceeded', 'completed')))
        self.assertFalse(quota_notification({'method': 'error', 'params': {
            'willRetry': True, 'error': {'codexErrorInfo': 'usageLimitExceeded'},
        }}))
        self.assertTrue(quota_error("You've hit your usage limit."))
        self.assertFalse(quota_error('429 temporarily rate limited'))

    def test_public_usage_contains_no_account_information(self):
        snapshot = {'accountId': 'private',
                    'ordinaryUsageAllowed': False,
                    'rateLimits': {'primary': {'usedPercent': 100, 'resetsAt': 1001},
                                   'secondary': {'usedPercent': 100, 'resetsAt': 2001}},
                    'rateLimitResetCredits': {'availableCount': 1, 'credits': [{'id': 'private'}]}}
        self.assertEqual(public_usage(snapshot, now=1000), {
            'ordinary_usage_allowed': False, 'retry_at': 2001, 'reset_credits': 1,
        })
        self.assertIsNone(public_usage(snapshot, now=1002)['retry_at'])

    async def test_failed_turn_is_not_replayed_and_local_tools_stay_available(self):
        events = []
        with tempfile.TemporaryDirectory() as path, patch.object(runtime, 'ROOT', Path(path)):
            (Path(path) / 'reports').mkdir()
            host = runtime.Conversation(events.append, text_only=True)
            self.addCleanup(host.loop.close)
            self.assertEqual(host.status['conversation_mode'], DEFAULT_CONVERSATION_MODE)
            self.assertEqual(conversation_profile(host.status['conversation_mode']), ('gpt-6-luna', 'none'))
            native = types.SimpleNamespace(call=AsyncMock(side_effect=[
                {'ok': False, 'code': 'codex_usage_limit', 'retry_at': 4000, 'reset_credits': 1},
                {'ok': True, 'ordinary_usage_allowed': True},
                {'ok': True, 'speech': 'Ready, sir.'},
            ]))
            host.model = native
            host.status.update(ready=True, codex_ready=True, codex_availability='ready')
            await host.accept('How is the build?', direct=True)
            self.assertEqual(host.status['codex_availability'], 'limited')
            self.assertEqual(host.status['codex_retry_at'], 4000)
            await host.accept('What happened to the build?', direct=True)
            self.assertEqual(native.call.await_count, 1)
            await host.accept('show agents', direct=True)
            self.assertTrue(any(e.get('intent', {}).get('kind') == 'agents' for e in events))
            self.assertEqual(native.call.await_count, 1)
            self.assertEqual(await host.command('retry_codex'), {'ok': True, 'status': 'ready'})
            self.assertEqual(native.call.await_args.args[0], {'op': 'check_usage'})
            await host.accept('Start a new discussion', direct=True)
            self.assertEqual(native.call.await_count, 3)
            self.assertEqual(native.call.await_args.args[0]['text'], 'Start a new discussion')

    async def test_browser_fallback_opens_fixed_url_without_a_transcript(self):
        broker_calls = []

        def browser(request, *, user):
            broker_calls.append((request, user))
            return {'ok': True, 'status': 'launch_dispatched'}

        with tempfile.TemporaryDirectory() as path, patch.object(runtime, 'ROOT', Path(path)):
            host = runtime.Conversation(lambda _: None, text_only=True,
                                        workspace=types.SimpleNamespace(request=browser))
            self.addCleanup(host.loop.close)
            self.assertTrue((await host.command('open_chatgpt'))['ok'])
            self.assertEqual(broker_calls, [({'tool': 'apps', 'arguments': {
                'action': 'open', 'id': 'firefox', 'url': 'https://chatgpt.com/',
            }}, True)])

    def test_owner_context_is_private_and_whitelisted(self):
        with tempfile.TemporaryDirectory() as path:
            profile = Path(path) / 'owner-profile.json'
            profile.write_text(json.dumps({'location': 'Test city', 'api_key': 'private',
                                           'age_at_setup': 23, 'profile_date': '2026-11-26'}))
            profile.chmod(0o644)
            self.assertEqual(read_owner_profile(profile), {})
            profile.chmod(0o600)
            self.assertEqual(read_owner_profile(profile), {
                'location': 'Test city', 'age_reported': '23 in 2026-11-26',
            })
            link = Path(path) / 'link'
            link.symlink_to(profile)
            self.assertEqual(read_owner_profile(link), {})
