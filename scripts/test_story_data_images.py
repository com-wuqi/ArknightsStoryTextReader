"""Offline tests: python -m unittest discover -s scripts -p test_story_data_images.py."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from scripts import story_data_images as images


SHA = "a" * 40
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)


def line(prop, image):
    return {"prop": prop, "attributes": {"image": image}}


def blob(path, *, mode="100644"):
    return {"path": path, "type": "blob", "mode": mode, "size": len(PNG)}


def directory(path, key):
    return {"path": path, "type": "tree", "mode": "040000", "sha": key * 40}


class ImageCoverageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.public = self.root / "public"
        self.report = self.root / "private" / "report.json"
        self.allowlist = self.root / "rights.json"
        backgrounds = [blob("shared.png"), blob("Zoom.PNG")]
        art = [
            blob("shared.png"), blob("Other.png"), blob("other.PNG"),
            blob("miX.png"), blob("mIx.png"), blob("link.png", mode="120000"),
            blob("dir/slashed.png"), blob("Space Name.png"), blob("ext.jpg"),
        ]
        self.trees = {
            SHA: [directory("assets", "b")],
            "b" * 40: [directory("dyn", "c")],
            "c" * 40: [directory("avg", "d")],
            "d" * 40: [directory("backgrounds", "e"), directory("images", "f")],
            "e" * 40: backgrounds,
            "f" * 40: art,
        }
        self.truncated = set()
        self.fetch = self.enterContext(patch.object(images, "fetch_bytes", side_effect=self.respond))
        for server in images.SERVERS:
            self.write_story(server, [line("Background", "shared"), line("Image", "shared")])

    def respond(self, url, limit):
        if url.startswith(images.TREE_URL + "/"):
            sha = url.rsplit("/", 1)[1]
            return json.dumps({
                "sha": sha, "tree": self.trees[sha], "truncated": sha in self.truncated,
            }).encode()
        expected_raw = f"{images.RAW_URL}/{SHA}/assets/dyn/avg/"
        self.assertTrue(url.startswith(expected_raw), url)
        self.assertEqual(limit, len(PNG))
        return PNG

    def write_story(self, server, lines, name="story"):
        directory = self.data / server / "gamedata" / "story" / "nested"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{name}.json").write_text(json.dumps({"storyList": lines}), encoding="utf-8")

    def authorize(self, *, backgrounds=(), art=(), sha=SHA):
        self.allowlist.write_text(json.dumps({"image_sha": sha, "images": {
            "backgrounds": list(backgrounds), "images": list(art),
        }}), encoding="utf-8")

    def generate(self, *, authorized=False):
        images.generate(self.data, self.public, self.report, SHA, self.allowlist if authorized else None)

    def manifest(self):
        return json.loads((self.public / "images" / "avg" / "manifest.json").read_bytes())

    def raw_requests(self):
        return [call.args[0] for call in self.fetch.call_args_list if not call.args[0].startswith(images.TREE_URL)]

    def test_default_report_covers_five_servers_and_empty_public_manifest(self):
        self.write_story("zh_CN", [
            line("Background", "Zoom"), line("background", "Zoom"), line("Background", ""),
            line("backgroundtween", "not_rendered"), line("Name", "not_rendered"),
            line("Image", "Other"), line("Image", "MIX"), line("Image", "link"),
            line("Image", "absent"), line("Image", "../excluded"), line("Image", "nul"),
            line("Image", 45), line("Image", None), {"prop": "Image", "attributes": {}},
        ], "more")
        self.write_story("zh_TW", [line("Background", "zoom")], "more")
        self.generate()
        self.assertEqual(self.raw_requests(), [])
        self.assertEqual(self.manifest(), {"images": {"backgrounds": [], "images": []}})
        self.assertEqual([p.name for p in self.public.rglob("*") if p.is_file()], ["manifest.json"])
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["source"]["sha"], SHA)
        self.assertEqual(report["story_files"], dict.fromkeys(images.SERVERS, 1) | {"zh_CN": 2, "zh_TW": 2})
        coverage = report["coverage"]
        backgrounds = {row["id"]: row for row in coverage["backgrounds"]["references"]}
        self.assertEqual(backgrounds["shared"]["references"], {"shared": sorted(images.SERVERS)})
        self.assertEqual(backgrounds["zoom"]["references"], {"zoom": ["zh_TW"], "Zoom": ["zh_CN"]})
        self.assertEqual(backgrounds["zoom"]["status"], "case_insensitive")
        art = {row["id"]: row for row in coverage["images"]["references"]}
        self.assertEqual(set(art), {"absent", "link", "mix", "other", "shared"})
        self.assertEqual(art["other"]["status"], "exact")  # Prefer the exact filename.
        self.assertEqual(art["mix"]["status"], "ambiguous")
        self.assertEqual(art["mix"]["candidates"], ["mIx.png", "miX.png"])
        self.assertEqual(coverage["images"]["counts"], {"exact": 2, "ambiguous": 1, "case_insensitive": 0, "missing": 2})
        self.assertCountEqual([row["value"] for row in report["unsafe_references"]], ["../excluded", "nul", 45])

    def test_explicit_rights_allowlist_downloads_only_matching_assets_in_each_category(self):
        self.write_story("en_US", [line("Background", "Zoom"), line("Image", "MIX")], "more")
        self.authorize(backgrounds=("zoom", "unused"), art=("shared", "mix"))
        self.generate(authorized=True)
        self.assertEqual(self.manifest(), {"images": {"backgrounds": ["zoom"], "images": ["shared"]}})
        for category, name in (("backgrounds", "zoom"), ("images", "shared")):
            self.assertEqual((self.public / "images" / "avg" / category / f"{name}.png").read_bytes(), PNG)
        self.assertEqual(self.raw_requests(), [
            f"{images.RAW_URL}/{SHA}/assets/dyn/avg/backgrounds/Zoom.PNG",
            f"{images.RAW_URL}/{SHA}/assets/dyn/avg/images/shared.png",
        ])
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["coverage"]["backgrounds"]["unused_allowlist_ids"], ["unused"])

    def test_different_exact_spellings_cannot_share_a_lowercase_public_url(self):
        self.write_story("en_US", [line("Image", "miX")], "more")
        self.write_story("ja_JP", [line("Image", "mIx")], "more")
        self.authorize(art=("mix",))
        self.generate(authorized=True)
        self.assertEqual(self.raw_requests(), [])
        self.assertEqual(self.manifest()["images"]["images"], [])
        self.assertEqual(json.loads(self.report.read_bytes())["coverage"]["images"]["counts"]["ambiguous"], 1)

    def test_report_is_byte_reproducible_with_reordered_tree(self):
        self.generate()
        for tree in self.trees.values():
            tree.reverse()
        other_report = self.root / "other.json"
        images.generate(self.data, self.root / "other", other_report, SHA)
        self.assertEqual(self.report.read_bytes(), other_report.read_bytes())

    def test_rejects_truncated_root_or_category_tree(self):
        for sha in (SHA, "e" * 40, "f" * 40):
            with self.subTest(sha=sha):
                self.truncated = {sha}
                with self.assertRaisesRegex(images.ImageError, "truncated"):
                    self.generate()
        self.assertFalse(self.public.exists())
        self.assertFalse(self.report.exists())

    def test_invalid_pin_or_allowlist_fails_before_network(self):
        with self.assertRaisesRegex(images.ImageError, "40-hex"):
            images.generate(self.data, self.public, self.report, "cn")
        for sha, art in (("b" * 40, ("shared",)), (SHA, ("Shared",)), (SHA, ("%2F",)),
                         (SHA, ("shared", "shared")), (SHA, (True,))):
            with self.subTest(sha=sha, art=art):
                self.authorize(sha=sha, art=art)
                with self.assertRaisesRegex(images.ImageError, "Rights allowlist"):
                    self.generate(authorized=True)
        self.fetch.assert_not_called()

    def test_private_report_cannot_be_inside_public_or_input(self):
        for report in (self.public / "report.json", self.data / "report.json"):
            with self.assertRaisesRegex(images.ImageError, "Private report"):
                images.generate(self.data, self.public, report, SHA)
        self.fetch.assert_not_called()

    def test_existing_avg_directory_is_rejected(self):
        (self.public / "images" / "avg").mkdir(parents=True)
        with self.assertRaisesRegex(images.ImageError, "fresh managed image directory"):
            self.generate()
        self.fetch.assert_not_called()

    def test_bad_payload_leaves_no_public_bundle_or_report(self):
        self.authorize(art=("shared",))
        for payload, error in ((b"." * len(PNG), "signature"), (PNG[:-1], "does not match")):
            with self.subTest(error=error):
                self.fetch.side_effect = lambda url, limit: (
                    self.respond(url, limit) if url.startswith(images.TREE_URL) else payload
                )
                with self.assertRaisesRegex(images.ImageError, error):
                    self.generate(authorized=True)
                self.assertFalse((self.public / "images" / "avg").exists())
                self.assertFalse(self.report.exists())

    def test_invalid_tree_size_and_unsafe_download_paths_prevent_request(self):
        for size in (len(images.PNG_SIGNATURE), images.MAX_PNG_BYTES + 1):
            with self.assertRaisesRegex(images.ImageError, "Invalid PNG size"):
                images.download_png(SHA, "images", images.Asset("shared.png", size))
        for name in ("../shared.png", "shared.png%2F", "../../x.png"):
            with self.assertRaisesRegex(images.ImageError, "unsafe upstream path"):
                images.download_png(SHA, "images", images.Asset(name, len(PNG)))
        self.fetch.assert_not_called()

    def test_missing_generated_server_fails_closed(self):
        (self.data / "zh_TW" / "gamedata" / "story" / "nested" / "story.json").write_text("{}")
        with self.assertRaisesRegex(images.ImageError, "No storyList arrays.*zh_TW"):
            self.generate()
        self.fetch.assert_not_called()


class FetchTests(unittest.TestCase):
    def test_distinguishes_missing_snapshot_and_network_failure(self):
        url = f"{images.TREE_URL}/{SHA}"
        errors = (
            (HTTPError(url, 404, "not found", {}, None), "pinned snapshot.*404"),
            (HTTPError(url, 302, "redirect", {}, None), "HTTP 302"),
            (URLError("offline"), "Network error.*offline"),
        )
        for exc, message in errors:
            with self.subTest(error=exc), patch.object(images, "build_opener") as build:
                build.return_value.open.side_effect = exc
                with self.assertRaisesRegex(images.ImageError, message):
                    images.fetch_bytes(url, 10)
                self.assertIsInstance(build.call_args.args[0], images.NoRedirects)

    def test_response_is_capped_by_bounded_read(self):
        url = f"{images.TREE_URL}/{SHA}"
        with patch.object(images, "build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b"01234567890"
            with self.assertRaisesRegex(images.ImageError, "exceeds 10 bytes"):
                images.fetch_bytes(url, 10)
            response.read.assert_called_once_with(11)


if __name__ == "__main__":
    unittest.main()
