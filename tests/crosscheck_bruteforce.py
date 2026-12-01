"""独立暴力枚举交叉验证（不经过 engine 的 DP，直接枚举 2^N 胜方序列）。

运行：PYTHONPATH=. python3 tests/crosscheck_bruteforce.py
"""
import itertools
import random
import sys

sys.path.insert(0, ".")
from app.engine import analyze, validate_payload, OUR, OPP  # noqa: E402


def brute_force(data):
    """返回与线索相容的 (首错球号, 撤分) 集合；空集合表示线索冲突。"""
    n = data["n"]
    expected, actual = data["expected"], data["actual"]
    results = set()
    unknown_idx = [i for i, r in enumerate(data["rallies"]) if not r["winner"]]
    fixed = [r["winner"] or None for r in data["rallies"]]

    for bits in itertools.product((OUR, OPP), repeat=len(unknown_idx)):
        winners = list(fixed)
        for idx, w in zip(unknown_idx, bits):
            winners[idx] = w
        if sum(1 for w in winners if w == OUR) != data["total_our"]:
            continue
        side, rot = data["first_server"], 0
        first_wrong = None
        our_pre = 0
        ok = True
        for i, winner in enumerate(winners, start=1):
            idx = rot % 6
            clue_s = data["rallies"][i - 1]["server"]
            if clue_s and (side != OUR or actual[idx] != clue_s):
                ok = False
                break
            if side == OUR and actual[idx] != expected[idx] and first_wrong is None:
                first_wrong = i
            # 首错尚未发生时本队得分才计入“首错前本队原分”
            if first_wrong is None and winner == OUR:
                our_pre += 1
            if winner == OUR:
                if side == OPP:
                    side, rot = OUR, rot + 1
            else:
                if side == OUR:
                    side, rot = OPP, rot + 1
        if not ok or side != OUR:
            continue
        idx = rot % 6
        if data["stoppage_server"] and actual[idx] != data["stoppage_server"]:
            continue
        if actual[idx] == expected[idx]:
            continue  # 叫停时必须确实错发
        if first_wrong is None:
            first_wrong = n + 1
        results.add((first_wrong, data["total_our"] - our_pre))
    return results


def dp_results(payload):
    r = analyze(payload)
    if r["status"] == "conflict":
        return set()
    return {(c["first_wrong_ball"], c["withdraw"]) for c in r["candidates"]}


def main():
    random.seed(20261201)
    names = ["A", "B", "C", "D", "E", "F"]
    checked = 0
    for trial in range(400):
        shift = random.randint(1, 5)
        actual = names[shift:] + names[:shift]
        if random.random() < 0.25:  # 部分位置一致的错位
            actual = names[:]
            i, j = random.sample(range(6), 2)
            actual[i], actual[j] = actual[j], actual[i]
        n = random.randint(0, 9)
        our_wins = random.randint(0, n)
        opp_wins = n - our_wins
        first_server = random.choice([OUR, OPP])
        rallies = []
        for _ in range(n):
            w = random.choice(["", OUR, OPP])
            s = random.choice([""] + actual) if random.random() < 0.4 else ""
            rallies.append({"winner": w, "server": s})
        payload = {
            "expected_order": names,
            "actual_order": actual,
            "start_our": random.randint(0, 5),
            "start_opp": random.randint(0, 5),
            "end_our": 0, "end_opp": 0,  # 占位，下面修正
            "first_server": first_server,
            "rallies": rallies,
            "stoppage_server": random.choice([""] + actual),
        }
        payload["end_our"] = payload["start_our"] + our_wins
        payload["end_opp"] = payload["start_opp"] + opp_wins
        if payload["end_our"] >= 24 or payload["end_opp"] >= 24:
            continue
        data, errs = validate_payload(payload)
        if errs:
            continue
        bf = brute_force(data)
        dp = dp_results(payload)
        checked += 1
        if bf != dp:
            print("MISMATCH trial", trial)
            print(payload)
            print("brute:", sorted(bf))
            print("dp   :", sorted(dp))
            sys.exit(1)
    print(f"交叉验证通过：{checked} 个随机场景，DP 与暴力枚举完全一致")


if __name__ == "__main__":
    main()
