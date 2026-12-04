# 实验记录协作台

实验室人员协同管理实验方案、试剂配制批次和观测记录，按项目归属核对实验结论。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 实验项目 | `project` | 实验项目 | 项目名称、立项日期、研究目标 |
| 实验方案 | `protocol` | 实验方案 | 方案编号、方案版本、适用范围 |
| 试剂配制 | `reagent` | 试剂配制 | 试剂名称、配制日期、批次编号 |
| 样本登记 | `sample` | 样本 | 样本编号、样本类型、采集日期 |
| 观测记录 | `observation` | 观测记录 | 观测时间、观测指标、测量数值 |
| 仪器校准 | `instrument` | 仪器校准 | 仪器名称、校准日期、校准结果 |
| 实验结论 | `conclusion` | 实验结论 | 结论编号、关联方案、结论摘要 |
| 偏差记录 | `deviation` | 偏差记录 | 偏差描述、发现时间、影响评估 |
| 温控日志 | `temperature` | 温控日志 | 记录时间、设定温度、实际温度 |
| 耗材领用 | `consumable` | 耗材领用 | 耗材名称、领用数量、领用日期 |
| 标本制作 | `specimen` | 标本制作 | 标本编号、来源样本、制作方法 |
| 培养监测 | `culture` | 培养监测 | 培养基批号、接种日期、生长状态 |
| 灭菌记录 | `sterilization` | 灭菌记录 | 灭菌方法、灭菌温度、持续时间 |
| 溶液标定 | `solution` | 溶液标定 | 溶液名称、标定日期、标定浓度 |
| 检测方法 | `method` | 检测方法 | 方法编号、方法来源、适用范围 |
| 方法验证 | `validation` | 方法验证 | 验证方法、验证参数、回收率值 |
| 废液处理 | `waste` | 废液处理 | 废液类型、产生日期、处理方式 |
| 安全巡检 | `safety` | 安全巡检 | 巡检日期、巡检区域、隐患描述 |
| 标准物质 | `reference` | 标准物质 | 物质名称、证书编号、定值日期 |
| 同行评审 | `review` | 同行评审 | 评审编号、评审意见、评审日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 观测附件单与结论证据台账

观测记录支持「登记附件清单 → 逐件收件取回执 → 断线按原单续收 → 收齐同步结论证据台账 → 结论审核采用并固化快照 → 补交更正版后旧证据仍可回查」的完整链路。

- 前端入口：左侧导航「观测附件单」(`/attachment-slips`)；观测记录每行有「附件单续收」；实验结论页底部有「结论证据台账」面板。
- 后端领域逻辑：`backend/app/attachments.py`（`AttachmentService`），持久化在 sqlite 的 `att_doc` 单行文档中，与模块 JSON 仓库同库、事务内更新。
- 主要接口（前缀 `/api/observation-attachments`）：
  - `POST /slips` 登记附件单（`observation_id` + `items:[名称...]`，可选 `conclusion_id`）；`GET /slips`、`GET /slips/{id}`、`GET /observations/{oid}/slip`、`POST /slips/{id}/resume`、`GET /receipts/{rid}/slip` 按回执/观测恢复原单。
  - `POST /slips/{id}/receive` 逐件收件（JSON `content_base64` 或 multipart 文件），每次核对原观测归属与附件哈希；槽位幂等，同槽同内容重放/同幂等键只回原回执，已收件槽位拒绝异内容替换。
  - `POST /slips/{id}/complete` 收齐并同步台账（幂等）；最后一件收件时也会自动建包同步。
  - `POST /corrections` 独立的同名更正提交（按观测留痕并标记同名槽位，但绝不改写原单）；`GET /corrections`。
  - `GET /packages`、`GET /packages/{id}`、`GET /packages/{id}/files/{ref}/content`；`POST /packages/{id}/revise` 用更正提交或新文件生成下一版更正证据包。
  - `GET /ledger`、`GET /conclusion/{cid}/evidence` 台账聚合；`GET /adoptions`、`GET /adoptions/{id}`、`GET /adoptions/{id}/files/{ref}/content` 审核采用的不可变证据快照。
- 结论审核门禁：`ConclusionService` 的「结论审核」先调用 `AttachmentService.audit_conclusion`，关联附件单未全部收齐时返回 `ok:false`（结论保持原状态）；审核通过后把当时完整证据的文件内容深拷贝为采用快照并在结论行写入 `adoption_id`。之后补交更正版只更新台账最新版本，不改变快照，旧记录可随时打开原证据。
- 场景回归测试：`backend/tests/test_attachment_flow.py`（含断线续收、同名更正隔离、重复完成幂等、审核门禁、更正版后旧证据回查、multipart、哈希核对）。运行：`cd backend && .venv/bin/python -m pytest tests/ -q`。

