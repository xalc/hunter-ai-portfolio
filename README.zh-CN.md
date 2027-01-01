# Hunter AI Portfolio

[English](README.md)

这是 Hunter 的可公开复用、跨 Agent AI 工具作品集，包含多个 Skills、只读
Tailnet MCP 和 Hermes 多身份路由插件。真实机器清单、服务地址、SSH 密钥和
Token 均保留在本地，不进入 Git。

## 工具目录

- `blog-publisher`：技术博客创作、封面配图、草稿预检和提交，由作者审核发布。

- `tailnet-inventory`：查询 Tailscale 机器、服务、端口和流量。
- `teslamate-query`：只读查询车辆、行程、充电和电池数据。
- `teslamate-cost-recording`：匹配充电账单并走宿主审批。
- `teslamate-toll-recording`：匹配高速票据与一段或多段行程。
- `tesla2story-trip-capture`：自然记录旅途素材并整理故事简报。
- `mcp/tailnet-ai-manager`：只读 Tailnet 资产盘点 MCP。
- `mcp/oci-cost-mcp`：只读 OCI 费用查询和 Always Free 容量检查 MCP。
- `integrations/blog-publisher-mcp.md`：Knowledge Next Blog Publisher MCP 接入与审核说明。
- `plugins/hermes/profile-identity-routing`：共享入口下的隔离身份路由。

TeslaMate MCP 保持[独立仓库与版本](integrations/teslamate-mcp.md)，本工具集只保存
Skill 和接入说明，避免复制两份服务源码。

仓库根目录同时是 Codex 插件；其他 Agent 也可以直接复制 `skills/` 中的标准
`SKILL.md` 目录。Blog Publisher 的安装方式见[博客创作 Skill 接入指南](integrations/blog-authoring-skill.md)。所有 MCP 与插件都必须从样例配置开始部署，真实配置不得提交。

许可证：MIT。
