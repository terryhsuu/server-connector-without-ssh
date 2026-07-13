# server-agent

Tools for accessing a remote server without VPN, when the server is behind a firewall and has no public-facing SSH.

---

## Approach A — Tailscale + SSH (recommended)

Tailscale creates a private mesh network between your devices. Once both machines join the same Tailscale network, you can SSH directly via the Tailscale IP — no relay, no VPN, no open ports required. This approach needs no Python scripts.

### 1. Install Tailscale on the remote server

**With root:**
```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

**Without root (userspace networking mode):**
```bash
# Check architecture first: uname -m  →  x86_64 or aarch64
curl -fsSL https://pkgs.tailscale.com/stable/tailscale_latest_amd64.tgz | tar -xz --strip-components=1 -C ~/
# (replace amd64 with arm64 for aarch64)

nohup /home/<user>/tailscaled --tun=userspace-networking \
    --state=/home/<user>/.tailscale.state \
    --socket=/home/<user>/.tailscale.sock >> /tmp/tailscaled.log 2>&1 &

/home/<user>/tailscale --socket=/home/<user>/.tailscale.sock up
# Open the printed URL in a browser to authenticate
```

> **Why `nohup`?** Processes started with `&` are children of the current shell and will be killed when the SSH session ends. `nohup` detaches the process so it survives disconnects.

> **Use absolute paths, not `~`.** Bash happens to expand `~` inside `--flag=~/...` values, but `/bin/sh` (what cron uses) does not. If any of these commands ever run under a non-expanding shell, you'll end up with a literal directory named `~` in your home dir (e.g. `~/~/.tailscale.state`) instead of `~/.tailscale.state`, and the crontab job below — which uses absolute paths — will silently point at a different, unauthenticated state file. Always spell out `/home/<user>/...` in `--state=` and `--socket=`. If you suspect this already happened, check with `ls -la ~/'~'`.

> **Alias for convenience.** Add to `~/.bashrc` so you don't need to type `--socket=` every time:
> ```bash
> alias tailscale='/home/<user>/tailscale --socket=/home/<user>/.tailscale.sock'
> ```

### 2. Install Tailscale on your laptop

Download from https://tailscale.com/download, then sign in with the same account.

### 3. Get the server's Tailscale IP

```bash
~/tailscale --socket=~/.tailscale.sock ip   # prints 100.x.x.x
```

### 4. Check whether sshd is already running

The server may already have a system sshd running (check with `ss -tlnp | grep sshd` or `sudo grep -i "^Port" /etc/ssh/sshd_config`). If so, just use its existing port — no need to set anything up. Only fall back to a non-privileged sshd of your own if no sshd is reachable:

```bash
mkdir ~/.ssh-server
ssh-keygen -t ed25519 -f ~/.ssh-server/ssh_host_ed25519_key -N ""

cat > ~/.ssh-server/sshd_config << 'EOF'
Port 2222
HostKey /home/<user>/.ssh-server/ssh_host_ed25519_key
PidFile /home/<user>/.ssh-server/sshd.pid
AuthorizedKeysFile .ssh/authorized_keys
PasswordAuthentication no
UsePAM no
Subsystem sftp /usr/lib/openssh/sftp-server
EOF

/usr/sbin/sshd -f ~/.ssh-server/sshd_config
```

Add your laptop's public key to the server:
```bash
echo "ssh-ed25519 AAAA..." >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

### 5. Connect

```bash
ssh -p <port> <user>@100.x.x.x
```

**VS Code Remote SSH** — add to `~/.ssh/config` on your laptop:
```
Host mew
    HostName 100.x.x.x
    User <user>
    Port <port>
```

---

## Approach B — Python agent (agent_server.py + client.py)

A custom PTY shell over TLS. Full interactive terminal — vim, top, Ctrl+C, and window resize all work. No `pip install` required on either end.

Use this if you prefer a standalone client instead of SSH, or want to extend the protocol.

### 1. Generate a TLS certificate (on the remote server)

```bash
openssl req -x509 -newkey rsa:4096 -keyout key.pem -out cert.pem \
    -days 3650 -nodes -subj "/CN=agent"
chmod 600 key.pem
```

### 2. Generate a shared token

```bash
openssl rand -hex 32
# Copy this — you need it on both machines
```

### 3a. Connect via Tailscale

On the remote server:
```bash
export AGENT_TOKEN=<your_token>
nohup python3 ~/server-agent/agent_server.py --host 0.0.0.0 --port 7373 >> /tmp/agent.log 2>&1 &
```

On your laptop:
```bash
export AGENT_TOKEN=<your_token>
python3 client.py --host 100.x.x.x --port 7373
```

### 3b. Connect via bore relay (when Tailscale is unavailable)

Download bore on the remote server (no root needed):
```bash
# x86_64
curl -L https://github.com/ekzhang/bore/releases/download/v0.6.0/bore-v0.6.0-x86_64-unknown-linux-musl.tar.gz | tar -xz -C ~/
# aarch64
curl -L https://github.com/ekzhang/bore/releases/download/v0.6.0/bore-v0.6.0-aarch64-unknown-linux-musl.tar.gz | tar -xz -C ~/
chmod +x ~/bore
```

Start the agent and tunnel:
```bash
export AGENT_TOKEN=<your_token>
nohup python3 ~/server-agent/agent_server.py --host 127.0.0.1 --port 7373 >> /tmp/agent.log 2>&1 &
~/bore local 7373 --to bore.pub
# bore prints: listening at bore.pub:XXXXX  ← note this port
```

On your laptop:
```bash
export AGENT_TOKEN=<your_token>
python3 client.py --host bore.pub --port XXXXX
```

### Certificate fingerprint verification (optional)

Pin the server cert to prevent MITM attacks when using a relay:

```bash
# On the remote server — get the fingerprint
openssl x509 -in cert.pem -noout -fingerprint -sha256
# SHA256 Fingerprint=AA:BB:CC:...
```

```bash
# On your laptop — pass it to the client
python3 client.py --host bore.pub --port XXXXX --fingerprint AA:BB:CC:...
```

---

## Auto-start on reboot (no root required)

Crontab runs outside any shell session, so processes started here survive disconnects without needing `nohup`.

Store the agent token in a file (avoids embedding it in crontab):
```bash
echo "<your_token>" > ~/.agent_token
chmod 600 ~/.agent_token
```

Set the crontab — **use absolute paths**, crontab does not expand `~`:

**Tailscale + SSH:**
```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot /home/<user>/tailscaled --tun=userspace-networking --state=/home/<user>/.tailscale.state --socket=/home/<user>/.tailscale.sock >> /tmp/tailscaled.log 2>&1
EOF
) | crontab -
```

Only add the `sshd -f /home/<user>/.ssh-server/sshd_config` line too if you're using the non-privileged sshd fallback from step 4 above (not needed if a system sshd is already running).

**Tailscale + agent_server.py:**
```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot /home/<user>/tailscaled --tun=userspace-networking --state=/home/<user>/.tailscale.state --socket=/home/<user>/.tailscale.sock >> /tmp/tailscaled.log 2>&1
@reboot sleep 10 && export AGENT_TOKEN=$(cat /home/<user>/.agent_token); python3 /home/<user>/server-agent/agent_server.py --host 0.0.0.0 >> /tmp/agent.log 2>&1
EOF
) | crontab -
```

**bore + agent_server.py:**
```bash
(crontab -l 2>/dev/null; cat << 'EOF'
@reboot sleep 5 && export AGENT_TOKEN=$(cat /home/<user>/.agent_token); python3 /home/<user>/server-agent/agent_server.py --host 127.0.0.1 >> /tmp/agent.log 2>&1
@reboot sleep 10 && /home/<user>/bore local 7373 --to bore.pub >> /tmp/bore.log 2>&1
EOF
) | crontab -
```

Verify: `crontab -l`

Logs: `/tmp/tailscaled.log`, `/tmp/sshd.log`, `/tmp/agent.log`, `/tmp/bore.log`

**No need to re-run `tailscale up` after reboot.** `tailscale up` authenticates the node and writes the resulting node key + prefs into the state file. As long as `@reboot` starts `tailscaled` pointed at that same `--state=` path, it reads the existing key on startup and reconnects on its own — `tailscale up` is only needed for the initial auth or to change settings. The easiest way to confirm the whole chain works is to actually reboot and then run `tailscale status`.

**Disable key expiry.** Tailscale node keys expire after ~180 days by default; when that happens the node drops off and needs `tailscale up` again manually, which defeats the point of `@reboot`. In the Tailscale admin console: **Machines → your host → ⋯ → Disable key expiry**.

**Cron doesn't restart crashed processes.** `@reboot` only runs once at boot — if `tailscaled` or `agent_server.py` dies afterward, cron won't bring it back. Fine for a "start once" setup; if you want auto-restart on crash, use a systemd user service instead.

---

## Stopping background processes

```bash
pkill -f tailscaled
pkill -f sshd
pkill -f agent_server.py
pkill -f bore
```

---

## Protocol reference (agent_server.py / client.py)

All messages use a simple framing protocol over TLS:

```
| type (1 byte) | length (4 bytes, big-endian) | payload |
```

| Type | Meaning |
|------|---------|
| `A`  | Auth — first frame, carries the token |
| `D`  | Data — raw terminal bytes |
| `R`  | Resize — JSON `{"cols": N, "rows": N}` |
| `E`  | Error — server-side error message |

New frame types can be added without breaking existing clients.
