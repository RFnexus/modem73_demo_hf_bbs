import time

from . import proto


class Inbox:

    
    def __init__(self):
        self.parts = {}



    def add(self, f):
        st = self.parts.setdefault(
            (f.src, f.conv), {"segs": {}, "total": f.total, "raw": f.raw, "t": 0.0, "naks": 0})
        st["segs"][f.seg] = f.body
        st["total"] = f.total
        st["raw"] = f.raw
        st["t"] = time.time()
        if len(st["segs"]) < f.total:
            return None
        del self.parts[(f.src, f.conv)]
        body = b"".join(st["segs"][i] for i in range(f.total))
        return proto.decode(body, st["raw"])

    def nak_for(self, key, src, dst, max_naks=4):
        st = self.parts.get(key)
        if st is None:
            return None
        if st["naks"] >= max_naks:
            del self.parts[key]
            return None
        st["naks"] += 1
        st["t"] = time.time()
        mask = proto.missing_mask(set(st["segs"]), st["total"])
        return proto.pack(proto.NAK, src, dst, key[1], 0, st["total"], mask)

    def overdue(self, age):
        now = time.time()
        return [k for k, st in list(self.parts.items()) if now - st["t"] > age]

    def drop(self, key):
        self.parts.pop(key, None)
