import threading
import time

from . import arq, proto
from .store import clean

THREADS_PER_PAGE = 8
POSTS_PER_PAGE = 5
CACHE_TTL = 600


class Server:
    def __init__(self, link, store, call, name="HF FORUM", log=print):
        self.link = link
        self.store = store
        self.call = call.upper()
        self.id = proto.station_id(call)
        self.name = name
        self.log = log
        self.inbox = arq.Inbox()
        self.sent = {}
        self.lock = threading.Lock()
        self.txq = []
        link.on_frame = self.on_frame

    def run(self):
        if not self.link.running:
            self.link.start()
        self.log("%s listening as %s (id %04x)" % (self.name, self.call, self.id))
        threading.Thread(target=self._tx_loop, daemon=True).start()
        while self.link.running:
            time.sleep(2)
            self._sweep()

    def queue(self, frames):
        with self.lock:
            self.txq.append(frames)

    def _tx_loop(self):
        while self.link.running:
            with self.lock:
                frames = self.txq.pop(0) if self.txq else None
            if frames is None:
                time.sleep(0.2)
                continue
            self.link.send(frames)

    def _sweep(self):
        age = self.link.frame_time(True) * 2 + 8
        for key in self.inbox.overdue(age):
            nak = self.inbox.nak_for(key, self.id, key[0])
            if nak:
                self.log("NAK to %04x conv %d" % key)
                self.queue([nak])
        now = time.time()
        with self.lock:
            for key, (_, ts) in list(self.sent.items()):
                if now - ts > CACHE_TTL:
                    del self.sent[key]

    def on_frame(self, data):
        f = proto.unpack(data)
        if f is None or f.dst != self.id or f.src == self.id:
            return
        self.log("RX %s from %04x conv %d seg %d/%d (%d B)" % (
            proto.TYPE_NAMES.get(f.typ, "?"), f.src, f.conv, f.seg + 1, f.total, len(f.body)))
        if f.typ == proto.REQ:
            self._on_req(f)
        elif f.typ == proto.NAK:
            self._on_nak(f)
        elif f.typ == proto.ACK:
            with self.lock:
                self.sent.pop((f.src, f.conv), None)

    def _on_req(self, f):
        key = (f.src, f.conv)
        with self.lock:
            cached = self.sent.get(key)
        if cached:
            self.queue(cached[0])
            return
        try:
            req = self.inbox.add(f)
        except Exception as exc:
            self.log("decode failed: %r" % exc)
            self.inbox.drop(key)
            return
        if req is None:
            return
        resp = self.handle(req, f.src)
        body, raw = proto.encode(resp)
        frames = self._frames(proto.RSP, f.src, f.conv, body, raw)
        with self.lock:
            self.sent[key] = (frames, time.time())
        self.queue(frames)

    def _on_nak(self, f):
        with self.lock:
            cached = self.sent.get((f.src, f.conv))
        if not cached:
            return
        frames = cached[0]
        wanted = proto.mask_indices(f.body, min(f.total, len(frames)))
        if wanted:
            self.log("resending %d segment(s) to %04x" % (len(wanted), f.src))
            self.queue([frames[i] for i in wanted])

    def _frames(self, typ, dst, conv, body, raw):
        mtu = self.link.mtu_small if len(body) + proto.HDR_LEN <= self.link.mtu_small \
            else self.link.mtu_big
        parts = proto.segment(body, mtu)
        return [proto.pack(typ, self.id, dst, conv, i, len(parts), p, raw)
                for i, p in enumerate(parts)]

    def handle(self, req, src):
        cmd = req.get("c")
        author = clean(req.get("a"), 12) or "?"
        try:
            if cmd == "list":
                return self.store.list_threads(int(req.get("p", 0)), THREADS_PER_PAGE)
            if cmd == "thread":
                return self.store.get_thread(int(req.get("i", 0)), int(req.get("p", 0)),
                                             POSTS_PER_PAGE)
            if cmd == "post":
                out = self.store.post(author, req.get("s", ""), req.get("b", ""))
                self.log("post from %s: %s" % (author, req.get("s", "")[:40]))
                return out
            if cmd == "reply":
                out = self.store.reply(author, int(req.get("i", 0)), req.get("b", ""))
                self.log("reply from %s to thread %s" % (author, req.get("i")))
                return out
            if cmd == "info":
                return {"ok": True, "name": self.name, "a": self.call, "n": self.store.count()}
        except (ValueError, TypeError) as exc:
            return {"ok": False, "err": str(exc)}
        return {"ok": False, "err": "unknown command"}
