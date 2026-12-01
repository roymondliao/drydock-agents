import json
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

from fastmcp.skills import Skill
from fastmcp.skills.provider import SkillCatalogProvider


_SKILL_NAME = "dry-worker"
_SKILL_FILES = {"SKILL.md", "reference/cli.md", "reference/mcp.md"}


def dispatch_skill_provider() -> SkillCatalogProvider:
    resource = "drydock-agents distribution data dry-worker/SKILL.md"
    try:
        dist = distribution("drydock-agents")
        direct_url = json.loads(dist.read_text("direct_url.json") or "{}")
        if direct_url.get("dir_info", {}).get("editable") is True:
            # An editable install reads the build input beside its imported code.
            directory = (
                Path(__file__).resolve().parents[3]
                / "plugins/drydock-agents/skills"
                / _SKILL_NAME
            )
        else:
            entry = next(
                (
                    file
                    for file in dist.files or ()
                    if file.parts[-2:] == (_SKILL_NAME, "SKILL.md")
                ),
                None,
            )
            if entry is None:
                raise ValueError("entry missing from the installed file list")
            installed_entry = dist.locate_file(entry)
            if not isinstance(installed_entry, Path):
                raise ValueError("installed skill must be on the filesystem")
            directory = installed_entry.parent
        resource = str(directory / "SKILL.md")
        skill = Skill.from_directory(directory)
        if missing := _SKILL_FILES - skill.files.keys():
            raise ValueError(
                f"missing packaged skill files: {', '.join(sorted(missing))}"
            )
        if extra := skill.files.keys() - _SKILL_FILES:
            raise ValueError(
                f"unexpected packaged skill files: {', '.join(sorted(extra))}"
            )
    except (OSError, PackageNotFoundError, ValueError) as exc:
        raise RuntimeError(
            f"Cannot load the packaged dispatch skill from {resource}: {exc}. "
            "Reinstall drydock-agents."
        ) from exc
    return SkillCatalogProvider([skill])
