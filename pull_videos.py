#!/usr/bin/env python3
"""Pull finished videos to the POSTING PC (Linux/WSL). Standard library + the `gh` CLI only. GitHub account: skok47 ONLY.

  python3 pull_videos.py                 # download everything new (6 at a time) into ~/post-queue, write TODAY.md
  python3 pull_videos.py --limit 84      # only the next 84 (one day for 84 channels): a rolling window, not all of it
  python3 pull_videos.py --status        # how many are waiting in the cloud / already pulled / not posted yet
  python3 pull_videos.py --mark-posted all          # you have posted everything pulled so far: frees the cloud copies
  python3 pull_videos.py --mark-posted KEY [KEY..]  # only these (KEY = folder name in TODAY.md)
Options: --dir PATH (default ~/post-queue)   --user NAME (gh account, default skok47)   --threads N (default 6)

One-time setup:  gh auth login   (web login as skok47)   then run this file. It never changes your gh account:
it reads the skok47 token with `gh auth token --user skok47` and uses it per command only.
Folder per video: <NN-channel>/<story>-pK/{video.mp4, post.md, thumb_template.png}.  TODAY.md = what to post where.
Khmer text must be checked by a native speaker before posting. Tick "altered or synthetic content" on YouTube."""
import argparse, json, os, re, subprocess, sys, tarfile, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor

REPO = "skok47/movie-maker-render"
INDEX = "outbox-index"
_tok = None


def token(user):
    global _tok
    if os.environ.get("GH_TOKEN"): return os.environ["GH_TOKEN"]
    if not _tok:
        r = subprocess.run(["gh", "auth", "token", "--user", user], capture_output=True, text=True)
        if r.returncode or not r.stdout.strip(): sys.exit(f"no gh login for {user}: run `gh auth login` first")
        _tok = r.stdout.strip()
    return _tok


def gh(args, user, **kw):
    return subprocess.run(["gh", *args], env=dict(os.environ, GH_TOKEN=token(user)), **kw)


def api_json(path, user):
    r = gh(["api", path, "--paginate", "--jq", ".[]"], user, capture_output=True, text=True)
    if r.returncode: sys.exit("GitHub error: " + r.stderr.strip()[:200])
    return [json.loads(l) for l in r.stdout.splitlines() if l.strip()]


def index_release(user):
    out = gh(["api", f"repos/{REPO}/releases", "--paginate", "--jq", ".[]"], user, capture_output=True, text=True).stdout
    rel = next((json.loads(l) for l in out.splitlines() if l.strip() and json.loads(l)["name"] == INDEX), None)
    if not rel: sys.exit("no outbox yet (nothing published by the render PC)")
    assets = api_json(f"repos/{REPO}/releases/{rel['id']}/assets?per_page=100", user)
    return rel, {a["name"]: a for a in assets}


def download(asset_id, dest, user):
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        r = gh(["api", "-H", "Accept: application/octet-stream", f"repos/{REPO}/releases/assets/{asset_id}"], user, stdout=f)
    if r.returncode: os.remove(tmp); raise RuntimeError("download failed")
    os.replace(tmp, dest)


def titles(post):
    en = re.search(r"\*\*Title \(EN\):\*\*\s*(.+)", post); kh = re.search(r"\*\*Title \(KH[^)]*\):\*\*\s*(.+)", post)
    return (en.group(1).strip() if en else ""), (kh.group(1).strip() if kh else "")


def write_today(root, state):
    rows = sorted((v for v in state.values() if not v.get("posted")), key=lambda v: (v["channel"], v["part"]))
    out = ["# TODAY: videos to post (pulled, not marked posted yet)", "", "Check the Khmer text first. Tick 'altered or synthetic content' on YouTube.", ""]
    for v in rows:
        en, kh = titles(v.get("post", ""))
        out += [f"## {v['channel']:02d} {v['channel_en']} {v['handle']} : Part {v['part']}", f"- Title EN: {en}", f"- Title KH: {kh}",
                f"- Video: {v['folder']}/video.mp4", f"- Text: {v['folder']}/post.md", f"- Thumbnail template: {v['folder']}/thumb_template.png", f"- Key: `{v['key']}`", ""]
    with open(os.path.join(root, "TODAY.md"), "w", encoding="utf-8") as f: f.write("\n".join(out))
    return len(rows)


def main():
    ap = argparse.ArgumentParser(description="Pull finished videos (account skok47).")
    ap.add_argument("--dir", default=os.path.expanduser("~/post-queue")); ap.add_argument("--user", default="skok47")
    ap.add_argument("--limit", type=int, default=0); ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--status", action="store_true"); ap.add_argument("--mark-posted", nargs="+")
    a = ap.parse_args()
    root = a.dir; os.makedirs(root, exist_ok=True); sf = os.path.join(root, ".state.json")
    state = json.load(open(sf)) if os.path.exists(sf) else {}
    save = lambda: (json.dump(state, open(sf + ".tmp", "w"), ensure_ascii=False, indent=1), os.replace(sf + ".tmp", sf))
    rel, assets = index_release(a.user)

    if a.mark_posted:
        keys = [k for k, v in state.items() if not v.get("posted")] if a.mark_posted == ["all"] else a.mark_posted
        keys = [k for k in keys if k in state]
        with tempfile.TemporaryDirectory() as tmp:
            def mark(k):
                p = os.path.join(tmp, "pulled__" + k); open(p, "w").write("1")
                r = gh(["release", "upload", INDEX, p, "--repo", REPO, "--clobber"], a.user, capture_output=True)
                if r.returncode == 0: state[k]["posted"] = True
                return r.returncode == 0
            with ThreadPoolExecutor(a.threads) as ex: ok = sum(ex.map(mark, keys))
        save(); write_today(root, state); print(f"marked {ok} of {len(keys)} as posted (the render PC frees the cloud copies)"); return

    if "outbox.json" not in assets: sys.exit("outbox.json missing: the render PC has not published yet")
    tmpj = os.path.join(root, ".outbox.json"); download(assets["outbox.json"]["id"], tmpj, a.user)
    entries = json.load(open(tmpj, encoding="utf-8"))["entries"]
    marked = {n[len("pulled__"):] for n in assets if n.startswith("pulled__")}
    new = [e for e in entries if e["key"] not in state and e["key"] not in marked]
    if a.status:
        print(f"in the cloud, not pulled: {len(new)} | pulled, not posted: {sum(1 for v in state.values() if not v.get('posted'))} | posted: {sum(1 for v in state.values() if v.get('posted'))}"); return
    if a.limit: new = new[:a.limit]
    if not new: print("nothing new"); write_today(root, state); return

    branding = os.path.join(root, ".branding")
    if "branding.tar.gz" in assets and not os.path.isdir(branding):
        bt = os.path.join(root, ".branding.tar.gz"); download(assets["branding.tar.gz"]["id"], bt, a.user)
        os.makedirs(branding); tarfile.open(bt).extractall(branding); os.remove(bt)

    t0 = time.time(); lock = threading.Lock()
    def pull(e):
        folder = os.path.join(root, "%02d-%s" % (e["channel"], re.sub(r"[^a-z0-9]+", "-", e["channel_en"].lower()).strip("-")), f"{e['story']}-p{e['part']}")
        os.makedirs(folder, exist_ok=True); vp = os.path.join(folder, "video.mp4")
        try:
            download(e["asset_id"], vp, a.user)
            if e.get("size") and os.path.getsize(vp) != e["size"]: os.remove(vp); raise RuntimeError("size mismatch")
        except Exception as ex:
            print(f"  FAILED {e['key']}: {ex}", flush=True); return
        open(os.path.join(folder, "post.md"), "w", encoding="utf-8").write(e.get("post", ""))
        th = [os.path.join(dp, f) for dp, _, fs in os.walk(branding) for f in fs if f == "thumb_template_1280x720.png" and re.search(r"/%02d-" % e["channel"], dp + "/")]
        if th: open(os.path.join(folder, "thumb_template.png"), "wb").write(open(th[0], "rb").read())
        with lock:
            state[e["key"]] = dict(e, folder=os.path.relpath(folder, root), pulled=int(time.time())); state[e["key"]].pop("asset_id", None)
            save()
        print(f"  got {e['key']} ({os.path.getsize(vp) / 1e6:.0f} MB)", flush=True)
    with ThreadPoolExecutor(a.threads) as ex: list(ex.map(pull, new))
    n = write_today(root, state)
    print(f"pulled {len(new)} in {time.time() - t0:.0f}s. TODAY.md lists {n} videos waiting to be posted: {os.path.join(root, 'TODAY.md')}")


if __name__ == "__main__":
    main()
