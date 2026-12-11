# 澜壳回运·光学泡棉回收召回

光学展具租赁团队回收运输箱内的可周转防静电泡棉。发运临近时需要按几何和检验历史找到可复用批次。

交接结果为按精确适配和兼容路径给出的合格泡棉领用候选及隔离原因。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
python3 -m app walkthrough
python3 -m unittest
```

逐步执行同一流程时，使用一个新的 SQLite 文件。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
```

正常样例首条结果为 `FM-31`。异常样例命令报告结构化输入错误。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 收录归还批次和最近检验结果。
- 根据内腔、材质和资格召回。
- 核对静电和检验时效。
- 异常批次隔离后即时阻断推荐。
- 领用员查重新可用候选。

## 断线补查（查单请求号）

扫描枪给同一库员的每张查单分配一个 `request_no`，断线重发沿用原号。
`requery`（HTTP `POST /v1/requery` 或 `POST /v1/query-orders`，CLI `python3 -m app --role viewer --actor <库员> requery query.json`）按 `(库员, request_no)` 幂等建单：重发不新增查单，并读回首次生成的 `receipt` 回执编号；批次卡始终按当前发布重新评估，隔离后的 FM-31 不会再以可领状态出现在卡上（本场景补查卡为 FM-32，可领用）。
`GET /v1/query-orders/stats`（CLI `order-stats`）返回去重后的有货查单、已领用数与完成率，并按最初命中代次分组；领用回执重放走同一套幂等保证。完整场景见 `tests/test_requery_scenario.py`（含 8 枪 × 16 次共 128 次并发与 P95 ≤ 300ms 校验）。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19912，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，同页列出上线与回滚规则。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  journal.py         幂等回执和审计事件
  orders.py          扫描枪查单、断线补查、原回执取回与成效统计
  requery.py / scanner.py  补查工作流的同义入口
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    fitting.py       查询和写入共用的业务规则
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询和上线操作 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
