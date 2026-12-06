# 管道：`group` 与 `node` 的嵌套

**覆盖**：用 `platform-cli group create` + `platform-cli group use` 绑好 `groupNodeKey`；然后在组内串 `platform-cli node create`，用管道把多个上游节点挂进下游，并用 `platform-cli group … --run` 整组触发。

**前置条件**：同 [examples/README.md 的通用前置条件](../README.md#通用前置条件)；已 `platform-cli project use <项目UUID>`。

## 建组 + 绑定

```bash
set -euo pipefail

# case A: 建组 → 绑定当前目录到该组（省去后续 -g）
platform-cli group create 首集分镜
platform-cli group use 首集分镜
```

要点：

- `platform-cli group create` 的 stdout 接到管道时吐 NDJSON（含 `newNodeKey`）；不接管道时为普通 JSON。
- `platform-cli group use <组>` 需要传**分组名 / id**（无 stdin / `-r` 形式），把对应 `groupNodeKey` 写入当前目录 `.platform/project.json`。
- 绑定后，后续 `platform-cli node` 未显式传 `-g` / `-p` 时**默认落在该组内**。
- 解除绑定：`platform-cli group unuse`。完整 `group` 子命令见 [../../commands/group.md](../../commands/group.md)。

## 组内用管道批量建节点

绑定分组后，直接在组内串管道，一次把「大纲 → 资产板 → 汇总」这种链路建完：

```bash
platform-cli group create 首集分镜
platform-cli group use 首集分镜

(
  platform-cli node create "大纲" -t text \
    --prompt "12 集网剧 bible：双主角、主线副线、视觉关键词。" \
    --set "model=GVLM 3.1" --set count=1 &&
  platform-cli node create "角-三视图" -t image \
    --prompt "女主三视图 T-pose：正/侧/背，灰蓝套裙。" \
    --set "model=LibNano Pro" --set ratio=16:9 --set quality=2K &&
  platform-cli node create "角-服饰" -t image \
    --prompt "灰蓝风衣+衬衫+直筒西裤+帆布鞋，布料厚度单独标注。" \
    --set "model=LibNano Pro" --set ratio=16:9 --set quality=2K
) | platform-cli node create "角-汇总" -t image \
    --prompt "角色资产蒙太奇：拼合三视图/服饰，附比例尺与色条。" \
    --set "model=LibNano Pro" --set modeType=image2image --set ratio=16:9 --set quality=2K
```

要点：

- 所有 `platform-cli node create` 都**不写 `-g`**：既然已 `group use`，默认就在 `首集分镜` 组内。
- `(a && b && c) | d` 把三个上游的 NDJSON 一并喂给 `角-汇总`，等价于 `d --left a --left b --left c`。
- 想**临时跳出当前组**（只绑项目、不进组），一次命令加 `-g ""` 或换用 `-p <projectUuid>` 不要 `-g`；也可以 `platform-cli group unuse` 后再跑。

## 用 `--node` 把已有节点显式挂进组 + 整组触发

如果节点在建的时候没落进当前组（例如是别的脚本先建的），用 `group <组名> --node` 一次性收编；批量建好后再 `--run` 整组触发：

```bash
# case A: 把已有的 3 个镜头节点挂进分组
platform-cli group 首集分镜 --node 镜头A --node 镜头B --node 镜头C

# case B: 查看组里当前有哪些子节点（默认子命令、无 --node 即查询）
platform-cli group 首集分镜

# case C: 整组触发生成（组内所有子节点各跑一次）
platform-cli group 首集分镜 --run
```

## 管道里混用 `node` 与 `group`

可以在管道里把「组内某几个节点」与「新建节点」混着喂给下一个下游——常见于剧集终剪：先在组里挨个建好分镜视频，再把它们和一条音频一起汇进 `video-clip` 终剪节点。

```bash
# 前置：画布上已有 "镜-01"/"镜-02"/"镜-03" 三个视频节点、"首集分镜" 是当前组
{
  platform-cli node "镜-01"
  platform-cli node "镜-02"
  platform-cli node "镜-03"
  platform-cli node create "BGM" -t audio \
    --prompt "轻弦乐+单音钢琴，为终剪铺底，不进副歌。" \
    --set "model=Mureka V8" --set scene=Music --set instrumental=1
} | platform-cli node create "终剪" -t video-clip \
    --prompt "硬切对齐镜 01/02/03；BGM duck 在口播位；尾 0.5s 淡出。" \
    >/dev/null
```

要点：

- `{ …; …; } | 下游` 与 `( … && … ) | 下游` 的区别：**`{}` 不要求前面那条成功再执行下一条**——适合"都是已存在节点的查询"（只读场景失败概率低）；涉及 `create` 这种有副作用的写操作时**用 `&&`**。
- `终剪` 的 `>/dev/null` 把它自己的 NDJSON 丢掉，因为没有后续下游再消费它了。
- 上面这段是「组内素材 + 新建节点一起汇入终剪」的典型骨架，可按需替换节点名 / 提示词。


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。