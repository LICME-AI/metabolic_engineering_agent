"""Private reusable reader subprocess, with no cached acceptance decisions."""
import atexit
import json
import os
import selectors
import subprocess
import threading
import time

from ..contracts import KnowledgeError


class Admission:
    def __init__(self,settings):
        self.settings=settings;self.process=None;self.lock=threading.RLock()
        atexit.register(self.close)

    def close(self):
        with self.lock:
            process=self.process;self.process=None
            if process is None:return
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
            for stream in (process.stdin,process.stdout,process.stderr):stream.close()

    def check(self):
        with self.lock:
            try:
                s=self.settings
                if self.process is None or self.process.poll() is not None:
                    self.close()
                    allowed=('PATH','HOME','LANG','LC_ALL','TZ','SSL_CERT_FILE','SSL_CERT_DIR','LD_LIBRARY_PATH')
                    env={key:os.environ[key] for key in allowed if key in os.environ};env['PYTHONDONTWRITEBYTECODE']='1'
                    self.process=subprocess.Popen([str(s.neo4j_query_python),'-B',str(s.neo4j_query_script),
                        '--pointer',str(s.neo4j_pointer_path),'--admission-loop'],stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,env=env)
                process=self.process;process.stdin.write(b'check\n');process.stdin.flush()
                deadline=time.monotonic()+s.neo4j_timeout_seconds;output=bytearray();total=0
                with selectors.DefaultSelector() as selector:
                    for label,stream in [('out',process.stdout),('err',process.stderr)]:
                        os.set_blocking(stream.fileno(),False);selector.register(stream,selectors.EVENT_READ,label)
                    while b'\n' not in output:
                        if time.monotonic()>=deadline:raise KnowledgeError('知识版本准入核验超时。')
                        for key,_ in selector.select(min(.1,max(0,deadline-time.monotonic()))):
                            block=os.read(key.fd,16384);total+=len(block)
                            if not block or total>65536:raise KnowledgeError('知识版本准入读取失败。')
                            if key.data=='out':output.extend(block)
                value=json.loads(output)
                if value!={'admitted':True,'entity_release':s.neo4j_entity_release,'quality_release':s.neo4j_quality_release}:
                    raise KnowledgeError('知识发布已撤回或准入身份不符。')
            except Exception as error:
                self.close()
                raise KnowledgeError('固定知识版本的正式准入核验失败。') from error
