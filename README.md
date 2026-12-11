# Juu Studio Canvas

Juu Studio Canvas 是运行在自己电脑上的设计画布。把原稿和生成图放进同一个项目，选定底稿与参考区域，再用本机已登录的 Codex 或 Antigravity 继续创作。图片、任务和对话保存在本机。

## 下载与安装

下面的下载链接始终指向最新正式版，可以直接下载。版本说明和旧版安装包见[发布页](https://github.com/Oran929/JUUS_canvas/releases)。

### Mac 安装与启动

下载安装包并解压，把 `Juu Studio Canvas.app` 拖入「应用程序」。覆盖旧版前先退出画布，再替换原应用。双击打开后，画布会在浏览器中启动。以后也可以按 ⌘ 空格，搜索「Juu Studio Canvas」打开。Apple 芯片和 Intel Mac 使用同一安装包，启动器要求 macOS 11 或更新版本。[下载 Mac 版](https://github.com/Oran929/JUUS_canvas/releases/latest/download/Juu-Studio-Canvas-macOS.zip)

Mac 安装包采用本地签名，尚未经过 Apple 公证。首次打开时若出现「无法验证开发者」提示，可先核对是否从本仓库的发布页下载，再参考 [Apple 的说明](https://support.apple.com/zh-cn/102445)。

### Windows 安装与启动

在 Windows x64 上，先关闭已运行的画布服务窗口，右键点击安装包，选择「全部解压」，再双击解压目录里的 `Install.cmd`。安装完成后，画布会在浏览器中启动。以后从开始菜单打开「Juu Studio Canvas」。使用期间保留服务窗口，关闭窗口即可退出。[下载 Windows 版](https://github.com/Oran929/JUUS_canvas/releases/latest/download/Juu-Studio-Canvas-Windows.zip)

## 第一次使用画布

1. 在本机安装并登录一个 AI 工具。使用 Codex CLI 时，在终端运行 `codex login` 登录自己的 ChatGPT 账号。使用 Antigravity CLI 时，运行 `agy` 并登录自己的 Google 账号。
2. 在画布中新建项目，导入底稿或参考图。打开 Agent 面板，选择已登录的工具，可以先讨论方向，再输入想生成或修改的画面。AI 请求使用该账号的额度。
3. 有形象卡时，展开左上角的「形象提示词」，粘贴提取的原文并保存。它会作为该项目后续出图的共同参考。
4. 查看生成图下方的提示词文字节点，可以选中一段文字或点「复制全文」。例如，选 B 作底稿，从 A 的提示词复制一句到 Agent 输入框再生成，新版本会接在 B 下，并显示本次出图的提示词。只有取得原文的图片才显示原文。
5. 要借用图片里的细节，先选底稿，再点「圈选参考」。在同一张图或不同图上连续拖框，参考会按顺序编号。可以逐处移除，或点某一处的「试摆」调整它在底稿上的位置和大小。点「完成圈选」后，在对话里按编号说明怎么用，例如「用参考 #1 的表情和参考 #2 的底座」，再点「直接出图」。
6. 要指定线条的走向，选好底稿后点工具栏的画笔（快捷键 P），直接在图上画。可以撤销上一笔，也可以清除这张底稿的手绘。在对话里说明笔迹的用途，例如「沿我画的线做一道浅槽，用参考 #1 的颜色」。发送后，可以在该轮对话里点「查看手绘」回看当时的底稿和笔迹。

要整理画布，按 V 切到选择工具，按住图片或图卡标题拖到想放的位置。提示词和连线会跟随图卡，松手后位置随项目保存。要删除项目，点左上角项目名旁的箭头，在对应项目行点「删除」并确认。项目会从画布列表移除，工程文件仍保留在本机。删掉最后一个项目后，画布会打开一个新的空白项目。

Gemini 生图每次最多接收 3 张图片。画布会优先使用带手绘的底稿。底稿和裁片超过 3 张时，画布会把裁片按原编号排在参考图里，你仍然用同一套编号说明修改要求。一次最多可排入 32 处，更多参考可分轮发送。

## 建模交接

选中图片，在底部工具栏或「版本记录」中打开「建模交接」。点图中部位可记问题或毫米尺寸，清单和图上标记共用一条记录。总宽、总深、总高用于核对视图比例。尚未定稿的版本也能试用，尺寸初始为「待核对」。

在「核对五视图」中选择方向和项目里的来源图，框紧产品轮廓，注明该面属于原图可见、推演或已核实。同一张整图可以框出多个方向。画布按标注换算比例，并列出缺少的尺寸或视图。点击「导出交接包」可保存含原图、尺寸与核对问题的离线 HTML。版本和标注的本机链接可在运行对应工程的电脑上使用。

## 自动更新

从 GitHub 下载的正式版内置工作室仓库地址。每次完整启动时，画布通过 HTTPS 查询 GitHub 标记为 Latest 的正式版本，检查版本号和 GitHub 记录的更新包 SHA-256，校验通过后在本机启用。GitHub 暂时无法访问时，已安装的画布和已缓存的更新仍可使用。刷新浏览器会继续使用当前版本。要检查更新，退出画布应用或服务，再重新打开。

已有 1.0 或 1.1.0 的用户需要先安装一次本页提供的新版。曾手动配置本地更新目录的电脑会继续优先使用该目录。如需切换到 GitHub，退出画布，把应用数据目录里的 `update-source.txt` 重命名为 `update-source.local.txt`，再重新打开。工程和 AI 登录与程序更新分开保存。

| 系统 | 应用数据目录 |
| --- | --- |
| macOS | `~/Library/Application Support/Juu Studio Canvas/` |
| Windows | `%LOCALAPPDATA%\Juu Studio Canvas\` |

## 发布新功能

1. 修改并测试画布功能，把根目录 `VERSION` 更新为新的三段版本号，例如 `1.3.0`。在项目根目录运行 `python3 -m unittest discover -s tests -v`。
2. 提交更改、推送到工作室仓库，给这个提交打对应标签，例如 `git tag v1.3.0`，然后执行 `git push origin v1.3.0`。
3. 发布工作流在 macOS 和 Windows 上打包并验证。成功后，GitHub Release 会同时提供两个安装包和一个更新包。同事继续用原来的下载链接或已安装的画布。

常规的 Python、HTML、JS、CSS 改动通过更新包分发。新模块与资源可放在 `features/` 或 `assets/` 下，并在根目录 `update-files.txt` 中逐行列出附加文件的相对路径。启动器本身、Python 运行时和系统依赖的更新需要重新安装完整包。

### 在发布前本地试用

可以在应用数据目录中创建 UTF-8 文本文件 `update-source.txt`，单独一行填写本机或已挂载共享文件夹的绝对路径。此目录应由维护者写入，其他使用者只读。在项目根目录执行以下示例命令，可将更新发布到本地；每次发布不同内容请递增版本号。

```sh
python3 distribution/publish_update.py --version 1.3.0 --output dist/updates
```

把 `update-source.txt` 指向上述 `dist/updates` 的绝对路径即可在启动时试用。移走该配置后会重新检查 GitHub。启动器会继续使用已校验的较高版本，本地测试建议使用独立的临时应用数据目录。

## 从源码运行

在本目录执行下面的命令，可另开一个用于开发的空白画布。默认地址是 `http://127.0.0.1:8766/`，项目保存在本目录的 `工程数据/`。已有工程会继续从该目录读取。

```sh
python3 server.py --open --blank
```

在 Windows 上可以用 `py -3` 代替 `python3`。从源码使用 Windows 版的参考图裁剪功能需要 Pillow，可运行 `py -3 -m pip install Pillow` 安装。终端按 Ctrl+C 结束服务。

## 构建安装包

在项目根目录执行对应命令，安装包输出到 `dist/downloads/`。参数 `--github-repo` 会把官方发布地址写进安装包。

| 目标 | 命令 | 构建环境 |
| --- | --- | --- |
| macOS | `python3 distribution/build_macos.py --github-repo Oran929/JUUS_canvas` | 在 macOS 上安装 Xcode 命令行工具。脚本优先使用本机已缓存的双架构 Python 运行时，缺少时用 uv 下载。 |
| Windows x64 | `python3 distribution/build_windows.py --github-repo Oran929/JUUS_canvas` | 可在 macOS 或 Windows 上打包。脚本下载并校验 Windows 嵌入式 Python 和 Pillow。 |

使用已下载的依赖进行离线打包时，Mac 脚本接受 `--arm64` 和 `--x86-64` 两个运行时目录，Windows 脚本接受 `--python-zip` 和 `--pillow-wheel` 两个文件。重新打包会替换输出目录里的同名 ZIP。

两个打包脚本也接受 `--runtime-package`，可从该平台原版 1.0 安装 ZIP 中复用已校验的运行时。构建时填入 1.0 安装包的路径。
