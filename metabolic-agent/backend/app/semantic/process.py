"""Serialize bounded JSON requests to isolated workers without passing LLM secrets."""
import json
import logging
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time
import uuid

from .contracts import SemanticError

log = logging.getLogger(__name__)
SCRIPT = Path(__file__).resolve().parents[4] / 'scripts/semantic_worker.py'


class JsonWorker:
    def __init__(self, scope, role, timeout=60, validation=False):
        self.scope, self.role, self.timeout, self.validation = scope, role, timeout, validation
        self.process = None
        self.lock = threading.Lock()
        self.buffer = bytearray()
        self.ready_info = None

    def _readline(self, deadline):
        while True:
            mark = self.buffer.find(b'\n')
            if mark >= 0:
                raw = bytes(self.buffer[:mark])
                del self.buffer[:mark + 1]
                return json.loads(raw)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SemanticError('语义检索工作进程超过时间预算。')
            with selectors.DefaultSelector() as selector:
                selector.register(self.process.stdout, selectors.EVENT_READ)
                if not selector.select(remaining):
                    raise SemanticError('语义检索工作进程超时。')
                block = os.read(self.process.stdout.fileno(), 16384)
            if not block:
                raise SemanticError('语义检索工作进程退出；请查看后端诊断日志。')
            self.buffer.extend(block)
            if len(self.buffer) > 2 * 1024 * 1024:
                raise SemanticError('语义检索结果超过读取预算。')

    def _start(self, deadline):
        if self.process is not None and self.process.poll() is None:
            return
        self.buffer.clear()
        python = self.scope.data['runtime'][self.role + '_python']
        if not Path(python).is_absolute() or not Path(python).is_file():
            raise SemanticError('配置的语义检索解释器不存在。')
        allowed = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TZ', 'LD_LIBRARY_PATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR')
        environment = {key: os.environ[key] for key in allowed if key in os.environ}
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        environment.update(OMP_NUM_THREADS='4', OPENBLAS_NUM_THREADS='4')
        if self.role == 'encoder':
            cache = self.scope.data['runtime']['cache_dir']
            environment.update(CUDA_VISIBLE_DEVICES=self.scope.model['gpu_uuid'], CUDA_DEVICE_ORDER='PCI_BUS_ID',
                HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', USE_TF='0', HF_HOME=cache,
                TORCH_HOME=cache, XDG_CACHE_HOME=cache, TRITON_CACHE_DIR=str(Path(cache) / 'triton'))
        command = [python, '-u', str(SCRIPT), '--profile', str(self.scope.path), '--role', self.role]
        if self.validation:
            command.append('--validate')
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=environment, start_new_session=True, bufsize=0)
        process = self.process
        def diagnostics():
            for raw in iter(process.stderr.readline, b''):
                log.warning('semantic-%s: %s', self.role, raw.decode('utf-8', 'replace').rstrip()[:2000])
        threading.Thread(target=diagnostics, daemon=True).start()
        ready = self._readline(deadline)
        if ready.get('type') != 'ready' or ready.get('profile_fingerprint') != self.scope.fingerprint:
            raise SemanticError('语义工作进程协议或配置指纹不匹配。')
        self.ready_info = ready

    def call(self, operation, **arguments):
        if not self.lock.acquire(timeout=self.timeout):
            raise SemanticError('语义工作进程繁忙，请稍后重试。')
        try:
            deadline = time.monotonic() + self.timeout
            self._start(deadline)
            identity = uuid.uuid4().hex
            request = {'id': identity, 'op': operation, **arguments}
            raw = json.dumps(request, ensure_ascii=False, allow_nan=False).encode() + b'\n'
            if len(raw) > 65536:
                raise SemanticError('语义检索请求超过私有通道大小限制。')
            self.process.stdin.write(raw)
            self.process.stdin.flush()
            response = self._readline(deadline)
            if response.get('id') != identity:
                raise SemanticError('语义工作进程请求编号不匹配。')
            if not response.get('ok'):
                raise SemanticError(response.get('error') or '语义检索工作进程拒绝结果。')
            return response['result']
        except Exception:
            self.close()
            raise
        finally:
            self.lock.release()

    def close(self):
        process, self.process = self.process, None
        if process is None:
            return
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)
        for stream in [process.stdin, process.stdout, process.stderr]:
            stream.close()
