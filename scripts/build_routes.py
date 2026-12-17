"""Generate bundled route facts from the existing fixed-version source snapshots."""
import argparse
import hashlib
import json
from pathlib import Path
from bambu_mcp.routes import build_routes

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", default="02.08.04.57", choices=("02.08.04.57", "02.09.02.65"))
    args = parser.parse_args()
    names = ["Tab.cpp", "PrintConfig.cpp", "PrintConfig.hpp"]
    raw = [(args.source / name).read_bytes() for name in names]
    commit = "f977235e6d736c4c0b650520ac5a5b72cbfe9244"
    digests = {name: hashlib.sha256(value).hexdigest() for name, value in zip(names, raw)}
    if args.version == "02.09.02.65":
        commit = "7aff212e8ab491fb29065973e65de5e5fe0918b8"
        if digests != {
            "Tab.cpp": "b8d91e43de445b42a17e41553aa9d02bfa7652fcd339dfb3a61d326b9a533ec2",
            "PrintConfig.cpp": "fb4bece2f6bc55066054a307743142920dc8191a8ddb3b8a0cbed5ec66eed512",
            "PrintConfig.hpp": "290dd26546caf32f0ce33c7bbc7f52da0220f34aef61e5fdd5535828ddb50c7d",
        }:
            raise ValueError("source mismatch for 2.9.2.65")
    data = build_routes(*(value.decode("utf-8-sig") for value in raw), version=args.version)
    data["source"] = {"commit": commit, "sha256": digests}
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps({"parameters":len(data["parameters"]),"pages":len(data["pages"]),"scopes":{k:len(v) for k,v in data["scopes"].items()}},ensure_ascii=False))

if __name__ == "__main__": main()
