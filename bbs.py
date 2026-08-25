#!/usr/bin/env python3
import argparse
import sys
import threading
import time
import webbrowser

from hf_forum import client as client_mod
from hf_forum import link as link_mod
from hf_forum import server as server_mod
from hf_forum import web
from hf_forum.store import Store


def stamp(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


def hostport(text, default_port):
    host, _, port = str(text).rpartition(":")
    if not port.isdigit():
        return (port or host or "127.0.0.1", default_port)
    return (host or "127.0.0.1", int(port))


def make_link(args, call):
    return link_mod.Modem73Link(call, args.profile,
                                hostport(args.kiss, 8001), hostport(args.control, 8073),
                                csma=(False if args.no_csma else
                                      True if args.csma else None), log=stamp)


def main():
    ap = argparse.ArgumentParser(description="HF bulletin board over MODEM73")
    ap.add_argument("role", nargs="?", default="client",
                    choices=["server", "client", "ping"])
    ap.add_argument("-c", "--call", default="N0CALL", help="own callsign")
    ap.add_argument("-s", "--peer", default="HFBBS", help="server callsign (client side)")
    ap.add_argument("-p", "--profile", default="rdm600", choices=sorted(link_mod.PROFILES),
                    help="modem73 mode profile")
    ap.add_argument("--kiss", default="127.0.0.1:8001")
    ap.add_argument("--control", default="127.0.0.1:8073")
    ap.add_argument("--csma", action="store_true",
                    help="force CSMA on in the modem (default: leave the modem alone)")
    ap.add_argument("--no-csma", action="store_true",
                    help="force CSMA off in the modem")
    ap.add_argument("--tries", type=int, default=3,
                    help="how many times a request is retransmitted before giving up")
    ap.add_argument("--db", default="forum.db")
    ap.add_argument("--http", default="127.0.0.1:8080")
    ap.add_argument("--name", default="HF FORUM")
    ap.add_argument("--schedule", help="JSON file of UTC hour rules for automatic retuning")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    call = args.peer if args.role == "server" and args.call == "N0CALL" else args.call
    link = make_link(args, call)
    if args.role == "server":
        if not link.start():
            stamp("cannot reach the modem, giving up")
            return sys.exit(1)
        srv = server_mod.Server(link, Store(args.db), call, args.name, stamp)
        if args.schedule:
            srv.load_schedule(args.schedule)
        return srv.run()

    cli = client_mod.Client(link, args.call, args.peer, tries=args.tries, log=stamp)
    if not cli.start():
        stamp("modem not connected, use the panel in the browser to connect")
    if args.role == "ping":
        stamp("info:", cli.info())
        stamp("list:", cli.list_threads(0))
        return
    host, port = hostport(args.http, 8080)
    url = "http://%s:%d" % ("127.0.0.1" if host == "0.0.0.0" else host, port)
    if not args.no_browser:
        opener = threading.Timer(1.0, lambda: webbrowser.open(url))
        opener.daemon = True
        opener.start()
    web.serve(cli, host, port, stamp)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
