# 基金业务助手内部接口

此模块是固定基金平台集成，不是任意租户、模型或工具网关。基金后端持有服务端密钥，由已登录基金账号生成`X-Fund-User-Id`正整数；浏览器不接触密钥或QA登录凭据。开启时需要`FUND_ASSISTANT_SERVICE_KEY`（32～256字符秘密）和`FUND_ASSISTANT_KB_ID`（专属restricted KB UUID）。两者未配时内部路由404，原问答网站默认行为不变。

## DeepSeek 操作指导

问答 API 进程配置 `FUND_GUIDE_DEEPSEEK_KEY` 后，基金专属问答使用 DeepSeek Flash 选择 `fund_guides.json` 中当前基金角色可见的指南。基金后端在详情和提问请求中从已认证账号设置 `X-Fund-Role`，取值 `INVESTOR`、`ADMIN` 或 `OPERATOR`。旧客户端省略角色时按投资者处理。回复从预审指南渲染，`suggested_actions` 只返回站内入口编号。读取历史时重新核对当前角色。

云端生成沿用基金会话、限额、轮询和取消，由问答 API 后台任务直接调用 DeepSeek，无需台式机上线或等待向量索引就绪。仍需原专属知识库作为访问命名空间。请求只包含当前问题、允许的指南题目和最近选中的指南编号，识别到常见敏感字段时提示重述。API 超时或返回无效编号时，优先返回能准确匹配的标准指南。空 Key 继续使用原基金问答路径。独立问答站点仍使用自己的模型配置。

本地可在问答项目的私有 `.env` 配置 Key。通过运维仓库发布时，需将变量从受保护的问答项目环境传入 QA `api` 容器，并配套使用转发基金角色的新基金后端。不要将 Key 写入示例配置、容器镜像、迁移或客户端。

所有接口位于`/internal/fund-assistant`，都要求`Authorization: Bearer <服务密钥>`与`X-Fund-User-Id`。来源用户ID由基金后端当前认证身份提供，不从基金请求正文/浏览器header透传。密钥与计算节点token完全独立，不能用节点token调用助手，也不能用助手密钥领取模型任务。

| 方法及相对路径 | 输入 | 结果 |
| --- | --- | --- |
| GET `/status` | 无 | `{available,reason,activeRequests,capacity,queueDepth}`；reason为ready/offline/busy/knowledge_pending/disabled |
| GET `/conversations` | 无 | `{items:[{id,title,createdAt,updatedAt}],total}`；最多最近100会话 |
| POST `/conversations` | `{}`或`{title}`，标题最多50字符 | 201，会话摘要；KB固定，不允许传入kb_ids |
| GET `/conversations/{id}` | 无 | 摘要、整体status、最多最近50条messages，消息JSON预算192KiB，超出略去更旧消息 |
| POST `/conversations/{id}/messages` | `{content,requestId}`；1～2000有效字符，UUID幂等键 | 202 `{conversationId,requestId,status}`，后台生成，立即返回 |
| POST `/conversations/{id}/cancel` | 无 | `{conversationId,status:"cancelled"}`；仅取消自己的当前生成 |

消息为`{id,role,content,status,createdAt,requestId,errorCode,sources:[{title,quote}]}`。status为queued/generating/completed/failed/cancelled；无消息的会话整体为idle。来源只有经过当前权限及版本重检的标题与原文片段，不返回其他用户身份、QA私有链接、内部session或服务凭据。原库/资料撤权后历史沿用原QA的证据隐藏投影。同一requestId与同一问题重放只读取已接受结果；用于不同问题返回409 `ASSISTANT_REQUEST_CONFLICT`，不会重复生成。

每个基金用户首次创建会话时原子建立随机唯一的技术User及映射，该账号没有可验证密码、没有公开下发的登录会话，也没有新增的改密接口。用户名先由数据库唯一约束占位，普通注册不能接管已有技术账号。技术身份仅为这一个私有KB创建成员关系；RAG每次固定该KB，不能因其他公共KB存在而扩大检索范围。没有基金数据库凭据、交易接口或工具调用代码。

请求复用既有chat全局槽（当前2）和compute队列（16），只通过同一个已配置queued provider调用原台式机。内部AuthSession只存随机不可还原hash，有效75秒，在生成终止后删除；原compute的User/AuthSession/Conversation/Message合法性检查完全保留。总生成deadline60秒，超时/取消不自动重试；重启沿用chat恢复把遗留生成标失败。worker原claim/heartbeat成功后更新last_seen_at，30秒未活动显示offline；节点协议、token及模型不变。离线/未索引503，容量满429，不把不可用写成成功回答，不改变原QA readiness。

## 专属资料导入

canonical资料由基金仓库`docs/assistant-knowledge`维护。运维传入仅含小Markdown的目录，在QA镜像既有backend环境内运行：

```sh
python -m app.modules.fund_assistant.import_knowledge --knowledge-dir /private/path/assistant-knowledge
```

首次输出`kb_id`，由运维写入私有环境变量，重新部署/启动API后生效；以后用同一`--kb-id <UUID>`（或环境中的固定ID）更新。输入只允许1～32个非链接普通`.md`文件，单个64KiB、总计256KiB、正文最多10000字符，第一行为独立标题且不可重复。目录内所有文件均会验证，拒绝未知文件/目录或链接。

每篇为一条FAQ，CLI只写专有标记的restricted知识库；拒绝修改其他KB。同内容导入幂等，变化递增版本，移除的篇目停用，既有索引立即失效；CLI只排入原FAQ索引任务，仍需既有index-worker实际建索引，不伪写indexed_version。至少一条可用FAQ/向量且全部启用FAQ版本已索引后，助手才显示资料就绪。

## 部署边界

基金server只能通过运维核定的内部连接访问QA API，不新增数据库或模型公网端口。不应把宿主回环地址误用为容器内宿主地址。QA现有Caddy仅转发浏览器API、health、compute，本模块不加入公网web转发；运维可在外层对该路径显式404。服务器对桌面节点仍使用现有HTTPS计算接口及已授权来源白名单，不向浏览器暴露内部助手入口。密钥、节点配置、环境文件及访问证据不提交Git或Release。

本接口提供教学模拟业务解释；没有代客交易或真实资金能力。回答选择与引用沿原RAG执行，基金实例额外固定只读及不荐股、不预测收益约束。模型不在线时基金后端应降级显示离线说明，基金交易、清算及账户功能不得依赖本接口可用性。

## 固定办理图（todo-027）

`FUND_ACTION_GRAPH_ENABLED` 默认 `false`，开启后在原内部前缀提供以下接口。仍使用原服务密钥、基金身份和会话归属校验；`INVESTOR/OPERATOR/ADMIN`均可开始自己角色允许的流程，添加自选的选择/确认仍仅INVESTOR。原指南聊天保持原接口和行为。QA不访问基金数据库，也不反向调用基金业务接口。

| 方法及相对路径 | 输入 / 输出 |
| --- | --- |
| GET `/workflow/graph` | `{graph:{nodes:[{id,label}],edges:[{source,target}]}}`，用于未创建会话的助手页 |
| GET `/conversations/{id}/workflow` | `{graph,run,history}`；`run`为最近一次办理或null，`history`含最近最多20次办理，按创建时间升序且包含run |
| POST `/conversations/{id}/workflow` | `{content,requestId}`；立即202返回排队快照；UUID请求号固定为runId |
| POST `/conversations/{id}/workflow/{runId}/select` | `{actionId}`；由基金后端提供UUID操作编号，进入待确认 |
| POST `/conversations/{id}/workflow/{runId}/finish` | `{actionId?,outcome:"completed"或"cancelled",receipt?}`；完成必须对应已选actionId，取消可在选择前发生 |
| POST `/conversations/{id}/workflow/{runId}/query-complete` | 仅`{}`或无body；当前角色有权完成自己会话的只读查询，重复完成幂等；拒绝业务结果/receipt等额外字段 |

实际使用 `StateGraph` 的节点为 `intent`（理解办理意图）、`selection`（选择基金）、`confirmation`（确认添加自选）、`receipt`（接收基金回执）、`query`（读取基金业务信息）、`completed`、`cancelled`、`failed`。图拓扑由已编译图的 `get_graph()` 提供；选择、确认和查询采用真实 `interrupt` / `Command(resume=...)`。状态为 `queued/running/waiting_for_selection/waiting_for_confirmation/waiting_for_query/completed/cancelled/failed`，不是按时间轮播的演示状态。

模型只返回固定JSON `{intent:"允许的意图",fundQuery:"搜索词或空字符串"}`。输入最多500字符，添加自选搜索建议最多80字符；建议仅供基金端查询，不代表产品选择、授权或可执行工具参数。只读意图不接受模型附带任何查询参数，fundQuery必须为空。其他意图、额外字段、无效输出或提供商失败进入 `failed`。只在QA服务读取既有DeepSeek Key；沿用有界HTTP传输，整次分类最多13秒，复用全局生成槽，另以既有每分钟/每日配置限制已受理办理请求。不会在提供商失败后自动重试付费调用。

迁移 `027_fund_action_graph` 创建运行摘要、检查点和待提交写入表。`FundCheckpointSaver` 实现LangGraph检查点协议，完整状态及中断写入既有PostgreSQL；不使用内存检查点充当持久化。新API实例可恢复已暂停节点，重复选择和相同完成回执幂等；已提交的检查点优先于来不及更新的摘要。进程重启时尚无可恢复暂停点的排队/识别任务标失败，不自动重复模型调用。基金Java仍须对确认、归属、幂等和真实写入结果负责，QA仅接收固定回执推进图，不将用户自然语言当成回执。

零费用自动化测试通过 `app.state.fund_action_classifier` 注入异步函数 `(content: str) -> dict`。它是进程内测试替身，不是环境变量控制的生产Mock模式；正常运行使用真实DeepSeek分类。API响应和检查点不保存提供商密钥或原始错误正文。上线仍须经跨仓协议验收、Linux运行包及运维PR，本地通过不代表部署。

### 完成摘要与会话历史

每个run另外返回持久的 `requestText`（原500字上限/私密输入过滤后的请求）和 `createdAt`（UTC ISO时间）；可选 `summary` 及 `summaryStatus=pending/ready/fallback`。迁移028向前增加摘要与回执状态；027已有行保持创建时间，缺少的历史请求以空字符串表示，不编造原文。GET历史逐项校验当前会话归属，不合并其他会话或基金账号。

只有 `outcome=completed` 可以携带 `{fundName:string,fundCode:string,alreadySaved:boolean}` 回执，字段不接受扩展，重复回执必须与原actionId及既定事实一致。名称最多200字符、代码最多30字符，兼容已提交数据库值中的标点。没有receipt的旧调用照常完成，使用固定安全提示。若已提交的名称/代码不适合发送给提供商，完成结果仍然有效：保存不可逆回执摘要用于幂等、返回通用fallback，不向模型发送或保存可疑原文。

自选图完成后才将安全回执的这三个事实发送给既有有界DeepSeek传输，后台生成一句完成提示；HTTP完成回执不等待模型。自选摘要必须匹配真实名称、代码和alreadySaved事实的预审纯文本句式，不允许链接、交易承诺或收益数字，否则使用事实模板fallback。不会发送用户问题、会话历史、用户身份或服务凭据。摘要失败、取消或超时不改变已完成业务状态。

运行行在外部调用前持久认领，重试不重复调用；若进程在可能产生费用后中断，启动恢复将pending改为安全fallback，禁止再次调用提供商。测试可注入 `app.state.fund_action_summarizer(receipt)` 异步返回字符串，不提供生产Mock环境开关。完成摘要复用全局并发限额；繁忙时直接安全降级。

### BA-07.2 只读查询分支

| 当前基金角色 | 服务端允许的意图 |
| --- | --- |
| INVESTOR | ADD_FAVORITE、LIST_MY_ORDERS；普通申赎/撤单及模拟账户/现金表单 |
| OPERATOR | LIST_CLEARING_RUNS、RECONCILIATION_SUMMARY；申请文件、普通净值/新收益、产品/费率及运营表单 |
| ADMIN | LIST_CLEARING_RUNS、RECONCILIATION_SUMMARY、ADMIN_AUDIT_SUMMARY；上述staff表单、CQ候选/预演及结算核验 |

真实DeepSeek分类请求仅包含用户的非私密问题及该角色允许的意图编号。服务端在解析模型输出后再次校验允许集；模型不能扩权、指定其他用户或返回查询过滤器。原指南问答独立保留。

只读分支走 `intent → query → completed/cancelled`；query节点等待时run包含 `step="query"`、`status="waiting_for_query"` 和相应大写 `queryKind`。queryKind来自原PostgreSQL检查点的intent，完成、刷新或重建图实例后仍可读取，本轮不新增迁移。Java按当前登录身份读取真实订单、清算任务或对账信息，结果只留基金端展示；成功后只发空query-complete，QA/模型均不接收业务行或查询结果。查询完成不产生DeepSeek摘要，也不能用favorite的成功finish绕过query-complete。

当前三角色都可取消自己排队/识别阶段或只读查询，取消重试幂等；已取消查询不能再完成。自选进入选择/确认后仍要求INVESTOR。query-complete则始终检查当前角色对该queryKind的权限和会话归属，不只信任开始时的角色。

BA-07.5的只读子切片增加管理员专用 `ADMIN_AUDIT_SUMMARY`，真实分类示例为“查询最近的审计概要”。仍走同一query检查点和空query-complete；INVESTOR/OPERATOR在分类解析及完成回调均不能获得该权限。审计结果只由Java读取并展示，不传QA或提供商，本轮不加迁移或其他管理员操作。

### 基金申购：首个业务表单分支

本节首个业务表单分支为 `PURCHASE_FUND`，只给INVESTOR；后续已接入的staff动作见下文，其他计划动作仍未开放。真实DeepSeek仍只分类意图，申购fundQuery为空，不生成金额、账户、基金选择或交易结果。输入中的带标记金额及账户编号在提供商请求前脱敏，真正表单只在基金Java端填写和验证。

实际路径为 `intent → business_dispatch → purchase_form → business_confirmation → business_receipt → completed`，各节点依次校验投资者业务分流、等待申购表单、等待业务确认、接收业务成功回执。run返回 `businessKind="PURCHASE_FUND"`；表单等待状态为 `waiting_for_form`，确认等待状态为 `waiting_for_business_confirmation`。

Java保存本人账户、规范化金额和业务试算后，仅向既有select发送 `{actionId}`，图才从表单转入确认。Java完成当前投资者身份、资格及参数复核并实际提交订单后，仅向既有finish发送 `{actionId,outcome:"completed"}`；必须与原actionId匹配。QA不接收金额、账户、订单或favorite receipt，不反调基金，也不为该无业务数据回执生成自选摘要。取消在表单前后都可进行，但表单/确认阶段仍校验当前投资者和owner，取消终态不能再完成。

迁移029只将运行摘要status从32扩至64字符，容纳33字符的业务确认状态，保留原数据；部署前必须升级head，不自动降级带长状态的数据库。businessKind、actionId及业务阶段沿既有PostgreSQL检查点持久化，无基金业务数据表。

拓扑保留原节点ID，增加 `node.lane` 和 `graph.lanes:[{id,label}]`：understand/authorize/input/confirm/receipt/result，供前端按理解需求、校验权限、填写与查询、确认操作、业务回执、处理结果展示。可选 `run.visited` 仅来自节点真实执行后写入检查点的顺序，附加当前真实interrupt节点；旧检查点不猜测或补造历史节点，前端仍可用step突出当前阶段。

### BA-07.4 申请文件生成与重导

仅OPERATOR/ADMIN可使用 `CREATE_APPLICATION_EXPORT`（生成业务日申请文件）及 `REGENERATE_APPLICATION_EXPORT`（重导既有封账快照）。分类仍由真实DeepSeek进行，fundQuery为空；模型不选择日期、TA、导出ID或文件，也不能增加表单参数。带标记的数字导出编号及日期在提供商问题中脱敏，实际参数在Java表单填写。

两者走 `intent → business_dispatch → export_form → business_confirmation → business_receipt → completed`。表单等待依旧为waiting_for_form，确认等待为waiting_for_business_confirmation，run.businessKind为对应导出意图。新export_form属于input lane；共享确认标签为“确认业务办理”，原purchase/查询/自选ID和状态保留。

Java创建/校验自己的任务单后仍只select `{actionId}`，确认后实际调用生成/重导服务并保存任务受理回执，再finish `{actionId,outcome:"completed"}`。QA不接收日期、TA、文件或任务数据，不生成自选摘要；文件生成进度与下载仍由基金端读取真实任务和成品状态，图回执不冒充CSV已经落盘。每次选择、确认、取消及重复完成都复核当前staff角色、owner和稳定actionId。复用029，不新增迁移。

### 单笔普通净值与新的货币收益登记

仅OPERATOR/ADMIN可使用 `PUBLISH_NAV`、`REGISTER_MONEY_INCOME`，共用 `maintenance_form`（input lane，填写净值与收益）。路径继续为business_dispatch→表单→business_confirmation→business_receipt，等待状态、选择及完成回调不变；不新增迁移。

普通净值由Java调用原saveNav，只针对非货币基金、开放日和可发布时点；已published/used的净值不可覆盖。未发布draft如被其他人更改，确认必须拒绝旧快照。货币收益由Java调用原write，仅货币基金、非未来日期且本切片必须无旧登记；不能借此修改已存在但未used的旧收益。已发布净值直接覆盖、正式重清与旧货币收益更正不属于这两个普通新增动作；CQ候选与预演是另行受限的管理员动作，见下文。

模型只识别新增发布/登记意图，fundQuery为空；产品ID、日期、净值、正负万份收益和年化数字只在基金端表单保存和确认。提供商问题会脱敏相关数字/标记ID，QA回调仍只接actionId和完成/取消，不接参数或落库结果，也不触发自选摘要。Java在同一业务确认事务锁内重检目标状态和快照后执行原有服务，QA不能替代这些业务校验。

### 已确认业务的一句总览

已校验的PURCHASE_FUND、CREATE_APPLICATION_EXPORT、REGENERATE_APPLICATION_EXPORT、PUBLISH_NAV、REGISTER_MONEY_INCOME及CQ的CREATE_NAV_REVISION/PREVIEW_RECLEARING完成回调后，复用上述completion异步认领、summaryStatus及至多一次外部调用机制。程序从当前检查点kind生成仅含 `{businessKind:"枚举"}` 的completion_receipt；不信任客户端另传业务类型，Java仍只传actionId/outcome。无新字段或迁移，不改变自选的三事实摘要。

真实DeepSeek仅接收这个枚举，输出对应预审单句：申购“基金申购申请已受理。”；生成/重导分别“申请文件生成任务已受理。”/“申请文件重导任务已受理。”；普通净值“普通基金净值已发布。”；货币收益“货币基金万份收益已登记。”。各允许一个等价语序，不允许客户、基金、金额、文件号或其他数据，也不增加成交到账、文件完成或下载承诺。导出成品是否就绪仍由基金端实际任务控制，前端等待真实就绪后再展示对应结果。

老的已完成业务run收到匹配actionId的有效完成回执重放时，可首次补建程序事实/pending摘要；只读GET不会触发补发。已有回执、已尝试或已恢复fallback不会重置为新调用。真实模型调用由根流程验收，只有无替身且summaryStatus=ready可作为有效模型总览证据；单句模板fallback不冒充真实生成。

### BA-07.5 CQ：仅候选修订与影响预演

`CREATE_NAV_REVISION` 和 `PREVIEW_RECLEARING` 仅ADMIN可用，共用 `reclearing_form`（input lane，填写候选修订与预演），然后沿原通用确认、回执节点。前者只保存新候选，不改变已发布净值；后者只生成CANDIDATE修订的影响预演，READY/BLOCKED都不代表执行了重清。

普通净值新增发布、创建新候选、计算影响预演及正式执行是不同意图。正式重清、提交执行、先预演后直接执行、跳过确认等请求不能降级归类为CQ；模型prompt与服务端对请求执行词的独立否决共同限制，明确拒绝执行的描述不会本身被当成执行请求。正式重清intent不在当前允许集中。

业务kind和阶段继续在原checkpoint持久化，无新迁移。候选NAV值、产品/修订/预演ID、修订原因与影响结果都只在Java表单/回执保存，不上传QA；提供商问题中相关标记数值、ID及原因脱敏。select/finish仍只有opaque actionId/outcome，回调复核当前ADMIN及owner；完成总览只允许“候选净值修订已保存。”或“重清影响预演已生成。”及等价语序，不声称净值或资产已调整。

### BA-07.5 结算核验：审批换卡/恢复收款

仅ADMIN的 `APPROVE_CARD_CHANGE`、`RESTORE_CARD_RECEIPTS` 走 `settlement_form`（input lane）及原业务确认/回执节点。前者只核准已有待审换卡申请，不替投资者提交新申请；后者仅恢复一张受阻模拟卡的收款能力，不执行付款、重试支付或批量处理。自动付款/到账、批量及跳过确认的混合请求不能降级为恢复，模型prompt和独立请求检查均限制；明确不自动付款的描述不误当付款请求。

卡/申请/账户标识、姓名与理由只留Java本地表单/核验。Java冻结PENDING申请与绑定/待付款/SIP影响，或单卡受阻状态，再确认并调用原服务；QA只收opaque actionId/outcome并重检当前ADMIN/owner，不接资金与核验资料。无新增迁移。两类程序事实总览分别只说“换卡申请已核准。”和“银行卡已恢复收款。”及等价语序，既不说替用户新建申请，也不声称任何款项已经到账。

### BA-07.4 产品/费率表单

仅OPERATOR/ADMIN的CREATE_FUND_DRAFT、UPDATE_FUND_RULES、REPLACE_FEE_TIERS共用 `product_form`（input lane，填写产品与费率）和原确认/回执协议。创建仅为DRAFT草稿，不自动开放募集或交易；规则更新只对已有产品的普通规则；费率操作是整组档位替换，不修订历史已成交费用。

真实DeepSeek只分类意图、fundQuery为空。产品身份/规则/状态/费率值都留Java表单，提供商问题对标记规则数字脱敏，QA只收opaque actionId/outcome。终止、清盘、批量、越过确认、创建后直接开放交易和历史订单费率更正不能降为这三个普通动作；prompt与请求词否决共同限制，明确不更改历史或不清盘的说明本身不误作这些动作。

程序事实总览仅说“基金产品草稿已创建。”、“基金普通规则已更新。”、“费率档位已替换。”及等价语序。不能声称产品已可交易、已终止清盘或历史费用已重算。既有业务节点/trace、当前角色/owner、并发快照与幂等回执协议保留，无新迁移；真实规则及写入效果由Java服务验证并记录。

### BA-07.4 未来日历与固定交易确认任务

OPERATOR/ADMIN的 `ADD_TRADING_CALENDAR_DAY`、`START_TRADE_CONFIRMATION` 共用 `operations_form`（input lane，填写日历与确认任务）和原确认/回执。QA只分类并保存枚举、actionId及图阶段，不接日期、open标志、任务type/runId或业务结果，继续无新迁移。

日历只补录一个未来尚未配置的日期，是否开放由Java明确选择和验证；不修改已有/历史/当日日历，不扩展成多日或批量补全年。已有日期的修改不能降级为新增。日期沿现脱敏，布尔开放标志在提供商问题中隐藏；初始问题只需概述意图，真实日期和true/false仅在本地表单填写。总结只说“未来交易日历已补录。”，不因补录便声称开放或开市。

确认任务严格是同源固定CONFIRM，包含截至日期到期订单、转换、分红与对账，不包括PAY/ALL/重清；这一固定到期集合不是产品批量维护。它不是表单确认按钮、单笔申购确认或只读查询进度，也不能把单订单/客户请求扩成全平台任务。任务受理后仍以Java真实run状态说明等待/失败/处理数量；总览仅“普通交易确认任务已受理。”，不声称交易已全部确认、资产已更新或款项到账。

模型prompt明确区分LIST_CLEARING_RUNS与启动任务；独立检查拒绝PAY/ALL/RECLEAR（含中文紧邻类型词）、支付/重清混合及绕过确认，同时允许明确不运行这些类型的否定列举。Java不接受任意task type，仍只用稳定actionId向QA select/finish回调；任务scope合并与请求幂等由原ClearingService负责。

### BA-07.6 本账号模拟账户与现金

仅INVESTOR的OPEN_SIM_ACCOUNT、COMPLETE_RISK_ASSESSMENT、BIND_SIM_CARD共用 `investor_account_form`；TOP_UP_SIM_FUNDS/WITHDRAW_SIM_FUNDS使用独立 `sim_cash_form`。两者属于input lane，沿原业务确认/回执，Java始终从当前登录本账号取身份，QA只收opaqueactionId/outcome，无迁移。

开通、模拟绑卡及模拟资金记账不接真实金融系统。十题全部由用户在本地表单自主作答，Java按原规则计算；银行、姓名、模拟卡/账户及金额同样仅在本地保存和校验，不传QA或提供商。CVV/PIN/验证码、银行卡敏感字段及答案数组在工作流入参阶段拒绝，直接调用真实分类函数也先经过同一校验。

模型prompt与服务端独立检查限制真实开户/充值/提现、代客、授信借贷转账、跨卡、代填/自动引导风险评级、批量/串联操作及绕过确认；明确不真实/不转账/不自动评级不误当这些请求。总结只说模拟账户开通、风险测评完成、模拟卡绑定、模拟资金入账或提现记账，不给评级/投资建议、不称真实放款或银行卡到账。

### 本账号普通赎回与待确认撤单

INVESTOR的REDEEM_FUND、CANCEL_TRADE_ORDER共用 `investor_trade_form`。赎回只本人单交易账户的普通申请，允许该账户全部可用份额，但不跨卡汇总或组批量；撤单只本人仍待确认、时限内的普通申购/赎回订单，不涉及认购/转换/定投计划或组子单，也不能撤销已确认结果。界面取消当前助手办理不是业务撤单。

份额、金额、订单、账户和基金仅Java本地表单，QA select/finish仍只opaqueactionId/outcome。真实资金、代客、收益保证、直接付款/到账、资方转账、串联或跳确认请求不能降级为普通退出。业务时点、FIFO、原绑定和可用份额由原TradeService与Java快照复核；总结仅“赎回申请已受理。”或“订单已撤销。”，绝不声称已付款到账，无迁移。

### 本人认购、转换、分红偏好与定投

仅INVESTOR的SUBSCRIBE_FUND_OFFERING、CONVERT_FUND_HOLDING、SET_DIVIDEND_PREFERENCE使用 `investor_benefits_form`；CREATE_SIP_PLAN、UPDATE_SIP_PLAN、SET_SIP_STATUS使用 `sip_form`。两节点均在input lane实际暂停为waiting_for_form，沿原select/业务确认/finish/回执；只收opaque actionId/outcome，表单金额、份额、账户、目标基金、分红选择和定投参数仅在Java保存、快照重检与执行，无新迁移。

认购仅募集期申请，不处理募集成立、结果或退款；转换只同一账户支持的基金组合，不额外要求同TA，也不跨卡付款；分红偏好只保存Cash/Reinvest，不创建或派发分红。定投只创建未来计划、更新未来参数或按原状态机暂停/恢复/终止本人计划，不恢复已终止计划，不修改过去订单，不立即扣款或运行SIP/PAY/ALL后台。终止本人定投与产品终止明确区分。

真实DeepSeek仍只识别固定意图，fundQuery为空；独立allowlist和请求检查拒绝代客、真实资金、跨账户/卡、收益保证、批量、混合执行及越过确认。计划ID、每月日期和金额在提供商问题中脱敏。业务总览只允许申请受理、偏好保存、计划创建/未来参数/状态更新，不声称成立、退款、派发、扣款、交易执行或到账。
