import hashlib
import tempfile
import unittest
from pathlib import Path

from src.common.config import REPO_ROOT, load_league_config
from src.common.constants import PBP_SLOT_MAP, SLOT_MAP
from src.common.io import atomic_write, sha256_file
from src.common.protocol import redact


class TestCommonModules(unittest.TestCase):
    def test_load_league_config_reads_repo_and_falls_back_from_scratch(self) -> None:
        cfg = load_league_config(REPO_ROOT)
        self.assertEqual(cfg["defaultLeagueId"], 1669256142)
        self.assertEqual(len(cfg["checkpoints"]), 6)

        with tempfile.TemporaryDirectory() as tmp:
            fallback_cfg = load_league_config(Path(tmp))
            self.assertEqual(fallback_cfg["defaultLeagueId"], 1669256142)

    def test_slot_map_distinction_preserved(self) -> None:
        self.assertEqual(SLOT_MAP[20], "BE")
        self.assertEqual(PBP_SLOT_MAP[20], "Bench")

    def test_atomic_write_preserves_lf_and_validates_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.json"
            payload = '{"ok": true}\n'
            atomic_write(target, payload, validate_json=True)
            self.assertEqual(target.read_bytes(), payload.encode("utf-8"))
            self.assertEqual(
                sha256_file(target), hashlib.sha256(payload.encode("utf-8")).hexdigest()
            )

            bad_target = Path(tmp) / "bad.json"
            with self.assertRaises(ValueError):
                atomic_write(bad_target, "{invalid", validate_json=True)
            self.assertFalse(bad_target.exists())
            self.assertFalse(bad_target.with_name("bad.json.tmp").exists())

    def test_redact_masks_secrets(self) -> None:
        self.assertEqual(redact("token=abc xyz", "abc", ""), "token=[REDACTED] xyz")


if __name__ == "__main__":
    unittest.main()
