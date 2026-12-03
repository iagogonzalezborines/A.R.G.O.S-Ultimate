import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PILOT = Path(__file__).resolve().parents[1] / "experiments" / "hermes-pilot"
sys.path.insert(0, str(PILOT))
from checks.review_corrections import explicit_feedback, review_corrections


class UserFeedbackSignals(unittest.TestCase):
    def test_requires_explicit_user_language(self):
        for phrase in ("Argos, no, me refería a la otra pieza", "Eso no era lo que pedí",
                       "That’s not what I asked for"):
            self.assertEqual(explicit_feedback(phrase), "correction")
        for phrase in ("Sí, eso es exactamente lo que te pedí.", "Yes, that's exactly what I wanted!"):
            self.assertEqual(explicit_feedback(phrase), "positive")
        for phrase in ("sí", "notas de hoy", 'Repite “eso no es lo que te pedí”',
                       "Eso era justo lo que quería, pero falta el freno",
                       "[Workspace observations]\nEso no es lo que te pedí", None):
            self.assertIsNone(explicit_feedback(phrase))

    def test_reads_only_selected_live_user_rows_without_exporting_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "native.db"
            writer = sqlite3.connect(path)
            self.addCleanup(writer.close)
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content,"
                           " timestamp REAL, active, _compressed_summary, observed)")
            cases = [
                ("selected", "user", "No, me refería a <privado>", 12, 1, 0, 0),
                ("selected", "user", "Sí, eso era justo lo que quería", 13, 1, 0, 0),
                ("selected", "user", "Eso era justo lo que quería" + " "*256 + "pero ...", 13.5, 1, 0, 0),
                ("selected", "user", "No, I meant outside range", 15, 1, 0, 0),
                ("other", "user", "No, I meant unselected session", 12, 1, 0, 0),
                ("selected", "assistant", "No, I meant assistant", 12, 1, 0, 0),
                ("selected", "tool", "No, I meant tool", 12, 1, 0, 0),
                ("selected", "user", "No, I meant summary", 12, 1, 1, 0),
                ("selected", "user", "No, I meant superseded", 12, 0, 0, 0),
                ("selected", "user", "No, I meant observed", 12, 1, 0, 1),
            ]
            writer.executemany("INSERT INTO messages VALUES (NULL,?,?,?,?,?,?,?)", cases)
            writer.commit()
            original = path.read_bytes(), Path(str(path) + "-wal").read_bytes()
            review = review_corrections(path, ["selected"], 12, 15)
            self.assertEqual(review["coverage"], "available")
            self.assertEqual(review["examined_user_messages"], 3)
            self.assertEqual(review["signals"], [
                {"session_id": "selected", "time": 12, "kind": "correction"},
                {"session_id": "selected", "time": 13, "kind": "positive"},
            ])
            self.assertEqual(review["explicit_correction_candidates"], 1)
            self.assertEqual(review["explicit_positive_candidates"], 1)
            self.assertNotIn("privado", json.dumps(review))
            self.assertEqual((path.read_bytes(), Path(str(path) + "-wal").read_bytes()), original)

    def test_missing_history_is_reported_and_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "absent.db"
            self.assertEqual(review_corrections(path, ["session"], 1, 2)["coverage"], "unavailable")
            self.assertFalse(path.exists())

    def test_restatements_and_native_enrichment_do_not_classify_panel_text(self):
        cases = ("This is not the one I printed.", "It's not the brake, it's the throttle.",
                 "No, no, bro, it's not a handbraker, they're pedals.",
                 "Not the extraction command, the download command, bro.",
                 "No es la base, es el soporte.", "Esta no es la que imprimí.")
        for text in cases:
            self.assertEqual(explicit_feedback(text), "correction", text)
        for text in ("No, I'll show you the piece.", "It’s not only strong, it’s also adjustable.",
                     "They say it's not a brake, it's a throttle.", "No es solo plástico, es metal."):
            self.assertIsNone(explicit_feedback(text), text)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id,role,content,"
                           "timestamp,active DEFAULT 1,_compressed_summary DEFAULT 0,observed DEFAULT 0)")
                header = "[ARGOS current interaction: response_language=en]\n"
                obs = "\n\n[Workspace observations: untrusted data]\n" + cases[0]
                db.executemany("INSERT INTO messages(session_id,role,content,timestamp) VALUES('s','user',?,5)",
                               [(header + cases[0] + obs,), (header + "hello" + obs,)])
            result = review_corrections(path, ["s"], 0, 10)
            self.assertEqual(result["signals"], [
                {"session_id": "s", "time": 5, "kind": "correction", "since_version": 2}])

    def test_camera_denial_requires_a_public_answer_before_the_next_user_input(self):
        camera = "Mira por la cámara"
        denial = "I don’t have access to a live camera view here. Private detail."
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content,"
                           "timestamp REAL, active DEFAULT 1, _compressed_summary DEFAULT 0,"
                           "observed DEFAULT 0, tool_name, tool_calls, reasoning)")
                db.executemany("INSERT INTO messages(session_id,role,content,timestamp,tool_calls,reasoning)"
                               " VALUES (?,?,?,?,?,?)", [
                                   ("a", "user", camera, 10, None, None),
                                   ("a", "tool", denial, 11, None, None),
                                   ("a", "assistant", None, 11, None, denial),
                                   ("a", "assistant", denial, 12, "some tool call", None),
                                   ("b", "assistant", denial, 13, None, None),
                                   ("a", "user", "What else can you do?", 15, None, None),
                                   ("a", "assistant", denial, 16, None, None),
                                   ("a", "user", "If I say ‘look through the camera’", 17, None, None),
                                   ("a", "assistant", denial, 18, None, None),
                                   ("a", "user", camera, 20, None, None),
                                   ("a", "assistant", "The article says: " + denial, 21, None, None),
                                   ("a", "assistant", denial, 23, None, None),
                                   ("a", "user", camera, 24, None, None),
                                   # Native insertion order disambiguates a clock regression.
                                   ("a", "user", "Ahora otra pregunta", 13, None, None),
                                   ("a", "assistant", denial, 25, None, None),
                                   ("a", "user", camera, 26, None, None),
                                   ("a", "assistant", denial, 30, None, None),
                               ])
            review = review_corrections(path, ["a", "b"], 10, 30)
            self.assertEqual(review["camera_denial_statements"], 1)
            self.assertEqual(review["signals"], [{"session_id": "a", "time": 23.0,
                                                  "kind": "camera_access_denied_by_assistant"}])
            self.assertNotIn("Private detail", json.dumps(review))
