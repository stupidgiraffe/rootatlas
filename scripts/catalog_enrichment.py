"""Magisk Hub discovery, canonical categories and release-date feed views.

Only discovery metadata is imported. Existing ZIP inspection and federation
provenance remain the authority for installable module records.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

try:
    from catalog import GITHUB_REPO, item_id
except ModuleNotFoundError:
    from scripts.catalog import GITHUB_REPO, item_id

HUB_REPO = "Yass5002/magisk-hub"
HUB_LIST = "https://api.github.com/repos/" + HUB_REPO + "/contents/modules?ref=master"
HUB_RAW = "https://raw.githubusercontent.com/" + HUB_REPO + "/master/modules/"
HUB_CATEGORIES = {
    "root-management": "Frameworks & Metamodules",
    "performance-kernel": "Performance & Gaming",
    "system-environment": "System Utilities",
    "customization-ui": "Customization",
    "development-instrumentation": "Development",
    "system-utilities": "System Utilities",
    "networking-proxies": "Networking & DNS",
    "security-certificates": "Root & Security",
    "xposed-runtime-hooks": "Frameworks & Metamodules",
    "audio-dsp-acoustics": "Audio",
    "system-typography-fonts": "Customization",
    "battery-power-charging": "Battery & Power",
    "boot-animations-ui": "Customization",
}
CATEGORIES = frozenset(HUB_CATEGORIES.values()) | {"Other"}
FRESH_DAYS = 30

# Strict aliases first; generic "tools" is not useful as a category.
ALIASES = {
    "security": "Root & Security", "privacy": "Root & Security",
    "root hiding": "Root & Security", "integrity": "Root & Security",
    "performance": "Performance & Gaming", "gaming": "Performance & Gaming",
    "kernel": "Performance & Gaming", "optimization": "Performance & Gaming",
    "battery": "Battery & Power", "charging": "Battery & Power",
    "power": "Battery & Power", "audio": "Audio", "sound": "Audio",
    "music": "Audio", "font": "Customization", "fonts": "Customization",
    "emoji": "Customization", "themes": "Customization",
    "theme": "Customization", "ui": "Customization",
    "customization": "Customization", "boot animation": "Customization",
    "network": "Networking & DNS", "networking": "Networking & DNS",
    "dns": "Networking & DNS", "vpn": "Networking & DNS",
    "adblock": "Networking & DNS", "ad blocker": "Networking & DNS",
    "development": "Development", "developer": "Development",
    "debugging": "Development", "utilities": "System Utilities",
    "utility": "System Utilities", "system": "System Utilities",
    "system utilities": "System Utilities", "backup": "System Utilities",
    "framework": "Frameworks & Metamodules",
    "frameworks": "Frameworks & Metamodules",
    "metamodule": "Frameworks & Metamodules",
    "metamodules": "Frameworks & Metamodules",
    "zygisk": "Frameworks & Metamodules",
    "xposed": "Frameworks & Metamodules",
    "lsposed": "Frameworks & Metamodules",
    **{c.casefold(): c for c in CATEGORIES},
    **HUB_CATEGORIES,
}
RULES = [
    ("Root & Security", r"\b(?:play integrity|integrity fix|root hid(?:e|ing)|privacy|certificate|keybox|firewall|anti.?tracking|security|permission)\b"),
    ("Battery & Power", r"\b(?:battery|charging|charge limit|power saving|doze|wakelock)\b"),
    ("Audio", r"\b(?:audio|sound|dolby|equaliz(?:er|ation)|viper4android|speaker|microphone|dsp)\b"),
    ("Networking & DNS", r"\b(?:dns|vpn|proxy|adblock|ad block|network|wi.?fi|tethering|hosts file|ipv[46])\b"),
    ("Customization", r"\b(?:font|fonts|emoji|boot animation|theme|wallpaper|status bar|launcher|navigation bar|icon pack|systemui)\b"),
    ("Development", r"\b(?:debugging|adb|frida|instrumentation|logcat|busybox|development|developer|terminal|ssh)\b"),
    ("Frameworks & Metamodules", r"\b(?:metamodule|zygisk|lsposed|xposed|mounting framework|root manager)\b"),
    ("Performance & Gaming", r"\b(?:performance|gaming|fps|thermal|governor|cpu|gpu|overclock|scheduler|kernel tuning)\b"),
    ("System Utilities", r"\b(?:backup|restore|debloat|cleanup|cleaner|call recording|systemless|system utility|storage|file manager|system app)\b"),
]


def hub_entry(record):
    """Validate a catalog candidate, never use its supplied ZIP as authority."""
    if not isinstance(record, dict):
        return None
    repo, name = record.get("repo"), record.get("name")
    if not isinstance(repo, str) or not GITHUB_REPO.fullmatch(repo):
        return None
    if repo.casefold() in {"stupidgiraffe/rootatlas", HUB_REPO.casefold()}:
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    if record.get("softwareType") not in {"flashable-module", "kernel-module"}:
        return None
    compat = record.get("compatibility")
    if not isinstance(compat, list):
        return None
    frameworks = [x for x in ("Magisk", "KernelSU", "APatch") if x in compat]
    rel = record.get("latestRelease")
    if not frameworks or not isinstance(rel, dict):
        return None
    asset = rel.get("assetName")
    if not isinstance(asset, str) or not asset.lower().endswith(".zip"):
        return None
    url = "https://github.com/" + repo
    desc = record.get("description")
    license_name = record.get("license")
    return {
        "id": item_id(url, "magisk-hub:" + name),
        "name": name.strip()[:220],
        "url": url, "repository": repo,
        "description": desc[:1000] if isinstance(desc, str) else "",
        "category": HUB_CATEGORIES.get(record.get("category"), "Other"),
        "provider": "github.com", "frameworks": frameworks,
        "license": license_name if isinstance(license_name, str) else "See upstream",
        "links": [], "kind": "root_module_candidate", "origin": "magisk_hub",
    }


def add_hub(discovery, previous, read_json):
    """A failed or partial catalog read keeps last-good discovery records."""
    cached = [e for e in previous.get("entries", []) if e.get("origin") == "magisk_hub"]
    try:
        directory = read_json(HUB_LIST)
        if not isinstance(directory, list) or not 1 <= len(directory) < 1000:
            raise ValueError("Unexpected Magisk Hub directory")
        names = sorted({
            x["name"] for x in directory if isinstance(x, dict)
            and x.get("type") == "file" and isinstance(x.get("name"), str)
            and re.fullmatch(r"[a-zA-Z0-9_-]+\.json", x["name"])
            and x["name"] != "schema.json"
        })
        if not names:
            raise ValueError("Magisk Hub records missing")
        with ThreadPoolExecutor(max_workers=12) as pool:
            records = list(pool.map(lambda name: read_json(HUB_RAW + name), names))
        entries = [entry for record in records if (entry := hub_entry(record))]
        # Repository aliases may repeat. One source record per repo is enough.
        entries = list({e["repository"].casefold(): e for e in entries}.values())
        if not entries:
            raise ValueError("No qualifying Magisk Hub candidates")
        status = {"status": "loaded", "records": len(records), "candidates": len(entries)}
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
        entries = cached
        status = {"status": "cached" if cached else "unavailable",
                  "records": None, "candidates": len(entries), "error": type(exc).__name__}
    original = discovery["entries"]
    original_repos = {e["repository"].casefold() for e in original if e.get("repository")}
    status["additional_repositories"] = sum(e["repository"].casefold() not in original_repos for e in entries)
    discovery["entries"] = original + entries
    all_entries = discovery["entries"]
    discovery["summary"].update({
        "total_entries": len(all_entries),
        "unique_github_repositories": len({e["repository"].casefold() for e in all_entries if e.get("repository")}),
        "by_kind": dict(sorted(Counter(e["kind"] for e in all_entries).items())),
        "by_provider": dict(sorted(Counter(e["provider"] for e in all_entries).items())),
        "magisk_hub_entries": len(entries),
    })
    return status


def github_key(url):
    if not isinstance(url, str):
        return None
    try:
        p = urlsplit(url)
        path = p.path.strip("/")
        if p.scheme == "https" and p.hostname == "github.com" and not p.query and not p.fragment:
            path = path.removesuffix(".git")
            if GITHUB_REPO.fullmatch(path):
                return path.casefold()
    except ValueError:
        pass
    return None


def canonical_category(value):
    if not isinstance(value, str):
        return None
    return ALIASES.get(value.strip().casefold())


def enrich_categories(modules, discovery):
    hub, original = {}, {}
    for entry in discovery.get("entries", []):
        repo = entry.get("repository", "").casefold()
        category = canonical_category(entry.get("category"))
        if repo and category and category != "Other":
            (hub if entry.get("origin") == "magisk_hub" else original).setdefault(repo, category)
    for module in modules:
        known = {c for label in module.get("categories") or []
                 if (c := canonical_category(label)) and c != "Other"}
        repo = github_key(module.get("track", {}).get("source")) or github_key(module.get("homepage"))
        if repo in hub:
            known.add(hub[repo])
        if not known and repo in original:
            known.add(original[repo])
        if not known:
            blob = " ".join(str(module.get(k) or "") for k in ("id", "name", "description"))
            known = {category for category, pattern in RULES if re.search(pattern, blob, re.I)}
        # Unclassified is honest; don't pretend generic modules are utilities.
        module["categories"] = sorted(known or {"Other"})
    return dict(sorted(Counter(c for m in modules for c in m["categories"]).items()))


def release_timestamp(date):
    """Unknown or malformed timestamps are not today's date."""
    if not isinstance(date, str) or not date:
        return 0
    try:
        dt = datetime.fromisoformat(date.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return 0
        return max(0, int(dt.astimezone(timezone.utc).timestamp()))
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def recent(timestamp, now):
    return (type(timestamp) in (int, float) and math.isfinite(timestamp)
            and now - FRESH_DAYS * 86400 <= timestamp <= now and timestamp > 0)


def module_date(module):
    versions = module.get("versions") or []
    stamp = versions[0].get("timestamp", 0) if versions else 0
    return stamp if type(stamp) in (int, float) and math.isfinite(stamp) else 0


def ksu_dates(ksu, mmrl, state, fetch_release):
    """Resolve timestamps without adding undocumented fields to KSU JSON."""
    dates = {}
    # For non-catalog KSU entries, only trust an MMRL release from the exact repo.
    for module in mmrl:
        ver = (module.get("versions") or [{}])[0]
        url = ver.get("zipUrl", "")
        repo = github_key(module.get("track", {}).get("source")) or github_key(module.get("homepage"))
        if repo and isinstance(url, str) and url.casefold().startswith(
                "https://github.com/" + repo + "/releases/download/"):
            dates[repo] = max(dates.get(repo, 0), module_date(module))
    unresolved = []
    for item in ksu:
        repo = github_key(item["repoUrl"])
        if not repo:
            continue
        entry = state.get(repo, {})
        stamp = entry.get("timestamp", 0)
        if entry.get("valid") and type(stamp) in (int, float) and math.isfinite(stamp) and stamp > 0:
            dates[repo] = stamp
        elif not dates.get(repo):
            unresolved.append(repo)

    def get_date(repo):
        try:
            rel = fetch_release(repo)
            return repo, release_timestamp(rel.get("published_at") or rel.get("created_at")) if isinstance(rel, dict) else 0
        except (OSError, ValueError, RuntimeError, TypeError):
            return repo, 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        dates.update(pool.map(get_date, unresolved))
    return {item["repoUrl"]: dates.get(github_key(item["repoUrl"]), 0) for item in ksu}


def fresh_views(mmrl, ksu, dates, now):
    fresh_mmrl = sorted((m for m in mmrl if recent(module_date(m), now)),
                        key=lambda m: (-module_date(m), m["name"].casefold(), m["id"]))
    fresh_ksu = sorted((m for m in ksu if recent(dates.get(m["repoUrl"]), now)),
                       key=lambda m: (-dates[m["repoUrl"]], m["name"].casefold(), m["repoUrl"]))
    return fresh_mmrl, fresh_ksu
