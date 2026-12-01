"""Catalog rule 9: the plugin uses public Hermes surfaces only. Source scan, no Hermes needed.

0.4.0 imported ``cron.jobs.get_job`` (is a cron delivery meant for Ride?) and ``hermes_time.get_timezone`` (the
session title's local time); ``hermes plugins validate`` flagged both as private core imports. 0.4.1 learns Ride
jobs through the public ``post_tool_call`` hook and takes the local time from the phone.
"""
import ast
import glob
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE = ('cron', 'hermes_time')


def _imports(path):
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            yield node.lineno, node.module


class PublicSurfacesOnly(unittest.TestCase):
    def test_no_cron_or_hermes_time_imports(self):
        files = [p for p in glob.glob(os.path.join(ROOT, '*.py'))]
        self.assertIn(os.path.join(ROOT, 'adapter.py'), files)
        hits = [f'{os.path.basename(p)}:{n} {m}' for p in files for n, m in _imports(p)
                if m.split('.')[0] in PRIVATE]
        self.assertEqual(hits, [])

    def test_adapter_source_names_neither_module(self):   # also catches importlib / __import__ strings
        with open(os.path.join(ROOT, 'adapter.py'), encoding='utf-8') as f:
            src = f.read()
        for needle in ('cron.jobs', 'hermes_time', 'get_job(', 'get_timezone('):
            self.assertFalse(needle in src, needle)   # not assertNotIn: that prints the whole file


if __name__ == '__main__':
    unittest.main()
