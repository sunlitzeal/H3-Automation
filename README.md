# 剧本流水线（liucheng）

剧本分镜表 → ComfyUI MiniMax H3 导演台 **整套自动循环生成**。

```
Word/Markdown 剧本 ─→ 解析分镜表 ─→ 素材自动配图（人物/场景/道具）
                              └→ 秒数自动换算（17k+5 帧网格 @24fps）
                              └→ 组装导演台工作流（r2v 分段 + 段间引导 + 二采 + 修脸）
                              └→ 循环提交 ComfyUI → 进度监控 → 成片收集 → 可选拼接
```

## 快速开始

在 PowerShell 中启动平台：

```powershell
Set-Location -LiteralPath 'F:\ProductScript\liucheng'
python main.py
```

浏览器打开 [本地工作台](http://127.0.0.1:8787/)。

平台会自动识别当前网卡的局域网地址，换网或 DHCP 分配新 IP 后会自动更新。在本机工作台打开「访问设置」，复制当前链接给同一局域网的其他电脑。访客默认只读，可在该页面开启远程操作。权限开关保存在 `lan_access.json`。

1. 左侧导入剧本（.docx / .md / .txt）
2. 「配图」页确认人物/场景/道具自动匹配（可下拉改配）
3. 「运行」页先**试运行**（构图校验、不占 GPU），再**开始整套生成**
4. 完成后「成片」页播放 / 拼接

## 剧本写法

```text
视频 01｜15 秒｜含 2 镜
出场人物：<Picture 1> 李振 李振音频参考：（中年沉稳男声；放松；低声自语）
【场景与连续状态】 地点：<Picture 2> 县水利局值班室 时间：深夜 23:12，雨夜 环境：… 人物位置：… 承上状态：…
关键道具：<Picture 3> 保温杯、<Picture 3> 值班日志、<Picture 4> 大屏显示器
【分镜】
△镜头 1｜0.0-7.5 秒｜中景｜平视机位 画面：… 运镜：… 对白：李振："…" 声音：… 光影：… 承接：…
△镜头 2｜7.5-15.0 秒｜特写｜平视机位 画面：… …
```

- 每个「视频 N｜…秒」= 一个提交单元，内含的每个 △镜头 = 导演台一个 segment
- `<Picture N>` 标签即参考图槽位（最多 9 张）：同名槽位共享一张图
- 秒数自动取自镜头时间区间；无区间时按块总秒均分
- 也支持 Markdown 表格（表头含 镜头/时长/人物/场景/道具/画面 列）

## 素材库

`config.json → asset_roots` 指定的文件夹，按 `人物/场景/道具` 子目录分类，
文件名含实体名即可被匹配；人物优先取「名称三视图.jpg」。
匹配不上的在「配图」页手动指定，或写 `assets_map.json`：

```json
{ "李振": "李振三视图.jpg" }
```

所有被引用的图会自动复制到 ComfyUI `input` 根目录（与手动流程一致）。

## 行为要点（按你现有导演台流程）

- 模板：`templates/director_workflow.json`（取自你的「全能工作流」），改模板后无需改代码
- 参考图挂到**每一段**（只挂第一段会让后续镜头退化成文生视频）
- 「负面提示词」行默认删除——H3 无负向分支，写在正向里只会起反作用
- 「（视频结尾）→衔接至视频XX」批注默认删除
- 段间引导默认开；换镜硬切可在运行页取消勾选
- seed / 宽高在运行页可改（默认 666 / 1280×736）

## 剧本自动出图

首页导演台的「导入剧本并自动配图」支持 `.docx`、`.md` 或 `.txt`。平台自动拆分镜、查找同类型且同名的素材，生成缺图并绑定到对应镜头。已有 H3 分镜直接使用挂图清单。找不到同名参考图的真实设备会生成并标注示意图，后续可替换成实拍。首页优先用 Flow，Flow 出图失败时可自动切到 Codex，最后由本机 ComfyUI 的 Z-Image 在视频任务空闲后接手。

顶栏「独立出图」可以指定服务、重跑单张、比较版本或上传照片。新版和旧版导演台分别保存分镜项目与回收站。首页自动导入和独立出图创建的项目出现在新版；原有手动导入的项目通过旧版 `/?mode=classic` 查看。顶栏可随时切换，两个入口分别记住上次打开的项目。视频在各自的分镜墙里启动。

- 默认使用已登录的 Antigravity CLI 分析剧本，调用本机 `flow-mcp` 生成原图。请保持 Flow MCP 专用 Chrome 登录。首页没有打开项目时，平台会创建素材项目。Flow 每次只生成一张图片，提交时积分上限设为 0。
- 可选 Codex CLI 分析和 Codex 内置生图，使用该 CLI 的登录。Windows 优先查找已安装的 Codex 桌面包，也可以设置 `LIUCHENG_CODEX_EXE`。Antigravity CLI 路径可以用 `LIUCHENG_AGY_EXE` 指定。
- 可选 Gemini API 分析和生图，服务进程读取 `GEMINI_API_KEY` 或 `GOOGLE_API_KEY`。OpenAI Images API 生图读取 `OPENAI_API_KEY`。密钥通过后台进程环境配置。
- Flow 默认读取当前用户目录的 `flow-mcp/dist/index.js`，可用 `LIUCHENG_FLOW_ENTRY` 和 `LIUCHENG_NODE_EXE` 指定路径。独立的本机 Flow 控制端口默认为 `18789`，可用 `LIUCHENG_FLOW_PORT` 修改。

## CLI

```bat
python main.py parse 剧本.md          # 调试解析
python main.py projects              # 项目列表
python main.py run <pid> --dry-run   # 无头试运行
python main.py run <pid>              # 无头完整运行
python main.py --port 8800           # 换端口
```

## 依赖

本机分镜平台使用当前用户的默认 Python 3.15.2。首次配置时，在项目目录执行：

```powershell
python -m pip install -r requirements.txt
```

ComfyUI 使用整合包自带的 Python，通过 API 与平台通信。
