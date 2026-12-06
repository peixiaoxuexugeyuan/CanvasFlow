# `video` — 视频节点（以 Seedance 2.0 `star-video2` 为例）

**覆盖**：混合模式（图+文 → 视频）建节点、挂两张参考图、触发生成、改封面。字段语义以 [`../../node-types/video.md`](../../node-types/video.md) 为准。

**前置条件**：同 [../README.md 的通用前置条件](../README.md#通用前置条件)；本地有 `./refs/a.png` 和 `./refs/b.png`。

```bash
# 1) 先把参考图作为 image 资源节点挂上来
platform-cli upload "参考图1" -t image --resource ./refs/a.png
platform-cli upload "参考图2" -t image --resource ./refs/b.png

# 2) 建一个视频节点（mixed2video 需要至少 1 张参考图）
platform-cli node "镜头A" -t video --prompt "无人机掠过海面" \
  --set "model=Seedance 2.0" \
  --set modeType=mixed2video \
  --set count=1 \
  --set ratio=16:9 \
  --set resolution=720p \
  --set duration=5 \
  --set enableSound=on \
  --set search_enabled=1 \
  --left 参考图1 --left 参考图2 \
  --run

# 3) 仅改封面缩略图（不影响生成）
platform-cli node "镜头A" -u poster='https://.../cover.jpg'
```

关键点：

- `modeType` 决定 **`modeType.items`** 上限（参考图数量）；越界会在 CLI 校验期直接拒绝。
- 生成新结果后会追加到 `data.results`；改封面请走 `-u poster=…`，不要用 `-s`。


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。