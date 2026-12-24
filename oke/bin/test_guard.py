import json
import os
import threading
import time
import unittest

import guard
import held
import hooks
import work
from test_hooks import HookBase

ALWAYS = {
    guard.UNDONE: [
        "git push --force", "git push -f origin main", "git push -uf origin x", "git push --force-with-lease=x origin",
        "git push origin +main", "git push origin :old", "git push origin --delete old", "git -C sub push --force",
        "git reset --hard HEAD~5", "git clean -fd", "git checkout -- a.py", "git checkout .", "git restore a.py",
        "git stash drop", "git branch -D x", "git worktree remove --force ../w", "npm test && git reset --hard",
        "(git reset --hard)", "true; git  reset   --hard", "echo hi\ngit reset --hard", "FOO=1 git reset --hard",
        "bash -c 'git reset --hard'", "bash -lc \"cd x && git reset --hard\"", "echo $(git reset --hard)",
        "echo \"`git reset --hard`\"", "/usr/bin/git reset --hard", "git reset \\\n  --hard", "eval 'git reset --hard'",
        "bash <<EOF\ngit reset --hard\nEOF",
        "cat <<EOF | sh\ngit reset --hard\nEOF", "if true; then git reset --hard; fi", "timeout 5 git reset --hard",
        "echo 'it' isn't && git reset --hard", "rm -rf .", "rm -rf ./*", "rm -rf .git", "rm -rf \"$DIR\"",
        "ls | xargs rm -rf",
    ],
    guard.OUT: [
        "rm -rf ~/", "rm -rf /", "rm ~/.bashrc", "rm -rf ../other", "rm -rf $HOME/x", "cd .. && rm -rf build",
        "cd $X && rm a", "sudo make install", "git config --global user.name x", "find / -name x -delete", "rm -rf /*",
    ],
    guard.GLOBAL: ["npm install -g x", "npm i --global x", "yarn global add x", "brew install jq", "apt-get install -y x"],
    guard.SENT: ["npm publish", "gh issue comment 3 -b hi", "gh release create v1", "gh pr comment 3 -b x",
                 "gh api repos/a/b/issues -f title=x", "gh api -X DELETE repos/a/b", "cargo publish"],
}
FINE = [
    "npm test", "npm install csv", "git status", "git commit -m 'rm -rf / and git reset --hard'", "git push -u origin oke/a",
    "git add -A && git commit -m \"$(cat <<'EOF'\ngit reset --hard is gone\nEOF\n)\"", "rm -rf build dist", "rm a.txt",
    "cat > x.sh <<'EOF'\nrm -rf /\nEOF", "git checkout -b x", "git checkout main", "git restore --staged a", "git clean -nd",
    "git branch -d x", "git merge oke/a", "git reset HEAD~1", "gh pr create --fill", "gh pr view 3", "gh api repos/a/b",
    "echo git push --force", "grep -rf pats .", "cd sub && rm -rf build", "git stash", "git worktree remove ../w",
    "git log --format='%h' > out.txt 2>&1", "find . -name '*.pyc' -delete", "git push --dry-run", "git config --global --get x",
]


class TestGuard(HookBase):
    def why(self, command, ship=True, tool="Bash"):
        return guard.reason(tool, {"command": command}, self.root, ship)

    def test_what_is_always_the_persons(self):
        for reason, commands in ALWAYS.items():
            for command in commands:
                with self.subTest(command):
                    self.assertEqual(self.why(command), reason)

    def test_what_the_orchestrator_may_judge(self):
        for command in FINE:
            with self.subTest(command):
                self.assertIsNone(self.why(command))
        self.assertIsNone(self.why("rm -rf " + os.path.join(self.root, "build").replace("\\", "/")))
        self.assertIsNone(guard.reason("WebFetch", {"url": "x"}, self.root))
        for odd in (None, {}, {"command": None}, {"command": ""}, {"command": "'"}, {"command": "$(((("}):
            self.assertIsNone(guard.reason("Bash", odd, self.root))

    def test_a_push_or_a_pr_with_ship_off(self):
        for command in ("git push", "git push -u origin x", "gh pr create --fill", "gh pr merge 3"):
            self.assertEqual(self.why(command, ship=False), guard.SHIP)
        self.assertIsNone(self.why("git commit -m x", ship=False))

    def test_powershell(self):
        self.assertEqual(self.why("Remove-Item -Recurse -Force ..\\other", tool="PowerShell"), guard.OUT)
        self.assertEqual(self.why("git reset --hard", tool="PowerShell"), guard.UNDONE)

    def test_the_hook_holds_no_such_dialog(self):
        env = self.session(ship=True)
        for command in ("git push --force", "rm -rf ~/"):
            got = self.quick(hooks.permission_request, self.request(command), env)
            self.assertIsNone(got)
        self.assertEqual(held.pending_asks("alpha"), [])
        self.answer_later("alpha", {"behavior": "allow"})
        got = hooks.permission_request(self.request("git push"), env)
        self.assertEqual(got["hookSpecificOutput"]["decision"], {"behavior": "allow"})

    def request(self, command):
        return {"session_id": "s-alpha", "tool_name": "Bash", "tool_input": {"command": command}}

    def test_an_allow_is_refused_once_ship_went_off(self):
        self.session(ship=True)
        ask = held.open_ask("alpha", "permission", {"tool_name": "Bash", "tool_input": {"command": "git push"}})
        work.set_switch("alpha", "ship", False)
        with self.assertRaises(work.WorkError) as cm:
            work.answer("alpha", ask, "allow")
        self.assertIn("--release", str(cm.exception))
        self.assertIsNone(held.read_answer("alpha", ask))
        work.answer("alpha", ask, "deny: not yet")
        self.assertEqual(held.read_answer("alpha", ask)["behavior"], "deny")


if __name__ == "__main__":
    unittest.main()
