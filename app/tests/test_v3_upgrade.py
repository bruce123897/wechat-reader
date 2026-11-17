"""Use the public v3 CLI against a synthetic archive, including the v2 layout."""
from contextlib import closing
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


if __name__ == "__main__":
    unittest.main()
