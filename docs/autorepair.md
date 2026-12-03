# 用量小组件自愈系统（Autorepair）设计与运维手册

## 1. 架构总览

自愈系统采用「**零消耗前置巡检 + 按需唤醒 Agent + 独立只读审查 + 确定性门禁 + Watchdog 兜底**」的闭环架构：

1. **每小时 0 消耗巡检（Precheck）**：
   Orca `automations` 每小时执行一次 `--orca-precheck` 命令（Orca 约定：退出码 `0` 继续唤醒 Agent，非零则跳过本次运行）：
   ```bash
   python3 -m autorepair.health --orca-precheck --retry-failed --repo-root /ABS/PATH/TO/claude-usage-widget
   ```
   健康、关闭开关或已熔断（`needs_attention`）时均退出 `1`，不消耗任何模型额度，并更新 `.autorepair/heartbeat.json`；仅当检测到已启用供应商复测仍失败时，发送「已触发自动修复」飞书通知并退出 `0` 唤醒修复 Agent。
2. **故障唤醒修复 Agent**：
   修复 Agent（默认 `antigravity` + `gemini-4-neon-low` + `effort=low`）依据 `autorepair_prompts/repair_prompt.md` 在隔离 worktree 中排查本机凭据入口、定位根因、修改白名单 fetcher 文件并补充单元测试。
3. **独立只读审查**：
   修复完成后，由独立的只读审查 Agent 依据 `autorepair_prompts/review_prompt.md` 核查 diff，确认无越界修改、无密钥泄漏且测试覆盖根因。
4. **确定性门禁与发布流水线（`autorepair.publish`）**：
   运行 `python3 -m autorepair.publish` 统一执行四重门禁（diff 白名单 / 密钥扫描 / 全量单测 / 真机实测）、提交分支并创建 PR、等待 GitHub `tests` CI 绿灯。
5. **CI 绿灯后合并与主库刷新**：
   若 `.autorepair/config.json` 中 `"auto_merge": true`，脚本自动 squash merge PR、拉取主库并执行 `force_refresh.sh` 刷新本地 SwiftBar，随后发送飞书成功/失败通知；若刷新失败则自动回滚主库至上一稳定提交并发送飞书告警。
6. **Watchdog 独立兜底**：
   macOS `launchd` 每小时运行 `autorepair_watchdog.py`，检查 `.autorepair/heartbeat.json` 是否超过 90 分钟（`5400` 秒）未更新。若巡检本身停摆，立即发送一次飞书告警卡片，恢复后发送一次恢复卡片。

---

## 2. 四重合并门禁清单与渐进开启建议

自动合并前必须同时满足以下四重门禁：

1. **白名单与 diff 范围门禁**：`autorepair.gates` 校验所有修改仅落在故障供应商对应的白名单文件与新增单测内，未触碰核心渲染、已有测试断言或敏感文件。
2. **本地全量测试门禁**：`python3 -m unittest discover -s tests -v` 全部通过。
3. **独立只读审查门禁**：只读审查 Agent 输出 `"approved": true`。
4. **GitHub CI 门禁**：PR 上的 `tests` 检查全部绿灯。

### `auto_merge` 渐进开启建议

- **初期观察期（推荐先设 `auto_merge: false`）**：
  在 `config/autorepair.json` 中保持 `"auto_merge": false`。自愈流程完成修复、审查与门禁后停在 PR 阶段，由人工快速确认 diff 并合并，积累 2~3 次成功闭环后再考虑开启。
- **稳定运行期（可设 `auto_merge: true`）**：
  确认白名单、门禁与飞书通知均稳定可靠后，可将 `"auto_merge": true`，实现全自动合并与主库刷新。

---

## 3. 快速部署命令

### 3.1 创建 Orca 定时巡检任务

将 `/ABS/PATH/TO/claude-usage-widget` 替换为本机仓库绝对路径后执行：

```bash
orca automations create \
  --name "claude-usage-autorepair" \
  --repo "path:/ABS/PATH/TO/claude-usage-widget" \
  --trigger hourly \
  --precheck "python3 -m autorepair.health --orca-precheck --retry-failed --repo-root /ABS/PATH/TO/claude-usage-widget" \
  --precheck-timeout 90 \
  --provider antigravity \
  --extra-agent-args="--model gemini-4-neon-low --effort low" \
  --prompt "你是 claude-usage-widget 的自动修复 Agent。请先完整阅读 autorepair_prompts/repair_prompt.md 并严格按其中协议执行排查、修复、独立只读审查与 python3 -m autorepair.publish 发布流程。" \
  --enabled
```

### 3.2 安装 macOS `launchd` Watchdog

1. 复制模板并替换其中的 `/ABS/PATH/TO/claude-usage-widget` 为本机仓库绝对路径：
   ```bash
   cp com.claude-usage.autorepair-watchdog.plist.example \
      ~/Library/LaunchAgents/com.claude-usage.autorepair-watchdog.plist
   ```
2. 加载并启动定时任务：
   ```bash
   launchctl unload ~/Library/LaunchAgents/com.claude-usage.autorepair-watchdog.plist 2>/dev/null || true
   launchctl load ~/Library/LaunchAgents/com.claude-usage.autorepair-watchdog.plist
   ```
3. 验证是否已加载：
   ```bash
   launchctl list | grep claude-usage.autorepair-watchdog
   ```

---

## 4. `needs_attention` 人工介入后的恢复步骤

当修复 Agent 判定 `unfixable`、门禁失败或达到重试上限时，对应供应商会被标记为 `needs_attention`（暂停自动修复，避免死循环刷屏）。

人工处理完成后（例如已在官方客户端重新登录、更新了本地配置或手动合并了修复），按以下步骤恢复自愈：

1. **验证本地抓取已恢复正常**：
   ```bash
   python3 -m autorepair.health --precheck
   ```
2. **清除 `needs_attention` 状态**（或通过重置对应供应商状态后重跑健康检查）：
   检查 `.autorepair/` 下的状态文件，移除对应供应商的 `needs_attention` 标记，或执行带 `--retry-failed` 的巡检以重新纳入监控：
   ```bash
   python3 -m autorepair.health --precheck --retry-failed
   ```
3. **确认 Watchdog 心跳正常**：
   ```bash
   python3 autorepair_watchdog.py --dry-run
   ```
