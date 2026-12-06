# `storyboard` — 分镜表节点

**覆盖**：建分镜节点、连上游「剧情 / script」、触发生成，以及用 `-u` 直接维护 `rows` / `title` / `viewMode`。字段语义以 [`../../node-types/storyboard.md`](../../node-types/storyboard.md) 为准；与 [`script`](./script.md) 共用 `rows` 结构。

**前置条件**：同 [../README.md 的通用前置条件](../README.md#通用前置条件)；画布上已有节点「上游剧情」（`script` 或 `text` 节点均可）。

```bash
# 1) 建节点 + 设置生成参数
platform-cli node "分镜1" -t storyboard --prompt "按镜头列点描述" \
  --set "model=GVLM 3.1"

# 2) 连上游并触发生成
platform-cli node "分镜1" --left 上游剧情 --run

# 3) 只改表元数据（-u 走 data 顶层）
platform-cli node "分镜1" -u title="第一幕" -u viewMode=table
platform-cli node "分镜1" -u rows='[{"shotNumber":1,"plotDescription":"开场：雨夜街道"}]'
```


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。