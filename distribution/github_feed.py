"""Read official assets from a public GitHub Release without account credentials."""
import http.client
import json
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from canvas_update import MAX_PACKAGE, version_key


def validate_repo(value):
    if not isinstance(value, str):
        raise ValueError("需要 GitHub 仓库名 OWNER/REPO")
    parts = value.split("/")
    if (len(parts) != 2 or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", parts[0])
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", parts[1]) or parts[1] in (".", "..")):
        raise ValueError("需要 GitHub 仓库名 OWNER/REPO")
    return value


def asset_url(repo, version):
    version_key(version)
    return f"https://github.com/{validate_repo(repo)}/releases/download/v{version}/canvas-{version}.zip"


class ReleaseRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        previous = urlsplit(req.full_url)
        target = urlsplit(newurl)
        asset_hosts = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
        # A renamed repo, a redirect from the API, or a different publisher
        # must not silently change the executable code this install trusts.
        if (previous.netloc not in ({"github.com"} | asset_hosts)
                or target.scheme != "https" or target.netloc not in asset_hosts):
            raise ValueError("GitHub 发布下载重定向到了未授权地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, limit, accept):
    request = Request(url, headers={"Accept": accept, "User-Agent": "Juu-Studio-Canvas-Updater/1.2"})
    try:
        with build_opener(ReleaseRedirects()).open(request, timeout=5) as response:
            if response.status != 200:
                raise ValueError("GitHub 发布资源暂时不可用")
            data = response.read(limit + 1)
    except http.client.HTTPException as error:
        raise ValueError("GitHub 发布下载中断") from error
    if len(data) > limit:
        raise ValueError("GitHub 发布资源超过大小限制")
    return data


def latest(repo):
    repo = validate_repo(repo)
    raw = download(f"https://api.github.com/repos/{repo}/releases/latest", 256 * 1024,
                   "application/vnd.github+json")
    release = json.loads(raw)
    if (not isinstance(release, dict) or release.get("draft") is not False
            or release.get("prerelease") is not False):
        raise ValueError("需要 GitHub 正式发布版本")
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("GitHub Release 标签应为 vX.Y.Z")
    version = tag[1:]
    expected = asset_url(repo, version)
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("发布中没有更新包")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == f"canvas-{version}.zip"]
    if len(matches) != 1:
        raise ValueError("发布中需要一个与版本相符的更新包")
    asset = matches[0]
    checksum = asset.get("digest")
    if (asset.get("state") != "uploaded" or asset.get("browser_download_url") != expected
            or type(asset.get("size")) is not int or not 0 < asset["size"] <= MAX_PACKAGE
            or not isinstance(checksum, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", checksum)):
        raise ValueError("GitHub 更新包的来源、大小或摘要无效")
    return {"format": 1, "version": version, "sha256": checksum[7:]}


def package(repo, version, limit):
    return download(asset_url(repo, version), limit, "application/octet-stream")
