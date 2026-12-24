"""Commit only verified release files. The workflow owns remote publication."""
import subprocess
from pathlib import Path

if __package__:
    from .eggtv_assets import CONFIGS
    from .verify_published import local_release
else:
    from eggtv_assets import CONFIGS
    from verify_published import local_release


def commit_release(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    if git("diff", "--cached", "--name-only"):
        raise ValueError("索引中存在其他修改")
    local_release(root)
    git("add", "-A", "--", *CONFIGS, "jar/tvbox_spider.jar", "jar/mirror-*.jar",
        "deps", "search_state.json")
    if not git("diff", "--cached", "--name-only"):
        return False
    git("add", "--", "retention_manifest.json")
    git("commit", "-m", "chore(sync): refresh TVBox release")
    return True


if __name__ == "__main__":
    print("Created release commit" if commit_release(Path.cwd()) else "No release changes")
