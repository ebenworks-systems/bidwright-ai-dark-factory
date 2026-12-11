import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "check_mandate.py")


def run(*files):
    return subprocess.run(
        [sys.executable, TOOL, *files], cwd=ROOT, capture_output=True, text=True
    )


class CheckMandate(unittest.TestCase):
    def test_clean_mandates_pass(self):
        seats = [os.path.join("mandates", name) for name in sorted(os.listdir(os.path.join(ROOT, "mandates")))]
        result = run(*seats)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f"checked {len(seats)} files, 0 findings", result.stdout)

    def test_task_specific_mandate_fails_with_each_kind(self):
        result = run(os.path.join("tests", "fixtures", "task-specific-example.md"))
        self.assertEqual(result.returncode, 1)
        for kind in ("endpoint path", "field name in code", "status code", "superlative"):
            self.assertIn(kind, result.stdout)

    def test_missing_section_is_reported(self):
        path = os.path.join(ROOT, "tests", "_no_sections.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# Seat\n\n## Owns\nA plain sentence.\n")
        try:
            result = run(path)
        finally:
            os.remove(path)
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing section: ## Picks up work", result.stdout)

    def test_unreadable_file_exits_two(self):
        result = run("mandates/does-not-exist.md")
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
