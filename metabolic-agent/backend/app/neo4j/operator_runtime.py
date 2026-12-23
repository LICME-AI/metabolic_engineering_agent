"""Control only this project's tmux service and verify its loaded release pair."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit

import httpx


class Application:
    def __init__(self, root: Path, config: Path, base_url: str):
        self.root, self.config, self.base_url = root, config, base_url.rstrip('/')
        parsed = urlsplit(self.base_url)
        if (parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError('本应用 PUBLIC_BASE_URL 配置不合法。')
        self.session = os.environ.get('METABOLIC_SERVER_SESSION', 'metabolic-agent-server')

    def running(self) -> bool:
        result = subprocess.run(['tmux', 'has-session', '-t', '=' + self.session], capture_output=True)
        if result.returncode:
            if result.returncode != 1:
                raise RuntimeError('无法确定本应用会话状态。')
            return False
        cwd = subprocess.check_output(['tmux', 'display-message', '-p', '-t', '=' + self.session + ':',
                                       '#{pane_current_path}'], text=True).strip()
        if Path(cwd).resolve() != self.root.resolve():
            raise RuntimeError('同名会话不属于本项目，拒绝操作。')
        return True

    def health(self) -> dict:
        with httpx.Client(trust_env=False, timeout=5) as client:
            response = client.get(self.base_url + '/api/health')
            response.raise_for_status()
            result = response.json()
        if not isinstance(result, dict) or not result.get('ok'):
            raise RuntimeError('本应用健康检查未通过。')
        return result

    def _command(self, action: str) -> None:
        subprocess.run(['bash', str(self.root / 'scripts/server.sh'), action], cwd=self.root,
                       env={**os.environ, 'METABOLIC_SERVER_CONFIG': str(self.config),
                            'METABOLIC_CONDA_PREFIX': sys.prefix}, check=True, timeout=10)

    def reload(self, versions: dict) -> None:
        if self.running():
            if self.health().get('active_runs', -1) != 0:
                raise RuntimeError('应用有运行中的任务，请结束后再执行切换。')
            self._command('stop')
            deadline = time.monotonic() + 15
            while self.running():
                if time.monotonic() > deadline:
                    raise TimeoutError('应用没有正常停止，未启动第二个进程。')
                time.sleep(0.3)
        self._command('start')
        deadline = time.monotonic() + 30
        address = urlsplit(self.base_url)
        host, port = address.hostname, address.port or (443 if address.scheme == 'https' else 80)
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET) as connection:
                connection.settimeout(0.3)
                ready = connection.connect_ex((host, port)) == 0
            if ready:
                status = self.health()
                if status.get('neo4j') != versions:
                    raise RuntimeError('重启后的应用没有加载预期的 Neo4j 双版本。')
                return
            time.sleep(0.3)
        raise TimeoutError('应用重启后未在预算内就绪。')
