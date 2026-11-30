"""Use the public v3 CLI against a synthetic archive, including the v2 layout."""
from contextlib import closing
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from wxkit.archive import SCHEMA, connect

ACCOUNT = "synthetic_account"
ROOM = "synthetic@chatroom"


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        directory = APP.parent / "data"
        directory.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=directory)
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.env = dict(os.environ, WXKIT_HOME=str(base), WXKIT_ACCOUNT=ACCOUNT)
        source = base / "wechat-files"
        (source / ACCOUNT / "db_storage").mkdir(parents=True)
        (base / "config.json").write_text(json.dumps({"wechat_root": str(source)}), encoding="utf-8")
        home = base / ACCOUNT
        home.mkdir()
        self.path = home / "archive.db"
        now = int(time.time())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(SCHEMA)
            db.execute("DROP TABLE ocrs")
            db.executemany("INSERT INTO names(user,nick,kind) VALUES(?,?,?)",
                           [("contact_exact", "小明", "friend"), ("contact_talked", "小明同学", "friend")])
            db.executemany("INSERT INTO msgs(id,chat,ts,sender,kind,text,extra) VALUES(?,?,?,'synthetic',?,?,?)",
                           [(1, "contact_talked", now, "text", "合成问候", "{}"),
                            (2, ROOM, now, "image", "[图片]", "{}"),
                            (3, "notifymessage", now, "paynotice", "合成通知",
                             json.dumps({"pay": "expense", "amount": 12.5, "merchant": "合成超市"}))])

    def cli(self, *args):
        proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(APP / "wx.py"), *args],
                              env=self.env, capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_legacy_archive_and_additive_ocr_upgrade(self):
        self.assertEqual(json.loads(self.cli("search", "合成文字", "--json")), [])
        with closing(connect(SimpleNamespace(home=str(self.path.parent), archive=str(self.path)), write=True)) as db, db:
            db.execute("INSERT INTO ocrs(msg_id,txt,source,state,chars) VALUES(2,'合成文字','thumb',1,4)")
        hit = json.loads(self.cli("search", "合成文字", "--json"))
        self.assertEqual([row["id"] for row in hit], [2])
        self.assertEqual(json.loads(self.cli("search", "合成文字", "--no-img", "--json")), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM msgs").fetchone()[0], 3)

    def test_alias_resolves_to_contact_with_archive_and_spend_reads_notifications(self):
        self.cli("alias", "测试昵称", "小明")
        self.assertEqual(json.loads((self.path.parent / "aliases.json").read_text(encoding="utf-8")),
                         {"测试昵称": "contact_talked"})
        out = json.loads(self.cli("spend", "1", "--json"))
        self.assertEqual([(row["amount"], row["cat"]) for row in out["items"]], [(12.5, "超市日用")])

    def test_image_only_key_file_reports_missing_chat_key(self):
        key_file = Path(self.tmp.name) / "image-only.json"
        key_file.write_text(json.dumps({"img_xor": 42}), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(APP / "wx.py"), "key", "--file", str(key_file)],
            env=self.env, capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("仅有图片密钥无法同步聊天", proc.stderr)
        self.assertFalse((self.path.parent / "keys.bin").exists())

    def test_v311_migration_preserves_old_transcripts_and_recalled_messages(self):
        from wxkit import voice
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('DROP TABLE voices')
            db.execute('CREATE TABLE voices(svrid INTEGER PRIMARY KEY, chat TEXT, ts INT, txt TEXT, state INT DEFAULT 0)')
            db.execute("INSERT INTO voices VALUES(99,'synthetic',1,'旧转写',1)")
            db.execute("UPDATE msgs SET recalled_at=123 WHERE id=1")
        account = SimpleNamespace(home=str(self.path.parent), archive=str(self.path))
        with closing(connect(account, write=True)) as db, db:
            self.assertEqual(db.execute('SELECT txt,source FROM voices WHERE svrid=99').fetchone(), ('旧转写', ''))
            self.assertEqual(db.execute('SELECT text,recalled_at FROM msgs WHERE id=1').fetchone(), ('合成问候', 123))
            self.assertEqual(voice.record_official(db, [(99, 'synthetic', 1, '官方转写')]), 1)
            self.assertEqual(voice.record_official(db, [(99, 'synthetic', 1, '官方转写')]), 0)
            self.assertEqual(db.execute('SELECT txt,source FROM voices WHERE svrid=99').fetchone(), ('官方转写', 'wx'))
            self.assertEqual(voice.pending(db), 0)
            self.assertEqual(db.execute('PRAGMA quick_check').fetchone()[0], 'ok')

    def test_v4_entry_ignores_python_environment_pollution(self):
        env = dict(self.env, PYTHONHOME=self.tmp.name, PYTHONPATH=self.tmp.name)
        proc = subprocess.run(
            [sys.executable, '-E', '-s', '-B', '-X', 'utf8', str(APP / 'wx.py'), '--version'],
            env=env, capture_output=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn('Wechat Reader v4.0.0', proc.stdout)

    def test_v4_windows_data_path_decodes_relocated_directories(self):
        from wxkit.platform.paths import _read_ini_path

        directory = Path(self.tmp.name) / '迁移后的文档'
        directory.mkdir()
        for encoding in ('utf-8-sig', 'utf-16', 'gbk'):
            with self.subTest(encoding=encoding):
                self.assertEqual(_read_ini_path((str(directory) + '\0').encode(encoding)), str(directory))

    def test_v4_successful_sync_clears_stale_error_and_keeps_failure_count(self):
        mirror = self.path.parent / 'mirror'
        mirror.mkdir()
        with closing(sqlite3.connect(mirror / 'session.db')) as db, db:
            db.execute(
                'CREATE TABLE SessionTable(username TEXT, unread_count INT, summary TEXT, '
                'last_timestamp INT, sort_timestamp INT, is_hidden INT, draft TEXT, '
                'last_sender_display_name TEXT)'
            )
        script = (
            'import sys; sys.path.insert(0, sys.argv[1]); '
            'from wxkit.daemon import Daemon; '
            'runner = Daemon(); runner.stat.update(error="synthetic failure", errors=1); '
            'runner._setup(); runner.cycle(); '
            'assert "error" not in runner.stat; '
            'assert runner.stat["errors"] == 1 and runner.stat["cycles"] == 1; '
            'runner.ingest.close()'
        )
        proc = subprocess.run(
            [sys.executable, '-E', '-s', '-B', '-X', 'utf8', '-c', script, str(APP)],
            env=self.env, capture_output=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_v4_runtime_detects_missing_model_and_recovers(self):
        from wxkit import runtime

        output = io.StringIO()
        with patch.object(runtime, 'model_dir', return_value=self.tmp.name), redirect_stdout(output):
            self.assertEqual(runtime.main(), 1)
        self.assertIn('✗ 语音模型', output.getvalue())
        # The real installation must still load its bundled model after the controlled failure.
        self.assertTrue(all(good for _, good, _ in runtime.self_check()))


if __name__ == "__main__":
    unittest.main()
