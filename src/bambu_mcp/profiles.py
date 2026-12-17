"""Read-only shipped preset discovery; never reads or writes user preset folders."""
from pathlib import Path
import json


class BundledProfiles:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self._records = {}
        for kind in ["machine", "filament", "process"]:
            for path in sorted((self.root / kind).rglob("*.json")):
                if path.is_symlink() or not path.resolve().is_relative_to(self.root): continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8-sig"))
                    if isinstance(data, dict) and isinstance(data.get("name"), str):
                        profile_id = path.relative_to(self.root).as_posix()
                        self._records[profile_id] = {"kind": kind, "data": data}
                except (OSError, ValueError):
                    continue

    def list(self, kind, query="", limit=50):
        if kind not in {"machine", "filament", "process"} or not 1 <= limit <= 100:
            raise ValueError("kind must be machine/filament/process; limit 1..100")
        matches = []
        for profile_id, record in self._records.items():
            data = record["data"]
            if record["kind"] == kind and str(data.get("instantiation", "true")).casefold() != "false" and query.casefold() in data["name"].casefold():
                matches.append({"id": profile_id, "name": data["name"], "inherits": data.get("inherits")})
        return {"profiles": matches[:limit], "total": len(matches), "root": str(self.root),
                "evidence": "shipped_profiles_not_current_selection_or_verified_material_compatibility"}

    def details(self, profile_id):
        if profile_id not in self._records:
            raise ValueError("profile_id must be an exact id from the shipped profile list")
        chain, missing, settings, origins = [], [], {}, {}
        meta = {"name", "inherits", "from", "setting_id", "instantiation", "type"}
        def visit(current, seen):
            if current in seen or len(seen) >= 50: raise ValueError("profile inheritance cycle/depth limit")
            record = self._records[current]
            data = record["data"]
            parent = data.get("inherits")
            if parent:
                matches = [pid for pid, item in self._records.items() if item["kind"] == record["kind"] and item["data"].get("name") == parent]
                if len(matches) == 1:
                    visit(matches[0], seen | {current})
                else:
                    missing.append(str(parent))
            chain.append(current)
            for key, value in data.items():
                if key not in meta:
                    settings[key], origins[key] = value, current
        visit(profile_id, set())
        return {"id": profile_id, "raw": self._records[profile_id]["data"], "chain": chain,
                "resolved_settings": settings, "origins": origins, "unresolved_parents": missing,
                "complete": not missing,
                "evidence": "bundled_inheritance_not_live_project_or_hardware_acceptance",
                "caution": "Compatibility expressions are data, never executed. Project/object/filament overrides and machine conditions still apply."}
