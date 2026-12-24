"""D2Core gear keys may be ints; import must not hang on AttributeError."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import d2core


class D2CoreNumericKeyTests(unittest.TestCase):
    def test_fetch_d2core_accepts_numeric_gear_keys(self):
        build = {
            "title": "Numeric Key Build",
            "char": "Sorcerer",
            "is_public": True,
            "d4DataChannel": "live",
            "variants": [
                {
                    "name": "Var A",
                    "gear": {
                        "0": {"key": 12345, "type": "legendary", "name": "测试传奇", "mods": []},
                        "1": {"key": "Chest_Unique_Sorc_100", "type": "unique", "name": "苍海法衣", "mods": []},
                    },
                    "equipSkills": [],
                    "skill": {},
                    "paragon": {},
                    "charms": [],
                }
            ],
        }
        api_payload = {
            "data": {"response_data": json.dumps({"data": build}, ensure_ascii=False)},
        }

        def fake_read(url, body=None, headers=None):
            if "tcb-api.tencentcloudapi.com" in url:
                return json.dumps(api_payload).encode()
            raise AssertionError(f"unexpected url {url}")

        with patch.object(d2core, "public_client", return_value=(("env", "app", "1", "secret"), (None, None))):
            with patch.object(d2core, "read", side_effect=fake_read):
                with patch.object(d2core, "_load_affix_catalog", return_value={}):
                    with patch.object(d2core, "_load_socket_names", return_value={}):
                        with patch.object(d2core, "_load_talisman_names", return_value={}):
                            title, profiles, items = d2core.fetch_d2core(
                                "https://www.d2core.com/d4/planner?bd=25At"
                            )
        self.assertEqual(title, "Numeric Key Build")
        self.assertEqual(len(profiles), 1)
        self.assertEqual(items["0:0"]["id"], "12345")
        self.assertEqual(items["0:1"]["id"], "Chest_Unique_Sorc_100")


if __name__ == "__main__":
    unittest.main()
