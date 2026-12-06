# `text` — 文本节点

**覆盖**：建节点 / 改生成参数 / 回写内容 / 改显示名。字段语义与取值范围以 [`../../node-types/text.md`](../../node-types/text.md) 为准。

**前置条件**：同 [../README.md 的通用前置条件](../README.md#通用前置条件)。

```bash
# 1) 建节点 + 设置提示词 / 模型 / 条数
platform-cli node "旁白" -t text --prompt "写一段自嘲的独白" \
  --set "model=GVLM 3.1" \
  --set count=1

# 2) 把生成结果回写到节点自身内容（不会触发模型重跑；走 -u）
platform-cli node "旁白" -u content='["你好世界","第二段"]'

# 3) 改展示名（展示名永远走 --name，不要用 -u 改名）
platform-cli node "旁白" --name "主角独白"
```


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。