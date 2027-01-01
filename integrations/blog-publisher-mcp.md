# Knowledge Next Blog Publisher MCP

Blog Publisher 的实现维护在 [Knowledge Next 仓库](https://github.com/xalc/knowledge-next/tree/master/packages/blog-publisher)。本工具箱只记录接入方式，不复制服务源码或运行凭据。

## 安装

需要 Node.js 20 或更新版本，以及本机可访问的 Knowledge Next 仓库。从仓库源码全局安装 MCP：

```bash
npm install --global /path/to/knowledge-next/packages/blog-publisher
```

安装后会提供 `blog-publisher-mcp` 命令。将站点地址放在本机环境中，并通过本机密钥管理器配置 `AI_POST_TOKEN`。不要把令牌写入仓库：

```bash
export AI_POST_URL='https://your-blog.example'
```

## WorkBuddy / CodeBuddy

在工具箱仓库根目录运行以下命令，将 MCP 注册到当前 CodeBuddy 用户配置。配置引用本机环境变量，不包含令牌值：

```bash
codebuddy mcp add-json --scope user blog-publisher '{"type":"stdio","command":"blog-publisher-mcp","args":[],"env":{"AI_POST_URL":"${AI_POST_URL}","AI_POST_TOKEN":"${AI_POST_TOKEN}"}}'
```

运行 `codebuddy mcp list` 检查注册状态，然后重启 CodeBuddy 会话。若 WorkBuddy 由受限 ACP 桥接器启动，桥接器还必须显式向新会话传入 `blog-publisher` MCP。单独注册 CodeBuddy 用户级配置不保证它会进入桥接器创建的 WorkBuddy 任务。

## 权限与审核

- `list_posts` 和 `get_post` 可以读取令牌绑定作者的文章；存在草稿时，详情读取会优先返回草稿。
- `publish_post` 和 `update_post` 只创建或修改待审核草稿。它们不会让文章立即公开。
- 只有作者在站点后台预览并确认后，正式文章才会更新或发布。MCP 没有发布、上下架或删除文章的权限。
- 正文草稿受作者权限保护。图片沿用站点公开 Blob 存储，上传后图片 URL 可以被公开访问。
- 令牌可读取并修改绑定作者的草稿，应只交给可信的本机 Agent 宿主。不要把令牌、作者邮箱、真实本机路径或私密文章内容提交到本仓库。

显式预检可用 `blog publish ./post.md --dry-run`。正式提交会先自动预检，成功后返回后台审核链接、草稿 ID 和版本时间。更新草稿时保留返回的 `draftId` 与 `updatedAt`，发生版本冲突后先读取和比较，不要自动重试。
