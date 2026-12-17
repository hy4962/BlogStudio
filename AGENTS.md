# BlogStudio — Agent 操作说明

- 程序入口 app/start.py：检查挂载并降低进程权限；app/bridge.py：Git、认证、安全校验和 HTTP API；app/web/：中文前端。
- compose.yaml 与 .env.example 为通用部署模板。实际 data 和 .env 不属于源码，不要读取或公开密码、SSH 私钥、私有 Markdown 和真实部署地址。
- 修改前先阅读 README.md 与相关源码，运行 tests 和 JS 语法检查。先在隔离测试仓库验证，不直接拿生产工作树做测试。
- 所有真实写入、撤销、提交、推送、清理和设置定时同步都通过用户明确确认；API 使用 /api/prepare 与 /api/execute、单次短期票据和状态快照，禁止绕过。
- Git commit 仅包含用户选中的内容路径；禁止 git reset --hard、强制推送、未经同意清理、自动解决冲突。定时拉取必须保持仅快进且脏工作区时跳过。
- 不要把主题仓库、宿主机根目录、Docker socket 或其他应用挂载给服务。保持 HTTPS 同源、非 root 运行与受限内容路径。
- 前端中文、简洁、无渐变；16:9 / 2:1 封面预览。预览不等同完整 Astro 构建。
- 用户的博客发布流程独立于本程序。推送成功后如需确认上线，应检查现有部署平台。
- 文章下载：文章管理列表的「下载」读取仓库中已保存的完整 Markdown（含 frontmatter）；文章编辑页的「下载 Markdown」导出当前编辑内容，包括未保存修改。下载保留原 Markdown 扩展名（.md/.markdown/.mdx），不包含图片二进制文件，也不写入仓库、不提交、不推送，不需要写操作确认。
