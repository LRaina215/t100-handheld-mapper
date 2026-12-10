# Pi 端采集与建图服务

Pi 上运行两个用户服务。开机时它们等待热点网关就绪，手机点击「开始实扫」时才启动雷达驱动、录包和 FAST-LIO2。[安装两个服务](../docs/部署.md) · [实扫、停扫与回放说明](使用说明.md)

| 程序 | 职责 |
| --- | --- |
| [capture.py](capture.py) | 提供扫描、停止、回放和录包下载接口，管理驱动、FAST-LIO2 和 rosbag2 进程。 |
| [bridge.py](bridge.py) | 将配准点云和轨迹整理为手机可实时接收的预览。已保存地图的读取见 [saved_view.py](saved_view.py)。 |
| [grid.py](grid.py) | 实扫时按地面和净高生成二维预览，停扫后用录包的全部配准帧和交付 PCD 的调平方向输出 PGM、YAML。 |
| [stream_health.py](stream_health.py) · [radar_standby.py](radar_standby.py) | 前者监视雷达、IMU 和位姿，提供启动静止计时。后者在停扫后恢复并检查本机的受限扫描。 |
| [bag_to_pcd.py](bag_to_pcd.py) · [gravity_frame.py](gravity_frame.py) | 从录包导出点云和轨迹，实扫时将两者统一变换到 +Z 朝上的地图坐标系。 |

驱动与 FAST-LIO2 在部署时从锁定的上游提交构建，Jazzy 编译补丁为 [fast-lio-jazzy.patch](fast-lio-jazzy.patch)。此前用于单项升级旧设备的脚本集中在 [legacy/](legacy/)。
