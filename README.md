# BlogStudio

轻量、中文、自托管的 Markdown 博客工作台。为采用 Astro / Firefly、内容与主题分离的 Git 博客设计，也适合使用相同文章目录结构的静态博客。

不需要运行 Node.js 构建服务，不需要 ChatGPT、第三方 AI API 或外部数据库。前端和 Python API 在同一个 Docker 容器中运行。

## 界面截图

以下截图来自实际运行的 BlogStudio 开源版本，使用独立 Git 示例仓库和已公开的博客文章；未接入正式仓库，也未包含真实管理凭据。

### 工作台

![工作台：查看文章数量、待处理更改、Git 状态与发布流程](docs/screenshots/dashboard.webp)

### 文章管理

![文章管理：真实封面、分类、搜索、编辑与 Markdown 下载](docs/screenshots/articles.webp)

### 新建文章

![新建文章：填写元数据、Markdown 正文、封面及实时预览](docs/screenshots/new-article.webp)

### Markdown 编辑

![Markdown 编辑器：正文编辑、封面替换与内容预览](docs/screenshots/editor.webp)

### Git 更改

![Git 更改：按文件检查真实 Diff](docs/screenshots/git-diff.webp)

### 发布中心

![发布中心：提交、推送、拉取与定时同步](docs/screenshots/publish.webp)

## 功能

- 工作台集中显示文章、Git 未提交更改、待推送提交、最近提交与同步结果。
- 新建文章：标题、目录名、分类、日期、简介、标签、草稿标记、Markdown 正文和可选封面。
- 文章列表下载已保存的完整 Markdown；编辑页下载当前内容（含未保存修改及 frontmatter），保留文件扩展名，不含图片文件，不改变 Git 状态。
- 编辑 Markdown，浏览本地封面缩略图、替换封面，提供 16:9 和 2:1 预览。
- Firefly 风格的轻量 Markdown 预览、修改前后对比、Git Diff。
- 按文件检查更改、撤销、提交和推送，真实写入操作需确认。
- 手动拉取、立即同步一次、定时自动同步（5 分钟至 24 小时）；仅干净且无本地领先提交的工作区可快进更新。
- 单管理员登录、网页内修改密码、隔离的临时文件清理。

## 结构

浏览器 → HTTPS 反向代理 → BlogStudio 容器 → 本地内容 Git 仓库 → 远程 Git 仓库 → 原有博客构建/部署链路

工作台不接管博客主题，不会自动执行构建或推送。Git push 成功与博客部署成功是两件事。

## Docker Compose 部署

要求：Linux/NAS（如飞牛 FNOS）、Docker Compose、Git、OpenSSH、已初始化且可读写的内容仓库；可用的 HTTPS 反向代理。此程序只应用于你信任的专用仓库，不要将不受信任的 Git 仓库、配置或其他宿主机目录挂载进去。

```bash
git clone https://github.com/hy4962/BlogStudio.git
cd BlogStudio
mkdir -p data/{repository,ssh,secrets,temp}
cp .env.example .env
chmod 700 data/ssh data/secrets data/temp
```

1. 用专用 SSH 密钥授权你的**内容仓库**，例如 GitHub 仓库的可写 Deploy Key：

   ```bash
   ssh-keygen -t ed25519 -f data/ssh/id_ed25519 -N '' -C "blogstudio-deploy"
   chmod 600 data/ssh/id_ed25519
   cat data/ssh/id_ed25519.pub
   ```

   把公钥添加到你的 Git 托管服务并授权写入。将经过独立验证的 Git 服务 SSH 主机公钥保存到 `data/ssh/known_hosts`；不要关闭主机密钥校验。根据 Git 服务提供的真实地址执行：

   ```bash
   GIT_SSH_COMMAND="ssh -i $PWD/data/ssh/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=$PWD/data/ssh/known_hosts -o StrictHostKeyChecking=yes" \
     git clone git@github.com:YOUR-ACCOUNT/YOUR-CONTENT-REPO.git data/repository
   git -C data/repository config user.name "BlogStudio"
   git -C data/repository config user.email "YOUR-GIT-EMAIL"
   git -C data/repository status -sb
   ```

2. 设置初始管理员密码（至少 8 字符；公网部署建议使用随机长密码）。不要把密码写入 Compose 或提交到 Git：

   ```bash
   umask 077
   read -rsp 'Initial administrator password: ' BLOG_PASSWORD; echo
   printf '%s\n' "$BLOG_PASSWORD" > data/secrets/admin-password.txt
   unset BLOG_PASSWORD
   chmod 600 data/secrets/admin-password.txt
   ```

   首次启动时明文初始密码会自动替换为加盐 PBKDF2-SHA256 验证记录。之后可以在网页修改密码。

3. 编辑 `.env`，设置 `BLOG_PUBLIC_ORIGIN` 为实际 HTTPS 域名（如 `https://admin.example.com`，不要包含子路径），设置 `BLOG_RUN_UID` 和 `BLOG_RUN_GID` 为宿主机数据目录所有者的非 root UID/GID。默认 1000:1000，依实际环境调整。确保这些目录和 SSH 文件由指定用户读取，且 repository、secrets、temp 可写。不要使用 777 权限。

4. 启动并检查：

   ```bash
   docker compose up -d
   docker compose ps
   docker compose logs --tail=50
   ```

5. HTTPS 反代至 `http://127.0.0.1:18779`（同一宿主机）。另一个局域网主机的反向代理需要将 `BLOG_BIND_ADDRESS` 改为 NAS 的局域网地址并配置防火墙只允许可信反代访问。保留 Host 和 Origin 请求头，代理不得去掉安全 Cookie 属性；建议上传请求体限制至少 14 MiB，反代超时至少 100 秒。直接访问未加密 HTTP 无法完成登录。

### 数据目录

| 路径 | 用途 |
|---|---|
| data/repository | 独立的内容仓库，含 .git 和 posts |
| data/ssh | 只读 SSH 私钥及已验证的 known_hosts |
| data/secrets | 管理员密码验证记录 |
| data/temp | 专用临时目录 |
| app | 前后端程序，只读挂载 |

例如在飞牛 NAS 上，把整个项目放到 Docker 专用数据目录，再通过 Compose 部署即可。升级前备份 data 并处理 Git 状态。删除容器不会删除绑定挂载的数据。

## 内容约定

默认内容仓库根目录包含 `posts/`，新文章创建于 `posts/<分类目录>/<文章目录>/index.md`。分类来自已有一级目录（字母、数字、连字符、下划线），不存在时请先在仓库建立对应目录。已有 Markdown 及本地图片可直接浏览。新文章目录名不得与已存在的路径冲突。

```yaml
---
title: "一篇新文章"
published: 2026-01-01
description: "文章简介"
tags: ["Git", "博客"]
category: "博客"
image: "./cover.webp"
draft: false
---
```

Markdown / MDX 最大 2 MiB，封面 PNG/JPEG/WebP/GIF/AVIF 最大 8 MiB。仅支持仓库内本地图片；预览为轻量实现，并非完整 Astro/MDX 编译器，复杂组件、数学公式、主题插件等以真实站点为准。

## 安全边界

- 单管理员设计，HTTPS、同源 API、安全 Cookie、登录限速、一次性且绑定会话与仓库状态的确认凭据。
- 定时同步默认关闭。仅执行 fetch + fast-forward，不自动 stash、强推、解决冲突或提交。
- 建议仅通过 VPN/可信内网反代访问；公网必须启用 HTTPS、强密码和适当的访问控制。
- 专用仓库必须可信；Git 的本地配置、过滤器和远端均由管理员控制。避免其他进程并发修改同一工作树，操作前检查 Git 状态。
- 清理仅作用于专用临时目录内匹配名称的文件；不要将别的应用数据映射到该目录。
- 不应提交 .env、data、密码、SSH 私钥、私人文章或部署配置。

## 开发与测试

```bash
python3 -m unittest discover -s tests -v
node --check app/web/app.js
node tests/test_download.js
```

本项目使用 Python 标准库、原生 HTML / CSS / JavaScript 和 Git。MIT License。
