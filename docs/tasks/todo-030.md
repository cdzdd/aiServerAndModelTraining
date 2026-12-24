# todo-030 助手回答直接展示引文

状态 in_review。2026 年 12 月 24 日。分支 `codex/todo-030-answer-prefix`，业务 [PR 54](https://github.com/cdzdd/aiServerAndModelTraining/pull/54) 基于 PR 53 的手机端版本。实现 `a8e863c`，浏览器精确断言 `72afb68`。

## 范围与验收

新回答按原顺序显示证据文字和引用编号，保留分段与来源详情。历史只在权限、版本和引文复核通过后，精确比对助手消息是否符合完整旧模板，再按现行格式呈现。无授权时仍隐藏，避免全局字符串替换影响用户、客服、来源原文或带额外说明的消息。无需改库、回填或重新索引。已查看其他入口，前端及管理员读取同一消息投影。

## 验证

- Windows、PowerShell 7、隔离 PostgreSQL/pgvector、冻结依赖。先在引用测试复现两处失败，历史测试复现一处旧模板失败。修复后 `uv run --directory backend --frozen pytest tests/chat/test_history.py tests/rag/test_citations.py -q` 共 57 项通过，Ruff 通过。
- 独立审查未发现阻塞问题。采纳审查建议，聊天、历史和管理反馈的浏览器断言改为 exact 匹配。完整检查开始后、执行前端用例前追加了这些测试断言，运行时代码未再变更。
- `node scripts/dev.mjs check` 返回 0。部署工具 9 项、后端 1288 项、评测 44 项、训练工具 287 项、前端 127 项、浏览器 21+4+1 项通过。两项训练测试按 Linux 保护机制和专用训练环境条件跳过。保留依赖弃用及打包体积提示。未将云端 CI 计为通过。
- 本 PR 沿用线上迭代的依赖分支，尚未进入业务 main。原正式站点仍为手机端版本，未执行本次生产升级。
