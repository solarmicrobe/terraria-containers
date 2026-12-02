import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("release_matrix", Path(__file__).with_name("release_matrix.py"))
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)
image_spec = importlib.util.spec_from_file_location("check_chart_images", Path(__file__).with_name("check_chart_images.py"))
chart_images = importlib.util.module_from_spec(image_spec)
image_spec.loader.exec_module(chart_images)


class ReleaseMatrixTests(unittest.TestCase):
    releases = [
        {"flavor": "vanilla", "version": "1.4.4.7", "imageRevision": 1},
        {"flavor": "tshock", "version": "5.0.0", "imageRevision": 2},
    ]

    def test_release_selects_one_exact_revision(self):
        selected = matrix.select(self.releases, release_tag="image-tshock-5.0.0-r2")
        self.assertEqual([entry["tag"] for entry in selected], ["tshock-5.0.0-r2"])

    def test_unknown_release_cannot_publish(self):
        for tag in ("image-tshock-5.0.0-r1", "image-tshock-latest", "chart-v0.1.0"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                matrix.select(self.releases, release_tag=tag)

    def test_template_change_builds_only_affected_flavor(self):
        selected = matrix.select(self.releases, ["template/tshock/run-tshock.sh"])
        self.assertEqual([entry["flavor"] for entry in selected], ["tshock"])

    def test_specific_container_change_does_not_rebuild_other_images(self):
        selected = matrix.select(self.releases, ["containers/vanilla/1.4.4.7/Dockerfile"])
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["flavor"], "vanilla")

    def test_documentation_change_does_not_build_images(self):
        self.assertEqual(matrix.select(self.releases, ["README.md", "docs/chart.md"]), [])

    def test_shared_manifest_or_build_change_verifies_all(self):
        for path in ("versions.json", "bin/03-build-images", ".github/workflows/validate.yml"):
            with self.subTest(path=path):
                self.assertEqual(len(matrix.select(self.releases, [path])), 2)

    def test_chart_image_extraction_handles_yaml_quotes_and_duplicates(self):
        rendered = '''containers:
  - image: "ghcr.io/solarmicrobe/terraria-containers:vanilla-1.4.4.7-r1"
  - image: 'python:3.13-slim'
initContainers:
  - image: python:3.13-slim
'''
        self.assertEqual(chart_images.images(rendered), [
            "ghcr.io/solarmicrobe/terraria-containers:vanilla-1.4.4.7-r1", "python:3.13-slim"
        ])


if __name__ == "__main__":
    unittest.main()
