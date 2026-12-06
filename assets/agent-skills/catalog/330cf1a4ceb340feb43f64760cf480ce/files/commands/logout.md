# `platform-cli logout` — 退出登录

清除本机上由 [`platform-cli login`](./login.md) 写入的凭据：删除 `PLATFORM_CONFIG_DIR`（默认 `~/.platform`）下的 `credentials.json`，并清除当前进程中的内存凭据快照。

## 子命令

无子命令，仅 flags。

用法骨架：`platform-cli logout [flags]`

**位置参数**：无。

**选项**：

- `--help` — 打印帮助。

**输出**：stdout 为 JSON，含 `credentialsPath`、`loggedOut: true`。若凭据文件本不存在，仍会按「已登出」处理，返回同结构 JSON，退出码为 0。

## 示例

```bash
# case 1: 退出登录（默认凭据目录 ~/.platform）
platform-cli logout

# case 2: 针对自定义凭据目录退出登录
PLATFORM_CONFIG_DIR="$HOME/.platform-dev" platform-cli logout
```


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。