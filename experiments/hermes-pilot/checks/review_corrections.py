"""Detect a few explicit user reactions without exporting conversation content."""

import re


_CORRECTION = re.compile(
    r"^(?:no[, ]+me refer[ií]a a\b|eso no (?:es|era) lo que (?:te )?ped[ií]\b"
    r"|no[, ]+i meant\b|that(?:['’]s| is) not what i asked\b)",
    re.IGNORECASE,
)
_POSITIVE = re.compile(
    r"^(?:(?:s[ií][, ]+)?eso (?:es|era) (?:justo|exactamente) lo que (?:quer[ií]a|te ped[ií])"
    r"|(?:yes[, ]+)?that(?:['’]s| is| was) exactly what i (?:wanted|asked for))"
    r"[.!¡ ]*$",
    re.IGNORECASE,
)
_INVOCATION = re.compile(r"^argos[\s,:]+", re.IGNORECASE)
FEEDBACK_VERSION = 2
_RESTATEMENT = re.compile(
    r"^(?:(?:no[, ]+){0,2}(?:bro[, ]+)?it(?:['’]s| is) not (?!only\b)[^,.!?\n]{1,64},\s*"
    r"(?:it(?:['’]s| is)|they(?:['’]re| are)|i meant)\s+\w"
    r"|not the [\w -]{1,48} command,\s*the [\w -]{1,48} command\b"
    r"|(?:this|that) (?:is not|isn['’]t) the one i (?:printed|meant|asked for|showed you)\b"
    r"|no es (?!solo\b)[^,.!?\n]{1,64},\s*(?:es|son|me refer[ií]a a)\s+\w"
    r"|(?:est[ae]|es[ae]) no es (?:el|la) que (?:imprim[ií]|te (?:ped[ií]|enseñ[eé]))\b)",
    re.IGNORECASE,
)
_NATIVE_HEADER = re.compile(r"^\[ARGOS current interaction: response_language=(?:en|es)\]\n")
_CAMERA_DENIAL = re.compile(
    r"^(?:i (?:don['’]t|do not) have access to |i (?:can['’]t|cannot) access )"
    r"(?:(?:a|the|your) )?(?:live )?(?:webcam|camera)(?: (?:view|feed))?\b"
    r"|^(?:desde aqu[ií] )?no (?:tengo acceso a |puedo acceder a )"
    r"(?:la |tu |una )?(?:(?:vista|imagen) (?:en directo )?de (?:la |tu )?)?(?:c[aá]mara|webcam)\b",
    re.IGNORECASE,
)


def _feedback(text):
    if not isinstance(text, str):
        return None, 1
    phrase = _INVOCATION.sub("", text.strip(), count=1)
    if _CORRECTION.match(phrase):
        return "correction", 1
    if _POSITIVE.fullmatch(phrase):
        return "positive", 1
    if _RESTATEMENT.match(phrase):
        return "correction", 2
    return None, 1


def explicit_feedback(text):
    return _feedback(text)[0]


def review_corrections(db_path, session_ids, since, until):
    """Classify a few public native utterances in [since, until). Direct actions
    may lack a native row. A speaker's assertion does not establish a device fault.
    """
    import sqlite3
    from contextlib import closing
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    result = {
        "coverage": "available",
        "examined_user_messages": 0,
        "explicit_correction_candidates": 0,
        "explicit_positive_candidates": 0,
        "camera_denial_statements": 0,
        "signals": [],
    }
    sessions = sorted(set(session_ids))
    if not sessions or since >= until:
        return result
    # Offline only. Reuse the actual consent grammar without opening a device
    # or loading desktop services in either the report or the foreground voice path.
    spec = spec_from_file_location("argos_review_camera", Path(__file__).resolve().parents[1]
                                   / "ui-workbench/runtime/camera.py")
    camera = module_from_spec(spec)
    spec.loader.exec_module(camera)
    try:
        with closing(sqlite3.connect(Path(db_path).absolute().as_uri() + "?mode=ro",
                                     uri=True, timeout=0.5)) as db:
            db.execute("PRAGMA query_only = ON")
            placeholders = ",".join("?" for _ in sessions)
            # Only request a short prefix of plain user text. The extra character
            # prevents a clipped sentence being reported as a standalone positive.
            rows = db.execute(
                f"SELECT id, session_id, timestamp, substr(content, 1, 384) "
                f"FROM messages WHERE session_id IN ({placeholders}) AND role='user' "
                "AND active=1 AND COALESCE(_compressed_summary,0)=0 AND COALESCE(observed,0)=0 "
                "AND typeof(content)='text' AND timestamp >= ? AND timestamp < ? "
                "ORDER BY timestamp, id", (*sessions, since, until),
            )
            for message_id, sid, timestamp, prefix in rows:
                result["examined_user_messages"] += 1
                user_text = _NATIVE_HEADER.sub("", prefix, count=1)
                for separator in ("\n\n[Workspace observations:", "\n[User-confirmed name spellings:"):
                    user_text = user_text.partition(separator)[0]
                phrase = user_text if len(user_text) <= 256 else user_text[:256] + "…"
                kind, version = _feedback(phrase)
                if kind:
                    result[f"explicit_{kind}_candidates"] += 1
                    signal = {"session_id": sid, "time": timestamp, "kind": kind}
                    if version > 1:
                        signal["since_version"] = version
                    result["signals"].append(signal)
                # A camera request truncated before a possible cancellation is uncertain.
                if len(user_text) > 256 or not camera.requested(phrase):
                    continue
                replies = db.execute(
                    "SELECT timestamp, substr(content, 1, 256) FROM messages "
                    "WHERE session_id=? AND role='assistant' AND active=1 AND id>? "
                    "AND id < COALESCE((SELECT min(id) FROM messages WHERE session_id=? "
                    "AND role='user' AND active=1 AND id>?), 9223372036854775807) "
                    "AND COALESCE(_compressed_summary,0)=0 AND COALESCE(observed,0)=0 "
                    "AND tool_name IS NULL AND COALESCE(tool_calls,'') IN ('','[]') "
                    "AND typeof(content)='text' AND timestamp >= ? AND timestamp < ? ORDER BY id",
                    (sid, message_id, sid, message_id, since, until),
                )
                for reply_at, reply_prefix in replies:
                    if _CAMERA_DENIAL.match(reply_prefix.strip()):
                        result["camera_denial_statements"] += 1
                        result["signals"].append({"session_id": sid, "time": reply_at,
                                                  "kind": "camera_access_denied_by_assistant"})
                        break
    except sqlite3.Error:
        result["coverage"] = "unavailable"
    return result
