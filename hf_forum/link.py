import json
import queue
import random
import socket
import struct
import threading
import time

FEND, FESC, TFEND, TFESC = 0xC0, 0xDB, 0xDC, 0xDD

PROFILES = {
    "rdm1200": {"modem_type": 2, "big": 0, "small": 5, "airtime": (3.56, 1.88)},
    "rdm800": {"modem_type": 2, "big": 10, "small": 11, "airtime": (5.24, 2.68)},
    "rdm600": {"modem_type": 2, "big": 1, "small": 6, "airtime": (7.00, 3.64)},
    "rdm300": {"modem_type": 2, "big": 2, "small": 7, "airtime": (13.80, 7.08)},
    "rdmn300": {"modem_type": 2, "big": 3, "small": 8, "airtime": (13.80, 7.00),
                "wait": {"list": 60.0, "post": 75.0}},
    "rdmn150": {"modem_type": 2, "big": 4, "small": 9, "airtime": (27.48, 13.88),
                "wait": {"list": 78.0, "post": 97.5}},
    "mfsk32": {"modem_type": 1, "mfsk_mode": 2, "airtime": (4.42, 4.42),
               "wait": {"list": 101.4, "post": 126.75}},
    "mfsk16": {"modem_type": 1, "mfsk_mode": 1, "airtime": (4.42, 4.42)},
}
KEYUP = 1.2

ROBUST_TO_PROFILE = {0: "rdm1200", 5: "rdm1200", 1: "rdm600", 6: "rdm600",
                     2: "rdm300", 7: "rdm300", 10: "rdm800", 11: "rdm800",
                     3: "rdmn300", 8: "rdmn300", 4: "rdmn150", 9: "rdmn150"}
MFSK_TO_PROFILE = {1: "mfsk16", 2: "mfsk32"}


def kiss_wrap(data):
    out = bytearray((FEND, 0x00))
    for b in data:
        if b == FEND:
            out += bytes((FESC, TFEND))
        elif b == FESC:
            out += bytes((FESC, TFESC))
        else:
            out.append(b)
    out.append(FEND)
    return bytes(out)


class KissParser:
    def __init__(self):
        self.buf = bytearray()
        self.inframe = False
        self.esc = False

    def feed(self, data):
        out = []
        for b in data:
            if b == FEND:
                if self.inframe and len(self.buf) > 1 and not self.buf[0] & 0x0F:
                    out.append(bytes(self.buf[1:]))
                self.buf.clear()
                self.inframe = True
                self.esc = False
            elif not self.inframe:
                continue
            elif self.esc:
                self.buf.append(FEND if b == TFEND else FESC if b == TFESC else b)
                self.esc = False
            elif b == FESC:
                self.esc = True
            else:
                self.buf.append(b)
        return out


class Control:
    def __init__(self, host, port, log=print):
        self.addr = (host, port)
        self.log = log
        self.sock = None
        self.lock = threading.Lock()
        self.replies = queue.Queue()
        self.config = {}
        self.status = {}
        self.rx_stats = {}
        self.on_rx = lambda snr, ber, level: None
        self.running = False

    def connect(self, timeout=5):
        self.sock = socket.create_connection(self.addr, timeout=timeout)
        self.sock.settimeout(None)
        self.running = True
        threading.Thread(target=self._reader, daemon=True).start()
        self.config = self.call({"cmd": "get_config"})
        return self.config

    def close(self):
        self.running = False
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass

    def _recvn(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                return None
            buf += chunk
        return buf

    def _reader(self):
        while self.running:
            try:
                hdr = self._recvn(4)
                if not hdr:
                    break
                (ln,) = struct.unpack(">I", hdr)
                body = self._recvn(ln) if ln else b"{}"
                if body is None:
                    break
                msg = json.loads(body)
            except (OSError, ValueError, struct.error):
                break
            event = msg.get("event")
            if event == "config_changed":
                self.config = msg.get("config", self.config)
            elif event == "rx_frame":
                self.rx_stats = msg
                try:
                    self.on_rx(msg.get("snr", 0.0), msg.get("ber_pct", -1.0),
                               msg.get("level_db", 0.0))
                except Exception as exc:
                    self.log("rx stats handler error: %r" % exc)
            elif event is None:
                self.replies.put(msg)
        self.running = False
        self.log("control port disconnected")

    def call(self, obj, timeout=10):
        with self.lock:
            if not self.running:
                return {}
            while not self.replies.empty():
                self.replies.get_nowait()
            data = json.dumps(obj).encode()
            try:
                self.sock.sendall(struct.pack(">I", len(data)) + data)
                reply = self.replies.get(timeout=timeout)
            except (OSError, queue.Empty):
                return {}
            if obj["cmd"] == "get_config":
                self.config = reply
            elif obj["cmd"] == "get_status":
                self.status = reply
            return reply


class Modem73Link:
    def __init__(self, call, profile="rdm600", kiss=("127.0.0.1", 8001),
                 control=("127.0.0.1", 8073), csma=None, log=print):
        self.call = call.upper()
        self.name = profile
        self.profile = PROFILES[profile]
        self.kiss_addr = kiss
        self.csma = csma
        self.log = log
        self.on_rx_stats = lambda snr, ber, level: None
        self.control = Control(control[0], control[1], log)
        self.control.on_rx = lambda s, b, l: self.on_rx_stats(s, b, l)
        self.sock = None
        self.tx_lock = threading.RLock()
        self.on_frame = lambda data: None
        self.on_tx = lambda done, total: None
        self.mtu_big = self.mtu_small = 0
        self.mode = None
        self.running = False
        self.error = ""
        self._rig = {}
        self._rig_at = 0.0
        self.tx_ft = 0.0

    def set_call(self, call):
        self.call = call.upper()
        if self.running:
            self.control.call({"cmd": "set_config", "callsign": self.call})

    def endpoints(self):
        return ("%s:%d" % self.kiss_addr, "%s:%d" % self.control.addr)

    def set_endpoints(self, kiss, control):
        self.stop()
        self.kiss_addr = kiss
        self.control = Control(control[0], control[1], self.log)
        self.control.on_rx = lambda s, b, l: self.on_rx_stats(s, b, l)

    def live_profile(self):
        cfg = self.control.config
        kind = cfg.get("modem_type")
        if kind == 2:
            return ROBUST_TO_PROFILE.get(cfg.get("robust_mode"))
        if kind == 1:
            return MFSK_TO_PROFILE.get(cfg.get("mfsk_mode"))
        return None

    def _configure(self):
        p = self.profile
        setup = {"cmd": "set_config", "callsign": self.call,
                 "modem_type": p["modem_type"],
                 "fragmentation_enabled": False, "tx_blanking_enabled": True}
        if self.csma is not None:
            setup["csma_enabled"] = self.csma
            self.log("setting modem CSMA %s" % ("on" if self.csma else "off"))
        if "mfsk_mode" in p:
            setup["mfsk_mode"] = p["mfsk_mode"]
        else:
            setup["robust_mode"] = p["big"]
        self.control.call(setup)
        self.mtu_big = self._query_mtu()
        if "big" in p:
            self.control.call({"cmd": "set_config", "robust_mode": p["small"]})
            self.mtu_small = self._query_mtu()
            self.mode = p["small"]
        else:
            self.mtu_small = self.mtu_big
            self.mode = None
        self.log("%s: frame sizes from control port, normal %d B, short %d B"
                 % (self.name, self.mtu_big, self.mtu_small))

    def set_profile(self, name):
        if name not in PROFILES:
            return "unknown mode"
        if name == self.name:
            return ""
        if not self.tx_lock.acquire(timeout=5):
            return "radio busy, cancel first"
        try:
            self.name = name
            self.profile = PROFILES[name]
            self._configure()
        finally:
            self.tx_lock.release()
        return ""

    def start(self):
        if self.running:
            return True
        try:
            cfg = self.control.connect()
        except OSError as exc:
            self.error = "control port %s:%d: %s" % (self.control.addr + (exc,))
            self.log(self.error)
            return False
        if not cfg:
            self.control.close()
            self.error = "control port %s:%d did not answer" % self.control.addr
            self.log(self.error)
            return False
        self.log("control port %s:%d, modem73 callsign %s"
                 % (self.control.addr[0], self.control.addr[1], cfg.get("callsign", "?")))
        self._configure()
        try:
            self.sock = socket.create_connection(self.kiss_addr, timeout=5)
        except OSError as exc:
            self.control.close()
            self.error = "KISS port %s:%d: %s" % (self.kiss_addr + (exc,))
            self.log(self.error)
            return False
        self.sock.settimeout(None)
        self.error = ""
        self.running = True
        threading.Thread(target=self._rx_loop, daemon=True).start()
        return True

    def stop(self):
        self.running = False
        self.control.close()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass

    def _query_mtu(self):
        cfg = self.control.call({"cmd": "get_config"})
        return max(16, int(cfg.get("payload_size", 172)) - 2)

    def _rx_loop(self):
        parser = KissParser()
        while self.running:
            try:
                data = self.sock.recv(4096)
            except OSError:
                break
            if not data:
                break
            for frame in parser.feed(data):
                try:
                    self.on_frame(frame)
                except Exception as exc:
                    self.log("rx handler error: %r" % exc)
        self.running = False
        self.log("KISS port disconnected")

    def frame_time(self, big=True):
        return self.profile["airtime"][0 if big else 1]

    def _needs_big(self, frames):
        return any(len(f) > self.mtu_small for f in frames)

    def _set_mode(self, big):
        if "big" not in self.profile:
            return
        mode = self.profile["big" if big else "small"]
        if mode == self.mode:
            return
        self.control.call({"cmd": "set_config", "robust_mode": mode})
        self.mode = mode

    def send(self, frames):
        if not frames or not self.running:
            return
        with self.tx_lock:
            big = self._needs_big(frames)
            self._set_mode(big)
            self.tx_ft = self.frame_time(big)
            self.on_tx(0, len(frames))
            for f in frames:
                self.sock.sendall(kiss_wrap(f))
            self.log("TX %d frame(s), %d B, %s" % (
                len(frames), sum(len(f) for f in frames),
                "normal" if big else "short"))
            self._drain(len(frames), big)

    def _drain(self, n, big):
        deadline = time.time() + KEYUP + 20 + n * self.frame_time(big) * 3
        time.sleep(0.4)
        while time.time() < deadline:
            st = self.control.call({"cmd": "get_status"}, timeout=5)
            if not st:
                return
            queued = int(st.get("tx_queue", 0) or 0)
            self.on_tx(max(0, n - queued), n)
            if not queued and st.get("channel_state") != "tx":
                self.on_tx(n, n)
                return
            time.sleep(0.75)

    def rigctl(self, cmd):
        r = self.control.call({"cmd": "rigctl", "command": cmd}, timeout=6)
        return r.get("response", "") if r.get("ok") else ""

    def _rig_value(self, cmd):
        for line in self.rigctl(cmd).splitlines():
            line = line.strip()
            if line and not line.startswith("RPRT") and not line.startswith("ERR"):
                try:
                    return float(line)
                except ValueError:
                    return None
        return None

    def rig_read(self, max_age=6.0):
        if not self.running:
            return {}
        now = time.time()
        if now - self._rig_at < max_age:
            return self._rig
        out = {"hz": self._rig_value("f"), "swr": self._rig_value("l SWR"),
               "power": self._rig_value("l RFPOWER"),
               "strength": self._rig_value("l STRENGTH")}
        self._rig, self._rig_at = out, now
        return out

    def set_freq(self, hz):
        reply = self.rigctl("F %d" % int(hz))
        self._rig_at = 0.0
        return "RPRT 0" in reply or reply.strip() == ""

    def info(self):
        if not self.running:
            return {"mode": "-", "profile": self.name, "connected": False,
                    "error": self.error, "mtu": self.mtu_big, "short_mtu": self.mtu_small,
                    "snr": 0.0, "state": "offline", "occupancy": 0, "population": 0,
                    "rx": 0, "csma": False, "rigctl": False}
        st = self.control.call({"cmd": "get_status"}, timeout=5) or self.control.status
        cfg = self.control.config
        return {"mode": cfg.get("modulation", self.name),
                "profile": self.live_profile() or self.name,
                "connected": True, "error": "",
                "mtu": self.mtu_big,
                "short_mtu": self.mtu_small, "snr": st.get("last_snr", 0.0),
                "state": st.get("channel_state", "?"),
                "occupancy": st.get("occupancy_pct", 0),
                "population": st.get("population", 0),
                "rx": st.get("rx_frame_count", 0), "csma": cfg.get("csma_enabled", False),
                "rigctl": bool(st.get("rigctl_connected", False))}
