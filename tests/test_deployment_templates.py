"""Exercise deployment rendering without applying configuration or loading app secrets."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DeploymentRenderingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.config = self.root / 'deployment.env'
        self.output = self.root / 'rendered'
        self.values = {
            'APP_ROOT': '/srv/metabolic-agent',
            'PYTHON_BIN': '/opt/agent-env/bin/python',
            'APP_CONFIG': '/srv/private/agent.env',
            'NGINX_RUNTIME_DIR': '/var/lib/agent-nginx',
            'PUBLIC_SERVER_NAMES': 'agent.test.example www.agent.test.example',
            'LISTEN_ADDRESS': '127.0.0.1',
            'HTTP_PORT': '18080',
            'UPSTREAM_URL': 'http://127.0.0.1:18888',
            'CPU_QUOTA': '200%', 'MEMORY_MAX': '2G', 'TASKS_MAX': '256',
        }

    def render(self):
        self.config.write_text(''.join(k + '=' + json.dumps(v) + '\n' for k, v in self.values.items()))
        return subprocess.run([sys.executable, str(ROOT / 'scripts/render_deployment.py'),
            '--config', str(self.config), '--output-dir', str(self.output)], capture_output=True, text=True)

    def test_renders_supplied_hosts_paths_ports_and_preserves_nginx_variables(self):
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        nginx = (self.output / 'metabolic-agent.nginx.conf').read_text()
        service = (self.output / 'metabolic-agent.service').read_text()
        self.assertIn('listen 127.0.0.1:18080', nginx)
        self.assertIn('server_name agent.test.example www.agent.test.example;', nginx)
        self.assertIn('proxy_pass http://127.0.0.1:18888;', nginx)
        self.assertIn('proxy_set_header Host $host;', nginx)
        self.assertIn('WorkingDirectory=/srv/metabolic-agent', service)
        self.assertIn('ExecStart=/opt/agent-env/bin/python -B /srv/metabolic-agent/scripts/serve.py --config /srv/private/agent.env', service)
        self.assertIn('CPUQuota=200%', service)
        self.assertNotIn('{{', nginx + service)

    def test_requires_an_explicit_resource_policy(self):
        del self.values['MEMORY_MAX']
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MEMORY_MAX', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_domain_directive_injection_before_writing(self):
        self.values['PUBLIC_SERVER_NAMES'] = 'agent.example; return 444;'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PUBLIC_SERVER_NAMES', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_non_loopback_upstreams(self):
        self.values['UPSTREAM_URL'] = 'http://unapproved.example:8000'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('UPSTREAM_URL', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_service_directive_injection(self):
        self.values['MEMORY_MAX'] = '2G\nExecStart=/bin/other'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MEMORY_MAX', result.stderr)
        self.assertFalse(self.output.exists())

    def test_accepts_explicit_unlimited_resource_choices(self):
        self.values.update(CPU_QUOTA='none', MEMORY_MAX='infinity', TASKS_MAX='infinity')
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        service = (self.output / 'metabolic-agent.service').read_text()
        self.assertNotIn('CPUQuota=', service)
        self.assertIn('MemoryMax=infinity', service)
        self.assertIn('TasksMax=infinity', service)

    def test_refuses_to_overwrite_existing_output(self):
        self.output.mkdir()
        existing = self.output / 'metabolic-agent.nginx.conf'
        existing.write_text('operator-owned configuration\n')
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(existing.read_text(), 'operator-owned configuration\n')
        self.assertFalse((self.output / 'metabolic-agent.service').exists())

    def test_rejects_private_app_config_without_echoing_values(self):
        self.values['LLM_API_KEY'] = 'test-only-value-that-must-not-be-echoed'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('LLM_API_KEY', result.stderr)
        self.assertNotIn(self.values['LLM_API_KEY'], result.stdout + result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_scoped_ipv6_listeners(self):
        self.values['LISTEN_ADDRESS'] = '::1%lo;return-444'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('LISTEN_ADDRESS', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_scoped_ipv6_upstreams(self):
        self.values['UPSTREAM_URL'] = 'http://[::1%lo;return-444]:18888'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('UPSTREAM_URL', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_upstream_control_characters_before_url_normalization(self):
        self.values['UPSTREAM_URL'] = 'http://127.0.0.1:18888\n'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('UPSTREAM_URL', result.stderr)
        self.assertFalse(self.output.exists())

    def test_rejects_zero_upstream_port(self):
        self.values['UPSTREAM_URL'] = 'http://127.0.0.1:0'
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('UPSTREAM_URL', result.stderr)
        self.assertFalse(self.output.exists())

    def test_renders_normalized_unscoped_ipv6_addresses(self):
        self.values['LISTEN_ADDRESS'] = '0:0:0:0:0:0:0:1'
        self.values['UPSTREAM_URL'] = 'http://[0:0:0:0:0:0:0:1]:18888/'
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        nginx = (self.output / 'metabolic-agent.nginx.conf').read_text()
        self.assertIn('listen [::1]:18080', nginx)
        self.assertIn('proxy_pass http://[::1]:18888/;', nginx)


if __name__ == '__main__':
    unittest.main()
