# 安装、排障与停用

[返回首页](../README.md) · [新安装](../README.md#安装) · [新会话没有提醒](#新会话没有提醒) · [升级与回退](#升级与回退) · [停用与卸载](#停用与卸载)

## 核对下载文件

从[同一发布页](https://github.com/longye-888/project-memory/releases/latest)下载带版本号的 ZIP 和 `SHA256SUMS.txt`。在下载目录打开 PowerShell，比较以下两个命令显示的 SHA-256 值，大小写可以忽略。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath '.\Project-Memory-1.12.5-GPLv3.zip').Hash
Get-Content -LiteralPath '.\SHA256SUMS.txt'
```

如果不同，请停止安装，核对下载来源和文件名。GitHub 自动生成的 Source code 包与发布附件是不同的压缩文件。

解压到固定目录。多项目用户按[固定入口说明](lifecycle.md#首次安装)操作。以下安装和定制解释器的命令适用于单版本方式。单版本安装命令在含 `README.md`、`plugin/` 和 `.agents/` 的目录运行。不要把项目资料放进 `plugin/`，额外文件可能被一起复制。不要使用会随开发分支切换的工作目录。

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

新项目不会自行启用。如果已经[登记初始化技能](lifecycle.md#新项目一次确认)，新开会话说「给这个项目启用长期记忆」。只对已启用的工作树检查自动提醒。

先在目标仓库里问 Codex。

> 用 project-memory 诊断当前仓库为什么没自动触发，先别改设置。

1. 确认打开的是实际 Git 项目或其子目录。插件不会在父目录里挑一个子仓库。
2. 检查当前 Codex 配置是否启用插件、是否信任该来源的 `SessionStart`。更新后可能需要重新审核。未信任时可以直接说「用 project-memory 接续」。
3. 确认当前工作树已启用、分支正确，且上次确实保存过交接。没有待办时可能不会出现提醒。
4. 如果仍有疑问，用下面的诊断区分「已安装」「能读到记录」和「本次真的使用了记录」。

### 手动诊断

固定入口先在目标工作树使用 `pm.py status` 取得交接脚本的绝对路径，将 `$scripts` 设为这个脚本所在目录，不要直接调用版本库的内部脚本。下面用单版本安装举例，请换成实际路径。下列命令按需逐条执行。若有停查或禁阅要求，先看本地状态，勿直接试读或核对原件。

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

固定入口用 `doctor.py --build` 查看本工作树引擎的逐文件摘要，用 `pm.py status` 检查入口和发行包。单版本方式的 `doctor.py --build` 可另指定副本，按 LF 换行规范化计算。两种算法不直接比较。

## 保存失败或无法继续

| 情况 | 处理 |
| --- | --- |
| 多条工作线、缺证或现场改变 | 看 `status` 和原件。只处理本次工作线。工作区变化后须复核旧进度。任务本身是否暂停另看明确决定和交接标记 |
| 多人同时保存 | 旧版本会被拒绝。重读最新内容、核对差异并合并意图，不能只换版本号重试 |
| 写入中断留下 `write.lock` | 确认没有写入进程，检查上次保存完整性，再由负责人处理遗留锁 |
| 临时停用及撤权 | 在目标项目运行 `handoff.py disable`，历史保留。旧版仅索引项目可关闭钩子或移除手工入口 |
| 迁移到另一工作树 | 不直接复制授权。重新评估与确认，按代码版本核查可共享原件 |

## 升级与回退

**从单版本切到固定入口**　先暂停相关写入，记录原安装来源、已启用的范围、交接数量、文件校验值和岗位允许的命令。保护好获准的备份。不要拷贝凭据或旧钩子信任配置。

1. 保留旧的安装源、旧发布 ZIP 和摘要。在 Codex 中停用单版本插件 `project-memory@project-memory-local`，再按[固定入口安装](lifecycle.md#首次安装)登记 `project-memory@project-memory-stable`。如果不支持停用，可以先用 `codex plugin remove project-memory@project-memory-local` 卸载程序，保留原市场以备恢复。
2. 在各项目依次核验。需要回退时，先固定旧版，再升级到新版本。旧包或数据不支持试读，就停止切换并保留现场。先前停用的项目不能因迁移被启用。
3. 对硬编码脚本路径的岗位，由对应负责人核对 `pm.py status` 给出的固定入口和内容摘要，按原参数范围调整精确路径。核查启动提醒、可恢复与需复核的交接、禁止写入和项目记录摘要，完成后再恢复工作。
4. 如果入口本身无法工作，停用固定入口，确认旧程序能读取最新数据后再恢复原安装和精确权限。记录不兼容时保留现状，改用经验证的兼容版本。不要用旧备份覆盖新数据。

**已使用固定入口**　Windows 更换 Python 后，若原工作树突然显示「未固定」，先停止写入，不要重新初始化。核对原配置和工作树，按[已有固定入口](lifecycle.md#已有固定入口)检查是否需要迁移入口。若发现两套绑定，请保留两份现场，由负责人核对。

入口已兼容时，只想让新项目用推荐版，可导入新引擎并登记初始化技能。只对要换版的工作树做[升级或回退](lifecycle.md#升级与回退)，保持其他项目不变。

**继续使用单版本**　先暂停共用同一配置的项目写入。保留旧安装源，移除旧插件。仅在市场未被其他插件共用时移除原市场，按新来源安装并重新核对权限和关键交接。所有项目将一起换版。

**早期试用版**　RC20 可能拒绝带更正说明的口述暂停。升级不会找回被拒的内容。若曾遇到这类失败，先核对用户的最后决定，再核对本地状态。已明确暂停的工作可以只登记暂停，不重写原进度。收到了新材料也不会自动解封。撤销只影响对应的工作，其他事项仍须单独查证。

当前版本可能写入格式 9。回退前先停用，确认目标版本可以读取当前数据。不要手改格式号、用旧客户端写入或恢复含已遗忘内容的备份。详见[兼容性](reference.md#兼容性)。

## 停用与卸载

只想在某个项目里停用，可以对 Codex 说「停用本项目的 project-memory，保留已有交接」。也可在目标仓库用上文设置好的脚本路径执行停用命令。

```powershell
python -B -X utf8 "$scripts/handoff.py" disable
```

固定入口请使用 `codex plugin remove project-memory@project-memory-stable`，确认不再需要对应市场后再运行 `codex plugin marketplace remove project-memory-stable`。卸载不会清除工作树的记录或配置目录中的版本选择。

若使用过 `pm.py setup`，初始化技能独立于固定入口。彻底卸载时先核对当前 Codex 配置下的 `skills/project-memory-init/SKILL.md`，仅移除自己登记且不再使用的技能，保留项目记忆和其他配置。

单版本方式卸载前可先停用相关项目。下面的命令只移除当前 Codex 配置中的插件，保留项目记录。

```text
codex plugin remove project-memory@project-memory-local
```

仅当这个本地市场不再供其他插件使用时，再移除市场。

```text
codex plugin marketplace remove project-memory-local
```
