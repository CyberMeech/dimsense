#!/usr/bin/env python3
"""Print download counts for every DimSense release asset.

Uses GitHub's public releases API (no token needed). GitHub increments a
counter each time an asset is actually downloaded, so these numbers reflect
real downloads, not link clicks.

    python scripts/download_stats.py            # all releases
    python scripts/download_stats.py v0.2.0     # one release
"""
import json
import sys
import urllib.request

REPO = "CyberMeech/dimsense"


def fetch_releases():
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/releases?per_page=100",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "dimsense-stats"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def platform_of(name):
    lower = name.lower()
    if lower.endswith((".exe", ".msi")):
        return "windows"
    if lower.endswith((".deb", ".rpm", ".appimage")):
        return "linux"
    return "other"


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    releases = fetch_releases()
    if only:
        releases = [r for r in releases if r["tag_name"] == only]
        if not releases:
            sys.exit(f"no release tagged {only}")

    grand = 0
    by_platform = {}
    for rel in releases:
        print(f"{rel['tag_name']}  (published {rel['published_at'][:10]})")
        total = 0
        for asset in sorted(rel["assets"], key=lambda a: a["name"]):
            n = asset["download_count"]
            plat = platform_of(asset["name"])
            print(f"  {n:>6}  {asset['name']}")
            if plat != "other":  # skip checksum files in totals
                total += n
                by_platform[plat] = by_platform.get(plat, 0) + n
        print(f"  {total:>6}  installer downloads for {rel['tag_name']}\n")
        grand += total

    print(f"Total installer downloads: {grand}")
    for plat, n in sorted(by_platform.items()):
        print(f"  {plat:<8} {n}")


if __name__ == "__main__":
    main()
