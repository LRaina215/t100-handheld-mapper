# T100 离线底图工具

手机连树莓派热点完成扫描。App 显示「手机已保存」后，在手机文件管理里找到 `Download/T100` 下的扫描 ZIP。通过数据线、U 盘或局域网文件分享，把 ZIP 复制到处理电脑。此工具读取 ZIP 里的原始 ROS 2 录包，手机与任意一台电脑之间只需完成文件传输。

电脑也可以连树莓派热点 `T100-Pi5-Test`，直接从 Pi 取包。打开 `http://10.42.75.1:31882/recordings` 查看扫描编号，等 Pi 完成保存后，把下面的编号替换为所选 `id`。Windows PowerShell 使用 `curl.exe`。

```bash
curl --fail -H 'X-T100-App: scan' -o 'T100-扫描编号.zip' 'http://10.42.75.1:31882/download/扫描编号'
```

## Windows

安装 Python 3.12，保留 Python Launcher `py`。解压工具包后先运行 `Setup.cmd` 安装依赖。以后把扫描 ZIP 拖到 `Rebuild-Map.cmd`。

## Apple 芯片 Mac / Ubuntu

安装 Python 3.12，在解压后的工具目录中执行下列命令。把 ZIP 路径改成手上的文件。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python rebuild_map.py "/你的目录/T100-扫描编号.zip"
```

## 输出和参数

ZIP 旁会生成同名加 `-offline` 的目录，包含 `candidate-map.pcd`、`trajectory.csv` 和 `reconstruction.json`。默认用手持室内配置重跑 KISS-ICP，按固定 20 cm 体素为每格保留一个点。通过定位验收的候选 PCD 才用于导航。`--map-voxel 0.05` 可以额外导出 5 cm 离线详图，可搭配 `--output` 指定新目录。手机现场查看的是 Pi 生成的预览图。

工具会按超过 0.5 秒的雷达帧时间缺口分段导出。每段使用自己的坐标原点。要合并这些段，先校验它们的几何对齐。自动回环和位姿图优化目前是独立的 Ubuntu/WSL 验证流程，日常离线重建通过 `Rebuild-Map.cmd` 或 Python 命令完成。

如需利用重访位置修正 Pi 的 FAST-LIO2 轨迹，并重新生成对应的三维与二维地图，参见[从手持仪的 ZIP 在电脑上做回环](../../docs/离线回环.md)。
