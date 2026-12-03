# 并行开发的接口与数据契约

本文件规定第一版模块边界。它是待实现契约，不是现有 API 文档；todo-001 起由 FastAPI OpenAPI 与自动化测试核对。若具体接口需要改变，应先协调受影响任务，在同一 PR 更新本文件、调用方和验收。

## 1. 全局约定

- API 前缀 `/api/v1`；健康检查 `/health/live` 返回200 `{"status":"ok"}`；`/health/ready` 验证数据库可达后返回200 `{"status":"ready"}`，不可达则503且不暴露连接信息。前端与 API 同源，开发由 Vite 转发。
- 主键 UUID；时间使用有时区的 UTC，JSON 为 ISO 8601；页面按用户本地时区显示。
- 请求/响应字段 snake_case；分页 `page` 从 1 开始，`page_size` 默认 20、最大 100；列表 `{items: [], total: 0, page: 1, page_size: 20}`。
- 标准错误 `{error: {code: "FORBIDDEN", message: "没有访问权限", request_id: "..."}}`；输入校验补充 `details`，不返回内部异常堆栈。401 未登录；403 操作不允许；404 资源不存在或不可见；409 状态冲突；413 超限；422 输入错误；429 限流；503 外部依赖暂不可用。
- `X-Request-ID` 由后端生成/校验并贯穿日志。角色由服务器会话读取，不信任请求中的 role/user_id。
- `.env.example` 仅变量名和无效示例。数据库密码、模型 Key、会话秘密不得进入响应、日志、Git 或前端构建变量。

## 2. 身份认证（todo-002）

用户字段：`id, username, display_name, role, is_active, created_at`。角色枚举 `user|agent|admin`；注册只创建 user。密码 Argon2id 哈希，username 3–50 字符、password 12–128 字符；具体中文提示写入前后端测试。

使用服务端存储的随机登录会话，Cookie `qa_session` 为 HttpOnly、SameSite=Lax，正式 HTTPS 环境为 Secure。数据库仅存会话令牌哈希。登录/退出轮换或撤销会话，停用用户使旧会话不可再用。

初始登录会话有效期24小时，不做自动续期。登录限流按“来源IP+标准化用户名”5次失败/5分钟、来源IP总尝试30次/5分钟，超限429；测试使用可控时钟验证窗口恢复，错误消息不暴露账号是否存在。可信代理地址仅由部署配置指定，不能任意相信客户端X-Forwarded-For。第一版限流可在单API进程内使用有界、定期清理的内存计数器；重启会重置登录计数，这个基础版本边界需记录，不能宣称分布式限流。

| 方法/路径 | 输入或结果 |
| --- | --- |
| GET `/auth/csrf` | 返回 `{csrf_token}`，绑定当前或短期预登录会话；所有写请求带 `X-CSRF-Token` |
| POST `/auth/register` | `{username, password, display_name}` → 201，用户摘要；不接受角色指定 |
| POST `/auth/login` | `{username,password}` → 200 `{user,csrf_token}`，设置新登录 Cookie |
| POST `/auth/logout` | 撤销当前会话，清理 Cookie → 204 |
| GET `/auth/me` | 当前用户摘要；未登录 401 |
| GET `/admin/users` | 管理员分页列表 |
| PATCH `/admin/users/{id}` | 管理员修改 display_name、role、is_active；防止停用最后一个有效管理员 |

前端 `features/auth/` 提供唯一会话状态与请求封装，权限恢复通过 `/auth/me`。不把凭据放到 localStorage。前端 todo-003 可以用这份契约的 Mock 开发，正式验收连真实接口。

首次管理员由todo-002提供 `uv run python -m app.modules.auth.bootstrap_admin`，在backend目录交互输入用户名和两次隐藏密码；无默认管理员/默认密码，不从命令行参数接收明文密码。只有当前没有有效管理员时允许引导，重复执行报告已初始化。账号列表、角色与启停API由002实现，用户管理页面由003按契约实现；真实联调归016。测试环境使用专属fixture，不调用生产引导。


### 002 已实现接入细则

认证实现与调用示例见 [auth/README](../backend/app/modules/auth/README.md)。
username 经 NFKC、trim、casefold 后校验 3–50 字符；display_name 去首尾空格后 1–100 字符。PATCH 只接受非空的 display_name/role/is_active 子集，不接受 null、字符串布尔值和其他字段。
错误 details 沿用 `[{location: [...], code: "..."}]`，不回显输入。错误码包括 INVALID_CREDENTIALS、UNAUTHENTICATED、CSRF_FAILED、FORBIDDEN、NOT_FOUND、CONFLICT、RATE_LIMITED；前端同时按 HTTP 状态处理。

所有状态改变的 API 请求（含注册、登录、退出、multipart、后续 SSE POST）要求 Cookie、X-CSRF-Token 和同源 Origin/Referer。预登录 Cookie qa_prelogin 有效 10 分钟；登录成功改用 qa_session 并返回新 csrf_token。生产必须配置 HTTPS PUBLIC_ORIGIN，SESSION_SECRET 至少 32 字符；开发默认使用请求 origin。敏感响应设置 Cache-Control: no-store。
LOGIN_ACCOUNT_LIMIT=5、LOGIN_IP_LIMIT=30、LOGIN_WINDOW_SECONDS=300、LOGIN_MAX_ENTRIES=10000 可配置；并发请求预占账户失败额度，容量耗尽拒绝新请求且不驱逐有效限制。第一版仅单进程；应用不读取 X-Forwarded-For，部署 ASGI 代理信任必须显式限定地址。

内部接口：`service.current_user` 提供 User，`service.current_actor` 提供 schemas.Actor（FastAPI Depends）；`permissions.require_roles(actor, *roles)` 不通过返回 403；`require_conversation_access(actor, *, owner_id, assigned_agent_id)` 和 `require_knowledge_access(actor, *, visibility, is_member, is_active)` 不通过返回 404。资源字段/成员资格须由数据库获得，调用方负责不存在对象的相同 404 和列表过滤。停用知识库对所有角色不可读；具体业务写操作仍由对应模块校验角色与状态。

## 3. 知识与文件（todo-005/006）

KnowledgeBase：`id,name,description,visibility,is_active,version`；visibility=`public|restricted`。成员由独立关联表维护，version用于管理员修改冲突检测。FAQ：`id,kb_id,question,answer,is_active,version,indexed_version,updated_at`；编辑递增version，仅indexed_version=version的片段可用于检索，停用立即排除。

Document：`id,kb_id,filename,status,active_revision_id,created_at`。status=`uploaded|processing|parsed|ready|failed|disabled|deleted`；parsed明确表示候选版本解析完成、待索引，该候选不能用于问答。DocumentRevision：`id,document_id,content_sha256,parser_version,created_at`。原始文件路径仅服务端可见。

| 方法/路径 | 行为 |
| --- | --- |
| GET `/knowledge-bases` | 只列当前用户可读且有效的知识库 |
| POST/PATCH `/knowledge-bases[/{id}]` | 管理员创建/修改知识库（实际为两个不同路由） |
| PUT `/knowledge-bases/{id}/members` | 管理员设置成员 `{user_ids:[UUID],expected_version:int}`；版本不符返回409，成功递增version |
| GET/POST `/knowledge-bases/{id}/faqs` | 可读列表/管理员新增 |
| PATCH/DELETE `/faqs/{id}` | 管理员更新/停用，触发对应索引失效/更新 |
| GET/POST `/knowledge-bases/{id}/documents` | 可读文档列表/管理员 multipart 上传一个 file |
| POST `/documents/{id}/revisions` | 上传替换版本，旧有效版本保留至新索引成功 |
| GET `/documents/{id}` | 文档摘要及最近入库任务状态 |
| PATCH `/documents/{id}` | 管理员启用/停用；不直接写 ready |
| DELETE `/documents/{id}` | 软删除并立即从检索和下载排除 |
| GET `/documents/{id}/download` | 每次鉴权后返回允许的原文件 |
| POST `/documents/{id}/reindex` | 管理员重试/重建，返回 202 `{job_id}`，避免并发重复任务 |

上传响应 202 `{document_id,job_id,status:"uploaded"}`。FAQ 未建好索引仍可在后台维护，但不能误报可检索。

### 005 已实现接入细则

详见 [knowledge/README](../backend/app/modules/knowledge/README.md)。新增 GET `/knowledge-bases/{id}` 返回可读且启用的知识库摘要；GET `/knowledge-bases/{id}/members` 仅管理员可用，返回 `{user_ids,version}`。GET `/admin/knowledge-bases` 为管理员分页列出所有知识库元信息（含停用），用于恢复；普通列表和详情仍对所有角色排除停用库。

POST 知识库接受 `{name,description?,visibility?}`（默认 restricted），POST FAQ 接受 `{question,answer,is_active?}`（默认 true），返回 201 摘要。PATCH 知识库/FAQ 必须带 `expected_version` 和非空修改字段子集，版本不符 409；成功递增 version。知识库 name 1–100、description 0–2000，FAQ question 1–500、answer 1–10000 字符，文本去首尾空白并拒绝无效 Unicode/NUL。额外字段、null 修改值和非严格布尔值返回 422。成员最多 1000 个不同且存在的用户 UUID。

FAQ 列表按全局格式分页；user/agent 仅见启用项，管理员可见同库停用项。DELETE FAQ 返回 204 并软停用，重复停用无额外版本变更；PATCH 可重新启用。知识库通过 PATCH is_active 停用/恢复，无物理删除接口。停用知识库后所有角色的普通详情/FAQ 请求返回 404。所有知识接口返回 no-store。

内部查询 `readable_knowledge_bases(actor)` 和 `effective_faqs(actor,kb_ids)` 位于 knowledge.service，返回 SQLAlchemy SELECT。后者严格执行当前知识库权限、启用状态及 FAQ 版本一致条件，空范围为空结果；007 仍须联接真实且匹配版本的 Chunk。FAQ 初始 indexed_version=null，005 不伪造索引完成。

IngestionJob：`id,kind,document_id?,faq_id?,revision_id?,state,attempts,lease_until,error_code,created_at,finished_at`。kind=`parse|index`，document_id/faq_id恰好一个存在，parse只用于文档。state=`queued|running|succeeded|failed`。领任务必须原子；失败码区分超限、格式错误、无文本、解析超时、向量模型失败。测试覆盖 worker 退出后恢复。

006的parse worker只领取kind=parse：成功保存候选revision和chunks，置文档parsed，完成parse job，并在同一事务创建kind=index的queued任务。007增加index handler消费它。新候选版本即使尚不是active，也必须能够建索引；只有索引全部成功才原子更新active_revision_id并置ready。替换期间旧active版本仍可查询，候选版本不参与查询。新版本失败不改变旧active；界面分别显示当前有效版本和新版本处理状态。006独立交付时停在明确的待索引状态，不把入库全链路误标完成。

检索可用条件是“有已完成索引的active_revision，且文档/知识库未停用删除、当前用户有权限”，不能简单要求Document.status=ready，否则新版本processing/parsed/failed会错误屏蔽旧版。worker提交时再次检查停用/删除和当前候选版本，不能让后台任务重新启用管理员已停用/删除的内容，也不能让较旧的并发任务覆盖更新的版本。

FAQ在005编辑后标记version已变更；007补齐有效FAQ索引并消费后续变更，索引只写对应捕获版本，提交前核对version仍相同，否则重新排队。旧版本不匹配时不参与检索。

Chunk：`id,kb_id,document_id?,faq_id?,revision_id?,faq_version?,chunk_index,text,title,page_number?,embedding?,embedding_model?,embedding_version?`。document_id 与 faq_id 恰好一个存在。未索引向量为空；检索使用当前有效文档版本与版本一致的有效FAQ，旧向量不参加搜索。初始分段为每片独立重分词后最多400个模型token、目标重叠50个token；重叠起点落在WordPiece词内时向前扩到完整词边界，实际重叠可略多于50但每片仍不得超过400，以固定模型tokenizer计数，并为检索前缀保留空间不超过模型512上限；tokenizer版本随模型固定。指定中文模型 `BAAI/bge-small-zh-v1.5` 固定修订 `7999e1d3359715c523056ef9478215996d62a620`，真实输出为512维（原计划384维为误记）；该值与512 token输入上限是两个独立约束。模型来源见 [官方配置](https://huggingface.co/BAAI/bge-small-zh-v1.5/blob/7999e1d3359715c523056ef9478215996d62a620/config.json)。

### 006 已实现接入细则

文档列表遵循标准分页。摘要/详情增加 `candidate_revision_id`、`active_revision`、`candidate_revision` 与 `latest_job`；版本摘要仅含 ID、文件名、内容 SHA-256、parser_version、创建时间，不返回存储路径。任务摘要含 kind/state/attempts/error_code/安全中文error_message及创建/完成时间。PATCH 仅接受严格布尔 `is_active`，不能直接设置 ready。管理员可读取停用文档摘要以恢复；停用或删除文档对所有人的下载均返回404，普通用户不能读取停用摘要。

上传初始版本和替换版本均接受单个 multipart `file`，返回202 `{document_id,job_id,status:"uploaded"}`。同库同文件名同内容的重复上传复用候选版本/任务；已存在的历史内容不重复创建版本。授权下载优先返回当前有效版本，尚无有效版本时返回候选原文件；下载同样检查当前知识库及成员权限。DELETE 软删除，保留受控存储供持久化与历史审计，不公开静态文件路径。

`node scripts/dev.mjs worker` 使用本worktree数据库和上传目录。parse任务有持久租约与每次领取的新令牌，过期可重领；旧worker即使恢复也不能提交覆盖新领取者。解析与chunk写入/index排队在提交阶段再次验证知识库、文档启用状态及候选版本。独立解析进程默认60秒超时、512MiB内存上限，文档最多2000页、提取文本最多200万字符；DOCX按原始段落/表格顺序保留位置。空/扫描PDF、损坏格式、资源超限有明确失败状态。模型配置、下载与运行步骤见 [开发说明](../scripts/README.md#5-文档解析-workertodo-006)。

## 4. 内部模块接口（todo-004/007/008/014/021）

以下类型在所属模块 `schemas.py` 中定义，跨模块复用定义，不复制不同版本。

| 类型 | 字段 |
| --- | --- |
| Actor（auth） | user_id: UUID, role: user/agent/admin；由会话产生 |
| LLMMessage（providers） | role: system/user/assistant, content: str |
| LLMDelta（providers） | text: str, finish_reason: str或null；供应商 usage 可在结束时附带 |
| SearchHit（retrieval） | chunk_id, kb_id, text, source_type: document/faq, source_id, title, page_number?, paragraph_number?, line_number?, score, revision_id?, faq_version? |
| Citation（rag） | index: int, chunk_id, kb_id, source_type, source_id, title, page_number?, paragraph_number?, line_number?, revision_id?, faq_version?, quote |
| AnswerEvent（rag） | type: delta/citations/done/error, payload: dict |

Provider 接口：`stream(messages: list[LLMMessage], *, max_tokens: int, temperature: float) -> AsyncIterator[LLMDelta]`。异步生成器，不接收数据库会话或用户权限。实现 `MockProvider`、`CloudProvider`、`OllamaProvider`、`QueuedProvider`，由配置选择。统一超时/取消、429/5xx、无有效输出处理；不把不同协议的错误内容直接展示给用户。

首版CloudProvider固定实现 **OpenAI-compatible Chat Completions文字流协议**，不要求用户购买特定厂商服务。`MODEL_BASE_URL`包括版本路径（例如`https://example.invalid/v1`），后端POST到其`/chat/completions`，Bearer认证；请求字段为`model,messages,stream:true,max_tokens,temperature`。首个真实提供商须支持此公共子集；若选定模型只支持其他上限字段/协议，在004接入时明确适配并补契约测试，不猜测兼容。返回按SSE `data:`行解码JSON，读取`choices[0].delta.content`、`finish_reason`，以`data: [DONE]`识别完整流结束；空role片段不产生文本，存在usage的末尾空choices块也应能处理。usage未提供则记录null，不伪造计费用量。不发送工具调用/图像请求，不展示提供商的推理过程字段。为已选定的 DeepSeek 模型增加显式后端配置 `MODEL_DISABLE_THINKING=true`，仅启用时额外发送 `thinking: {type: "disabled"}`；默认 false 保持公共子集。协议参考[Chat Completions官方结构](https://developers.openai.com/api/reference/resources/chat)。

004的假HTTP服务固定覆盖此协议：中文UTF-8跨网络块、SSE事件跨块、空delta、usage块、DONE、错误状态和未完整结束即断连。收到length/content_filter等终止原因时明确向调用方暴露，不能把截断/过滤内容当作正常完整答案。Ollama 在 014 使用原生 POST `/api/chat` 与 `application/x-ndjson`，MODEL_BASE_URL 为服务根地址。逐行 UTF-8 JSON 解码；`done:true` 必须含 `done_reason:stop|length`，不把缺失原因或提前 EOF 当成功。输入/输出计数分别映射 prompt/completion_tokens，total_tokens 保持 null；缺失数值不估算。Ollama 无需 key，不发送 Authorization；模型不存在的 404、流内 error 和资源失败使用既有脱敏错误。仅 Ollama 的 HTTP 配置额外允许 Docker Desktop 的 `host.docker.internal`；Cloud 的 HTTPS/loopback 规则保持不变。两者均无透明重试、重定向或云端回退。

Ollama 本批次接口兼容基线为 **0.35.0**，请求固定发送顶层 `truncate:false`、`shift:false`，禁止静默裁剪输入及上下文滑动；超限沿用脱敏错误或非正常结束原因，不记作成功回答，不自动重试或删减 system/证据。RAG 的 12000 UTF-8 字节预算不保证适配 4096 token context。两个字段与传递路径已核对 [0.35.0 请求类型](https://github.com/ollama/ollama/blob/v0.35.0/api/types.go)、[消息裁剪](https://github.com/ollama/ollama/blob/v0.35.0/server/prompt.go)、[调度器](https://github.com/ollama/ollama/blob/v0.35.0/server/sched.go)及[底层处理](https://github.com/ollama/ollama/blob/v0.35.0/llm/llama_server.go)，请求契约由真实 TCP 假服务覆盖。旧版本兼容性未验证；真实模型的短输入成功和超长拒绝仍以 todo-014 真机证据为准。

### 004 已实现接入细则

接口、配置与取消示例见 [providers/README](../backend/app/modules/providers/README.md)。`create_provider()` 默认选择 Mock；云模型 ID 必须在服务端 `MODEL_ALLOWED_IDS` 中，key 为后端 `MODEL_API_KEY`。`LLMDelta.usage` 为可空 `LLMUsage(prompt_tokens?, completion_tokens?, total_tokens?)`，只保留上游数值，不估算。

文本片段只有 text；Cloud 只在 `[DONE]` 后发出一个 text 为空、finish_reason 非空的终止片段，usage 附在该片段上。`stop` 表示完整，`length/content_filter` 需业务层明确处理；Cloud 缺少 DONE、Ollama 缺少有效 done、协议无效或空白 stop 抛出 `ProviderError`。错误 code 及含义见模块说明，不透传厂商错误体。上游资源在终止片段前关闭；消费方提前退出须使用 `contextlib.aclosing`，任务取消保留 CancelledError。连接/读取超时分别配置，无透明重试。

本任务无对外代理 API；真实云连接按用户明确授权执行受控 smoke，当前提供商与结果见 [todo-004](tasks/todo-004.md) 最新工作记录。单次成功不替代 017 发布前对实际部署配置的真实验收。
Retrieval 接口：`search(actor: Actor, kb_ids: list[UUID], query: str, top_k: int = 5) -> list[SearchHit]`，异步调用。内部重新验证权限；空授权集合返回空候选，不能退化为全库。初期 score 是余弦相似度；混合检索后类型/含义变化必须更新评测与阈值，不能视为同一概率。

### 021 云端业务与桌面生成契约

`MODEL_PROVIDER=queued` 时，网页、身份/权限、数据库、原始资料、BGE、检索、RAG 引用复核和历史写入都在服务端。桌面只通过认证 HTTPS 主动领取固定模型的 generate 任务并调用本机 Ollama；不直连数据库，不执行任意命令/路径/URL，不转发访客流量，也不开放桌面端口。桌面配置与启停见[操作手册](operations/hybrid-compute-runbook.md)。这项实现不代表已通过2GiB资源门槛或公网验收。

`create_provider(..., session_factory=...)` 为 queued 注入服务端会话工厂；`stream` 签名保持不变。聊天受理后以 `GenerationScope(conversation_id, assistant_message_id, generation_token, actor_id, actor_role, session_hash, deadline)` 绑定任务局部 `ContextVar`，finally 恢复；所有标识来自服务端预约，session_hash 是登录会话令牌摘要。缺少作用域不能入队。QueuedProvider 每0.1秒查询结果，整份生成完成后只产生一个带 text/finish_reason/usage 的终止片段；现有 RAG 校验之前仍不展示模型原文。改写和答复可以各建一个任务，共享原请求60秒期限及512输出token预算。

`ComputeWorker` 保存节点名、固定 model_id、可撤销凭据摘要和启用状态。`ComputeJob` 保存作用域、model_id、status、节点、租约摘要/期限、绝对deadline、有界payload/result、结果摘要及时间；状态为 `queued → running → succeeded → consumed`，失败/取消为 `failed|cancelled`。一次任务最多领取一次，失效后不重新排队；无透明重试或云模型回退。排队最多16项、元数据最多10000行，容量检查与状态转换通过数据库事务锁串行化；默认全局最多2个聊天生成仍适用。

payload 为 `{model_id, messages:[LLMMessage], max_tokens, temperature}`：messages 非空、内容合计最多12000 UTF-8字节、max_tokens为1–512、temperature为有限0–2；服务端provider及桌面共同验证。成功结果为 `{model_id, text, finish_reason, usage}`，text最多8192字符，finish_reason仅 `stop|length`，截断由RAG拒绝；usage为null或包含可空非负整数 prompt_tokens/completion_tokens/total_tokens 的对象，缺失保持未知，不推算。失败结果仅 `{error_code}`，接受既有ProviderError允许的错误码，不接收异常正文。所有结构拒绝多余字段，payload/result序列化JSON各最多65536字节；机器HTTP完整请求体也限制为65536字节，因此结果信封需留出开销。

机器入口独立于浏览器API，均为POST、逐请求校验有效 Bearer 节点凭据、响应 `Cache-Control: no-store`；Cookie不能替代Bearer。浏览器 `/api/v1` 的会话、Origin与CSRF保护保持适用。

| 路径 | 请求JSON | 成功响应 |
| --- | --- | --- |
| `/internal/compute/claim` | `{}` | 200，`{job:null}` 或 `{job:{job_id,lease_token,deadline,payload}}` |
| `/internal/compute/{job_id}/heartbeat` | `{lease_token}` | 204 |
| `/internal/compute/{job_id}/result` | `{lease_token,result}` | 204 |

job_id为UUID；deadline为带时区ISO8601；lease_token最多128字符。认证失败401；失效/冲突任务409；格式错误422；超大请求413；排队/元数据容量不足429（经provider映射为安全错误）。入口在分发前累积读取并限制实际字节，含无Content-Length的流体，超限不执行状态写入。反向代理精确匹配 `/internal/compute` 和 `/internal/compute/*` 到API，未知机器路径返回API错误，不能落入SPA。

桌面串行运行，每次完成后等1秒领取，生成期间每5秒心跳，租约最多15秒且不越过deadline。排队、网络、生成和云端校验共用聊天剩余期限；心跳不能延长。领取、续租、提交、消费均重新核对节点、原generation、用户启用/角色、登录会话有效期及会话bot状态。服务函数使用调用方事务，`now`接受带时区UTC datetime或零参数时钟；生产传时钟回调，在阻塞锁取得后读取当前时间，不能复用锁等待前快照判断期限。

提交还须匹配节点、模型及租约。相同节点/租约/结果摘要在原generation仍有效时可幂等确认，冲突结果拒绝；桌面不会自动重发未知确认的请求。成功结果由唯一消费者原子取回并转为consumed，立即清空payload/result；失败/取消也立即清空。停止、断连、转人工、删除会话、停用用户、撤销登录会话或节点，均使旧结果不能交给原generation；桌面在心跳拒绝、通信失败、取消或期限失效后关闭本地流并退出，检查Ollama空闲后才能人工重启。

应用启动先恢复遗留generating消息为失败，再撤销旧计算；随后每分钟及队列操作时清理过期/失效工作，包括成功但失去有效消费者的正文。超过创建时间24小时的元数据在下次清理删除（约24小时加一个周期）；元数据不能清除到容量以内时拒绝新增。成功尚未消费的结果只保留到消费或原generation/deadline失效；清理与提交/消费共享队列和节点锁，清理仅以刷新后的非锁定授权读取撤销任务、不跨用户持有授权行锁，实际领取、续租、提交和消费仍在授权行锁下复核。保留无原文的有界结果摘要用于幂等确认；不借任务队列保存聊天副本。

### 007 已实现接入细则

本地 embedding 使用 `BAAI/bge-small-zh-v1.5` 固定 revision `7999e1d3359715c523056ef9478215996d62a620`，512 维、CPU、L2 归一化。仅查询加官方前缀 `为这个句子生成表示以用于检索相关文章：`，文档/FAQ 不加；编码前检查实际 token 数（含特殊 token）不超过 512，超限拒绝，不能静默截断。模型只从 `EMBEDDING_MODEL_PATH` 的本地固定快照加载，首次下载在启动前显式执行；不从问答请求自动下载或运行远程模型代码。

`RETRIEVAL_THRESHOLD` 默认 0.65（余弦分数），Top-K 默认 5、范围 1–20。此阈值只是初始设置，真实代表性语料和 013 评测前不宣称已校准。首版采用 PostgreSQL pgvector 精确查询，不引入近似索引。知识库权限、请求范围、启用状态和当前有效来源版本都在 SQL 候选集合中限定，再排序/限制数量。编码后重新查询权限，空授权范围返回空列表。当前可见有效向量的模型元数据不匹配时明确要求重建，不混用向量空间；无权库的元数据不能影响可见结果或错误。

`node scripts/dev.mjs index-worker` 单独处理持久 index 任务；原 `worker` 仅处理 parse。索引批次在事务外编码并续租，最终重新检查租约令牌、知识库/来源状态及捕获版本，完整写入向量后才在同一事务激活文档或设置 FAQ indexed_version。文档重建保留已有 chunk ID，失败不破坏旧 active；FAQ 编辑使旧版本立即失效，并排入新版本索引。迁移为已有启用 FAQ 创建初始任务。首次加载和运行说明见 [scripts/README](../scripts/README.md)。

013 增加显式 `RETRIEVAL_MODE=vector|hybrid` 与独立 `RETRIEVAL_RERANK_ENABLED`，默认 vector、重排关闭、余弦阈值 0.65。hybrid 各取最多 20 个向量/词法候选，以等权 RRF（k=60）排序；词法使用中文字符 bigram 与完整 ASCII 编号，先经过同一 SQL 权限/来源/模型元数据/余弦阈值过滤，不救回低阈值候选。`SearchHit.score` 始终是真实余弦，排序结果由列表顺序表达；RAG 保持此顺序，预算不足时丢弃末尾完整候选，不再次按 score 排序。可选重排仅加载固定身份且逐文件 SHA256 验证的离线 CPU CrossEncoder；默认 2 秒、单 worker、busy/超时失败回退且无排队，线程超时后可能继续计算。重排前后重新检查当前权限与版本。`search_detailed` 仅供实验记录降级，现有 search 接口形状不变。教学集评测和审核属于教学代理验收，真实业务资料与人工审核仍是上线前条件。

RAG 接口：`stream_answer(actor: Actor, kb_ids: list[UUID], question: str, history: list[LLMMessage]) -> AsyncIterator[AnswerEvent]`。不依赖 Conversation ORM；由 chat 提供已过滤的历史，由 retrieval 验证知识范围。todo-008 可以在 todo-009 尚未开发时独立测试。

`done` payload：`{answer_status: "answered|clarify|no_answer", evidence_level: "sufficient|limited|none", intent: "knowledge|complaint|handoff|other"}`。明确转人工意图交由 chat/handoff 执行状态变更，RAG 不自行写会话状态。done 可附带 `usage: {prompt_tokens?,completion_tokens?,total_tokens?}|null`；仅使用真实上游 usage，多阶段某字段缺失则该合计保持 null，不按字数估算，不把缺失当零。

### 008 已实现接入细则

首版为抽取式证据回答：模型只选择本轮证据的来源编号与连续原文，服务端严格校验后生成回答和引用，不直接展示模型自由摘要。模型原始响应先缓冲，验证完成才发 delta/citations/done，因此首段会晚于上游首 token；不以逐字延时伪造实时流。未知编号、伪造引文和额外自由答案字段会被拒绝，不生成假引用。

引用元数据由当前 SearchHit 提供，包含 kb_id、文档 revision_id 或 FAQ faq_version 与定位。发送任何证据前，通过 retrieval.validate_hits 复用当前 SQL 权限/有效版本谓词再次核验；同一 SQL 同时要求用户仍有效且当前角色未变；撤权、用户停用/改角色、来源停用、删除或版本改变返回安全 SOURCE_CHANGED 错误，不输出旧原文。该接口为新短会话只读查询，不跨模型调用持数据库锁。

提示词版本 `rag-extractive-v2`，问题 1–2000 字符；历史只接收调用方已授权的完整 user/assistant 轮次，最近最多 3 轮。system 历史不受信任。回答提示词同时保留原问题与改写后的独立查询；后者仅恢复指代，不作为事实证据，两者都计入体积预算。问题不截断；证据超出输入预算时丢弃最低排名的完整片段并同步来源映射。输入按序列化消息内容的 UTF-8 字节限制为 12000，属于保守体积上限而非 DeepSeek 精确 token 计数。当前 DeepSeek 配置容量依据见 [官方模型文档](https://api-docs.deepseek.com/quick_start/pricing/)；BGE 自身仍用真实 tokenizer 检查 512 上限，超过时请求用户缩短问题。

改写、检索、答复及发送前核验共用 60 秒期限；无历史时答复最多 512 输出 tokens，有改写时最多 128+384。所有模型流有明确关闭/取消，失败无透明重试；不完整、截断、过滤或超时不能以成功 done 结束。文档/历史仅作为不可信数据，不进入 system 权限或工具调用；本模块不写会话或人工接管状态。

明确转人工/投诉/简单问候使用固定安全说明；否定转人工和询问投诉渠道仍按知识问题处理。空证据不调用答复模型，返回无依据说明。默认 MockProvider 的固定联调文字不能冒充合规知识回答；自动化 RAG 测试注入受控 provider，真实 DeepSeek 检查另行显式运行并记录。

## 5. 会话与流式输出（todo-009）

Conversation：`id,user_id,title,kb_ids,mode,assigned_agent_id?,created_at,updated_at`。mode=`bot|queued|human|closed`。Message：`id,conversation_id,role,author_id?,content,status,citations,client_message_id?,answer_status?,evidence_level?,intent?,latency_ms?,created_at`。role=`user|assistant|agent|system`；status=`generating|complete|failed|cancelled`；回答元数据供历史展示与统计使用。

| 方法/路径 | 行为 |
| --- | --- |
| POST `/conversations` | `{kb_ids:[UUID]}` → 201，校验知识可见性 |
| GET `/conversations` | 当前用户自己的列表；客服/管理员通过授权入口获取允许的集合 |
| GET/DELETE `/conversations/{id}` | 获取/软删除，服务器校验访问资格 |
| GET `/conversations/{id}/messages` | 分页历史，包含助手输出状态 |
| POST `/conversations/{id}/messages/stream` | bot 模式用户提问 `{content,client_message_id}`，返回 SSE |
| POST `/conversations/{id}/messages` | queued/human 下发文字消息，用户或已接单客服；JSON响应201，机器人不生成 |

SSE 使用 `fetch` 的响应流，不使用仅支持 GET 的原生 EventSource。请求携带 Cookie 与 CSRF。事件依次为：

```text
event: meta
data: {"user_message_id":"UUID","assistant_message_id":"UUID"}

event: delta
data: {"text":"回答片段"}

event: citations
data: {"items":[]}

event: done
data: {"answer_status":"answered","evidence_level":"sufficient","intent":"knowledge"}
```

发生错误发 error（如仍可写流），助手消息状态 failed；断连取消生成并尽力保存当前文本、标记 cancelled；重启后把失去执行者的 generating 消息转为 failed。历史查询是恢复依据，重连不自动发起第二次模型调用。`client_message_id` 在同一会话/作者范围唯一，重复请求返回409和既有消息ID；同一会话另有生成时返回409。

最终提交答案前再次检查会话未转人工/关闭、仍持有生成权；否则保存 cancelled，避免机器人和客服同时回答。

初始模型调用限额由009实现：每用户10次/分钟、60次/业务自然日，全局最多2个正在生成、每会话最多1个；超限429或会话冲突409。以“接受的 RAG 请求”为单位原子预留一次，改写+回答两阶段仍算一次；重复 client_message_id、鉴权/状态/额度拒绝不计入，接受后的失败、取消及固定业务回复均计入且不退款；日计数存数据库，避免重启绕过。基础部署固定1个API进程，全局并发由该进程控制，扩多进程时必须先改成共享并发控制。用户问题最多2000字符；模型输出上限512 token，上游总超时60秒；提示词加历史按所选模型上下文上限裁剪。限额作为明确配置有默认值，在017按预算调整并记录。次数限额不等于准确货币账单，供应商usage与估算usage分开记录，云账号费用上限/告警由部署配置落实。

### 009 已实现接入细则

会话创建的 kb_ids 必须是 1–50 个不同且当前有权访问的知识库，创建后固定范围。content 去首尾空白后 1–2000 有效字符，拒绝 NUL 和无效 Unicode；client_message_id 为 UUID。列表与历史返回 `{items,total,page,page_size}`，默认 50、最多 100；会话按最近更新排序，历史按创建时间/ID 正序，page=1 为最早消息。正文与引用均以文本呈现，不执行 HTML。

任意有效角色可以创建和使用自己的 bot 会话；管理员可审阅/软删他人会话，不能代别人发起 AI 或发送文字。agent 可读自己的会话及分配给自己的人工会话；未接单不读取完整历史。owner 可在 queued/human 发送文字，接单 agent 仅在 human 回复，closed 只读。会话删除保留消息及用量记录。

`Message` 另存 in_reply_to_id、generation_token、error_code、request_id。助手占位与用户消息、GenerationUsage 在同一事务写入后发 meta；只有最终提交成功才发 done。会话/消息生成令牌和数据库唯一约束防止迟到任务覆盖新请求。重复键返回 409/DUPLICATE_MESSAGE，error.details 带既有 user_message_id 和可空 assistant_message_id；历史查询不会重发模型请求。

GenerationUsage 保留每次已接受请求的身份、会话、消息、UTC accepted_at/finished_at、outcome 和实际 prompt/completion/total_tokens；缺失 usage 字段为 null。`CHAT_REQUESTS_PER_MINUTE=10` 按滚动 60 秒，`CHAT_REQUESTS_PER_DAY=60` 按 Asia/Shanghai 自然日，`CHAT_GLOBAL_CONCURRENCY=2`，每会话最多一个生成。用户行锁串行预留，获锁后读取记账时间，已提交用量不会因时间顺序反转而漏计；重启不重置计数；这是请求配额，不是供应商调用数或金额。

每个应用实例绑定自己的数据库、RAG 和运行中任务表。监听真实 HTTP 断连以取消仍在等待首段的上游，结束时保存 cancelled/failed。长流在每个可见事件和最终提交前重新检查登录会话、当前身份、会话模式/归属和令牌。启动恢复先将遗留 generating 标为 failed/PROCESS_RESTARTED；恢复失败时保留 /health/live，/health/ready 返回 503，聊天写入拒绝，修复数据库后重启服务。部署仅支持单 API 进程。

历史引用按当前 Chunk、知识库权限、来源有效版本与原文再次核验，不执行 embedding。任一引用失效时，响应将整条助手正文替换为“该回答所依据的资料当前不可访问”，清空 citations 并标 evidence_hidden=true；数据库原文和终态仍保留，客户端此前已看到的内容不能撤回。送入 RAG 的历史排除隐藏/未完成/失败/取消轮次，仅保留有限完整 user/assistant 对。文档引用下载仍走现有每次鉴权的下载接口。

内部 `chat.service.transition_mode(db, actor, conversation_id, expected_mode=..., next_mode=..., assigned_agent_id=..., request_id=...)` 是 010 复用的状态入口，flush 不 commit，由交接业务事务提交后调用 `app.state.chat_runtime.cancel(conversation_id)`。011 可复用 get_message 验归属，不能通过反馈接口绕过当前历史来源权限。

## 6. 人工客服（todo-010）

- POST `/conversations/{id}/handoff`：本人申请，bot→queued，记录一个开放 Handoff；重复申请返回现有排队状态。
- GET `/handoffs`：客服看待接单最小摘要；普通用户不可枚举队列。
- POST `/handoffs/{id}/claim`：客服原子接单，queued→human，两个客服竞争仅一个成功，另一个409。
- POST `/handoffs/{id}/close`：已接单客服或管理员关闭，human→closed。
- GET `/handoffs/{id}`：本人/已接单客服/管理员查询状态。排队/人工消息短轮询已有消息接口。

关闭的会话只读，继续提问创建新会话。无人接单时 queued 消息就是待处理留言，不伪造在线客服。

### 010 已实现接入细则

Handoff 唯一关联 Conversation，仅保存 requested_at、claimed_at/claimed_by_id、closed_at/closed_by_id；当前状态和客服归属仍以 Conversation.mode/assigned_agent_id 为准，不维护第二套状态。会话软删后交接记录保留用于受控统计。

本人任意当前有效角色可申请自己的 bot 会话：首次 201，queued/human 重复申请 200 返回同一交接且不重复审计；closed 不重开。GET /handoffs 仅 agent/admin 可读，标准分页，仅返回 id、conversation_id、requested_at、state=queued，不含用户名、标题、问题、历史或知识来源。只有当前 agent 可领取；两个独立事务争抢仅一个成功，失败及重复领取为 409，未接单者不能读取会话内容。

详情供本人、当前接单客服及管理员读取。human 由当前接单客服或管理员关闭；有关闭权限者重复关闭幂等，不重复审计。queued 不提前关闭，closed 不继续发送。管理员审阅/关闭不代表可冒充原用户或接单客服发送文字。

写入按 User→Conversation→Handoff 一致锁序（与聊天/反馈写入一致，避免外键读取 User 与会话锁构成环），调用 chat.transition_mode 使旧生成令牌失效并记录取消；业务事务成功提交后才取消进程中的上游。失败事务不提前取消。handoff.request/claim/close 与业务变更在同一事务写审计，元数据只含身份/资源 ID 和状态。queued/human 的双方文字沿用聊天入口，不启动 AI。

用户等待页与接单工作台采用短轮询，关闭、切换会话、失权和卸载时停止并丢弃旧响应；等待队列不宣称客服在线。页面/浏览器测试复用真实认证及聊天接口，受控 RAG 仅供自动化输出，不新增生产测试开关。
## 7. 反馈、审计与统计（todo-011/012）

- POST `/messages/{id}/feedback`：本人对助手消息提交 `{rating:"up|down",comment}`；每作者每消息一条，可用 PATCH `/feedback/{id}` 修改本人评价。
- GET `/admin/feedback`：管理员分页筛选；PATCH `/admin/feedback/{id}` 设置 `status:"open|resolved", resolution`。
- GET `/admin/audit-events`：管理员查询；GET `/admin/stats?from=...&to=...`：成功登录次数、已受理问答请求、独立提问用户、热门问题、无答案比例、人工接管、评价满意度、耗时与入库状态。

统计以持久业务记录为准：已受理问答请求不等于供应商调用次数，成功登录次数不等于HTTP访问量。已完成回复、失败、取消与生成中分别统计；无答案率只在有分类的完整回复中计算，满意度只按实际评价计算。日界线使用 Asia/Shanghai，数据库时间仍为UTC；详细分母、时间口径及未知值规则见下文。

AuditEvent 至少有 actor_id、action、target_type/id、outcome、request_id、created_at、脱敏metadata。身份/知识/转人工/反馈修改任务实现时同时写审计事件；todo-012负责统一查询、统计和后台页面，不能等它才开始记录审计。todo-001提供 `core/models.py` 的AuditEvent和 `core/audit.py` 的 `record_audit(db, *, actor_id, action, target_type, target_id, outcome, request_id, metadata)`，加入调用方事务；actor_id为可空UUID，日志不依赖尚未实现的User表。基础迁移创建审计表，测试直接验证写入，避免另引消息系统。登录失败等无业务事务动作使用自己的短事务记录。

### 011 已实现接入细则

反馈只接受消息所属用户对 complete 的 assistant 回复评价；当前有效 user/agent/admin 均只能评价自己的回复，不能借管理员或客服读取权限代评。关闭会话可评价，软删会话不再向原用户提供反馈读写；既有反馈记录保留供管理员处理和统计。反馈不改知识库、索引或训练数据。

rating 为 up/down；comment 可省略或空串，有内容时去首尾空白且最多 2000 字，纯空白、NUL、无效 Unicode、null 及额外字段拒绝。每用户每消息唯一，POST 初次 201；相同规范化内容重试 200 返回既有记录，不重复写审计；不同内容重试 409，使用 PATCH /feedback/{id} 修改。修改必须含 rating/comment 至少一项；真实内容变化重新置 open 并清除旧处理说明、处理者和处理时间，相同请求不变更时间/审计。

GET /messages/{id}/feedback 返回本人已有反馈或 null，仍先校验消息归属及可评价状态。GET /admin/feedback 支持标准分页及 status/rating 筛选；GET /admin/feedback/{id} 返回详情。只有管理员能 PATCH 管理接口：resolved 必须有非空、有效且最多 2000 字的 resolution；open 清空处理字段且拒绝非空 resolution。相同处理重试幂等；修改已处理说明会记录本次处理者和时间。

来源版本仅从服务端存储引用生成快照，保存 chunk/kb/source/revision/faq_version 身份，不复制引文、标题或答案。管理员查看现存原回答时复用当前聊天来源授权投影；会话已软删时 message_available=false 且不返回原回答。普通反馈响应不返回来源快照。前端使用文本展示评论和说明，反馈入口仅对本人已完成助手回复显示。

统一 User→Conversation→Feedback 锁序保证并发提交与更新一致。feedback.create/update/resolve/reopen 与业务修改同事务记录，幂等重试不加事件；审计只存 ID、枚举及变更字段名，不存评论、处理说明或聊天原文。

### 012 统计与审计契约

所有统计/审计接口仅当前有效管理员可用，匿名401、普通用户/客服403，响应no-store，读取不新增审计事件。统计使用独立只读REPEATABLE READ事务，在同一快照复核管理员并返回as_of；不改变业务状态或全应用隔离级别。

`from`/`to`必须同时提供或同时省略；提供时接受带时区ISO8601并归一为UTC，要求from<to且不超过366天。全部查询使用半开区间[from,to)。省略时取上海时区含当天的最近30个自然日，起点为29天前零点、终点为次日零点。响应range回显UTC边界及timezone=Asia/Shanghai；每日趋势按上海日期分组并补零，部分自然日也只计入区间内数据。

- `logins.successful`仅计区间内auth.login成功审计；`generations.accepted/distinct_users`按GenerationUsage.accepted_at筛选记录及唯一提问用户。关联每条用量自己的assistant_message_id，complete/failed/cancelled/generating分列，不通过finish/recover审计重复计数。
- `answered/clarify/no_answer`只在complete中分类，缺失分类单列unclassified_complete。no_answer_ratio返回numerator、denominator、value，分母为前三类之和；空分母value=null。latency只汇总complete中已知latency_ms的平均数、sample_count和missing_count，无已知样本为null。
- `tokens`只统计这些受理记录对应的终态回复；prompt/completion/total字段分别提供value、known_sum、known_count、missing_count、coverage。任一终态缺失该字段则完整value=null，已知部分不当作完整用量；无终态记录时value/coverage=null，真实已知零仍为0。不得将prompt+completion推算成total。生成中单列pending_count。没有逐请求模型价格归属及完整usage时cost.amount=null、status=unknown，界面显示费用未知。
- `handoffs.period`按requested_at/claimed_at/closed_at各自事件时间计数，不宣称同一漏斗；`handoffs.current`为as_of时未软删会话的queued/human数量，与所选区间无关。
- `feedback`按created_at筛选记录、展示as_of时当前rating/status，保留软删会话的反馈。编辑不增加总条数，真实编辑后重开会改变这些记录的当前处理结果。satisfaction=up/(up+down)，空分母null。
- `ingestion.period_jobs`按任务created_at、kind(parse/index)与当前state分组，重试仍是同一任务；`current_documents`为当前全部文档状态，含disabled/deleted，与日期区间无关。FAQ索引计入index任务，不伪造成文档。
- `popular_questions`按这些受理记录的原用户问题精确文本分组，次数降序、完整文本升序取前10；一次也计入。返回最多200字符preview、count、truncated，不带用户身份、答案或引文。软删会话从文本列表排除，数字历史仍保留。问题仅以管理员页面普通文本展示，不放进日志或图表HTML。

以上记录的可变状态是as_of所见结果，不重建历史to时刻的状态；界面明确区分“区间内记录的当前结果”和“当前状态”。前端只格式化服务端比例，不另算分母。

GET `/admin/audit-events`支持标准page/page_size及from/to、action、outcome、actor_id、target_type、target_id精确筛选，按created_at/id倒序；GET `/admin/audit-events/{id}`返回相同安全投影的单条详情。动作/类型等筛选只接受有界标识字符串，身份/资源按UUID，不支持正文搜索。metadata先按已知action选键，再验证UUID、枚举、计数或字段名数组，未知/类型不符的值丢弃；不原样输出JSONB。摘要来自固定动作映射，旧数据中非安全顶层标识也不原样展示。评论、处理说明、姓名、凭据、聊天及提供商错误正文不进入查询结果。

结构化日志仅记录安全事件、错误码及关联标识：HTTP使用经UUID校验的request_id，异步流沿用对应请求；后台入库使用job_id与真实lease operation_id，生命周期失败使用独立operation_id，不伪造HTTP请求。日志不输出请求体、Cookie、Authorization、模型/文档/聊天正文或异常repr。持久审计与运行日志分开管理，轮转说明见scripts/README.md，生产留存策略随部署确定。

## 8. 环境变量与测试约定

业务变量：`APP_ENV, DATABASE_URL, SESSION_SECRET, UPLOAD_DIR, MODEL_PROVIDER, MODEL_BASE_URL, MODEL_API_KEY, MODEL_NAME, EMBEDDING_MODEL`。`SESSION_SECRET` 用于会话/CSRF相关签名；随机 session token 本身仍只存哈希。训练环境拥有独立配置，不借用生产API凭据。

每worktree变量：`COMPOSE_PROJECT_NAME, API_PORT, WEB_PORT, DB_PORT, DATABASE_URL, UPLOAD_DIR`。`DATABASE_URL` 是后端配置，不暴露在前端；Compose 内连接使用db:5432，主机运行后端才用独立DB_PORT。

CI默认使用Mock模型和可复现的小型 embedding fixture，数据库权限和向量查询测试使用真实 PostgreSQL/pgvector；真实 embedding/云模型/Ollama 验收由明确标记的集成检查执行并记录。Mock结果不证明真实模型接通或算法质量。

## 9. 基金业务助手服务接入（todo-023）

专属内部接口`/internal/fund-assistant`的字段、异步状态、鉴权、知识导入和网络边界见[模块契约](../backend/app/modules/fund_assistant/README.md)。基金用户沿基金登录，由基金后端固定服务密钥和认证用户ID调用，不接收浏览器选择的QA用户、知识库、模型或工具。只对专有标记的私有KB提供业务解释，永不执行交易。

todo-027 / BA-07.1 在同一前缀加入可关闭的固定 `ADD_FAVORITE` 办理图，完整路径与状态见上述模块契约“固定办理图”。QA只识别意图、暂停和接收回执；基金Java后端负责真实产品选择、当前用户授权及自选写入。只允许基金INVESTOR推进自己的会话；保留原只读指南、独立问答角色和凭据边界。图从PostgreSQL检查点恢复，模型建议不充当授权或执行结果。

成功finish可附固定三字段receipt；完成后可异步生成一次事实约束摘要，回执返回不等待模型，失败不改变业务成功。GET工作流同时返回最多20项按创建时间排序的history及原run语义；run包含requestText/createdAt和可选summary/summaryStatus，细则及028迁移兼容性见同一模块契约。不会把用户自然语言当成回执，也不允许QA反调基金执行。

BA-07.2在同一图增加query节点：INVESTOR可LIST_MY_ORDERS，OPERATOR/ADMIN可LIST_CLEARING_RUNS或RECONCILIATION_SUMMARY；ADD_FAVORITE仍只给INVESTOR。实际分类按角色提供允许集，并在服务端独立复核。等待查询的run提供waiting_for_query/queryKind；Java查询数据仅在基金端展示，空POST query-complete推进终态，不回传业务数据或触发摘要。检查点持久保存queryKind，无新增数据库迁移；归属、当前角色、取消与完成幂等遵循模块契约。

首个业务表单切片只新增INVESTOR的PURCHASE_FUND：真实节点business_dispatch/purchase_form/business_confirmation/business_receipt，run投影businessKind；等待状态为waiting_for_form及waiting_for_business_confirmation。Java表单、试算及提交仍是业务权威，只将actionId交select/finish，不把金额、账户或订单传给QA/提供商。迁移029将缓存status扩至64字符；图lane元数据及可证实visited顺序供前端展示，原节点ID及自选/查询协议保留。未开放其他业务写动作。

BA-07.5只读部分增加ADMIN专用ADMIN_AUDIT_SUMMARY，复用queryKind、waiting_for_query和空query-complete；模型不能为其他角色扩权，不将审计数据传QA，未增加其他管理员操作或迁移。

BA-07.4增加仅OPERATOR/ADMIN的CREATE_APPLICATION_EXPORT/REGENERATE_APPLICATION_EXPORT，共享业务确认与回执节点，表单节点为export_form（input lane）。Java保留日期、TA、原导出ID、任务结果及文件，QA只收select/finish的actionId，不接收或输出文件；任务受理与实际文件生成完成分别由基金端记录。原purchase及只读/自选协议保留，无新迁移。

下一维护切片加入staff的PUBLISH_NAV/REGISTER_MONEY_INCOME，共用maintenance_form；普通未发布净值与全新货币收益登记分别由Java原服务处理，已发布/used净值修订、重清、旧收益更正不扩权。QA只分类、暂停和接收opaque actionId回执，不接收产品/日期/数字或执行结果；Java负责锁内重检快照，旧分支及029状态协议保留。

已确认的五类业务完成回调复用异步一句总结：程序仅从已校验检查点kind保存businessKind枚举，不新增Java回执字段，不向模型发送业务数据。输出严格按受理/发布/登记事实白名单，导出只称任务受理；重放和恢复沿原at-most-once规则，旧自选三事实总结及只读查询协议保留。

CQ仅新增ADMIN的CREATE_NAV_REVISION/PREVIEW_RECLEARING，共用reclearing_form和既有确认/回执。正式执行/提交重清/跳确认不在允许集，不能降为候选或预演；修订ID、候选值、原因及逐户影响不传QA。程序事实总结白名单扩至这两类，仅称候选保存/预演生成，绝不称资产或净值已调整，无新迁移。

最后结算两动作仅ADMIN：APPROVE_CARD_CHANGE审批已有待审申请，RESTORE_CARD_RECEIPTS只恢复单卡收款能力。共用settlement_form/确认/回执，仍只收actionId；新申请、付款到账/重试或批量请求不能降级，姓名/卡账户/理由仅在Java。总结白名单仅申请已核准/卡已恢复收款能力，无迁移。

产品/费率新增staff的CREATE_FUND_DRAFT、UPDATE_FUND_RULES、REPLACE_FEE_TIERS，共用product_form。新建固定草稿，普通规则只针对既有产品，费率整档替换不重算历史；终止清盘/批量/直接开放/绕确认不能降级。所有字段与费率留Java，只opaqueactionId/outcome及程序意图枚举摘要，无新迁移。

运营新增staff的ADD_TRADING_CALENDAR_DAY/START_TRADE_CONFIRMATION，共用operations_form。前者只补未来缺失单日/open留Java；后者同源固定CONFIRM（到期订单/转换/分红/对账），不PAY/ALL/重清，不是界面按钮或单订单请求。仅actionId回调和受理/补录枚举摘要，任务结果与日期/开放标志不上传QA，保持无迁移。

BA-07.6账户/现金只INVESTOR本账号：OPEN_SIM_ACCOUNT/COMPLETE_RISK_ASSESSMENT/BIND_SIM_CARD共investor_account_form，TOP_UP_SIM_FUNDS/WITHDRAW_SIM_FUNDS用sim_cash_form。答案/银行/姓名/金额仅Java，拒真实金融、代客授信转账、敏感卡码、代填评级与混合绕确认；QA仅opaqueactionId和模拟/完成事实总结，无迁移。

本人普通赎回/撤单新增REDEEM_FUND/CANCEL_TRADE_ORDER，共investor_trade_form，仅INVESTOR。单账户、待确认普通申赎、无组子单；参数和真实结果留Java，拒已确认撤销/跨卡组/直接付款/收益保证/代客，区分业务撤单与助手取消，总结仅申请受理/订单撤销，无迁移。

本人权益/定投新增SUBSCRIBE_FUND_OFFERING、CONVERT_FUND_HOLDING、SET_DIVIDEND_PREFERENCE（investor_benefits_form）及CREATE_SIP_PLAN、UPDATE_SIP_PLAN、SET_SIP_STATUS（sip_form），均仅INVESTOR。两个真实input节点沿waiting_for_form、原业务确认/回执，仍仅opaque actionId/outcome，无新迁移。认购仅募集申请；转换限同一账户支持组合、不要求同TA；偏好仅Cash/Reinvest；定投限未来参数及本人支持状态，允许终止本人计划但不恢复已终止计划，不运行后台SIP/PAY/ALL或即时扣款。全部参数/ID/金额/偏好/执行结果留Java，QA持久化kind与阶段，提供商问题脱敏计划ID/期次/金额；程序事实摘要只说受理/保存/计划创建或更新，不称募集成立、退款、分红派发、扣款或到账。

`FUND_ASSISTANT_SERVICE_KEY`和`FUND_ASSISTANT_KB_ID`未配置或为空时集成禁用，不改变原QA用户路由。每基金用户的技术身份/会话隔离，生成复用原chat全局槽、compute队列及既有台式机认证；原节点token和协议不变，不为接入默认注册新节点或加载第二模型。服务端内部连接由运维核定，秘密不下发浏览器、不提交Git。

## 026 模型状态与等待反馈补充

GET /api/v1/model/status 要求有效登录并返回no-store，响应为
`{state,available,provider,model_id}`。state为ready/busy/offline。queued按30秒内活动节点或有效运行租约判断，按精确模型隔离；非queued状态只表示现有provider配置，不做额外网络探测或付费调用。接口不返回worker、任务身份或正文。

普通问答的queued调用在入队时检查节点离线，排队后节点失联时返回安全错误MODEL_OFFLINE，已受理请求仍按原规则保存失败消息与配额；运行任务继续使用原租约和期限。基金助手复用相同节点状态规则，现有DeepSeek指南路线保持其独立可用性判断。

新前端在POST /conversations/{id}/messages/stream中携带查询参数progress=true，以申请meta后的progress事件。
`{stage}`只含preparing、rewriting、retrieving、queued、generating或validating之一，不包含模型原文、资料或身份数据。未申请进度的旧客户端仍使用原meta/delta/citations/done/error序列。正文在引用及权限复核完成后展示，不按token伪造实时输出。

失败消息继续持久化error_code，前端仅将已知代码映射到安全中文说明；未知旧错误使用通用提示。重试由本人在bot会话主动发起，原问题必须来自当前已加载历史，使用新请求UUID，不自动重放。

### 028 知识搜索与实时计算日志

`GET /api/v1/knowledge-search?q=...&page=1&page_size=20` 需要登录。所有空格分隔关键词均须在同一条库、FAQ 或文档命中，不区分拉丁字母大小写，`%` 和 `_` 作为普通字符。只查询可读且已启用的库、已索引的当前 FAQ 和文档当前生效版本，返回命中类别、所属库、标题、原文摘要及分页。搜索不调用模型。

问答流仅在新浏览器带 `compute_trace=true` 时订阅自己的运行日志。支持此能力的台式机在领取请求添加 `X-QA-Compute-Trace: 1`，收到 `job.trace=true` 后才上报。`POST /internal/compute/{job_id}/trace` 接收 `lease_token` 与单个 `trace`。结果提交允许带最多两条结尾 `trace`。所有入口仍验机器凭据、任务归属、租约及现场授权。日志不写入任务、消息表或后台日志库。

SSE `compute_trace` 仅包含 `{stage,elapsed_ms,chunks,characters}`。阶段固定为 `claimed|requesting|first_chunk|decoding|completed|submitting`；毫秒、非空片段数和字符数分别限制于 120000、8192 和 32768。生成过程中至多约每 200ms 送一次解码统计。遥测只展示实际状态和统计，不中断或延长原模型执行，引用复核前不输出模型正文。服务器按本轮短时缓存转送，浏览器最多保留最近 40 条。未订阅的客户端和旧台式机不变更原交易数据。
