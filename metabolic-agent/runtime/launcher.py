"""代谢工程智能体 · 启动器。由 start.bat 调用,不需要另外装任何东西。

    start.bat              启动(局域网内其他电脑也能访问)
    start.bat --no-browser 启动,但不自动打开浏览器
    stop.bat               停止

配置在同目录的 config.env 里;第一次启动会问模型密钥和管理员密码。
"""
from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
DATA = ROOT / "data"
CONFIG = ROOT / "config.env"
SEED = BACKEND / "seed_users.json"
READY = DATA / ".initialized"
PIDFILE = DATA / "server.pid"
PG_BIN = Path(sys.executable).parent / "Lib" / "site-packages" / "pgserver" / "pginstall" / "bin"
SECRET_WORDS = ("KEY", "SECRET", "TOKEN", "PASSWORD")


def say(text: str = "") -> None:
    print(text, flush=True)


def fail(text: str) -> None:
    say()
    say("  [启动不了] " + text)
    say()
    sys.exit(1)


# ---------- config.env ----------

def read_config() -> dict[str, str]:
    cfg: dict[str, str] = {}
    if not CONFIG.exists():
        return cfg
    for line in CONFIG.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg


def write_config(key: str, value: str) -> None:
    """只改这一项,其他行(包括注释)原样保留。"""
    lines = CONFIG.read_text(encoding="utf-8-sig").splitlines() if CONFIG.exists() else []
    for i, line in enumerate(lines):
        if line.strip().startswith(key + "=") or line.strip().startswith(key + " ="):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    CONFIG.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ask(prompt: str) -> str:
    if not sys.stdin or not sys.stdin.isatty():
        return ""
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        say()
        return ""


# ---------- 环境检查 ----------

def lan_addresses() -> list[str]:
    """这台电脑在局域网里的地址。只要接了网关的真实网卡(虚拟机、代理软件的虚拟网卡不算);问不到时退回列出全部。"""
    skip = ("127.", "169.254.", "198.18.", "198.19.")
    try:
        ps = ("Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq 'Up' } | "
              "ForEach-Object { $_.IPv4Address.IPAddress }")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True, timeout=20)
        real = [x.strip() for x in r.stdout.split() if x.strip().count(".") == 3 and not x.strip().startswith(skip)]
        if real:
            return list(dict.fromkeys(real))
    except Exception:
        pass
    found: list[str] = []
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in found:
                found.append(ip)
    except OSError:
        pass
    return [ip for ip in found if not ip.startswith(skip)]


def port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def no_quick_edit() -> None:
    """关掉控制台的"快速编辑":不然在黑窗口里点一下鼠标,整个服务就会停住,直到按回车。"""
    try:
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)
        k.SetConsoleTitleW("代谢工程智能体(关掉这个窗口就是停止服务)")
    except Exception:
        pass


def check_place() -> None:
    try:
        if not os.environ.get("MA_ANY_PATH"):
            str(ROOT).encode("ascii")
    except UnicodeEncodeError:
        fail(f"现在的位置是 {ROOT}\n  路径里有中文或特殊字符,内置的数据库在这种路径下启动不了。\n"
             "  请把整个文件夹挪到纯英文路径下再启动,例如 D:\\metabolic-agent")
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        probe = DATA / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        fail(f"{DATA} 写不进去。\n  请不要放在 C:\\Program Files 这类受保护的目录里,换一个普通文件夹(例如 D:\\metabolic-agent)。")
    for need in (BACKEND / "app" / "main.py", ROOT / "frontend" / "dist" / "index.html", PG_BIN / "postgres.exe"):
        if not need.exists():
            fail(f"缺少文件 {need}\n  压缩包可能没有解压完整,请重新解压一遍。")


# ---------- 第一次启动 ----------

def first_run(cfg: dict[str, str]) -> str | None:
    """返回这次新设的管理员初始密码(已经初始化过就返回 None)。"""
    if not cfg.get("SECRET_KEY"):
        write_config("SECRET_KEY", secrets.token_urlsafe(48))
    if READY.exists():
        return None
    say("  第一次启动,有两件事要定一下(都可以直接回车跳过):")
    say()
    if not cfg.get("DEEPSEEK_API_KEY"):
        key = ask("  1) 模型服务的密钥,粘贴后回车(现在没有就直接回车,之后在网页后台里填):\n     > ")
        if key:
            write_config("DEEPSEEK_API_KEY", key)
            say("     已保存到 config.env")
        else:
            say("     先跳过。启动后用管理员登录,在「后台 → 模型与提示词」里填。")
        say()
    while True:
        pw = ask("  2) 给管理员账号 admin 设一个密码(至少 8 位;直接回车就随机生成一个):\n     > ")
        if not pw:
            pw = secrets.token_urlsafe(9)
            break
        if len(pw) >= 8:
            break
        say("     太短了,至少 8 位。")
    SEED.write_text(json.dumps([{"username": "admin", "password": pw, "display_name": "管理员", "is_admin": True}], ensure_ascii=False, indent=2),
                    encoding="utf-8")
    say()
    return pw


# ---------- 启动 / 停止 ----------

def stop() -> None:
    cfg = read_config()
    port = int(cfg.get("PORT") or 8000)
    pid = PIDFILE.read_text(encoding="utf-8").strip() if PIDFILE.exists() else ""
    if pid.isdigit():
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True)
        PIDFILE.unlink(missing_ok=True)
    if (DATA / "pg" / "postmaster.pid").exists():
        subprocess.run([str(PG_BIN / "pg_ctl.exe"), "stop", "-D", str(DATA / "pg"), "-m", "fast", "-w"], capture_output=True)
    time.sleep(0.5)
    say("  已停止。" if not port_busy(port) else f"  端口 {port} 上还有程序在运行,不是本程序启动的,请手动检查。")


def allow_firewall() -> None:
    port = int(read_config().get("PORT") or 8000)
    name = "metabolic-agent"
    subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"], capture_output=True)
    r = subprocess.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow", "protocol=TCP",
                        f"localport={port}", "profile=private,domain"], capture_output=True)
    say(f"  已放行端口 {port}(专用网络和域网络)。" if r.returncode == 0 else "  没有成功:请在这个文件上点右键,选「以管理员身份运行」。")


def announce(port: int, host: str, new_password: str | None, open_browser: bool, has_key: bool) -> None:
    url = f"http://127.0.0.1:{port}"
    for _ in range(600):
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(1)
    else:
        say("  等了 10 分钟服务还没有起来,请把 logs\\server.log 发给开发者。")
        return
    line = "  " + "-" * 62
    say()
    say(line)
    say("  已经启动。")
    say(f"    这台电脑上打开:   {url}")
    if host not in ("127.0.0.1", "localhost"):
        ips = lan_addresses()
        for ip in ips:
            say(f"    局域网里其他电脑: http://{ip}:{port}")
        if not ips:
            say("    没有找到局域网地址:这台电脑可能没有连网。")
    if new_password is not None:
        say()
        say("    管理员账号: admin")
        say(f"    初始密码:   {new_password}")
        say("    (只显示这一次,请记下来;登录后在左下角头像菜单里可以改)")
        try:  # 账号已经建好,初始密码不留在磁盘上
            SEED.unlink(missing_ok=True)
            READY.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
        except OSError:
            pass
    if not has_key:
        say()
        say("    还没有填模型密钥,现在提问会报错。")
        say("    用管理员登录 → 后台 → 模型与提示词 → 填密钥 → 点「测试连接」。")
    say()
    say("    其他电脑打不开时:在 allow-lan.bat 上点右键「以管理员身份运行」,放行防火墙。")
    say("    停止服务:关掉这个窗口,或者运行 stop.bat。")
    say(line)
    say()
    if open_browser:
        try:
            os.startfile(url)  # noqa: S606
        except OSError:
            pass


def start(open_browser: bool) -> None:
    no_quick_edit()
    say()
    say("  代谢工程智能体")
    say()
    check_place()
    if not CONFIG.exists():
        fail("找不到 config.env。压缩包可能没有解压完整,请重新解压一遍。")
    cfg = read_config()
    host = cfg.get("HOST") or "0.0.0.0"
    port = int(cfg.get("PORT") or 8000)
    if port_busy(port):
        fail(f"端口 {port} 已经被占用。\n  如果是本程序已经在运行,直接用浏览器打开 http://127.0.0.1:{port} 就行;\n"
             f"  想重新启动,先运行 stop.bat。\n  如果是别的程序占用,把 config.env 里的 PORT 改成别的数字(例如 8010)。")
    new_password = first_run(cfg)
    cfg = read_config()

    # 配置交给后端:这里的值优先于电脑上已有的同名环境变量
    for k, v in cfg.items():
        if v:
            os.environ[k] = v
        elif any(w in k for w in SECRET_WORDS):
            os.environ.pop(k, None)
    os.environ["PUBLIC_BASE_URL"] = f"http://127.0.0.1:{port}"      # 智能体进程回连后端用,始终走本机
    os.environ["DATA_DIR"] = str(DATA)
    os.environ["DATABASE_URL"] = cfg.get("DATABASE_URL", "")
    os.environ["SANDBOX_DRIVER"] = "local"
    for name in ("NO_PROXY", "no_proxy"):                             # 电脑上配了代理时,本机回连不能绕到代理上去
        cur = os.environ.get(name, "")
        os.environ[name] = ",".join(x for x in (cur, "127.0.0.1", "localhost") if x)

    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(name)s %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(logs / "server.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(fmt)
    console.setLevel(logging.WARNING)                                 # 黑窗口里只显示需要注意的,完整记录在 logs\server.log
    logging.basicConfig(level=logging.INFO, handlers=[file_handler, console])

    say("  正在启动数据库和服务,第一次大约要半分钟…")
    PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    threading.Thread(target=announce, args=(port, host, new_password, open_browser, bool(cfg.get("DEEPSEEK_API_KEY"))), daemon=True).start()

    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    import uvicorn

    try:
        uvicorn.run("app.main:app", host=host, port=port, log_level="warning", log_config=None)
    finally:
        PIDFILE.unlink(missing_ok=True)


def main() -> None:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace") if not s.isatty() else s.reconfigure(errors="replace")
        except Exception:
            pass
    args = sys.argv[1:]
    if "--stop" in args:
        stop()
    elif "--allow-firewall" in args:
        allow_firewall()
    else:
        start(open_browser="--no-browser" not in args)


if __name__ == "__main__":
    main()
