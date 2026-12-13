"""Gravity-constrained multi-frame ground estimation, in the Z-up map frame.

Fit a surface from registered returns, never from the height of the IMU alone.
Only the 2-D mapper uses relative heights. Point clouds and poses stay in map.
"""
import math

import numpy as np

CELL = .25
MAX_SLOPE = .25
MAX_TILES = 65536


def validated_model(model):
    """Validate the portable model before interpreting an imported map."""
    try:
        if model['version'] != 1 or model.get('cell_m', CELL) != CELL:
            raise ValueError
        a, b, c = model['plane']
        x, y, z = model['reference']
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (a, b, c, x, y, z)):
            raise ValueError
        tiles = model.get('tiles', [])
        if math.hypot(a, b) > MAX_SLOPE or not isinstance(tiles, list) or len(tiles) > MAX_TILES:
            raise ValueError
        previous = None
        for i, j, mm in tiles:
            if (not all(type(v) is int for v in (i, j, mm)) or abs(mm) > 500
                    or max(abs(i), abs(j)) > 10000000 or (previous is not None and (i, j) <= previous)):
                raise ValueError
            previous = (i, j)
        if not math.isclose(float(height_at(model, x, y)), z, abs_tol=1e-5):
            raise ValueError
    except (TypeError, KeyError, ValueError, OverflowError):
        raise ValueError('地面模型无效，请使用完整原包重新建图') from None
    return _Model(model)


class _Model(dict):
    """A JSON-serializable surface with a precomputed sparse tile index."""
    def __init__(self, model):
        super().__init__(model)
        if self.get("tiles"):
            data = np.asarray(self["tiles"], dtype=np.int64)
            self.keys_xy = data[:, 0] * 2**32 + data[:, 1]
            self.offsets = data[:, 2] * .001


def height_at(model, x, y):
    """Return ground Z in metres at either scalars or vectors of map XY."""
    a, b, c = model['plane']
    z = a * np.asarray(x, dtype=np.float64) + b * np.asarray(y, dtype=np.float64) + c
    if model.get('tiles'):
        if not isinstance(model, _Model):
            model = _Model(model)
        keys = model.keys_xy
        query = np.floor(np.asarray(x)/CELL).astype(np.int64)*2**32 + np.floor(np.asarray(y)/CELL).astype(np.int64)
        index = np.searchsorted(keys, query).clip(0, len(keys)-1)
        z = z + np.where(keys[index] == query, model.offsets[index], 0.)
    return z


def relative_frame(model, origin, xyz):
    def relative(values):
        copy = np.array(values, dtype=np.float64, copy=True)
        copy[..., 2] -= height_at(model, copy[..., 0], copy[..., 1])
        return copy
    return relative(origin), relative(xyz)


def _patches(points, width, shift):
    """One PCA plane per occupied 3-D cell. Split heights before fitting.

    A wall and floor in the same XY column must not tilt each other's normals.
    Shifted grids avoid losing a plane to an unfortunate voxel boundary.
    """
    cell = np.floor(points / [width, width, width*.45] + shift).astype(np.int64)
    keys = cell[:, 0] * 2**32 + cell[:, 1] * 2**14 + cell[:, 2]
    _, ids, count = np.unique(keys, return_inverse=True, return_counts=True)
    ids = ids.ravel()

    def mean(values):
        return np.bincount(ids, values) / count

    centers = np.stack([mean(col) for col in points.T], axis=1)
    delta = points - centers[ids]
    keep = count >= 6
    cov = np.empty((keep.sum(), 3, 3))
    for j in range(3):
        for k in range(j+1):
            cov[:, j, k] = cov[:, k, j] = mean(delta[:, j]*delta[:, k])[keep]
    eig, vec = np.linalg.eigh(cov)
    normal = vec[:, :, 0]
    # Thin, upright and extended in two independent directions. This excludes
    # walls, poles and a row of isolated returns, even if repeated often.
    good = ((np.abs(normal[:, 2]) > .96) & (eig[:, 1] > (width*.065)**2)
            & (eig[:, 0] < .025**2) & (eig[:, 0] < .18*eig[:, 1]))
    slopes = -normal[good, :2] / normal[good, 2:3]
    return np.column_stack((centers[keep][good], slopes))


def _consensus(patches, path):
    # One vote per surface per XY tile, irrespective of dwell time and range.
    cells = np.floor(patches[:, :3] / [CELL, CELL, .10]).astype(np.int64)
    _, ids = np.unique(cells, axis=0, return_index=True)
    p = patches[ids]
    if len(p) < 6:
        return None
    # Local normals alone can be noisy on sparse LiDAR. Also propose planes
    # from triplets of patches, then score every proposal against the map.
    rng = np.random.default_rng(0)
    sample = p[rng.choice(len(p), min(len(p), 4096), replace=False)]
    triples = sample[rng.integers(len(sample), size=(384, 3)), :3]
    v = np.cross(triples[:, 1]-triples[:, 0], triples[:, 2]-triples[:, 0])
    good = np.abs(v[:, 2]) > .04
    s = -v[good, :2] / v[good, 2:3]
    slopes = np.vstack((s, sample[:64, 3:5], np.zeros_like(sample[:64, 3:5])))
    anchors = np.vstack((triples[good, 0], sample[:64, :3], sample[:64, :3]))
    planes = np.c_[slopes, anchors[:, 2] - np.sum(slopes*anchors[:, :2], axis=1)]
    planes = planes[np.linalg.norm(slopes, axis=1) <= MAX_SLOPE]
    if len(path):
        # A ground plane cannot run through or above the scanner. The height
        # of a walking user's hand may change; no fixed mounting height assumed.
        clearance = path[:, 2:3] - (path[:, :2] @ planes[:, :2].T + planes[:, 2])
        planes = planes[np.mean(clearance > .16, axis=0) >= .9]
    if not len(planes):
        return None
    # Truncated quadratic consensus favours broad geometric support. Penalize
    # surfaces with strong parallel support underneath (tables, false decks).
    scores = []
    for start in range(0, len(planes), 64):
        batch = planes[start:start+64]
        dz = sample[:, 2:3] - (sample[:, :2] @ batch[:, :2].T + batch[:, 2])
        w = np.maximum(0., 1.-(dz/.065)**2)
        scores.extend(w.sum(axis=0) - .6 * np.sum(dz < -.085, axis=0))
    best = planes[np.argmax(scores)]
    design = np.c_[p[:, :2], np.ones(len(p))]
    # IRLS with a Cauchy loss reduces the bias of vegetation and low clutter.
    for scale in (.055, .04, .03, .025, .025):
        error = p[:, 2] - design @ best
        weight = np.where(np.abs(error) < .095, 1./np.sqrt(1+(error/scale)**2), 0.)
        fit, _, rank, _ = np.linalg.lstsq(design * weight[:, None], p[:, 2]*weight, rcond=None)
        if rank < 3 or np.linalg.norm(fit[:2]) > MAX_SLOPE:
            return None
        best = fit
    error = p[:, 2] - design @ best
    support = np.abs(error) <= .05
    q = p[support, :2]
    if (len(q) < max(6, .12*len(p)) or
            np.linalg.eigvalsh(np.cov(q.T))[0] < .10**2):
        return None
    if len(path) and np.mean(path[:, 2] - (path[:, :2] @ best[:2] + best[2]) > .16) < .9:
        return None
    x, y = path[0, :2] if len(path) else np.median(q, axis=0)
    tiles = _local_surface(p, path, error, best) if len(path) else []
    model = dict(version=1, plane=best.tolist(), cell_m=CELL, tiles=tiles,
                 support=int(support.sum()), candidates=len(p),
                 median_residual_m=float(np.median(np.abs(error[support]))))
    model['reference'] = [float(x), float(y), float(height_at(model, x, y))]
    return _Model(model)


def _local_surface(p, path, error, plane):
    """Keep measured changes in level only with independent spatial support.

    A plateau must be seen across multiple XY cells and the sensor must have
    changed height consistently with it. No cells are cleared from odometry.
    """
    if len(path) < 6 or len(p) < 30:
        return []
    # Use the closest observed pose in map XY, not the pose that saw a
    # distant landing across a stairwell. Block the pairwise search on Pi.
    nearest = np.empty(len(p), int)
    for start in range(0, len(p), 512):
        part = p[start:start+512]
        d2 = ((part[:, 0:1]-path[:, 0])**2 + (part[:, 1:2]-path[:, 1])**2)
        nearest[start:start+len(part)] = d2.argmin(axis=1)
    pose = path[nearest]
    near = np.sum((p[:, :2]-pose[:, :2])**2, axis=1) < 2.5**2
    base = near & (np.abs(error) < .045)
    if base.sum() < 12:
        return []
    height = pose[:, 2] - p[:, 2]
    typical = np.median(height[base])
    shift = pose[:, 2] - (pose[:, :2] @ plane[:2] + plane[2]) - typical
    consistent = (near & (np.abs(error) < .5) & (np.abs(height-typical) < .10)
                  & ((np.abs(error) < .035) | (shift*error > .02*np.abs(error))))
    different = consistent & (np.abs(error) >= .045)
    if (different.sum() < max(10, consistent.sum()*.06) or
            len(np.unique(nearest[different])) < 3):
        return []
    # One height per cell. Prefer the lower of competing strata. Do not
    # smooth across vertical breaks; a separate pass preserves their edges.
    xy = np.floor(p[consistent, :2] / CELL).astype(np.int64)
    keys, ids = np.unique(xy[:, 0]*2**32 + xy[:, 1], return_inverse=True)
    offsets = np.full(len(keys), np.inf)
    np.minimum.at(offsets, ids.ravel(), error[consistent])
    near = np.arange(-1, 2, dtype=np.int64)
    ring = (near[:, None]*2**32 + near).ravel()
    targets = np.unique(keys[:, None]+ring)
    if len(targets) > MAX_TILES:
        return []
    dy = np.arange(-2, 3, dtype=np.int64)
    neighbors = targets[:, None] + (dy[:, None]*2**32 + dy).ravel()
    ix = np.searchsorted(keys, neighbors).clip(max=len(keys)-1)
    valid = keys[ix] == neighbors
    distance = np.abs(dy[:, None]).ravel()[:, None] + np.abs(dy)
    d = np.where(valid, distance.ravel(), 9)
    center = offsets[ix[np.arange(len(ix)), d.argmin(axis=1)]]
    agree = valid & (np.abs(offsets[ix]-center[:, None]) <= .038)
    keep = (agree.sum(axis=1) >= 5) & (d.min(axis=1) <= 2)
    if not keep.any():
        return []
    # Fit residuals relative to the inclined plane, retaining sharp steps.
    mm = np.rint(1000*np.nanmedian(np.where(agree[keep], offsets[ix[keep]], np.nan), axis=1))
    selected = targets[keep]
    i = (selected+2**31)//2**32
    result = np.column_stack((i, selected-i*2**32, mm)).astype(np.int64)
    return result[np.abs(mm) >= 5].tolist()


def _has_lower_surface(model, points):
    """A small horizontal object is ambiguous when returns extend well below it.

    Test the raw points, including returns that were too sparse for a PCA
    patch. Repeated observations of a single chair leg count as one cell.
    Broad ground planes may legitimately have pits or lower landings.
    """
    if model['support'] * CELL**2 >= 2.:
        return False
    below = points[:, 2] < height_at(model, *points[:, :2].T) - .15
    xy = np.floor(points[below, :2] / CELL).astype(np.int64)
    _, counts = np.unique(xy[:, 0]*2**32 + xy[:, 1], return_counts=True)
    return np.count_nonzero(counts >= 3) >= max(6, model['support'] * .5)


def _estimate(points, path):
    if len(points) < 24:
        return None
    planes = [_patches(points, width, shift) for width in (.32, .8, 1.6) for shift in (0., .5)]
    model = _consensus(np.concatenate(planes), path)
    if model is not None and _has_lower_surface(model, points):
        return None
    return model


class GroundEstimator:
    """Temporal sampling keeps the entire survey represented on constrained CPUs."""
    def __init__(self):
        self.frames = 0
        self.samples = []
        self.stride = 1

    def observe(self, origin, xyz):
        self.frames += 1
        if (self.frames-1) % self.stride:
            return
        origin = np.asarray(origin, dtype=np.float64)
        xyz = np.asarray(xyz)[:, :3]
        height = origin[2] - xyz[:, 2]
        pts = xyz[(height > .16) & (height < 2.5)]
        distance = np.sum((pts[:, :2] - origin[:2])**2, axis=1)
        pts = pts[(distance <= 20.**2) & (distance > .1**2)]
        step = max(1, math.ceil(len(pts)/2400))
        self.samples.append((origin.copy(), pts[::step].astype(np.float32, copy=True)))
        if len(self.samples) >= 360:
            self.samples = self.samples[::2]
            self.stride *= 2

    def estimate_model(self):
        if not self.samples:
            return None
        path, points = zip(*self.samples)
        return _estimate(np.concatenate(points), np.asarray(path))

    def estimate(self):
        model = self.estimate_model()
        return model['reference'][2] if model else None


def from_cloud(xyz, trajectory=None):
    """Fallback for maps without registered frames. A PCD has no sensor pose."""
    points = np.asarray(xyz)[:, :3]
    path = np.empty((0, 3))
    if trajectory is not None and len(trajectory):
        path = np.asarray(trajectory)[::max(1, len(trajectory)//360), 1:4]
        points = points[(points[:, 2] < np.max(path[:, 2])-.16) &
                        (points[:, 2] > np.min(path[:, 2])-2.5)]
    points = points[np.all(np.isfinite(points), axis=1)]
    if len(points) < 24:
        return None
    sample = points[::max(1, math.ceil(len(points)/300000))]
    if len(path):
        return _estimate(sample, path)
    # No trajectory or IMU in a bare PCD. Seek the lower envelope, then
    # reject a ceiling (or a single ambiguous sheet) using the whole cloud.
    q1, q15, q99 = np.quantile(points[:, 2], [.01, .15, .99])
    low = points[points[:, 2] <= min(q15+.05, q1+max(.15, .5*(q99-q1)))]
    model = _estimate(low[::max(1, math.ceil(len(low)/300000))], path)
    if model is None or _has_lower_surface(model, sample):
        return None
    dz = sample[:, 2] - height_at(model, *sample[:, :2].T)
    xy = np.floor(sample[:, :2]/CELL).astype(np.int64)
    keys = xy[:, 0]*2**32+xy[:, 1]
    above = len(np.unique(keys[dz > .16]))
    below = len(np.unique(keys[dz < -.16]))
    # With no poses a horizontal shelf in an unlevelled scan can outvote
    # the true ground. Require clear lower-envelope evidence (75% above).
    return model if above >= 4 and above >= 3*below else None


def protect_steps(pixels, origin, res, model):
    """Retain a barrier on the high side of a discontinuity, in PGM row order."""
    if not model or not model.get('tiles'):
        return pixels
    h, w = pixels.shape
    x = origin[0] + (np.arange(w)+.5)*res
    y = origin[1] + (np.arange(h)[::-1]+.5)*res
    a, b, c = model['plane']
    dz = height_at(model, x, y[:, None]) - (a*x + b*y[:, None] + c)
    for axis in (0, 1):
        diff = np.diff(dz, axis=axis)
        first, last = (slice(None, -1), slice(1, None)) if axis == 0 else (
            (slice(None), slice(None, -1)), (slice(None), slice(1, None)))
        pixels[first][(diff < -.0705) & (pixels[first] != 205)] = 0
        pixels[last][(diff > .0705) & (pixels[last] != 205)] = 0
    return pixels
