"""Build the three client archives from source, with deterministic ZIP entries."""
import argparse
import hashlib
import io
import json
import posixpath
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from facts import ROOT, cmd_check


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def archive(files):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data)
    with ZipFile(buf) as z:
        if z.testzip() or set(z.namelist()) != set(files) or any(z.read(n) != v for n, v in files.items()):
            raise ValueError("ZIP readback differs from source")
    return buf.getvalue()


def check_reference_links(files):
    links_by_file = {}
    for filename, data in files.items():
        if not filename.endswith(".md"):
            continue
        links = links_by_file[filename] = set()
        for target in re.findall(r"\]\(([^)\s]+)\)", data.decode("utf-8")):
            if "://" in target:
                continue
            relative, _, fragment = target.partition("#")
            destination = posixpath.normpath(posixpath.join(posixpath.dirname(filename), relative)) if relative else filename
            if destination not in files:
                raise ValueError(f"{filename} links to missing file: {target}")
            links.add(destination)
            if fragment and destination.endswith(".md"):
                headings = re.findall(r"(?m)^#{1,6} +(.+)$", files[destination].decode("utf-8"))
                anchors = {
                    re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
                    for heading in headings
                }
                if fragment not in anchors:
                    raise ValueError(f"{filename} links to missing section: {target}")

    return links_by_file


def build(output=None):
    if cmd_check(ROOT):
        raise ValueError("Fix data and generated views before packaging")
    cfg = json.loads((ROOT / "expert-config.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / "workbuddy-market.json").read_text(encoding="utf-8"))
    skill = "china-nev-guide"
    src = ROOT / "source" / skill
    version = cfg["version"]
    inputs = [src / name for name in ("SKILL.md", "README.md", "avatar.png", "LICENSE", "NOTICE.txt")]
    for pattern in ("*.md", "*.json"):
        inputs.extend(sorted((src / "references").glob(pattern)))
    standard = {
        path.relative_to(src).as_posix(): (
            path.read_bytes() if path.suffix == ".png" else path.read_text(encoding="utf-8").encode("utf-8")
        )
        for path in inputs
    }
    for name in ("catalog_budget.py", "facts.py", "quote_compare.py", "screen_verified_trims.py", "fangchengbao_order.py", "xiaomi_n90_config.py", "lynk_config.py", "aion_config.py", "avatr_config.py", "sales_rank.py", "find_sources.py", "byd_order.py", "review_byd_config.py",
                 "qq3_config.py", "arcfox_lease.py", "xingyuan_config.py", "modely_offer.py", "wuling_config.py",
                 "family_seats.py", "market_seats.py", "g50_config.py", "review_layout.py", "wuling_passenger.py", "q05_config.py", "leapmotor_store.py"):
        standard[f"scripts/{name}"] = (ROOT / "scripts" / name).read_text(encoding="utf-8").encode("utf-8")
    check_reference_links(standard)
    entry = (src / "SKILL.md").read_text(encoding="utf-8")
    header, body = entry.split("\n---\n", 1)
    if not re.search(r'^  version: "' + re.escape(version) + r'"$', header, re.MULTILINE):
        raise ValueError("Skill metadata version differs from expert config")
    for name in ("fact-records", "budget-cases", "sources"):
        if json.loads(standard[f"references/{name}.json"])["version"] != version:
            raise ValueError(f"Version mismatch in {name}")
    if market["version"] != version:
        raise ValueError("WorkBuddy skill version mismatch")

    market_fields = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in market.items())
    wb_skill = dict(standard, **{"SKILL.md": (header + "\n" + market_fields + "\n---\n" + body).encode()})

    name = cfg["name"]
    agent_path = f"agents/{name}.md"
    plugin = dict(cfg, expertType="agent", agentName=name, agents=["./" + agent_path],
                  skills=["./skills/" + skill], avatar="avatars/expert.png", plugin=name,
                  defaultInitPrompt=cfg["quickPrompts"][0])
    prompt = (ROOT / "expert-body.md").read_text(encoding="utf-8")
    fields = {k: cfg[k] for k in ("description", "displayName", "profession")}
    front = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items())
    expert = {f"skills/{skill}/{k}": v for k, v in standard.items()}
    expert.update({
        ".codebuddy-plugin/plugin.json": json_text(plugin).encode(),
        agent_path: f"---\nname: {name}\n{front}\nmaxTurns: 100\nskills:\n- {skill}\n---\n{prompt}".encode(),
        "avatars/expert.png": standard["avatar.png"],
        "README.md": f"# {cfg['displayName']['zh']}\n\nWorkBuddy v{version}\n\n{prompt}".encode()
    })
    out = output or ROOT / "packages" / ("v" + version)
    out.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for filename, files, entrypoint in [(skill, standard, "SKILL.md"),
                                        (skill + "-workbuddy-skill", wb_skill, "SKILL.md"),
                                        (name, expert, ".codebuddy-plugin/plugin.json")]:
        data = archive(files)
        path = out / (filename + ".zip")
        report = dict(version=version, zip=path.name, entry=entrypoint, files=len(files),
                      bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), zip_readback="passed")
        outputs[path] = data
        outputs[path.with_suffix(".zip.report.json")] = json_text(report).encode()
        print(report["sha256"], path.name)
    for path, data in outputs.items():
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f"Existing artifact differs: {path}. Use --output or a new version.")
    for path, data in outputs.items():
        if not path.exists():
            path.write_bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    build(parser.parse_args().output)
