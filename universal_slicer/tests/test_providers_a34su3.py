from universal_slicer import providers as module

import unittest
from unittest import mock


SLICE_TOOL = {"name": "slice", "description": "Slice a model"}
INSPECT_TOOL = {"name": "inspect", "description": "Inspect a model"}


class ToolsCacheTests(unittest.TestCase):
    def test_failed_help_is_not_cached_then_success_is_reused(self):
        calls = []
        help_attempts = {"count": 0}

        def fake_invoke(command, payload=None):
            calls.append(list(command))
            if command == ["commands"]:
                return ["slice"]
            if command == ["help", "slice"]:
                help_attempts["count"] += 1
                if help_attempts["count"] == 1:
                    raise RuntimeError("help failed")
                return dict(SLICE_TOOL)
            raise AssertionError(f"unexpected invoke: {command!r}")

        provider = module.SliceCraft(None)
        with mock.patch.object(provider, "invoke", fake_invoke):
            with self.assertRaises(RuntimeError) as raised:
                provider.tools()
            self.assertEqual(str(raised.exception), "help failed")

            second = provider.tools()
            self.assertEqual(second, [SLICE_TOOL])
            self.assertTrue(all(isinstance(item, dict) for item in second))

            calls_after_success = list(calls)
            third = provider.tools()
            self.assertEqual(third, second)
            self.assertEqual(calls, calls_after_success)

        self.assertEqual(
            calls,
            [["commands"], ["help", "slice"], ["commands"], ["help", "slice"]],
        )

    def test_commands_mapping_resolves_help_and_caches_dicts(self):
        calls = []

        def fake_invoke(command, payload=None):
            calls.append(list(command))
            if command == ["commands"]:
                return {"commands": ["slice"]}
            if command == ["help", "slice"]:
                return dict(SLICE_TOOL)
            raise AssertionError(f"unexpected invoke: {command!r}")

        provider = module.SliceCraft(None)
        with mock.patch.object(provider, "invoke", fake_invoke):
            first = provider.tools()
            second = provider.tools()

        self.assertEqual(first, [SLICE_TOOL])
        self.assertEqual(second, first)
        self.assertEqual(calls, [["commands"], ["help", "slice"]])

    def test_tools_mapping_resolves_help_and_caches_dicts(self):
        calls = []

        def fake_invoke(command, payload=None):
            calls.append(list(command))
            if command == ["commands"]:
                return {"tools": ["inspect"]}
            if command == ["help", "inspect"]:
                return dict(INSPECT_TOOL)
            raise AssertionError(f"unexpected invoke: {command!r}")

        provider = module.SliceCraft(None)
        with mock.patch.object(provider, "invoke", fake_invoke):
            first = provider.tools()
            second = provider.tools()

        self.assertEqual(first, [INSPECT_TOOL])
        self.assertEqual(second, first)
        self.assertEqual(calls, [["commands"], ["help", "inspect"]])

    def test_already_resolved_tool_list_skips_help_and_is_cached(self):
        calls = []
        resolved = [dict(SLICE_TOOL), dict(INSPECT_TOOL)]

        def fake_invoke(command, payload=None):
            calls.append(list(command))
            if command == ["commands"]:
                return list(resolved)
            raise AssertionError(f"unexpected invoke: {command!r}")

        provider = module.SliceCraft(None)
        with mock.patch.object(provider, "invoke", fake_invoke):
            first = provider.tools()
            second = provider.tools()

        self.assertEqual(first, resolved)
        self.assertEqual(second, first)
        self.assertEqual(calls, [["commands"]])

    def test_partial_help_failure_retries_every_unresolved_name(self):
        calls = []
        help_attempts = {"slice": 0}

        def fake_invoke(command, payload=None):
            calls.append(list(command))
            if command == ["commands"]:
                return ["slice", "inspect"]
            if command == ["help", "slice"]:
                help_attempts["slice"] += 1
                if help_attempts["slice"] == 1:
                    raise RuntimeError("help failed")
                return dict(SLICE_TOOL)
            if command == ["help", "inspect"]:
                return dict(INSPECT_TOOL)
            raise AssertionError(f"unexpected invoke: {command!r}")

        provider = module.SliceCraft(None)
        with mock.patch.object(provider, "invoke", fake_invoke):
            with self.assertRaises(RuntimeError):
                provider.tools()
            second = provider.tools()
            third = provider.tools()

        self.assertEqual(second, [SLICE_TOOL, INSPECT_TOOL])
        self.assertEqual(third, second)
        self.assertEqual(
            calls,
            [
                ["commands"],
                ["help", "slice"],
                ["commands"],
                ["help", "slice"],
                ["help", "inspect"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
