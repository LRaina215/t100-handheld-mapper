#!/usr/bin/env bash
# Install the opt-in exporter flag and make live captures request it.
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
root="$HOME/t100-replay"
dest="$root/mobile/pi"
service=t100-capture.service
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
exec 9>"$root/.gravity-export-install.lock"
flock -x 9
work=$(mktemp -d "$root/.gravity-install.XXXXXX")
trap 'rm -rf -- "$work"' EXIT

files=(bag_to_pcd.py gravity_frame.py mobile/pi/capture.py)
mkdir -p "$work/new/mobile/pi" "$work/old/mobile/pi"
for file in "${files[@]}"; do
    if [[ -f "$root/$file" ]]; then cp -p "$root/$file" "$work/old/$file"; fi
done
cp -p "$root/bag_to_pcd.py" "$work/new/bag_to_pcd.py"
cp -p "$dest/capture.py" "$work/new/mobile/pi/capture.py"
cp "$src/../gravity_frame.py" "$work/new/gravity_frame.py"
apply_if_needed(){
    local dir=$1 patchfile=$2
    if ! patch --reverse --dry-run --force --fuzz=0 --quiet -d "$dir" -p1 < "$patchfile" >/dev/null 2>&1; then
        patch --batch --forward --fuzz=0 -d "$dir" -p1 < "$patchfile"
    fi
}
apply_if_needed "$work/new" "$src/bag_to_pcd-gravity.patch"
apply_if_needed "$work/new/mobile/pi" "$src/capture-gravity.patch"
python3 -m py_compile "$work/new/bag_to_pcd.py" "$work/new/gravity_frame.py" "$work/new/mobile/pi/capture.py"
if cmp -s "$work/new/bag_to_pcd.py" "$root/bag_to_pcd.py" &&
   cmp -s "$work/new/gravity_frame.py" "$root/gravity_frame.py" &&
   cmp -s "$work/new/mobile/pi/capture.py" "$dest/capture.py" &&
   systemctl --user is-active -q "$service"; then
    echo '已安装本版重力对齐导出。'
    exit 0
fi
idle(){
    curl -fsS --max-time 3 http://10.42.75.1:31882/status |
      python3 -c "import json,sys; sys.exit(0 if json.load(sys.stdin)['state'] in ('idle','ready','failed') else 1)"
}
idle || { echo '本次扫描或保存仍在运行。' >&2; exit 1; }
pid=$(systemctl --user show -p MainPID --value "$service")
while ls -l "/proc/$pid/fd" | grep -F "$HOME/t100-scans/" | grep -Fq '/scan.zip'; do sleep 3; done
idle || { echo '设备刚开始新的扫描，请在空闲时安装。' >&2; exit 1; }
# Publish dependencies before the capture entry point. Keep backups across the
# restart so a service failure restores the entire set.
rollback(){
    trap - ERR HUP INT TERM
    for file in "${files[@]}"; do
        if [[ -e "$work/old/$file" ]]; then
            mv -f "$work/old/$file" "$root/$file"
        else
            rm -f -- "$root/$file"
        fi
    done
    systemctl --user restart "$service"
    exit 1
}
trap rollback ERR HUP INT TERM
for file in gravity_frame.py bag_to_pcd.py mobile/pi/capture.py; do
    mv -f "$work/new/$file" "$root/$file"
done
systemctl --user restart "$service"
for _ in {1..25}; do
    if curl -fsS --max-time 2 http://10.42.75.1:31882/status >/dev/null 2>&1; then
        trap - ERR HUP INT TERM
        echo '实扫默认重力对齐已安装，服务已恢复。'
        exit 0
    fi
    sleep 1
done
rollback
