import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PILOT = Path(__file__).resolve().parents[1]/'experiments/hermes-pilot'
sys.path.insert(0, str(PILOT))
from checks import session_review as review


class SessionReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.pilot = Path(temporary.name)
        self.reports = self.pilot/'ui-workbench/reports'
        self.reports.mkdir(parents=True)
        self.voice = self.reports/'voice-latency.jsonl'
        self.audit = self.reports/'workspace-capability-audit.jsonl'

    def write(self, file, *rows):
        with file.open('a') as out:
            for row in rows:
                out.write(json.dumps(row) + '\n')

    def event(self, id, at, state='running', **fields):
        self.write(self.voice, {'record_type':'request','id':id,'time':at,'channel':'voice','state':state,**fields})

    def collect(self, **options):
        return review.collect(self.pilot, 100, 300, **options)

    def test_ranked_latency_different_origins_no_ack_or_text_disclosure(self):
        for i, sec in enumerate([18, 25, 2, 7]):
            ident = str(i) * 32
            self.event(ident, 110+i, input_origin='vad_endpoint', elapsed_since_input_seconds=.2,
                       session_id='demo', private_text='MY SECRET')
            self.write(self.voice, {'record_type':'turn','request_id':ident,'time':150+i,'input_to_turn_seconds':1,
                       'input_origin':'vad_endpoint','total_seconds':30, 'first_playback_start_seconds':.001,
                       'first_substantive_playback_start_seconds':sec, 'speech':'MY SECRET'})
        legacy = 'f' * 32
        self.event(legacy, 170)
        self.write(self.voice, {'record_type':'turn','request_id':legacy,'time':177,'input_to_model_seconds':3,
                   'total_seconds':4,'first_playback_start_seconds':.1,'first_text_seconds':1,'playback_simulated':True,
                   'model':'gpt-6-luna','reasoning_effort':'none','native_setup_seconds':.02,
                   'codex_submit_seconds':.03,'codex_ack_seconds':.1,
                   'recognition':{'seconds':.24,'text':'MY SECRET'},
                   'provider_usage':{'prompt_tokens':20000,'cache_read_tokens':17000,'private':'MY SECRET'}})
        data = self.collect()
        text = review.format_report(data)
        top = text.split('## Mayores esperas observadas')[1].split('## Resultados')[0]
        self.assertEqual(top.count('\n- '), 3)
        self.assertLess(top.index('26.00 s'), top.index('19.00 s'))
        self.assertNotIn('3.00 s',top)
        self.assertNotIn('MY SECRET', text + json.dumps(data))
        self.assertIn('admisión de voz o segmento (histórico)',text)
        self.assertIn('Historial nativo inaccesible',text)
        order = {r['id']: r for r in data['requests']}
        self.assertNotIn('answer_audio_s',order[legacy])
        self.assertEqual(order[legacy]['text_s'],4)
        self.assertEqual(order[legacy]['model'],'gpt-6-luna')
        self.assertEqual(order[legacy]['reasoning_effort'],'none')
        self.assertEqual(order[legacy]['cache_read_tokens'],17000)
        self.assertEqual(order[legacy]['recognition_s'],.24)
        self.assertEqual(order[legacy]['codex_submit_seconds'],.03)
        self.assertEqual(order[legacy]['codex_ack_seconds'],.1)

    def test_camera_requires_explicit_expectation_closed_turn_and_unambiguous_evidence(self):
        plain, missing, success, interrupted = [str(i)*32 for i in range(4)]
        for ident in (plain, missing, success, interrupted):
            self.event(ident,120)
            if ident != plain:
                self.event(ident,121,expected_capability='workspace.camera_observe')
            self.event(ident,129,'interrupted' if ident == interrupted else 'completed')
        self.write(self.audit,{'tool':'workspace','action':'camera_observe','evidence':'frame_captured','request_id':success,
                               'time':127,'data_url':'PRIVATE_IMAGE'})
        data=self.collect()
        rows={r['id']:r for r in data['requests']}
        self.assertEqual(rows[missing]['camera_signal'],'no_recorded_frame')
        for ident in (success, plain, interrupted):
            self.assertNotIn('camera_signal',rows[ident])
        self.assertNotIn('PRIVATE_IMAGE',json.dumps(data))

    def test_concurrent_steer_native_and_direct_do_not_borrow_evidence(self):
        parent,child,independent='a'*32,'b'*32,'c'*32
        self.event(parent,110)
        self.event(child,114,expected_capability='workspace.camera_observe',route='native_steer',parent_request_id=parent)
        self.event(independent,116)
        for ident in (parent,child,independent): self.event(ident,125,'completed')
        self.write(self.audit,{'tool':'workspace','action':'camera_observe','source':'model','evidence':'frame_captured',
                               'time':122,'request_id':parent},
                              {'tool':'workspace','action':'clear','source':'direct','evidence':'ui_acknowledged',
                               'time':120,'request_id':independent})
        rows={r['id']:r for r in self.collect()['requests']}
        self.assertTrue(rows[parent]['effects'][0]['shared_turn'])
        self.assertEqual(rows[child]['camera_signal'],'shared_unattributed')
        self.assertFalse(rows[child]['effects'])
        self.assertEqual(rows[independent]['effects'][0]['name'],'workspace.clear')

    def test_native_camera_denial_is_an_issue_without_inventing_a_request_or_user_correction(self):
        self.event('a'*32,165,session_id='demo')
        self.event('a'*32,173,'completed')
        history={'coverage':'available','signals':[{'session_id':'demo','kind':'camera_access_denied_by_assistant','time':174}]}
        with patch.object(review, 'review_corrections', return_value=history):
            data=self.collect()
        text=review.format_report(data)
        issues=text.split('## Para revisar')[1]
        self.assertIn('ARGOS afirmó que carecía de acceso a la cámara',issues)
        self.assertNotIn('aaaaaaaaaa',issues)
        self.assertIn('0 indicios verbales de corrección',text)

    def test_new_correction_signals_are_backfilled_until_the_upgraded_reader_was_live(self):
        self.event('a'*32, 120, session_id='s', feedback_checked=True)
        self.event('b'*32, 200, session_id='s', feedback_checked=True, feedback_version=2,
                   user_feedback_cue='correction')
        history={'signals':[{'kind':'correction','time':140}, {'kind':'correction','time':150, 'since_version':2},
                            {'kind':'correction','time':201, 'since_version':2}]}
        with patch.object(review, 'review_corrections', return_value=history):
            data=self.collect()
        self.assertEqual(data['historical_feedback'], [{'kind':'correction','time':150}])
        self.assertIn('2 indicios verbales de corrección', review.format_report(data))

    def test_native_delivery_joins_project_and_task_without_content(self):
        ident='a'*32
        self.event(ident,120)
        ids={'task_id':'t_12345678','project_id':'p_12345678'}
        self.write(self.audit,dict(ids,tool='projects',action='task_create',request_id=ident,evidence='accepted',time=121),
                    dict(ids,tool='projects',action='delivery',source='native_task',evidence='artifact_available',run_id=8,time=129),
                    dict(ids,project_id='p_98765432',tool='projects',action='delivery',source='native_task',evidence='viewer_loaded',time=130))
        known, other=self.collect()['native_deliveries']
        self.assertEqual((known['request_id'], known['run_id'], known['evidence']), (ident,8,'artifact_available'))
        self.assertNotIn('request_id',other)

    def test_cursor_excludes_undated_before_bookmark_and_rotations(self):
        self.write(self.voice,{'route':'direct_capability','ok':False})
        st=self.voice.stat()
        cursor=dict(device=st.st_dev, inode=st.st_ino, offset=st.st_size)
        self.write(self.voice,{'route':'direct_capability','ok':True})
        with self.voice.open('ab') as f:f.write(b'{"incomplete":')
        report=self.collect(cursors={'voice-latency.jsonl':cursor},include_undated=True)
        self.assertEqual(report['unlinked_direct'],{'ok':1})
        self.assertEqual(report['undated_rows_since_cursor'],{'voice':1})
        self.voice.rename(self.voice.with_suffix('.old'))
        self.write(self.voice,{'route':'direct_capability','ok':False})
        self.assertFalse(self.collect(cursors={'voice-latency.jsonl':cursor},include_undated=True)['unlinked_direct'])
