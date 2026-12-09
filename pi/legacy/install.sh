#!/bin/sh
set -eu
src=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
dest="$HOME/t100-replay/mobile/pi"
target="$dest/capture.py"
driver="$HOME/t100-replay/t100-driver/tools/mid360_fov.py"
service=t100-capture.service
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
work=$(mktemp -d "$dest/.standby-install.XXXXXX")
trap 'rm -rf "$work"' EXIT
cp -p "$target" "$work/capture.py"
cp "$src/../radar_standby.py" "$work/radar_standby.py"
if ! patch --reverse --dry-run --force --fuzz=0 --quiet -d "$work" -p1 < "$src/capture-standby.patch" >/dev/null 2>&1; then
    patch --batch --forward --fuzz=0 -d "$work" -p1 < "$src/capture-standby.patch"
fi
python3 -m py_compile "$work/capture.py" "$work/radar_standby.py"
python3 - "$driver" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location('t100_driver_check', sys.argv[1])
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)
if not all(callable(getattr(driver.Lidar, name, None)) for name in ('read', 'write', 'set_state', 'read_state')) or 'roi_en' not in driver.UID:
    sys.exit('现有雷达驱动缺少待机控制接口')
PY
check_idle() {
    python3 - <<'PY'
import json, sys, urllib.request
with urllib.request.urlopen('http://10.42.75.1:31882/status', timeout=4) as r:
    state = json.load(r)['state']
if state not in ('ready', 'idle', 'failed'):
    sys.exit('设备正在工作，等这一轮扫描和保存结束后再安装。')
PY
}
check_idle
cp -p "$target" "$work/restore-capture.py"
if [ -f "$dest/radar_standby.py" ]; then
    cp -p "$dest/radar_standby.py" "$work/restore-radar.py"
fi
if ! cmp -s "$work/capture.py" "$target"; then
    cp -p "$target" "$work/prior-capture"
    mv "$work/prior-capture" "$dest/capture.before-radar-standby.py"
fi
# An active HTTP download can outlive the scan that produced it.
# Keep the old process serving its ZIP until the client has received the last byte.
server_pid=$(systemctl --user show -p MainPID --value "$service")
while python3 - "$server_pid" <<'PYTHON'
import os, sys
from pathlib import Path
root = Path.home() / 't100-scans'
for fd in Path('/proc', sys.argv[1], 'fd').glob('*'):
    try:
        path = Path(os.readlink(fd))
    except OSError:
        continue
    if path.name == 'scan.zip' and path.parent.parent == root:
        sys.exit(0)
sys.exit(1)
PYTHON
do
    sleep 5
done
check_idle
mv "$work/radar_standby.py" "$dest/radar_standby.py"
mv "$work/capture.py" "$target"
if systemctl --user restart "$service"; then
    for attempt in $(seq 1 25); do
        if curl -fsS --max-time 2 'http://10.42.75.1:31882/status' > /dev/null 2>&1; then
            echo '实扫服务已更新并恢复响应。'
            exit 0
        fi
        sleep 1
    done
fi
mv "$work/restore-capture.py" "$target"
if [ -f "$work/restore-radar.py" ]; then
    mv "$work/restore-radar.py" "$dest/radar_standby.py"
fi
systemctl --user restart "$service"
echo '更新后服务未恢复，已还原本次安装前的扫描控制程序。' >&2
exit 1
