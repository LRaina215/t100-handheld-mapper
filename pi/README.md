# Pi 端采集与建图服务

Pi 上运行两个用户服务。开机时它们等待热点网关就绪，手机点击「开始实扫」时才启动雷达驱动、录包和 FAST-LIO2。[安装两个服务](../docs/部署.md) · [实扫、停扫与回放说明](使用说明.md)

| 程序 | 职责 |
| --- | --- |
| [capture.py](capture.py) | 提供扫描、停止、回放和录包下载接口，管理驱动、FAST-LIO2 和 rosbag2 进程。 |
| [bridge.py](bridge.py) | 将配准点云和轨迹整理为手机可实时接收的预览。已保存地图的读取见 [saved_view.py](saved_view.py)。 |
| [ground.py](ground.py) | 根据多帧配准点云与同步位姿拟合地面。树莓派和工作台共用，详见[原理与测试](../docs/地面高度估计.md)。 |
| [grid.py](grid.py) | 实扫时按地面和净高生成二维预览，停扫后用录包的全部配准帧和交付 PCD 的调平方向输出 PGM、YAML。 |
| [stream_health.py](stream_health.py) · [radar_standby.py](radar_standby.py) | 前者监视雷达、IMU 和位姿，提供启动静止计时。后者在停扫后恢复并检查本机的受限扫描。 |
| [bag_to_pcd.py](bag_to_pcd.py) · [gravity_frame.py](gravity_frame.py) | 从录包导出点云和轨迹，实扫时将两者统一变换到 +Z 朝上的地图坐标系。 |

驱动与 FAST-LIO2 在部署时从锁定的上游提交构建，Jazzy 编译补丁为 [fast-lio-jazzy.patch](fast-lio-jazzy.patch)。此前用于单项升级旧设备的脚本集中在 [legacy/](legacy/)。

## 从外部 Livox 录包重建地图

按[部署说明第 5 节](../docs/部署.md#5-安装-pi-服务)安装当前版本的脚本。准备一个含 `metadata.yaml` 和完整 `.db3` 分片的 ROS 2 SQLite3 目录。录包要有 `/livox/lidar`（`livox_ros_driver2/msg/CustomMsg`）和 `/livox/imu`（`sensor_msgs/msg/Imu`），两者时间戳需同步。FAST-LIO2 使用本机的 MID-360 参数，其他传感器组合须先核对雷达与 IMU 的外参。

**在手机查看建图过程并下载结果**。在 Pi 上执行以下命令，把 `bag` 换成实际录包目录。

```bash
tool="$HOME/t100-replay/mobile/pi/offline_scan.py"
bag="$HOME/recordings/Office1-hall"
python3 "$tool" "$bag" --register --title "办公室走廊"
```

手机连上 Pi 后打开「回放」，选择登记的标题。Pi 在现有采集服务中播放原始点云与 IMU，重新运行 FAST-LIO2，回放结束后可从「录包」下载新 ZIP。登记只保存本地索引。手机通过编号选择录包，不能传入 Pi 文件路径。分片缺失或录包更改后，入口会隐藏，重新登记即可。运行 `python3 "$tool" "$bag" --unregister` 可移除菜单项，原录包和已生成的地图都会保留。

**只在 Pi 上离线重建**。若无需手机预览，指定一个新的空目录。命令使用独立的 ROS 域 76，采集和预览服务继续在域 75 运行。它不会连接雷达，也不会把结果加入手机的录包列表。

```bash
source /opt/ros/jazzy/setup.bash
source "$HOME/t100-replay/t100-driver/ros2_ws/install/setup.bash"
python3 "$tool" "$bag" --output "$HOME/maps/office-test"
```

两种入口默认处理整包，可加 `--seconds 30` 只处理前 30 秒。独立命令最后打印 `<输出目录>/<扫描编号>/scan.zip`。其中包含重录的原始话题、配准点云和位姿，以及统一调平的 `map.pcd`、`trajectory.csv`、`map.pgm`、`map.yaml`、`grid.json` 与 `scan.json`。若输入缺少稳定的重力观测或可辨认的地面，检查扫描目录的 `export.log` 和 `grid.log`。
