"""Version records must describe the actual upstream compiler output."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "record_version",
    Path(__file__).resolve().parents[1] / "scripts/record-sukisu-version.py",
)
record = importlib.util.module_from_spec(spec)
spec.loader.exec_module(record)


class CompiledVersionTest(unittest.TestCase):
    def test_records_repeated_consistent_upstream_banner(self):
        banner = "-- SukiSU-Nova version: 30000 [v3.0.0-abcdef12@HEAD]\n"
        self.assertEqual(
            record.compiled_version(banner * 3),
            {
                "SUKISU_DRIVER_VERSION": "30000",
                "SUKISU_DRIVER_VERSION_FULL": "v3.0.0-abcdef12@HEAD",
            },
        )

    def test_missing_or_conflicting_versions_do_not_produce_a_lock(self):
        banner = "-- SukiSU-Nova version: 30000 [v3.0.0-abcdef12@HEAD]\n"
        for log in ("No driver version", banner + banner.replace("30000", "35000")):
            with self.assertRaisesRegex(ValueError, "consistent upstream"):
                record.compiled_version(log)
