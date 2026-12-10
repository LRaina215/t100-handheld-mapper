# 从一次实扫生成 OctoMap 和二维栅格

在电脑上打开手机保存的完整扫描 ZIP。工具按每一帧的测量时间，从当时的雷达位置向配准点云投射射线，用 OctoMap 分别累计沿途空闲和终点占据的观测。最后按指定的离地高度截取三维占据图，写出与交付 PCD 共用坐标系的二维图。已有录包可以反复调整高度重新出图。[OctoMap 原理](https://octomap.github.io/)

## 安装和使用

在电脑上安装 64 位 Python 3.13，在仓库根目录运行以下命令。Apple 芯片 Mac 和 Windows x64 可使用 PyPI 的预编译包。[Python 绑定与发行包](https://pypi.org/project/pyoctomap/2.0.0/)

```bash
python3.13 -m venv .venv-octomap
.venv-octomap/bin/python -m pip install -r tools/octomap/requirements.txt
.venv-octomap/bin/python tools/octomap/build_grid.py "/路径/扫描.zip" "/路径/新建栅格目录" --floor-z -1.00
```

在 Windows 的 PowerShell 中运行以下命令。

```powershell
py -3.13 -m venv .venv-octomap
.\.venv-octomap\Scripts\python.exe -m pip install -r tools/octomap/requirements.txt
.\.venv-octomap\Scripts\python.exe tools/octomap/build_grid.py "D:\扫描\实扫.zip" "D:\扫描\栅格" --floor-z -1.00
```

`--floor-z` 取**本次调平 PCD 中地板的 Z 值**。可以在 CloudCompare 中拾取平地上的几个点，取有代表性的高度。样例中的 −1.00 m 来自一次手持实扫，其他场地请重新取值。默认体素和像素边长为 0.10 m，投影统计地面以上 0.15 至 1.50 m 的体素。可通过 `--resolution`、`--min-height` 和 `--max-height` 调整。这个区间只影响二维图，三维树包含所有高度。多层场地可以对同一份数据分别给出各层的地面高程。

## 文件与坐标

- `map.bt` 是 OctoMap 二进制占据树，可在 OctoVis 中打开。完整模式使用录包的 `/cloud_registered` 和 `/Odometry`，按消息头纳秒时间配对。点已在 `camera_init`，雷达原点则由 IMU 位姿和本机的雷达外参确定。两者共同使用 `scan.json` 中的 `T_map_from_camera_init` 进入交付 PCD 的 `map`。
- `map.pgm` 和 `map.yaml` 是配套的二维图及其分辨率、原点。高度范围内，只要一列体素中有占据，就记为黑色。其余列中，至少观测到一处空闲的记为白色，全无观测的记为灰色。白色只表示该高度带内观测过空闲空间，整列净空需要按用途另行判断。
- `grid.json` 记录扫描编号、输入来源、处理帧数、回波数、投影高度、原建图坐标到调平地图的变换及三种像素计数。YAML 的 `origin` 是图像左下角在 PCD 中的位置，图像顶边对应 +Y。首次补图或之后改分辨率时都可以直接按这个原点对齐。

如果手头仅有本项目导出的带时间字段的调平 PCD、配套轨迹和元数据，可以传入它们共同所在目录，并显式加 `--allow-sparse`。这会用每个体素首次保留的回波生成预览，重复观测已在生成 PCD 时丢弃。报告中的 `full-scans` 表示逐帧录包，`voxel-first-returns` 表示这种稀疏预览。
