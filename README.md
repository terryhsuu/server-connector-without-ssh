# server-agent

A lightweight remote shell over TLS. Run `agent_server.py` on the remote machine and `client.py` on your local machine to get a full interactive terminal (PTY) — vim, top, Ctrl+C, and window resize all work.

Built with Python stdlib only. No `pip install` required on either end.

---

## How it works

```
[laptop]  client.py  ──TLS──▶  agent_server.py  [remote server]
```

If the remote server is behind a firewall, there are two options:

**Option A — Tailscale (recommended):** join both machines to the same Tailscale network and connect directly via the Tailscale IP. No relay, no open ports.

```
[laptop]  client.py  ──Tailscale──▶  agent_server.py  [remote server]
```

**Option B — bore relay:** both sides make outbound connections to a relay server, so no inbound port needs to be opened.

```
[laptop]  client.py  ──TCP──▶  bore.pub  ◀──TCP──  bore + agent_server.py  [remote server]
```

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

### Via Tailscale (recommended for firewall situations)

Tailscale creates a private mesh network between your devices. Once both machines are on the same Tailscale network, they can reach each other directly with no relay and no open ports.

**Step 1 — Install Tailscale on the remote server.**

If you have root:
```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

If you have no root (userspace networking mode):
```bash
# check architecture: uname -m  →  x86_64 or aarch64
curl -fsSL https://pkgs.tailscale.com/stable/tailscale_latest_amd64.tgz | tar -xz --strip-components=1 -C ~/
# (replace amd64 with arm64 for aarch64)

~/tailscaled --tun=userspace-networking \
    --state=~/.tailscale.state \
    --socket=~/.tailscale.sock &

~/tailscale --socket=~/.tailscale.sock up
# open the printed URL in a browser to authenticate
```

**Step 2 — Install Tailscale on your laptop** (if not already): https://tailscale.com/download

**Step 3 — Get the server's Tailscale IP:**

```bash
~/tailscale --socket=~/.tailscale.sock ip   # prints 100.x.x.x
```

**Step 4a — SSH over Tailscale (replaces the Python scripts entirely)**

If the server has no sshd, run one on a non-privileged port — no root needed:

```bash
# Generate host keys
mkdir ~/.ssh-server
ssh-keygen -t ed25519 -f ~/.ssh-server/ssh_host_ed25519_key -N ""

# Write sshd_config
cat > ~/.ssh-server/sshd_config << 'EOF'
Port 2222
HostKey /home/<user>/.ssh-server/ssh_host_ed25519_key
PidFile /home/<user>/.ssh-server/sshd.pid
AuthorizedKeysFile .ssh/authorized_keys
PasswordAuthentication no
UsePAM no
Subsystem sftp /usr/lib/openssh/sftp-server
EOF

# Start sshd
/usr/sbin/sshd -f ~/.ssh-server/sshd_config
```

Make sure your laptop's public key (`~/.ssh/id_ed25519.pub`) is in `~/.ssh/authorized_keys` on the server:

```bash
echo "ssh-ed25519 AAAA..." >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

Connect from your laptop:

```bash
ssh -p 2222 <user>@100.x.x.x
```

For VS Code Remote SSH, add to `~/.ssh/config` on your laptop:

```
Host mew
    HostName 100.x.x.x
    User <user>
    Port 2222
```

Then connect via VS Code → Remote Explorer → SSH.

**Step 4b — agent_server.py over Tailscale (if you prefer the Python client)**

On the remote server:
```bash
export AGENT_TOKEN=<your_token>
python3 ~/server-agent/agent_server.py --host 0.0.0.0 --port 7373 &
```

On your laptop:
```bash
export AGENT_TOKEN=<your_token>
python3 client.py --host 100.x.x.x --port 7373
```

---

### Via bore relay (alternative when Tailscale is not available)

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

Store the token in a file so crontab can read it without embedding it in plaintext:

```bash
echo "<your_token>" > ~/.agent_token
chmod 600 ~/.agent_token
```

Then set the crontab (use absolute paths — crontab doesn't expand `~`):

**With Tailscale + SSH:**

```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot /home/<user>/tailscaled --tun=userspace-networking --state=/home/<user>/.tailscale.state --socket=/home/<user>/.tailscale.sock >> /tmp/tailscaled.log 2>&1
@reboot sleep 5 && /usr/sbin/sshd -f /home/<user>/.ssh-server/sshd_config >> /tmp/sshd.log 2>&1
EOF
) | crontab -
```

**With Tailscale + agent_server.py:**

```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot /home/<user>/tailscaled --tun=userspace-networking --state=/home/<user>/.tailscale.state --socket=/home/<user>/.tailscale.sock >> /tmp/tailscaled.log 2>&1
@reboot sleep 10 && export AGENT_TOKEN=$(cat /home/<user>/.agent_token); python3 /home/<user>/server-agent/agent_server.py --host 0.0.0.0 >> /tmp/agent.log 2>&1
EOF
) | crontab -
```

Verify:

```bash
crontab -l
```

Logs after reboot: `/tmp/tailscaled.log` and `/tmp/agent.log`.

**With bore (alternative):**

```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot sleep 5 && export AGENT_TOKEN=$(cat /home/<user>/.agent_token); python3 /home/<user>/server-agent/agent_server.py --host 127.0.0.1 >> /tmp/agent.log 2>&1
@reboot sleep 10 && /home/<user>/bore local 7373 --to bore.pub >> /tmp/bore.log 2>&1
EOF
) | crontab -
```

---

## Stopping background processes

When started manually with `&`, remember to kill the processes when done:

```bash
pkill -f agent_server.py
pkill -f tailscaled
pkill -f bore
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
