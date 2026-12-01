"""Chay TRUOC khi sync.bat commit repo chinh.

1. Moi submodule co thay doi (hoac commit chua push): git add -A -> AI (generate_msg.py --no-announce) viet commit
   message rieng -> commit -> push len nhanh dang theo doi. Repo chinh sau do tu thay con tro submodule doi.
2. GPT-SoVITS (arona/tts/ttsapi, khong phai repo git): sync_hf.py day file doi len HuggingFace.
3. Ghi tom tat vao .sync_context.txt de generate_msg.py cua repo chinh dua vao 1 thong bao Discord DUY NHAT.

Cac buoc o day KHONG bao gio gui Discord (--no-announce); chi sync.bat gui 1 tin sau khi commit repo chinh.
"""
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.abspath(__file__))
CTX = os.path.join(ROOT, ".sync_context.txt")
GEN_TIMEOUT = 600
PUSH_TIMEOUT = 180


def git(args, cwd, timeout=60):
    return subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="ignore", timeout=timeout)


def add_context(line):
    with open(CTX, "a", encoding="utf-8") as f:
        f.write(line.strip() + "\n")


def submodule_paths():
    out = []
    for line in git(["submodule", "status"], ROOT).stdout.splitlines():
        if not line.strip() or line[0] == "-":      # '-' = chua init
            continue
        parts = line[1:].split()
        if len(parts) >= 2:
            out.append(parts[1])
    return out


def sync_submodule(path):
    d = os.path.join(ROOT, path)
    branch = git(["branch", "--show-current"], d).stdout.strip()
    dirty = bool(git(["status", "--porcelain"], d).stdout.strip())
    msg = ""
    if dirty:
        if not branch:
            print(f"[submodule {path}] dang detached HEAD ma co thay doi -> bo qua (checkout 1 nhanh roi chay lai)")
            return
        git(["add", "-A"], d)
        msg_file = os.path.join(d, ".commit_msg.txt")
        if os.path.exists(msg_file):
            os.remove(msg_file)
        print(f"[submodule {path}] co thay doi -> AI viet commit message...")
        try:
            subprocess.run([sys.executable, os.path.join(ROOT, "generate_msg.py"), "--no-announce",
                            "--lang", "vi", "--call", "anh"], cwd=d, timeout=GEN_TIMEOUT)
        except Exception as e:
            print(f"[submodule {path}] generate_msg loi: {e}")
        try:
            with open(msg_file, encoding="utf-8") as f:
                msg = f.read().strip()
        except OSError:
            msg = ""
        msg = msg or "Auto-sync: update codebase"
        with open(msg_file, "w", encoding="utf-8") as f:
            f.write(msg)
        r = git(["commit", "-F", msg_file], d)
        try:
            os.remove(msg_file)
        except OSError:
            pass
        if r.returncode != 0:
            print(f"[submodule {path}] commit that bai: {(r.stdout + r.stderr).strip()[:300]}")
            return
        print(f"[submodule {path}] da commit: {msg.splitlines()[0]}")
    if not branch:
        return
    ahead = git(["rev-list", "--count", "@{u}..HEAD"], d)
    has_unpushed = ahead.returncode != 0 or ahead.stdout.strip() not in ("", "0")
    if dirty or has_unpushed:
        r = git(["push", "origin", branch], d, timeout=PUSH_TIMEOUT)
        ok = r.returncode == 0
        print(f"[submodule {path}] push {branch}: {'OK' if ok else 'THAT BAI - ' + (r.stderr or r.stdout).strip()[:300]}")
        if not msg:
            msg = git(["log", "-1", "--format=%B"], d).stdout.strip()
        add_context(f"- Submodule {path} (branch {branch}){'' if ok else ' [PUSH FAILED]'}: {msg[:700]}")


def main():
    if os.path.exists(CTX):
        os.remove(CTX)
    for p in submodule_paths():
        try:
            sync_submodule(p)
        except Exception as e:
            print(f"[submodule {p}] loi: {e}")
    hf = os.path.join(ROOT, "sync_hf.py")
    if os.path.exists(hf):
        try:
            subprocess.run([sys.executable, hf], cwd=ROOT, timeout=1800)
        except Exception as e:
            print(f"[hf] loi: {e}")


if __name__ == "__main__":
    main()
