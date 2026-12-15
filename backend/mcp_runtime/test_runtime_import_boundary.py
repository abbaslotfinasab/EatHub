"""Guard the production runtime against importing the historical MCP spike."""
import ast
from pathlib import Path
import unittest


RUNTIME_DIR = Path(__file__).parent


class RuntimeImportBoundaryTests(unittest.TestCase):
    def test_runtime_modules_do_not_import_the_sdk_spike(self):
        violations = []
        for source in RUNTIME_DIR.glob("*.py"):
            tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    if name == "mcp_sdk_spike" or name.startswith("mcp_sdk_spike."):
                        violations.append(f"{source.name}:{node.lineno}: {name}")
        self.assertEqual(violations, [], "Production runtime must not depend on mcp_sdk_spike.")
