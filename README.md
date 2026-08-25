# modem73 Demo HF Forum

A dead simple bulletin board that runs over HF radio, built as an example of driving [MODEM73](https://modem73.app) from an application with the control port and best practices. 

## Install

```bash
pip install -r requirements.txt
```
(or just pip/pipx/whatever `zstandard` which is the only dependency )

Needs Python 3.9 or newer and a running `modem73` on each end.

## Run the server 

```bash
python3 bbs.py server --peer HFBBS --db forum.db #
```

## Run a client

First start `modem73`. Then, to run as a client just run:

```bash
python3 bbs.py  
```

and configure your KISS and CONTROL port from the running web application

## Protocol

Every request and response is JSON, compressed with zstd against a small shared dictionary of the field names the forum uses.

The compressed payload is cut into segments that each fit one PHY frame. The 8 byte header on every segment is:

| Field | Size | Meaning |
|---|---|---|
| flags | 1 | version, frame type, plain payload bit |
| src | 2 | sender station id, from a hash of the callsign |
| dst | 2 | receiver station id |
| conv | 1 | conversation id, chosen by the client |
| seg | 1 | segment index |
| total | 1 | segment count |

Frame types are REQ, RSP, ACK and NAK. The modem only hands up frames that pass its own CRC, so there is no checksum here.

A receiver that is missing segments sends a NAK carrying a bitmap of what it did not get, and only those segments are resent. 

The client ACKs a complete response of which lets the server drop it from the cache. A repeated request for a conversation still in the cache is answered from it rather than being run twice.

## Limits

This is a demonstration program. There is no authentication, or encryption, so anything heard on frequency is taken at face value, and callsigns are self declared. Station ids are a 16 bit hash, which is fine for the handful of stations that fit on one HF channel but is not a namespace. Threads and posts are capped at 72 and 1200 characters.
