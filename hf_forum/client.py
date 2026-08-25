import random
import threading
import time

from . import proto

MIN_TIMEOUT = 12.0


class Jobs:
    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()

    def submit(self, key, fn, label=""):
        with self.lock:
            job = self.jobs.get(key)
            if job is not None:
                return job
            job = {"done": False, "result": None, "start": time.time(), "label": label}
            self.jobs[key] = job

        def run():
            try:
                job["result"] = fn()
            except Exception as exc:
                job["result"] = {"ok": False, "err": "%r" % exc}
            job["done"] = True

        threading.Thread(target=run, daemon=True).start()
        return job

    def take(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if job is not None and job["done"]:
                del self.jobs[key]
            return job

    def clear(self):
        with self.lock:
            self.jobs.clear()


class Client:
    def __init__(self, link, call, peer, tries=3, log=print):
        self.link = link
        self.call = call.upper()
        self.id = proto.station_id(call)
        self.peer = proto.station_id(peer)
        self.peer_call = peer.upper()
        self.stations = [self.peer_call]
        self.tries = tries
        self.log = log
        self.conv = random.randrange(256)
        self.pend = {}
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.last = {"at": 0.0, "segs": 0, "wire": 0, "plain": 0,
                     "secs": 0.0, "bps": 0, "eff_bps": 0,
                     "snr": None, "ber": None, "frames": 0}
        self.rx_samples = []
        self.jobs = Jobs()
        self.progress = {}
        self.epoch = 0
        link.on_frame = self.on_frame

    def _rx_stat(self, snr, ber, level):
        with self.lock:
            self.rx_samples.append((time.time(), snr, ber))
            if len(self.rx_samples) > 200:
                del self.rx_samples[:100]

    def _tx_progress(self, done, total):
        prog = self.progress
        if prog:
            prog["sent"], prog["send_total"], prog["phase"] = done, total, "tx"

    def start(self):
        self.link.on_tx = self._tx_progress
        self.link.on_rx_stats = self._rx_stat
        ok = self.link.start()
        self.log("client %s (id %04x) calling %s (id %04x)"
                 % (self.call, self.id, self.peer_call, self.peer))
        return ok

    def on_frame(self, data):
        f = proto.unpack(data)
        if f is None or f.dst != self.id or f.src != self.peer:
            return
        with self.lock:
            p = self.pend.get(f.conv)
        if p is None:
            return
        if f.typ == proto.NAK:
            p["nak"] = proto.mask_indices(f.body, min(f.total, len(p["req"])))
            p["wake"].set()
            return
        if f.typ != proto.RSP:
            return
        self.log("RX seg %d/%d (%d B)" % (f.seg + 1, f.total, len(f.body)))
        p["segs"][f.seg] = f.body
        if self.progress:
            self.progress["phase"] = "rx"
            self.progress["got"] = len(p["segs"])
            self.progress["total"] = f.total
        p["total"] = f.total
        p["raw"] = f.raw
        if len(p["segs"]) >= f.total:
            body = b"".join(p["segs"][i] for i in range(f.total))
            plain = 0
            try:
                p["resp"], plain = proto.decode_sized(body, f.raw)
            except Exception as exc:
                p["resp"] = {"ok": False, "err": "decode failed: %r" % exc}
            secs = max(0.001, time.time() - p["t0"])
            with self.lock:
                window = [(s, b) for (ts, s, b) in self.rx_samples if ts >= p["t0"]]
            snrs = [s for s, b in window]
            bers = [b for s, b in window if b >= 0]
            self.last = {"at": time.time(), "segs": f.total, "wire": len(body),
                         "plain": plain, "secs": secs,
                         "bps": int(len(body) * 8 / secs),
                         "eff_bps": int(plain * 8 / secs),
                         "frames": len(snrs),
                         "snr": sum(snrs) / len(snrs) if snrs else None,
                         "ber": sum(bers) / len(bers) if bers else None}
            ack = proto.pack(proto.ACK, self.id, self.peer, f.conv)
            threading.Thread(target=self._send, args=([ack],), daemon=True).start()
        p["wake"].set()

    def cancel(self):
        with self.lock:
            self.epoch += 1
            pending = list(self.pend.values())
            for p in pending:
                p["cancelled"] = True
                p["wake"].set()
        self.jobs.clear()
        return len(pending)

    def set_call(self, call):
        call = " ".join(str(call or "").split()).upper()[:12]
        if not call:
            return False
        with self.lock:
            self.call = call
            self.id = proto.station_id(call)
        self.link.set_call(call)
        return True

    def set_peer(self, call):
        call = " ".join(str(call or "").split()).upper()[:12]
        if not call:
            return False
        with self.lock:
            self.peer_call = call
            self.peer = proto.station_id(call)
            if call not in self.stations:
                self.stations.append(call)
        return True

    def _send(self, frames):
        try:
            self.link.send(frames)
        except OSError as exc:
            self.log("send failed: %r" % exc)

    def _next_conv(self):
        with self.lock:
            self.conv = (self.conv + 1) & 0xFF
            return self.conv

    def _frames(self, conv, body, raw):
        mtu = self.link.mtu_small if len(body) + proto.HDR_LEN <= self.link.mtu_small \
            else self.link.mtu_big
        parts = proto.segment(body, mtu)
        return [proto.pack(proto.REQ, self.id, self.peer, conv, i, len(parts), p, raw)
                for i, p in enumerate(parts)]

    def _wait_time(self, p, expect, kind="list"):
        waits = self.link.profile.get("wait")
        if waits and kind in waits:
            return waits[kind]
        pending = expect - len(p["segs"]) if p["total"] else expect
        return max(MIN_TIMEOUT, 4.0 + pending * (self.link.frame_time(True) + 1.0) * 1.6)

    def request(self, obj, expect=3, kind="list"):
        if not self.link.running:
            return {"ok": False, "err": self.link.error or "modem not connected"}
        obj = dict(obj, a=self.call)
        epoch = self.epoch
        with self.busy:
            if epoch != self.epoch:
                return {"ok": False, "err": "cancelled"}
            conv = self._next_conv()
            body, raw = proto.encode(obj)
            req = self._frames(conv, body, raw)
            p = {"segs": {}, "total": 0, "raw": False, "resp": None, "cancelled": False,
                 "nak": None, "req": req, "wake": threading.Event(), "t0": time.time()}
            with self.lock:
                self.pend[conv] = p
            try:
                for attempt in range(self.tries):
                    p["wake"].clear()
                    if p["cancelled"]:
                        break
                    self.progress = {"attempt": attempt + 1, "tries": self.tries,
                                     "peer": self.peer_call, "since": p["t0"],
                                     "phase": "tx", "sent": 0, "send_total": 0,
                                     "got": 0, "total": 0}
                    if p["nak"]:
                        send, p["nak"] = [req[i] for i in p["nak"]], None
                    elif p["segs"]:
                        send = [proto.pack(proto.NAK, self.id, self.peer, conv, 0, p["total"],
                                           proto.missing_mask(set(p["segs"]), p["total"]))]
                    else:
                        send = req
                    if attempt:
                        self.log("retry %d/%d" % (attempt + 1, self.tries))
                    self._send(send)
                    if self.progress:
                        self.progress["phase"] = "wait"
                    if p["cancelled"]:
                        break
                    while p["wake"].wait(self._wait_time(p, expect, kind)):
                        p["wake"].clear()
                        if p["cancelled"]:
                            break
                        if p["resp"] is not None:
                            return p["resp"]
                        if p["nak"] is not None:
                            break
                    if p["cancelled"]:
                        break
                    if p["resp"] is not None:
                        return p["resp"]
                if p["cancelled"]:
                    return {"ok": False, "err": "cancelled"}
                return {"ok": False, "err": "no reply from %s after %d tries"
                                            % (self.peer_call, self.tries)}
            finally:
                self.progress = {}
                with self.lock:
                    self.pend.pop(conv, None)

    def list_threads(self, page=0):
        return self.request({"c": "list", "p": page}, expect=3, kind="list")

    def get_thread(self, tid, page=0):
        return self.request({"c": "thread", "i": tid, "p": page}, expect=4, kind="list")

    def post(self, subj, body):
        return self.request({"c": "post", "s": subj, "b": body}, expect=1, kind="post")

    def reply(self, tid, body):
        return self.request({"c": "reply", "i": tid, "b": body}, expect=1, kind="post")

    def info(self):
        return self.request({"c": "info"}, expect=1, kind="post")
