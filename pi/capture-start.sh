#!/usr/bin/env bash
set -e
source /opt/ros/jazzy/setup.bash
source "$HOME/t100-replay/t100-driver/ros2_ws/install/setup.bash"
export ROS_DOMAIN_ID=75 ROS_LOCALHOST_ONLY=1
while ! ip -4 -o address show dev wlan0 | grep -q ' 10\.42\.75\.1/'; do sleep 2; done
exec python3 "$(dirname "$0")/capture.py"
