# QQ 聊天媒体清理器

[![最新版本](https://img.shields.io/github/v/release/RepentStar/QQ-Group-Images-Cleaner)](https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases/latest)
[![下载量](https://img.shields.io/github/downloads/RepentStar/QQ-Group-Images-Cleaner/total.svg)](https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases)
[![MIT License](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Windows QQ 本地聊天媒体清理工具，支持 NTQQ 群聊、私聊的图片、视频及缩略图，以及旧版 QQ 群聊图片缓存。通过图形界面按文件修改月份查看占用空间，预览后批量或逐项删除，支持中英双语

本项目由 [RepentStar](https://github.com/RepentStar/QQ-Group-Images-Cleaner) fork 后继续维护，基于 [Jianhao Li 的原项目](https://github.com/steven-jianhao-li/QQ-Group-Images-Cleaner)

## 下载与上手

适用于 Windows，前往 [Releases](https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases) 下载最新发布的 `.exe` 文件并运行

**清理前请备份重要媒体并退出 QQ。文件将永久删除，相关聊天记录中的图片查看和视频播放会受影响。**

1. 点击“自动选择”并输入 QQ 号，或手动选择 QQ 数据目录。发现多个数据源时，点击“比较来源”核对账号和完整路径，再在下拉框中选择
2. 勾选要清理的图片、视频类别，点击“扫描文件”，查看各月文件数和占用空间。切换目录、数据源或类别后，请重新扫描
3. 双击年份展开月份，双击月份打开媒体浏览器。右键媒体条目可打开文件、打开所在目录或删除；视频使用系统默认播放器打开
4. 右键月份可删除该月文件；底部年月选择器用于删除所选月份及之前的文件。核对确认窗口中的账号、路径、媒体类型、文件数、总大小与预览样本后执行删除

## 清理范围与时间规则

| 数据源           | 扫描目录（相对于账号目录）                   |
| ---------------- | -------------------------------------------- |
| NTQQ 图片        | `nt_qq\nt_data\Pic\YYYY-MM\Ori` 和 `Thumb`   |
| NTQQ 视频        | `nt_qq\nt_data\Video\YYYY-MM\Ori` 和 `Thumb` |
| 旧版 QQ 群聊图片 | `Image\Group2`                               |

- 自动查找覆盖 Windows 文档目录、公共文档中 `UserDataInfo.ini` 指定的位置，以及当前选定位置
- 手动选择支持数据根目录、账号目录，以及表中各级子目录。直接选择某个类别、月份、`Ori` 或 `Thumb` 时，扫描限定在该范围内
- 统计和删除均按**文件修改月份**（`st_mtime`）归类。原文件、缩略图和视频封面分别计数，各自归入对应的修改月份
- 扫描跳过临时目录、下载中间文件、未知类型及符号链接、Windows junction/reparse 路径；保留普通文件（`File`）、数据库、语音和个人表情等其他类别
- 视频预览使用已有的关联封面；缺少封面或解码失败时显示文件信息
- 删除清单在确认前固定，执行前再次检查路径和文件状态；发生变化或删除失败的文件继续保留

> 清理后媒体能否再次下载，取决于 QQ 的下载能力和服务端文件有效期

## 从源码运行

需要 Python 3.7+ 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。克隆仓库后运行：

```powershell
git clone https://github.com/RepentStar/QQ-Group-Images-Cleaner.git
cd QQ-Group-Images-Cleaner
uv sync
uv run qq_group_images_cleaner.py
```

`uv sync` 会创建虚拟环境并安装 Pillow、ttkbootstrap 等依赖。依赖定义见 [pyproject.toml](pyproject.toml)，锁定版本见 [uv.lock](uv.lock)

发布打包时额外安装 PyInstaller 构建组：`uv sync --group build`。普通源码运行只需执行 `uv sync`

## 反馈与贡献

欢迎通过本仓库的 [Issues](https://github.com/RepentStar/QQ-Group-Images-Cleaner/issues) 反馈问题，或提交 [Pull Request](https://github.com/RepentStar/QQ-Group-Images-Cleaner/pulls)。反馈时请附上工具版本、Windows / QQ 版本、操作步骤及报错信息

## 来源与许可

原作者：Jianhao Li（[steven-jianhao-li](https://github.com/steven-jianhao-li/QQ-Group-Images-Cleaner)）。感谢原作者与贡献者的工作

本项目沿用 [MIT 许可证](LICENSE)，保留原作者版权声明
