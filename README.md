# 排球错发撤分核对（Flask）

裁判叫停错发后，记录员用本工具核对**应撤几分**。录入同一常规局内、
从尚无错发时点起算的一个回合片段（片段内未换人，最多 40 个已记分回合，
叫停前双方均低于 24 分），程序枚举所有与录入线索相容的轮转/胜方推演，
按首次错发球号列出可能撤分数；首错球号与撤分数均唯一才给改判比分。

## 规则口径

1. 两份六人轮序（应执行 / 实际使用）都从片段起始的**一号位**排起，
   按 0..5 位循环；本队每“接过一次发球权”（side-out）轮转一位，
   连续发球不轮转。
2. 每球胜方得 1 分并发下一球。
3. 错发：本队发球球中，实际发球员与应执行发球员不一致。
4. 叫停球另填本队发球员，**不计原分**；只考虑叫停时本队确实处于错发的记法。
5. 撤分数 = 本队自首次错发的那个球起（含该球）在记分段内得到的原分之和，
   对方得分不撤；叫停球本身不产生撤分。
6. 所有相容推演中“首错球号”和“撤分数”都唯一 → 给改判比分
   （本队减撤分、对方加 1）；否则标 **待复核**；
   没有任何相容推演 → **线索冲突**，保留录入并撤下旧结论。
7. 首次错发可能落在某个记分段球（球号 1..N），也可能就是叫停球（球号 N+1，
   此时撤 0 分，对方仅加 1）。

## 用 Docker Compose 启动

```bash
docker compose up --build -d
# 打开 http://localhost:8000
docker compose logs -f
docker compose down
```

容器以 gunicorn 提供服务，含 `/healthz` 健康检查。

## 本地直接运行（无 Docker 时）

```bash
python3 -m pip install -r requirements.txt   # 或使用独立虚拟环境
python3 run.py                               # http://localhost:8000
```

## 页面用法

1. 填两份轮序（各 6 个名字，名单必须相同、仅次序可不同）。
2. 填片段起始/截止比分与首球发球方，点“按比分生成回合行”，
   行数自动等于比分差（即已记分回合数）。
3. 逐球填已知胜方和看到的本队发球员，**未知留空**；
   发球员只在本队发球球可填，名字须在实际轮序名单内。
4. 填叫停球本队发球员（可留空），提交。
5. 结论区给出：可改判（含改判比分与一条完整逐球推演）/ 待复核
   （列出全部候选组合）/ 线索冲突（保留录入、撤下旧结论）/ 录入有误。

## JSON API

`POST /api/analyze`，请求体示例：

```json
{
  "expected_order": ["甲","乙","丙","丁","戊","己"],
  "actual_order":   ["乙","丙","丁","戊","己","甲"],
  "start_our": 0, "start_opp": 0,
  "end_our": 3, "end_opp": 1,
  "first_server": "opp",
  "rallies": [
    {"winner": "our", "server": ""},
    {"winner": "our", "server": "丙"},
    {"winner": "opp", "server": "丙"},
    {"winner": "our", "server": ""}
  ],
  "stoppage_server": "戊"
}
```

返回 `status` 为 `ok` / `review` / `conflict` / `error`，
`candidates` 列出每个相容的 `{first_wrong_ball, withdraw, paths}`，
`ok` 时另含 `corrected` 与 `trace`。

## 自测

```bash
python3 -m unittest discover -s tests -v
```

18 个用例覆盖：唯一改判、留空仍唯一、歧义待复核、线索冲突、
叫停球首错（撤 0）、无错发、零回合片段、输入校验、40 球上限、
轮转机制、撤分口径及 Web/API 端到端。

## 目录结构

```
app/
  engine.py            # 纯逻辑：校验 + 枚举 DP + 结论聚合（无 Web 依赖）
  routes.py            # Flask 表单路由与 JSON API
  templates/index.html # 单页表单与结论渲染（原生 JS，无前端依赖）
tests/test_engine.py   # unittest 自测
run.py                 # 本地开发入口
Dockerfile / docker-compose.yml / requirements.txt
```

## 实现说明与限制

- 枚举用逐球动态规划：状态为（发球方、累计轮转次数、本队累计胜分、
  首错球前本队胜分），对每个候选首错球号分别求可行状态集合，
  40 球全空线索下耗时约 40ms。
- 仅处理常规局（非决胜局）24 分前的片段；不换人、不涉及自由人等特殊替换。
- 轮序按“同名球员六人、名单一致仅次序不同”建模；不持久化任何数据，
  每次提交重新计算，冲突时原样回填表单。
