"""Keep local Python imports available in the independent desktop build."""
import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ReleaseModuleInputs(unittest.TestCase):
    def test_local_dependencies_ship_with_the_backend(self):
        files = (ROOT / 'tools/release/files.txt').read_text(encoding='utf-8-sig').splitlines()
        # build.cjs adds this module separately from the normal file list.
        modules = {name for name in files if name.endswith('.py')} | {'release_security.py'}
        local = {p.stem: p.name for p in ROOT.glob('*.py')}
        missing = set()
        for filename in sorted(modules):
            tree = ast.parse((ROOT / filename).read_text(encoding='utf-8-sig'), filename=filename)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    imports = [node.module]
                elif isinstance(node, ast.Import):
                    imports = [alias.name for alias in node.names]
                else:
                    continue
                for name in imports:
                    if name in local and local[name] not in modules:
                        missing.add(f'{filename} imports {local[name]}')
        self.assertFalse(missing, 'Missing release inputs: ' + ', '.join(sorted(missing)))
