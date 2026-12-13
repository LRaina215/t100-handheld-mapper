"""Build a ground-relative 2-D occupancy grid from leveled registered LiDAR frames."""
import argparse
from collections import deque
import json
import math
from pathlib import Path
import struct
import sys
import time
import zlib

import numpy as np

if not Path(__file__).with_name('scan_input.py').exists():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/octomap'))
from scan_input import CLOUD, ODOM, cloud_xyz, map_frame, sensor_origin, stamp_ns
from gravity_frame import apply_quaternion
from ground import GroundEstimator, height_at, protect_steps, relative_frame, validated_model

FREE, UNKNOWN, OCCUPIED = 254, 205, 0
RANGE_M = 12.
GROUND_SPAN = .30  # local floor patches around the initial level, single-storey survey
GROUND_TOL = .07   # admissible change between adjacent local floor patches
MIN_OBSTACLE_M = .04   # reject floor thickness/noise in the occupancy test


def atomic_file(path, data):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def png_bytes(pixels, geometry=None):
    def chunk(kind, payload):
        return (struct.pack('>I', len(payload)) + kind + payload
                + struct.pack('>I', zlib.crc32(kind + payload)))
    rows, cols = pixels.shape
    raw = np.zeros((rows, cols + 1), dtype=np.uint8)
    raw[:, 1:] = pixels
    metadata = b''
    if geometry is not None:
        metadata = chunk(b'tEXt', b'T100-Grid\x00' + json.dumps(geometry, separators=(',', ':')).encode('ascii'))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', cols, rows, 8, 0, 0, 0, 0))
            + metadata + chunk(b'IDAT', zlib.compress(raw.tobytes(), 2)) + chunk(b'IEND', b''))


def initial_floor(origin, xyz):
    # A near, horizontal surface below the handheld sensor must be observed across
    # several distinct XY patches. A low point on a chair leg is not a floor estimate.
    local = xyz - origin
    radial = np.square(local[:, :2]).sum(axis=1)
    use = (radial < 4.5**2) & (local[:, 2] < -.35) & (local[:, 2] > -2.3)
    sample = xyz[use]
    if len(sample) < 25:
        return None
    patches = np.floor(sample / [.25, .25, .05]).astype(np.int32)
    unique = np.unique(patches, axis=0)
    levels, counts = np.unique(unique[:, 2], return_counts=True)
    low_z = np.quantile(sample[:, 2], .06)
    supported = levels[(counts >= max(10, counts.max() * .30)) & (levels*.05 <= low_z + .06)]
    if not len(supported):
        return None
    level = supported[0]
    return float(np.median(sample[np.abs(patches[:, 2] - level) <= 1, 2]))


def consensus_floor(candidates):
    """Choose the lowest repeatedly observed floor; a single low return cannot set it."""
    if not candidates:
        return None
    values = np.sort(candidates)
    required = max(1 if len(values) <= 2 else 3, math.ceil(len(values)*.08))
    for low in values:
        near = values[(values >= low) & (values <= low+.075)]
        if len(near) >= required:
            center = np.median(near)
            # Re-centre within the supported surface, avoiding a bias towards
            # the bottom edge of a slightly sloped floor's distribution.
            for _ in range(2):
                center = np.median(values[np.abs(values-center) <= .09])
            return float(center)
    return None


class FloorEstimator(GroundEstimator):
    """Support a sparse provisional preview while accumulating plane evidence."""
    def estimate(self):
        model = self.estimate_model()
        return model['reference'][2] if model else self.provisional()

    def provisional(self):
        # A short scan can contain too few non-collinear patches to fit a
        # plane. Never use this provisional scalar in a packaged map.
        window, candidates = [], []
        for origin, points in self.samples:
            z = initial_floor(origin, points)
            if z is not None:
                candidates.append(z)
            d2 = np.sum((points[:, :2]-origin[:2])**2, axis=1)
            far = points[(d2 >= 4.5**2) & (d2 <= RANGE_M**2) & (points[:, 2] < origin[2]-.35)]
            window.append((origin[:2], far))
        near = consensus_floor(candidates)
        if near is not None and len(candidates) >= len(window)*.2:
            return near
        if len(window) < 3:
            return near
        # Mask a 0.5 m corridor on a 10 cm lattice. This only selects observed
        # heights to estimate the reference; the path never writes free cells.
        path, clouds = zip(*window)
        x, y = np.rint(np.asarray(path)*10).astype(np.int64).T
        dx, dy = np.mgrid[-5:6, -5:6]
        disc = dx*dx + dy*dy <= 25
        offsets = dx[disc]*2**32 + dy[disc]
        corridor = np.unique((x*2**32+y)[:, None] + offsets)
        points = np.concatenate(clouds)
        x, y = np.rint(points[:, :2]*10).astype(np.int64).T
        points = points[np.isin(x*2**32+y, corridor)]
        if len(points) < 12:
            return near
        # Give each 20 cm patch one vote. Repeated wall or clutter returns
        # from a stationary scanner must not outweigh the traversed surface.
        patches, index = np.unique(np.floor(points[:, :2]/.20), axis=0, return_inverse=True)
        lows = np.full(len(patches), np.inf)
        np.minimum.at(lows, index.ravel(), points[:, 2])
        center = float(np.median(lows))
        if (np.count_nonzero(np.abs(lows-center) <= GROUND_TOL) >= 12
                and (near is None or center < near - GROUND_SPAN/2)):
            return center
        return near


class Grid:
    """Accumulate observed returns and ray heights in two 64-bit words per XY cell."""
    def __init__(self, resolution=.05, height=.25, floor_z=None, low=MIN_OBSTACLE_M, ground_model=None):
        self.ground_model = validated_model(ground_model) if ground_model is not None else None
        if self.ground_model is not None:
            floor_z = self.ground_model["reference"][2]
        if not (.02 <= resolution <= .25 and .20 <= height <= 3. and
                (floor_z is None or math.isfinite(floor_z))):
            raise ValueError('支持 0.02–0.25 m 栅格、0.20–3.00 m 净高和有限的地面高度')
        if not 0 <= low < height:
            raise ValueError('障碍下限应为非负数且小于净高')
        self.low = float(low)
        self.resolution = float(resolution)
        self.height = float(height)
        self.floor_z = floor_z
        self.floor_source = 'recording' if ground_model else ('manual' if floor_z is not None else 'auto')
        self.bands = max(3, round(height / max(.025, (height + 2 * GROUND_SPAN + .25)/60)))
        self.dz = height / self.bands
        self.patch = max(2, round(.40 / resolution))
        self.block = self.patch * 16
        self.x0 = self.y0 = 0
        self.hits = self.clear = None
        # Store the extremal hit heights in horizontal slabs. Each slab is thinner
        # than the tested clearance interval, so these two heights decide exactly
        # whether that slab contains a return in [floor + min_obstacle, floor + height).
        self.slab_mm = min(120, round(height*400), max(1, round((height-low)*1000)))
        self.slab_base_mm = max(0, round(low*1000)-self.slab_mm) - math.ceil(GROUND_SPAN*1000)-self.slab_mm
        self.nslabs = math.ceil((1000*(height+GROUND_SPAN)-self.slab_base_mm)/self.slab_mm)+1
        self.hit_min = self.hit_max = None
        self.floor_sum = self.floor_count = None
        self.frames = self.input_frames = 0
        self.initial_frames = deque(maxlen=50)
        self.estimator = FloorEstimator()
        # Keep the frame of previously recorded rays fixed, even if the live
        # surface fit changes. Re-slice the bit fields at the updated heights.
        self._storage_model = self.ground_model

    def extend(self, origin):
        # Pad in blocks so long scans do not copy the map on every step.
        b = self.block
        lo = np.floor((origin[:2] - RANGE_M) / self.resolution / b).astype(int) * b
        hi = (np.floor((origin[:2] + RANGE_M) / self.resolution / b).astype(int) + 1) * b
        x0, y0 = self.x0, self.y0
        if self.hits is not None:
            h, w = self.hits.shape
            lo = np.minimum(lo, (x0, y0))
            hi = np.maximum(hi, (x0+w, y0+h))
            if tuple(lo) == (x0, y0) and tuple(hi) == (x0+w, y0+h):
                return
        w, h = hi - lo
        if int(w)*int(h) > 16_000_000:
            raise ValueError('地图范围超出 Pi 栅格内存预算，请检查轨迹或提高像素边长')
        new_hits = np.zeros((h, w), np.uint64)
        new_clear = np.zeros_like(new_hits)
        lower = np.full((self.nslabs, h, w), 32767, np.int16)
        upper = np.full((self.nslabs, h, w), -32768, np.int16)
        sums = np.zeros((self.ground_bins, h//self.patch, w//self.patch), np.float64)
        counts = np.zeros_like(sums, dtype=np.uint32)
        if self.hits is not None:
            ys, xs = y0-lo[1], x0-lo[0]
            h0, w0 = self.hits.shape
            new_hits[ys:ys+h0, xs:xs+w0] = self.hits
            new_clear[ys:ys+h0, xs:xs+w0] = self.clear
            lower[:, ys:ys+h0, xs:xs+w0] = self.hit_min
            upper[:, ys:ys+h0, xs:xs+w0] = self.hit_max
            ys, xs, h0, w0 = (v//self.patch for v in (ys, xs, h0, w0))
            sums[:, ys:ys+h0, xs:xs+w0] = self.floor_sum
            counts[:, ys:ys+h0, xs:xs+w0] = self.floor_count
        self.x0, self.y0 = map(int, lo)
        self.hits, self.clear = new_hits, new_clear
        self.hit_min, self.hit_max = lower, upper
        self.floor_sum, self.floor_count = sums, counts

    def record(self, bitmap, x, y, z):
        iz = np.floor((z - self.z0 + 1e-7) / self.dz).astype(np.int32)
        use = (iz >= 0) & (iz < 64)
        ix = np.floor(x[use] / self.resolution).astype(np.int32) - self.x0
        iy = np.floor(y[use] / self.resolution).astype(np.int32) - self.y0
        flags = np.left_shift(np.uint64(1), iz[use].astype(np.uint64))
        np.bitwise_or.at(bitmap, (iy, ix), flags)

    def add(self, origin, xyz):
        origin = np.asarray(origin, dtype=np.float64)
        xyz = np.asarray(xyz)
        self.input_frames += 1
        if self.floor_source == 'auto' and (self.input_frames-1) % 5 == 0:
            self.estimator.observe(origin, xyz)
            # Only refit occasionally during live preview. A final pass uses
            # the complete recording and a single consistent surface.
            n = self.estimator.frames
            if n <= 3 or n % (5 if n <= 30 else 15) == 0:
                model = self.estimator.estimate_model()
                revised = model['reference'][2] if model else (
                    self.estimator.provisional() if self.ground_model is None else None)
                if revised is not None:
                    # Rebase only if a provisional surface is outside the
                    # representable band (e.g. a tabletop instead of ground).
                    if self.floor_z is None or abs(revised-self.floor_z) >= GROUND_SPAN-1e-6:
                        self.floor_z = revised
                        self._storage_model = model
                        self.hits = self.clear = self.hit_min = self.hit_max = None
                        self.floor_sum = self.floor_count = None
                        self.frames = 0
                    self.ground_model = model
        if self.floor_z is None or self.initial_frames:
            self.initial_frames.append((origin.copy(), xyz.astype(np.float32, copy=True)))
            if self.floor_z is None:
                return
            for first_origin, first_xyz in self.initial_frames:
                self._insert(first_origin, first_xyz)
            self.initial_frames.clear()
        else:
            self._insert(origin, xyz)

    def _insert(self, origin, xyz):
        if self._storage_model is not None:
            # Keep our bit field centred at the reference height. The sensor
            # and endpoints must be expressed in the same coordinate system.
            origin, xyz = relative_frame(self._storage_model, origin, xyz)
            origin[2] += self.floor_z
            xyz[:, 2] += self.floor_z
        self.z0 = self.floor_z - math.ceil((GROUND_SPAN+.1) / self.dz) * self.dz
        self.ground_bins = math.ceil((self.floor_z + GROUND_SPAN - self.z0)/self.dz)+1
        self.extend(origin)
        delta = xyz - origin
        distance = np.hypot(delta[:, 0], delta[:, 1])
        near = (distance <= RANGE_M) & (distance > .10)
        hits = xyz[near]
        self.record(self.hits, hits[:, 0], hits[:, 1], hits[:, 2])
        # Relative millimetres keep the exact ceiling boundary even when the
        # local surface is shifted relative to the starting vertical bin edges.
        z_mm = np.rint((hits[:, 2]-self.floor_z)*1000).astype(np.int32)
        slab = (z_mm - self.slab_base_mm)//self.slab_mm
        valid = (slab >= 0) & (slab < self.nslabs)
        ix = np.floor(hits[:, 0]/self.resolution).astype(np.int32)-self.x0
        iy = np.floor(hits[:, 1]/self.resolution).astype(np.int32)-self.y0
        indices = (slab[valid], iy[valid], ix[valid])
        np.minimum.at(self.hit_min, indices, z_mm[valid])
        np.maximum.at(self.hit_max, indices, z_mm[valid])
        level = np.floor((hits[:, 2]-self.z0+1e-7)/self.dz).astype(np.int32)
        valid = (level >= 0) & (level < self.ground_bins)
        patches = (level[valid], iy[valid]//self.patch, ix[valid]//self.patch)
        np.add.at(self.floor_sum, patches, z_mm[valid])
        np.add.at(self.floor_count, patches, 1)

        # Evenly subsample beams for free-space tracing; persist every near endpoint
        # above so a thin obstacle is not lost when its free-space ray is skipped.
        step = self.resolution * .8
        valid = distance > step
        lengths = distance[valid]
        rays = delta[valid]
        limit = np.minimum(RANGE_M, lengths - step*.5)
        slope = rays[:, 2] / lengths
        high_z = self.floor_z + GROUND_SPAN + self.height
        # Trace only the part of the beam crossing the grid's active height range.
        flat = np.abs(slope) < 1e-8
        safe_slope = np.where(flat, 1., slope)
        a, b = (self.z0-origin[2])/safe_slope, (high_z-origin[2])/safe_slope
        start = np.maximum(.5*step, np.minimum(a, b))
        end = np.minimum(limit, np.maximum(a, b))
        start[flat] = .5*step
        end[flat] = limit[flat] if self.z0 <= origin[2] <= high_z else 0.
        candidates = np.flatnonzero(start < end)
        stride = max(1, math.ceil(len(candidates)/512))
        selected = candidates[self.frames % stride::stride]
        if len(selected):
            spans = end[selected]-start[selected]
            offsets = np.arange(0., spans.max(), step)
            row, col = np.nonzero(offsets[None, :] < spans[:, None])
            idx = selected[row]
            fraction = (start[idx]+offsets[col]) / lengths[idx]
            self.record(self.clear, origin[0] + fraction*rays[idx, 0],
                        origin[1] + fraction*rays[idx, 1], origin[2] + fraction*rays[idx, 2])
        self.frames += 1

    def raster(self):
        if self.hits is None:
            raise ValueError('尚未识别到地面，请扫描脚边开阔地面或指定 floor-z')
        hits, rays = self.hits, self.clear
        p = self.patch
        rows, cols = hits.shape
        levels = np.arange(math.floor((self.floor_z-GROUND_SPAN-self.z0)/self.dz),
                           math.ceil((self.floor_z+GROUND_SPAN-self.z0)/self.dz)+1)
        def counts_in_patches(level):
            seen = (hits & np.uint64(1 << int(level))) > 0
            return seen.reshape(rows//p, p, cols//p, p).sum(axis=(1, 3), dtype=np.uint16)
        counts = np.stack([counts_in_patches(i) for i in levels])
        # Lowest broadly observed surface in a local 40 cm patch. Refuse isolated
        # returns on a wall as a substitute for a patch of floor.
        support = counts >= np.maximum(max(3, math.ceil(p*p*.12)), counts.max(axis=0)*.35)
        observed = support.any(axis=0)
        floor = levels[np.argmax(support, axis=0)]
        # A patch substantially above its neighbours is an obstacle/step until a
        # gradual connection to it can be observed. Anchor to the measured floor.
        expected = 0.
        if self.ground_model is not None and self.ground_model is not self._storage_model:
            x = (self.x0 + (np.arange(cols//p)+.5)*p) * self.resolution
            y = (self.y0 + (np.arange(rows//p)+.5)*p)[:, None] * self.resolution
            datum = height_at(self._storage_model, x, y) if self._storage_model else self.floor_z
            expected = height_at(self.ground_model, x, y) - datum
        stable = observed & (np.abs(self.z0+floor*self.dz-self.floor_z-expected) <= GROUND_TOL)
        for _ in range(int(GROUND_SPAN/self.dz)+2):
            grow = stable.copy()
            for dy, dx in ((0,1),(1,0)):
                here = (slice(dy, None), slice(dx, None))
                there = (slice(None, -dy or None), slice(None, -dx or None))
                allowed = np.abs(floor[here]-floor[there])*self.dz <= GROUND_TOL
                grow[here] |= allowed & stable[there]
                grow[there] |= allowed & stable[here]
            grow &= observed
            if np.array_equal(grow, stable):
                break
            stable = grow
        py, px = np.indices(floor.shape)
        mean_mm = self.floor_sum[floor,py,px] / np.maximum(1,self.floor_count[floor,py,px])
        if self.ground_model is not None:
            # A flat object can occupy a whole 40 cm patch. A single patch
            # cannot promote a return in the obstacle band to a new floor.
            # A genuine higher landing is already part of the fitted model.
            tolerance = min(35, max(1, round(self.low*1000)))
            stable &= np.abs(np.rint(mean_mm - expected*1000)) < tolerance
        local_mm = np.where(stable, np.rint(mean_mm), np.rint(expected*1000)).astype(np.int32)
        local_mm = local_mm.repeat(p, 0).repeat(p, 1)
        min_hit = local_mm + round(self.low*1000)
        max_hit = local_mm + round(self.height*1000)
        occupied = np.zeros(hits.shape, bool)
        for lo, hi in zip(self.hit_min, self.hit_max):
            occupied |= (lo < max_hit) & (hi >= min_hit)
        ref = round((self.floor_z-self.z0)/self.dz)
        floor = np.where(stable, floor, ref).repeat(p, 0).repeat(p, 1).astype(np.uint64)
        stable = stable.repeat(p, 0).repeat(p, 1)
        # Bin i registers returns in [i*dz, (i+1)*dz). All height masks are
        # evaluated relative to the local floor bin for this pixel.
        rel_rays = rays >> floor
        low = max(1, math.ceil(self.low / self.dz))
        top = self.bands
        mid = (low + top)//2
        lower = np.uint64((1 << mid) - (1 << low))
        upper = np.uint64((1 << top) - (1 << mid))
        # Floor returns within one bin of the inferred floor; interpolate at most
        # one pixel sideways so a local drop or a largely unseen floor stays unknown.
        floor_hit = ((hits >> (floor-1)) & np.uint64(7)) != 0
        floor_near = floor_hit.copy()
        floor_near[1:, :] |= floor_hit[:-1, :]
        floor_near[:-1, :] |= floor_hit[1:, :]
        floor_near[:, 1:] |= floor_hit[:, :-1]
        floor_near[:, :-1] |= floor_hit[:, 1:]
        free = stable & floor_near & ((rel_rays & lower) != 0) & ((rel_rays & upper) != 0)
        grid = np.full(hits.shape, UNKNOWN, np.uint8)
        grid[free] = FREE
        grid[occupied] = OCCUPIED
        seen_y, seen_x = np.nonzero(grid != UNKNOWN)
        if not len(seen_y):
            raise ValueError('该高度带暂无足够观测以生成二维图')
        x0, x1 = seen_x.min(), seen_x.max()+1
        y0, y1 = seen_y.min(), seen_y.max()+1
        origin = [(self.x0+int(x0))*self.resolution, (self.y0+int(y0))*self.resolution, 0.]
        pixels = np.flipud(grid[y0:y1, x0:x1])
        return protect_steps(pixels, origin, self.resolution, self.ground_model), origin

    def write(self, folder, transform, scan_id):
        grid, origin = self.raster()
        rows, cols = grid.shape
        folder = Path(folder)
        atomic_file(folder/'map.pgm', f'P5\n{cols} {rows}\n255\n'.encode() + grid.tobytes())
        yaml = (f'image: map.pgm\nmode: trinary\nresolution: {self.resolution}\n'
                f'origin: {json.dumps(origin)}\nnegate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.196\n')
        atomic_file(folder/'map.yaml', yaml.encode())
        report = dict(scan_id=scan_id, frame='map', T_map_from_camera_init=np.asarray(transform).tolist(),
                      resolution_m=self.resolution, height_m=self.height, floor_z_m=self.floor_z,
                      floor_source=self.floor_source, floor_patch_step_m=GROUND_TOL, minimum_obstacle_m=self.low,
                      local_ground_span_m=GROUND_SPAN, max_range_m=RANGE_M,
                      input_frames=self.input_frames, mapped_frames=self.frames, grid_origin=origin,
                      shape_rows_cols=[rows, cols], cells={name: int(np.count_nonzero(grid == value))
                      for name, value in [('occupied', OCCUPIED), ('free', FREE), ('unknown', UNKNOWN)]})
        if self.ground_model is not None:
            report['ground_model'] = self.ground_model
        atomic_file(folder/'grid.json', (json.dumps(report, indent=2)+'\n').encode())
        atomic_file(folder/'live-grid.png', png_bytes(grid))
        return report


def odom_values(msg):
    if msg.header.frame_id != 'camera_init' or msg.child_frame_id != 'body':
        raise ValueError('里程计坐标系与本机 FAST-LIO2 不符')
    p, q = msg.pose.pose.position, msg.pose.pose.orientation
    return np.array([p.x, p.y, p.z]), np.array([q.x, q.y, q.z, q.w])


def native_frames(bag, transform, stride=1):
    from rclpy.serialization import deserialize_message
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import PointCloud2
    import rosbag2_py as rb

    def messages(topic, typ, every=1):
        reader = rb.SequentialReader()
        reader.open(rb.StorageOptions(uri=str(bag), storage_id='sqlite3'), rb.ConverterOptions('cdr','cdr'))
        reader.set_filter(rb.StorageFilter(topics=[topic]))
        index = 0
        while reader.has_next():
            _, raw, _ = reader.read_next()
            if index % every == 0:
                yield deserialize_message(raw, typ)
            index += 1

    rot, shift = transform[:3, :3], transform[:3, 3]
    origins = {stamp_ns(m.header): rot @ sensor_origin(*odom_values(m)) + shift for m in messages(ODOM, Odometry)}
    for m in messages(CLOUD, PointCloud2, stride):
        origin = origins.get(stamp_ns(m.header))
        if origin is None or m.header.frame_id != 'camera_init':
            raise ValueError('配准点云与位姿未在同一坐标系按帧配对')
        yield origin, cloud_xyz(m) @ rot.T + shift


def live(folder, grid):
    import rclpy
    from geometry_msgs.msg import QuaternionStamped
    from nav_msgs.msg import Odometry
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import PointCloud2

    rclpy.init()
    node = rclpy.create_node('t100_live_grid')
    poses, clouds, alignments = {}, {}, {}
    rendered = 0
    initial_floor_z = grid.floor_z
    active_alignment = None

    def pair(stamp):
        if stamp in poses and stamp in clouds and stamp in alignments:
            origin, msg, rotation = poses.pop(stamp), clouds.pop(stamp), alignments.pop(stamp)
            grid.add(rotation @ origin, cloud_xyz(msg) @ rotation.T)
        for pending in (poses, clouds, alignments):
            while len(pending) > 12:
                del pending[next(iter(pending))]

    def on_pose(msg):
        if msg.header.frame_id != 'camera_init' or msg.child_frame_id != 'body':
            return
        stamp = stamp_ns(msg.header)
        poses[stamp] = sensor_origin(*odom_values(msg))
        pair(stamp)

    def on_cloud(msg):
        if msg.header.frame_id == 'camera_init':
            stamp = stamp_ns(msg.header)
            clouds[stamp] = msg
            pair(stamp)

    def on_alignment(msg):
        nonlocal active_alignment, grid, rendered
        if msg.header.frame_id != 'camera_init':
            return
        q = msg.quaternion
        stamp = stamp_ns(msg.header)
        alignment = (q.x, q.y, q.z, q.w)
        if active_alignment is not None and active_alignment != alignment:
            # A restarted preview publisher can choose a new level frame.
            # Never accumulate rays measured in different frames in one grid.
            grid = Grid(grid.resolution, grid.height, initial_floor_z)
            rendered = 0
            alignments.clear()
            (folder/'live-grid.png').unlink(missing_ok=True)
        active_alignment = alignment
        alignments[stamp] = apply_quaternion(np.asarray(alignment), np.eye(3)).T
        pair(stamp)

    def preview():
        nonlocal rendered
        if not grid.frames or rendered == grid.frames:
            return
        try:
            raster, origin = grid.raster()
        except ValueError:
            return
        geometry = dict(frame='live-z-up', grid_origin=origin, shape_rows_cols=list(raster.shape),
                        resolution_m=grid.resolution)
        atomic_file(folder/'live-grid.png', png_bytes(raster, geometry))
        rendered = grid.frames

    node.create_subscription(QuaternionStamped, '/t100/preview_alignment', on_alignment, 10)
    node.create_subscription(Odometry, ODOM, on_pose, qos_profile_sensor_data)
    node.create_subscription(PointCloud2, CLOUD, on_cloud, qos_profile_sensor_data)
    node.create_timer(.5, preview)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--live', type=Path, metavar='SCAN_DIR')
    mode.add_argument('--finalize', type=Path, metavar='SCAN_DIR')
    ap.add_argument('--resolution', type=float, default=.05)
    ap.add_argument('--height', type=float, default=.25, help='相对局部地面的净空上界（米，不包含上界）')
    ap.add_argument('--floor-z', type=float, help='起始地面在调平 map 中的 Z（米），默认从近处回波估计')
    args = ap.parse_args()
    grid = Grid(args.resolution, args.height, args.floor_z)
    if args.live is not None:
        live(args.live, grid)
        return
    folder = args.finalize
    stats = json.loads((folder/'map-stats.json').read_text())
    transform = map_frame(stats)
    try:
        import rosbag2_py
    except ImportError:
        # Desktop check/rebuild of the exact same product, using the existing reader.
        from scan_input import bag_frames
        def read_frames(stride=1):
            from itertools import islice
            return islice(bag_frames(folder/'bag', transform, {}), 0, None, stride)
    else:
        def read_frames(stride=1):
            return native_frames(folder/'bag', transform, stride)
    started = time.monotonic()
    if args.floor_z is None:
        estimator = GroundEstimator()
        for origin, xyz in read_frames(5):
            estimator.observe(origin, xyz)
        model = estimator.estimate_model()
        if model is None:
            raise ValueError('录包未观察到足够的地面，可从调平 PCD 量取并指定 floor-z')
        grid = Grid(args.resolution, args.height, ground_model=model)
    for origin, xyz in read_frames():
        grid.add(origin, xyz)
    report = grid.write(folder, transform, folder.name)
    print(f'{grid.frames} 帧，{report["shape_rows_cols"]} 格，{time.monotonic()-started:.2f} s', flush=True)


if __name__ == '__main__':
    main()
