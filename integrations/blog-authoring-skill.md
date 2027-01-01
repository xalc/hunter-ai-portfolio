# Blog Publisher Skill 接入指南

`skills/blog-publisher/` 是本工具箱维护的 Knowledge Next 博客创作 Skill，包含主指令、写作参考、文章模板及 Codex 界面描述。博客 MCP/CLI 与服务端实现在 [Knowledge Next Blog Publisher](https://github.com/xalc/knowledge-next/tree/master/packages/blog-publisher)。Skill 的唯一维护目录是本仓库 `skills/blog-publisher/`；更新时从本仓库重新安装完整目录。

## 获取 Skill

从工具箱仓库获取当前版本：

```bash
git clone https://github.com/xalc/hunter-ai-portfolio.git
cd hunter-ai-portfolio
```

已有本地 checkout 时更新到仓库的目标版本，再安装或刷新完整 `skills/blog-publisher/` 目录。不要修改已安装副本作为新的维护来源；将改进提交回本仓库。

## Codex

从本仓库安装 Codex 插件，或将完整 `skills/blog-publisher/` 目录复制到用户的 Codex skills 目录（通常为 `~/.codex/skills/`）。两种方式选择一种即可，避免重复注册。首次手动安装可运行：

```bash
mkdir -p ~/.codex/skills
cp -R skills/blog-publisher ~/.codex/skills/
```

新建会话后调用 `$blog-publisher`。更新已有副本时，用当前版本的完整目录替换它。

## WorkBuddy

将完整 `skills/blog-publisher/` 目录安装到当前 WorkBuddy Agent 使用的 Skill 目录，保留其中的 `references/` 和 `templates/`。WorkBuddy 桌面端的用户 Skill 目录通常为 `~/.workbuddy/skills/`；具体目录以宿主配置为准。首次手动安装可运行：

```bash
mkdir -p ~/.workbuddy/skills
cp -R skills/blog-publisher ~/.workbuddy/skills/
```

更新已有副本时，用当前版本的完整目录替换它。重新载入 Skill 或新建会话后，要求 WorkBuddy 使用 `blog-publisher` 写作和提交草稿。

## 配置 MCP

Skill 需要可用的 Blog Publisher MCP 或 CLI。安装最新支持 `draft-v1` 的版本，并设置 `AI_POST_URL` 为站点根地址、`AI_POST_TOKEN` 为站点签发的令牌。建议通过宿主密钥设施注入。各宿主的 MCP 配置示例见 [Blog Publisher MCP 接入指南](blog-publisher-mcp.md)，接口协议见 [上游指南](https://github.com/xalc/knowledge-next/blob/master/docs/ai-post.md)。

若 WorkBuddy 从受限桥接器创建会话，需要确保该会话实际接入 `blog-publisher` MCP；仅安装 Skill 或注册其他宿主的 MCP 不保证工具可用。用 `list_posts` 验证连接。令牌、真实站点地址和个人内容均留在本机或对应的密钥管理设施。

## 使用

例如在 Agent 中说：

> 使用 blog-publisher，把这次技术讨论整理成一篇博客技术随笔，生成封面并提交待审核草稿。

Skill 会准备 Markdown 和封面、预检并保存草稿，再回读确认。作者在站点后台审核发布。需要更新旧文章时，指定文章标题或 slug 及修改范围；添加封面等元数据变更无需替换正文。
