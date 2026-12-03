import unittest
from scripts.catalog_enrichment import (
    add_hub, hub_entry, enrich_categories, fresh_views, ksu_dates,
    release_timestamp, FRESH_DAYS,
)


def hub_record(**overrides):
    return {
        "repo": "author/module", "name": "Battery module",
        "softwareType": "flashable-module", "compatibility": ["Magisk"],
        "category": "battery-power-charging",
        "description": "Charge control", "latestRelease": {"assetName": "module.zip"},
        **overrides,
    }


class CatalogEnrichmentTests(unittest.TestCase):
    def test_hub_only_root_zip_candidates(self):
        self.assertEqual(hub_entry(hub_record())["category"], "Battery & Power")
        self.assertIsNone(hub_entry(hub_record(softwareType="xposed-module")))
        self.assertIsNone(hub_entry(hub_record(softwareType="standalone-app")))
        self.assertIsNone(hub_entry(hub_record(latestRelease={"assetName": "app.apk"})))
        self.assertIsNone(hub_entry(hub_record(repo="https://malformed.invalid")))
        self.assertIsNone(hub_entry(hub_record(compatibility=["LSPosed"])))

    def test_hub_cache_preserves_original_entries(self):
        original = {"id": "base", "repository": "author/base", "kind": "tracked_project",
                    "provider": "github.com"}
        catalog = {"entries": [original], "summary": {}}
        def read(url):
            if "api.github.com" in url:
                return [{"name": "module.json", "type": "file"},
                        {"name": "schema.json", "type": "file"}]
            return hub_record()
        report = add_hub(catalog, {}, read)
        self.assertEqual(report["additional_repositories"], 1)
        self.assertEqual(len(catalog["entries"]), 2)
        self.assertEqual(catalog["entries"][0], original)
        next_catalog = {"entries": [original], "summary": {}}
        def fail(url):
            raise OSError("offline")
        report = add_hub(next_catalog, catalog, fail)
        self.assertEqual(report["status"], "cached")
        self.assertEqual(next_catalog["entries"], catalog["entries"])

    def test_categories_and_other(self):
        mods = [{"name": "Unknown", "id": "unknown"},
                {"name": "DNS proxy", "id": "dns"},
                {"name": "Battery", "id": "b", "categories": ["Charging", "battery"]},
                {"name": "Another", "id": "h", "homepage": "https://github.com/author/module"}]
        enrich_categories(mods, {"entries": [hub_entry(hub_record())]})
        self.assertEqual([m["categories"] for m in mods],
                         [["Other"], ["Networking & DNS"], ["Battery & Power"], ["Battery & Power"]])

    def test_fresh_is_sorted_subset_and_unknown_excluded(self):
        now = 1796290000
        mmrl = [
            {"id": "old", "name": "Old", "versions": [{"timestamp": now - FRESH_DAYS*86400 - 1}]},
            {"id": "new", "name": "New", "versions": [{"timestamp": now - 1}]},
            {"id": "recent", "name": "Recent", "versions": [{"timestamp": now - 30}]},
            {"id": "future", "name": "Future", "versions": [{"timestamp": now + 1}]},
            {"id": "unknown", "name": "Unknown", "versions": [{"timestamp": 0}]},
        ]
        ksu = [{"name": "A", "repoUrl": "https://github.com/a/b"},
               {"name": "B", "repoUrl": "https://github.com/a/c"}]
        dates = {ksu[0]["repoUrl"]: now-1, ksu[1]["repoUrl"]: 0}
        m, k = fresh_views(mmrl, ksu, dates, now)
        self.assertEqual([x["id"] for x in m], ["new", "recent"])
        self.assertEqual(k, [ksu[0]])
        self.assertEqual(release_timestamp("invalid"), 0)
        self.assertEqual(release_timestamp("2026-12-03T00:00:00Z"), 1796256000)

    def test_ksu_release_resolution(self):
        ksu = [{"name": "A", "repoUrl": "https://github.com/a/b"},
               {"name": "C", "repoUrl": "https://github.com/a/c"}]
        state = {"a/b": {"valid": True, "timestamp": 1000}}
        dates = ksu_dates(ksu, [], state, lambda repo: {"published_at": "2026-12-03T00:00:00Z"})
        self.assertEqual(dates[ksu[0]["repoUrl"]], 1000)
        self.assertEqual(dates[ksu[1]["repoUrl"]], 1796256000)


if __name__ == "__main__":
    unittest.main()
