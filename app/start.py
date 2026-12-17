#!/usr/bin/env python3
"""Run the workspace as a configurable non-root volume owner."""
import os, pathlib, shutil, sys

origin = os.environ.get("BLOG_PUBLIC_ORIGIN", "").rstrip("/")
if not origin:
    raise SystemExit("Set BLOG_PUBLIC_ORIGIN to the actual HTTPS origin.")
for path in ("/app/bridge.py", "/secrets/admin-password.txt", "/app/web/index.html", "/ssh/id_ed25519", "/ssh/known_hosts", "/repo/.git"):
    if not pathlib.Path(path).exists():
        raise SystemExit("Missing required deployment path: " + path)
if not shutil.which("git") or not shutil.which("ssh"):
    raise SystemExit("Git and SSH are required.")
uid, gid = int(os.environ.get("BLOG_RUN_UID", "1000")), int(os.environ.get("BLOG_RUN_GID", "1000"))
if not uid or not gid:
    raise SystemExit("Use a non-root UID and GID.")
if os.getuid() == 0:
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
os.environ.update(
    BLOG_REPO="/repo", BLOG_CONTENT_ROOT="posts", BLOG_SITE_ORIGIN=origin,
    BLOG_ADMIN_PASSWORD_FILE="/secrets/admin-password.txt", BLOG_WEB_ROOT="/app/web",
    BLOG_BRIDGE_TEMP="/temp", BLOG_BRIDGE_BIND="0.0.0.0", BLOG_BRIDGE_PORT="18779",
    HOME="/temp", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
    GIT_SSH_COMMAND="ssh -i /ssh/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=/ssh/known_hosts -o StrictHostKeyChecking=yes -o BatchMode=yes -o ConnectTimeout=15",
    PYTHONDONTWRITEBYTECODE="1",
)
os.execv(sys.executable, [sys.executable, "-B", "/app/bridge.py"])
