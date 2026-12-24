import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse
import urllib.request

SOURCE_PATH = Path("source.json")
HASH_DIR = Path(".hashes")
CHANGED_OUT = Path("changed.txt")
ASSETS_DIR = Path("release_assets")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/vnd.github+json,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

APPS = [
    {
        "key": "movieboxpro",
        "mode": "url",
        "url": "https://movieboxpro.app/ipa",
        "asset_name": "MovieBoxPro.ipa",
    },
    {
        "key": "eeveespotify",
        "mode": "github_release",
        "gh_repo": "NotDarkn/EeveePrebuilt",
        "asset_name": "EeveeSpotify.ipa",
        "prefer_regex": r"unpatched|ipa",
    },
    {
        "key": "nuvio",
        "mode": "github_release",
        "gh_repo": "luqmanfadlli/NuvioMobile-Enhanced",
        "asset_name": "NuvioEnhanced.ipa",
        "prefer_regex": r"enhanced|ipa",
    },
]


def http_get_bytes(url: str, referer: str | None = None) -> tuple[str, str, bytes]:
    headers = dict(HEADERS)
    if referer:
        headers["Referer"] = referer
    token = os.environ.get("GITHUB_TOKEN")
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=180) as resp:
        final_url = resp.geturl()
        content_type = (resp.headers.get("Content-Type") or "").lower()
        data = resp.read()
        return final_url, content_type, data


def find_ipa_url(html: str, base_url: str) -> str:
    ipa_matches = re.findall(
        r"""https?://[^\s"'<>()\\]+\.ipa(?:\?[^\s"'<>()\\]*)?""",
        html,
        re.I,
    )
    if ipa_matches:
        return ipa_matches[0]

    rel_matches = re.findall(
        r"""(?:href|data-url|data-href)=["']([^"']*\.ipa(?:\?[^"']*)?)["']""",
        html,
        re.I,
    )
    if rel_matches:
        return urljoin(base_url, rel_matches[0])

    raise RuntimeError(f"No IPA URL found in {len(html)} chars of HTML.")


def resolve_github_release(gh_repo: str, prefer_regex: str) -> tuple[str, str]:
    api_url = f"https://api.github.com/repos/{gh_repo}/releases?per_page=10"
    _, _, raw = http_get_bytes(api_url)
    releases = json.loads(raw.decode("utf-8"))
    if not releases:
        raise RuntimeError(f"No GitHub releases found for {gh_repo}")

    release = releases[0]
    tag = release.get("tag_name") or "latest"
    assets = release.get("assets") or []
    ipa_assets = [
        a for a in assets if (a.get("name") or "").lower().endswith(".ipa")
    ]
    if not ipa_assets:
        raise RuntimeError(f"Latest release ({tag}) of {gh_repo} has no .ipa asset.")

    preferred = [
        a for a in ipa_assets if re.search(prefer_regex, a.get("name") or "", re.I)
    ]
    chosen = preferred[0] if preferred else ipa_assets[0]
    return tag, chosen["browser_download_url"]


def fetch_app_ipa(cfg: dict) -> tuple[bytes, str]:
    if cfg["mode"] == "github_release":
        tag, ipa_url = resolve_github_release(cfg["gh_repo"], cfg["prefer_regex"])
        print(f"[{cfg['key']}] Release {tag} -> {ipa_url}")
        _, _, data = http_get_bytes(ipa_url)
        version_match = re.search(r"v?(\d+\.\d+(?:\.\d+)?(?:[-._a-zA-Z0-9]+)?)", tag)
        version = version_match.group(1) if version_match else tag
        return data, version

    final_url, content_type, data = http_get_bytes(cfg["url"])
    path = urlparse(final_url).path.lower()
    is_ipa = (
        path.endswith(".ipa")
        or "application/octet-stream" in content_type
        or data[:2] == b"PK"
    )
    if is_ipa:
        ipa_url = final_url
    else:
        ipa_url = find_ipa_url(data.decode("utf-8", errors="ignore"), final_url)
        _, _, data = http_get_bytes(ipa_url, referer=cfg["url"])

    print(f"[{cfg['key']}] URL -> {ipa_url} ({len(data)} bytes)")
    version_match = re.search(r"(\d+\.\d+(?:\.\d+)?)", ipa_url)
    version = (
        version_match.group(1)
        if version_match
        else datetime.now(timezone.utc).strftime("%Y.%m.%d")
    )
    return data, version


def main() -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ.get("RELEASE_TAG", "latest")

    HASH_DIR.mkdir(exist_ok=True)
    ASSETS_DIR.mkdir(exist_ok=True)

    data = json.loads(SOURCE_PATH.read_text(encoding="utf-8"))
    apps_list = data["apps"]
    any_changed = False

    for idx, cfg in enumerate(APPS):
        ipa_bytes, version = fetch_app_ipa(cfg)
        sha256 = hashlib.sha256(ipa_bytes).hexdigest()
        hash_file = HASH_DIR / f"{cfg['key']}.sha256"
        prev_sha = hash_file.read_text(encoding="utf-8").strip() if hash_file.exists() else ""

        out_path = ASSETS_DIR / cfg["asset_name"]
        out_path.write_bytes(ipa_bytes)

        app_entry = apps_list[idx]
        versions = app_entry.setdefault("versions", [])
        if not versions:
            versions.append({})
        latest = versions[0]

        needs_metadata_fill = (
            latest.get("version") in (None, "", "0.0.0")
            or not latest.get("size")
        )

        if sha256 == prev_sha and not needs_metadata_fill:
            print(f"[{cfg['key']}] Unchanged ({sha256[:12]}...)")
            continue

        any_changed = True
        hash_file.write_text(sha256, encoding="utf-8")

        latest["version"] = version
        latest["date"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        latest["size"] = len(ipa_bytes)
        latest["downloadURL"] = (
            f"https://github.com/{repo}/releases/download/{tag}/{cfg['asset_name']}"
        )
        print(f"[{cfg['key']}] Updated to {version} ({len(ipa_bytes)} bytes)")

    CHANGED_OUT.write_text("true" if any_changed else "false", encoding="utf-8")
    if any_changed:
        SOURCE_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
