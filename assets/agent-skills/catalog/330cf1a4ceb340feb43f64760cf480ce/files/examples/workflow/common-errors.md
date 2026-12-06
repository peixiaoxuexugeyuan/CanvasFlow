# 工作流：常见错误对照

**覆盖**：几个最容易踩的失败形态，**左错右对**。错误在 stderr 输出，退出码非 0；成功写法在 stdout 返回 NDJSON。

**前置条件**：同 [README.md 的通用前置条件](../README.md#通用前置条件)。

```bash
# case 1: 试图用 -u 写 data.params —— 被拒绝
platform-cli node "剧情" -u params.prompt="走起"                # ❌ 非法：params 属于生成参数
platform-cli node "剧情" --set prompt="走起"                    # ✅ 用 --set

# case 2: 试图用 -u 改节点类型 —— 被拒绝
platform-cli node "剧情" -u type=image                          # ❌ data.type 不可通过 CLI 变更
# 如需换类型，删除重建：platform-cli node delete "剧情" && platform-cli node create …

# case 3: 同一命令同时写 --left 与 --left-add —— 被拒绝
platform-cli node "剧情" --left A --left-add B                  # ❌ 模式冲突
platform-cli node "剧情" --left A --left B                      # ✅ 整体对齐
platform-cli node "剧情" --left-add B                           # ✅ 仅追加

# case 4: --set 写到不属于当前节点类型 schema 的键 —— 被拒绝（校验期）
platform-cli node "剧情" --set ratio=16:9                       # ❌ text 没有 ratio
# 查该类型接受哪些键：platform-cli model search --type text

# case 5: 未登录或凭据过期
platform-cli node list                                          # ❌ 401 / AUTH_*
platform-cli login web --open                                   # ✅ 重新登录

# case 6: 未绑定项目又没给 -p
platform-cli node list                                          # ❌ PROJECT_NOT_BOUND
platform-cli project use <项目UUID>                             # ✅ 绑定后再跑
platform-cli -p <项目UUID> node list                           # ✅ 或临时覆盖
```


> 外部工具用法：示例中的 `platform-cli` 代表来源平台安装的可执行文件。请用它的完整路径，或在当前 shell 为其设置同名别名。`PLATFORM_*` 为该工具的环境变量占位符，用官方命令原名的大写前缀加相同后缀；示例中的 `.platform` 目录同理使用工具实际配置目录。