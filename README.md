<p align="center">
  <img src="assets/icon.svg" width="96" height="96" alt="QQ 聊天媒体清理器图标">
</p>
<h1 align="center">QQ 聊天媒体清理器</h1>
<p align="center">按月查看 Windows QQ 聊天媒体的磁盘占用，预览后批量或逐项清理</p>
<p align="center">
  <a href="https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases/latest"><img src="https://img.shields.io/github/v/release/RepentStar/QQ-Group-Images-Cleaner" alt="最新版本"></a>
  <a href="https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases"><img src="https://img.shields.io/github/downloads/RepentStar/QQ-Group-Images-Cleaner/total.svg" alt="下载量"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="MIT 许可证"></a>
</p>
<p align="center">
  <a href="https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases/latest"><strong>下载 Windows 版</strong></a> ·
  <a href="#下载与上手">使用方法</a> ·
  <a href="#从源码运行">从源码运行</a>
</p>

支持 NTQQ 群聊、私聊中的图片、视频及缩略图，也支持旧版 QQ 群聊图片缓存。界面提供中英双语，可切换浅色和深色主题，也可跟随系统

## 下载与上手

从最新发布页下载 `QQ-Group-Images-Cleaner.exe`，双击运行。[查看最新发布](https://github.com/RepentStar/QQ-Group-Images-Cleaner/releases/latest)

> [!WARNING]
> 清理前请备份重要媒体并退出 QQ。文件将永久删除，相关聊天记录中的图片查看和视频播放会受影响

1. **选目录。** 点击“自动选择”并输入 QQ 号，发现多个来源时会优先加载旧版 Group2；只有 NTQQ 来源时加载第一项。底部状态栏会显示自动选择结果。也可手动选择 QQ 数据目录，通过“比较来源”核对账号和完整路径，再从下拉框切换来源
2. **扫描占用。** 勾选图片或视频，点击“扫描文件”，查看各月的文件数和占用空间。切换目录、数据源或类别后，请重新扫描
3. **预览文件。** 双击年份展开月份，再双击月份打开媒体浏览器。右键条目可打开文件、打开所在目录或删除。视频由系统默认播放器打开
4. **确认删除。** 右键月份可删除当月文件。底部的年月选择器可删除所选月份及之前的文件。确认前请核对账号、路径、媒体类型、文件数、总大小和预览样本

## 清理范围与时间规则

| 数据源           | 扫描目录（相对于账号目录）                   |
| ---------------- | -------------------------------------------- |
| NTQQ 图片        | `nt_qq\nt_data\Pic\YYYY-MM\Ori` 和 `Thumb`   |
| NTQQ 视频        | `nt_qq\nt_data\Video\YYYY-MM\Ori` 和 `Thumb` |
| 旧版 QQ 群聊图片 | `Image\Group2`                               |

- 自动查找覆盖 Windows 文档目录、公共文档中 `UserDataInfo.ini` 指定的位置，以及当前选定位置
- 手动选择支持数据根目录、账号目录，以及表中各级子目录。直接选择某个类别、月份、`Ori` 或 `Thumb` 时，扫描限定在该范围内
- 统计和删除均按**文件修改月份**（`st_mtime`）归类。原文件、缩略图和视频封面分别计数，各自归入对应的修改月份
- 扫描跳过临时目录、下载中间文件、未知类型、符号链接和 Windows junction/reparse 路径。普通文件（`File`）、数据库、语音和个人表情等其他类别会保留
- 视频预览使用已有的关联封面。缺少封面或解码失败时，显示文件信息
- 程序在确认前固定删除清单，执行前再次检查路径和文件状态。发生变化或删除失败的文件会保留

> 清理后媒体能否再次下载，取决于 QQ 的下载能力和服务端文件有效期

## 从源码运行

需要 Python 3.7+ 和 uv。[uv 安装说明](https://docs.astral.sh/uv/getting-started/installation/)

```powershell
git clone https://github.com/RepentStar/QQ-Group-Images-Cleaner.git
cd QQ-Group-Images-Cleaner
uv sync
uv run qq_group_images_cleaner.py
```

`uv sync` 会创建虚拟环境并安装 Pillow、ttkbootstrap 等依赖。[依赖定义](pyproject.toml) · [锁定版本](uv.lock)

### 构建 Windows EXE

在仓库根目录用 PowerShell 打包，使用与发布流程相同的 Python 3.9，生成 `dist/QQ-Group-Images-Cleaner.exe`

```powershell
uv sync --locked --group build --python 3.9
uv run pyinstaller --noconfirm --onefile --windowed `
  --name "QQ-Group-Images-Cleaner" --version-file version.txt `
  --icon assets/icon.ico --add-data "assets/icon.png;assets" `
  qq_group_images_cleaner.py
```

## 反馈与贡献

反馈问题时，请附上工具版本、Windows 和 QQ 版本、操作步骤及报错信息。[提交 Issue](https://github.com/RepentStar/QQ-Group-Images-Cleaner/issues) · [提交 Pull Request](https://github.com/RepentStar/QQ-Group-Images-Cleaner/pulls)

## 来源与许可

原项目由 Jianhao Li 创建，RepentStar fork 后继续维护。感谢原作者和贡献者。[原项目](https://github.com/steven-jianhao-li/QQ-Group-Images-Cleaner)

本项目沿用 MIT 许可证，保留原作者版权声明。[查看许可证](LICENSE)
