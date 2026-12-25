import os
import subprocess
import sys
import threading
import time
import unittest

import termbg

HERE = os.path.dirname(os.path.abspath(__file__))

try:
    import pty
    import select
    import tty
except ImportError:  # Windows
    pty = None


class Shade(unittest.TestCase):
    def test_what_a_terminal_answers(self):
        for reply, want in ((b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\", "light"), (b"\x1b]11;rgb:fdfd/f6f6/e3e3\x07", "light"),
                            (b"\x1b]11;rgb:0000/0000/0000\x1b\\", "dark"), (b"\x1b]11;rgb:28/2c/34\x07", "dark"),
                            (b"\x1b]11;rgba:ffff/ffff/ffff/ffff\x1b\\", "light"),
                            (b"\x1b]11;rgb:0000/0000/ffff\x1b\\", "dark"),  # blue is dark, whatever its number
                            (b"\x1b]11;rgb:ffff/ff", None), (b"", None), (b"hello, a longer paste", None)):
            self.assertEqual(termbg.shade(reply), want, reply)


@unittest.skipIf(pty is None, "no pty here")
class Ask(unittest.TestCase):
    """`oke terminal` on a terminal of its own, the test being the terminal."""

    def run_on(self, answer, raw=True, typed=b""):
        master, slave = pty.openpty()
        if raw:
            tty.setraw(slave)
        child = subprocess.Popen(
            [sys.executable, "-c", "import os,sys,fcntl,termios\nfcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
             "sys.path.insert(0, %r)\nimport cli, select\ncli.main(['terminal', '--json'])\nsys.stdout.flush()\n"
             # what is left is read before this ends: macOS drops a terminal's input as its session's leader exits
             "left = os.read(0, 100) if select.select([0], [], [], 0)[0] else b''\nprint(left.hex())" % HERE],
            stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        asked = []

        def terminal():
            if typed:
                os.write(master, typed)
            while child.poll() is None:
                if select.select([master], [], [], .02)[0]:
                    got = os.read(master, 100)
                    asked.append(got)
                    if b"]11;?" in got and answer:
                        os.write(master, answer)
        t = threading.Thread(target=terminal)
        t.start()
        out = child.communicate(timeout=30)[0].decode()
        t.join()
        said, left = out.split("\n")[:2]
        os.close(master), os.close(slave)
        return said, b"".join(asked), bytes.fromhex(left)

    def test_the_background_it_answers(self):
        self.assertEqual(self.run_on(b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\")[0], '{"background": "light"}')
        self.assertEqual(self.run_on(b"\x1b]11;rgb:1717/1919/1d1d\x1b\\")[0], '{"background": "dark"}')

    def test_no_answer_is_null_and_soon(self):
        t = time.time()
        self.assertEqual(self.run_on(b"")[0], '{"background": null}')
        self.assertLess(time.time() - t, 5)

    def test_a_key_typed_meanwhile_stays_for_claude_code(self):
        out, _, left = self.run_on(b"", typed=b"\x1b[A")
        self.assertEqual((out, left), ('{"background": null}', b"\x1b[A"))

    def test_what_the_person_types_or_pastes_is_never_read(self):
        for typed in (b"\x1b[200~hello pasted text\x1b[201~", b"yes, go ahead"):
            out, _, left = self.run_on(b"", typed=typed)
            self.assertEqual((out, left), ('{"background": null}', typed))
        # come together with the answer, both are left to Claude Code
        answer = b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\"
        self.assertTrue(self.run_on(answer, typed=b"yes")[2].startswith(b"yes" + answer))

    def test_a_terminal_that_echoes_is_not_asked(self):  # no full-screen program reads it: the answer would show
        out, asked, _ = self.run_on(b"\x1b]11;rgb:ffff/ffff/ffff\x1b\\", raw=False)
        self.assertEqual((out, asked), ('{"background": null}', b""))

    def test_no_terminal_at_all(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "oke.py"), "terminal", "--json"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, start_new_session=True)
        self.assertEqual((r.returncode, r.stdout.decode().strip()), (0, '{"background": null}'))


if __name__ == "__main__":
    unittest.main()
