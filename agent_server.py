#!/usr/bin/env python3
"""
Remote Shell Agent
------------------
Runs on the remote server. Listens on a TLS port, verifies the token,
then forks a PTY shell and relays I/O over the encrypted connection.

Usage:
    export AGENT_TOKEN=$(openssl rand -hex 32)   # must match the client
    python3 agent_server.py --port 7373 --cert cert.pem --key key.pem

No third-party packages required — stdlib only.
"""
import os
import sys
import ssl
import socket
import struct
import json
import signal
import pty
import fcntl
import termios
import hmac
import argparse
import threading
import traceback

MAGIC_AUTH = b'A'
MAGIC_DATA = b'D'
MAGIC_RESIZE = b'R'
MAGIC_ERROR = b'E'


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


def set_winsize(fd, cols, rows):
    winsize = struct.pack('HHHH', rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def handle_client(conn, addr, token, shell):
    print(f"[+] connection from {addr}")
    pid = None
    try:
        # first frame must be the auth token
        ftype, payload = read_frame(conn)
        if ftype != MAGIC_AUTH or payload is None or not hmac.compare_digest(payload, token.encode()):
            send_frame(conn, MAGIC_ERROR, b'auth failed')
            print(f"[!] {addr} auth failed, closing")
            return

        pid, master_fd = pty.fork()
        if pid == 0:
            # child process: exec the shell
            os.execvp(shell, [shell])
            os._exit(1)

        stop_flag = threading.Event()

        def pty_to_socket():
            while not stop_flag.is_set():
                try:
                    data = os.read(master_fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                try:
                    send_frame(conn, MAGIC_DATA, data)
                except OSError:
                    break
            stop_flag.set()
            # unblock the main thread's read_frame after the shell exits
            try:
                conn.shutdown(socket.SHUT_RD)
            except Exception:
                pass

        reader = threading.Thread(target=pty_to_socket, daemon=True)
        reader.start()

        while not stop_flag.is_set():
            ftype, payload = read_frame(conn)
            if ftype is None:
                break
            if ftype == MAGIC_DATA:
                try:
                    os.write(master_fd, payload)
                except OSError:
                    break
            elif ftype == MAGIC_RESIZE:
                try:
                    size = json.loads(payload)
                    set_winsize(master_fd, size['cols'], size['rows'])
                except Exception:
                    pass
        stop_flag.set()
    except (BrokenPipeError, ConnectionResetError):
        pass
    except Exception:
        traceback.print_exc()
    finally:
        if pid:
            try:
                os.kill(pid, signal.SIGHUP)
                os.waitpid(pid, 0)
            except Exception:
                pass
        conn.close()
        print(f"[-] {addr} disconnected")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=7373)
    parser.add_argument('--cert', default='cert.pem')
    parser.add_argument('--key', default='key.pem')
    parser.add_argument('--shell', default=os.environ.get('SHELL', '/bin/bash'))
    args = parser.parse_args()

    token = os.environ.get('AGENT_TOKEN')
    if not token:
        print('AGENT_TOKEN environment variable not set (suggested: openssl rand -hex 32)')
        sys.exit(1)

    if not (os.path.exists(args.cert) and os.path.exists(args.key)):
        print(f'Certificate files not found: {args.cert} / {args.key}. See README to generate a self-signed cert.')
        sys.exit(1)

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=args.cert, keyfile=args.key)

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.host, args.port))
    sock.listen(5)
    print(f"[*] Agent started, listening on {args.host}:{args.port}, shell={args.shell}")

    with ctx.wrap_socket(sock, server_side=True) as ssock:
        while True:
            try:
                conn, addr = ssock.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except ssl.SSLError as e:
                print(f"[!] TLS handshake failed: {e}")
                continue
            t = threading.Thread(target=handle_client, args=(conn, addr, token, args.shell), daemon=True)
            t.start()


if __name__ == '__main__':
    main()

