# todo-027 基金业务助手 LangGraph 办理编排

状态 `in_review`。创建日期 2026 年 12 月 1 日。基线 `4bfb627`，开发分支 `feat/todo-027-fund-action-graph`；本地冻结分支 `codex/fund-assistant-qa-release-local` 仅用于可追溯构建，未合入main。依赖 [todo-023](todo-023.md) 和 [todo-024](todo-024.md)。配套基金任务为 `cdzdd/wjdcdz` 的 `BA-07`，总体计划见该仓库的 `docs/superpowers/plans/2026-12-01-fund-assistant-actions.md`。

在现有 `backend/app/modules/fund_assistant/` 模块加入 LangGraph。DeepSeek 继续负责理解问题，首版办理分支只产出固定的 `ADD_FAVORITE` 草稿，在需要补齐字段或等待确认时暂停，从基金后端返回的回执恢复流程。基金 Java 后端校验、确认并执行写入；现有内部桥仍由基金服务发起请求。保留原指南、异步受理、轮询和会话隔离。

## 实施顺序

1. 与基金 BA-07 冻结草稿、补充字段、待确认和回执协议。限制动作和参数，校验当前角色、线程与会话归属。旧客户端依然能读取原指南消息。
2. 锁定与 Python 3.12 兼容的 LangGraph 持久化依赖，在独立 PostgreSQL 测试库保存图阶段和必要业务引用。状态中避免保存凭据及完整账户资料。
3. 用确定性模型替身验证白名单、超时或异常模型输出、暂停、取消及重复恢复。确认用户文本无法充当基金确认或业务回执。使用现有助手桥接测试验证跨会话、跨用户隔离以及原指南兼容。
4. 与基金端联合验收，核对用户在助手区块确认后，基金自选真实落库并返回回执。重启或重复恢复沿用原操作编号。保留专项测试和 `node scripts/dev.mjs check` 的实际结果，待两仓源码和运行包齐备后进入运维交付。

## BA-07.1 本地实施（2026-12-01）

用户随后授权首个办理切片，当前为 `in_progress`，尚未提交、创建PR、合并或部署。固定节点为 `intent/selection/confirmation/receipt/completed/cancelled/failed`；首次范围仅INVESTOR添加自选。基金Java执行写入，QA没有反向基金接口或业务数据库凭据。

- 加入真实LangGraph `StateGraph`、选择/确认中断及回执恢复，拓扑由编译图生成。依赖与Python3.12兼容，`uv.lock`固定LangGraph1.2.24。
- 通过既有SQLAlchemy连接实现PostgreSQL检查点协议，迁移027保存运行、检查点及待提交写入。支持新API实例恢复暂停点、相同请求/回执幂等、生成中取消与摘要更新前崩溃的恢复；不自动重复未完成的付费分类。
- 新路由默认由 `FUND_ACTION_GRAPH_ENABLED=false` 关闭，复用原服务身份和会话隔离。DeepSeek输入/输出受限，仅允许ADD_FAVORITE和搜索建议；原指南流程保持兼容。
- 本次实际环境为Windows / Python3.12.14，复用独立轻量测试venv；专属pgvector容器只绑定127.0.0.1:15498，测试每轮使用随机schema。没有连接生产、下载模型或调用付费API。

实际验证：

```text
uv lock --project backend --check
python -m ruff check backend/app/modules/fund_assistant backend/app/core/config.py backend/app/main.py backend/migrations/versions/027_fund_action_graph.py backend/tests/fund_assistant/test_workflow.py
python -m pytest backend/tests/fund_assistant/test_workflow.py backend/tests/fund_assistant/test_guidance.py backend/tests/fund_assistant/test_bridge.py -q --tb=short
git diff --check
```

锁文件和Ruff检查通过；最终联合专项30项通过（23.58秒）。其中10项新工作流测试覆盖真实图/检查点、中断/恢复、生成中取消、请求/回执幂等、错误actionId、角色/会话越权、异常意图/私密输入、提供商失败和持久限频；其余为旧指南/桥接回归。所有分类均使用进程内替身，不能将此结果写成真实DeepSeek联调通过。

待协调方完成并记录基金端真实接口及浏览器联合验收。`node scripts/dev.mjs check` 全量检查、完整Linux镜像构建、真实DeepSeek调用和生产发布本轮尚未执行；任务不标done。总计划及运维交付仍以基金BA-07和Ferrari仓库的独立记录为准。

## 后续：完成摘要与聊天历史

用户继续授权在真实成功回执后增加一次DeepSeek完成摘要，并将办理记录合入聊天展示。追加向前迁移028，持久保存requestText、原createdAt投影、回执事实或安全摘要、summary及pending/ready/fallback状态和外部调用认领。GET新增最多20项按时间升序的history（含最新run）；原run和旧无receipt完成调用保持兼容。

摘要在真实LangGraph终态及匹配actionId回执后后台执行，不占3秒回调预算；只向提供商传名称、代码、是否原已自选，不传问题、用户、历史或凭据。认领在调用前提交，重试与崩溃恢复不会重复可能计费的请求；异常输出、超时、繁忙、重启中的pending以及provider不安全数据库标签均降级，已完成业务结果不变。名称/代码支持数据库既有值（200/30字符），不安全值仅留幂等摘要，不阻断已提交完成回执。

新增9项真实PG/模型替身专项：异步且单次调用、只发送三事实、错误输出及超时降级、原已自选事实、旧调用兼容、非法取消回执、pending重启恢复、20项历史/跨用户隔离、不安全30字符标点代码和已有027行向前升级。联合命令在上文pytest基础加入 `backend/tests/fund_assistant/test_workflow_summary.py`；模型均为替身或mock既有有界HTTP帮助函数，未产生付费调用。

最终联合39项通过（31.33秒），Ruff、`uv lock --project backend --check` 和 `git diff --check` 全部通过。专属15498测试库停止，未动15497联调库或已有预览。图completed后summary仍可pending，调用方须继续轮询摘要状态，不能仅按图终态停止。仍未提交、推送、合并或部署，等待两仓联合验收及后续交付。

## BA-07.2：角色限定只读查询

继续在同一StateGraph增加真实query节点，不新增迁移。INVESTOR允许LIST_MY_ORDERS；OPERATOR/ADMIN允许LIST_CLEARING_RUNS及RECONCILIATION_SUMMARY，自选仍只给INVESTOR。真实DeepSeek分类使用当前角色的固定允许集与原有有界帮助函数，服务端独立验证intent和严格空fundQuery，不允许模型扩权或提交查询参数。

queryKind从持久检查点intent投影，等待阶段为query/waiting_for_query。Java读取并展示真实业务数据后，只发送空query-complete；QA不接收业务行、不反调基金，也不为只读完成生成摘要。查询完成/取消幂等且相互不覆盖，回调复核当前角色及owner；三角色可取消自己排队/识别及只读查询，自选选择/确认仍保留INVESTOR限制。

本轮仅运行 `python -m pytest backend/tests/fund_assistant/test_workflow_queries.py -q --tb=short`：16项通过（6.75秒），覆盖固定允许集、实际query中断/恢复、空/无body完成、重复完成、拒绝数据payload、当前角色/会话越权、三角色取消和自选边界。测试从真实PG已分类检查点继续，既未调用模型，也未注入或mock分类器。首轮测试遇数据库刚启动及fixture未隔离问题，待数据库就绪并改为逐case随机schema后通过，不把这些设置失败写成模型或业务通过。

Ruff和diff检查通过；真实DeepSeek分类及两仓业务查询端到端由协调方在18117联调后单独记录。未读取联调Key、触碰15497库、提交、推送、合并或部署。

## 全部BA-07目标下的首个申购切片

本次并行仅实现PURCHASE_FUND，不提前暴露其他待实现操作。INVESTOR的真实DeepSeek意图分类后，图实际经过business_dispatch、purchase_form、business_confirmation、business_receipt；输出businessKind和两种等待状态。Java保有账户/金额/试算/订单及当前身份授权，QA只接收稳定actionId和已提交后的成功通知，申购拒收自选receipt且不调用自选摘要。

添加最小向前迁移029：status扩至64字符以支持33字符waiting_for_business_confirmation，既有记录保留。原自选及查询节点ID、状态和幂等路径保留；新节点带lane元数据。visited直接由已执行节点写checkpoint并附真实interrupt，不反推祖先，旧checkpoint只展示可证实的部分。提供商问题中的金额/标记账户编号脱敏，模型不得回填业务参数。

专项使用真实PG和已分类checkpoint继续执行，不调用或mock模型，覆盖实际节点、33字符持久状态、表单/确认后恢复、提前完成拒绝、actionId及当前角色/owner、取消和重复回执、查询/自选边界、允许集、脱敏及拓扑。真实DeepSeek及Java提交后的全栈验收由协调方另行进行；本状态仍为in_progress，未提交或发布。

最终 `python -m pytest backend/tests/fund_assistant/test_workflow_purchase.py backend/tests/fund_assistant/test_workflow_queries.py -q --tb=short` 共25项通过（11.35秒）。Ruff、冻结锁文件和diff检查通过；仅使用15498专属PG测试库，结束后停止，未触碰18117预览、15497联调库或模型Key。

## BA-07.5管理员审计：仅只读子切片

增加READ_INTENTS中的ADMIN_AUDIT_SUMMARY及仅ADMIN允许集，真实DeepSeek prompt示例“查询最近的审计概要”；复用query、持久queryKind及空query-complete，不增加迁移，不向QA或模型回传审计数据，也不提前实现其他管理员操作。

专项仅执行query测试文件中的固定允许集、参数边界和审计角色纯函数检查：12通过、8个PG用例按选择范围未运行（0.56秒），未调用或mock模型，Ruff及diff检查通过。未启动数据库、重启预览、读取模型Key或提交源码。Java审计分派与真实模型端到端仍由协调方继续。

## BA-07.4：申请文件生成/重导

只开放staff的CREATE_APPLICATION_EXPORT和REGENERATE_APPLICATION_EXPORT。真实LangGraph新增export_form，复用business_dispatch/business_confirmation/business_receipt；当前角色允许集分别复核，不把staff扩成可申购或投资者扩成可导出。模型只分类，不接收日期、TA、原导出编号、任务结果或文件；请求中的标记编号/日期脱敏。Java表单/任务受理回执为业务依据，QA select/finish仍只收actionId；任务受理不冒称文件成品完成。复用029，无新迁移。

已与Java代理对齐CREATE日期/TA、REGENERATE原导出选择均留基金端；导出图确认标签改为通用业务确认，旧purchase/query/audit/favorite协议保留。真实PG节点测试从既有检查点继续，未调用或mock模型，未改运行预览或读取模型Key。后续真实DeepSeek及Java成品任务验收由协调方继续。

最终联合 `test_workflow_exports.py`、`test_workflow_purchase.py`、`test_workflow_queries.py` 共46项通过（18.97秒），包括两角色/两导出类型的真实中断与恢复、重复/错误回执、取消/owner、独立允许集和日期/TA/编号脱敏。Ruff、`uv lock --project backend --check` 和diff检查通过，15498专属测试库结束后停止；没有提交或部署。

## 单笔净值发布/新的货币收益登记

按协调方选择，仅接入staff的PUBLISH_NAV和REGISTER_MONEY_INCOME，共用maintenance_form，延续通用业务确认与回执。普通净值允许发布未发布目标（含冻结快照的draft），拒绝已发布/used覆盖；货币收益本切片只允许全新记录，即使未used旧记录也不用于更正。prompt分别说明两类普通新增与管理员修订/重清/旧收益更正的区别；后面几类未开放。产品、费率、日历和常规确认不从本批扩大实施。

提供商输入脱敏产品ID和净值/收益/年化数字，真实值留Java；select/finish仍只收actionId。已与Java代理确认参数/目标状态/快照在基金端锁内重检，QA没有数据写入替身或反向基金调用。无新增迁移。

本轮新增maintenance专项，并与exports/purchase/queries联合：59项通过（25.44秒），Ruff通过。检查包含两staff角色、真实PG表单/确认/回执与恢复、幂等、错误actionId/owner、取消、不能扩展修订/更正操作及提供商输入脱敏；没有调用或mock模型。真实DeepSeek及基金端NAV/收益落库由根流程继续，未提交或部署。

## 已确认业务的真实模型总览接入

按用户要求，五类已确认业务复用completion accept/schedule：从已校验checkpoint业务kind构建仅businessKind枚举的程序回执，Java仅actionId/outcome不变。首次有效完成回调产生pending后台一句总览；已完成老run可通过匹配回执重放补建一次，重复/已尝试/中断恢复不再调用。自选原三事实总结不变。

输出按操作受理、普通净值发布、新货币收益登记事实白名单；导出生成/重导只允许“任务已受理”，不冒称文件完成或可下载。模型不会收到客户、基金、金额、文件编号或业务结果。前端继续以真实成品状态决定导出结果展示。

新增test_business_completion.py的程序事实/老run/at-most-once恢复与自选兼容检查；业务成功路径改为直接检查PG回调producer，避免在确定性检查中触发模型。与maintenance/exports/purchase/queries联合66项通过（34.17秒），未调用或mock模型；真实DeepSeek由根流程在重启QA后验收。无新增迁移、提交或部署，任务仍in_progress。

## BA-07.5 CQ候选/预演切片

仅ADMIN开放CREATE_NAV_REVISION与PREVIEW_RECLEARING，共用实际reclearing_form→business_confirmation→business_receipt。普通发布、新候选、影响预演和正式重清分别识别；正式执行/提交重清、混合执行及跳过确认意图被prompt与服务端独立词检查否决，明确不要执行/不要跳确认的说明不误当执行请求。正式执行intent未开放。

已与Java代理对齐：候选/产品/预演ID、NAV值、原因及影响结果仅留基金端，QA仍只接actionId/outcome。总结扩展现有程序事实enum与at-most-once，只说候选保存/预演生成，不说净值或资产调整。无新迁移，旧自选/申购/导出/普通维护/查询协议与trace IDs保留。

新增reclearing专项并联合既有business_completion/maintenance/exports/purchase/queries：89项通过（37.37秒），覆盖实际PG图/恢复、ADMIN与owner、回执/取消、低角色拒绝、执行词与否定边界、数据脱敏及安全总结。没有调用或替身模型，真实DeepSeek与Java候选/预演验收由根流程继续；代码已冻结，未提交或发布。

## BA-07.5 结算最后两动作

仅ADMIN开放APPROVE_CARD_CHANGE与RESTORE_CARD_RECEIPTS，共用settlement_form；审批既有PENDING请求与投资者新发起区分，恢复单卡能力与付款/重试/到账/批量区分。新增模型提示与独立否决，明确“不自动付款”仍可仅恢复能力。卡、账户、姓名及理由仅Java，QA仍opaqueactionId/outcome，程序事实总结只说核准/恢复能力，无新迁移。

新增settlement专项与所有已接入PG分支联合114项通过（43.53秒），Ruff通过，覆盖真实图/恢复、当前ADMIN/owner、取消重放、混合请求与否定边界、输出允许集及提供商输入脱敏。无模型调用或替身，未重启根预览、读Key或提交；代码冻结供根真实验收，15498测试库继续复用于随后产品批。

## BA-07.4 产品与费率

新增staff的CREATE_FUND_DRAFT、UPDATE_FUND_RULES、REPLACE_FEE_TIERS，共用product_form及原确认/回执。创建只草稿，规则针对既有产品普通维护，费率全档替换；生命周期、直接开放、批量、绕确认、历史已成交费用更正不降级。产品/规则/费率数据留Java，QA只opaqueactionId/outcome与已校验kind程序事实总结，无新迁移。

product专项与settlement/reclearing/business_completion/maintenance/exports/purchase/queries联合143项通过（60.26秒），Ruff通过，覆盖staff/owner、实际PG图与恢复、取消幂等、字段不能上传、严格意图/生命周期边界和规则数字脱敏。没有调用或替身模型，当前根结算真实QA进程未改动；产品代码冻结等待根决定重启和真实模型/Java写入验收。未提交或部署。

## 未来单日日历与常规CONFIRM任务

按根明确产品真实QA已startup complete的信号后才改源，加入staff的ADD_TRADING_CALENDAR_DAY和START_TRADE_CONFIRMATION。共用operations_form、原确认/回执和程序事实摘要，无迁移；日期、open和实际task type/runId/结果留Java。日历只未来缺失单日，不修改旧日或批量；任务固定同源CONFIRM，含到期订单/转换/分红/对账，绝不PAY/ALL/重清。

修改提示词近义边界，把旧产品批量/CQ正式执行否决明确限于相应语境；普通确认天然集合可用，但不能将按钮确认、单订单或只读进度请求扩成批次。独立否决PAY/ALL/RECLEAR及混合请求，兼容明确否定列举，注意中文紧邻英文type词仍要识别。总结仅未来日历已补录（不称开放）/确认任务已受理（不称执行全部成功）。

新增operations专项并与所有业务程序回执回放联合47项通过（19.94秒），Ruff/锁文件/diff检查通过。检查使用真实PG已分类节点恢复及纯请求/角色检查，无模型调用或替身；数据字段不能传入select、跨角色/owner、取消/重复回执、日历/任务语义均覆盖。根产品预览进程未改动，代码冻结待根真实模型/Java验收；未提交或部署。

## BA-07.6 本账号模拟账户/现金

只INVESTOR的五动作分两个实际表单：开户/十题自主测评/模拟绑卡走investor_account_form，模拟充值/提现走sim_cash_form。Java保有所有参数/答案/银行/金额且按当前身份执行，QA仍opaqueactionId/outcome，CVV/PIN/答案数组入参早拒。真实金融、代客、授信转账/跨卡、风险代答/引导评级、批量串联和绕确认不降为模拟动作；只生成模拟/完成记账事实总结，无迁移。

新账户现金、运营和所有业务程序回执PG回放联合88项通过（34.90秒），Ruff通过；没有模型调用或替身。运行代码冻结后根已启动真实五项验收，子代理未动预览/key。15498PG继续复用供随后普通赎回/撤单检查，未提交或部署。

## 本账号普通赎回/待确认撤单

仅INVESTOR的REDEEM_FUND/CANCEL_TRADE_ORDER共investor_trade_form。本人单账户普通赎回允许全部可用份额，但跨卡组/批量不支持；撤单限定本人待确认普通PURCHASE/REDEMPTION且无group子单，已确认、认购、转换或定投计划不降级。份额/订单/账户留Java，QA仅opaqueactionId/outcome，总结只受理/已撤销不称到账，无迁移。

新investor_trade与account_cash及所有业务程序回执PG回放联合78项通过（36.40秒），Ruff通过；覆盖实际图/恢复、当前角色/owner、重复/取消、退出边界/数据脱敏和单账户全额非批量语义。无模型调用/替身；冻结后根已启动R真实验收，子代理未动预览或Key，15498继续复用于后续权益/定投检查。未提交或部署。

## 本人权益/定投

根确认R真实QA已启动后，增加仅INVESTOR的募集认购、同账户支持组合转换、Cash/Reinvest偏好（investor_benefits_form）及定投创建/未来参数更新/本人状态调整（sip_form）。沿真实表单中断、原确认/回执；select/finish仍只opaque actionId/outcome，参数和结果都留Java，无新迁移。募集结果/退款、跨卡或强行付款、创建/派发分红、后台SIP/PAY/ALL、即时扣款、历史订单修改、批量/混合/越确认不降级；终止本人定投明确允许，已终止计划不恢复，转换不额外限定同TA。

新benefits_sip与investor_trade/account_cash/全部程序事实回放联合130项通过（53.79秒），末次增加混合转换/中文扣款任务否决后专项纯检查36项通过（0.53秒），Ruff、uv锁文件与diff检查通过。检查仅真实PG已分类节点恢复及纯规则，无模型调用或替身；覆盖六种真实节点/持久恢复、当前角色/owner、字段不上传、取消/重复回执、正确摘要与安全问法。运行代码已通知根冻结；根控制真实模型/Java验收与重启，子代理未改现有预览或读取key。未提交或部署。
