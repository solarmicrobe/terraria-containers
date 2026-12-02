#!/usr/bin/env python3
"""Select supported images for a reviewed release or a changed-file CI build."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def image(release):
    flavor, version = release["flavor"], release["version"]
    return {
        "flavor": flavor,
        "version": version,
        "tag": f"{flavor}-{version}-r{release['imageRevision']}",
        "context": f"containers/{flavor}/{version}",
    }


def select(releases, changed=None, release_tag=None):
    entries = [image(release) for release in releases]
    if release_tag:
        matches = [entry for entry in entries if f"image-{entry['tag']}" == release_tag]
        if len(matches) != 1:
            raise ValueError("Image release tag must name exactly one manifest entry: image-<flavor>-<version>-r<revision>")
        return matches
    if changed is None:
        return entries
    shared = ("bin/", ".github/", "tests/containers/", "tests/ci/")
    if "versions.json" in changed or any(path.startswith(shared) for path in changed):
        return entries
    return [entry for entry in entries if any(
        path.startswith(f"{entry['context']}/") or path.startswith(f"template/{entry['flavor']}/")
        for path in changed
    )]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref")
    parser.add_argument("--release-tag")
    args = parser.parse_args()
    manifest = json.loads((ROOT / "versions.json").read_text())
    changed = None
    if args.base_ref:
        changed = subprocess.check_output(
            ["git", "diff", "--name-only", args.base_ref, "HEAD"], cwd=ROOT, text=True
        ).splitlines()
    print(json.dumps({"include": select(manifest["releases"], changed, args.release_tag)}))


if __name__ == "__main__":
    main()
