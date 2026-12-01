"""单局换人裁定与两页交错流程自测（标准库 unittest）。

运行：PYTHONPATH=. python -m unittest -v
"""
import json
import threading
import time
import unittest

from app import create_app
from app.sub_routes import sub_set
from app.sub_engine import (
    SubSet,
    MAX_SUBSTITUTIONS,
    NOT_REGISTERED,
    DEADBALL_HAS_OPEN_SHEET,
    OPEN_DEADBALL_MISMATCH,
    SHEET_NOT_FOUND,
    SHEET_NUMBER_MISMATCH,
    REPLAY_CHANGED,
    PAIR_SAME_PERSON,
    PAIR_ALREADY_USED,
    PAIR_LIMIT_REACHED,
    OFF_NOT_ON_COURT,
    ON_ALREADY_ON_COURT,
    STARTER_LOCKED,
    ON_IS_NOT_SUBSTITUTE,
    SUBSTITUTE_LOCKED,
    WRONG_STARTER_RETURN,
    PAIR_NAME_UNKNOWN,
)

STARTERS = ["S1", "S2", "S3", "S4", "S5", "S6"]
SUBS = ["B1", "B2"]


def make_set(starters=None, subs=None):
    s = SubSet()
    r = s.register(starters or STARTERS, subs or SUBS)
    assert r["ok"], r
    return s


def open_first_sheet(s):
    """进入死球 1 并开单，返回 (死球编号, 单号)。"""
    assert s.advance_dead_ball()["ok"]
    r = s.create_sheet(1)
    assert r["ok"], r
    return r["sheet"]["dead_ball_no"], r["sheet"]["sheet_no"]


class RegistrationTest(unittest.TestCase):
    def test_valid_registration_initial_snapshot(self):
        s = make_set()
        snap = s.snapshot()
        self.assertTrue(snap["registered"])
        self.assertEqual(snap["on_court"], STARTERS)
        self.assertEqual(snap["remaining"], MAX_SUBSTITUTIONS)
        self.assertEqual(snap["used_count"], 0)
        self.assertEqual(snap["dead_ball_no"], 0)
        self.assertIsNone(snap["open_sheet"])
        self.assertTrue(all(not p["used"] for p in snap["players"]))

    def test_validation_errors(self):
        s = SubSet()
        r = s.register(["S1", "S2", "S3", "S4", "S5", "S5"], ["B1"])
        self.assertFalse(r["ok"])
        self.assertIn("重名", r["error"])

        r = s.register(STARTERS, [])
        self.assertFalse(r["ok"])
        self.assertIn("替补", r["error"])

        r = s.register(STARTERS[:5], ["B1"])
        self.assertFalse(r["ok"])
        self.assertIn("六名首发", r["error"])

        r = s.register(STARTERS, ["S1"])  # 与首发重名
        self.assertFalse(r["ok"])
        self.assertIn("重名", r["error"])

        r = s.register(STARTERS, ["B1", "B1"])
        self.assertFalse(r["ok"])
        self.assertIn("重名", r["error"])

    def test_operations_before_registration_rejected(self):
        s = SubSet()
        self.assertFalse(s.advance_dead_ball()["ok"])
        self.assertEqual(s.create_sheet(1)["error"], NOT_REGISTERED)
        self.assertFalse(s.submit_sheet(1, 1, [])["ok"])

    def test_reregister_resets_whole_set(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        r = s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        self.assertTrue(r["ok"])
        self.assertEqual(s.snapshot()["used_count"], 1)
        # 最近一次完整登记：重置死球、单据与全部换人状态
        r = s.register(STARTERS, ["B1", "B2", "B3"])
        self.assertTrue(r["ok"])
        snap = s.snapshot()
        self.assertEqual(snap["dead_ball_no"], 0)
        self.assertEqual(snap["used_count"], 0)
        self.assertEqual(snap["on_court"], STARTERS)
        self.assertEqual(snap["sheets"], [])
        self.assertIsNone(snap["open_sheet"])


class BasicSubstitutionTest(unittest.TestCase):
    def test_substitute_replaces_starter(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        r = s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        self.assertTrue(r["ok"], r)
        receipt = r["receipt"]
        self.assertEqual(receipt["approved_count"], 1)
        self.assertEqual(receipt["decisions"][0]["approved"], True)
        self.assertIsNone(receipt["decisions"][0]["reason"])
        snap = s.snapshot()
        self.assertEqual(snap["on_court"], ["B1", "S2", "S3", "S4", "S5", "S6"])
        self.assertEqual(snap["remaining"], 5)
        self.assertEqual(snap["used_count"], 1)
        p = {x["name"]: x for x in snap["players"]}
        self.assertTrue(p["S1"]["used"] and not p["S1"]["on_court"])
        self.assertTrue(p["B1"]["used"] and p["B1"]["on_court"])
        self.assertEqual(p["S1"]["paired_with"], "B1")
        self.assertEqual(p["B1"]["paired_with"], "S1")

    def test_starter_return_through_own_substitute(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        # 下一死球：首发 S1 回场，只能换下顶替自己的 B1
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        r = s.submit_sheet(2, sn2, [{"on": "S1", "off": "B1"}])
        self.assertTrue(r["ok"])
        self.assertTrue(r["receipt"]["decisions"][0]["approved"])
        self.assertEqual(s.snapshot()["on_court"], STARTERS)
        self.assertEqual(s.snapshot()["used_count"], 2)  # 回场也计一人次
        # 两项“只用一次”标记保持锁定
        p = {x["name"]: x for x in s.snapshot()["players"]}
        self.assertTrue(p["S1"]["used"])
        self.assertTrue(p["B1"]["used"])

    def test_wrong_starter_cannot_take_substitute_spot(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        # 一张单内完成两处换人，制造两名场下首发 S1/S2 与场上替补 B1/B2
        s.submit_sheet(db, sn, [
            {"on": "B1", "off": "S1"},
            {"on": "B2", "off": "S2"},
        ])
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        # S2 在场下、B1 在场上，但 B1 的对应首发是 S1：回场对象错误
        r = s.submit_sheet(2, sn2, [{"on": "S2", "off": "B1"}])
        d = r["receipt"]["decisions"][0]
        self.assertFalse(d["approved"])
        self.assertEqual(d["reason"], WRONG_STARTER_RETURN.format(name="S2"))
        # 未获准不改变状态
        self.assertEqual(s.snapshot()["on_court"],
                         ["B1", "B2", "S3", "S4", "S5", "S6"])

    def test_starter_can_only_be_substituted_once(self):
        s = make_set()
        # 死球1：B1 换下 S1
        db, sn = open_first_sheet(s)
        s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        # 死球2：S1 回场换下 B1（合法回场）
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        s.submit_sheet(2, sn2, [{"on": "S1", "off": "B1"}])
        # 死球3：B1 想再次换下 S1 —— 首发已被换下过一次
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(3)
        sn3 = r["sheet"]["sheet_no"]
        r = s.submit_sheet(3, sn3, [{"on": "B1", "off": "S1"}])
        d = r["receipt"]["decisions"][0]
        self.assertFalse(d["approved"])
        self.assertEqual(d["reason"], STARTER_LOCKED.format(name="S1"))

    def test_substitute_can_enter_only_once(self):
        s = make_set()
        # 死球1：B1 换下 S1；死球2：S1 合法回场，B1 回到场下但已用过一次
        db, sn = open_first_sheet(s)
        s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        s.submit_sheet(2, sn2, [{"on": "S1", "off": "B1"}])
        # 死球3：B1 已在场下，想换另一名仍在场的首发 S2 —— 替补只可上场一次
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(3)
        sn3 = r["sheet"]["sheet_no"]
        r = s.submit_sheet(3, sn3, [{"on": "B1", "off": "S2"}])
        d = r["receipt"]["decisions"][0]
        self.assertFalse(d["approved"])
        self.assertEqual(d["reason"], SUBSTITUTE_LOCKED.format(name="B1"))

    def test_starter_cannot_replace_another_starter(self):
        s = make_set()
        # 先制造一名场下首发 S2，再让其以“换上”身份换下场上首发 S3
        db, sn = open_first_sheet(s)
        s.submit_sheet(db, sn, [
            {"on": "B1", "off": "S1"},
            {"on": "B2", "off": "S2"},
        ])
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        r = s.submit_sheet(2, sn2, [{"on": "S2", "off": "S3"}])
        d = r["receipt"]["decisions"][0]
        self.assertFalse(d["approved"])
        self.assertEqual(d["reason"], ON_IS_NOT_SUBSTITUTE.format(name="S2"))
        self.assertEqual(s.snapshot()["on_court"],
                         ["B1", "B2", "S3", "S4", "S5", "S6"])


class PairValidationTest(unittest.TestCase):
    def test_unknown_and_same_person_reasons(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        r = s.submit_sheet(db, sn, [
            {"on": "X9", "off": "S1"},          # 名单外
            {"on": "B1", "off": "B1"},          # 同一人
            {"on": "B1", "off": "S1"},          # 合法：获准
        ])
        self.assertTrue(r["ok"])
        ds = r["receipt"]["decisions"]
        self.assertFalse(ds[0]["approved"])
        self.assertEqual(ds[0]["reason"], PAIR_NAME_UNKNOWN.format(name="X9"))
        self.assertFalse(ds[1]["approved"])
        self.assertEqual(ds[1]["reason"], PAIR_SAME_PERSON)
        self.assertTrue(ds[2]["approved"])

    def test_court_position_reasons(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        # 先合法换人，制造场下首发 S1 与场上替补 B1
        s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        # 新单中各人均未在本单参与过，可纯粹触发场上/场下原因
        r = s.submit_sheet(2, sn2, [
            {"on": "B2", "off": "S1"},          # S1 场下，不能被换下
            {"on": "S3", "off": "B1"},          # S3 场上，不能上场
        ])
        ds = r["receipt"]["decisions"]
        self.assertFalse(ds[0]["approved"])
        self.assertEqual(ds[0]["reason"], OFF_NOT_ON_COURT.format(name="S1"))
        self.assertFalse(ds[1]["approved"])
        self.assertEqual(ds[1]["reason"], ON_ALREADY_ON_COURT.format(name="S3"))
        self.assertEqual(s.snapshot()["on_court"],
                         ["B1", "S2", "S3", "S4", "S5", "S6"])

    def test_each_person_max_one_approved_pair_per_sheet(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        # 同一单内 B1 换 S1 后又想 S1 换 B1：第二对因每人每单一次被拒
        r = s.submit_sheet(db, sn, [
            {"on": "B1", "off": "S1"},
            {"on": "S1", "off": "B1"},
        ])
        ds = r["receipt"]["decisions"]
        self.assertTrue(ds[0]["approved"])
        self.assertFalse(ds[1]["approved"])
        self.assertEqual(ds[1]["reason"], PAIR_ALREADY_USED.format(name="S1"))
        # 仅第一对生效
        self.assertEqual(s.snapshot()["on_court"][0], "B1")
        self.assertEqual(s.snapshot()["used_count"], 1)

    def test_partial_approval_only_approved_take_effect(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        r = s.submit_sheet(db, sn, [
            {"on": "B1", "off": "S1"},          # 获准
            {"on": "B1", "off": "S2"},          # B1 已在本单参与获准对，未获准
            {"on": "B2", "off": "S2"},          # 获准（未获准的一对不锁人）
        ])
        ds = r["receipt"]["decisions"]
        self.assertEqual([d["approved"] for d in ds], [True, False, True])
        self.assertEqual(ds[1]["reason"], PAIR_ALREADY_USED.format(name="B1"))
        snap = s.snapshot()
        self.assertEqual(snap["on_court"], ["B1", "B2", "S3", "S4", "S5", "S6"])
        self.assertEqual(snap["remaining"], 4)
        self.assertEqual(r["receipt"]["approved_count"], 2)
        self.assertEqual(r["receipt"]["rejected_count"], 1)

    def test_empty_sheet_is_valid_and_consumes_dead_ball(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        r = s.submit_sheet(db, sn, [])
        self.assertTrue(r["ok"])
        self.assertEqual(r["receipt"]["approved_count"], 0)
        self.assertEqual(s.snapshot()["used_count"], 0)
        # 关单后才能进入下一死球
        self.assertTrue(s.advance_dead_ball()["ok"])
        self.assertEqual(s.snapshot()["dead_ball_no"], 2)


class SixLimitTest(unittest.TestCase):
    def test_six_substitution_cap_across_sheets(self):
        s = make_set(subs=["B1", "B2", "B3", "B4", "B5", "B6"])
        for i in range(6):
            db = i + 1
            self.assertTrue(s.advance_dead_ball()["ok"])
            r = s.create_sheet(db)
            sn = r["sheet"]["sheet_no"]
            r = s.submit_sheet(db, sn, [{"on": f"B{i+1}", "off": f"S{i+1}"}])
            self.assertTrue(r["receipt"]["decisions"][0]["approved"])
        self.assertEqual(s.snapshot()["remaining"], 0)
        # 第 7 人次：即使人员合法也因六次上限被拒
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(7)
        sn = r["sheet"]["sheet_no"]
        r = s.submit_sheet(7, sn, [{"on": "S1", "off": "B1"}])
        d = r["receipt"]["decisions"][0]
        self.assertFalse(d["approved"])
        self.assertEqual(d["reason"], PAIR_LIMIT_REACHED)


class DeadBallAndSheetLifecycleTest(unittest.TestCase):
    def test_one_sheet_per_dead_ball_open_is_idempotent(self):
        s = make_set()
        self.assertTrue(s.advance_dead_ball()["ok"])
        r1 = s.create_sheet(1)
        self.assertFalse(r1["reused"])
        r2 = s.create_sheet(1)
        self.assertTrue(r2["reused"])  # 同死球重复开单沿用原单，不另开
        self.assertEqual(r2["sheet"]["sheet_no"], r1["sheet"]["sheet_no"])
        # 未关单不能进入下一死球
        r = s.advance_dead_ball()
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], DEADBALL_HAS_OPEN_SHEET)

    def test_open_with_wrong_dead_ball_number_rejected(self):
        s = make_set()
        self.assertTrue(s.advance_dead_ball()["ok"])  # 当前死球 1
        r = s.create_sheet(2)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], OPEN_DEADBALL_MISMATCH.format(got=2, cur=1))

    def test_late_sheet_from_old_page_rejected_after_next_dead_ball(self):
        s = make_set()
        # 死球1 开单并关单
        db, sn = open_first_sheet(s)
        self.assertTrue(s.submit_sheet(db, sn, [{"on": "B1", "off": "S1"}])["ok"])
        # 下一死球已开放新单
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        self.assertEqual(sn2, 2)
        # 旧页迟交：拿死球1 + 新单号关单 → 找不到单，拒收
        r = s.submit_sheet(1, 2, [{"on": "B2", "off": "S2"}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], SHEET_NOT_FOUND.format(db=1, sn=2))
        # 旧页在旧死球号上补开新单也拒收
        r = s.create_sheet(1)
        self.assertFalse(r["ok"])
        # 当前死球开着的是单号2，错报单号5 → 单号不符拒收
        r = s.submit_sheet(2, 5, [])
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], SHEET_NUMBER_MISMATCH.format(sn=5, db=2, open_sn=2))
        # 完全不存在的编号 → 通用拒收
        r = s.submit_sheet(9, 9, [])
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], SHEET_NOT_FOUND.format(db=9, sn=9))

    def test_replay_same_content_returns_original_decisions(self):
        s = make_set()
        db, sn = open_first_sheet(s)
        pairs = [
            {"on": "B1", "off": "S1"},
            {"on": "B1", "off": "S2"},  # 当时未获准
        ]
        first = s.submit_sheet(db, sn, pairs)
        self.assertFalse(first["replayed"])
        # 原样重报：返回当时裁定，不重复计人次
        again = s.submit_sheet(db, sn, [dict(p) for p in pairs])
        self.assertTrue(again["ok"])
        self.assertTrue(again["replayed"])
        self.assertEqual(again["receipt"]["decisions"],
                         first["receipt"]["decisions"])
        self.assertEqual(s.snapshot()["used_count"], 1)
        # 同号改内容 → 拒收
        changed = s.submit_sheet(db, sn, [{"on": "B2", "off": "S2"}])
        self.assertFalse(changed["ok"])
        self.assertEqual(changed["error"], REPLAY_CHANGED)
        # get_sheet 凭号查询
        got = s.fetch_sheet(db, sn)
        self.assertTrue(got["ok"])
        self.assertEqual(got["receipt"]["sheet_no"], sn)
        # 未关单据不可查
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        sn2 = r["sheet"]["sheet_no"]
        self.assertFalse(s.fetch_sheet(2, sn2)["ok"])

    def test_sheet_numbers_increase_but_key_is_db_plus_sheet(self):
        s = make_set()
        db1, sn1 = open_first_sheet(s)
        self.assertEqual((db1, sn1), (1, 1))
        s.submit_sheet(1, 1, [])
        self.assertTrue(s.advance_dead_ball()["ok"])
        r = s.create_sheet(2)
        self.assertEqual((r["sheet"]["dead_ball_no"], r["sheet"]["sheet_no"]), (2, 2))


class TwoPageInterleaveTest(unittest.TestCase):
    def test_other_page_can_close_open_sheet(self):
        """模拟两页：A 页开单等待回执，B 页凭同一编号关单，A 页再原样重报。"""
        s = make_set()
        # A 页：推进死球并开单
        self.assertTrue(s.advance_dead_ball()["ok"])
        opened = s.create_sheet(1)
        self.assertTrue(opened["ok"])
        # B 页：看到同一开单，按裁判信号关单
        snap_b = s.snapshot()
        self.assertIsNotNone(snap_b["open_sheet"])
        closed = s.submit_sheet(1, snap_b["open_sheet"]["sheet_no"],
                               [{"on": "B1", "off": "S1"}])
        self.assertTrue(closed["ok"])
        self.assertTrue(closed["receipt"]["decisions"][0]["approved"])
        # A 页回执到达前刷新：单据已关、无 open_sheet
        self.assertIsNone(s.snapshot()["open_sheet"])
        # A 页凭原号原样重报，拿到同一份裁定
        replay = s.submit_sheet(1, 1, [{"on": "B1", "off": "S1"}])
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["receipt"]["decisions"],
                         closed["receipt"]["decisions"])
        # A 页改内容重报 → 拒收
        self.assertFalse(s.submit_sheet(1, 1, [{"on": "B2", "off": "S2"}])["ok"])

    def test_concurrent_open_and_close_under_threads(self):
        """两线程并发：一个开单/重报，一个关单，状态保持一致、无异常。"""
        s = make_set()
        self.assertTrue(s.advance_dead_ball()["ok"])
        errors = []

        def page_a():
            try:
                r = s.create_sheet(1)
                assert r["ok"]
                # 等待 B 关单后原样重报
                for _ in range(500):
                    if s.snapshot()["open_sheet"] is None:
                        break
                    time.sleep(0.002)
                replay = s.submit_sheet(1, 1, [{"on": "B1", "off": "S1"}])
                assert replay["ok"] and replay["replayed"]
            except AssertionError as e:
                errors.append(str(e))

        def page_b():
            try:
                for _ in range(500):
                    if s.snapshot()["open_sheet"] is not None:
                        break
                    time.sleep(0.002)
                assert s.snapshot()["open_sheet"] is not None
                r = s.submit_sheet(1, 1, [{"on": "B1", "off": "S1"}])
                assert r["ok"]
            except AssertionError as e:
                errors.append(str(e))

        t1 = threading.Thread(target=page_a)
        t2 = threading.Thread(target=page_b)
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(errors, [])
        self.assertEqual(s.snapshot()["used_count"], 1)
        self.assertEqual(s.snapshot()["on_court"][0], "B1")


class SubWebLayerTest(unittest.TestCase):
    def setUp(self):
        sub_set.reset()  # 蓝图单例在各用例间共享，先重置
        self.app = create_app()
        self.client = self.app.test_client()

    def post_json(self, url, body):
        return self.client.post(url, data=json.dumps(body),
                                content_type="application/json")

    def test_page_and_state_endpoint(self):
        resp = self.client.get("/sub/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("单局换人记录".encode(), resp.data)
        resp = self.client.get("/sub/api/state")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()["snapshot"]["registered"])

    def test_full_flow_via_http(self):
        r = self.post_json("/sub/api/register",
                           {"starters": STARTERS, "subs": SUBS})
        self.assertTrue(r.get_json()["ok"])
        self.assertTrue(self.client.post("/sub/api/dead-ball").get_json()["ok"])
        r = self.post_json("/sub/api/open-sheet", {"dead_ball_no": 1})
        self.assertEqual(r.get_json()["sheet"]["sheet_no"], 1)
        # 两页交错：另一请求直接关单
        r = self.post_json("/sub/api/close-sheet", {
            "dead_ball_no": 1, "sheet_no": 1,
            "pairs": [{"on": "B1", "off": "S1"},
                      {"on": "B1", "off": "S2"}],
        })
        body = r.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual([d["approved"] for d in body["receipt"]["decisions"]],
                         [True, False])
        # 原样重报
        r = self.post_json("/sub/api/close-sheet", {
            "dead_ball_no": 1, "sheet_no": 1,
            "pairs": [{"on": "B1", "off": "S1"},
                      {"on": "B1", "off": "S2"}],
        })
        self.assertTrue(r.get_json()["replayed"])
        # 改内容拒收
        r = self.post_json("/sub/api/close-sheet", {
            "dead_ball_no": 1, "sheet_no": 1,
            "pairs": [{"on": "B2", "off": "S2"}],
        })
        self.assertFalse(r.get_json()["ok"])
        # 迟交拒收：进入死球2 开新单后，旧死球号关新单号
        self.assertTrue(self.client.post("/sub/api/dead-ball").get_json()["ok"])
        r = self.post_json("/sub/api/open-sheet", {"dead_ball_no": 2})
        self.assertEqual(r.get_json()["sheet"]["sheet_no"], 2)
        r = self.post_json("/sub/api/close-sheet",
                           {"dead_ball_no": 1, "sheet_no": 2, "pairs": []})
        self.assertFalse(r.get_json()["ok"])
        # 单据查询
        r = self.client.get("/sub/api/sheet/1/1")
        self.assertTrue(r.get_json()["ok"])
        # 重置
        self.assertTrue(self.client.post("/sub/api/reset").get_json()["ok"])
        self.assertFalse(self.client.get("/sub/api/state")
                         .get_json()["snapshot"]["registered"])

    def test_bad_json_body(self):
        resp = self.client.post("/sub/api/register", data="nope",
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        resp = self.post_json("/sub/api/open-sheet", {"dead_ball_no": "x"})
        self.assertEqual(resp.status_code, 400)

    def test_homepage_has_entry_link(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'href="/sub/"', resp.data)
        self.assertIn("单局换人记录".encode(), resp.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
