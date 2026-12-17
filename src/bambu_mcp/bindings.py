"""Conservative, read-only proposals for visible native parameter fields."""
import re


def normalize(label):
    return re.sub(r"[\s:：&]", "", label).casefold()


def locate_controls(elements, labels):
    aliases = {normalize(label) for label in labels if label.strip()}
    available = [e for e in elements if e.get("visible", True) and e.get("enabled")
                 and e.get('in_viewport',True) and e.get('center_in_viewport',True)]
    candidates = {}
    for label in available:
        if label["type"] in {"Edit", "Password"} or normalize(label.get("name", "")) not in aliases:
            continue
        if label["type"] == "CheckBox":
            fields = [label]
        else:
            fields = []
            ll, lt, lr, lb = label["rect"]
            for field in available:
                if field["type"] not in {"Edit", "ComboBox", "CheckBox"}: continue
                if field.get("parent_hwnd") != label.get("parent_hwnd"): continue
                fl, ft, fr, fb = field["rect"]
                overlap = min(lb, fb) - max(lt, ft)
                if overlap > 0 and overlap >= min(lb-lt, fb-ft) * 0.5 and 0 <= fl-lr <= 500:
                    fields.append(field)
            # Two fields on the same label row (e.g. min/max) are deliberately ambiguous.
        for field in fields:
            candidates[field["id"]] = {"element_id": field["id"], "type": field["type"],
                "label_element_id": label["id"], "read_value": field.get("value"),
                "evidence": "exact_label_same_parent_row_not_semantic_scope_acceptance"}
    return {"status": "unique" if len(candidates) == 1 else "ambiguous" if candidates else "not_found",
            "candidates": list(candidates.values()), "scope_verified": False,
            "next_step": "Inspect the page/scope/image. Only use element_id from this observation; never auto-choose ambiguous matches."}
