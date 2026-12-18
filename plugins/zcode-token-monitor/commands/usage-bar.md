---
description: 安装/卸载/检查输入框下方的 token 实时悬浮条（后台自动挂载，不改动 ZCode.app）
argument-hint: "[install|remove|check]"
---

管理 token 悬浮状态条（聊天输入框下方的实时速率监控栏）。

**不要走「修改 app.asar 注入」的旧方式**：被改动过的 ZCode 在 macOS 上会被 Gatekeeper 判成「已损坏」而打不开，且旧版安装器的回滚重打包无法保证逐字节还原。不要运行 `patch_asar.py install`，也不要重新安装旧的自动修复代理。现在使用后台自动挂载（macOS LaunchAgent `ai.tokmon.attach`），不改动 ZCode 的任何文件。

用 Bash 工具执行（把 `<插件根目录>` 换成当前插件实际安装路径，即包含 `.zcode-plugin/plugin.json` 的目录；已同步过运行时后也可直接用 `~/.zcode/token-monitor/watch.py`）：

- 安装/更新：`python3 "<插件根目录>/watch.py" install`（自动把运行时同步到 `~/.zcode/token-monitor/` 并安装 LaunchAgent）
- 卸载：`python3 ~/.zcode/token-monitor/watch.py uninstall`
- 检查：`python3 ~/.zcode/token-monitor/watch.py status && tail -30 ~/.zcode/token-monitor/watch.log`

$ARGUMENTS 为空时默认 check。规则：
1. 原理：ZCode 每次启动后，后台服务 watch.py 在几秒内让主进程临时开启调试接口（仅 127.0.0.1:9229，macOS 通过 SIGUSR1），用 attach.py 把 inject-main.cjs 挂进主进程、补报当前会话，随后立即关闭调试接口。ZCode.app 原封不动，官方升级后也照常生效。
2. 已经在运行的 ZCode 想立刻挂上（macOS）：`kill -USR1 <ZCode 主进程 pid> && python3 ~/.zcode/token-monitor/attach.py`，无需重启。
3. 卸载只是停掉后台服务，不影响正在运行的 ZCode。
4. 运行时文件在 `~/.zcode/token-monitor/`（`agent.py`/`overlay.js`/`inject-main.cjs`/`config.py`/`remote.py`/`attach.py`/`watch.py`），`install` 会自动同步。
5. 排障：`watch.py status` 看 ZCode 进程是否 attached；`watch.log` 是每次挂载的结果；数据泵日志在 `inject.log`。

把命令输出原样转告用户。
