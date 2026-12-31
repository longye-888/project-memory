# Project Memory

**1.12.5** 开发预览，按项目现状精简启动提示，改口时提醒保留仍有效的依据，并修复 Windows 切换 Python 后无法识别原工作树的问题。尚未发布，请勿重新绑定原项目。

**1.12.4** · [下载插件](https://github.com/longye-888/project-memory/releases/tag/1.12.4) · [安装](#安装) · [使用指南](docs/usage.md) · [GPLv3](LICENSE)

**换个 Codex 会话，说「继续」，接着上次的工作往下做。**

Project Memory 在你的 Git 项目里保存简短的本地交接记录。Codex 接手时可以回到代码、测试和文档，核对目标、进度、未决项和下一步。无需额外的模型或记忆服务器。

## 一次交接是什么样的

**周五，你告诉 Codex**

> 定时器的单板测试通过了，双板还没测。先别操作硬件，下次从检查测试记录开始。

**周一，在同一个项目目录里新开会话**

> 继续。

**Codex 核对交接和测试记录后，可能这样回复**

> 上次在验证定时器。单板测试日志显示通过，双板还没测。我会先检查日志里有没有漏掉的边界情况，不操作硬件。

如果只找到了测试代码，却没有运行记录，Codex 应该告诉你「上次记的是通过，结果还没核实」。你也可以随时更正分工或限制，无需手动整理每段对话。

## 安装

需要支持 `codex plugin` 的 Codex CLI、Git 和 Python 3.10 或更高版本。已在 Windows 上验证。其他平台可参考 [Bash 安装说明](docs/troubleshooting.md#bash-安装)，尚未实机验证。

1. 从[发布页](https://github.com/longye-888/project-memory/releases/tag/1.12.4)下载 `Project-Memory-1.12.4-GPLv3.zip` 和 `SHA256SUMS.txt`，[核对校验值](docs/troubleshooting.md#核对下载文件)后解压到固定位置。已有旧版请先看[迁移说明](docs/troubleshooting.md#升级与回退)。
2. 选一种安装方式。同一份 Codex 配置只启用一个入口。

**多个项目或长期维护**　推荐[按项目固定版本](docs/lifecycle.md#首次安装)。一次安装后，新项目使用本机推荐的正式版，已有项目保留原版。每个 Git 工作树可单独升级和回退。已装 1.12.3 固定入口可[直接添加新功能](docs/lifecycle.md#已有固定入口)。

**所有项目跟随同一版本**　在解压后含 `README.md` 和 `plugin` 的目录打开 PowerShell，运行下面两条命令。第一条末尾的 `.` 代表当前目录。保留这个目录。此方式不提供项目级固定与回退。

```powershell
codex plugin marketplace add .
codex plugin add project-memory@project-memory-local
```

如需自动提醒，请在 Codex 的 **Hooks** 设置中核对对应的 `SessionStart` 命令和来源，自行决定是否信任。安装插件和选择版本都不会自动授权维护项目。

## 第一次使用

回到要维护的 Git 项目，新开 Codex 会话，告诉它。

> 给这个项目启用长期记忆。

确认项目和维护范围，例如「确认，只维护本地记忆，不修改项目文档」。已[登记初始化技能](docs/lifecycle.md#新项目一次确认)的工作环境会自动选好版本。安装不会自动启用所有项目，同一工作树也不用每次重新启用。

完成一项任务后，试一次交接。

> 把这次做完的事、还没定的事和下一步留给下次，附上依据。

确认保存成功后，在同一目录、同一分支新开会话，说「继续」。如果有多项工作，直接点名哪一项。

## 权限与数据

交接以明文保存在项目的 `.project-memory/` 目录，不随普通 Git 克隆同步。插件脚本不主动上传数据或自动提交。进入会话的内容受 Codex 的数据设置约束。请勿保存密钥或敏感原文。

是否记录和何时查阅由当前智能体判断，可能遗漏。重要决定请核对原件。修改项目文档需要另行确认范围。

## 按需查阅

- [使用指南](docs/usage.md) · 接手多项任务、修订决定、暂停或结束工作
- [按项目固定版本](docs/lifecycle.md) · 兼容性、升级和安全回退
- [权限与数据](docs/privacy.md) · 存了什么、谁能读、怎样清除
- [常见问题](docs/troubleshooting.md) · 没有自动提醒、安装报错、升级和卸载
- [技术参考](docs/reference.md) · 命令、限制与兼容性
- [设计说明](DESIGN.md) · 工作原理与版本规则

## 技术交流

如果你在使用中遇到问题，或想交流 Skill 开发经验，欢迎用微信扫码加我好友。

<img src="docs/wechat.jpg" alt="微信好友二维码" width="280">

## 贡献与许可

欢迎[提交问题](https://github.com/longye-888/project-memory/issues)，请用不含真实项目数据的最小示例。提交改动前请看[贡献与验证](docs/reference.md#贡献与验证)。

Copyright (C) 2026 Project Memory contributors

本项目采用 [GNU GPL 第 3 版](LICENSE)（仅此版本，`GPL-3.0-only`），不提供任何担保。
