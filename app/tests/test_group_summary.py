"""Group briefing handoff regressions, using only synthetic messages."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier, Event, Lock
import time
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from wxkit.archive import SCHEMA
from wxkit.group_summary import ArchiveReader, AutomaticBriefing, PanelError, SummaryStore

ROOM = "synthetic@chatroom"
OTHER = "another@chatroom"


class GroupSummaryTests(unittest.TestCase):
    def setUp(self):
        data = APP.parent / "data"
        data.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=data)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.archive_path = base / "synthetic.db"
        self.store = SummaryStore(base / "summary.db")
        self.now = int(time.time())
        with closing(sqlite3.connect(self.archive_path)) as db, db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO names(user,remark,nick) VALUES(?,?,?)",
                           [(ROOM, "合成讨论群", "讨论群"), (OTHER, "合成讨论群", "同名群")])
            db.executemany("""
                INSERT INTO msgs(id,chat,ts,sender,kind,text,recalled_at,svrid) VALUES(?,?,?,'合成成员',?,?,?,?)
            """, [
                (1, ROOM, self.now - 30, "text", "周五提交报告。", None, 101),
                (2, ROOM, self.now - 2 * 86400, "quote", "周四先评审。", None, 102),
                (3, ROOM, self.now - 6 * 86400, "text", "准备讨论提纲。", None, 103),
                (4, ROOM, self.now - 35, "text", "这条已经撤回。", self.now - 20, 104),
                (5, OTHER, self.now - 25, "text", "其他群里的消息。", None, 105),
                (6, ROOM, self.now - 20, "voice", "[语音]", None, 106),
            ])
            db.execute("INSERT INTO voices VALUES(106,?,?,?,1)", (ROOM, self.now - 20, "我来整理评审反馈。"))
        self.reader = ArchiveReader(self.archive_path)

    def create(self, days=1):
        return self.store.prepare(self.reader, "", ROOM, days)["request"]

    @staticmethod
    def summary(ref):
        return {"overview": "确认了提交安排。", "topics": [{"title": "提交安排", "points": [
            {"kind": "决定", "text": "周五提交报告。", "refs": [ref]}
        ]}]}

    def test_search_and_rolling_ranges(self):
        self.assertEqual(self.reader.groups("合成讨论")["total"], 2)
        for days, ids in [(1, {"1", "6"}), (3, {"1", "2", "6"}), (7, {"1", "2", "3", "6"})]:
            messages = self.store.input(self.create(days), 1)["messages"]
            self.assertEqual({row["id"] for row in messages}, ids)
            self.assertIn("我来整理评审反馈。", [row["text"] for row in messages])

    def test_submit_context_and_read_only_archive(self):
        before = self.archive_path.read_bytes()
        task = self.create()
        self.assertTrue(self.store.save(task, self.summary("1"))["saved"])
        payload = self.store.briefing(self.reader, "", ROOM, 1)
        self.assertEqual(payload["briefing"]["request"], task)
        self.assertFalse(payload["stale"])
        messages = self.reader.context("", ROOM, 1)
        self.assertEqual(next(row for row in messages if row["anchor"])["text"], "周五提交报告。")
        self.assertIn("该消息已撤回", [row["text"] for row in messages])
        self.assertEqual(self.archive_path.read_bytes(), before)

    def test_invalid_citations_across_ranges_groups_and_recall(self):
        task = self.create()
        for reference in ("2", "4", "5", "99"):
            with self.assertRaises(PanelError):
                self.store.save(task, self.summary(reference))
        self.assertIsNone(self.store.briefing(self.reader, "", ROOM, 1)["briefing"])
        with self.assertRaises(PanelError):
            self.reader.context("", ROOM, 5)

    def test_snapshot_change_and_older_result(self):
        with patch("wxkit.group_summary.time.time", return_value=self.now):
            old_task = self.create()
        with patch("wxkit.group_summary.time.time", return_value=self.now + 10):
            new_task = self.create()
            self.store.save(new_task, self.summary("1"))
            with self.assertRaisesRegex(PanelError, "更新的摘要"):
                self.store.save(old_task, self.summary("1"))
        with closing(sqlite3.connect(self.archive_path)) as db, db:
            db.execute("UPDATE msgs SET text='改为周六提交。' WHERE id=1")
        with self.assertRaisesRegex(PanelError, "消息已有更新"):
            self.store.input(new_task, 1)
        self.assertTrue(self.store.briefing(self.reader, "", ROOM, 1)["stale"])

    def test_historical_archive_keeps_accounts_separate(self):
        path = Path(self.temp.name) / "independent.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE messages(id,account,chat,ts,sender,kind,text,recalled);
                CREATE TABLE contacts(account,user,remark,nick);
                CREATE TABLE members(account,room,user,nick);
                INSERT INTO contacts VALUES('a','synthetic@chatroom','合成归档','测试');
                INSERT INTO contacts VALUES('b','synthetic@chatroom','合成归档','测试');
            """)
            db.executemany("INSERT INTO messages VALUES(?,?,?,?,'u','text',?,0)",
                           [(1, "a", ROOM, self.now, "账号甲"), (2, "b", ROOM, self.now, "账号乙")])
        reader = ArchiveReader(path)
        self.assertEqual(reader.groups("合成归档")["total"], 2)
        task = self.store.prepare(reader, "a", ROOM, 1)["request"]
        self.assertEqual([r["text"] for r in self.store.input(task, 1)["messages"]], ["账号甲"])
        with self.assertRaises(PanelError):
            self.store.save(task, self.summary("2"))

    def test_multiple_parts_keep_original_id(self):
        with closing(sqlite3.connect(self.archive_path)) as db, db:
            db.execute("UPDATE msgs SET text=? WHERE id=1", ("合成内容" * 5000,))
        task = self.create()
        first = self.store.input(task, 1)
        self.assertGreater(first["parts"], 1)
        all_messages = [row for part in range(1, first["parts"] + 1)
                        for row in self.store.input(task, part)["messages"]]
        rebuilt = "".join(row["text"] for row in all_messages if row["id"] == "1")
        self.assertEqual(rebuilt, "合成内容" * 5000)

    def test_automatic_generation_coalesces_and_reuses_cache(self):
        calls = []
        entered, finish = Event(), Event()

        def agent(messages, merging):
            calls.append([row["id"] for row in messages])
            entered.set()
            self.assertTrue(finish.wait(5))
            return self.summary("1")

        automatic = AutomaticBriefing(self.reader, self.store, agent)
        self.addCleanup(automatic.close)
        with ThreadPoolExecutor(max_workers=2) as clients:
            first = clients.submit(automatic.start, "", ROOM, 1)
            self.assertTrue(entered.wait(5))
            second = clients.submit(automatic.start, "", ROOM, 1)
            finish.set()
            self.assertEqual(first.result()["briefing"], second.result()["briefing"])
        cached = automatic.start("", ROOM, 1)
        self.assertFalse(cached["stale"])
        self.assertEqual(calls, [["1", "6"]])

    def test_automatic_update_preserves_previous_on_invalid_output(self):
        task = self.create()
        self.store.save(task, self.summary("1"))
        with closing(sqlite3.connect(self.archive_path)) as db, db:
            db.execute("UPDATE msgs SET text='改为周六提交。' WHERE id=1")
        automatic = AutomaticBriefing(self.reader, self.store, lambda rows, merging: self.summary("5"))
        self.addCleanup(automatic.close)
        with self.assertRaises(PanelError):
            automatic.start("", ROOM, 1)
        previous = self.store.briefing(self.reader, "", ROOM, 1)
        self.assertTrue(previous["stale"])
        self.assertEqual(previous["briefing"]["request"], task)

    def test_long_range_runs_parts_concurrently_and_reuses_unchanged_parts(self):
        with closing(sqlite3.connect(self.archive_path)) as db, db:
            db.executemany("INSERT INTO msgs(id,chat,ts,sender,kind,text) VALUES(?,?,?,'合成成员','text',?)",
                           [(i, ROOM, self.now - 18 + i, char * 500)
                            for i, char in [(10, "甲"), (11, "乙"), (12, "丙")]])
        calls = []
        barrier, lock = Barrier(3, timeout=5), Lock()

        def agent(rows, merging):
            if merging:
                refs = [p["refs"][0] for row in rows for t in row["topics"] for p in t["points"]]
                self.assertEqual(refs[:3], ["1", "11", "12"])
                return self.summary(refs[-1])
            with lock:
                calls.append([row["id"] for row in rows])
                first_wave = len(calls) <= 3
            if first_wave:
                barrier.wait()
            return self.summary(rows[0]["id"])

        automatic = AutomaticBriefing(self.reader, self.store, agent)
        self.addCleanup(automatic.close)
        with patch("wxkit.group_summary.AGENT_BATCH_BYTES", 1800):
            self.assertTrue(automatic.start("", ROOM, 1)["briefing"])
            self.assertEqual(len(calls), 3)
            with closing(sqlite3.connect(self.archive_path)) as db, db:
                db.execute("INSERT INTO msgs(id,chat,ts,sender,kind,text) VALUES(13,?,?,'合成成员','text','补充')",
                           (ROOM, self.now))
            self.assertFalse(automatic.start("", ROOM, 1)["stale"])
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[-1], ["12", "13"])


if __name__ == "__main__":
    unittest.main()
