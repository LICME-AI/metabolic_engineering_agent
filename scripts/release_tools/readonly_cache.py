"""Reuse connections and unchanged code fingerprints, never acceptance decisions."""
from pathlib import Path


class Connections:
    def __init__(self,factory):self.factory=factory;self.values={}
    def __call__(self,config,run,scope):
        import json
        key=(json.dumps(config,sort_keys=True,default=str),str(run),scope)
        if key not in self.values:self.values[key]=self.factory(config,run,scope)
        value=self.values[key]
        class Lease:
            def __getattr__(self,name):return getattr(value,name)
            def close(self):return None
        return Lease()
    def close(self):
        for value in self.values.values():value.close()
        self.values.clear()


def fingerprints(original):
    cached={}
    def read(config):
        root=Path(config['skill_dir']);paths=sorted(p for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts and '.pytest_cache' not in p.parts)
        signature=tuple((str(p.relative_to(root)),p.is_symlink(),p.stat().st_ino,p.stat().st_size,p.stat().st_mtime_ns) for p in paths)
        previous=cached.get(str(root))
        if previous is None or previous[0]!=signature:cached[str(root)]=(signature,original(config))
        return cached[str(root)][1]
    return read
