# server-agent

A lightweight remote shell over TLS. Run `agent_server.py` on the remote machine and `client.py` on your local machine to get a full interactive terminal (PTY) — vim, top, Ctrl+C, and window resize all work.

Built with Python stdlib only. No `pip install` required on either end.

---

## How it works

```
[laptop]  client.py  ──TLS──▶  agent_server.py  [remote server]
```

If the remote server is behind a firewall (e.g. a university server), use [bore](https://github.com/ekzhang/bore) as a relay:

```
[laptop]  client.py  ──TCP──▶  bore.pub  ◀──TCP──  bore + agent_server.py  [remote server]
```

Both sides make outbound connections to bore.pub, so no inbound port needs to be opened.

---

## Setup

### 1. Generate a self-signed TLS certificate (on the remote server)

```bash
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem \
    -days 3650 -nodes -subj "/CN=agent"
chmod 600 key.pem
```

### 2. Generate a shared token

```bash
openssl rand -hex 32
# e.g. a3f8c2...  — copy this, you need it on both machines
```

---

## Usage

### Direct connection (server port is reachable)

**On the remote server:**

```bash
export AGENT_TOKEN=<your_token>
python3 agent_server.py --host 0.0.0.0 --port 7373 --cert cert.pem --key key.pem
```

**On your laptop:**

```bash
export AGENT_TOKEN=<your_token>
python3 client.py --host <server_ip> --port 7373
```

---

### Via bore relay (server is behind a firewall)

This is the recommended setup when you cannot open inbound ports on the server.

**Step 1 — Download bore on the remote server (no root needed):**

```bash
# check your architecture first
uname -m   # x86_64 or aarch64

# x86_64
curl -L https://github.com/ekzhang/bore/releases/download/v0.6.0/bore-v0.6.0-x86_64-unknown-linux-musl.tar.gz | tar -xz -C ~/
# aarch64
curl -L https://github.com/ekzhang/bore/releases/download/v0.6.0/bore-v0.6.0-aarch64-unknown-linux-musl.tar.gz | tar -xz -C ~/

chmod +x ~/bore
```

**Step 2 — Start the agent and the tunnel on the remote server:**

```bash
export AGENT_TOKEN=<your_token>
python3 ~/server-agent/agent_server.py --host 127.0.0.1 --port 7373 &
~/bore local 7373 --to bore.pub
# bore will print: listening at bore.pub:XXXXX  ← note this port
```

**Step 3 — Connect from your laptop:**

```bash
export AGENT_TOKEN=<your_token>
python3 client.py --host bore.pub --port XXXXX
```

---

## Certificate fingerprint verification (optional but recommended)

To prevent man-in-the-middle attacks when using a relay, pin the server's certificate fingerprint.

**Get the fingerprint (on the remote server):**

```bash
openssl x509 -in cert.pem -noout -fingerprint -sha256
# SHA256 Fingerprint=AA:BB:CC:...
```

**Pass it to the client:**

```bash
python3 client.py --host bore.pub --port XXXXX --fingerprint AA:BB:CC:...
```

The client will abort the connection if the fingerprint doesn't match.

---

## Auto-start on the remote server (no root required)

Add to crontab so the agent restarts after a reboot:

```bash
crontab -e
```

Add this line:

```
@reboot export AGENT_TOKEN=<your_token>; python3 /home/<user>/server-agent/agent_server.py --host 127.0.0.1 >> /tmp/agent.log 2>&1
```

For the bore tunnel, add a second line:

```
@reboot sleep 5 && /home/<user>/bore local 7373 --to bore.pub >> /tmp/bore.log 2>&1
```

---

## Protocol reference

All messages use a simple framing protocol over TLS:

```
| type (1 byte) | length (4 bytes, big-endian) | payload |
```

| Type byte | Meaning                        |
|-----------|-------------------------------|
| `A`       | Auth — first frame, carries the token |
| `D`       | Data — raw terminal bytes      |
| `R`       | Resize — JSON `{"cols": N, "rows": N}` |
| `E`       | Error — server-side error message |

New frame types can be added without breaking existing clients.
