#!/usr/bin/env python3
"""Report story image coverage and stage only explicitly authorized PNGs.

python scripts/story_data_images.py --data-dir PATH --public-dir PATH
    --image-sha SHA --report PATH [--rights-allowlist PATH]

DATA_DIR contains <server>/gamedata/story (the directory mounted at /data).
PUBLIC_DIR must not already contain images/avg. REPORT must be outside both
PUBLIC_DIR and DATA_DIR.
The optional rights allowlist is {"image_sha": "<same SHA>", "images":
{"backgrounds": ["lowercase-id"], "images": ["lowercase-id"]}}. Add entries
only after verifying rights to redistribute those assets at the pinned revision.
"""

import argparse
from collections import defaultdict
from dataclasses import dataclass
import http.client
import json
from pathlib import Path
import re
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


SERVERS = ("zh_CN", "en_US", "ko_KR", "ja_JP", "zh_TW")
COMMANDS = {"background": "backgrounds", "image": "images"}
CATEGORIES = tuple(COMMANDS.values())
REPO = "ArknightsAssets/ArknightsAssets2"
TREE_URL = f"https://api.github.com/repos/{REPO}/git/trees"
RAW_URL = f"https://raw.githubusercontent.com/{REPO}"
UPSTREAM_DIR = ("assets", "dyn", "avg")
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,200}")
WINDOWS_DEVICES = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])", re.IGNORECASE)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_PNG_BYTES = 25 * 1024**2  # Cloudflare Pages per-file maximum.
MAX_TREE_BYTES = 8 * 1024**2


class ImageError(ValueError):
    """Input, snapshot, or publication failure."""


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never send a request to another host or an unpinned path.
        return None


@dataclass(frozen=True)
class Asset:
    name: str
    size: int


def safe_id(value):
    return (
        isinstance(value, str)
        and ID_RE.fullmatch(value) is not None
        and WINDOWS_DEVICES.fullmatch(value) is None
    )


def validate_sha(value):
    if not isinstance(value, str) or SHA_RE.fullmatch(value) is None:
        raise ImageError("Expected a full 40-hex Git SHA")
    return value.lower()


def json_text(data):
    return json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n"


def reject_nonfinite(value):
    raise ImageError(f"Non-finite JSON number: {value}")


def read_json(path):
    try:
        return json.loads(path.read_bytes(), parse_constant=reject_nonfinite)
    except (OSError, ValueError) as exc:
        raise ImageError(f"Cannot read JSON {path}: {exc}") from exc


def collect_references(data_dir):
    references = {category: defaultdict(lambda: defaultdict(set)) for category in CATEGORIES}
    unsafe = defaultdict(set)
    file_counts = {}
    for server in SERVERS:
        story_root = data_dir / server / "gamedata" / "story"
        paths = sorted(path for path in story_root.rglob("*.json") if path.is_file())
        if not paths:
            raise ImageError(f"No story JSON files under {story_root}")
        file_counts[server] = 0
        for path in paths:
            story = read_json(path)
            if not isinstance(story, dict) or "storyList" not in story:
                # Metadata may live alongside generated story bodies.
                continue
            if not isinstance(story["storyList"], list):
                raise ImageError(f"Expected storyList array in {path}")
            file_counts[server] += 1
            for line in story["storyList"]:
                if not isinstance(line, dict) or not isinstance(line.get("prop"), str):
                    continue
                category = COMMANDS.get(line["prop"].lower())
                attrs = line.get("attributes")
                if category is None or not isinstance(attrs, dict) or "image" not in attrs:
                    continue
                image = attrs["image"]
                if image is None or image == "":
                    continue  # Clear commands don't name assets.
                if not safe_id(image):
                    unsafe[(category, json.dumps(image, sort_keys=True))].add(server)
                    continue
                references[category][image.lower()][image].add(server)
        if file_counts[server] == 0:
            raise ImageError(f"No storyList arrays under {story_root}")
    return references, [
        {"category": category, "value": json.loads(value), "servers": sorted(servers)}
        for (category, value), servers in sorted(unsafe.items())
    ], file_counts


def fetch_bytes(url, limit):
    request = Request(url, headers={"User-Agent": "ArknightsStoryTextReader-image-coverage"})
    try:
        with build_opener(NoRedirects()).open(request, timeout=30) as response:
            data = response.read(limit + 1)
    except HTTPError as exc:
        detail = (
            "pinned snapshot path or tree not found (HTTP 404)"
            if exc.code == 404 else f"HTTP {exc.code}"
        )
        raise ImageError(f"{detail}: {url}") from exc
    except (URLError, OSError, http.client.HTTPException) as exc:
        raise ImageError(f"Network error fetching {url}: {exc}") from exc
    if len(data) > limit:
        raise ImageError(f"Response exceeds {limit} bytes: {url}")
    return data


def fetch_tree(sha):
    sha = validate_sha(sha)
    url = f"{TREE_URL}/{sha}"
    try:
        data = json.loads(fetch_bytes(url, MAX_TREE_BYTES))
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise ImageError(f"Invalid JSON for GitHub tree {sha}") from exc
    if not isinstance(data, dict) or data.get("truncated") is not False:
        raise ImageError(f"GitHub tree {sha} is truncated or has no truncation flag")
    entries = data.get("tree")
    if data.get("sha") != sha or not isinstance(entries, list):
        raise ImageError(f"Invalid GitHub tree response for {sha}")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ImageError(f"Invalid entry in GitHub tree {sha}")
        path = entry["path"]
        if path in result:
            raise ImageError(f"Duplicate entry in GitHub tree {sha}: {path!r}")
        result[path] = entry
    return result


def subtree_sha(tree, name):
    entry = tree.get(name)
    if not entry or entry.get("type") != "tree" or entry.get("mode") != "040000":
        raise ImageError(f"Expected directory {name!r} in pinned snapshot tree")
    return validate_sha(entry.get("sha"))


def load_assets(image_sha):
    # Walk only non-recursive trees for the two fixed directories. An unrelated
    # large directory cannot truncate the results or broaden the download scope.
    tree = fetch_tree(image_sha)
    for name in UPSTREAM_DIR:
        tree = fetch_tree(subtree_sha(tree, name))
    assets = {}
    for category in CATEGORIES:
        entries = fetch_tree(subtree_sha(tree, category))
        assets[category] = {}
        for name, entry in entries.items():
            stem, ext = name[:-4], name[-4:]
            if (entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}
                    or ext.lower() != ".png" or not safe_id(stem)):
                continue
            size = entry.get("size")
            if type(size) is not int or size < 0:
                raise ImageError(f"Invalid blob size for {category}/{name}")
            assets[category][name] = Asset(name, size)
    return assets


def read_allowlist(path, image_sha):
    if path is None:
        return {category: set() for category in CATEGORIES}
    data = read_json(path)
    if (not isinstance(data, dict) or set(data) != {"image_sha", "images"}
            or validate_sha(data["image_sha"]) != image_sha):
        raise ImageError("Rights allowlist must name the same pinned image SHA")
    images = data["images"]
    if not isinstance(images, dict) or set(images) != set(CATEGORIES):
        raise ImageError("Rights allowlist must contain backgrounds and images arrays")
    for category, ids in images.items():
        if (not isinstance(ids, list) or any(not safe_id(i) or i != i.lower() for i in ids)
                or len(ids) != len(set(ids))):
            raise ImageError(f"Rights allowlist {category} must contain unique safe lowercase IDs")
    return {category: set(ids) for category, ids in images.items()}


def match_assets(references, assets, allowlist):
    coverage = {}
    downloads = {category: {} for category in CATEGORIES}
    for category in CATEGORIES:
        exact = assets[category]
        folded = defaultdict(list)
        for name, asset in exact.items():
            folded[name[:-4].lower()].append(asset)
        rows = []
        counts = dict.fromkeys(("exact", "case_insensitive", "ambiguous", "missing"), 0)
        for image_id, spellings in sorted(references[category].items()):
            filenames = {f"{spelling}.png" for spelling in spellings}
            matches = {exact[name] for name in filenames if name in exact}
            needs_fallback = not filenames <= exact.keys()
            if needs_fallback:
                matches.update(folded[image_id])
            authorized = image_id in allowlist[category]
            row = {
                "id": image_id,
                "references": {key: sorted(servers) for key, servers in spellings.items()},
                "allowlisted": authorized,
            }
            if len(matches) > 1:
                # Case variants must not silently select different contents for
                # the same lowercase public URL.
                status = "ambiguous"
                row["candidates"] = sorted(asset.name for asset in matches)
            elif matches:
                status = "case_insensitive" if needs_fallback else "exact"
                asset = matches.pop()
                row.update(asset=asset.name, size=asset.size)
                if authorized:
                    downloads[category][image_id] = asset
            else:
                status = "missing"
            row["status"] = status
            counts[status] += 1
            rows.append(row)
        coverage[category] = {
            "counts": counts,
            "references": rows,
            "unused_allowlist_ids": sorted(allowlist[category] - references[category].keys()),
        }
    return coverage, downloads


def download_png(image_sha, category, asset):
    image_sha = validate_sha(image_sha)
    if (category not in CATEGORIES or asset.name[-4:].lower() != ".png"
            or not safe_id(asset.name[:-4])):
        raise ImageError("Refusing to download an unsafe upstream path")
    url = f"{RAW_URL}/{image_sha}/{'/'.join(UPSTREAM_DIR)}/{category}/{asset.name}"
    if not len(PNG_SIGNATURE) < asset.size <= MAX_PNG_BYTES:
        raise ImageError(f"Invalid PNG size from pinned tree ({asset.size} bytes): {url}")
    data = fetch_bytes(url, asset.size)
    if len(data) != asset.size:
        raise ImageError(f"PNG size does not match pinned tree ({asset.size} bytes): {url}")
    if not data.startswith(PNG_SIGNATURE):
        raise ImageError(f"Invalid PNG signature: {url}")
    return data


def generate(data_dir, public_dir, report, image_sha, rights_allowlist=None):
    image_sha = validate_sha(image_sha)
    public_dir = public_dir.resolve()
    report = report.resolve()
    if report.is_relative_to(public_dir) or report.is_relative_to(data_dir.resolve()):
        raise ImageError("Private report must be outside both public and input directories")
    if rights_allowlist is not None and report == rights_allowlist.resolve():
        raise ImageError("Private report must not overwrite the rights allowlist")
    images_dir = public_dir / "images"
    avg = images_dir / "avg"
    if images_dir.resolve() != images_dir or avg.is_symlink() or avg.exists():
        raise ImageError(f"Expected a fresh managed image directory: {avg}")

    allowlist = read_allowlist(rights_allowlist, image_sha)
    references, unsafe, file_counts = collect_references(data_dir)
    coverage, downloads = match_assets(references, load_assets(image_sha), allowlist)
    manifest = {"images": {category: sorted(downloads[category]) for category in CATEGORIES}}
    report_data = {
        "source": {"repository": REPO, "branch": "cn", "sha": image_sha},
        "story_files": file_counts,
        "coverage": coverage,
        "unsafe_references": unsafe,
        "hosted": manifest["images"],
    }

    images_dir.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    # Stage outside the managed destination so a bad download never leaves a
    # partial bundle (or a manifest claiming files that did not validate).
    with tempfile.TemporaryDirectory(dir=images_dir) as staging:
        bundle = Path(staging) / "avg"
        bundle.mkdir()
        for category, images in downloads.items():
            if images:
                (bundle / category).mkdir()
            for image_id, asset in images.items():
                data = download_png(image_sha, category, asset)
                (bundle / category / f"{image_id}.png").write_bytes(data)
        (bundle / "manifest.json").write_text(json_text(manifest), encoding="utf-8", newline="\n")
        with tempfile.TemporaryDirectory(dir=report.parent) as private_staging:
            private_file = Path(private_staging) / "report.json"
            private_file.write_text(json_text(report_data), encoding="utf-8", newline="\n")
            private_file.replace(report)
        bundle.rename(avg)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True, type=Path, help="input directory mounted at /data")
    parser.add_argument("--public-dir", required=True, type=Path, help="publish root; images/avg must be absent")
    parser.add_argument("--report", required=True, type=Path, help="private coverage JSON, outside the publish root")
    parser.add_argument("--image-sha", required=True, help="full 40-hex SHA from ArknightsAssets2 cn")
    parser.add_argument("--rights-allowlist", type=Path, help="explicit redistribution permissions (default: none)")
    args = parser.parse_args(argv)
    try:
        generate(args.data_dir, args.public_dir, args.report, args.image_sha, args.rights_allowlist)
    except (ImageError, OSError) as exc:
        print(f"story_data_images: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
