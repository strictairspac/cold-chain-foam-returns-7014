# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/requery | 扫描枪查单/断线补查：body 为 `{request_no, query}`，同库员同 request_no 只建一张查单，重放返回原 receipt 与**当前**批次卡 |
| POST | /v1/query-orders（/v1/orders、/v1/scan、/v1/query 等同义） | 同上；请求号也可用 `Idempotency-Key` 头或 `request_id` 等别名传递 |
| GET | /v1/query-orders | 列出本账号查单；`?request_no=` 取单张；`/v1/query-orders/<request_no>` 取单张回执 |
| GET | /v1/query-orders/stats（/v1/orders/stats、/v1/order-stats） | 有货查单、已领用、完成率及按最初命中代次（origin_generation）的分组 |
| POST | /v1/order-allocate | `{request_no, id, revision, need, receipt}` 在同一事务内执行 allocate_foam 并把领用记到查单；`Idempotency-Key` 或领用回执号保证重送一次只扣一次库存 |
| POST | /v1/order-receipt | 仅登记领用回执 `{request_no, allocation_receipt}`，不扣库存 |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation；allocate_foam 的 payload 可带 request_no 自动关联查单 |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 扫描枪查单与断线补查

- 查单身份是 `(库员账号, 请求号 request_no)`，与查询内容无关：尺寸、数量、库区完全相同的两张单，只要请求号不同就是两张查单；同一请求号的任何重发（包括 8 把枪并发 128 次）只对应一行查单和同一个服务端回执编号 `receipt`。
- 首次请求按当时线上发布评估并固化 `origin_generation`（最初查到货的那版）与首选批次；响应里的 `receipt` 丢失后，用原请求号补查即可取回。
- 补查返回的批次卡（`card`/`items`）始终按**当前**发布重新评估：FM-31 被隔离后，该单卡片只剩符合条件的 FM-32，`card.allocatable=true` 表示此刻可领用；FM-31 只出现在 `rejected`（`quarantined`）和 `alerts`（提示从装车台撤回）中，不会以可领状态回到卡片。
- 成效统计按去重后的查单计数：`orders`/`with_stock`/`allocated`/`completion_rate`，并通过 `by_generation`（或 `generations` 列表）保留原版本归属；隔离产生的新代次不会因补查产生新查单。迟到的领用记录仍计入查单的 `origin_generation`。
- 领用回执重放走与变更相同的幂等语义：相同 `Idempotency-Key`（或相同 `request_no+receipt` 派生键）读回原结果，库存只扣减一次、审计事件只记一次。
- 并发补查为短事务的主键读/计数更新；128 次请求（8 线程 × 16）的第 95 百分位等候时间在本机远低于 300 毫秒。


## 变更发布

导入采用按记录单调递增的序列号。同序列重放只允许内容完全相同。撤回使用 withdrawn=true。
把一页的 ceiling 和返回的 after 带到下一页，可以稳定遍历一次相同的草稿输入区间。

线上返回 generation、revision 和 snapshot，可复核实际使用的发布、策略和文档快照。
预览在同一事务上读取草稿输入和策略。发布可以比较 expected_high_water、expected_checksum 或 expected_preview_checksum。
同时指定 examples 和 require_match=true 时，发布要求每条业务样例命中预期首条结果。
发生写竞争时，先读当前发布，再由操作人决定是否重新提交。

回滚使用目标历史版本的成员范围，在里面使用现行记录和现行策略。已撤回的数据继续保持撤回。

可观察查询把命中结果挂到当时的 generation。回执只接受实际曝光的条目及同一身份，重复事件计一次。

如果导入草稿或回滚后的在线成员范围与输入不一致，业务操作返回版本冲突。发布员明确发布后，业务操作才会继续。
