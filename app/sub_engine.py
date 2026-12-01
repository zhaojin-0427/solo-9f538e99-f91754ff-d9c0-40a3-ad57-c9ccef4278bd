"""单局换人裁定核心逻辑（无 Web 依赖，可独立单测）。

业务规则
--------
* 记录员先登记本队六名首发与替补；查看在场名单与剩余次数时，始终按最近一次
  完整登记显示（重新完整登记即重置本局换人状态）。
* 死球时按递牌顺序填一张换人单，单上每对为「场下队员 on 换下场上队员 off」，
  按单上顺序逐对裁定，获准的换人立即生效，未获准的逐对标明原因。
* 一局最多换六人次；一张单里每人最多参与一对获准的换人。
* 首发只可被换下一次；回场时只能换下顶替自己的那名替补。
  替补只可上场一次，且只能由被其顶替的那名首发换下。
* 每次死球只裁定一张新单；死球编号与单号构成单据唯一标识：
    - 旧页迟交的新单，即使下一死球已开放，也一律拒收；
    - 凭（死球编号，单号）原样重报已关单，返回当时裁定；同号改内容拒收。
* 两页共享同一局状态：一页开单等待回执期间，另一页可按裁判信号关单。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Optional

MAX_SUBSTITUTIONS = 6

# ---- 裁定原因（稳定文案，测试与页面直接引用） ----
NOT_REGISTERED = "尚未完成本队六名首发与替补登记，不能操作"
DEADBALL_HAS_OPEN_SHEET = "当前死球尚有未关单，须先关单才能进入下一次死球"
OPEN_DEADBALL_MISMATCH = "死球编号 {got} 与当前死球编号 {cur} 不一致，拒开新单"
SHEET_NOT_FOUND = (
    "找不到死球 {db} 单号 {sn} 对应的已开单，拒收"
    "（旧页迟交的新单即使下一死球已开放也须拒收）"
)
SHEET_NUMBER_MISMATCH = (
    "单号 {sn} 与死球 {db} 已开单号 {open_sn} 不符，拒收"
)
REPLAY_CHANGED = "同一（死球编号，单号）改报内容，拒收；只接受原样重报"
PAIR_NOT_DICT = "第 {seq} 对数据格式错误，未获准"
PAIR_NAME_UNKNOWN = "球员“{name}”不在本队登记名单内，未获准"
PAIR_SAME_PERSON = "换上与换下为同一人，未获准"
PAIR_ALREADY_USED = (
    "“{name}”已在本单参与过一对获准换人，每人每单最多参与一对，未获准"
)
PAIR_LIMIT_REACHED = "本局换人次已达六次上限，未获准"
OFF_NOT_ON_COURT = "“{name}”当前在场下，只有场上队员可被换下，未获准"
ON_ALREADY_ON_COURT = "“{name}”当前在场上，只有场下队员可上场，未获准"
STARTER_LOCKED = "首发“{name}”已被换下过一次，不得再次被换下，未获准"
ON_IS_NOT_SUBSTITUTE = "首发只可由替补换下，“{name}”不是替补，未获准"
SUBSTITUTE_LOCKED = "替补“{name}”已上场过一次，不得再次上场，未获准"
WRONG_STARTER_RETURN = (
    "替补只可由顶替其位置的首发换下，“{name}”不是其对应首发，未获准"
)


def _ok(**extra) -> dict:
    data = {"ok": True, "error": None}
    data.update(extra)
    return data


def _fail(error: str, **extra) -> dict:
    data = {"ok": False, "error": error}
    data.update(extra)
    return data


@dataclass
class StoredSheet:
    dead_ball_no: int
    sheet_no: int
    closed: bool = False
    pairs: list = field(default_factory=list)          # 原样保存的入单内容
    decisions: Optional[list] = None                   # 关单后的逐对裁定


class SubSet:
    """一局比赛的换人状态机；所有公开方法均加锁，供两页并发调用。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._reset_locked()

    def _reset_locked(self):
        self.starters: list[str] = []
        self.subs: list[str] = []
        self.roster: set[str] = set()
        self.on_court: list[str] = []                  # 保持位置顺序的六人名单
        self.starter_used: dict[str, bool] = {}        # 首发是否已被换下过（一次）
        self.sub_used: dict[str, bool] = {}            # 替补是否已上场过（一次）
        self.replacement: dict[str, str] = {}          # 首发<->顶替替补 双向映射
        self.remaining: int = MAX_SUBSTITUTIONS
        self.dead_ball_no: int = 0
        self.open_sheet: Optional[StoredSheet] = None
        self.sheets: list[StoredSheet] = []

    # ------------------------------------------------------------------ 登记
    def register(self, starters, subs) -> dict:
        """完整登记六名首发与替补；成功即按最近一次完整登记重置本局。"""
        with self._lock:
            errors = []
            if not isinstance(starters, list) or not isinstance(subs, list):
                return _fail("首发与替补名单格式错误")
            norm_starters = [str(x).strip() for x in starters]
            norm_subs = [str(x).strip() for x in subs]
            if len(norm_starters) != 6 or any(not x for x in norm_starters):
                errors.append("须完整填写六名首发队员")
            elif len(set(norm_starters)) != 6:
                errors.append("首发名单中存在重名队员")
            if not norm_subs or any(not x for x in norm_subs):
                errors.append("须至少登记一名替补队员")
            elif len(set(norm_subs)) != len(norm_subs):
                errors.append("替补名单中存在重名队员")
            if not errors and set(norm_starters) & set(norm_subs):
                errors.append("替补与首发不得重名")
            if errors:
                return _fail("；".join(errors))

            self._reset_locked()
            self.starters = norm_starters
            self.subs = norm_subs
            self.roster = set(norm_starters) | set(norm_subs)
            self.on_court = list(norm_starters)
            self.starter_used = {name: False for name in norm_starters}
            self.sub_used = {name: False for name in norm_subs}
            return _ok(snapshot=self.snapshot())

    def reset(self) -> dict:
        with self._lock:
            self._reset_locked()
            return _ok(snapshot=self.snapshot())

    # ------------------------------------------------------------- 死球/开单
    def advance_dead_ball(self) -> dict:
        """进入下一次死球；仍有未关单时拒绝。"""
        with self._lock:
            if not self.starters:
                return _fail(NOT_REGISTERED)
            if self.open_sheet is not None:
                return _fail(DEADBALL_HAS_OPEN_SHEET)
            self.dead_ball_no += 1
            return _ok(dead_ball_no=self.dead_ball_no, snapshot=self.snapshot())

    def create_sheet(self, dead_ball_no) -> dict:
        """在指定死球开一张新单；同一死球重复开单返回已开单据（不另开新单）。"""
        with self._lock:
            if not self.starters:
                return _fail(NOT_REGISTERED)
            if not isinstance(dead_ball_no, int) or isinstance(dead_ball_no, bool):
                return _fail("死球编号必须为整数")
            if dead_ball_no != self.dead_ball_no:
                return _fail(OPEN_DEADBALL_MISMATCH.format(
                    got=dead_ball_no, cur=self.dead_ball_no))
            if self.open_sheet is not None:
                return _ok(reused=True, sheet=self._sheet_summary(self.open_sheet),
                           snapshot=self.snapshot())
            sheet_no = max((sh.sheet_no for sh in self.sheets), default=0) + 1
            sheet = StoredSheet(dead_ball_no=dead_ball_no, sheet_no=sheet_no)
            self.sheets.append(sheet)
            self.open_sheet = sheet
            return _ok(reused=False, sheet=self._sheet_summary(sheet),
                       snapshot=self.snapshot())

    # ----------------------------------------------------------------- 关单
    def submit_sheet(self, dead_ball_no, sheet_no, pairs) -> dict:
        """关单并逐对裁定；已关单走重报校验，找不到单一律拒收。"""
        with self._lock:
            if not self.starters:
                return _fail(NOT_REGISTERED)
            if not isinstance(dead_ball_no, int) or isinstance(dead_ball_no, bool):
                return _fail("死球编号必须为整数")
            if not isinstance(sheet_no, int) or isinstance(sheet_no, bool):
                return _fail("单号必须为整数")
            if not isinstance(pairs, list):
                return _fail("换人单内容格式错误")

            norm_pairs = []
            for i, pair in enumerate(pairs, start=1):
                if not isinstance(pair, dict):
                    return _fail(PAIR_NOT_DICT.format(seq=i))
                on = str(pair.get("on") or "").strip()
                off = str(pair.get("off") or "").strip()
                if not on or not off:
                    return _fail(PAIR_NOT_DICT.format(seq=i))
                norm_pairs.append({"on": on, "off": off})

            sheet = self._find_sheet(dead_ball_no, sheet_no)
            if sheet is None:
                # 编号对不上当前开单时给出更具体的拒收原因
                if (self.open_sheet is not None
                        and self.open_sheet.dead_ball_no == dead_ball_no
                        and self.open_sheet.sheet_no != sheet_no):
                    return _fail(SHEET_NUMBER_MISMATCH.format(
                        sn=sheet_no, db=dead_ball_no,
                        open_sn=self.open_sheet.sheet_no))
                return _fail(SHEET_NOT_FOUND.format(db=dead_ball_no, sn=sheet_no))

            if sheet.closed:
                if norm_pairs == sheet.pairs:
                    return _ok(replayed=True, receipt=self._receipt(sheet),
                               snapshot=self.snapshot())
                return _fail(REPLAY_CHANGED)

            decisions = self._adjudicate(norm_pairs)
            sheet.pairs = norm_pairs
            sheet.decisions = decisions
            sheet.closed = True
            self.open_sheet = None
            return _ok(replayed=False, receipt=self._receipt(sheet),
                       snapshot=self.snapshot())

    def fetch_sheet(self, dead_ball_no, sheet_no) -> dict:
        """凭（死球编号，单号）查询已关单据当时的裁定。"""
        with self._lock:
            if not self.starters:
                return _fail(NOT_REGISTERED)
            sheet = self._find_sheet(dead_ball_no, sheet_no)
            if sheet is None or not sheet.closed:
                return _fail(SHEET_NOT_FOUND.format(db=dead_ball_no, sn=sheet_no))
            return _ok(receipt=self._receipt(sheet))

    # ------------------------------------------------------------- 裁定内核
    def _adjudicate(self, pairs: list) -> list:
        # 仅在工作副本上裁定，全部逐对处理完再提交正式状态
        court = list(self.on_court)
        court_set = set(court)
        starter_used = dict(self.starter_used)
        sub_used = dict(self.sub_used)
        repl = dict(self.replacement)
        remaining = self.remaining
        used_in_sheet: set[str] = set()
        decisions = []

        for seq, pair in enumerate(pairs, start=1):
            on, off = pair["on"], pair["off"]
            reason = None

            unknown = next((n for n in (on, off) if n not in self.roster), None)
            if unknown is not None:
                reason = PAIR_NAME_UNKNOWN.format(name=unknown)
            elif on == off:
                reason = PAIR_SAME_PERSON
            elif on in used_in_sheet or off in used_in_sheet:
                name = on if on in used_in_sheet else off
                reason = PAIR_ALREADY_USED.format(name=name)
            elif remaining <= 0:
                reason = PAIR_LIMIT_REACHED
            elif off not in court_set:
                reason = OFF_NOT_ON_COURT.format(name=off)
            elif on in court_set:
                reason = ON_ALREADY_ON_COURT.format(name=on)
            elif off in self.starters:
                # 场上首发被场下队员换下
                if starter_used[off]:
                    reason = STARTER_LOCKED.format(name=off)
                elif on not in self.subs:
                    reason = ON_IS_NOT_SUBSTITUTE.format(name=on)
                elif sub_used[on]:
                    reason = SUBSTITUTE_LOCKED.format(name=on)
            else:
                # 场上替补被换下：只允许其对应首发回场
                starter = repl.get(off)
                if on != starter:
                    reason = WRONG_STARTER_RETURN.format(name=on)

            approved = reason is None
            decisions.append({
                "seq": seq, "on": on, "off": off,
                "approved": approved, "reason": reason,
            })
            if not approved:
                continue

            # 提交本对换人到工作副本
            idx = court.index(off)
            court[idx] = on
            court_set.discard(off)
            court_set.add(on)
            used_in_sheet.update((on, off))
            remaining -= 1
            if off in self.starters:
                starter_used[off] = True
                sub_used[on] = True
                repl[off] = on
                repl[on] = off
            else:
                # 首发回场：两项“只用一次”标记保持 True，不得再换
                starter_used[on] = True
                sub_used[off] = True

        # 全部裁定完成，提交正式状态
        self.on_court = court
        self.starter_used = starter_used
        self.sub_used = sub_used
        self.replacement = repl
        self.remaining = remaining
        return decisions

    # ------------------------------------------------------------- 状态视图
    def snapshot(self) -> dict:
        """按最近一次完整登记给出当前在场名单、剩余次数与单据情况。"""
        with self._lock:
            if not self.starters:
                return {
                    "registered": False,
                    "starters": [], "subs": [], "roster": [],
                    "on_court": [], "remaining": MAX_SUBSTITUTIONS,
                    "used_count": 0, "dead_ball_no": self.dead_ball_no,
                    "open_sheet": None, "players": [], "sheets": [],
                }
            players = []
            for name in self.starters:
                players.append({
                    "name": name, "role": "starter",
                    "on_court": name in self.on_court,
                    "used": self.starter_used[name],
                    "paired_with": self.replacement.get(name),
                })
            for name in self.subs:
                players.append({
                    "name": name, "role": "sub",
                    "on_court": name in self.on_court,
                    "used": self.sub_used[name],
                    "paired_with": self.replacement.get(name),
                })
            return {
                "registered": True,
                "starters": list(self.starters),
                "subs": list(self.subs),
                "roster": sorted(self.roster),
                "on_court": list(self.on_court),
                "remaining": self.remaining,
                "used_count": MAX_SUBSTITUTIONS - self.remaining,
                "dead_ball_no": self.dead_ball_no,
                "open_sheet": (self._sheet_summary(self.open_sheet)
                               if self.open_sheet else None),
                "players": players,
                "sheets": [self._receipt(s) for s in self.sheets if s.closed],
            }

    # ----------------------------------------------------------------- 辅助
    def _find_sheet(self, dead_ball_no: int, sheet_no: int):
        for sheet in self.sheets:
            if sheet.dead_ball_no == dead_ball_no and sheet.sheet_no == sheet_no:
                return sheet
        return None

    @staticmethod
    def _sheet_summary(sheet: StoredSheet) -> dict:
        return {
            "dead_ball_no": sheet.dead_ball_no,
            "sheet_no": sheet.sheet_no,
            "closed": sheet.closed,
        }

    @staticmethod
    def _receipt(sheet: StoredSheet) -> dict:
        decisions = sheet.decisions or []
        return {
            "dead_ball_no": sheet.dead_ball_no,
            "sheet_no": sheet.sheet_no,
            "closed": sheet.closed,
            "pairs": list(sheet.pairs),
            "decisions": decisions,
            "approved_count": sum(1 for d in decisions if d["approved"]),
            "rejected_count": sum(1 for d in decisions if not d["approved"]),
        }
