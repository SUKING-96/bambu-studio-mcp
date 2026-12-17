"""Versioned source routes and scope/schema facts; not runtime UI bindings."""
from importlib.resources import files
import json
import re

VERSIONS = {"02.08.04.57": "parameter-routes.json",
            "02.09.02.65": "parameter-routes-2.9.json"}


def strip_comments(text):
    pattern = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/')
    return pattern.sub(lambda m: ''.join('\n' if c == '\n' else ' ' for c in m[0])
                       if m[0].startswith(('//', '/*')) else m[0], text)


def strip_disabled(text):
    frames, enabled, output = [], True, []
    for line in text.splitlines(keepends=True):
        match = re.match(r"\s*#\s*(if|ifdef|ifndef|else|elif|endif)\b(.*)", line)
        if match:
            command, expression = match[1], match[2].strip()
            if command in {"if", "ifdef", "ifndef"}:
                known = bool(int(expression)) if command == "if" and expression in {"0", "1"} else None
                frames.append([enabled, known])
                enabled = enabled and known is not False
            elif command in {"else", "elif"} and frames:
                parent, known = frames[-1]
                if command == "else": known = not known if known is not None else None
                elif known is True: known = False
                elif expression in {"0", "1"}: known = bool(int(expression))
                else: known = None
                frames[-1][1] = known
                enabled = parent and known is not False
            elif command == "endif" and frames:
                enabled = frames.pop()[0]
            output.append('\n' if line.endswith('\n') else '')
        else:
            output.append(line if enabled else ''.join('\n' if c == '\n' else ' ' for c in line))
    return ''.join(output)


def build_routes(tab_source, config_source, header_source, *, version="02.08.04.57"):
    if version not in VERSIONS:
        raise ValueError("unsupported source route version")
    tab, config, header = [strip_disabled(strip_comments(s)) for s in [tab_source, config_source, header_source]]
    parameters, pages = {}, {}
    section = page = group = function = None
    for line_number, line in enumerate(tab.splitlines(), 1):
        method = re.search(r"^\s*(?:[\w:<>*&]+\s+)+(Tab\w*)::(\w+)\s*\(", line)
        if method:
            cls, function = method.groups()
            section = ("printer" if cls == "TabPrinter" else "process" if cls.startswith("TabPrint") else "filament" if cls == "TabFilament" else None)
            page = group = None
        if not section: continue
        title = re.search(r'add_options_page\(\s*L\("([^"\n]+)"\)', line)
        if title:
            page, group = title[1], None
            pages.setdefault((section, page), {"section": section, "page": page, "source_lines": [], "parameters": []})["source_lines"].append(line_number)
        grouping = re.search(r'new_optgroup\(\s*L\("([^"\n]+)"\)', line)
        if grouping: group = grouping[1]
        selectors = r'(append_single_option_line|get_option)\(\s*"([a-zA-Z_][a-zA-Z0-9_]*)"'
        if version == "02.09.02.65":
            selectors += r'|(append_nozzle_scaled_option)\(\s*optgroup,\s*"([a-zA-Z_][a-zA-Z0-9_]*)"'
        for match in re.finditer(selectors, line):
            kind, key = [part for part in match.groups() if part is not None]
            row = parameters.setdefault(key, {"routes": []})
            row["routes"].append({"section": section, "page": page, "group": group, "line": line_number,
                "function": function, "construction": kind, "conditional_visibility_resolved": False})
            if page: pages[(section, page)]["parameters"].append(key)
    additions = list(re.finditer(r'(?:def\s*=\s*)?(?:this->)?add\(\s*"([a-zA-Z_][a-zA-Z0-9_]*)"\s*,\s*(co\w+)\s*\)', config))
    for i, match in enumerate(additions):
        key, config_type = match.groups()
        body = config[match.end():additions[i+1].start() if i+1 < len(additions) else len(config)]
        row = parameters.setdefault(key, {"routes": []})
        row["config_type"] = config_type
        row["definition_line"] = config.count('\n', 0, match.start()) + 1
        enum_values = re.findall(r'def->enum_values\.(?:push_back|emplace_back)\(\s*"([^"\n]*)"\s*\)', body)
        for values in re.finditer(r'def->enum_values\s*=\s*\{([^}]*)\}', body):
            enum_values.extend(re.findall(r'"([^"\n]*)"', values[1]))
        if enum_values: row["enum_values"] = list(dict.fromkeys(enum_values))
        mode = re.search(r'def->mode\s*=\s*(com\w+)', body)
        if mode: row["source_mode"] = mode[1]
        bounds = {}
        for side, value in re.findall(r'def->(min|max)\s*=\s*(-?\d+(?:\.\d+)?)\s*;', body): bounds[side] = float(value)
        if bounds: row["bounds"] = bounds
    classes = {}
    for cls in ["PrintObjectConfig", "PrintRegionConfig"]:
        match = re.search(r'PRINT_CONFIG_CLASS_DEFINE\(\s*'+cls+r'\s*,(.*?)^\)', header, re.S | re.M)
        if not match: raise ValueError("source scope class not found: " + cls)
        classes[cls] = set(re.findall(r'\(\(\s*[^,\n]+,\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\)\)', match[1]))
    object_keys, region_keys = classes["PrintObjectConfig"], classes["PrintRegionConfig"]
    return {"target_version": version, "parameters": parameters,
            "pages": list(pages.values()),
            "scopes": {"object": sorted(object_keys | region_keys), "part": sorted(region_keys),
                       "modifier": sorted(region_keys), "height_range": sorted(region_keys | {"layer_height"})},
            "limitations": ["literal source construction only; dynamic pages/loops may remain unrouted",
                "unknown preprocessor conditions retained as alternatives; not a compiled UI",
                "routes do not locate, activate or verify current UI fields", "schema bounds are not material recommendations"]}


class SourceRoutes:
    def __init__(self, data=None, *, version="02.08.04.57"):
        if not isinstance(version, str) or version not in VERSIONS:
            raise ValueError("unsupported source route version")
        if data is not None:
            self.data = data
            return
        path = files("bambu_mcp").joinpath("resources/" + VERSIONS[version])
        self.data = json.loads(path.read_text(encoding="utf8"))
        if self.data.get("target_version") != version:
            raise ValueError("mismatched source route version")

    def parameter(self, key):
        if key not in self.data["parameters"]: raise ValueError("parameter not present in versioned source schema")
        return {"key": key, **self.data["parameters"][key], "scopes": [s for s, keys in self.data["scopes"].items() if key in keys],
                "target_version": self.data["target_version"], "evidence": "fixed_source_schema_and_routes_not_live_UI_acceptance",
                "source": self.data.get("source", {})}

    def pages(self, section=""):
        return {"pages": [p for p in self.data["pages"] if not section or p["section"] == section],
                "target_version": self.data["target_version"], "limitations": self.data["limitations"],
                "source": self.data.get("source", {})}
