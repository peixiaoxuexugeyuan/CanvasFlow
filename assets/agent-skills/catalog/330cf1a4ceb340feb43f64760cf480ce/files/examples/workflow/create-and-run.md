# 工作流：上传资源 → 建文本节点 → 连边 → 触发生成

**覆盖**：多步组合（分三条命令写清楚每一步）。展示 `platform-cli upload` / `platform-cli node` 默认用法的基本组合。

**前置条件**（附加于 [README.md 的通用前置条件](../README.md#通用前置条件) 之上）：

- 本地有一张参考图 `./refs/scene.png`。

```bash
# 1) 上传一张图片为资源节点（挂在画布上）
platform-cli upload "参考图" -t image --resource ./refs/scene.png

# 2) 新建一个文本节点并写好提示词与模型
platform-cli node "剧情" -t text --prompt "根据参考图写一段分镜旁白" --set "model=GVLM 3.1"

# 3) 把「参考图」连到「剧情」左侧——两种等价写法
platform-cli node "剧情" --left 参考图          # 方法 A：按显示名
platform-cli node "参考图" | platform-cli node "剧情"  # 方法 B：stdin 串联上游 nodeKey

# 4) 节点已存在、无改参时，仅触发一次生成
platform-cli node "剧情" --run
```

把这 4 步压成一条命令的写法见 [all-in-one.md](./all-in-one.md)。


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。