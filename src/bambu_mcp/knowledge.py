"""Read-only adapter for the existing project knowledge."""
import json
from pathlib import Path
from .library import LocalLibrary


class Knowledge:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.library = LocalLibrary(root)

    def _index(self):
        path = self.root / "parameter-index.json"
        if not path.is_file():
            candidates = [p for p in self.root.glob("20??-??-??/parameter-index.json") if self.library.safe(p)]
            if len(candidates) != 1:
                raise ValueError("parameter index missing or ambiguous; pass an explicit dated knowledge directory")
            path = candidates[0]
        if not self.library.safe(path): raise ValueError("parameter index must remain inside the safe library")
        return json.loads(self.library.read_bytes(path).decode("utf-8-sig"))

    def parameter_map(self):
        return {p["key"]: p for p in self._index()["parameters"]}

    def catalog(self, category="", offset=0, limit=100):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("offset >= 0; limit 1..100")
        index = self._index()
        rows = []
        for item in index["parameters"]:
            definitions = item.get("definitions", [])
            if category and not any(category.casefold() in d.get("category", "").casefold() for d in definitions): continue
            rows.append({"key": item["key"], "classification": item.get("classification"),
                         "definitions": definitions, "mentioned_in_Tab_cpp": item.get("mentioned_in_Tab_cpp")})
        return {"parameters": rows[offset:offset+limit], "total": len(rows),
                "next_offset": offset+limit if offset+limit < len(rows) else None,
                "evidence": "offline_union_includes_historical_metadata_and_conditional_keys_not_ui_coverage"}

    @staticmethod
    def _limit(limit):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        return limit

    def parameters(self, query, limit=12):
        limit = self._limit(limit)
        if not query.strip():
            raise ValueError("query must not be empty")
        data = self._index()
        q = query.strip().casefold()
        matches = []
        for item in data["parameters"]:
            labels = [d.get("label_zh", "") + " " + d.get("label_en", "") for d in item.get("definitions", [])]
            if q in " ".join([item["key"], *labels]).casefold():
                matches.append({"key": item["key"], "labels": labels,
                                "classification": item.get("classification", "unknown")})
        matches.sort(key=lambda x: (x["key"].casefold() != q, x["key"]))
        return {"matches": matches[:limit], "total": len(matches),
                "version": data["summary"].get("installed_version"),
                "evidence": "offline_index_not_live_effective_settings"}

    def parameter(self, key):
        data = self._index()
        for item in data["parameters"]:
            if item["key"] == key:
                return {"parameter": item, "summary": data["summary"],
                        "evidence": "offline_index_not_live_effective_settings",
                        "caution": "Schema bounds are not recommendations. Raw presets are inheritance deltas; confirm active machine and overrides."}
        raise ValueError("unknown parameter key")

    def overview(self):
        return self.library.overview()

    def records(self, kind, query="", limit=12, details=False):
        return self.library.records(kind, query, limit, details)

    def notes(self, query="", limit=12, offset=0):
        return self.library.notes(query, limit, offset)

    def read_note(self, name, start_line=1, line_count=200):
        return self.library.read_note(name, start_line, line_count)
