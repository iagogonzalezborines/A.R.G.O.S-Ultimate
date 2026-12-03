"""Codex App Server for the interactive ARGOS workspace, on the existing Hermes thread."""
from contextvars import ContextVar
from pathlib import Path

from agent.transports.codex_app_server import CodexAppServerClient
from pilot import CONVERSATION_MODEL, ENGINEERING_MODEL, engineering_codex

PILOT = Path(__file__).resolve().parents[1]
foreground_effort = ContextVar('foreground_effort', default=None)
foreground_report = ContextVar('foreground_report', default=None)


class WorkspaceClient(CodexAppServerClient):
    def __init__(self, **options):
        options['codex_bin'] = str(engineering_codex(PILOT))
        # The interactive client uses the ARGOS broker. Keep the pilot's
        # capability decisions when selecting the newer App Server bundle.
        options['extra_args'] = [*(options.get('extra_args') or ()),
                                 '-c', 'plugins._default.enabled=false',
                                 '-c', 'features.apps=false', '-c', 'features.shell_tool=false']
        super().__init__(**options)

    def request(self, method, params=None, timeout=30.0):
        # Pinned Hermes maps Ultra to xhigh in its model catalog. Apply the
        # trusted foreground choice at the native RPC on the same session.
        if method != 'turn/start':
            return super().request(method, params, timeout=timeout)
        if (effort := foreground_effort.get()) and params and params.get('model') == ENGINEERING_MODEL:
            params = {**params, 'effort': effort}
        report = foreground_report.get()
        if report:
            report({'event': 'codex.turn_rpc', 'stage': 'submitted'})
        result = super().request(method, params, timeout=timeout)
        if report:
            report({'event': 'codex.turn_rpc', 'stage': 'acknowledged'})
        return result


def attach(session):
    # Hermes creates the session, supplies the prompt, handles approvals and
    # persists the thread. Install its client factory before the first start.
    if session._client is None:
        session._client_factory = WorkspaceClient


def attach_at_startup(session, model, binding):
    attach(session)
    resume = session._resume_thread_id
    if not resume:
        return
    if binding is None:
        recorded_model = CONVERSATION_MODEL  # The legacy native conversation used Luna.
    elif isinstance(binding, dict) and binding.get('thread_id') == resume:
        recorded_model = binding.get('model')
    else:
        recorded_model = None
    if recorded_model != model:
        # Hermes has already prepared its bounded history seed. Start the new
        # model's thread now without clearing the stored thread or transcript.
        session._resume_thread_id = None
