import secrets
import subprocess
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".pgdata"
ENV = ROOT / ".env"
BIN = Path(r"C:\Program Files\PostgreSQL\16\bin")
PORT = 5446


def run(*args):
    subprocess.run([str(a) for a in args], check=True, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def init():
    if DATA.exists():
        return
    password = secrets.token_urlsafe(24)
    pwfile = ROOT / ".pwfile"
    pwfile.write_text(password)
    try:
        run(BIN / "initdb.exe", "-D", DATA, "-U", "radar", "--auth=scram-sha-256",
            f"--pwfile={pwfile}", "-E", "UTF8", "--locale=C")
    finally:
        pwfile.unlink()
    base = f"postgresql+psycopg://radar:{password}@localhost:{PORT}"
    ENV.write_text(f"RADAR_DATABASE_URL={base}/radar\nRADAR_TEST_DATABASE_URL={base}/radar_test\n")


def start():
    init()
    status = subprocess.run([str(BIN / "pg_ctl.exe"), "-D", str(DATA), "status"], capture_output=True)
    if status.returncode != 0:
        run(BIN / "pg_ctl.exe", "-D", DATA, "-l", DATA / "server.log",
            "-o", f"-p {PORT} -c listen_addresses=localhost", "-w", "start")
    url = dict(line.split("=", 1) for line in ENV.read_text().split())["RADAR_DATABASE_URL"]
    admin = url.replace("+psycopg", "").rsplit("/", 1)[0] + "/postgres"
    with psycopg.connect(admin, autocommit=True) as conn:
        for name in ("radar", "radar_test"):
            if not conn.execute("select 1 from pg_database where datname = %s", (name,)).fetchone():
                conn.execute(f"create database {name}")
    print(f"running on port {PORT}")


def stop():
    run(BIN / "pg_ctl.exe", "-D", DATA, "-m", "fast", "-w", "stop")
    print("stopped")


if __name__ == "__main__":
    {"start": start, "stop": stop}[sys.argv[1]]()
