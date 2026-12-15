"""A one-PC install: no env file, no external services, no key to paste.

`ProfileHub.exe` on a Windows PC starts this before the server: it creates a private
folder, generates the master key on first run, initialises and starts the bundled
PostgreSQL, creates the database, runs the migrations and seeds one admin, then hands
the server an environment that is entirely local:

    %LOCALAPPDATA%\\ProfileHub\\
      master.key       32 random bytes, base64 (created once, never leaves the PC)
      pgdata\\          the bundled PostgreSQL data directory
      objects\\         snapshots (tar + AES-256-GCM, same as the S3 layout)
      local.json       the port PostgreSQL listens on
      login.txt        the first admin's email and password (delete after you set yours)

The app never asks the person for a database URL, an S3 key or a master key: on this
machine those are secrets the app can make for itself. A shared/team install still uses
the env file and a real object store (`--local` is off by default).
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

APP = "ProfileHub"


def root_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
    return Path(base) / APP


def _bundle_pg_bin() -> Path | None:
    """The PostgreSQL shipped next to the app (pgsql/bin), or PATH for a dev machine."""
    here = Path(sys.executable).resolve().parents[1]          # ...\python\python.exe -> package root
    candidates = [here / "pgsql" / "bin", Path(__file__).resolve().parents[3] / "pgsql" / "bin"]
    for c in candidates:
        if (c / "pg_ctl.exe").is_file() or (c / "pg_ctl").is_file():
            return c
    return None  # Path("") stringifies to "." and made the "missing" branch dead code


def _run(cmd: list[str], *, check: bool = True, timeout: int = 300, stdout=None, stderr=None,
         env: dict[str, str] | None = None):
    proc = (subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env,
                           stdin=subprocess.DEVNULL) if stdout is None else
            subprocess.run(cmd, text=True, timeout=timeout, stdout=stdout, stderr=stderr, env=env,
                           stdin=subprocess.DEVNULL))
    if check and proc.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({proc.returncode}): {proc.stderr[-800:] or proc.stdout[-800:]}")
    return proc


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _port_open(port: int) -> bool:
    import socket

    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _port_from_pidfile(pgdata: Path) -> int | None:
    """postmaster.pid line 4 is the port: the truth when local.json was never written."""
    pidfile = pgdata / "postmaster.pid"
    try:
        lines = pidfile.read_text().splitlines()
        return int(lines[3].strip())
    except (OSError, IndexError, ValueError):
        return None


def _ensure_key(path: Path, *, pgdata: Path | None = None) -> None:
    """The master key exists exactly once.

    If a database is already there but the key is gone, every stored snapshot is
    unreadable: restoring a fresh key would silently orphan the person's sessions, so
    this stops and says so. Creation is atomic across two starts (link, not replace)."""
    if path.exists():
        return
    import base64

    if pgdata is not None and (pgdata / "PG_VERSION").exists():
        raise RuntimeError(
            f"không thấy master key ở {path} nhưng {pgdata} đã có database — tạo key mới sẽ làm mọi snapshot "
            "đã lưu không giải mã được nữa. Khôi phục master.key từ bản sao lưu, hoặc xoá thư mục dữ liệu "
            "một cách có chủ ý.")
    data = base64.b64encode(secrets.token_bytes(32))
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)          # fails if another start won the race
        except FileExistsError:
            pass                        # the other process's key wins; ours is discarded
        except OSError:
            if not path.exists():
                os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    try:
        path.chmod(0o600)
    except OSError:
        pass  # Windows: the folder's ACL is what protects it


def _pg_bin_or_fail() -> Path:
    bin_dir = _bundle_pg_bin()
    if bin_dir is None:
        raise RuntimeError("không thấy PostgreSQL đi kèm (pgsql/bin); bản cài local phải có thư mục này")
    return bin_dir


def _ensure_pg(root: Path, bin_dir: Path, password: str | None = None) -> int:
    state_file = root / "local.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    pgdata = root / "pgdata"
    log = root / "postgres.log"
    initdb = bin_dir / ("initdb.exe" if os.name == "nt" else "initdb")
    pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    password = password or state.get("pg_password") or secrets.token_urlsafe(24)
    state["pg_password"] = password
    state_file.write_text(json.dumps(state))
    try:
        state_file.chmod(0o600)
    except OSError:
        pass

    if not (pgdata / "PG_VERSION").exists():
        pgdata.mkdir(parents=True, exist_ok=True)
        # scram-sha-256, never trust: `-A trust` let any local process connect as the
        # superuser (review 20/11, item 3).
        pwfile = root / "pg-pw.tmp"
        pwfile.write_text(password, encoding="utf-8")
        try:
            _run([str(initdb), "-D", str(pgdata), "-U", "ph", "-A", "scram-sha-256",
                  "--pwfile", str(pwfile), "-E", "UTF8", "--locale=C"], timeout=900)
        finally:
            pwfile.unlink(missing_ok=True)
    # A data directory from an older build was initialised with `trust`. The password can
    # only be set while the server answers, so the rewrite waits until it is up — doing it
    # before the start left a scram-only hba for a role with no password (measured on the
    # Windows VM: "User ph has no password assigned").
    def needs_repair() -> bool:
        return (pgdata / "pg_hba.conf").is_file() and not _auth_ok(root, bin_dir, None, password)

    # Already running? Believe the pid file first, then the saved port, then a fresh one.
    for candidate in (state.get("pg_port"), _port_from_pidfile(pgdata)):
        if candidate and _port_open(int(candidate)):
            state["pg_port"] = int(candidate)
            state_file.write_text(json.dumps(state))
            if needs_repair():
                _upgrade_hba(pgdata, bin_dir, port=int(candidate), password=password)
            elif _auth_ok(root, bin_dir, int(candidate), password):
                _strip_loopback_trust(pgdata, bin_dir, int(candidate))
            return int(candidate)

    port = _free_port()
    state["pg_port"] = port
    state_file.write_text(json.dumps(state))     # before starting: a crash must not lose it
    with log.open("a", encoding="utf-8", errors="replace") as logf:
        # No `-l`: pg_ctl could not create the file under the service profile, so the
        # server's stderr is captured by us instead.
        _run([str(pg_ctl), "-D", str(pgdata), "-o",
              f'-p {port} -c listen_addresses=127.0.0.1', "start"], timeout=120, stdout=logf, stderr=logf)
    for _ in range(120):
        if _port_open(port):
            if needs_repair():
                _upgrade_hba(pgdata, bin_dir, port=port, password=password)
            elif _auth_ok(root, bin_dir, port, password):
                _strip_loopback_trust(pgdata, bin_dir, port)
            return port
        time.sleep(0.5)
    raise RuntimeError(f"PostgreSQL did not accept connections on {port} (see {log})")


def _upgrade_hba(pgdata: Path, bin_dir: Path, *, port: int | str | None, password: str) -> None:
    """Move an existing (older) data directory from `trust` to `scram-sha-256`.

    Order matters and was wrong once: switching the rules before the role has a password
    locks the app out of its own database ("password authentication failed for user ph",
    measured on the Windows VM). So: make sure we can connect, set the password, only then
    rewrite the rules — and prove the result before returning."""
    hba = pgdata / "pg_hba.conf"
    psql = bin_dir / ("psql.exe" if os.name == "nt" else "psql")
    pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    try:
        text = hba.read_text(encoding="utf-8")
    except OSError:
        return

    def query(sql: str, *, env: dict[str, str] | None = None) -> bool:
        if not port:
            return False
        res = _run([str(psql), "-w", "-h", "127.0.0.1", "-p", str(port), "-U", "ph", "-d", "postgres",
                    "-tAc", sql], check=False, timeout=30, env=env)
        return res.returncode == 0

    # A previous failed repair could leave a loopback trust line behind: never keep one.
    text = hba.read_text(encoding="utf-8")
    if any(line.startswith("host") and line.rstrip().endswith("trust") for line in text.splitlines()):
        hba.write_text("\n".join(line for line in text.splitlines()
                                  if not (line.startswith("host") and line.rstrip().endswith("trust"))) + "\n",
                       encoding="utf-8")
        text = hba.read_text(encoding="utf-8")
    env = _pgpass_env(pgdata.parent, int(port), password) if port else None
    can_login = query("SELECT 1", env=env)
    temp_trust = False
    if not can_login and port:
        hba.write_text("host all all 127.0.0.1/32 trust\n" + text, encoding="utf-8")
        temp_trust = True
        _run([str(pg_ctl), "-D", str(pgdata), "reload"], check=False, timeout=30)
        can_login = query("SELECT 1")
    try:
        if can_login:
            # Escape the password, not the quotes around it (the first version doubled them
            # and PostgreSQL read the whole thing as a role option).
            literal = password.replace("'", "''")
            alter = _run([str(psql), "-w", "-h", "127.0.0.1", "-p", str(port), "-U", "ph", "-d", "postgres",
                          "-c", f"ALTER ROLE ph PASSWORD '{literal}'"],
                         check=False, timeout=30, env=None if temp_trust else env)
            if alter.returncode != 0:
                raise RuntimeError(f"không đặt được mật khẩu cho role ph: "
                                   f"{alter.stderr[-400:] or alter.stdout[-400:]}")
    finally:
        # Whatever happened above, the temporary trust line must not survive the attempt.
        current = hba.read_text(encoding="utf-8").splitlines()
        fixed = "\n".join(line.replace(" trust", " scram-sha-256") for line in current
                           if not (line.startswith("host all all 127.0.0.1/32") and line.rstrip().endswith("trust")))
        hba.write_text(fixed + "\n", encoding="utf-8")
        if port:
            _run([str(pg_ctl), "-D", str(pgdata), "reload"], check=False, timeout=30)
    if port and not query("SELECT 1", env=env):
        raise RuntimeError("sau khi chuyển sang scram-sha-256, role ph vẫn không đăng nhập được — "
                           "kiểm tra pg_hba.conf và mật khẩu trong local.json")
    if temp_trust:
        _run([str(pg_ctl), "-D", str(pgdata), "reload"], check=False, timeout=30)


def _strip_loopback_trust(pgdata: Path, bin_dir: Path, port: int) -> None:
    """Remove a loopback trust rule left by an interrupted repair, once login works.

    Only safe when the password is proven (the caller checks); then the rule is a hole
    nobody needs — any local process could connect as the superuser."""
    hba = pgdata / "pg_hba.conf"
    try:
        lines = hba.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    keep = [line for line in lines
            if not (line.startswith("host") and line.rstrip().endswith("trust"))]
    if len(keep) == len(lines):
        return
    hba.write_text("\n".join(keep) + "\n", encoding="utf-8")
    pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    _run([str(pg_ctl), "-D", str(pgdata), "reload"], check=False, timeout=30)


def _auth_ok(root: Path, bin_dir: Path, port: int | None, password: str) -> bool:
    """Can the app log in as `ph` with the password stored in local.json?"""
    port = port or json.loads((root / "local.json").read_text()).get("pg_port")
    if not port:
        return False
    psql = bin_dir / ("psql.exe" if os.name == "nt" else "psql")
    res = _run([str(psql), "-w", "-h", "127.0.0.1", "-p", str(port), "-U", "ph", "-d", "postgres", "-tAc",
                "SELECT 1"], check=False, timeout=30, env=_pgpass_env(root, int(port), password))
    return res.returncode == 0 and res.stdout.strip() == "1"


def _pgpass_env(root: Path, port: int, password: str) -> dict[str, str]:
    """psql/createdb read the password from a 0600 file, never from argv or the env."""
    path = root / "pgpass"
    path.write_text(f"127.0.0.1:{port}:*:ph:{password}\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return {**os.environ, "PGPASSFILE": str(path)}


def _ensure_database(bin_dir: Path, port: int, *, env: dict[str, str] | None = None) -> None:
    psql = bin_dir / ("psql.exe" if os.name == "nt" else "psql")
    createdb = bin_dir / ("createdb.exe" if os.name == "nt" else "createdb")
    probe = _run([str(psql), "-w", "-h", "127.0.0.1", "-p", str(port), "-U", "ph", "-d", "postgres",
                  "-tAc", "SELECT 1 FROM pg_database WHERE datname='profilehub'"], check=False, env=env, timeout=60)
    if probe.stdout.strip() != "1":
        _run([str(createdb), "-w", "-h", "127.0.0.1", "-p", str(port), "-U", "ph", "profilehub"], env=env,
             timeout=120)


def ensure() -> dict[str, str]:
    """Prepare this PC and return the environment the server should run with."""
    root = root_dir()
    root.mkdir(parents=True, exist_ok=True)
    key_file = root / "master.key"
    objects = root / "objects"
    objects.mkdir(exist_ok=True)
    _ensure_key(key_file, pgdata=root / "pgdata")

    bin_dir = _pg_bin_or_fail()
    port = _ensure_pg(root, bin_dir)
    state = json.loads((root / "local.json").read_text())
    password = state["pg_password"]
    _ensure_database(bin_dir, port, env=_pgpass_env(root, port, password))

    from urllib.parse import quote

    env = {
        "PROFILEHUB_DATABASE_URL": f"postgresql://ph:{quote(password, safe='')}@127.0.0.1:{port}/profilehub",
        "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
        "PROFILEHUB_LOCAL_OBJECTS": str(objects),
        "PROFILEHUB_ENV": "local",
        "PROFILEHUB_COOKIE_SECURE": "false",
    }
    for k, v in env.items():
        os.environ[k] = v

    _migrate_and_seed(root)
    return env


def _migrate_and_seed(root: Path) -> None:
    """Migrations, a workspace and one admin — with the app's own code, no shells out."""
    import psycopg
    from psycopg.rows import dict_row

    from . import db
    from .cli import ensure_workspace, sync_engine_builds
    from .security import passwords
    from .services import operators
    from .services.common import set_master_key

    url = os.environ["PROFILEHUB_DATABASE_URL"]
    for name in db.migrate(url):
        print("[local] migration %s" % name, flush=True)
    set_master_key(_read_key())
    with psycopg.connect(url, row_factory=dict_row, autocommit=True) as conn:
        ws = ensure_workspace(conn)
        print("[local] engine builds: " + ", ".join(sync_engine_builds(conn)), flush=True)
        existing = conn.execute("SELECT count(*) AS n FROM operator WHERE role = 'admin'").fetchone()["n"]
        if not existing:
            email = "admin@profilehub.local"
            password = secrets.token_urlsafe(12)
            operators.create_operator(conn, None, ws["id"], email, "Chủ máy", "admin", password)
            login = root / "login.txt"
            login.write_text(
                "ProfileHub — tài khoản quản trị tạo tự động trên máy này\n"
                f"Email:    {email}\nMật khẩu: {password}\n\n"
                "Đăng nhập xong hãy đổi mật khẩu và bật xác thực hai lớp, rồi xoá file này.\n",
                encoding="utf-8-sig")
            try:
                login.chmod(0o600)
            except OSError:
                pass
            print("[local] admin ready, see " + str(login), flush=True)


def _read_key() -> bytes:
    import base64

    path = Path(os.environ["PROFILEHUB_MASTER_KEY_FILE"])
    return base64.b64decode(path.read_text(encoding="ascii").strip())


def stop() -> None:
    """Stop the bundled PostgreSQL on exit: a stray server holds the data directory and
    the next Setup run then cannot replace its files (review 20/11, item 3)."""
    root = root_dir()
    state_file = root / "local.json"
    if not state_file.exists():
        return
    bin_dir = _bundle_pg_bin()
    if bin_dir is None:
        return
    pg_ctl = bin_dir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl")
    pgdata = root / "pgdata"
    if not (pgdata / "PG_VERSION").exists():
        return
    try:
        _run([str(pg_ctl), "-D", str(pgdata), "stop", "-m", "fast", "-w", "-t", "30"], check=False, timeout=60)
    except (OSError, RuntimeError):
        pass  # already stopped: the app must still exit
