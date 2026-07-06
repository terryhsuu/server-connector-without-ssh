#!/usr/bin/env python3
"""
Remote Shell Client
-------------------
Runs on the local machine. Connects to agent_server.py directly or
via a bore relay when the server is behind a firewall.

Usage:
    export AGENT_TOKEN=<same token as the server>
    python3 client.py --host bore.pub --port 5823
    python3 client.py --host <server_ip> --port 7373 --fingerprint <sha256_hex>

No third-party packages required — stdlib only.
"""
import os
import sys
import ssl
import socket
import struct
import json
import select
import signal
import tty
import termios
import threading
import argparse
import hashlib

MAGIC_AUTH   = b'A'
MAGIC_DATA   = b'D'
MAGIC_RESIZE = b'R'
MAGIC_ERROR  = b'E'


def send_frame(sock, ftype, payload=b''):
    sock.sendall(ftype + struct.pack('>I', len(payload)) + payload)


def recv_exact(sock, n):
    buf = b''
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def read_frame(sock):
    header = recv_exact(sock, 5)
    if header is None:
        return None, None
    ftype = header[0:1]
    (length,) = struct.unpack('>I', header[1:5])
    payload = recv_exact(sock, length) if length else b''
    return ftype, payload


def get_terminal_size():
    try:
        import fcntl
        result = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b'\x00' * 8)
        rows, cols = struct.unpack('HHHH', result)[:2]
        return cols, rows
    except Exception:
        return 80, 24


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='localhost')
    parser.add_argument('--port', type=int, default=7373)
    parser.add_argument('--fingerprint', default=None,
                        help='Server cert SHA-256 fingerprint (hex). Omit to skip verification.')
    args = parser.parse_args()

    token = os.environ.get('AGENT_TOKEN')
    if not token:
        print('AGENT_TOKEN environment variable not set')
        sys.exit(1)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # cert is verified via fingerprint below

    print(f'[*] Connecting to {args.host}:{args.port} ...')
    raw_sock = socket.create_connection((args.host, args.port), timeout=10)
    raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    tls_sock = ctx.wrap_socket(raw_sock, server_hostname=args.host)

    if args.fingerprint:
        der = tls_sock.getpeercert(binary_form=True)
        fp = hashlib.sha256(der).hexdigest()
        expected = args.fingerprint.replace(':', '').lower()
        if fp != expected:
            print(f'[!] Fingerprint mismatch! expected {expected}, got {fp}')
            tls_sock.close()
            sys.exit(1)
        print(f'[+] Certificate fingerprint verified')

    tls_sock.settimeout(None)
    send_frame(tls_sock, MAGIC_AUTH, token.encode())

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    stop_flag = threading.Event()

    def restore_terminal():
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        except Exception:
            pass

    def socket_to_stdout():
        try:
            while not stop_flag.is_set():
                ftype, payload = read_frame(tls_sock)
                if ftype is None:
                    break
                if ftype == MAGIC_DATA:
                    os.write(sys.stdout.fileno(), payload)
                elif ftype == MAGIC_ERROR:
                    restore_terminal()
                    sys.stderr.write(f'\r\n[!] Server error: {payload.decode()}\r\n')
                    break
        finally:
            stop_flag.set()

    def send_resize():
        cols, rows = get_terminal_size()
        try:
            send_frame(tls_sock, MAGIC_RESIZE,
                       json.dumps({'cols': cols, 'rows': rows}).encode())
        except Exception:
            pass

    def handle_sigwinch(signum, frame):
        send_resize()

    try:
        tty.setraw(fd)
        signal.signal(signal.SIGWINCH, handle_sigwinch)
        send_resize()

        reader = threading.Thread(target=socket_to_stdout, daemon=True)
        reader.start()

        while not stop_flag.is_set():
            r, _, _ = select.select([fd], [], [], 0.05)
            if not r:
                continue
            try:
                data = os.read(fd, 1024)
            except OSError:
                break
            if not data:
                break
            try:
                send_frame(tls_sock, MAGIC_DATA, data)
            except OSError:
                break

        stop_flag.set()

    except KeyboardInterrupt:
        pass
    finally:
        restore_terminal()
        try:
            tls_sock.close()
        except Exception:
            pass
        sys.stdout.write('\r\n[*] Disconnected\r\n')


if __name__ == '__main__':
    main()
