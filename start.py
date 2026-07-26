"""
MIROFISH - Start everything with one command
============================================
python start.py
python start.py --mode live
"""
import subprocess
import sys
import os
import signal
import time
import threading
from pathlib import Path

# Force stdout to UTF-8 on Windows (avoids cp1252 crashes on emoji/box-drawing chars)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).parent
FRONTEND = ROOT / "frontend"


def stream(proc: subprocess.Popen, prefix: str, color: str) -> None:
    colors = {"green": "\033[32m", "cyan": "\033[36m", "reset": "\033[0m", "dim": "\033[2m"}
    c = colors.get(color, "")
    r = colors["reset"]
    d = colors["dim"]
    for line in iter(proc.stdout.readline, b""):
        text = line.decode("utf-8", errors="replace").rstrip()
        if text:
            try:
                print(f"{d}[{c}{prefix}{r}{d}]{r} {text}")
            except UnicodeEncodeError:
                safe = text.encode("ascii", errors="replace").decode("ascii")
                print(f"{d}[{c}{prefix}{r}{d}]{r} {safe}")


IS_WINDOWS = os.name == "nt"
NPM_CMD = "npm.cmd" if IS_WINDOWS else "npm"


def check_node() -> bool:
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True, shell=IS_WINDOWS)
        return True
    except Exception:
        return False


def check_npm_deps() -> bool:
    return (FRONTEND / "node_modules" / ".package-lock.json").exists() or \
           (FRONTEND / "node_modules" / "next").exists()


def install_frontend_deps() -> None:
    print("[setup] Installing frontend dependencies...")
    subprocess.run([NPM_CMD, "install"], cwd=FRONTEND, check=True, shell=IS_WINDOWS)


def kill_port(port: int) -> None:
    """Kill any process listening on the given port (Windows)."""
    if not IS_WINDOWS:
        return
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, shell=True,
        )
        for line in result.stdout.splitlines():
            if f":{port} " in line and "LISTENING" in line:
                parts = line.split()
                pid = parts[-1]
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, shell=True)
                print(f"[setup] Killed stale process on port {port} (PID {pid})")
    except Exception:
        pass


def _http_ok(host: str, port: int, path: str, timeout: float = 2.0) -> bool:
    """Direct HTTP check that BYPASSES system proxies — urllib honors Windows
    proxy settings even for localhost, which made every health check fail on
    proxied machines and sent the supervisor into a phantom crash-restart loop."""
    import http.client
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("GET", path)
        ok = conn.getresponse().status == 200
        conn.close()
        return ok
    except Exception:
        return False


def main() -> None:
    mode = "live" if "--mode" in sys.argv and sys.argv[sys.argv.index("--mode") + 1] == "live" else "paper"
    port = "8888"
    for i, arg in enumerate(sys.argv):
        if arg == "--port" and i + 1 < len(sys.argv):
            port = sys.argv[i + 1]

    os.chdir(ROOT)

    # Supervisor single-instance lock: two start.py copies (e.g. the user
    # launches one while another is already running) fight each other — each
    # boot calls kill_port() on the other's children, producing a mutual
    # kill/respawn war observed live. The OS frees the port if we die.
    import socket
    _sup_lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _sup_lock.bind(("127.0.0.1", 48890))
        _sup_lock.listen(1)
    except OSError:
        print("[ERROR] Ya hay otro start.py corriendo (lock 48890 ocupado).")
        print("        Usa esa instancia, o ciérrala antes de lanzar otra.")
        sys.exit(1)

    print("=" * 60)
    print("  TIDAL - PREDICTOR BTC 5MIN EN POLYMARKET")
    print(f"  Mode    : {mode.upper()}")
    print(f"  Backend : http://localhost:{port}")
    print(f"  Frontend: http://localhost:3000")
    print("=" * 60)
    print()

    if not check_node():
        print("[ERROR] Node.js not found. Install from https://nodejs.org")
        sys.exit(1)

    if not check_npm_deps():
        install_frontend_deps()

    # Kill stale processes on the ports we need
    kill_port(int(port))
    kill_port(3000)

    procs: list[subprocess.Popen] = []

    # ── Backend ────────────────────────────────────────────────────────────────
    backend = subprocess.Popen(
        [sys.executable, "main.py", "--mode", mode, "--port", port],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=ROOT,
    )
    procs.append(backend)
    threading.Thread(target=stream, args=(backend, "backend", "green"), daemon=True).start()
    print(f"[start] Backend started (PID {backend.pid})")

    # Poll /health until backend is ready (max 30s) — proxy-bypassing check
    print(f"[start] Waiting for backend health check at http://localhost:{port}/health...")
    ready = False
    for _ in range(30):
        time.sleep(1)
        if backend.poll() is not None:
            print(f"[ERROR] Backend exited early (code {backend.returncode})")
            sys.exit(1)
        if _http_ok("localhost", int(port), "/health"):
            ready = True
            break
    if not ready:
        print("[warn] Backend health check timed out — starting frontend anyway")

    # ── Frontend ───────────────────────────────────────────────────────────────
    def spawn_frontend() -> subprocess.Popen:
        p = subprocess.Popen(
            [NPM_CMD, "run", "dev"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=FRONTEND,
            shell=IS_WINDOWS,
        )
        threading.Thread(target=stream, args=(p, "frontend", "cyan"), daemon=True).start()
        return p

    def spawn_backend() -> subprocess.Popen:
        p = subprocess.Popen(
            [sys.executable, "main.py", "--mode", mode, "--port", port],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=ROOT,
        )
        threading.Thread(target=stream, args=(p, "backend", "green"), daemon=True).start()
        return p

    frontend = spawn_frontend()
    print(f"[start] Frontend started (PID {frontend.pid})")
    print()
    print("[ready] Dashboard -> http://localhost:3000")
    print(f"[ready] API       -> http://localhost:{port}/health")
    print("[ready] Press Ctrl+C to stop everything")
    print()

    children = {"backend": backend, "frontend": frontend}

    def shutdown(sig=None, frame=None):
        print("\n[stop] Shutting down...")
        for p in children.values():
            try:
                p.terminate()
            except Exception:
                pass
        time.sleep(1)
        for p in children.values():
            try:
                p.kill()
            except Exception:
                pass
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # Supervisor: RESTART a crashed child instead of tearing everything down.
    # Overnight run proved the old behavior fatal: a frontend dev-server crash
    # (exit 1) took the whole system — including a healthy backend — offline
    # for hours. Cap restarts to avoid an infinite crash-loop.
    #
    # HEALTH-AWARE for the backend: supervise by the /health endpoint, not by
    # child PID. If our child handle exited but the API still answers, an
    # external backend instance holds the single-instance lock (e.g. the user
    # launched one manually) — respawning would just bounce off the lock and
    # burn restart budget (observed live: 10 phantom "crashes" in seconds,
    # then a needless full shutdown that orphaned the healthy instance).
    def backend_api_healthy() -> bool:
        return _http_ok("localhost", int(port), "/health")

    MAX_RESTARTS = 10
    restarts = {"backend": 0, "frontend": 0}
    spawners = {"backend": spawn_backend, "frontend": spawn_frontend}
    external_backend = False
    while True:
        time.sleep(2)
        for name, p in list(children.items()):
            if p is not None and p.poll() is None:
                continue
            if name == "backend":
                if backend_api_healthy():
                    if not external_backend:
                        print("[info] backend child exited but the API is healthy — an external "
                              "instance holds the lock; monitoring via /health from now on")
                        external_backend = True
                        children[name] = None
                    continue
                if external_backend:
                    print("[warn] external backend went unhealthy — reclaiming supervision")
                    external_backend = False
            restarts[name] += 1
            if restarts[name] > MAX_RESTARTS:
                print(f"[fatal] {name} crashed {MAX_RESTARTS}+ times — giving up and shutting down")
                shutdown()
            code = p.returncode if p is not None else "n/a"
            print(f"[warn] {name} exited with code {code} — restarting "
                  f"({restarts[name]}/{MAX_RESTARTS}) in 3s...")
            time.sleep(3)
            children[name] = spawners[name]()
            print(f"[start] {name} restarted (PID {children[name].pid})")


if __name__ == "__main__":
    main()
