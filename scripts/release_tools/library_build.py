"""Bound long SQLite stages and bind every derived artifact to fixed inputs."""
import json,resource,shutil,time


def guard(db,folder,*,started=None,seconds=10800,minimum_free=100*2**30):
    started=time.monotonic() if started is None else started;last=[0.0]
    def check():
        now=time.monotonic()
        if now-started>seconds:return 1
        if now-last[0]>.5:
            last[0]=now
            if shutil.disk_usage(folder).free<minimum_free or resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>4*2**20:return 1
        return 0
    db.set_progress_handler(check,10000)
    if check():raise RuntimeError('Library build capacity or time budget reached')
    return check


def metadata(db,manifest):
    db.execute('CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT)')
    db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',[
        ('input_identity',manifest['input_identity']),('entity_release',manifest['versions']['entity_release'])])
