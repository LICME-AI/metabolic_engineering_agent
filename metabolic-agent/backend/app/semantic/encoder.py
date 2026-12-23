"""Local Qwen query encoder using the original document preprocessing protocol."""
import json
import importlib.metadata
import fcntl
from pathlib import Path
import subprocess

from .contracts import SemanticError, file_hash, vector_valid


class QueryEncoder:
    def __init__(self, scope):
        import torch
        from sentence_transformers import SentenceTransformer
        self.scope = scope
        if torch.__version__ != '2.7.1+cu126' or torch.version.cuda != '12.6':
            raise SemanticError('编码器 PyTorch/CUDA 运行版本与锁定的原编码栈不同。')
        if scope.receipt:
            for name, expected in scope.receipt.get('libraries', {}).items():
                if importlib.metadata.version(name) != expected:
                    raise SemanticError('编码依赖与相容性回执的版本不符。')
        settings = scope.model
        self.device_lock = open(scope.data['runtime']['device_lock'], 'a+b')
        try:
            fcntl.flock(self.device_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SemanticError('目标编码 GPU 已被本项目另一编码器使用。') from exc
        state = subprocess.check_output(['nvidia-smi', '--id=' + settings['gpu_uuid'],
            '--query-gpu=utilization.gpu,memory.used', '--format=csv,noheader,nounits'], text=True).strip().split(',')
        if int(state[0].strip()) > 10 or int(state[1].strip()) > 1024:
            raise SemanticError('目标 GPU 已有其他任务；暂不加载模型，也不自动换设备。')
        root = Path(settings['local_path'])
        for name, expected in settings['file_fingerprints'].items():
            path = root / name
            stat = path.stat()
            if stat.st_size != expected['size'] or stat.st_mtime_ns != expected['mtime_ns']:
                raise SemanticError('本地模型文件发生变化，相容性验证已失效。')
            if expected.get('sha256') and file_hash(path) != expected['sha256']:
                raise SemanticError('本地模型配置或 tokenizer 指纹不符。')
        torch.set_num_threads(settings['cpu_threads'])
        if not settings['device'].startswith('cuda:') or not torch.cuda.is_available():
            raise SemanticError('配置的 GPU 编码设备不可用；未擅自改为其他设备。')
        device = int(settings['device'].split(':')[-1])
        free, total = torch.cuda.mem_get_info(device)
        if free < settings['min_free_gpu_bytes']:
            raise SemanticError('目标 GPU 可用显存不足；未挤占其他任务。')
        torch.cuda.set_per_process_memory_fraction(settings['gpu_memory_fraction'], device)
        self.model = SentenceTransformer(str(root), device=settings['device'], trust_remote_code=False,
            local_files_only=True, model_kwargs={'torch_dtype': torch.float16},
            tokenizer_kwargs={'padding_side': 'left'})
        self.model.max_seq_length = settings['max_tokens']

    def encode(self, text, query=True):
        if not isinstance(text, str) or not text.strip():
            raise SemanticError('不能编码空问题或空片段。')
        settings = self.scope.model
        if query and len(text) > self.scope.data['limits']['max_query_chars']:
            raise SemanticError('问题超过语义检索长度上限。')
        value = (settings['query_prefix'] if query else settings['document_prefix']) + text
        if len(self.model.tokenizer.encode(value)) > settings['max_tokens']:
            raise SemanticError('编码输入超过原模型长度协议。')
        output = self.model.encode([value], batch_size=1, normalize_embeddings=settings['normalize_embeddings'],
            truncate_dim=settings['dimension'], show_progress_bar=False).astype('float32')[0].tolist()
        vector_valid(output, settings['dimension'])
        return output

    def close(self):
        self.device_lock.close()
