# 安装、排障与停用

[返回首页](../README.md) · [新安装](../README.md#安装) · [新会话没有提醒](#新会话没有提醒) · [升级与回退](#升级与回退) · [停用与卸载](#停用与卸载)

## 核对下载文件

从[同一发布页](https://github.com/longye-888/project-memory/releases/tag/1.12.2)下载带版本号的 ZIP 和 `SHA256SUMS.txt`。在下载目录打开 PowerShell，比较以下两个命令显示的 SHA-256 值，大小写可以忽略。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath '.\Project-Memory-1.12.2-GPLv3.zip').Hash
Get-Content -LiteralPath '.\SHA256SUMS.txt'
```

如果不同，请停止安装，核对下载来源和文件名。GitHub 自动生成的 Source code 包与发布附件是不同的压缩文件。

解压到固定目录。安装命令在含 `README.md`、`plugin/` 和 `.agents/` 的目录运行。不要把项目资料放进 `plugin/`，额外文件可能被一起复制。不要使用会随开发分支切换的工作目录。

### 本地路径被当成 Git 地址

用完整路径添加市场时，如果路径含 `#`，某些环境会报 `--ref is only supported for git marketplace sources`。先进入解压后的插件根目录，再按[安装步骤](../README.md#安装)用 `.` 指定当前目录。

## Bash 安装

其他平台尚未实机验证。确认具备支持 `codex plugin` 的 Codex CLI、Git 和 Python 3.10+。启动钩子在 Windows 调用 `python`，在其他系统调用 `python3`。已有同名市场时先查明来源，避免覆盖其他安装。

```bash
codex plugin marketplace add .
codex plugin add project-memory@project-memory-local
```

安装后请保留解压目录，按[首页说明](../README.md#第一次使用)回到要维护的项目。若希望自动提醒，先在宿主中查看并按需信任 `SessionStart`。

## Windows 打开商店或调用了错误的 Python

如果默认命令会打开商店或者指向了不同环境，用确认过的 Python 启动下列脚本。它在 Git 工作树外新建一份本机市场副本，固定钩子的解释器路径。先预览，确认后再生成。

```powershell
$python = 'D:\Tools\Python\python.exe'
$market = Join-Path $env:LOCALAPPDATA 'ProjectMemorySource'
& $python -I -B -X utf8 .\prepare.py $market
& $python -I -B -X utf8 .\prepare.py $market --approved 计划编号
```

上面的路径和计划编号是示例。用你核对过的解释器路径，先运行不带 `--approved` 的预览，再将输出的编号代入下一条。目标目录须在 Git 工作树外且尚不存在。生成后在同一个 PowerShell 窗口安装。

```powershell
Set-Location -LiteralPath $market
codex plugin marketplace add .
codex plugin add project-memory@project-memory-local
```

本机副本含绝对路径，不要分发。脚本不会改 PATH、自动安装或替你信任钩子。后续运行诊断脚本时选同一解释器。换电脑、移动解释器或升级时重新生成副本。

## 新会话没有提醒

先在目标仓库里问 Codex。

> 用 project-memory 诊断当前仓库为什么没自动触发，先别改设置。

1. 确认打开的是实际 Git 项目或其子目录。插件不会在父目录里挑一个子仓库。
2. 检查当前 Codex 配置是否启用插件、是否信任该来源的 `SessionStart`。更新后可能需要重新审核。未信任时可以直接说「用 project-memory 接续」。
3. 确认当前工作树已启用、分支正确，且上次确实保存过交接。没有待办时可能不会出现提醒。
4. 如果仍有疑问，用下面的诊断区分「已安装」「能读到记录」和「本次真的使用了记录」。

### 手动诊断

通常不必运行脚本。如果需要，在目标仓库里将 `$scripts` 换成实际安装副本或你已核对过的插件来源。下列命令按需逐条执行。若有停查或禁阅要求，先看本地状态，勿直接试读或核对原件。

```powershell
$scripts = 'C:\tools\project-memory\plugin\skills\project-memory\scripts'
python -B -X utf8 "$scripts/doctor.py"
python -B -X utf8 "$scripts/handoff.py" status
```

确认范围后，可分别试读交接、只读评估或核对允许查看的原件。

```powershell
python -B -X utf8 "$scripts/doctor.py" --probe-resume
python -B -X utf8 "$scripts/onboard.py" assess
python -B -X utf8 "$scripts/handoff.py" resume --evidence
```

`doctor.py` 查询本机 Codex CLI，不启动模型任务，也不代为信任钩子。桌面端和其他配置可能不同。宿主不提供清单时请到设置里核对。

| 怎样判断 | 能确认什么 |
| --- | --- |
| `doctor.py` 的 CLI 清单 | 当前 CLI 发现的插件市场标识、清单版本、技能和钩子是否启用及信任。不能据此认定发生过启动 |
| 启动解释器与本地预演 | 同一解释器能否实际启动、工作树是否匹配、诊断副本能否生成提醒。不同解释器或疑似应用别名只提示，不盲目运行 |
| 实际会话首轮 | 通过宿主事件看钩子运行，再确认提醒是否进入该次会话。空会话、钩子已结束均不足以推断已恢复 |
| `doctor.py --probe-resume` | 单独验证现在能否读回交接，默认不显示路径、原文、任务键或命令参数。多线可在选项后给一个键。试读不证明智能体自主接手 |
| 自主恢复 | 查看那一次实际的 resume 调用、退出结果、后续查证和最终答复。证据已变时停止沿用可能是正确行为 |

### 同版本却表现不同

不同安装源可能包含相同版本号。报问题时附上 `doctor.py` 的插件内容指纹。如果诊断脚本和当前 CLI 来自不同目录，先看各自的指纹。仅核对一份副本可运行 `doctor.py --build`，或在其后指定包含 `.codex-plugin` 的插件目录。此模式不打开工程、不启动 Codex，也不执行指定副本的代码。

指纹覆盖清单、技能说明、钩子配置与入口、技能目录中直接存放的 Python 脚本。按相对路径排序，统一 LF 换行后逐文件计算 SHA-256，再汇总。指定本机解释器会改变钩子配置，指纹也会变。内容相同不能证明宿主已加载、某次接手已查阅或发布已获批。

## 保存失败或无法继续

| 情况 | 处理 |
| --- | --- |
| 多条工作线、缺证或现场改变 | 看 `status` 和原件。只处理本次工作线。工作区变化后须复核旧进度。任务本身是否暂停另看明确决定和交接标记 |
| 多人同时保存 | 旧版本会被拒绝。重读最新内容、核对差异并合并意图，不能只换版本号重试 |
| 写入中断留下 `write.lock` | 确认没有写入进程，检查上次保存完整性，再由负责人处理遗留锁 |
| 临时停用及撤权 | 在目标项目运行 `handoff.py disable`，历史保留。旧版仅索引项目可关闭钩子或移除手工入口 |
| 迁移到另一工作树 | 不直接复制授权。重新评估与确认，按代码版本核查可共享原件 |

## 升级与回退

1. 暂停其他会写入同一工作树的会话。获准后备份整个 `.project-memory` 目录，核对现有安装源和版本。早期试用包使用过四位年份。
2. 先移除旧插件。若要更换市场来源，先确认它没有被其他插件共用，再按[卸载说明](#停用与卸载)移除旧市场。保留同一市场时无需重复添加。
3. 从核对过的来源安装新版本，复查钩子、项目状态及关键交接。同一工作树的写入端请统一升级。

**早期试用版**　RC20 可能拒绝带更正说明的口述暂停。升级不会找回被拒的内容。若曾遇到这类失败，先核对用户的最后决定，再核对本地状态。已明确暂停的工作可以只登记暂停，不重写原进度。收到了新材料也不会自动解封。撤销只影响对应的工作，其他事项仍须单独查证。

当前版本可能写入格式 9。回退前先停用，确认目标版本可以读取当前数据。不要手改格式号、用旧客户端写入或恢复含已遗忘内容的备份。详见[兼容性](reference.md#兼容性)。

## 停用与卸载

只想在某个项目里停用，可以对 Codex 说「停用本项目的 project-memory，保留已有交接」。也可在目标仓库用上文设置好的脚本路径执行停用命令。

```powershell
python -B -X utf8 "$scripts/handoff.py" disable
```

卸载前可先停用相关项目。下面的命令只移除当前 Codex 配置中的插件，保留项目记录。

```text
codex plugin remove project-memory@project-memory-local
```

仅当这个本地市场不再供其他插件使用时，再移除市场。

```text
codex plugin marketplace remove project-memory-local
```
