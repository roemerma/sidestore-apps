import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin
import urllib.request

PAGE_URL = "https://movieboxpro.app/ipa"
SOURCE_PATH = Path("source.json")
IPA_OUT = Path("MovieBoxPro.ipa")
HASH_OUT = Path(".last_ipa_sha256")


def fetch_html(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def find_ipa_url(html: str, base_url: str) -> str:
    matches = re.findall(r"""href=["']([^"']*\.ipa(?:\?[^"']*)?)["']""", html, re.I)
    if not matches:
        raise RuntimeError("No .ipa link found on page (site may require JS/auth or changed layout).")
    return urljoin(base_url, matches[0])


def download_ipa(url: str, dest: Path) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            h.update(chunk)
            out.write(chunk)
    return h.hexdigest()


def main() -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ.get("RELEASE_TAG", "latest")

    html = fetch_html(PAGE_URL)
    ipa_url = find_ipa_url(html, PAGE_URL)
    sha256 = download_ipa(ipa_url, IPA_OUT)

    prev_sha = HASH_OUT.read_text().strip() if HASH_OUT.exists() else ""
    if sha256 == prev_sha:
        print("IPA unchanged; skipping release.")
        Path("changed.txt").write_text("false")
        return

    HASH_OUT.write_text(sha256)
    Path("changed.txt").write_text("true")

    version_match = re.search(r"(\d+\.\d+(?:\.\d+)?)", ipa_url)
    version = version_match.group(1) if version_match else datetime.now(timezone.utc).strftime("%Y.%m.%d")

    data = json.loads(SOURCE_PATH.read_text())
    app = data["apps"][0]
    app["version"] = version
    app["versionDate"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    app["size"] = IPA_OUT.stat().st_size
    app["downloadURL"] = f"https://github.com/{repo}/releases/download/{tag}/MovieBoxPro.ipa"

    SOURCE_PATH.write_text(json.dumps(data, indent=2) + "\n")
    print(f"Updated source.json to version {version} ({sha256[:12]}...)")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

