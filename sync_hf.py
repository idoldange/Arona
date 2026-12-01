"""Day phan GPT-SoVITS (arona/tts/ttsapi, khong phai repo git) len HuggingFace idoldange/arona-gptsovits.

So hash tung file code voi ban tren HF (git blob sha1), chi day file DOI hoac MOI. Commit message do AI viet
(dung generate_msg.py, khong tao thong bao Discord); khong co key/AI loi thi dung thong diep mac dinh.
Chay: python sync_hf.py [--dry]   (--dry: chi liet ke, khong day)
"""
import difflib
import hashlib
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TTS_DIR = os.path.join(SCRIPT_DIR, "arona", "tts", "ttsapi")
CTX = os.path.join(SCRIPT_DIR, ".sync_context.txt")
REPO = "idoldange/arona-gptsovits"
CODE_EXT = (".py", ".json", ".yaml", ".yml", ".txt", ".md", ".bat", ".ps1", ".sh", ".cfg")
SKIP_TOP = {"runtime", "logs", "output", "TEMP", "synth_takes", "synth_voicebank", ".cache", "__pycache__", "onnx",
            "tools", "%cd%"}
SKIP_PREFIX = ("GPT_weights", "SoVITS_weights")
MAX_NEW_BYTES = 1_000_000
DIFF_PER_FILE = 15000
DIFF_TOTAL = 80000


def gsha(path):
    with open(path, "rb") as f:
        d = f.read()
    return hashlib.sha1(b"blob %d\0" % len(d) + d).hexdigest()


def skipped_dir(name):
    return name in SKIP_TOP or name.startswith(SKIP_PREFIX) or name == "__pycache__"


def local_new_candidates(remote):
    out = []
    for dirpath, dirs, files in os.walk(TTS_DIR):
        rel_dir = os.path.relpath(dirpath, TTS_DIR)
        top = "" if rel_dir == "." else rel_dir.split(os.sep)[0]
        if top and skipped_dir(top):
            dirs[:] = []
            continue
        dirs[:] = [x for x in dirs if not (rel_dir == "." and skipped_dir(x)) and x != "__pycache__"]
        for fn in files:
            if ".bak" in fn or not fn.endswith(CODE_EXT):
                continue
            rel = (fn if rel_dir == "." else os.path.join(rel_dir, fn)).replace(os.sep, "/")
            if rel not in remote and os.path.getsize(os.path.join(TTS_DIR, rel)) <= MAX_NEW_BYTES:
                out.append(rel)
    return out


def read_text(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def build_diff(api, changed, new):
    from huggingface_hub import hf_hub_download
    parts, stat, total = [], [], 0
    for name in changed:
        try:
            old = read_text(hf_hub_download(REPO, name)).splitlines(keepends=True)
        except Exception:
            old = []
        cur = read_text(os.path.join(TTS_DIR, name)).splitlines(keepends=True)
        diff = list(difflib.unified_diff(old, cur, f"a/{name}", f"b/{name}", n=3))
        add = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
        rem = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
        stat.append(f" {name} | +{add} -{rem}")
        text = "".join(diff)[:DIFF_PER_FILE]
        if total < DIFF_TOTAL:
            parts.append(f"diff --git a/{name} b/{name}\n{text}")
            total += len(text)
    for name in new:
        cur = read_text(os.path.join(TTS_DIR, name))
        stat.append(f" {name} | new file ({len(cur.splitlines())} lines)")
        if total < DIFF_TOTAL:
            parts.append(f"diff --git a/{name} b/{name}\nnew file\n+++ b/{name}\n" + "".join(
                "+" + ln + "\n" for ln in cur.splitlines()[:150]))
            total += min(len(cur), 8000)
    return "\n".join(parts), "\n".join(stat)


def ai_message(diff, stat):
    try:
        sys.path.insert(0, SCRIPT_DIR)
        import generate_msg as gm
        keys = gm.get_api_keys()
        prompt = gm.build_prompt(diff, False, stat, "", "vi", "Vietnamese", owner="idoldange", call="anh",
                                 limit=len(diff) + 1, agent_md="")
        for key in keys[:3]:
            try:
                commit, _ = gm.generate_with_key(key, prompt, TTS_DIR, "vi", "Vietnamese")
                if commit and commit.strip():
                    return commit.strip()
            except Exception as e:
                print(f"[hf] key loi, thu key khac: {str(e)[:120]}")
    except Exception as e:
        print(f"[hf] khong goi duoc AI: {str(e)[:160]}")
    return None


def main():
    dry = "--dry" in sys.argv
    if not os.path.isdir(TTS_DIR):
        print("[hf] khong thay thu muc ttsapi -> bo qua")
        return
    try:
        from huggingface_hub import HfApi, CommitOperationAdd
        api = HfApi()
        info = api.model_info(REPO, files_metadata=True)
    except Exception as e:
        print(f"[hf] khong ket noi duoc HuggingFace ({str(e)[:160]}) -> bo qua")
        return
    remote = {s.rfilename: s for s in info.siblings}
    changed = []
    for name, s in remote.items():
        p = os.path.join(TTS_DIR, name)
        if s.lfs or not os.path.isfile(p):
            continue
        if s.size != os.path.getsize(p) or gsha(p) != s.blob_id:
            changed.append(name)
    new = local_new_candidates(remote)
    files = changed + new
    if not files:
        print("[hf] GPT-SoVITS: khong co thay doi so voi HuggingFace")
        return
    print(f"[hf] GPT-SoVITS co {len(changed)} file doi, {len(new)} file moi: {', '.join(files)}")
    if dry:
        return
    diff, stat = build_diff(api, changed, new)
    msg = ai_message(diff, stat) or ("Sync GPT-SoVITS: " + ", ".join(os.path.basename(f) for f in files[:8]))
    try:
        res = api.create_commit(REPO, [CommitOperationAdd(path_in_repo=f, path_or_fileobj=os.path.join(TTS_DIR, f))
                                       for f in files], commit_message=msg)
    except Exception as e:
        print(f"[hf] push that bai: {str(e)[:300]}")
        with open(CTX, "a", encoding="utf-8") as f:
            f.write(f"- GPT-SoVITS (HuggingFace {REPO}) [PUSH FAILED]: {', '.join(files)}\n")
        return
    print(f"[hf] da push: {res.commit_url}")
    with open(CTX, "a", encoding="utf-8") as f:
        f.write(f"- GPT-SoVITS (HuggingFace {REPO}): {msg[:700]}\n")


if __name__ == "__main__":
    main()
