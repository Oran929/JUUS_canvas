"""Publish tested CI artifacts. Only drafts owned by this tag and commit are editable."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from canvas_update import version_key


def command(*args, stdin=None):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, input=stdin, text=True).stdout


def api(path, method="GET", payload=None, paginate=False):
    args = ["gh", "api", "--method", method, path]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    if payload is not None:
        args.extend(["--input", "-"])
    return json.loads(command(*args, stdin=json.dumps(payload) if payload is not None else None))


def release_version(release):
    if release["draft"] or release["prerelease"] or not release["tag_name"].startswith("v"):
        return ()
    try:
        return version_key(release["tag_name"][1:])
    except ValueError:
        return ()


def matches(asset, sha):
    return asset["state"] == "uploaded" and asset.get("digest") == "sha256:" + sha


def publish(directory):
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ["GITHUB_REF_NAME"]
    version = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="ascii").strip()
    key = version_key(version)
    if tag != "v" + version:
        raise ValueError("Release tag does not match VERSION")
    root = f"repos/{repo}/"
    sha = command("git", "rev-parse", "HEAD").strip()
    if api(root + f"commits/{tag}")["sha"] != sha:
        raise ValueError("The remote tag has moved since checkout")
    marker = f"<!-- juu-canvas-release {tag} {sha} -->"
    names = {f"canvas-{version}.zip", "Juu-Studio-Canvas-macOS.zip", "Juu-Studio-Canvas-Windows.zip"}
    if {p.name for p in directory.iterdir()} != names:
        raise ValueError("Expected exactly the two installers and the versioned update")
    hashes = {n: hashlib.sha256((directory / n).read_bytes()).hexdigest() for n in names}

    def all_releases():
        pages = api(root + "releases?per_page=100", paginate=True)
        return [release for page in pages for release in page]

    previous = [r for r in all_releases() if r["tag_name"] == tag]
    if len(previous) > 1:
        raise ValueError("Multiple releases already use this tag")
    if previous:
        release = previous[0]
    else:
        notes = api(root + "releases/generate-notes", "POST", {"tag_name": tag, "target_commitish": sha})
        release = api(root + "releases", "POST", {
            "tag_name": tag, "target_commitish": sha, "name": f"Juu Studio Canvas {tag}",
            "body": notes["body"] + "\n\n" + marker, "draft": True, "prerelease": False,
        })

    endpoint = root + "releases/" + str(release["id"])

    def inspect():
        release = api(endpoint)
        if (marker not in (release["body"] or "") or release["tag_name"] != tag
                or release["prerelease"]):
            raise ValueError("This release does not belong to the current tag build")
        assets = {a["name"]: a for a in release["assets"]}
        if set(assets) - names:
            raise ValueError("Unexpected assets on the tag release")
        return release, assets

    release, assets = inspect()
    if not release["draft"]:
        # A re-run can rebuild ZIP metadata differently. Never mutate a public
        # release; the marker identifies its commit and the core ZIP is reproducible.
        core = f"canvas-{version}.zip"
        if (set(assets) != names or not matches(assets[core], hashes[core])
                or any(a["state"] != "uploaded" or not a.get("digest") for a in assets.values())):
            raise ValueError("Existing public release failed verification; nothing was changed")
        print("Already published:", release["html_url"])
        return
    for name in sorted(names):
        release, assets = inspect()
        if not release["draft"]:
            raise ValueError("Draft changed during publication")
        if name in assets and matches(assets[name], hashes[name]):
            continue
        args = ["gh", "release", "upload", tag, str(directory / name), "--repo", repo]
        if name in assets:
            args.append("--clobber")  # Replace only an asset in our own unpublished draft.
        command(*args)

    release, assets = inspect()
    if not release["draft"] or set(assets) != names or not all(matches(assets[n], h) for n, h in hashes.items()):
        raise ValueError("Draft assets do not match the three tested artifacts")
    if api(root + f"commits/{tag}")["sha"] != sha:
        raise ValueError("The tag moved during publication")
    newer = any(release_version(other) > key for other in all_releases())
    published = api(endpoint, "PATCH", {"draft": False, "make_latest": "false" if newer else "true"})
    if published["draft"]:
        raise RuntimeError("Release is still a draft")
    print("Published:", published["html_url"])


if __name__ == "__main__":
    publish(Path(sys.argv[1]))
