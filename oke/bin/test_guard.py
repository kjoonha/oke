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
        "env -u X git reset --hard", "timeout -s KILL 5 git reset --hard", "timeout -k 1s 1.5 git reset --hard",
        "ls | xargs -n 1 -I X git reset --hard", "nice -n 5 git reset --hard",
        "git checkout HEAD a.py", "git checkout main a.txt b.txt", "git checkout kept.txt",
        "bash -o pipefail -c 'git reset --hard'", "bash -euo pipefail -c 'git reset --hard'",
        "bash -c -- 'git reset --hard'", "bash --rcfile x -c 'git reset --hard'",
        "git reset --keep HEAD~2", "git reset --merge", "git tag -d v1", "git tag --delete v1", "hub push --force",
        "bash <<< 'git reset --hard'", "sudo_x=1 bash -s <<<\"git reset --hard\"", "echo 'git reset --hard' | bash",
        "printf 'git reset --hard' | sudo_x=1 sh -x", "diff <(git reset --hard) a.txt", "env -S 'git reset --hard'",
        "env --split-string='git reset --hard'", "setsid git reset --hard", "ionice -c 3 git reset --hard",
        "caffeinate -t 5 git reset --hard", "chronic git reset --hard", "watch -n 5 'git reset --hard'",
        "(ls)>out.txt; git reset --hard", "bash -c 'git reset --hard' <<< y", "echo -e 'git reset --hard' | bash",
        "echo -n 'git reset --hard' | bash -s", "printf '%s\\n' 'git reset --hard' | bash", "env -S'git reset --hard'",
        "printf 'git reset --hard\\n' | bash", "echo 'git reset --hard' | tee x | bash", "git reset --hard ''",
        "bash -s \"$(git reset --hard)\" <<< ls", "bash -s arg <<< 'git reset --hard'",
        "bash -- <<< 'git reset --hard'", "cat <<< 'git reset --hard' | bash", "watch 'npm test; git reset --hard'",
        "bash <(echo git reset --hard)", "npx -c 'npm test && git reset --hard'",
        "find . -name x -exec git reset --hard \\;", "find . -exec sh -c 'git reset --hard' \\;",
    ],
    guard.OUT: [
        "cd .. && watch rm x", "cd .. && npx -c 'rm x'", "cd .. && bash -c 'rm x'",
        "cd .. && echo 'rm x' | bash", "cd .. && bash <(echo rm x)",
        "rm -rf ~/", "rm -rf /", "rm ~/.bashrc", "rm -rf ../other", "rm -rf $HOME/x", "cd .. && rm -rf build",
        "cd $X && rm a", "sudo make install", "git config --global user.name x", "find / -name x -delete", "rm -rf /*",
        "find . -exec rm -rf /etc +", "find . -name x -execdir rm -rf ../../x \\;", "find build /etc -delete",
        "find / \\( -name a -o -name b \\) -delete", "find -L / -exec rm {} +", "env -C /tmp rm a.txt",
        "builtin cd ..; rm x", "git config --global --unset user.name", "git config --system --remove-section x",
    ],
    guard.GLOBAL: ["npm install -g x", "npm i --global x", "yarn global add x", "brew install jq", "apt-get install -y x",
                   "npm --prefix x install -g y", "npm install --location=global x", "npm i --location global x", "npm link",
                   "pip install --user x", "python3 -m pip install --user x", "pipx install x", "uv tool install x",
                   "npm un -g x", "cargo install ripgrep", "go install x@latest", "gem install x", "pnpm link --global"],
    guard.SENT: ["npm publish", "gh issue comment 3 -b hi", "gh release create v1", "gh pr comment 3 -b x",
                 "gh api repos/a/b/issues -f title=x", "gh api -X DELETE repos/a/b", "cargo publish",
                 "gh api --method=DELETE repos/a/b", "gh api -XDELETE repos/a/b", "gh api x -fbody=hi",
                 "gh api x --field=a=b", "gh api x --input=f", "gh --repo a/b issue comment 3", "gh -R a/b pr close 3",
                 "npx npm publish", "npx -y npm publish",
                 "python -m twine upload dist/*", "docker image push x", "npx -c 'npm publish'", "npm -w pkg publish", "yarn workspace a publish",
                 "docker compose push", "python -u -m twine upload x", "bash -c 'npm publish' <<< \"$TOK\"", "docker build --push .", "podman push x",
                 "glab mr note 3 -m hi", "glab issue create", "glab api -X POST x", "npm --workspace x publish", "pnpm -w publish"],
}
FINE = [
    "npm test", "npm install csv", "git status", "git commit -m 'rm -rf / and git reset --hard'", "git push -u origin oke/a",
    "git add -A && git commit -m \"$(cat <<'EOF'\ngit reset --hard is gone\nEOF\n)\"", "rm -rf build dist", "rm a.txt",
    "cat > x.sh <<'EOF'\nrm -rf /\nEOF", "git checkout -b x", "git checkout main", "git restore --staged a", "git clean -nd",
    "git branch -d x", "git merge oke/a", "git reset HEAD~1", "gh pr create --fill", "gh pr view 3", "gh api repos/a/b",
    "echo git push --force", "grep -rf pats .", "cd sub && rm -rf build", "git stash", "git worktree remove ../w",
    "git log --format='%h' > out.txt 2>&1", "find . -name '*.pyc' -delete", "git push --dry-run", "git config --global --get x",
    "find . -name '*.o' -exec rm {} \\;", "find . \\( -name a -o -name b \\) -delete", "find . -exec grep x {} +",
    "find src -type f -exec rm -f {} +", "git checkout -b x origin/main", "git checkout --track origin/x",
    "gh api -X GET repos/a/b -f per_page=5", "gh -R a/b pr view 3", "timeout 5 npm test", "bash -o pipefail x.sh",
    "pip install x", "python -m pytest", "python -m pip install -r requirements.txt", "echo hi | cat", "git tag v1",
    "echo \"\"", "grep -r '' .", "rm -f ''", "git commit --allow-empty-message -m ''", "bash <<< ''", "bash x.sh <<< 'git reset --hard'",
    "echo 'rm -rf /' | bash check.sh", "git config get --global user.name", "bash <<< 'npm test'", "docker build .", "docker image ls", "npx eslint .", "watch -n 5 npm test", "glab mr view 3",
    "git reset --soft HEAD~1", "go build ./...", "cargo build", "uv pip install x", "diff <(sort a) <(sort b)",
    "npm run link", "npm install --location=project x", "echo git reset --hard | cat", "echo 'npm test' | bash",
    "pnpm link ../x", "git config --global --get-all x", "cat x.sh | grep -c rm", "hub status", "echo rm -rf / > bash",
    "sed 's/\\(a\\);/b/' a.txt", "env -u X npm test",
]


class TestGuard(HookBase):
    def setUp(self):
        super(TestGuard, self).setUp()
        with open(os.path.join(self.root, "kept.txt"), "w"):
            pass  # a file, not a branch: checking it out drops its changes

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
        for command in ("git push", "git push -u origin x", "gh pr create --fill", "gh pr merge 3", "gh -R a/b pr merge 3",
                        "gh --repo=a/b pr merge 3", "glab mr create --fill", "glab mr merge 3", "hub pull-request -m x"):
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
