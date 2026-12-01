"""核心逻辑与 Web 端到端自测（标准库 unittest，无需第三方依赖）。

运行：PYTHONPATH=. python -m unittest -v
"""
import json
import unittest

from app import create_app
from app.engine import analyze

EXPECTED = ["甲", "乙", "丙", "丁", "戊", "己"]
# 实际轮序整体错位一位：片段起始实际由乙站一号位
ACTUAL_SHIFT = ["乙", "丙", "丁", "戊", "己", "甲"]


def base_payload(**over):
    # 手工推演（actual 相对 expected 错位一位，首球对方发）：
    # 球1 对方发，本队胜 -> 本队接过发球权，轮转1（实际[1]=丙发，应甲=错发）
    # 球2 本队丙错发，本队再胜 -> 仍丙发（不轮转），本队第 2 分
    # 球3 本队丙错发，对方胜 -> 对方接过发球权，轮转2，比分 2:1
    # 球4 对方发，本队胜 -> 本队接过发球权，轮转3（实际[3]=戊发，应甲=错发），3:1
    # 叫停球：本队戊发（仍错发）；首错为球 2，球 2 起本队原分=球2、球4 共 2 分
    payload = {
        "expected_order": EXPECTED,
        "actual_order": ACTUAL_SHIFT,
        "start_our": 0,
        "start_opp": 0,
        "end_our": 3,
        "end_opp": 1,
        "first_server": "opp",
        "rallies": [
            {"winner": "our", "server": ""},   # 1 对方发球，本队 side-out
            {"winner": "our", "server": "丙"},  # 2 本队错发（应甲实丙），本队得分
            {"winner": "opp", "server": "丙"},  # 3 本队错发，对方 side-out
            {"winner": "our", "server": ""},   # 4 对方发球，本队 side-out
        ],
        "stoppage_server": "戊",
    }
    payload.update(over)
    return payload


class EngineDeterministicTest(unittest.TestCase):
    def test_full_clues_unique_correction(self):
        """完整线索：首错第 2 球，撤 2 分（球2、球4 本队得分），改判 1:2。"""
        r = analyze(base_payload())
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 2)
        self.assertEqual(r["candidates"][0]["withdraw"], 2)
        self.assertEqual(r["corrected"], {"our": 1, "opp": 2})
        # 叫停球被标记为错发且不计分
        stop = r["trace"][-1]
        self.assertTrue(stop["stoppage"] and stop["wrong"])
        self.assertIsNone(stop["winner"])
        # 第 2 球为首次错发，球 1 正常
        self.assertTrue(r["trace"][1]["wrong"])
        self.assertFalse(r["trace"][0]["wrong"])

    def test_blank_servers_still_unique(self):
        """去掉发球员目击线索，仅靠比分与轮序仍应得到唯一结论。"""
        p = base_payload()
        for row in p["rallies"]:
            row["server"] = ""
        p["stoppage_server"] = ""
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 2)
        self.assertEqual(r["candidates"][0]["withdraw"], 2)
        self.assertEqual(r["corrected"], {"our": 1, "opp": 2})

    def test_blank_winners_goes_review(self):
        """胜方全部未知：存在多种相容推演，应判待复核并列出组合。"""
        p = base_payload()
        for row in p["rallies"]:
            row["winner"] = ""
            row["server"] = ""
        p["stoppage_server"] = ""
        r = analyze(p)
        self.assertEqual(r["status"], "review", r)
        balls = {c["first_wrong_ball"] for c in r["candidates"]}
        self.assertIn(2, balls)          # 手工场景的解仍在候选中
        self.assertGreater(len(balls), 1)

    def test_conflicting_clue_conflict_status(self):
        """发球员目击与轮序推演矛盾：线索冲突，保留录入、撤下结论。"""
        p = base_payload()
        p["rallies"][1]["server"] = "甲"  # 第 2 球声称实际由甲发，与错位轮序矛盾
        r = analyze(p)
        self.assertEqual(r["status"], "conflict", r)
        self.assertEqual(r["candidates"], [])
        self.assertTrue(r["errors"])

    def test_stoppage_is_first_wrong(self):
        """记分段内本队从未发球，叫停球才首次错发：撤 0 分，对方加 1。"""
        # 三个球全为对方发球且对方得分，叫停时仍是对方发球 -> 不满足本队叫停，
        # 故构造：末球对方发、本队 side-out，叫停本队首次发球即错发。
        p = base_payload(
            start_our=0, start_opp=0, end_our=1, end_opp=2,
            first_server="opp",
            rallies=[
                {"winner": "opp", "server": ""},  # 1 对方发对方胜
                {"winner": "opp", "server": ""},  # 2 对方发对方胜
                {"winner": "our", "server": ""},  # 3 对方发本队胜 -> 轮转1，本队乙发
            ],
            stoppage_server="丙",                # 应甲实丙：叫停球首错
        )
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 4)  # N+1
        self.assertEqual(r["candidates"][0]["withdraw"], 0)
        self.assertEqual(r["corrected"], {"our": 1, "opp": 3})

    def test_no_wrong_at_all_is_conflict(self):
        """实际与应执行完全一致且叫停也正常：不存在错发，属线索冲突。"""
        p = base_payload(
            actual_order=EXPECTED,
            start_our=0, start_opp=0, end_our=1, end_opp=0,
            first_server="our",
            rallies=[{"winner": "our", "server": "甲"}],
            stoppage_server="甲",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "conflict", r)

    def test_zero_rally_fragment(self):
        """无已记分回合，首球即被叫停：叫停球首错，撤 0 分。"""
        p = base_payload(
            start_our=5, start_opp=5, end_our=5, end_opp=5,
            first_server="our",
            rallies=[],
            stoppage_server="乙",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 1)
        self.assertEqual(r["candidates"][0]["withdraw"], 0)
        self.assertEqual(r["corrected"], {"our": 5, "opp": 6})

    def test_validation_errors(self):
        p = base_payload()
        p["expected_order"] = ["甲", "甲", "丙", "丁", "戊", "己"]  # 重名
        r = analyze(p)
        self.assertEqual(r["status"], "error")
        self.assertTrue(any("重名" in e for e in r["errors"]))

        p = base_payload()
        p["end_our"] = 24
        r = analyze(p)
        self.assertEqual(r["status"], "error")
        self.assertTrue(any("24" in e for e in r["errors"]))

        p = base_payload()
        p["rallies"] = p["rallies"][:3]  # 行数与比分差不符
        r = analyze(p)
        self.assertEqual(r["status"], "error")
        self.assertTrue(any("回合数" in e for e in r["errors"]))

    def test_max_40_rallies_cap(self):
        p = base_payload()
        p["end_our"] = 23
        p["end_opp"] = 23
        p["rallies"] = [{"winner": "", "server": ""} for _ in range(46)]
        r = analyze(p)
        self.assertEqual(r["status"], "error")
        self.assertTrue(any("40" in e for e in r["errors"]))


class RotationMechanicsTest(unittest.TestCase):
    def test_wrong_serve_delayed_until_stoppage(self):
        """前两个轮转位置两序一致：rot2 本队首次发球就是叫停球 => 首错在叫停球，撤 0。"""
        expected = ["甲", "乙", "丙", "丁", "戊", "己"]
        # 位置 0、1 与应执行一致，位置 2 起错位
        actual = ["甲", "乙", "丁", "丙", "戊", "己"]
        # 球1 本队甲正常发（rot0），本队胜（仍甲发，比分1:0）
        # 球2 本队甲正常发（rot0），对方胜 -> 对方接过发球权，rot1，1:1
        # 球3 对方发，本队胜 -> 本队接过发球权，rot2，2:1；rot2 本队尚未发过球
        # 叫停球是 rot2 本队首球：应丙实丁=首次错发，撤 0 分，对方加 1
        p = base_payload(
            expected_order=expected, actual_order=actual,
            start_our=0, start_opp=0, end_our=2, end_opp=1,
            first_server="our",
            rallies=[
                {"winner": "our", "server": "甲"},
                {"winner": "opp", "server": "甲"},
                {"winner": "our", "server": ""},
            ],
            stoppage_server="丁",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 4)  # N+1 叫停球
        self.assertEqual(r["candidates"][0]["withdraw"], 0)
        self.assertEqual(r["corrected"], {"our": 2, "opp": 2})
        flags = [(t["ball"], t["wrong"]) for t in r["trace"] if not t.get("stoppage")]
        self.assertEqual(flags, [(1, False), (2, False), (3, False)])
        self.assertTrue(r["trace"][-1]["wrong"] and r["trace"][-1]["stoppage"])

    def test_wrong_serve_on_second_rotation_within_rallies(self):
        """rot2 位置在记分段内就由本队发过球：首错落在记分段球而非叫停球。"""
        expected = ["甲", "乙", "丙", "丁", "戊", "己"]
        actual = ["甲", "乙", "丁", "丙", "戊", "己"]
        # 球1 本队甲正常发（rot0），对方胜 -> 对方接过发球权，rot1，0:1
        # 球2 对方发，对方胜（仍对方发），0:2
        # 球3 对方发，本队胜 -> 本队接过发球权，rot2，1:2；本队尚未在 rot2 发球
        # 球4 本队丁错发（应丙），本队胜（连续发球不轮转），2:2
        # 叫停球丁仍错发；首错球4，本队自球4 起原分 1 分 => 撤 1
        p = base_payload(
            expected_order=expected, actual_order=actual,
            start_our=0, start_opp=0, end_our=2, end_opp=2,
            first_server="our",
            rallies=[
                {"winner": "opp", "server": "甲"},
                {"winner": "opp", "server": ""},
                {"winner": "our", "server": ""},
                {"winner": "our", "server": "丁"},
            ],
            stoppage_server="丁",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 4)
        self.assertEqual(r["candidates"][0]["withdraw"], 1)
        self.assertEqual(r["corrected"], {"our": 1, "opp": 3})
        flags = [(t["ball"], t["wrong"]) for t in r["trace"] if not t.get("stoppage")]
        self.assertEqual(flags, [(1, False), (2, False), (3, False), (4, True)])

    def test_rotation_advances_only_on_serve_receive(self):
        """长片段枚举在 40 球上限内可完成，且每个候选撤分不超过本队总得分。"""
        rallies = [{"winner": "", "server": ""} for _ in range(20)]
        p = base_payload(
            start_our=0, start_opp=0, end_our=10, end_opp=10,
            rallies=rallies, stoppage_server="",
        )
        r = analyze(p)
        self.assertIn(r["status"], ("ok", "review"))
        for c in r["candidates"]:
            self.assertGreaterEqual(c["withdraw"], 0)
            self.assertLessEqual(c["withdraw"], 10)

    def test_identical_orders_never_wrong(self):
        """两份轮序一致：任何位置都不会错发，叫停也不例外 => 线索冲突。"""
        rallies = [{"winner": "", "server": ""} for _ in range(6)]
        p = base_payload(
            expected_order=EXPECTED, actual_order=EXPECTED,
            start_our=0, start_opp=0, end_our=3, end_opp=3,
            rallies=rallies, stoppage_server="",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "conflict")

    def test_withdraw_only_counts_our_points_after_first_wrong(self):
        """撤分只含首错球起本队所得原分，对方得分不撤。"""
        # 起始 1:0，本队首球由实际[0]=乙发（应甲，错发），对方胜 -> 1:1，对方发
        # 球2 对方发，本队 side-out -> 2:1，轮转1，本队由实际[1]=丙发（仍错发）
        # 叫停球丙发；首错球1 本队负（0 分），首错后本队仅球2 得 1 分 => 撤 1
        p = base_payload(
            start_our=1, start_opp=0, end_our=2, end_opp=1,
            first_server="our",
            rallies=[
                {"winner": "opp", "server": "乙"},  # 1 首球即错发，对方 side-out
                {"winner": "our", "server": ""},   # 2 对方发，本队 side-out
            ],
            stoppage_server="丁",
        )
        r = analyze(p)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["candidates"][0]["first_wrong_ball"], 1)
        # 球1 本队负（不得分），球2 本队胜且发生在首错之后 => 撤 1 分
        self.assertEqual(r["candidates"][0]["withdraw"], 1)
        self.assertEqual(r["corrected"], {"our": 1, "opp": 2})


class WebLayerTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()

    def test_get_renders_form(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("排球错发撤分核对".encode(), resp.data)

    def test_healthz(self):
        resp = self.client.get("/healthz")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["ok"])

    def test_json_api_ok(self):
        resp = self.client.post("/api/analyze", data=json.dumps(base_payload()),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["corrected"], {"our": 1, "opp": 2})

    def test_json_api_bad_body(self):
        resp = self.client.post("/api/analyze", data="not-json",
                                content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["status"], "error")

    def test_form_post_and_repopulate(self):
        p = base_payload()
        data = {}
        for i, name in enumerate(p["expected_order"], start=1):
            data[f"expected_{i}"] = name
        for i, name in enumerate(p["actual_order"], start=1):
            data[f"actual_{i}"] = name
        data.update({
            "start_our": p["start_our"], "start_opp": p["start_opp"],
            "end_our": p["end_our"], "end_opp": p["end_opp"],
            "first_server": p["first_server"],
            "stoppage_server": p["stoppage_server"],
            "row_count": len(p["rallies"]),
        })
        for i, row in enumerate(p["rallies"], start=1):
            data[f"winner_{i}"] = row["winner"]
            data[f"server_{i}"] = row["server"]
        resp = self.client.post("/", data=data)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("可改判".encode(), resp.data)
        compact = resp.data.replace(b" ", b"").replace(b"\n", b"")
        self.assertIn(b"1:2", compact)  # 改判比分 1:2

    def test_form_post_validation_error(self):
        resp = self.client.post("/", data={"row_count": 0})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("录入有误".encode(), resp.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
