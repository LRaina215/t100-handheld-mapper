# T100 手持激光雷达建图仪

用一台农机版 T100 MID-360 和树莓派 5，沿场地走一圈，同时采集轮式机器人重定位用的 **三维点云** 和 Nav2 导航用的 **二维栅格**。两张地图共用同一个 `map` 坐标系。现场用 Android 手机查看覆盖、补扫和取回录包，回到电脑后可以做回环、清理点云或重新生成栅格。

[从零部署](docs/部署.md)　[硬件与打印文件](hardware/README.md)　[下载 Android 0.25](android/T100-Scan.apk?raw=true)　[Windows 工作台](desktop/README.md)　[变更记录](CHANGELOG.md)

| 手持仪总装 | 手机建图界面 |
| :---: | :---: |
| ![T100 雷达、树莓派铝盒与手柄的安装位置](hardware/lidar-mount/整机.webp) | ![第三人称点云视角、行走轨迹和右上角二维小地图](docs/手机第三人称.png) |

**版本说明**　主分支包含工作台 **1.0.2** 和新版树莓派地面估计程序。[Windows 便携版 1.0.1](https://github.com/LRaina215/t100-handheld-mapper/releases/tag/v1.0.1) 使用上一版地面估计。要复核旧录包的地面高度，请按下文从源码启动 1.0.2。

## 系统架构

树莓派运行 ROS 2 Jazzy 和 FAST-LIO2，录制原始点云、IMU、配准点云和位姿。手机通过树莓派热点控制扫描。首次部署需要联网，实扫时可离线使用。电脑只在需要检查或重建地图时接入流程。

```mermaid
flowchart TD
    sensor["T100 MID-360"] -->|以太网| driver["树莓派 5 上的 ROS 2 驱动"]
    driver --> lio["FAST-LIO2 配准点云并估计位姿"]
    driver -->|原始点云与 IMU| bag["rosbag2 录包"]
    lio --> bag
    lio --> live["点云、轨迹和二维小地图"]
    bag --> final["重力调平与局部地面估计"]
    live -->|实时预览| phone["Android 手机"]
    final -->|下载扫描 ZIP| phone
    phone -->|直接取图| maps["PCD、YAML 和 PGM"]
    phone -->|完整 ZIP| desktop["电脑工作台"]
    desktop -->|复核后导出| maps
```

**手持晃动时如何拼图？** FAST-LIO2 根据 IMU 和每个激光点的采样时间补偿帧内运动，再用当前扫描和局部地图匹配来修正位姿。停扫后，树莓派利用录包中的 IMU 和同期位姿估计竖直方向，把点云与轨迹一起转到 Z 轴朝上的 `map`。支架有约 20° 前倾，使用已经调平的地图时无需再旋转 20°。[重力对齐实现](pi/gravity_frame.py)

**为什么调平后还要找地面？** 调平确定竖直方向，地图原点通常靠近启动时的雷达，地面 Z 值可以是负数。树莓派和工作台从多帧回波中筛选局部平面，拟合坡度，用轨迹与邻近回波复核平台高差。二维建图使用每个位置的离地高度，三维点云和轨迹保留原有起伏。[地面模型与六组复测](docs/地面高度估计.md)

**隧道顶会挡住路线吗？** 默认栅格边长为 5 cm，离地 **4 cm 至不足 25 cm** 的回波计作障碍。更高的洞顶保留在 PCD 中，投影时不会单独把洞内标成障碍。射线净空法还要看到地面和光束穿过通道的证据，观测不足时会留下未知格。上下界应按实际车体、突出部件和余量调整。每个 XY 位置只表示一层通行空间。[净空设置与补扫](pi/使用说明.md)

## 从零部署与第一次实扫

实机使用树莓派 5（4 GB）、带风扇铝盒、microSD 卡、农机版 T100 MID-360、配套供电与以太网线束，以及一部 Android 手机。雷达底部是 Type-C 外形的专用接口，数据通过以太网传输。[SolidWorks 总装、拓竹 A1 工程与五金清单](hardware/README.md)

1. **写卡并编译。** 按[部署指南第 1 至 3 节](docs/部署.md#1-准备系统和设备)在 Pi 上安装 Ubuntu Server 24.04 LTS 64 位和 ROS 2 Jazzy，编译驱动与 FAST-LIO2。确认能找到 `mid360_agras_node` 和 `fastlio_mapping`。
2. **连接雷达和手机。** 雷达接 Pi 有线口，无线口提供 `T100-Pi5-Test` 热点。按[网络与服务配置](docs/部署.md#4-配置雷达网口与手机热点)启动采集和预览服务。两个服务都应显示 `active`。手机连上热点后，浏览器访问 `http://10.42.75.1:31882/status` 应返回状态 JSON。
3. **开始实扫。** 打开「T100 实时建图」，点「开始实扫」。连续静止 3 秒，等「可以移动」出现再走。用右上角小地图检查门洞、墙脚和通道，按提示补扫。手机的点云配色、预览密度和视角只影响显示。[实扫与回放操作](pi/使用说明.md)
4. **停止并取包。** 点「停止建图」，Pi 恢复雷达的受限扫描状态，按最终调平方向重建地图并打包。默认开启自动下载。看到「录包已存到手机」后，在 `Download/T100/` 查找 ZIP。Pi 原件保存在 `~/t100-scans/<扫描编号>/scan.zip`。

已部署的 Pi 升级时，请按[服务安装清单](docs/部署.md#5-安装-pi-服务)同步脚本，尤其要一起更新 `grid.py` 和 `ground.py`。手机从 0.24 升级时，另见[客户端升级说明](pi/使用说明.md#从-024-升级到-025)。只有外部 Livox 激光与 IMU 录包时，也可以[在 Pi 上登记录包](pi/README.md#从外部-livox-录包重建地图)，从手机「回放」重新运行 FAST-LIO2。

## 在电脑上处理地图

建议使用 Python 3.12。在电脑上执行以下命令，工作台会在本机浏览器中打开。已有最新源码时，在仓库根目录执行最后两行即可。

```bash
git clone https://github.com/LRaina215/t100-handheld-mapper.git
cd t100-handheld-mapper
python -m pip install -r desktop/requirements.txt
python desktop/server.py
```

把完整扫描 ZIP 拖入工作台。1.0.2 会对旧版自动估高的录包重新拟合地面。若旧包有栅格，可切回「包内栅格」对照。手动指定的地面和已导出的编辑结果会保留。

| 现场看到的问题 | 建议处理 |
| --- | --- |
| 走回同一扇门时，门框出现重影 | 选「位姿图优化」，确认两次经过同一地点的时刻，用修正后的轨迹一起重建 PCD 和栅格。[回环操作](docs/离线回环.md) |
| 人走过后留下零散残影 | 试用「多帧稳定融合」。只出现一次的细节也可能被滤掉，先和原始点云对照。 |
| 需要另一条轨迹作对照 | 用 KISS-ICP 从原始激光帧重算。该路径导出的强度为零，需要反射强度时请保留原始点云。 |
| 走廊被大片未知格截断 | 保持点云和净空范围不变，从「射线净空」切到 OctoMap，比较门洞与墙脚。OctoMap 利用光束经过的空间，某一高度有空闲证据仍不能保证整车净空。[走廊对照](docs/室内录包测试.md) |
| 手头只有已调平的 PCD | 选「点云高度投影」。没有逐帧射线和位姿时，未观测区域需要人工核对。 |

![工作台同时查看配准点云、轨迹、二维栅格与净空参数](docs/地图工作台.png)

在「检查与清理地图」里手绘圈选，必要时从侧视图分开目标和背景。删除三维点会重新判断对应栅格，单独标注二维格子则保留三维点。点「查看导出方案」复核后，点「导出地图」保存新的 ZIP。[工作台操作与测试](desktop/README.md)

## 交付给机器人

**始终从同一次导出中取出 `map.pcd`、`map.yaml` 和 `map.pgm`。** 车端三维定位程序用实时点云与 PCD 配准，结合里程计提供 `map → odom` 变换。Nav2 地图服务器读取 YAML，按其中的原点和分辨率加载同目录的 PGM。YAML 的 `origin` 描述栅格在地图中的位置，机器人的初始位姿由定位系统确定。

| 文件 | 用途 |
| --- | --- |
| `map.pcd` | 定位底图，单位为米。Pi 导出的字段为 `x y z intensity t`，`t` 是相对首帧的秒数。默认从 5 cm 体素开始选点，大场景可能增大体素。 |
| `map.yaml`、`map.pgm` | 配套的单层导航栅格。PGM 表示空闲、占据与未知，YAML 记录原点、分辨率及阈值。 |
| `trajectory.csv` | 手持仪的位置与姿态四元数。可与同次导出的 PCD 叠加检查。 |
| `bag/`、`scan.json`、`grid.json` | Pi 扫描包保留原始激光、IMU、配准点云和位姿。`scan.json` 记录导出状态与调平变换，成功生成栅格时 `grid.json` 记录净空和地面模型。 |
| `processing.json` | 工作台导出包记录算法、处理参数和地面模型。后续重新建图仍需保留 Pi 的完整扫描包。 |

## 验证结果

用六组室内录包复测工作台 1.0.2 时，每五帧取一帧拟合，剩余帧用于几何复核。各场景的地面高度绝对偏差中位数为 **0.33 至 1.77 cm**。其中地下室 1 的旧版导入误选了雷达上方的平面，修正后中位偏差从 205.30 cm 降至 1.25 cm。评估共用同一份配准轨迹，未使用独立测绘真值，不能由此推算实车定位精度。[逐组结果与评估方法](docs/地面高度估计.md#六组室内复测)

[树莓派服务](pi/README.md)　[Android 构建与协议](android/README.md)　[命令行回环](docs/离线回环.md)　[离线 OctoMap](tools/octomap/README.md)　[KISS-ICP 重建](tools/offline/README.md)

## 参考仓库与项目

### 驱动、建图与地图接口

| 项目 | 在本项目中的用途 |
| --- | --- |
| [AkiyamaYukina / mid360_agras_t100_lidar_driver](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/tree/2669053d7fb615bfea22bc39a3a37c83edb14f54) | Pi 从该提交编译 T100 驱动、消息包和 FAST-LIO2 集成，使用其[扫描范围工具](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/blob/2669053d7fb615bfea22bc39a3a37c83edb14f54/tools/mid360_fov.py)。本项目的 [PCD 导出程序](pi/bag_to_pcd.py) 基于上游 [bag_to_pcd.py](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/blob/2669053d7fb615bfea22bc39a3a37c83edb14f54/scripts/bag_to_pcd.py) 修改。 |
| [HKU-MARS / FAST_LIO](https://github.com/hku-mars/FAST_LIO) | FAST-LIO2 的算法上游，负责激光惯性里程计、运动补偿和点云配准。 |
| [ROS 2 Jazzy](https://docs.ros.org/en/jazzy/)、[rosbag2](https://github.com/ros2/rosbag2)、[rosbags](https://ternaris.gitlab.io/rosbags/) | Pi 用 ROS 2 传递消息、录制和回放数据。离线工具用 rosbags 读取数据，工作台用它写入重建后的录包。 |
| [OctoMap](https://github.com/OctoMap/octomap)、[PyOctoMap](https://github.com/Spinkoo/pyoctomap) | 工作台通过 Python 接口累积三维占据与空闲证据，再按离地高度生成二维图。 |
| [PRBonn / KISS-ICP](https://github.com/PRBonn/kiss-icp) | 工作台可选的激光里程计后端，用于从原始激光帧重建。 |
| [Nav2](https://github.com/ros-navigation/navigation2) 与 [Map Server](https://docs.nav2.org/jazzy/configuration_and_development/configuration_guide/core_servers/map_server/configuring_map_server/) | 车端加载 PGM 和 YAML 的目标接口。 |

### 算法与结构设计参考

- [Patchwork++](https://github.com/LimHyungTae/patchwork-plusplus) 和 [GroundGrid](https://github.com/dcmlr/groundgrid) 分别为局部平面筛选与栅格高程估计提供思路。本项目的[多帧地面估计器](pi/ground.py)使用 NumPy 实现，无需安装这两个项目。
- [MandEye](https://github.com/JanuszBedkowski/mandeye_controller) 和 [livo-handheld](https://github.com/RomanStadlhuber/livo-handheld) 提供手持布局与手机控制采集的参考。[JLV-handhold](https://github.com/GaohaoZhou-ops/JLV-handhold) 和 [HDU-ASL 手持三维重建设备](https://github.com/HDU-ASL/Handheld_3D_Reconstruction_Device) 用于早期结构对照。[硬件设计记录](hardware/设计记录.md)
- 工作台图标来自 [Lucide](https://github.com/lucide-icons/lucide)，Android 使用 [Adobe 思源黑体](https://github.com/adobe-fonts/source-han-sans) 的字符子集。仓库保留[图标许可](desktop/web/LUCIDE-LICENSE.txt)与[字体许可](android/app/src/main/assets/font-license.txt)。

### 公开测试数据

| 数据集 | 使用的场景 |
| --- | --- |
| [Omni-LIVO](https://huggingface.co/datasets/Elon688/Omni-LIVO) | 地下室 1、地下室 2、阶梯教室及长走廊。 |
| [NPU-SLAM](https://huggingface.co/datasets/lan374/NPU-SLAM)，Lan 等人，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 室内序列 `seq_01_d1_indoor1` 和 `seq_02_d1_indoor2`。 |
| [3D LiDAR SLAM Benchmark at iilab](https://jorgedfr.github.io/3d_lidar_slam_benchmark_at_iilab/content/dataset/sequences/benchmark_sequences/) | IILABS 的 Loop 闭环序列。 |
| [Elevator-LIO](https://github.com/xiaofan4122/Elevator-LIO)，Yifan Zhang 等人，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 本页手机与工作台截图来自 [Office1](https://huggingface.co/datasets/xiaofan0100/Elevator-LIO-Dataset) 开头 9.8 秒的同层办公区，截取并转码后在树莓派上重新建图。 |
