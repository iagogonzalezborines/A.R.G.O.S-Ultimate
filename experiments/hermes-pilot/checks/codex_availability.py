"""Project public Codex quota signals without sharing account or billing data."""
import re
import time


def quota_notification(note):
    params = note.get('params') or {}
    if note.get('method') == 'turn/completed':
        turn = params.get('turn') or {}
        error = turn.get('error') if turn.get('status') == 'failed' else None
    elif note.get('method') == 'error' and params.get('willRetry') is False:
        error = params.get('error')
    else:
        return False
    return isinstance(error, dict) and error.get('codexErrorInfo') == 'usageLimitExceeded'


def quota_error(error):
    # Older Hermes clients may discard structured turn errors. Only recognize
    # subscription usage-limit markers from the provider's error, never its prose answer.
    return isinstance(error, str) and bool(re.search(
        r'\busage[_ ]limit[_ ](?:reached|exceeded)\b|\byou(?:\u2019ve|\x27ve| have) hit your usage limit\b',
        error, re.IGNORECASE,
    ))


def public_usage(response, *, now=None):
    now = time.time() if now is None else now
    snapshot = response.get('rateLimits') or {}
    resets = []
    exhausted = []
    for key in ('primary', 'secondary'):
        window = snapshot.get(key) or {}
        percent = window.get('usedPercent')
        if type(percent) is int and percent >= 100:
            reset = window.get('resetsAt')
            exhausted.append(reset)
            if type(reset) is int and reset > now:
                resets.append(reset)
    allowed = response.get('ordinaryUsageAllowed')
    credits = (response.get('rateLimitResetCredits') or {}).get('availableCount')
    return {
        'ordinary_usage_allowed': allowed if type(allowed) is bool else None,
        'retry_at': max(resets) if resets and len(resets) == len(exhausted) else None,
        'reset_credits': credits if type(credits) is int and credits >= 0 else None,
    }


def read_usage(agent):
    try:
        response = agent._codex_session._client.request('account/rateLimits/read', {}, timeout=4)
        return public_usage(response)
    except (AttributeError, TypeError, ValueError, OSError, RuntimeError):
        return {}
