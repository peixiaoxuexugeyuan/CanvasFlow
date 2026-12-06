# 工作流：建分组 → 绑定若干子节点 → 整组执行

**覆盖**：`platform-cli group create` / `platform-cli group use` / `platform-cli group <group> --node …` / `platform-cli group <group> --run` 的组合。普通分组语义见 [../../commands/group.md](../../commands/group.md)。

**前置条件**：同 [README.md 的通用前置条件](../README.md#通用前置条件)；画布已有节点「镜头 A」「镜头 B」「镜头 C」。

```bash
# 1) 建普通分组，再把工作目录绑定到它（省去后续 -g）
platform-cli group create 首集分镜
platform-cli group use 首集分镜

# 2) 把 3 个子节点绑到该分组（也可以创建节点时用 -g 直接落入）
platform-cli group 首集分镜 --node 镜头A --node 镜头B --node 镜头C

# 3) 查看分组内子节点（默认子命令、无 --node 即查询）
platform-cli group 首集分镜

# 4) 整组触发生成
platform-cli group 首集分镜 --run
```

关键点：

- `platform-cli group use <组>` 需要传**分组名 / id**（没有 stdin / `-r` 形式）；它把对应 `groupNodeKey` 写入 `.platform/project.json`。
- 绑定到分组后，后续 `platform-cli node`（未显式 `-g` / `-p`）默认限定在该分组内。
- 清除分组绑定：`platform-cli group unuse`；清除项目绑定：`platform-cli project unuse`。


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。