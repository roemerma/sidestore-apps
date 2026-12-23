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
CHANGED_OUT = Path("changed.txt")


def fetch_html(url: str) -> tuple[str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()
        body = resp.read().decode("utf-8", errors="ignore")
        print(f"Fetched {url} -> {final_url} (HTTP {resp.status}, {len(body)} bytes)")
        print("Snippet:", body[:400].replace("\n", " "))
        return body, final_url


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

    endpoint_matches = re.findall(
        r"""https?://[^\s"'<>()\\]*(?:download|ipa)[^\s"'<>()\\]*""",
        html,
        re.I,
    )
    if endpoint_matches:
        return endpoint_matches[0]

    raise RuntimeError(f"No IPA URL found in {len(html)} chars of HTML.")


def download_ipa(url: str, dest: Path) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": PAGE_URL,
        },
    )
    digest = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            digest.update(chunk)
            out.write(chunk)
    return digest.hexdigest()


def main() -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ.get("RELEASE_TAG", "latest")

    html, final_url = fetch_html(PAGE_URL)
    ipa_url = find_ipa_url(html, final_url)
    print("Using download URL:", ipa_url)

    sha256 = download_ipa(ipa_url, IPA_OUT)

    prev_sha = HASH_OUT.read_text(encoding="utf-8").strip() if HASH_OUT.exists() else ""
    if sha256 == prev_sha:
        print("IPA unchanged; skipping release.")
        CHANGED_OUT.write_text("false", encoding="utf-8")
        return

    HASH_OUT.write_text(sha256, encoding="utf-8")
    CHANGED_OUT.write_text("true", encoding="utf-8")

    version_match = re.search(r"(\d+\.\d+(?:\.\d+)?)", ipa_url)
    version = (
        version_match.group(1)
        if version_match
        else datetime.now(timezone.utc).strftime("%Y.%m.%d")
    )

    data = json.loads(SOURCE_PATH.read_text(encoding="utf-8"))
    app = data["apps"][0]
    versions = app.setdefault("versions", [])
    if not versions:
        versions.append({})

    latest = versions[0]
    latest["version"] = version
    latest["date"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    latest["size"] = IPA_OUT.stat().st_size
    latest["downloadURL"] = (
        f"https://github.com/{repo}/releases/download/{tag}/MovieBoxPro.ipa"
    )

    SOURCE_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Updated source.json to version {version} ({sha256[:12]}...)")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
