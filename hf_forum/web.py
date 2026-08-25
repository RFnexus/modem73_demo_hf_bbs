import html
import json
import random
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import proto
from .link import KEYUP, PROFILES
from .server import POSTS_PER_PAGE

CSS = "https://cdn.tailwindcss.com"
SCALE = ("html{font-size:20px}"
         "@keyframes slide{0%{transform:translateX(-120%)}100%{transform:translateX(520%)}}"
         ".anim{animation:slide 1.4s linear infinite}")
POLL = """<script>
(function(){var b=document.getElementById('pb'),h=document.getElementById('ph'),
d=document.getElementById('pd'),a=document.getElementById('pa');
function t(){fetch('/progress').then(function(r){
return r.json()}).then(function(j){if(!j.active){location.reload();return}
if(j.frac<0){b.className='h-3 bg-stone-900 anim';b.style.width='20%'}
else{b.className='h-3 bg-stone-900';b.style.width=(100*j.frac)+'%'}
h.textContent=j.headline;d.textContent=j.detail;
a.textContent='attempt '+j.attempt+' of '+j.tries;
var aa=document.getElementById('aa'),ae=document.getElementById('ae');
if(aa)aa.textContent=j.attempt+' of '+j.tries;
if(ae)ae.textContent=j.elapsed+'s';setTimeout(t,1000)}).catch(
function(){setTimeout(t,2000)})}t()})();
</script>"""
MODE_ORDER = ["rdm1200", "rdm800", "rdm600", "rdm300",
              "rdmn300", "rdmn150", "mfsk32"]
MODE_NAMES = {"rdm1200": "RDM-1200", "rdm800": "RDM-800", "rdm600": "RDM-600",
              "rdm300": "RDM-300", "rdmn300": "RDMN-300", "rdmn150": "RDMN-150",
              "mfsk32": "MFSK-32", "mfsk16": "MFSK-16"}
PANEL = "border border-stone-300 bg-white"
CAP = "px-3 py-2 border-b border-stone-300 text-xs font-semibold tracking-wide text-stone-500"
FIELD = "w-full border border-stone-300 px-2 py-1 text-sm"
BTN = "px-3 py-1 bg-stone-900 text-white text-sm"
BTN2 = "px-3 py-1 border border-stone-400 bg-white text-sm hover:bg-stone-100"
LINK = "block px-2 py-1 text-sm hover:bg-stone-200"


def esc(text):
    return html.escape(str(text or ""))


def hostport(text, default_port):
    host, _, port = str(text).strip().rpartition(":")
    if not port.isdigit():
        return (port or host or "127.0.0.1", default_port) if (port or host) else None
    return (host or "127.0.0.1", int(port))


def when(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(ts or 0))) + "Z"


def layout(title, main, side, refresh=0, poll=False):
    meta = '<noscript><meta http-equiv="refresh" content="%d"></noscript>' % refresh \
        if poll else ('<meta http-equiv="refresh" content="%d">' % refresh if refresh else "")
    if poll:
        main += POLL
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">%s
<title>%s</title><script src="%s"></script><style>%s</style></head>
<body class="bg-stone-100 text-stone-900">
<div class="max-w-5xl mx-auto p-4 flex flex-col md:flex-row gap-5">
  <aside class="md:w-56 shrink-0 space-y-4">%s</aside>
  <main class="flex-1 min-w-0">%s</main>
</div></body></html>""" % (meta, esc(title), CSS, SCALE, side, main)


def activity(client):
    prog = client.progress
    if not prog:
        return ('<div class="%s"><div class="%s">ACTIVITY</div>'
                '<div class="px-3 py-2 text-sm text-stone-500">Idle</div></div>' % (PANEL, CAP))
    rows = [("Calling", "", prog.get("peer", "")),
            ("Attempt", "aa", "%d of %d" % (prog.get("attempt", 1), prog.get("tries", 1))),
            ("Elapsed", "ae", "%ds" % int(time.time() - prog.get("since", time.time())))]
    body = "".join('<div class="flex justify-between gap-2"><span class="text-stone-500">%s</span>'
                   '<span class="tabular-nums"%s>%s</span></div>'
                   % (k, (' id="%s"' % i) if i else "", esc(v)) for k, i, v in rows)
    return ('<div class="%s"><div class="%s">ACTIVITY</div>'
            '<div class="px-3 py-2 space-y-1 text-xs">%s</div>'
            '<form method="post" action="/cancel" class="px-3 pb-3">'
            '<button class="%s w-full">Cancel</button></form></div>' % (PANEL, CAP, body, BTN2))


def link_panel(client):
    info = client.link.info()
    kiss, control = client.link.endpoints()
    if info["connected"]:
        dot = '<span class="text-green-700">connected</span>'
        action = ('<form method="post" action="/link"><input type="hidden" name="do" value="off">'
                  '<button class="%s w-full">Disconnect</button></form>' % BTN2)
    else:
        dot = '<span class="text-red-700">offline</span>'
        action = ('<form method="post" action="/link"><input type="hidden" name="do" value="on">'
                  '<button class="%s w-full">Connect</button></form>' % BTN)
    err = ('<div class="px-3 pb-2 text-xs text-red-700">%s</div>' % esc(info["error"])) \
        if info.get("error") else ""
    return ('<div class="%s"><div class="%s">LINK</div>'
            '<div class="px-3 py-2 text-xs flex justify-between"><span class="text-stone-500">'
            'Modem</span>%s</div>%s'
            '<form method="post" action="/link" class="p-2 space-y-1 border-t border-stone-300">'
            '<label class="block text-xs text-stone-500">KISS'
            '<input name="kiss" value="%s" class="%s"></label>'
            '<label class="block text-xs text-stone-500">Control'
            '<input name="control" value="%s" class="%s"></label>'
            '<input type="hidden" name="do" value="set">'
            '<button class="%s w-full">Apply and reconnect</button></form>'
            '<div class="px-2 pb-2">%s</div></div>'
            % (PANEL, CAP, dot, err, esc(kiss), FIELD, esc(control), FIELD, BTN2, action))


def rig_panel(client):
    info = client.link.info()
    if not info.get("rigctl"):
        return ""
    r = client.link.rig_read()
    khz = "%.3f" % (r["hz"] / 1000.0) if r.get("hz") else ""
    rows = []
    if r.get("swr") is not None:
        rows.append(("SWR", "%.2f" % r["swr"]))
    if r.get("power") is not None:
        rows.append(("Power", "%d%%" % round(r["power"] * 100)))
    if r.get("strength") is not None:
        rows.append(("S meter", "%+d dB" % int(r["strength"])))
    stats = "".join('<div class="flex justify-between gap-2"><span class="text-stone-500">%s</span>'
                    '<span class="tabular-nums">%s</span></div>' % (k, esc(v)) for k, v in rows)
    return ('<div class="%s"><div class="%s">RIG</div>'
            '<form method="post" action="/rig" class="p-2 flex gap-1">'
            '<input name="khz" value="%s" placeholder="kHz" class="%s">'
            '<button class="%s">Set</button></form>'
            '<div class="px-3 pb-3 space-y-1 text-xs">%s</div></div>'
            % (PANEL, CAP, esc(khz), FIELD, BTN, stats))


def me_panel(client):
    return ('<div class="%s"><div class="%s">MY STATION</div>'
            '<form method="post" action="/me" class="p-2 space-y-1">'
            '<label class="block text-xs text-stone-500">Callsign'
            '<input name="call" value="%s" maxlength="12" class="%s"></label>'
            '<label class="block text-xs text-stone-500">Retries'
            '<input name="tries" value="%d" type="number" min="1" max="20" class="%s"></label>'
            '<button class="%s w-full">Save</button></form></div>'
            % (PANEL, CAP, esc(client.call), FIELD, client.tries, FIELD, BTN2))


def sidebar(client):
    info = client.link.info()
    picks = "".join(
        '<a href="/station?to=%s" class="%s">%s</a>'
        % (urllib.parse.quote(s), "block px-2 py-1 text-sm bg-stone-900 text-white"
           if s == client.peer_call else LINK, esc(s))
        for s in client.stations)
    current = info.get("profile") or client.link.name
    opts = "".join('<option value="%s"%s>%s</option>'
                   % (m, " selected" if m == current else "", MODE_NAMES.get(m, m))
                   for m in MODE_ORDER if m in PROFILES)
    rows = [("Mode", info["mode"]),
            ("Frames", "%d / %d B" % (info["short_mtu"], info["mtu"])),
            ("SNR", "%.1f dB" % info["snr"]),
            ("Channel", info["state"]),
            ("Occupancy", "%d%%" % info["occupancy"]),
            ("Heard", info["population"]),
            ("Retries", client.tries),
            ("CSMA", "on" if info["csma"] else "off")]
    stats = "".join('<div class="flex justify-between gap-2"><span class="text-stone-500">%s</span>'
                    '<span class="tabular-nums">%s</span></div>' % (k, esc(v)) for k, v in rows)
    return (
        '<div class="%s"><div class="%s">STATIONS</div><div class="p-1">%s</div>'
        '<form method="post" action="/station" class="p-2 border-t border-stone-300 flex gap-1">'
        '<input name="to" placeholder="Station ID" maxlength="12" required class="%s">'
        '<button class="%s">Go</button></form></div>'
        '%s'
        '<div class="%s"><div class="%s">MODEM</div>'
        '<form method="post" action="/mode" class="p-2 flex gap-1">'
        '<select name="mode" class="%s bg-white">%s</select>'
        '<button class="%s">Set</button></form>'
        '<div class="px-3 pb-3 space-y-1 text-xs">%s</div></div>'
        '%s%s%s'
        '<div class="%s p-1"><a href="/" class="%s">Threads</a>'
        '<a href="/new" class="%s">New thread</a></div>'
        % (PANEL, CAP, picks, FIELD, BTN,
           activity(client),
           PANEL, CAP, FIELD, opts, BTN, stats,
           rig_panel(client), link_panel(client), me_panel(client),
           PANEL, LINK, LINK))


def notice(text, ok=True):
    if not text:
        return ""
    tone = "border-stone-300 bg-white" if ok else "border-red-300 bg-red-50 text-red-800"
    return '<div class="border %s px-3 py-2 mb-4 text-sm">%s</div>' % (tone, esc(text))


def waiting(client, label, elapsed, estimate):
    head, detail, frac = progress_of(client, label, elapsed, estimate)
    bar = ('<div id="pb" class="h-3 bg-stone-900 anim" style="width:20%%"></div>' if frac < 0
           else '<div id="pb" class="h-3 bg-stone-900" style="width:%d%%"></div>'
           % int(100 * frac))
    return ('<div class="%s p-5">'
            '<div class="flex justify-between items-baseline mb-3">'
            '<span id="ph" class="text-sm font-medium">%s</span>'
            '<span id="pa" class="text-xs text-stone-500">attempt %d of %d</span></div>'
            '<div class="h-3 bg-stone-200 overflow-hidden">%s</div>'
            '<div id="pd" class="text-xs text-stone-500 mt-2">%s</div>'
            '<form method="post" action="/cancel" class="mt-4">'
            '<button class="%s">Cancel</button></form></div>'
            % (PANEL, esc(head), client.progress.get("attempt", 1),
               client.progress.get("tries", 1), bar, esc(detail), BTN2))


def progress_of(client, label, elapsed, estimate):
    prog = client.progress
    ft = client.link.frame_time(True)
    if not prog:
        return label, "%ds elapsed" % elapsed, -1
    phase, got, total = prog.get("phase"), prog.get("got", 0), prog.get("total", 0)
    sent, send_total = prog.get("sent", 0), prog.get("send_total", 0)
    if phase == "rx" and total:
        left = max(0, total - got)
        return (label, "receiving %d of %d segments, about %ds left, %ds elapsed"
                % (got, total, int(left * ft), elapsed), got / float(total))
    if phase == "tx" and send_total:
        air = getattr(client.link, "tx_ft", 0) or ft
        left = max(1, send_total - sent)
        return (label, "transmitting frame %d of %d, about %ds of air time left, %ds elapsed"
                % (min(sent + 1, send_total), send_total, int(round(left * air)), elapsed),
                sent / float(send_total))
    return (label, "waiting for %s, usually about %ds, %ds elapsed"
            % (prog.get("peer", "the station"), estimate, elapsed), -1)


def status_view(client, msg=""):
    return ('%s<h1 class="font-semibold text-lg mb-3">Idle</h1>'
            '<div class="space-x-2"><a href="/" class="%s">Threads</a>'
            '<a href="/new" class="%s">New thread</a></div>'
            % (notice(msg), BTN, BTN2))


def pager(base, cur, pages):
    if pages <= 1:
        return ""
    prev = '<a href="%s%d" class="px-2 py-1 border border-stone-300 bg-white">Prev</a>' % (base, cur - 1) \
        if cur > 0 else '<span class="px-2 py-1 border border-stone-200 text-stone-400">Prev</span>'
    nxt = '<a href="%s%d" class="px-2 py-1 border border-stone-300 bg-white">Next</a>' % (base, cur + 1) \
        if cur + 1 < pages else '<span class="px-2 py-1 border border-stone-200 text-stone-400">Next</span>'
    return ('<div class="flex items-center gap-2 mt-4 text-sm">%s<span class="text-stone-500">'
            '%d of %d</span>%s</div>' % (prev, cur + 1, pages, nxt))


def thread_list(data, msg="", stats="", client=None):
    rows = []
    threads = sorted(data.get("threads", []),
                     key=lambda x: (x.get("n", 0), x.get("t", 0)), reverse=True)
    for t in threads:
        size = t.get("z", 0)
        cost = ""
        if size and client is not None:
            secs = est_load(client, size, t["n"] + 1)
            cost = (' &middot; %s &middot; ~%s on %s'
                    % (human_bytes(size), human_secs(secs),
                       MODE_NAMES.get(client.link.name, client.link.name)))
        rows.append(
            '<li class="%s p-3">'
            '<a href="/t/%d" class="font-medium hover:underline">%s</a>'
            '<div class="text-xs text-stone-500 mt-1">%s &middot; %s &middot; %d %s%s</div>'
            '</li>' % (PANEL, t["i"], esc(t["s"]), esc(t["a"]), when(t["t"]),
                       t["n"], "reply" if t["n"] == 1 else "replies", cost))
    if not rows:
        rows.append('<li class="text-sm text-stone-500">No threads.</li>')
    return ('%s<div class="flex justify-between items-center mb-1">'
            '<h1 class="font-semibold">%d thread%s</h1>'
            '<a href="/new" class="%s">New thread</a></div>%s'
            '<ul class="space-y-2">%s</ul>%s'
            % (notice(msg), data.get("n", 0), "" if data.get("n") == 1 else "s", BTN, stats,
               "".join(rows), pager("/?p=", data.get("page", 0), data.get("pages", 1))))


def human_bytes(n):
    return "%.1f kB" % (n / 1024.0) if n >= 1024 else "%d B" % n


def human_secs(s):
    return "%dm %02ds" % (int(s) // 60, int(s) % 60) if s >= 60 else "%ds" % int(s)


def est_load(client, size, posts):
    if not size or not client.link.mtu_big:
        return 0
    link = client.link
    pages = max(1, -(-max(1, posts) // POSTS_PER_PAGE))
    big = -(-size // pages) + proto.HDR_LEN > link.mtu_small
    mtu = max(16, (link.mtu_big if big else link.mtu_small) - proto.HDR_LEN)
    frames = max(1, -(-size // mtu))
    turnaround = KEYUP + 2.3
    return (pages * (link.frame_time(False) + turnaround)
            + frames * (link.frame_time(big) + turnaround))


def transfer(client):
    x = client.last
    if not x.get("at"):
        return ""
    ratio = (" (%.1fx)" % (x["plain"] / x["wire"])) if x["wire"] and x["plain"] else ""
    quality = ""
    if x.get("snr") is not None:
        quality = " &middot; SNR %.1f dB" % x["snr"]
        if x.get("ber") is not None:
            quality += ", BER %.2f%%" % x["ber"]
        quality += " averaged over %d frame%s" % (x["frames"], "" if x["frames"] == 1 else "s")
    return ('<div class="text-xs text-stone-500 mb-3">%d B on air, %d B decoded%s '
            '&middot; %d segment%s in %.1f s<br>%d bps on air, %d bps effective%s</div>'
            % (x["wire"], x["plain"], ratio, x["segs"], "" if x["segs"] == 1 else "s",
               x["secs"], x["bps"], x["eff_bps"], quality))


def back_link(station):
    return ('<a href="/" class="%s inline-block mb-3">Back to threads on %s</a>'
            % (BTN2, esc(station)))


def thread_view(data, station, msg="", stats=""):
    posts = []
    for p in data.get("posts", []):
        posts.append(
            '<article class="%s p-3">'
            '<div class="mb-2"><span class="text-base font-bold text-stone-900">%s</span>'
            '<span class="text-xs text-stone-500"> &middot; %s</span></div>'
            '<div class="whitespace-pre-wrap text-sm">%s</div></article>'
            % (PANEL, esc(p["a"]), when(p["t"]), esc(p["b"])))
    form = ('<form method="post" action="/t/%d/reply" class="mt-4 space-y-2">'
            '<textarea name="body" rows="4" required placeholder="Reply" class="%s"></textarea>'
            '<button class="%s">Send</button></form>' % (data.get("i", 0), FIELD, BTN))
    return ('%s%s<h1 class="font-semibold text-lg mb-1">%s</h1>%s'
            '<div class="space-y-2">%s</div>%s%s'
            % (notice(msg), back_link(station), esc(data.get("s", "")), stats,
               "".join(posts),
               pager("/t/%d?p=" % data.get("i", 0), data.get("page", 0), data.get("pages", 1)),
               form))


def new_form(station, msg=""):
    return ('%s%s<h1 class="font-semibold text-lg mb-3">New thread</h1>'
            '<form method="post" action="/new" class="space-y-2">'
            '<input name="subj" maxlength="72" required placeholder="Subject" class="%s">'
            '<textarea name="body" rows="6" required placeholder="Message" class="%s"></textarea>'
            '<button class="%s">Post</button></form>'
            % (notice(msg), back_link(station), FIELD, FIELD, BTN))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    client = None

    def log_message(self, *_):
        pass

    def reply(self, body, code=200):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def render(self, title, body, refresh=0):
        self.reply(layout(title, body, sidebar(self.client), refresh))

    def redirect(self, where):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def form(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode("utf-8", "replace")
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}

    def link_action(self, fields):
        what = fields.get("do", "")
        link = self.client.link
        if what == "off":
            self.client.cancel()
            link.stop()
            return self.redirect("/status?m=" + urllib.parse.quote("Modem disconnected"))
        if what == "set":
            kiss = hostport(fields.get("kiss", ""), 8001)
            control = hostport(fields.get("control", ""), 8073)
            if kiss is None or control is None:
                return self.redirect("/status?m=" + urllib.parse.quote("Bad host:port"))
            self.client.cancel()
            link.set_endpoints(kiss, control)
        ok = link.start()
        note = "Modem connected" if ok else (link.error or "Could not connect")
        return self.redirect("/status?m=" + urllib.parse.quote(note))

    def estimate(self):
        return int(self.client.link.frame_time(True) * 2 + 6)

    def wait_page(self, job):
        body = waiting(self.client, job["label"],
                       int(time.time() - job["start"]), self.estimate())
        self.reply(layout("Waiting", body, sidebar(self.client), refresh=3, poll=True))

    def send_json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def fetch(self, key, fn, label):
        job = self.client.jobs.take(key)
        if job is None:
            job = self.client.jobs.submit(key, fn, label)
        if job["done"]:
            return job["result"]
        self.wait_page(job)
        return None

    def start_job(self, fn, label):
        token = "%08x" % random.randrange(1 << 32)
        self.client.jobs.submit(("w", token), fn, label)
        self.redirect("/w/" + token)

    def follow(self, token):
        job = self.client.jobs.take(("w", token))
        if job is None:
            return self.redirect("/status")
        if not job["done"]:
            return self.wait_page(job)
        out = job["result"]
        if out.get("ok"):
            return self.redirect(out.get("goto", "/"))
        return self.render("Error", notice(out.get("err", "send failed"), False))

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        msg = q.get("m", [""])[0]
        page_n = int(q.get("p", ["0"])[0] or 0)
        parts = [p for p in url.path.split("/") if p]
        try:
            if not parts:
                data = self.fetch(("list", self.client.peer_call, page_n),
                                  lambda: self.client.list_threads(page_n),
                                  "%s: thread list" % self.client.peer_call)
                if data is None:
                    return
                if not data.get("ok"):
                    return self.render("HF FORUM", notice(data.get("err"), False))
                return self.render("HF FORUM",
                                   thread_list(data, msg, transfer(self.client),
                                               self.client))
            if parts[0] == "new":
                return self.render("New thread", new_form(self.client.peer_call, msg))
            if parts[0] == "progress":
                c = self.client
                prog = c.progress
                started = prog.get("since", time.time()) if prog else time.time()
                live = [j["label"] for j in list(c.jobs.jobs.values()) if not j["done"]]
                head, detail, frac = progress_of(
                    c, live[0] if live else "%s: working" % c.peer_call,
                    int(time.time() - started), self.estimate())
                return self.send_json({"active": bool(c.pend), "frac": frac,
                                       "headline": head, "detail": detail,
                                       "attempt": prog.get("attempt", 1) if prog else 1,
                                       "tries": prog.get("tries", c.tries) if prog else c.tries,
                                       "elapsed": int(time.time() - started)})
            if parts[0] == "status":
                return self.render("Status", status_view(self.client, msg))
            if parts[0] == "station":
                self.client.cancel()
                self.client.set_peer(q.get("to", [""])[0])
                return self.redirect("/")
            if parts[0] == "w" and len(parts) == 2:
                return self.follow(parts[1])
            if parts[0] == "t" and len(parts) == 2:
                tid = int(parts[1])
                data = self.fetch(("thread", self.client.peer_call, tid, page_n),
                                  lambda: self.client.get_thread(tid, page_n),
                                  "%s: thread %d" % (self.client.peer_call, tid))
                if data is None:
                    return
                if not data.get("ok"):
                    return self.render("Thread", notice(data.get("err"), False))
                return self.render(data.get("s", "Thread"),
                                   thread_view(data, self.client.peer_call, msg,
                                               transfer(self.client)))
        except (ValueError, KeyError) as exc:
            return self.render("Error", notice(str(exc), False))
        self.reply(layout("Not found", notice("Not found", False), sidebar(self.client)), 404)

    def do_POST(self):
        parts = [p for p in urllib.parse.urlparse(self.path).path.split("/") if p]
        fields = self.form()
        body = " ".join(fields.get("body", "").split())
        try:
            if parts == ["cancel"]:
                n = self.client.cancel()
                note = "Cancelled" if n else "Nothing in flight"
                return self.redirect("/status?m=" + urllib.parse.quote(note))
            if parts == ["station"]:
                self.client.cancel()
                self.client.set_peer(fields.get("to", ""))
                return self.redirect("/")
            if parts == ["mode"]:
                want = fields.get("mode", "")
                err = self.client.link.set_profile(want)
                live = self.client.link.info()
                note = err or ("Modem set to %s" % (live["mode"] or want))
                return self.redirect("/status?m=" + urllib.parse.quote(note))
            if parts == ["link"]:
                return self.link_action(fields)
            if parts == ["rig"]:
                try:
                    khz = float(fields.get("khz", "0"))
                except ValueError:
                    khz = 0
                if khz <= 0:
                    note = "Enter a frequency in kHz"
                elif self.client.link.set_freq(round(khz * 1000)):
                    note = "Tuned %.3f kHz" % khz
                else:
                    note = "The rig refused that frequency"
                return self.redirect("/status?m=" + urllib.parse.quote(note))
            if parts == ["me"]:
                notes = []
                call = fields.get("call", "")
                if call and call.strip().upper() != self.client.call:
                    self.client.set_call(call)
                    notes.append("Callsign %s" % self.client.call)
                try:
                    n = int(fields.get("tries", 0))
                    if 1 <= n <= 20 and n != self.client.tries:
                        self.client.tries = n
                        notes.append("%d retries" % n)
                except ValueError:
                    pass
                note = ", ".join(notes) or "No change"
                return self.redirect("/status?m=" + urllib.parse.quote(note))
            if parts == ["new"]:
                subj = " ".join(fields.get("subj", "").split())
                if not subj or not body:
                    return self.render("New thread",
                                       new_form(self.client.peer_call,
                                                "Subject and message required"))
                return self.start_job(lambda: goto(self.client.post(subj, body)),
                                      "%s: posting" % self.client.peer_call)
            if len(parts) == 3 and parts[0] == "t" and parts[2] == "reply":
                tid = int(parts[1])
                if not body:
                    return self.redirect("/t/%d?m=%s" % (tid, urllib.parse.quote("Empty reply")))
                return self.start_job(lambda: goto(self.client.reply(tid, body), tid),
                                      "%s: replying" % self.client.peer_call)
        except (ValueError, KeyError) as exc:
            return self.render("Error", notice(str(exc), False))
        self.reply(layout("Not found", notice("Not found", False), sidebar(self.client)), 404)


def goto(out, tid=None):
    if out.get("ok"):
        return dict(out, goto="/t/%d" % (tid or out.get("i", 0)))
    return out


def serve(client, host, port, log=print):
    Handler.client = client
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    log("web frontend on http://%s:%d" % (host, port))
    httpd.serve_forever()
