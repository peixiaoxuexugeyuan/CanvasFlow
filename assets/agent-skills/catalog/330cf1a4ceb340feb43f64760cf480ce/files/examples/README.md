# 常见案例（索引）

本目录下每个 `.md` 是**一个独立 case**，按**场景域**分三组子目录。每个 case 自带**前置条件说明 + 可直接执行的 fenced 代码块**。

## 通用前置条件

以下三条所有 case 默认满足，不在每个文件里重复：

1. 已完成登录（[`platform-cli login web` / `login phone`](../commands/login.md)）；独立凭据目录（`PLATFORM_CONFIG_DIR`）用法同见 [commands/login.md](../commands/login.md)。
2. 在**画布所在工作目录**执行过 [`platform-cli project use <画布UUID>`](../commands/project.md)；`platform-cli project list` 可查 UUID。未绑定时每条命令可显式加 `-p <UUID>`。画布归属的**项目（工作区）**操作见 [commands/workspace.md](../commands/workspace.md)。
3. 需要限定普通分组时执行 [`platform-cli group use <分组>`](../commands/group.md)；临时覆盖用 `-g/--group`。

语法速查：`-s`（`data.params`）vs `-u`（`data` 顶层）见 [../node-types/README.md](../node-types/README.md)；管道（NDJSON）与 stdout/stderr 规则见 [pipes/README.md](./pipes/README.md)。

## workflow/ — 工作流串联

| 场景                                    | 文件                                                         |
| --------------------------------------- | ------------------------------------------------------------ |
| 新建项目（工作区）→ 建画布 → 目录绑定   | [workflow/workspace-setup.md](./workflow/workspace-setup.md) |
| 上传资源 → 建文本节点 → 连边 → 触发生成 | [workflow/create-and-run.md](./workflow/create-and-run.md)   |
| 一条命令建节点 + 连上游 + 触发生成      | [workflow/all-in-one.md](./workflow/all-in-one.md)           |
| 修改已有节点的生成参数                  | [workflow/update-params.md](./workflow/update-params.md)     |
| 建分组 → 绑定若干子节点 → 整组执行      | [workflow/group-batch-run.md](./workflow/group-batch-run.md) |
| 只连线不改参（确保 / 增量 add / rm）    | [workflow/connect-only.md](./workflow/connect-only.md)       |
| 常见错误对照                            | [workflow/common-errors.md](./workflow/common-errors.md)     |

## node-types/ — 按节点类型

| 类型         | 文件                                                   |
| ------------ | ------------------------------------------------------ |
| `text`       | [node-types/text.md](./node-types/text.md)             |
| `image`      | [node-types/image.md](./node-types/image.md)           |
| `video`      | [node-types/video.md](./node-types/video.md)           |
| `audio`      | [node-types/audio.md](./node-types/audio.md)           |
| `script`     | [node-types/script.md](./node-types/script.md)         |
| `storyboard` | [node-types/storyboard.md](./node-types/storyboard.md) |
| `video-clip` | [node-types/video-clip.md](./node-types/video-clip.md) |

> 登录 / 退出 / 切换凭据目录等账号操作直接看 [commands/login.md](../commands/login.md)、[commands/logout.md](../commands/logout.md)，那里已带可复制示例，本目录不再单列。

## pipes/ — 管道与嵌套用法

| 场景                                                           | 文件                                                 |
| -------------------------------------------------------------- | ---------------------------------------------------- |
| NDJSON / stdout-stderr 概念 + 三 case 索引                     | [pipes/README.md](./pipes/README.md)                 |
| 普通嵌套 → 复杂 DAG（含旁路、`>/dev/null` 抑制、已有节点回放） | [pipes/nested-dag.md](./pipes/nested-dag.md)         |
| 中途报错的退出策略（`&&` / `pipefail` / 并行 `&` 反例 / 清理） | [pipes/error-handling.md](./pipes/error-handling.md) |
| `group` 与 `node` 的嵌套（建组绑定、组内串管道、终剪汇入）     | [pipes/group-and-node.md](./pipes/group-and-node.md) |


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。