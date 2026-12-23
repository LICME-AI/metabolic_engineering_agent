"""Transactional operator switch: validate, preserve secrets, reload, or restore."""
from __future__ import annotations

import logging
from pathlib import Path
import traceback

from .operator_config import atomic_write, backup, read_private, rewrite, unchanged, update_lock
from .operator_runtime import Application
from .publication import discover, probe

log = logging.getLogger(__name__)


def switch(config_path: Path, project_root: Path, *, check_only: bool = False,
           probe_query: str = 'glucose', application=None, validator=probe) -> dict:
    config_path = config_path.resolve()
    before, values = read_private(config_path)
    with update_lock(Path(values['DATA_DIR'])) as folder:
        unchanged(config_path, before)
        target = discover(values)
        receipt = validator(target, probe_query)
        target.assert_current()
        unchanged(config_path, before)
        app = application or Application(project_root, config_path, values['PUBLIC_BASE_URL'])
        running = app.running()
        status = app.health() if running else {}
        previous = {'entity_release_id': values.get('NEO4J_ENTITY_RELEASE'),
                    'quality_release_id': values.get('NEO4J_QUALITY_RELEASE')}
        config_change = any(values.get(k) != v for k, v in target.updates.items())
        reload_needed = running and status.get('neo4j') != target.versions
        result = {'before': previous, 'published': target.versions, 'checks': receipt,
                  'counts': target.counts, 'configuration_change': config_change,
                  'runtime_reload_needed': reload_needed, 'service_running': running, 'graph_modified': False}
        if check_only:
            return result | {'status': 'checked', 'configuration_modified': False, 'service_restarted': False}
        if not config_change and not reload_needed:
            return result | {'status': 'up_to_date', 'configuration_modified': False, 'service_restarted': False}
        if running and status.get('active_runs', -1) != 0:
            raise RuntimeError('有运行中的任务；当前连接未切换，请结束任务后重试。')
        replacement = rewrite(before, target.updates)
        saved = backup(folder, before)
        written = False
        try:
            target.assert_current()
            unchanged(config_path, before)
            if config_change:
                atomic_write(config_path, replacement)
                written = True
            if running:
                app.reload(target.versions)
                result['post_reload_checks'] = validator(target, probe_query)
            target.assert_current()
            unchanged(config_path, replacement if written else before)
            disposition = ('updated' if config_change else 'reloaded') if running else 'configured_service_stopped'
            return result | {'status': disposition,
                             'configuration_modified': written, 'service_restarted': running,
                             'backup_path': str(saved)}
        except Exception as exc:
            log.error('Neo4j switch failed:\n%s', traceback.format_exc())
            config_restored = not written
            if written:
                try:
                    unchanged(config_path, replacement)
                    atomic_write(config_path, before)
                    config_restored = True
                except Exception:
                    log.error('Could not safely restore configuration:\n%s', traceback.format_exc())
            service_restored = not running
            if running and config_restored:
                try:
                    unchanged(config_path, before)
                    loaded = app.health() if app.running() else {}
                    if loaded.get('neo4j') != previous:
                        app.reload(previous)
                    service_restored = True
                except Exception:
                    log.error('Application recovery failed:\n%s', traceback.format_exc())
            raise RuntimeError(f'更新失败；配置恢复={config_restored}，应用恢复={service_restored}。'
                               f'原配置副本：{saved}。没有回滚或修改 Neo4j。') from exc
