"""Architecture guard: production MCP runtime must not depend on the SDK spike."""

import re
from pathlib import Path
from unittest import TestCase


_SPIKE_IMPORT = re.compile(r"^\\s*(?:from|import)\\s+mcp_sdk_spike(?:\\.|\\s|$)", re.MULTILINE)


class McpRuntimeArchitectureTests(TestCase):
    def test_production_runtime_modules_do_not_import_the_isolated_spike(self):
        package_dir = Path(__file__).resolve().parent
        source_modules = (
            path
            for path in package_dir.glob("*.py")
            if not path.name.startswith("test_")
        )

        violations = []
        for path in source_modules:
            source = path.read_text(encoding="utf-8")
            if _SPIKE_IMPORT.search(source):
                violations.append(path.name)

        self.assertEqual(
            violations,
            [],
            "Production MCP runtime modules must own their contracts and adapters; "
            "they cannot import mcp_sdk_spike. Violations: " + ", ".join(sorted(violations)),
        )
