# T100 手持激光雷达建图仪

这是一台可以独立工作的手持建图仪。树莓派 5 从农机版 T100 MID-360 读取点云和内置 IMU，在本地运行 FAST-LIO2。操作者在 Android 手机上切换三维点云和二维栅格观察扫描覆盖。停止实扫后，Pi 将重力调平的 PCD、同坐标系的二维地图、轨迹和原始录包一起打包，手机直接取走 ZIP。

## 系统架构

```mermaid
flowchart TD
    sensor["T100 雷达与内置 IMU"] -->|以太网| driver["Pi · ROS 2 雷达驱动"]
    driver -->|逐点时间、IMU| lio["Pi · FAST-LIO2"]
    driver -->|原始观测| bag["ROS 2 录包"]
    lio -->|配准点云、位姿| bag
    lio --> preview["Pi · 实时预览"]
    lio --> grid["Pi · 5 cm 二维栅格"]
    grid -->|实时二维预览| phone
    preview -->|TCP 31881| phone["Android 手机"]
    phone -->|HTTP 31882 · 开始与停止| control["Pi · 采集服务"]
    control -.->|管理采集进程| driver
    bag --> export["Pi · 重力调平与导出"]
    export --> zip["完整 ZIP"]
    zip -->|HTTP 31882 · 下载| phone
```

Pi 有两条独立的网络连接。有线口 `eth0`（`192.168.1.21`）直连雷达（`192.168.1.10`），无线口 `wlan0` 提供热点 `T100-Pi5-Test`（`10.42.75.1`）。手机通过热点发控制指令、收预览和下载文件。建图、录制和导出都在 Pi 上完成，现场可以离线工作。[Pi 服务源码](pi/) · [Android 源码与 APK](android/)

## 从一次扫描到一张地图

**开始。** 手机点「开始实扫」后，Pi 将雷达切到全周扫描并开始录制。先拿稳设备，App 按连续平稳的 IMU 数据倒数 3 秒，中途晃动会重新计时。Pi 随后启动 FAST-LIO2，收到首个有效位姿时，App 显示「可以移动，正在建图」。这时即可正常行走、转身和改变握持角度。

**行走。** 一帧点云中的各个点是在不同时刻测到的。FAST-LIO2 用 IMU 预测这段时间里的运动，结合逐点时间补偿扫描畸变，再把点与局部地图中的平面匹配，更新位姿和地图。手机接收的是用于现场观察的轻量点云。Pi 同时记录原始观测、配准点云和位姿，停止后从录包生成交付文件。[实机使用的 FAST-LIO2 与驱动版本](https://github.com/AkiyamaYukina/mid360_agras_t100_lidar_driver/tree/2669053d7fb615bfea22bc39a3a37c83edb14f54)

**停止。** Pi 将雷达切回上电时的受限扫描状态，并回读检查。导出程序结合 IMU 和同期位姿，在建图坐标系 `camera_init` 中估计本次扫描的竖直方向，优先用平稳片段，必要时用轨迹补偿运动加速度。点云、轨迹位置和姿态共用同一个旋转，得到 +Z 朝上的 `map`。支架标称的 20° 前倾只描述机械安装角。若竖直方向无法可靠估计，Pi 保留录包并报告导出失败。[调平实现](pi/gravity_frame.py) · [停扫与回放行为](pi/使用说明.md)

| 完整扫描包中的文件 | 内容与用途 |
| --- | --- |
| `map.pcd` | 供三维重定位使用的地图，单位为米。每点含 `x y z intensity t`，其中 `t` 是相对首帧的秒数。实扫从 5 cm 体素开始选点，为控制内存和点数，较大地图会自动增大体素。 |
| `trajectory.csv` | 与 PCD 对齐的机体轨迹，每行含时间、位置和姿态四元数 `qx qy qz qw`。 |
| `map.yaml`、`map.pgm` | 二维地图。解压在同一目录，地图加载器打开 `map.yaml` 即可。YAML 中的原点将栅格对齐到 PCD 的 `map`。 |
| `grid.json` | 本次二维图使用的分辨率、净高、地面估计和生成统计。 |
| `bag/` | 可重新处理的 ROS 2 录包。包含原始 `/livox/lidar`、`/livox/imu`，也包含建图输出 `/cloud_registered` 和 `/Odometry`。 |
| `scan.json` | 当次采集与导出信息。用录包另做二维栅格时，将 `map_preview.frame.T_map_from_camera_init` 同时用于配准点云和对应位姿，即可沿用 PCD 的坐标系。 |

**二维图在 Pi 上生成。** 实扫期间，手机的二维视图随观测更新。停扫时 Pi 用录包中的逐帧配准点云和最终的调平变换生成交付图。默认每格 5 cm，净高按离当地地面 25 cm 判断。这个净高取自 RMUL 2027 规则手册图 3‑8 中隧道板下的标称尺寸。白色表示观测支持通行，黑色表示这一高度内有障碍，灰色表示证据不足。二维净高只影响栅格，PCD 仍包含顶部结构。[官方规则手册，第 25 页](https://bbs.robomaster.com/wiki/20204847/1969150)

电脑用于可选的后处理。如果绕一圈回到同一面墙时，两遍点云出现错位，可以从完整 ZIP 检查重访、修正轨迹，再用同一条轨迹重建 PCD 和二维图。需要三维占据树时也可以从 ZIP 离线生成 OctoMap。[从 ZIP 做离线回环](docs/离线回环.md) · [OctoMap 使用说明](tools/octomap/README.md)

## 从零部署

实机组合为带风扇铝盒的树莓派 5（4 GB）、T100 雷达及专用电源/以太网线束、Android 手机。准备一张空白系统卡、可以联网的电脑，以及有此仓库读取权限的账号。完整指南按实际安装顺序给出了可复制的命令和每一步的成功标志。[从空白系统到第一次实扫](docs/部署.md)

| 顺序 | 操作 | 完成标志 |
| --- | --- | --- |
| 1 | 给 Pi 写入 Ubuntu Server 24.04 LTS 的 Raspberry Pi 64 位镜像，联网安装 ROS 2 Jazzy。 | `dpkg --print-architecture` 输出 `arm64`，可运行 `ros2`。 |
| 2 | 取得本仓库，按固定提交编译雷达驱动与 FAST-LIO2。 | ROS 能找到 `mid360_agras_node` 和 `fastlio_mapping`。 |
| 3 | 配置雷达网口与手机热点，安装采集和预览两个用户服务。 | 手机连接热点后，用浏览器访问 `http://10.42.75.1:31882/status` 可看到状态。 |
| 4 | 安装 Android APK，录一次短程实扫。 | 等到「可以移动」再走，停止后看到「手机已保存」，打开 ZIP 可找到上表四项。 |

已装好的设备可直接从第 4 步开始。手机默认把完整包保存在 `Download/T100/`，Pi 上的原件在 `~/t100-scans/<扫描编号>/scan.zip`。App 的「回放」会列出 Pi 当前保留的实扫录包。[Android 安装包](android/T100-Scan.apk)

## 仓库导航

| 位置 | 从这里找什么 |
| --- | --- |
| [hardware/](hardware/) | 当前 Pi 5 总装、离线三维预览、拓竹 A1 打印工程、紧固件清单。 |
| [pi/](pi/) | 雷达控制、实扫、预览、ROS 录包、点云与轨迹导出，以及 systemd 服务。 |
| [android/](android/) | 手机 App 源码、构建脚本和可直接安装的 APK。 |
| [tools/offline/](tools/offline/) | 在电脑上从原始录包用 KISS-ICP 另行重建地图的工具与说明，也可下载[工具包 ZIP](tools/T100-Map-Tools.zip)。 |
| [docs/](docs/) | 从零部署、扫描方法与实测验收记录。 |

硬件基线与软件版本的变动可查阅[变更记录](CHANGELOG.md)。
