"""沙箱:每个用户一块独立的工作区。
local  —— 运行器直接作为本机子进程启动(开发用,靠 dsh 自带的文件沙箱限制写入范围)。
docker —— 每个用户一个容器,运行器用 docker exec 在容器里启动;容器只挂载该用户自己的目录,
          只能访问后端的模型网关和工具服务,拿不到真实密钥。空闲超时后自动停掉。"""
from __future__ import annotations

import os
import logging
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path, PurePosixPath

from ..config import get_settings

RUNNER = Path(__file__).with_name("runner.py")
_last_used: dict[str, float] = {}
_lock = threading.Lock()
log = logging.getLogger(__name__)
SECRET_PREFIXES = ("LLM_API_KEY", "KIMI_", "MOONSHOT_", "DEEPSEEK_", "SILICONFLOW_",
                   "SECRET_KEY", "DATABASE_URL", "POSTGRES", "NEO4J_", "KNOWLEDGE_")


def user_dir(user_id: str) -> Path:
    d = get_settings().sandboxes_dir / user_id
    for sub in ("home", "ws", "skills", "patches"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def workspace(user_id: str, conversation_id: str) -> Path:
    w = user_dir(user_id) / "ws" / conversation_id
    for sub in ("inputs", "outputs"):
        (w / sub).mkdir(parents=True, exist_ok=True)
    return w


def inner(user_id: str, host_path: Path) -> str:
    """宿主机路径 → 运行器看到的路径。本机模式两者相同;容器里用户目录挂在 /work。"""
    if get_settings().sandbox_driver != "docker":
        return str(host_path)
    rel = host_path.resolve().relative_to(user_dir(user_id).resolve())
    return str(PurePosixPath("/work", *rel.parts))


def runtime_cwd() -> str | None:
    """dsh 进程自身的启动目录。dsh 的 Windows 版在非系统盘目录下启动时加载不了自带的原生模块,
    所以本机(Windows)开发时把进程目录放在系统盘的临时目录,工作区仍然是用户自己的目录。其他情况不需要。"""
    if os.name != "nt" or get_settings().sandbox_driver == "docker":
        return None
    import tempfile

    d = Path(tempfile.gettempdir())
    sysdrive = os.environ.get("SystemDrive", "C:")
    if d.drive.upper() != sysdrive.upper():
        d = Path(sysdrive + "\\") / "Users" / "Public"
    d = d / "metabolic-agent-rt"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def prepare_root() -> str:
    """Windows 本机模式下,启动时做一次:让运行服务的这个账号对工作区根目录有"完全控制"(往下继承)。
    dsh 的文件沙箱要给每个工作目录改权限,这需要"完全控制";系统盘以外的盘上,普通账号默认只有"修改"。
    缺这一项时,任务里的第一条命令会被拒,模型要绕好几步才成功(实测一个小任务从 30 秒变成 3 分钟多)。
    返回一句结果说明,写进日志。"""
    s = get_settings()
    if os.name != "nt" or s.sandbox_driver == "docker":
        return "不需要"
    try:
        import re

        s.sandboxes_dir.mkdir(parents=True, exist_ok=True)
        who = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20).stdout
        m = re.search(r"S-1-[0-9-]+", who)
        if not m:
            return "没有取到当前账号,跳过"
        r = subprocess.run(["icacls", str(s.sandboxes_dir), "/grant", f"*{m.group(0)}:(OI)(CI)F", "/Q"], capture_output=True, timeout=120)
        return "已设置" if r.returncode == 0 else f"没有设置成功(icacls 返回 {r.returncode}),任务模式仍可用,只是会慢一些"
    except Exception as e:  # noqa: BLE001 —— 只是优化项,失败不影响启动
        return f"没有设置成功({type(e).__name__}),任务模式仍可用,只是会慢一些"


def container_name(user_id: str) -> str:
    return f"ma-sbx-{user_id[:16]}"


def _docker(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def ensure_container(user_id: str) -> str:
    s = get_settings()
    name = container_name(user_id)
    state = _docker("inspect", "-f", "{{.State.Running}}", name)
    if state.returncode == 0 and state.stdout.strip() == "true":
        return name
    if state.returncode == 0:
        _docker("rm", "-f", name)
    args = ["run", "-d", "--name", name, "--cpus", str(s.sandbox_cpus), "--memory", s.sandbox_memory, "--pids-limit", str(s.sandbox_pids),
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "-v", f"{user_dir(user_id).resolve()}:/work", "-w", "/work"]
    if s.sandbox_network:
        args += ["--network", s.sandbox_network]
    r = _docker(*args, s.sandbox_image, "sleep", "infinity")
    if r.returncode != 0:
        raise RuntimeError("沙箱容器启动失败: " + r.stderr.strip()[:400])
    return name


def spawn_runner(user_id: str, cwd: Path) -> subprocess.Popen:
    """启动运行器进程,返回带 stdin/stdout 管道的进程对象。"""
    s = get_settings()
    with _lock:
        _last_used[user_id] = time.time()
    if s.sandbox_driver == "docker":
        name = ensure_container(user_id)
        cmd = ["docker", "exec", "-i", "-w", inner(user_id, cwd), name, "python", "/opt/agent/runner.py"]
        env = None
    else:
        cmd = [sys.executable, "-u", str(RUNNER)]
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(SECRET_PREFIXES)}
        env["PYTHONIOENCODING"] = "utf-8"
        # 让任务里的 python 命令用的就是后端这套解释器(Windows 上系统自带的 python 可能只是个应用商店的占位程序)
        env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(cwd) if env is not None else None,
                            env=env, creationflags=flags, start_new_session=os.name != "nt", bufsize=0)


def kill_tree(proc: subprocess.Popen) -> None:
    """连同 dsh 子进程一起结束。"""
    try:
        if os.name == "nt":
            if proc.poll() is not None:
                return
            result = subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=15)
            if result.returncode and proc.poll() is None:
                raise RuntimeError("taskkill failed to terminate runner tree")
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        log.debug("Runner process group already ended:\n%s", traceback.format_exc())
        if proc.poll() is None:
            proc.kill()
    except (OSError, subprocess.SubprocessError, RuntimeError):
        log.error("Failed to terminate runner process group:\n%s", traceback.format_exc())
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            log.error("Failed to terminate runner process:\n%s", traceback.format_exc())


def touch(user_id: str) -> None:
    with _lock:
        _last_used[user_id] = time.time()


def reap_idle(active_users: set[str]) -> None:
    """停掉空闲超时的用户容器(只在 docker 模式下有事可做)。"""
    s = get_settings()
    if s.sandbox_driver != "docker":
        return
    cutoff = time.time() - s.sandbox_idle_minutes * 60
    with _lock:
        idle = [u for u, t in _last_used.items() if t < cutoff and u not in active_users]
        for u in idle:
            _last_used.pop(u, None)
    for u in idle:
        _docker("rm", "-f", container_name(u))
