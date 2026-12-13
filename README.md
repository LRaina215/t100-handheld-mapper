# T100 手持激光雷达建图仪

这台手持建图仪为轮式机器人采集场地地图。走一遍场地，树莓派 5 就能从同一次扫描生成三维定位点云和配套的 Nav2 二维栅格。用 Android 手机连上树莓派热点，即可边走边看地图，停扫后取回地图和原始录包。

[从空白树莓派部署](docs/部署.md) · [SolidWorks 总装与拓竹 A1 打印文件](hardware/README.md) · [下载 Android APK](android/T100-Scan.apk?raw=true) · [下载 Windows 工作台](https://github.com/LRaina215/t100-handheld-mapper/releases/tag/v1.0.1)

| 手持仪装配模型 | OPPO 的第三人称视角与二维小地图 |
| :---: | :---: |
| ![雷达、树莓派金属盒和手机支架在手持仪上的安装位置](hardware/lidar-mount/整机.webp) | ![右上角同步显示二维栅格和补扫提示](docs/手机第三人称.png) |

本页两张界面截图来自 Yifan Zhang 等人发布的 [Office1](https://huggingface.co/datasets/xiaofan0100/Elevator-LIO-Dataset)（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。取开头 9.8 秒的同层数据，在 Pi 上重新建图。[查看两组室内录包的实测结果](docs/室内录包测试.md)

## 系统架构与建图原理

农机版 T100 MID-360 通过专用线束把激光点云和内置 IMU 数据送到树莓派的以太网口。Pi 运行 ROS 2 Jazzy 和 FAST-LIO2，同时录制原始观测与建图结果。手机只需连接 Pi 的 Wi-Fi 热点，实扫时可以离线工作。

```mermaid
flowchart TD
    radar["T100 MID-360 · 点云与 IMU"] -->|以太网| driver
    subgraph pi["树莓派 5"]
        driver["雷达驱动"] --> lio["FAST-LIO2 估计位姿并配准点云"]
        driver -->|原始观测| bag["ROS 2 录包"]
        lio -->|配准点云与位姿| bag
        lio --> live["实时点云预览与二维栅格"]
        bag --> export["停扫后调平并导出地图"]
    end
    live -->|扫描中| phone["Android 手机"]
    export -->|完整 ZIP| phone
```

**运动补偿与重力调平。** 一帧点云里的各个点在不同时刻测得。FAST-LIO2 用 IMU 估计这段时间内雷达的运动，按每个点的采样时间补偿畸变，再用当前扫描与局部地图的平面匹配来修正位姿。停扫后，Pi 根据录包里的 IMU 和同期位姿估计竖直方向，将点云和轨迹一起转入 Z 轴朝上的 `map` 坐标系。支架让雷达向前倾斜 20°，交付的 PCD 已按实测重力方向调平。[驱动与 FAST-LIO2 的固定版本](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/tree/2669053d7fb615bfea22bc39a3a37c83edb14f54) · [重力对齐实现](pi/gravity_frame.py)

**地面如何确定。** 调平决定竖直方向，地面在地图里的高度仍要从实际回波估计。树莓派和工作台从多帧点云中筛选平坦区域，拟合缓坡，并用轨迹复核局部高差。三种二维算法共用这份地面模型，不改变已经调平的点云和轨迹。[地面估计与六组室内复测](docs/地面高度估计.md)

**隧道如何投影到二维图。** Pi 将地面划成 5 cm 的方格，默认用离当地地面 4 cm 至不足 25 cm 的回波判断障碍。例如扫描低隧道时，25 cm 及以上的洞顶仍保留在三维点云中。射线观测表明洞内地面上方有足够净空时，对应栅格标为空闲，观测不足的格子保留为未知。扫描时小地图实时更新，停扫后再用录包和最终调平结果生成交付栅格。[栅格实现](pi/grid.py) · [净高与分辨率设置](pi/使用说明.md)

## 从零部署与第一次实扫

实机使用带风扇铝盒的树莓派 5（4 GB）、农机版 T100 及配套供电/以太网线束、一张 microSD 卡和一部 Android 手机。组装新设备时，硬件目录里有最终版 CAD、打印工程、螺钉和螺母清单。[硬件装配](hardware/README.md)

1. **安装系统和建图程序。** 给 Pi 写入 Ubuntu Server 24.04 LTS 64 位镜像，保持联网，安装 ROS 2 Jazzy，再按固定提交编译雷达驱动与 FAST-LIO2。部署指南给出了从写卡开始的逐条命令和预期输出。[从空白系统开始](docs/部署.md)
2. **接通雷达和手机。** 雷达连 Pi 的有线口，Pi 的无线口提供 `T100-Pi5-Test` 热点。手机先安装上方的 Android APK。启用 Pi 的采集和预览两个服务后，手机连上热点，在浏览器打开 `http://10.42.75.1:31882/status`。看到状态 JSON 后，打开「T100 实时建图」。[网络配置与服务安装](docs/部署.md#4-配置雷达网口与手机热点)
3. **走一段并取回地图。** 点「开始实扫」后拿稳，等 3 秒静止倒数结束并出现「可以移动」再走。点「停止建图」后，Pi 恢复雷达的受限扫描状态并打包。默认开启自动下载，手机提示「录包已存到手机」后，在 `Download/T100/` 打开这次的 ZIP。Pi 也保留一份原件，位于 `~/t100-scans/<扫描编号>/scan.zip`。[操作与回放说明](pi/使用说明.md)

## 在电脑上检查和编辑地图

把手机里的完整扫描 ZIP 拖入 [T100 地图工作台](desktop/README.md)。工作台 1.0.2 会复核旧版自动估高的录包，原栅格可随时切回对照。需要重建时，先选三维点云来源，再选二维建图算法和离地高度范围。手绘圈选后，在侧视图确认目标和背景已经分开，再删点并导出新的地图 ZIP。

| 看到的问题 | 在工作台里怎么处理 |
| --- | --- |
| 回到起点后门框重影 | 选「位姿图优化」，勾选确认经过同一地点的时刻。工作台配准两次观测，修正轨迹并重建点云。也可从原始激光帧运行 KISS-ICP 做对照。 |
| 地面回波稀少，走廊被未知格截断 | 先保持三维点云不变，把二维建图从「射线净空法」切到 OctoMap。用同一高度范围对比墙、门洞和未观测区域。[室内录包对照](docs/室内录包测试.md) |
| 只有点云，没有原始录包 | 选「点云高度投影」制作栅格。此时没有逐帧光束，未观测区域需要人工核对。 |

Android 0.25 可以用高度、反射强度等方式显示点云，并调整预览间距和箭头大小。需要同时更新 Pi 的预览和采集服务才能接收强度。[已有设备升级](pi/使用说明.md#从-024-升级到-025)

![工作台从扫描包识别点云、轨迹和栅格，可在右侧调整净空范围](docs/地图工作台.png)

手上只有外部 MID-360 激光与 IMU 录包时，也可以先[在 Pi 上登记录包](pi/README.md#从外部-livox-录包重建地图)，从手机启动 FAST-LIO2 建图，结束后再把结果交给工作台。

## 把地图交给机器人

从同一个实扫 ZIP 里取出 **`map.pcd`、`map.yaml` 和 `map.pgm`**。车端的三维定位程序用实时点云与 PCD 配准，估计机器人在地图中的位姿，并结合车端里程计提供 `map → odom` 变换。Nav2 的地图服务器加载 `map.yaml`，按其中的原点和分辨率读取同目录的 `map.pgm`。两张图共用同一个 `map`，机器人在图上的初始位置由车端定位确定。[Nav2 地图服务器](https://docs.nav2.org/jazzy/configuration_and_development/configuration_guide/core_servers/map_server/configuring_map_server/)

| ZIP 中的文件 | 用途 |
| --- | --- |
| `map.pcd` | 三维定位底图，单位为米。点含 `x y z intensity t`，其中 `t` 是相对首帧的秒数。默认从 5 cm 体素开始选点，大场景可能增大体素。 |
| `map.yaml`、`map.pgm` | 二维导航底图。YAML 保存栅格在 `map` 中的位置，PGM 区分空闲、占据与未知。 |
| `trajectory.csv` | 手持仪扫描时的位置与姿态四元数，可与 PCD 叠加查看。 |
| `bag/` | ROS 2 原始录包，含 `/livox/lidar`、`/livox/imu` 及建图输出 `/cloud_registered`、`/Odometry`，可回放或重新建图。 |
| `scan.json`、`grid.json` | 前者记录导出状态、实际 PCD 体素大小和调平变换 `map_preview.frame.T_map_from_camera_init`。后者记录栅格分辨率、净高和生成统计。 |

如果绕一圈回到同一扇门，PCD 里却出现两道错开的门框，可以把完整 ZIP 带回电脑做离线回环。接受回环后，用修正后的轨迹一并重建并替换 PCD 和栅格，两张图仍然对齐。[从 ZIP 做回环](docs/离线回环.md) · [从录包生成 OctoMap](tools/octomap/README.md) · [用 KISS-ICP 离线重建](tools/offline/README.md)

[Pi 端服务源码](pi/README.md) · [Android 源码与构建脚本](android/) · [变更记录](CHANGELOG.md)
