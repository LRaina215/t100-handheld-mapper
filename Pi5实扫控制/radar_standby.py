"""Return this T100 to its measured boot scan pattern after live mapping."""

import importlib.util
import math
import socket
import struct
import time
from contextlib import closing
from pathlib import Path

DEVICE = '192.168.1.10'
POINT_PORT = 60001
# On this unit the two built-in windows leave 170 through 235 degrees empty.
# Ignore the edge bins for the check so a return on either boundary is harmless.
GAP_INTERIOR = set(range(175, 230, 5))


def local_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((DEVICE, 60000))
        return probe.getsockname()[0]


def observe_points(host, seconds=2.0):
    packets = 0
    seen = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as stream:
        stream.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 << 20)
        stream.bind((host, POINT_PORT))
        start = time.monotonic()
        deadline = start + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            stream.settimeout(remaining)
            try:
                data, peer = stream.recvfrom(2048)
            except socket.timeout:
                break
            if peer[0] != DEVICE or len(data) < 36 or data[0] != 1 or data[10] not in (1, 2):
                continue
            stride, fmt = (14, '<ii') if data[10] == 1 else (8, '<hh')
            count = min(int.from_bytes(data[5:7], 'little'), (len(data)-36) // stride)
            if not count:
                continue
            packets += 1
            # Rotate the subset so all return indices contribute over time.
            if packets % 4 == 0:
                for i in range((packets // 4) % 5, count, 5):
                    x, y = struct.unpack_from(fmt, data, 36 + stride*i)
                    if x or y:
                        seen.add(5 * int((math.degrees(math.atan2(y, x)) % 360) // 5))
        rate = round(packets / (time.monotonic() - start))
    missing = sorted(set(range(0, 360, 5)) - seen)
    # Sparse scenes and occupied ports cannot confirm the scan geometry.
    signature = (2700 <= rate <= 3500 and len(seen) >= 45
                 and not GAP_INTERIOR.intersection(seen)
                 and bool({155, 160, 165} & seen) and bool({235, 240, 245} & seen))
    return {'point_packets': packets, 'point_stream_active': bool(packets),
            'packets_per_second': rate, 'missing_azimuth_bins_deg': missing,
            'valid_echo_observed': bool(seen), 'boot_pattern_observed': signature}


def enter_standby(driver_file, host=None):
    spec = importlib.util.spec_from_file_location('t100_fov', driver_file)
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    with closing(driver.Lidar(DEVICE, timeout=.65)) as lidar:
        uid = driver.UID['roi_en']
        for attempt in (1, 2):
            # Enable the unit's two existing windows, then request the boot target.
            # Keep their angles and network destinations intact.
            roi_ack = lidar.write(uid, bytes([3]))
            mode_ack = lidar.set_state(2)
            time.sleep(.8)
            target = lidar.read_state()
            roi = lidar.read(uid, 1)
            verified = roi_ack == mode_ack == 0 and target == 2 and roi == 3
            if verified:
                break
    result = {'attempt': attempt, 'roi_ack': roi_ack, 'mode_ack': mode_ack,
              'target': target, 'roi_en': roi, 'restricted_confirmed': False}
    try:
        result.update(observe_points(host or local_address()))
    except OSError as exc:
        result.update(point_stream_active=None, observer_error=str(exc))
    if verified and result.get('boot_pattern_observed'):
        result.update(restricted_confirmed=True, detail='雷达已恢复上电时的受限扫描')
    elif verified:
        result['detail'] = '雷达已接受受限视场和待机设置，扫描特征未确认'
    else:
        result['detail'] = '雷达受限设置未确认，请检查雷达连接'
    return result


def stop_live_lidar(driver_file, host=None):
    try:
        return enter_standby(Path(driver_file), host)
    except Exception as exc:
        # Losing the sensor must not prevent the recorder from saving its data.
        return {'restricted_confirmed': False, 'detail': '雷达受限设置未确认', 'error': str(exc)}
