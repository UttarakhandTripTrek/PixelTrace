import importlib.util
from pathlib import Path
import re
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "pixeltrace/web/assets"


class GuidePageTests(unittest.TestCase):
    def setUp(self):
        self.page = (ASSETS / "workflow.html").read_text()

    def test_every_page_and_agent_is_explained_and_linked_back(self):
        pages = re.search(r"const pageTabs = \{(.*?)\};", (ASSETS / "library.js").read_text(), re.S).group(1)
        agents = re.findall(r'\{key: "(\w+)", (?:stage|name)', (ASSETS / "factory.js").read_text())
        names = re.findall(r"(\w+):", pages) + [f"agent-{key}" for key in agents]
        self.assertEqual(len(names), 14)
        for name in names:
            self.assertIn(f'<article id="{name}">', self.page)
            self.assertIn(f'href="/#{name}"', self.page)

    def test_the_website_has_both_themes_and_no_links_into_the_app(self):
        spec = importlib.util.spec_from_file_location("export_workflow", ROOT / "scripts/export_workflow.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "site"
            script.export(output, "owner/name")
            page = (output / "index.html").read_text()
            self.assertNotIn('href="/', page)
            for name in re.findall(r'(?:src|href|poster)="((?:product/|workflow\.)[^"]+)"', page):
                self.assertTrue((output / name).is_file(), name)
            self.assertIn("product/demo-light.mp4", page)
            self.assertIn("product/demo.mp4", page)


if __name__ == "__main__":
    unittest.main()
