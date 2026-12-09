"""Vector read of the little-endian Livox Driver 2 CustomMsg serialized with CDR1."""
import struct
import numpy as np

# CustomPoint.msg: uint32 offset_time; float32 x, y, z; uint8 reflectivity, tag, line.
POINT = np.dtype(dict(names=('stamp','x','y','z','intensity','tag','line'),
                      formats=('<u4','<f4','<f4','<f4','u1','u1','u1'),
                      offsets=(0,4,8,12,16,17,18),itemsize=20))


def decode(payload):
    if bytes(payload[:2]) != b'\0\1':
        raise ValueError('CustomMsg uses unexpected CDR encapsulation')
    view = memoryview(payload)[4:]
    sec, ns, frame_len = struct.unpack_from('<iII',view)
    if frame_len < 1 or frame_len >= len(view)-12:
        raise ValueError('CustomMsg has an invalid frame_id')
    pos = (12 + frame_len + 7) & ~7
    _,count,_,seqsize = struct.unpack_from('<QIB3xI',view,pos)
    index = pos + 20
    if count != seqsize or not 0 < count <= 1_000_000:
        raise ValueError('CustomMsg has invalid point count')
    if len(view) == index + count * 20 - 1:
        span = np.zeros((count,),dtype=POINT)
        span[:-1] = np.frombuffer(view,dtype=POINT,count=count-1,offset=index)
        span[-1] = np.frombuffer(bytes(view[-19:])+b'\0',dtype=POINT,count=1)[0]
    else:
        if not index + count*20 <= len(view) <= index + count*20 + 3:
            raise ValueError('CustomMsg layout does not match Livox Driver 2')
        span = np.frombuffer(view,dtype=POINT,count=count,offset=index)
    return sec+ns/1e9,span
