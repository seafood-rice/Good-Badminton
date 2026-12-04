# Good-Badminton: AI 羽毛球鹰眼系统 🏸

<div align="center">

[![GitHub stars](https://img.shields.io/github/stars/qwpyyx/Good-Badminton?style=social)](https://github.com/qwpyyx/Good-Badminton/stargazers)
[![GitHub license](https://img.shields.io/github/license/qwpyyx/Good-Badminton)](https://github.com/qwpyyx/Good-Badminton/blob/main/LICENSE)

**基于计算机视觉的羽毛球比赛视频分析工具 | 一键 Web 界面，告别命令行**

</div>

> 🛠 Forked from [yo-WASSUP/Good-Badminton](https://github.com/yo-WASSUP/Good-Badminton) (Apache 2.0)，在此基础上做了大量改进。

## 🆕 本 Fork 改进

| 改进 | 说明 |
|------|------|
| 🌐 **Web 前端** | 一键启动 Flask 界面，浏览器里完成所有操作，不需要记命令行参数 |
| 🎨 **自适应球场检测** | 自动识别地板颜色（绿/红/橙/蓝），不再只支持绿色球场 |
| 📐 **手动标注 + 实时预览** | 点击四个角点即可标注球场，提交后立即看到绿色四边形反馈 |
| 🎬 **H.264 视频输出** | 输出视频可直接在浏览器/手机上播放，无需额外转码 |
| 📤 **拖拽上传** | 直接拖视频到页面即可上传分析 |
| 📊 **实时进度** | 进度条实时显示分析进度，不用盯着终端 |
| ✂️ **回合智能剪辑** | 自动检测回合，一键生成集锦视频或单独回合片段，去除捡球等冗余 |

## 🎬 效果预览

![分析结果预览](assets/demo.gif)

## 🚀 快速开始

> 🐳 想直接用 Docker？跳到 [Docker 部署](#-docker-部署)。

### 1. 安装

```bash
# 克隆仓库
git clone https://github.com/qwpyyx/Good-Badminton.git
cd Good-Badminton

# 创建虚拟环境并安装依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# macOS 安装 FFmpeg（如果还没有）
# 下载: https://evermeet.cx/ffmpeg/
# 解压放到 ~/.local/bin/ 并加入 PATH
```

### 2. 下载模型权重

从 [yo-WASSUP/Good-Badminton Releases](https://github.com/yo-WASSUP/Good-Badminton/releases/latest) 下载：
- `yolo11s-ball.pt` → 放到 `weights/`
- `yolox_nano_8xb8-300e_humanart-40f6f0d0.onnx` → 放到 `weights/`

首次运行 YOLO pose 模型时会自动下载 `yolo11n-pose.pt`。

### 3. 启动 Web 界面（推荐 ✨）

```bash
source .venv/bin/activate
python app.py
```

打开 http://127.0.0.1:5050 即可使用。

### 4. 命令行方式（高级用户）

```bash
python main.py --video-path videos/demo.mp4
```

## 🐳 Docker 部署

整个应用（Flask 界面 + 分析流水线 + FFmpeg）打包成一个镜像，Docker 主机上无需安装 Python 或 FFmpeg。

### 前置条件

- Docker Engine 或 Docker Desktop，带 Compose v2（`docker compose`，建议 2.24+）。
- **GPU（默认）**：NVIDIA 驱动 + [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)（Docker Desktop + WSL2 无需额外安装）。用 `docker run --rm --gpus all ubuntu nvidia-smi` 验证。
- 没有 GPU？使用下面的 CPU 覆盖文件。

### 启动

```bash
git clone https://github.com/seafood-rice/Good-Badminton.git
cd Good-Badminton

# 1. 下载模型权重到 ./weights（已存在则跳过）
docker compose --profile tools run --rm fetch-weights

# 2. 构建并启动（GPU）
python scripts/docker_build.py          # builds origin/main, never this checkout
docker compose up -d

# 没有 GPU：叠加 CPU 覆盖文件
python scripts/docker_build.py --cpu
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d
```

打开 http://localhost:5050 。把视频放进 `./videos`（或在页面里拖拽上传）。

```bash
docker compose logs -f app     # 查看日志
docker compose down            # 停止并移除容器（数据保留）
```

### 验证 GPU

```bash
docker compose exec app python -c "import torch, onnxruntime as ort; print(torch.cuda.is_available(), ort.get_available_providers())"
```

期望输出包含 `True` 和 `CUDAExecutionProvider`。

### 数据与配置

| 宿主机目录 | 容器内 | 内容 |
|---|---|---|
| `./videos` | `/app/videos` | 输入视频 |
| `./outputs` | `/app/outputs` | 分析结果、标注视频、报告 |
| `./data` | `/app/data` | 资料库标签、运动员档案 |
| `./weights` | `/app/weights` | 模型权重（`.pt` / `.onnx`，不会打进镜像） |

- 可选的训练模型（球拍检测、AI 评分、击球类型分类器、TrackNet、击球检测）放进 `./weights` 即可被自动识别，无需重新构建。
- 更换端口：`GB_PORT=8080 docker compose up -d`。
- 复用已有的数据目录：在 `.env` 中设置 `GB_STATE_DIR=/path/to/dir`，`videos/ outputs/ data/ weights/` 将从该目录挂载（默认为仓库目录）。
- GPU 镜像使用 CUDA 12.1 PyTorch 与 `onnxruntime-gpu==1.20.2`（1.20.1 没有 Python 3.12 轮子，其余与上文 GPU 加速方案一致）；CPU 镜像使用 `requirements.txt` 中的 CPU 版本。`requirements.txt` 本身不变。
- 容器以 root 运行，避免 Windows / Docker Desktop 下绑定挂载的权限问题；Linux 主机上 `outputs/` 内的文件归 root 所有。
- 服务默认监听所有网卡。所有接口（登录页除外）都需要登录：用邮件链接登录，账户由管理员创建。首次使用请先运行 `python -m badminton_analysis.auth.migrate --owner-email <邮箱>`，详见 [试用账户运维手册](docs/runbooks/pilot-accounts.md)。

### 比赛策略报告（Docker 与 Ollama）

每场比赛分析完成后会排队生成一份策略报告，需要一个兼容 OpenAI 接口的大模型服务；默认使用 Docker 主机上的 [Ollama](https://ollama.com)，compose 文件通过 `host.docker.internal` 访问它。请先在主机上拉取模型：`ollama pull qwen3.8:27b`。

| 变量 | Docker 默认值 | 作用 |
|---|---|---|
| `GB_STRATEGY_LLM_URL` | `http://host.docker.internal:11434/v1` | 大模型服务地址 |
| `GB_STRATEGY_LLM_MODEL` | `qwen3.8:27b` | Ollama 提供的模型名 |
| `GB_STRATEGY_REPORT` | `on` | 设为 `off` 可关闭报告及自动排队 |

其他设置（`GB_STRATEGY_LLM_KEY`、`GB_STRATEGY_LLM_TIMEOUT`、`GB_STRATEGY_LANGS`）以及 `data/settings.json` 中可选的 `strategy` 对象见设计文档。报告出问题（Ollama 未启动、模型未安装）不会改变比赛任务的状态；「策略」标签页会显示原因和备用文字。

报告还包含**回合战术**部分：每种击球的效果（有效 / 中性 / 无效 / 未知）、开局前三拍及谁取得主动、有效比赛时间和回合长度。开局和击球顺序需要完整的击球列表，标注更正击球后（见下文）会明显改善。

### 更正击球并重新训练分类器

在比赛详情页，回合摘要下方的「击球标注」区列出所选回合（或「全部击球」视图中整段视频）检测到的击球。点击一次击球，视频跳到该处，然后按键：击球类型键（按钮上有标注）、`P` 换人、`X` 不是击球、`?` 不确定、`Enter` 确认并跳到下一拍。「在此处添加漏掉的击球」会在当前视频时间添加一拍。更正保存在 `data/stroke_labels/<stem>.json`，立即用于统计和策略报告，重新分析后仍然保留。每场比赛可标为**训练**或**测试**；测试比赛只用于衡量准确率。

「分析队列」页的「笔画识别模型」卡片显示当前模型在测试比赛上的准确率和标注数量。新增 50 个训练标注且有 20 个已标注的测试击球后，可点**重新训练**。只有在同一批测试击球上不差于当前模型时，新模型才会被采用；随后所有比赛会重新标注，你的更正保持不变。**回滚**可恢复上一个模型。权重和历史保存在 `weights/`（Docker 中为挂载卷）。

### 计分规则与学习的回合模型

每场比赛可在比赛编辑器中设置**计分规则**：BWF 21×3（默认：21 分，领先 2 分获胜，30 分封顶，每局后及第三局 11 分时换边）、一局 30 分（先到 30 分者胜，15 分时换边）、15×3（15 分；领先分数和封顶可修改）或自定义。回合结果与比分的核对会使用它；与规则不符的比分会被接受并给出提示。

「分析队列」页的「回合模型」卡片用你的得分标注训练两个模型：回合切分（从击球序列判断一分在哪里结束）和胜方解码（按比赛的计分规则推断比分序列，每个信号的可靠度从你的标注中学习）。两者都用留一场比赛的方式评估，只有胜过现有方法才会被采用：切分的得分结束 F1 不低于挥拍切分，解码的精确率不低于 85% 且正确数不少于规则判断。有 2 场各含 20 分以上标注的比赛并新增 20 个得分标注后可重新训练。采用新模型后会离线重新切分所有已完成的比赛。在模型被采用前，分析结果与以前完全相同。

## 🌐 Web 界面使用指南

### 自动模式

1. 浏览器打开 http://127.0.0.1:5050
2. 点击选中视频（或拖拽上传新视频）
3. 点击 **「🔍 自动检测球场」** — 程序自动识别地板颜色和球场边界
4. 查看检测结果，如果边线准确，直接点 **「▶ 开始分析」**
5. 等待进度条完成，查看标注视频、热力图和散点图

### 手动修正模式

如果自动检测的球场边线不准确：

1. 点击 **「✏️ 手动修正」**
2. 在图片上按顺序点击球场四个角点：
   - **1️⃣ 左上角** (红点)
   - **2️⃣ 右上角** (绿点)
   - **3️⃣ 右下角** (蓝点)
   - **4️⃣ 左下角** (黄点)
3. 点击 **「✅ 确认提交」** — 会显示绿色四边形预览
4. 确认边线正确后，点击 **「▶ 开始分析」**

> 💡 角点要选 **球场边界白线的交点**，不是看台或广告牌。

### 回合剪辑模式

分析完成后，结果面板会显示检测到的回合数。可以一键生成剪辑：

- **集锦视频**：所有回合拼接为一个视频，自动去除捡球和回放
- **单独回合**：每个回合输出为独立 mp4 文件
- 剪辑前后保留 1.5 秒缓冲，确保动作完整

> 💡 长视频建议先用剪辑模式定位回合，再对关键回合做精确分析。

## ✨ 功能

- **球员姿态检测** — 支持 RTMPose、RTMO 和 YOLO Pose，识别人体关键点
- **羽毛球检测** — YOLO 模型检测羽毛球位置并绘制轨迹
- **球场坐标映射** — 自动/手动标注球场，将图像坐标映射到标准球场坐标
- **自适应球场颜色** — 自动识别绿/红/橙/蓝等不同颜色的球场地板
- **球员追踪** — 分别追踪上下半场球员，记录移动轨迹
- **回合检测** — 根据球场视图自动判断回合开始和结束
- **运动统计** — 移动距离、速度、最大速度、回合数量
- **可视化输出** — 带骨架、轨迹、统计覆盖层的标注视频 (H.264)
- **位置图表** — 热力图和散点图
- **中英文** — 可视化文字可切换
- **击球技术分析** — 检测击球类型，分析关键关节角度，生成生物力学评分和改进建议
- **智能训练计划** — 针对检测到的薄弱环节生成进阶训练计划，包括球场和居家训练
- **比赛策略报告** — 比赛分析完成后，本地大模型根据实测数据撰写教练与对手分析报告（单打和双打，中英文）。每条结论都引用数据并经过数字核对，显示在比赛详情的「策略」标签页。见 [Docker 部署](#比赛策略报告docker-与-ollama)。

> 📄 球拍检测和 AI 动作评分背后的模型训练数据、指标和授权说明，参见[模型卡](docs/model-cards.md)。

## 🎯 击球技术分析

启用技术分析后，系统会自动识别击球类型，分析关键关节角度，生成生物力学评分和改进建议，并生成个性化训练计划。

击球类型由统一的学习型分类器识别，共 12 类（发短球、发长球、高远球、挑球、杀球、吊球、放网、挡网、勾对角、扑球、平抽球、推球，以及未知），归并为 7 组：发球、高远球、吊球、网前球、挑球、平抽球、杀球。模型由 `scripts/train_stroke_classifier.py` 训练，安装为 `weights/stroke-classifier.pt` 和 `weights/stroke-classifier.json`；可用 `--stroke-model` 指定路径。旧结果可用 `python -m badminton_analysis.stroke.relabel <结果目录>` 重新标注。

### 启用技术分析

在命令行添加 `--analyze-technique` 标志：

```bash
python main.py --video-path videos/demo.mp4 --analyze-technique
```

#### 可选参数

- `--racket-model weights/yolo11s-racket.pt` — YOLO 球拍检测模型路径。**可选**：如果不提供或文件不存在，系统会自动使用运动学降级方案，从肘部和腕部关键点推断球拍位置，技术分析功能仍可正常工作（精度略低）。
- `--dominant-hand right|left` — 运动员持拍手（默认 `right`）。

### 输出文件

启用技术分析后，输出目录 `outputs/<视频名>/` 中会生成：

| 文件 | 说明 |
|------|------|
| `strokes.jsonl` | 每一击的生物力学分析报告（击球类型、综合评分、各关节角度评分、薄弱环节和改进建议） |
| `technique_summary.json` | 比赛级汇总：各类型击球数量、平均评分、常见薄弱环节 |
| `training_plan.json` | 当通过 Web UI 请求时生成的进阶训练计划（目标定制化，分为球场和居家训练） |

### Web UI 技术分析面板

分析完成后，结果页面会显示 **技术分析** 面板，包含：

- **击球列表** — 所有识别的击球及其综合评分
- **击球详情** — 关键关节角度与理想范围对比，改进建议
- **比赛汇总** — 击球类型统计、平均评分、常见薄弱环节
- **训练计划** — 生成针对检测薄弱环节的多周进阶计划，可切换球场/居家模式，支持重新生成

### 支持的击球类型

- 高远球（High Clear）
- 杀球（Smash）
- 吊球（Drop Shot）
- 发球（Serve）

### 注意事项

- 球拍检测是**可选**的。如果未提供 `--racket-model` 或模型文件不存在，系统会自动使用运动学推断（基于肘部、腕部关键点推断球拍位置）。
- 生物力学参考范围（`badminton_analysis/analysis/reference_ranges.py`）是第一版的参考值，可根据训练需求调整。
- 生物力学评分基于关键关节角度，包括肩、肘、腕、髋、膝、踝等。

## 🧍 姿态训练 — 重复动作钻练

除了比赛分析，系统支持**单人姿态钻练模式**，用于重复练习同一种击球动作并获得实时反馈。

### 什么是姿态训练

- **免球场钻练** — 无需标注球场，适用于日常训练和居家练习
- **单一击球类型** — 选择一种击球（高远球、杀球、吊球、发球），重复多次
- **侧面视角** — 从**侧面/正侧方** 拍摄，便于捕捉关键关节角度
- **自动分段** — 系统根据挥拍动作的腕速峰值自动识别每一个重复动作，无需手动标记
- **可选穿梭** — 如果视频中有羽毛球，系统会用它来精化击球接触时刻；没有球也支持（影子练习）

### 启用姿态训练

在命令行使用 `main_posture.py`：

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear --dominant-hand right
```

#### 必需参数

- `--video-path` — 输入视频路径
- `--stroke-type` — 击球类型：`high_clear`（高远球）/ `smash`（杀球）/ `drop_shot`（吊球）/ `serve`（发球）

#### 可选参数

- `--dominant-hand` — 持拍手：`right`（右手）或 `left`（左手），默认 `right`
- `--output-dir` — 输出目录，默认 `outputs/<视频名>/posture`
- `--ball-model` — 羽毛球检测模型路径，可选
- `--display` — 显示 OpenCV 窗口，默认 `false`

### 输出文件

姿态训练完成后，输出目录 `outputs/<视频名>/posture/` 中会生成：

| 文件 | 说明 |
|------|------|
| `detect_<视频名>.mp4` | 标注视频，实时显示关节角度叠加层 |
| `drill_reps.jsonl` | 每一个重复动作的生物力学分析报告（各关节角度评分、薄弱环节、改进建议） |
| `drill_summary.json` | 钻练汇总：重复次数、平均/最高/最低评分、一致性（重复动作评分的标准差；越低越稳定）、常见薄弱环节 |
| `training_plan.json` | 当通过 Web UI 请求时生成的进阶训练计划（可选） |

### Web UI 姿态训练面板

从顶部模式开关选择 **🧍 姿态训练**，进入钻练流程：

1. **选择击球类型和持拍手** — 高远球、杀球、吊球或发球，以及左手/右手
2. **上传视频并分析** — 无需标注球场，系统自动识别重复动作
3. **查看钻练成绩**：
   - **重复列表** — 每一个识别的重复动作及其评分（徽章显示）
   - **重复详情** — 点击列表项，查看该重复动作的关键关节角度、与理想范围对比、改进建议
   - **钻练汇总** — 总体评分、一致性、常见薄弱环节
4. **生成训练计划** — 支持 **球场/居家** 切换，可重新生成

### 支持的击球类型

与比赛模式相同：高远球、杀球、吊球、发球。

### 骨骼叠加层与姿态模型

姿态训练模式支持**人体骨骼叠加层**，在输出视频中实时绘制人体骨骼和关键点。可以通过命令行选择不同的姿态模型族：

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --pose-family rtmpose --pose-mode balanced
```

#### 姿态模型族

- `yolo-pose`（默认）— Ultralytics YOLO Pose，内置于 YOLOv11
- `rtmpose` — RTMPose 两阶段模型，更精准
- `rtmo` — 一阶段轻量级 RTM 模型

#### 可选参数

- `--pose-family` — 模型族：`yolo-pose` / `rtmpose` / `rtmo`（默认 `yolo-pose`）
- `--pose-mode` — RTMPose/RTMO 的处理模式（仅在这两个模型族有效）：
  - `lightweight` — 轻量级，优先速度
  - `balanced` — 平衡模式（默认），速度与精度均衡
  - `performance` — 性能模式，更大模型，精度更高但速度较慢

RTMPose/RTMO 的 ONNX 权重会在首次运行时自动下载（与比赛模式相同）。

> 💡 **Web UI 模式选择**：在 Web UI 的姿态训练面板中，可通过下拉菜单直接选择模型族和处理模式，无需记住命令行参数。

### 注意事项

- **侧面视角是本版本的重点支持视角**，其他相机角度（正面、背后等）为后续工作
- 生物力学参考范围与比赛模式共用，基于关键关节角度（肩、肘、腕、髋、膝、踝等）

### 📊 专业教练报告 — 三语言版本

姿态训练完成后，系统会自动生成**专业教练报告**，关联每一项生物力学发现与击球质量的影响（力量、精准度、一致性、伤病风险），包含总体评价、优势、薄弱环节（测量值 vs. 理想值 + 为何影响成绩 + 改进钻练）、逐个重复的数据表，以及针对性的训练计划。报告支持**三种语言**自动生成：

- **英文** (English)
- **繁体中文** (Traditional Chinese)
- **简体中文** (Simplified Chinese)

#### 输出文件

报告生成在 `outputs/<视频名>/posture/` 中，包括：

| 文件 | 说明 |
|------|------|
| `coach_report_en.json` | 英文版教练报告（结构化数据） |
| `coach_report_en.html` | 英文版教练报告（网页版） |
| `coach_report_en.pdf` | 英文版教练报告（PDF，如已安装 weasyprint） |
| `coach_report_zh-Hant.json` | 繁体中文版教练报告（结构化数据） |
| `coach_report_zh-Hant.html` | 繁体中文版教练报告（网页版） |
| `coach_report_zh-Hant.pdf` | 繁体中文版教练报告（PDF，如已安装 weasyprint） |
| `coach_report_zh-Hans.json` | 简体中文版教练报告（结构化数据） |
| `coach_report_zh-Hans.html` | 简体中文版教练报告（网页版） |
| `coach_report_zh-Hans.pdf` | 简体中文版教练报告（PDF，如已安装 weasyprint） |

> 📝 **PDF 生成是最佳努力** — PDF 功能需要可选的 `weasyprint` 库。如果未安装，系统仍会生成 JSON 和 HTML 版本，PDF 会被跳过而不会报错。繁体中文 PDF 的字体显示取决于系统已安装的 CJK 字体。

#### Web UI 教练报告面板

分析完成后，结果页面会显示 **教练报告** 面板，支持：

- **语言切换器** — 即时切换 EN / 繁體 / 简体，页面无需刷新
- **下载链接** — 下载 HTML 版本或 PDF 版本（PDF 仅在生成成功时显示）
- **内容概览** — 总体评价、击球强项、改进方向、关键薄弱环节对应的改进钻练、逐个重复的得分表、多周训练计划

#### 可选 LLM 文案润色

默认情况下，教练报告从内置的精心策划的知识库生成，**完全离线，不调用外部服务**。可选地，可以使用 LLM 对报告中的文案部分进行人性化润色（仅限文字表述，不改动数字和评分）：

```bash
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm claude:claude-opus-4-1-20250805
```

#### 支持的 LLM 提供商

- **Anthropic Claude** — 格式：`claude:<model_id>`（如 `claude:claude-opus-4-1-20250805`）
- **OpenAI** — 格式：`openai:<model_id>`（如 `openai:gpt-4o`）
- **Google Gemini** — 格式：`google:<model_id>`（如 `google:gemini-2.0-flash`）
- **本地兼容端点** — 格式：`local:<base_url>`（如 `local:http://localhost:8000`）无需身份认证

#### 身份认证机制

**重要**：系统**不实现**任何登录、OAuth 流程或订阅支付。而是复用提供商自身的正式 CLI 工具（如 Claude Code）已保存的凭据，或从环境变量读取 API 密钥，或使用本地无需认证的端点：

- **Anthropic (Claude)** — 复用 Claude Code 登录凭据；或环境变量 `ANTHROPIC_API_KEY`
- **OpenAI** — 环境变量 `OPENAI_API_KEY`
- **Google Gemini** — 环境变量 `GOOGLE_API_KEY`
- **本地端点** — 无需身份认证

若未指定 `--report-llm` 或凭据不可用，系统采用默认的离线知识库。LLM 仅用于可选的文案润色，不会改变报告的任何数据或评分。

#### 示例

```bash
# 默认离线模式，无 LLM 调用
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear

# 使用 Claude 进行文案润色（需要 Claude Code 已登录 或 ANTHROPIC_API_KEY 环境变量）
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm claude:claude-opus-4-1-20250805

# 使用本地 OpenAI 兼容端点（无需凭据）
python main_posture.py --video-path videos/drill.mov --stroke-type high_clear \
  --report-llm local:http://localhost:8000
```

## 📋 系统要求

- Python 3.8+
- FFmpeg（加入 PATH）
- 模型权重从 [Releases](https://github.com/yo-WASSUP/Good-Badminton/releases/latest) 下载

**推荐配置：**
- GPU 6GB+ 显存；或 Apple Silicon Mac (MPS)
- 16GB+ 内存
- CPU 也能跑，但 4K 视频会较慢（约 10-20 分钟/20 秒视频）

## 📊 输出结果

默认输出到 `outputs/<视频文件名>/`：

```
outputs/demo/
├── detect_demo.mp4          # 标注视频 (H.264, 浏览器可播)
├── detections.jsonl          # 逐帧检测数据
├── auto_court_preview.png    # 球场检测预览
├── manual_court_preview.png  # 手动标注预览
├── court_annotations.txt     # 球场坐标缓存
├── metadata.json             # 运行元数据
├── rally_segments.json       # 回合分段数据
├── clips/                    # 回合剪辑输出
│   ├── highlights.mp4        # 集锦视频（所有回合合并）
│   └── rally_001.mp4         # 单个回合片段
└── position_visualizations/
    ├── heatmaps/             # 热力图
    └── scatter_plots/        # 散点图
```

## 🧩 项目结构

```text
app.py               # 🌐 Web 前端入口（推荐）
main.py              # 命令行入口
court_detect.py      # 无头球场检测脚本
clip_video.py        # ✂️ 回合视频剪辑脚本
web_ui.html          # 前端页面
badminton_analysis/
├── system.py        # 分析主流程
├── court/           # 球场检测与坐标映射 (自适应颜色)
├── data/            # JSON/JSONL 输出
├── detection/       # 羽毛球 & 姿态检测
├── media/           # 视频 & 音频处理 (H.264)
├── tracking/        # 球员追踪
├── stroke/          # 击球检测与分类
├── analysis/        # 生物力学分析与评分
├── training/        # 训练计划生成
└── visualization/   # 叠加层、统计图、位置图
```

## 🔧 命令行参数（高级）

```text
--video-path              输入视频路径
--template-path            球场模板图（可选，会自动提取）
--output-dir               输出目录，默认 outputs/<视频名>
--pose-family              rtmpose / rtmo / yolo-pose
--pose-mode                lightweight / balanced / performance
--language                 zh / en
--display false            关闭 OpenCV 窗口（服务器模式）
--analyze-technique        启用击球技术分析（默认关闭）
--racket-model             球拍检测模型路径，可选；不提供时使用运动学推断
--stroke-model              击球类型分类器权重路径，可选
--dominant-hand            持拍手：right 或 left（默认 right）
```

## 🙏 致谢与许可

本项目 Fork 自 [yo-WASSUP/Good-Badminton](https://github.com/yo-WASSUP/Good-Badminton)。

- RTMPose、RTMO 和 OpenMMLab 生态
- [Ultralytics YOLO](https://github.com/ultralytics/ultralytics)
- [Tau-J/rtmlib](https://github.com/Tau-J/rtmlib)
- [yastrebksv/TrackNet](https://github.com/yastrebksv/TrackNet)

**许可证**：
- 原始代码：[Apache License 2.0](https://github.com/yo-WASSUP/Good-Badminton/blob/main/LICENSE)
- 本 Fork 新增/修改代码：[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) — **禁止商用**
