"""Bounded, read-only access to the project's dated public research corpus."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

DATED = re.compile(r"20\d{2}-\d{2}-\d{2}(?:-[a-z0-9-]+)?$")
MAX_DOCUMENT = 1024 * 1024
EVIDENCE = "dated_local_research_and_recorded_observations_not_current_hardware_validation"


def terms(query):
    if not isinstance(query, str) or len(query) > 500:
        raise ValueError("query must be a string of at most 500 characters")
    return list(dict.fromkeys(t.casefold() for t in re.split(r"[\s,，;；]+", query.strip()) if t))


def is_correction(name):
    stem = Path(name).stem.casefold()
    return any(word in stem for word in ["correction", "更正", "纠错"]) or bool(re.search(r"(^|[-_])review($|[-_])", stem))


class LocalLibrary:
    def __init__(self, root):
        supplied = Path(root).absolute()
        if supplied.is_symlink() or supplied.is_junction():
            raise ValueError("knowledge root must not be a filesystem link")
        root = supplied.resolve()
        # A legacy CLI uses the first research date. Preserve it while adding
        # the explicitly named project library's later mainline collections.
        self.root = root.parent if DATED.fullmatch(root.name) and root.parent.name == "bambu-studio" else root
        self.index_root = root

    def safe(self, path):
        try:
            relative = path.relative_to(self.root)
            current = self.root
            if current.is_symlink() or current.is_junction(): return False
            for part in relative.parts:
                current /= part
                if current.is_symlink() or current.is_junction(): return False
            return path.resolve().is_relative_to(self.root) and path.is_file()
        except (OSError, ValueError):
            return False

    def paths(self):
        found = list(self.root.glob("*.md"))
        for folder in sorted(self.root.iterdir()):
            if (DATED.fullmatch(folder.name) or folder.name == "official-watch") and folder.is_dir():
                if folder.is_symlink() or folder.is_junction(): continue
                found.extend(folder.glob("*.md"))
                review = folder / "sources" / "review"
                if not any(p.is_symlink() or p.is_junction() for p in [folder / "sources", review]):
                    found.extend(review.glob("*.md"))
        result = {p.relative_to(self.root).as_posix(): p for p in found if self.safe(p)}
        if len(result) > 1000: raise ValueError("public research library exceeds 1000 documents")
        return dict(sorted(result.items()))

    def read_bytes(self, path):
        if not self.safe(path) or path.stat().st_size > MAX_DOCUMENT:
            raise ValueError("document is outside the safe library or exceeds 1 MiB")
        raw = path.read_bytes()
        if len(raw) > MAX_DOCUMENT or not self.safe(path):
            raise ValueError("document changed while reading")
        return raw

    def corrections(self, paths=None):
        return [name for name in (paths if paths is not None else self.paths()) if is_correction(name)]

    def overview(self):
        paths = self.paths()
        topics = Counter(name.split("/", 1)[0] if "/" in name else "library_entrypoints_and_experience" for name in paths)
        return {"root": str(self.root), "note_count": len(paths), "topics": dict(topics),
                "corrections": self.corrections(paths),
                "entrypoints": [name for name in paths if name in {"README.md", "2026-10-19-knowledge-index.md"}],
                "discovery": "root Markdown, dated topic Markdown, and explicit sources/review Markdown; no scripts executed",
                "evidence": EVIDENCE, "current_hardware_verified": False}

    def notes(self, query="", limit=12, offset=0):
        self._page(limit, offset)
        tokens = terms(query)
        paths = self.paths()
        matches, unreadable = [], []
        for name, path in paths.items():
            try:
                raw = self.read_bytes(path)
                text = raw.decode("utf-8-sig")
            except (OSError, ValueError, UnicodeError) as exc:
                unreadable.append({"name": name, "error": str(exc)})
                continue
            searchable = (name + "\n" + text).casefold()
            if tokens and not all(token in searchable for token in tokens): continue
            lines = text.splitlines()
            hits = [(sum(t in line.casefold() for t in tokens), i + 1, line) for i, line in enumerate(lines)
                    if tokens and any(t in line.casefold() for t in tokens)]
            hits.sort(key=lambda h: (-h[0], h[1]))
            title = next((line.lstrip("# ") for line in lines if line.startswith("#")), path.stem)
            correction = is_correction(name)
            heading_score = max([sum(t in line.casefold() for t in tokens) * 40
                                 for line in lines if line.startswith("#")] or [0])
            matches.append({"name": name, "title": title, "is_correction": correction,
                "topic": name.split("/", 1)[0] if "/" in name else "entrypoint",
                "hits": [{"line": n, "text": line[:600]} for _, n, line in hits[:6]],
                "score": (1000 if correction else 0) + heading_score + sum(30 for t in tokens if t in title.casefold()) + (hits[0][0] if hits else 0),
                "sha256": hashlib.sha256(raw).hexdigest()})
        matches.sort(key=lambda m: (-m["score"], m["name"]))
        return {"matches": matches[offset:offset+limit], "total": len(matches),
                "next_offset": offset+limit if offset+limit < len(matches) else None,
                "related_corrections": self.corrections(paths), "unreadable_documents": unreadable,
                "evidence": EVIDENCE}

    def read_note(self, name, start_line=1, line_count=200):
        if type(start_line) is not int or start_line < 1 or type(line_count) is not int or not 1 <= line_count <= 400:
            raise ValueError("start_line >= 1; line_count 1..400")
        paths = self.paths()
        if name not in paths:
            # Legacy callers used bare names. Only a unique discovered basename
            # may resolve; paths/traversal are never interpreted as filesystem IO.
            aliases = [key for key in paths if Path(key).name == name]
            if len(aliases) != 1: raise ValueError("note must be an exact safe name returned by search/overview")
            name = aliases[0]
        raw = self.read_bytes(paths[name])
        lines = raw.decode("utf-8-sig").splitlines()
        selected = lines[start_line-1:start_line-1+line_count]
        text = "\n".join(selected)
        # Keep the old response bound; short pages can include exceptionally long lines.
        return {"name": name, "text": text[:48000], "start_line": start_line,
                "end_line": start_line + len(selected) - 1, "total_lines": len(lines),
                "truncated": start_line > 1 or start_line-1+len(selected) < len(lines) or len(text) > 48000,
                "sha256": hashlib.sha256(raw).hexdigest(), "related_corrections": self.corrections(paths),
                "evidence": EVIDENCE}

    def records(self, kind, query="", limit=12, details=False):
        self._page(limit, 0)
        tokens = terms(query)
        if kind == "material":
            candidates = list(self.root.glob("20*-bambu-filament-encyclopedia/coverage-index.json"))
        elif kind == "machine":
            candidates = list(self.root.glob("20*-ui-study/machine-static-capabilities.json"))
        else: raise ValueError("kind must be material or machine")
        candidates = [p for p in candidates if self.safe(p)]
        if len(candidates) != 1:
            raise ValueError("research record source is missing or ambiguous; inspect the dated library")
        source = candidates[0]
        data = json.loads(self.read_bytes(source).decode("utf-8-sig"))
        rows = [*data.get("entries", []), *data.get("additional_current_products", [])] if kind == "material" else data.get("models", [])
        results = []
        for row in rows:
            label = row.get("canonical_base_name", row.get("name", ""))
            aliases = row.get("aliases", [])
            text = " ".join([label, *aliases]).casefold()
            if tokens and not all(t in text for t in tokens): continue
            if details:
                record = dict(row)
            else:
                fields = ["canonical_base_name", "name", "model_id", "group", "aliases", "cards_anchor", "evidence_status", "primary_sources", "unresolved", "physical_verified", "mandatory_corrections", "default_materials_are_preset_references_not_hardware_permission"]
                record = {k: row[k] for k in fields if k in row}
            if "cards_anchor" in record:
                record["library_card"] = source.parent.relative_to(self.root).as_posix() + "/" + record["cards_anchor"]
            results.append(record)
        results.sort(key=lambda r: (r.get("canonical_base_name", r.get("name", "")).casefold() != query.casefold(), r.get("canonical_base_name", r.get("name", ""))))
        return {"kind": kind, "records": results[:limit], "total": len(results),
                "source_file": source.relative_to(self.root).as_posix(),
                "source_date": data.get("date", data.get("captured_at_utc")),
                "related_corrections": self.corrections(), "current_hardware_verified": False,
                "evidence": "dated_local_research_records_not_live_inventory_or_compatibility_approval"}

    @staticmethod
    def _page(limit, offset):
        if type(limit) is not int or not 1 <= limit <= 50 or type(offset) is not int or offset < 0:
            raise ValueError("limit 1..50; offset >= 0")
