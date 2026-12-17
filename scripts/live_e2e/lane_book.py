"""The lanes during one matrix run: each lane's base (read once at the start), which lanes can no longer be used,
and the reset of every lane branch at the end.

A lane ends at once when its PR is not open after a scenario (or was never found): the rest of its scenarios are
NOT RUN with the reason, with no long wait each. A PR left closed is a loud NOT CLEANED line.
"""

from dataclasses import dataclass, field

from ddra.core.config import Settings
from scripts.live_e2e import env, lane_base, leftovers
from scripts.live_e2e.lanes import LANES
from scripts.live_e2e.owner import Gh
from scripts.live_e2e.scrub import scrub


def app_settings(app: env.App) -> Settings:
    """The App's settings for GitHub reads (no database)."""
    return Settings(  # type: ignore[call-arg]  # pydantic-settings' init option
        _env_file=None, github_app_id=int(app.app_id), github_private_key_path=app.key_path, github_app_slug=app.slug
    )


@dataclass
class LaneBook:
    bases: dict[str, lane_base.Base] = field(default_factory=dict)
    dead: dict[str, str] = field(default_factory=dict)  # lane name -> why its scenarios are NOT RUN

    def read(self, cfg: Settings, names: set[str]) -> None:
        for name in sorted(names):
            try:
                base, why = lane_base.read(cfg, LANES[name])
            except Exception as e:
                base, why = None, f"the lane's PR could not be read: {scrub(str(e))[:200]}"
            if base is None:
                self.dead[name] = why
            else:
                self.bases[name] = base

    def why_not(self, lane: str) -> str | None:
        return self.dead.get(lane)

    def closed(self, lane: str, scenario_id: str) -> str:
        """The lane's PR was not open after a scenario: end the lane; returns the loud line."""
        base = self.bases[lane]
        self.dead[lane] = f"{base.repo}#{base.pr} was not open after scenario {scenario_id}"
        note = leftovers.closed_pr(base.repo, base.pr)
        leftovers.say(note)
        return note

    def reset_all(self, owner: Gh) -> list[str]:
        """Force every lane branch back to its base head; a failure is a NOT CLEANED line with the command."""
        notes = []
        for base in self.bases.values():
            try:
                owner.reset_ref(base.repo, base.branch, base.head)
            except Exception:
                notes.append(
                    leftovers.line(f"{base.repo} {base.branch} is not at its base", lane_base.fix_command(base))
                )
                leftovers.say(notes[-1])
        return notes
