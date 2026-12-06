#!/usr/bin/env python3
"""寻声的录音页：照着一份录音清单（JSON）一条一条录，自动命名、保存，每条录完马上量音量、底噪、信噪比，
再用 Whisper 转回文字和稿子比对。只监听 127.0.0.1，录音只存在这台电脑上。

用法：
  python server.py --list recorder_list.json --out ref/raw [--port 8765] [--lang zh|en] [--no-asr] [--next-url /?next=reference]
清单格式和每种条目（read / free / room / env / import）的写法见同目录的 README.md。

输出（都在 --out 里）：
  <条目>_<序号>.wav   每一条录音（页面录的是 48 kHz 24 bit 单声道）；照稿念的条目旁边有同名 .txt，是一字不差的稿子
  takes.json          每一条的测量结果和识别结果
  skipped.json        跳过的条目
  _old/               重录时被换下来的旧录音
  _orig/              导入的原始文件（比如手机录的 m4a）
"""
import argparse
import difflib
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
MAX_BODY = 80 * 1024 * 1024
TYPES = ("read", "free", "room", "env", "import")
KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,23}$")
WAV_SUBTYPES = {"PCM_U8", "PCM_16", "PCM_24", "PCM_32", "FLOAT"}
DEFAULT_TH = {
    "floor_quiet": -50.0,   # 房间声中位数低于这个算"很安静"
    "floor_ok": -42.0,      # 低于这个"可以录"，再高就偏吵
    "snr_min": 22.0,        # 人声要比底噪高这么多
    "peak_max": -0.5,       # 峰值高过这个算爆音
    "peak_min": -26.0,      # 峰值低于这个算声音偏小
    "tail_drop_min": 6.0,   # 字尾 120 毫秒内电平掉不到这么多，说明回声偏重
}

ap = argparse.ArgumentParser(description="寻声录音页")
ap.add_argument("--list", default=str(HERE / "list_zh.json"), help="录音清单 JSON")
ap.add_argument("--out", default="ref/raw", help="录音保存到哪个文件夹")
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--lang", choices=["zh", "en"], help="录音的语言，默认用清单里写的")
ap.add_argument("--asr", default="mlx-community/whisper-large-v3-turbo", help="Whisper 模型")
ap.add_argument("--no-asr", action="store_true", help="不做文字核对")
ap.add_argument("--next-url", help="必录完成后显示的本地页面路径，如 /?next=reference")
A = ap.parse_args()
if A.next_url and (not A.next_url.startswith("/") or A.next_url.startswith("//")
                    or "\\" in A.next_url or any(ord(c) < 32 for c in A.next_url)):
    ap.error("--next-url 必须是同一站点的路径，如 /?next=reference")

OUT = Path(A.out).expanduser().resolve()
OLD, ORIG = OUT / "_old", OUT / "_orig"
STATE, SKIPS = OUT / "takes.json", OUT / "skipped.json"
PORT = A.port

lock = threading.Lock()
jobs = queue.Queue()
retry_whisper = threading.Event()
takes, skipped = {}, set()
checking = set()
asr_note = {"status": "off" if A.no_asr else "loading"}


# ---------- 清单 ----------

def load_list(path):
    cfg = json.loads(Path(path).read_text("utf-8"))
    lang = A.lang or cfg.get("lang", "zh")
    th = {**DEFAULT_TH, **cfg.get("thresholds", {})}
    places = cfg.get("places", {})
    items, slots, groups, keys = [], {}, {}, set()
    place = cfg.get("default_place")
    for raw in cfg["items"]:
        it = dict(raw)
        k, typ = it.get("key", ""), it.get("type", "")
        if not KEY_RE.match(k) or k in keys:
            sys.exit(f"清单里的 key 不对或重复：{k!r}（字母开头，只用字母、数字和 -，最多 24 个字符）")
        if typ not in TYPES:
            sys.exit(f"{k}：type 只能是 {', '.join(TYPES)}")
        keys.add(k)
        place = it.get("place", place)          # 不写 place 就沿用上一条的地点（清单顺序就是录音顺序）
        it["place"] = place
        it["place_label"] = places.get(place, {}).get("label", place or "") if place else ""
        it["place_note"] = places.get(place, {}).get("note", "") if place else ""
        it["expect"] = places.get(place, {}).get("expect", []) if place else []
        if typ == "env":
            g = it.setdefault("group", k)
            if "text" not in it and g in groups:
                it["text"] = groups[g]
            if not it.get("text"):
                sys.exit(f"{k}：env 条目要有 text，或者和同一 group 里前面的条目共用 text")
            if g in groups and groups[g] != it["text"]:
                sys.exit(f"{k}：同一 group（{g}）的 env 条目，text 必须完全一样")
            groups.setdefault(g, it["text"])
        if typ == "read" and not (it.get("text") or it.get("lines")):
            sys.exit(f"{k}：read 条目要有 text 或 lines")
        if typ == "free" and not it.get("prompts"):
            sys.exit(f"{k}：free 条目要有 prompts")
        if typ == "read" and it.get("lines"):
            ss = [{"n": i + 1, "text": t} for i, t in enumerate(it["lines"])]
        elif typ == "free":
            ss = [{"n": i + 1, "prompt": p} for i, p in enumerate(it["prompts"])]
        elif typ == "import":
            ss = [{"n": 1}]
        else:
            n = int(it.get("takes", 3 if typ == "read" else 1))
            ss = [{"n": i + 1, **({"text": it["text"]} if typ in ("read", "env") else {})} for i in range(n)]
        if not 1 <= len(ss) <= 20:
            sys.exit(f"{k}：每个条目 1 到 20 条")
        it.setdefault("min_sec", {"room": 5, "free": 25, "import": 5}.get(typ, 3 if it.get("lines") else 7))
        for s in ss:
            s["id"] = f"{k}_{s['n']}"
            slots[s["id"]] = {"item": it, **s}
        it["slots"] = ss
        items.append(it)
    if not any(i["type"] == "room" for i in items):
        print("提示：清单里没有 room 条目，页面就量不了房间底噪", file=sys.stderr)
    return cfg, lang, th, places, items, slots


CFG, LANG, TH, PLACES, ITEMS, SLOTS = load_list(A.list)
REQUIRED = {name for name, slot in SLOTS.items() if not slot["item"].get("optional")}


def load_state():
    try:
        if STATE.exists():
            saved = json.loads(STATE.read_text("utf-8"))
            takes.update({name: row for name, row in saved.items() if name in SLOTS and isinstance(row, dict)})
        if SKIPS.exists():
            skipped.update(json.loads(SKIPS.read_text("utf-8")))
    except (OSError, ValueError, AttributeError, TypeError) as e:
        print(f"读取录音状态失败，将用现有 WAV 恢复进度：{e}", file=sys.stderr, flush=True)


def save_state():
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(takes, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(STATE)
    SKIPS.write_text(json.dumps(sorted(skipped), ensure_ascii=False), "utf-8")


def wav_signature(path):
    try:
        info = path.stat()
        if path.is_file():
            return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except OSError:
        pass
    return None


@lru_cache(maxsize=128)
def compatible_wav(path, signature):
    if signature is None:
        return False
    try:
        with path.open("rb") as audio_file:
            header = audio_file.read(12)
        if (header[:4] != b"RIFF" or header[8:] != b"WAVE"
                or int.from_bytes(header[4:8], "little") + 8 > signature[1]):
            return False
        with sf.SoundFile(path) as wav:
            if wav.format not in {"WAV", "WAVEX"} or wav.subtype not in WAV_SUBTYPES or not wav.frames:
                return False
            wav.seek(wav.frames - 1)
            return len(wav.read(1)) == 1
    except (OSError, RuntimeError, ValueError):
        return False


def recording_path(name):
    return OUT / f"{name}.wav"


def is_playable(path):
    return compatible_wav(path, wav_signature(path))


# ---------- 测量 ----------

def frames_db(y, sr, win):
    hop = max(1, int(win * sr))
    n = max(1, len(y) // hop)
    y = np.pad(y, (0, max(0, n * hop - len(y))))
    return 20 * np.log10(np.sqrt(np.mean(y[: n * hop].reshape(n, hop) ** 2, axis=1)) + 1e-9)


def read_mono(path):
    y, sr = sf.read(path, dtype="float32", always_2d=True)
    ch = y.shape[1]
    if ch > 1:  # 两边差不多就混成单声道，一边没声音就取响的那一边（和 ref_prep.py 一样）
        rms = np.sqrt((y ** 2).mean(0))
        c = np.corrcoef(y.T)[0, 1] if rms.min() > 1e-6 else 0
        y = y.mean(1) if c > 0.9 else y[:, int(rms.argmax())]
    else:
        y = y[:, 0]
    return y, sr, ch


def tail_drop(y, sr):
    """字尾掉得快不快：每次从说话落进停顿，看接下来 120 毫秒里电平最多掉多少分贝，取中位数。
    干的人声大约 17 dB，混响重的房间只剩 3 dB 左右（数字来自 ref_prep.py 的实测）。"""
    db = frames_db(y, sr, 0.01)
    hi = np.percentile(db, 90) - 12
    drops = [db[i - 1] - db[i:i + 12].min() for i in range(1, len(db) - 13) if db[i - 1] >= hi > db[i]]
    return round(float(np.median(drops)), 1) if drops else None


def room_floor(place):
    """这个地点录过的房间声（取清单里同一地点最后一个 room 条目里最新的那条）"""
    best = None
    for it in ITEMS:
        if it["type"] == "room" and it["place"] == place:
            for s in it["slots"]:
                t = takes.get(s["id"])
                if (t and "floor_median_db" in t and is_playable(recording_path(s["id"]))
                        and (best is None or t["stamp"] > best[1]["stamp"])):
                    best = (s["id"], t)
    return {"slot": best[0], "median_db": best[1]["floor_median_db"]} if best else None


def units(text):
    """念的字数：中文一个字算一个，英文一个词算一个，一串数字算一个"""
    return len(re.findall(r"[一-鿿]", text)) + len(re.findall(r"[A-Za-z]+|\d+", text))


def analyze_room(y, sr, it):
    cut = int(0.3 * sr)                       # 去掉头尾各 0.3 秒，避开按键声
    core = y[cut:-cut] if len(y) > 4 * cut else y
    db = frames_db(core, sr, 0.05)
    med, p10, p90 = (float(np.percentile(db, q)) for q in (50, 10, 90))
    if med < TH["floor_quiet"]:
        verdict = "quiet"
    elif med < TH["floor_ok"]:
        verdict = "ok"
    else:
        verdict = "noisy"
    warnings, notes = [], []
    noisy_ok = "noise" in it["expect"]
    if verdict == "noisy":
        (notes if noisy_ok else warnings).append("noisy")
    if p90 - med > 10:
        warnings.append("events")
    if len(y) / sr < it["min_sec"]:
        warnings.append("short")
    return {
        "kind": "room",
        "duration": round(len(y) / sr, 2),
        "sample_rate": sr,
        "floor_median_db": round(med, 1),
        "floor_p10_db": round(p10, 1),
        "floor_p90_db": round(p90, 1),
        "verdict": verdict,
        "pass": verdict != "noisy",
        "thresholds": {k: TH[k] for k in ("floor_quiet", "floor_ok", "snr_min")},
        "warnings": warnings,
        "notes": notes,
    }


def analyze_voice(y, sr, it, text):
    db = frames_db(y, sr, 0.05)
    peak = float(20 * np.log10(np.abs(y).max() + 1e-9))
    floor, speech = float(np.percentile(db, 10)), float(np.percentile(db, 90))
    snr = speech - floor
    room = room_floor(it["place"]) if it["place"] else None
    snr_room = speech - room["median_db"] if room else None
    td = tail_drop(y, sr)
    on = np.where(db > speech - 25)[0]
    active = (on[-1] - on[0] + 1) * 0.05 if len(on) else 0
    rate = round(units(text) / active, 2) if text and active > 1 else None
    expect = it["expect"]
    warnings, notes = [], []
    if peak > TH["peak_max"]:
        warnings.append("clip")
    elif peak < TH["peak_min"]:
        warnings.append("quiet")
    if floor > TH["floor_ok"] or min(snr, snr_room if snr_room is not None else snr) < TH["snr_min"]:
        (notes if "noise" in expect else warnings).append("noise")
    if td is not None and td < TH["tail_drop_min"]:
        (notes if "echo" in expect else warnings).append("echo")
    if len(y) / sr < it["min_sec"]:
        warnings.append("short")
    return {
        "kind": "voice",
        "duration": round(len(y) / sr, 2),
        "sample_rate": sr,
        "peak_db": round(peak, 1),
        "clipped": int((np.abs(y) >= 0.999).sum()),
        "floor_db": round(floor, 1),
        "speech_db": round(speech, 1),
        "snr_db": round(snr, 1),
        "room": room,
        "snr_room_db": round(snr_room, 1) if snr_room is not None else None,
        "tail_drop_db": td,
        "rate": rate,
        "warnings": warnings,
        "notes": notes,
    }


def analyze(path, slot):
    y, sr, ch = read_mono(path)
    if len(y) < sr * 0.5:
        raise ValueError("录音不到半秒")
    it = slot["item"]
    res = analyze_room(y, sr, it) if it["type"] == "room" else analyze_voice(y, sr, it, slot.get("text", ""))
    res["channels"] = ch
    return res


# ---------- 文字比对 ----------

DIG = "零一二三四五六七八九"


def _lt10000(n, lead):
    s, zero = "", False
    for v, u in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d = n // v % 10
        if d:
            if zero:
                s += "零"
            zero = False
            s += ("" if (v == 10 and d == 1 and not s and lead) else DIG[d]) + u
        elif s:
            zero = True
    return s or "零"


def zh_int(n):
    if n >= 10 ** 8:
        return "".join(DIG[int(c)] for c in str(n))
    if n >= 10 ** 4:
        hi, lo = divmod(n, 10 ** 4)
        return _lt10000(hi, True) + "万" + (("零" if lo < 1000 else "") + _lt10000(lo, False) if lo else "")
    return _lt10000(n, True)


def zh_num(m):
    a, b = (m.group(1).split(".") + [""])[:2]
    a = a.replace(",", "")
    s = zh_int(int(a)) + ("点" + "".join(DIG[int(c)] for c in b) if b else "")
    return s


ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def spell(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + "hundred" + ("and" + spell(n % 100) if n % 100 else "")
    if n < 10 ** 6:
        return spell(n // 1000) + "thousand" + (spell(n % 1000) if n % 1000 else "")
    return str(n)


def norm(s):
    """比对前统一写法：阿拉伯数字换成汉字（英文换成单词），去掉标点和空格，大小写不分"""
    s = s.lower()
    if LANG == "en":
        s = re.sub(r"\d[\d,]*", lambda m: spell(int(m.group().replace(",", ""))), s)
        return re.sub(r"[^\w]", "", s)
    s = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*%", lambda m: "百分之" + zh_num(m), s)
    s = re.sub(r"(\d[\d,]*(?:\.\d+)?)", zh_num, s)
    s = s.replace("两", "二").replace("〇", "零")
    return re.sub(r"[^\w]", "", s)


try:
    from pypinyin import lazy_pinyin, Style
except ImportError:
    lazy_pinyin = None


def same_sound(a, b):
    """同音不同字（水汽/水气、他/她/它）是识别模型的写法问题，不是念错"""
    return bool(lazy_pinyin and a and b and lazy_pinyin(a, style=Style.TONE3) == lazy_pinyin(b, style=Style.TONE3))


def compare(want_text, heard):
    want, got = norm(want_text), norm(heard)
    sm = difflib.SequenceMatcher(None, want, got, autojunk=False)
    diffs = [{"want": want[a:b], "heard": got[c:d]} for tag, a, b, c, d in sm.get_opcodes() if tag != "equal"]
    if LANG == "zh":
        diffs = [d for d in diffs if not same_sound(d["want"], d["heard"])]
    if LANG == "en" and sm.ratio() >= 0.8:  # 英文里 Whisper 对数字和产品名有自己的写法，小差别不算错
        diffs = []
    return round(sm.ratio(), 3), diffs


def queue_check(name):
    take = takes[name]
    job = (name, take["stamp"])
    if take["type"] != "room" and take.get("asr", {}).get("status") != "done" and job not in checking:
        take["asr"] = {"status": "pending"}
        checking.add(job)
        jobs.put(job)


def queue_unchecked():
    for name in playable_takes():
        queue_check(name)


def whisper_worker():
    while True:
        try:
            import mlx_whisper
            from mlx_whisper.audio import SAMPLE_RATE
            from scipy.signal import resample_poly
            mlx_whisper.transcribe(np.zeros(16000, dtype=np.float32), path_or_hf_repo=A.asr, language=LANG)
        except Exception as e:
            with lock:
                asr_note.update(status="unavailable", reason="package" if isinstance(e, ImportError) else "model")
                for take in takes.values():
                    if take.get("asr", {}).get("status") == "pending":
                        take["asr"] = {"status": "unavailable"}
            print(f"文字核对暂不可用，可重试：{e}", file=sys.stderr, flush=True)
            retry_whisper.wait()
            retry_whisper.clear()
        else:
            with lock:
                asr_note.update(status="ready")
                asr_note.pop("reason", None)
                queue_unchecked()
            break

    while True:
        name, stamp = jobs.get()
        slot = SLOTS[name]
        path = recording_path(name)
        with lock:
            take = takes.get(name)
            if not take or take.get("stamp") != stamp or not is_playable(path):
                checking.discard((name, stamp))
                continue
            signature = wav_signature(path)
        try:
            audio, rate, _ = read_mono(path)
            if rate != SAMPLE_RATE:
                factor = gcd(rate, SAMPLE_RATE)
                audio = resample_poly(audio, SAMPLE_RATE // factor, rate // factor)
            res = mlx_whisper.transcribe(
                np.ascontiguousarray(audio, dtype=np.float32),
                path_or_hf_repo=A.asr,
                language=LANG,
                initial_prompt="以下是普通话的句子。" if LANG == "zh" else None,
                condition_on_previous_text=False,
            )
            heard = res["text"].strip()
            if slot.get("text"):
                ratio, diffs = compare(slot["text"], heard)
                asr = {"status": "done", "text": heard, "ratio": ratio, "diffs": diffs}
            else:
                asr = {"status": "done", "text": heard, "ratio": None, "diffs": []}
        except Exception as e:
            asr = {"status": "error", "error": str(e)[:200]}
        with lock:
            checking.discard((name, stamp))
            if name in takes and takes[name].get("stamp") == stamp and wav_signature(path) == signature:
                takes[name]["asr"] = asr
                save_state()


# ---------- 保存 ----------

def to_wav(src, dst):
    """导入的文件统一转成 WAV。soundfile 读得了就直接读；读不了（比如 iPhone 的 m4a）用 ffmpeg 或 macOS 自带的 afconvert"""
    try:
        data, sr = sf.read(src, always_2d=True)
        sf.write(dst, data, sr, subtype="PCM_24")
        return
    except Exception:
        pass
    if shutil.which("ffmpeg"):
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-c:a", "pcm_s24le", str(dst)]
    elif shutil.which("afconvert"):
        cmd = ["afconvert", "-f", "WAVE", "-d", "LEI24", str(src), str(dst)]
    else:
        raise RuntimeError("读不了这种格式，先转成 WAV 再导入")
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)


def take_stamp(now):
    return time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1_000_000) % 1_000_000:06d}"


def take_record(name, stats, stamp, source, signature):
    slot = SLOTS[name]
    it = slot["item"]
    status = asr_note["status"]
    if it["type"] == "room":
        status = "off"
    elif status in ("loading", "ready"):
        status = "pending"
    return {**stats, "stamp": stamp, "item": it["key"], "type": it["type"], "place": it["place"],
            "source": source, "ref_text": slot.get("text"), "file_signature": list(signature),
            "asr": {"status": status}}


def playable_takes():
    """按清单与实际录音恢复进度。调用者持有 lock。"""
    present = {}
    for name, slot in SLOTS.items():
        path = recording_path(name)
        signature = wav_signature(path)
        if not compatible_wav(path, signature):
            continue
        file_signature = list(signature)
        take = takes.get(name)
        if (not take or not {"stamp", "type", "duration"} <= take.keys()
                or take.get("file_signature", file_signature) != file_signature):
            try:
                stats = analyze(path, slot)
            except (OSError, RuntimeError, ValueError):
                continue
            take = take_record(name, stats, take_stamp(signature[2] / 1e9), "existing", signature)
            takes[name] = take
            if asr_note["status"] == "ready":
                queue_check(name)
        take.setdefault("file_signature", file_signature)
        present[name] = {**take, "playable": True}
    return present


def store(name, wav_tmp, orig=None):
    slot = SLOTS[name]
    if not is_playable(wav_tmp):
        raise ValueError("需要有声音数据的 WAV 文件")
    stats = analyze(wav_tmp, slot)
    target = recording_path(name)
    with lock:
        stamp = take_stamp(time.time())
        if target.exists():
            shutil.move(target, OLD / f"{name}_{stamp}.wav")
        wav_tmp.replace(target)
        if orig:
            shutil.move(orig, ORIG / f"{name}_{stamp}{orig.suffix}")
        if slot.get("text"):
            (OUT / f"{name}.txt").write_text(slot["text"] + "\n", "utf-8")
        takes[name] = take_record(name, stats, stamp, "import" if orig else "page", wav_signature(target))
        skipped.discard(slot["item"]["key"])
        if asr_note["status"] == "ready":
            queue_check(name)
        save_state()
        return {**takes[name], "playable": True}


def public_items():
    keep = ("key", "type", "title", "hint", "note", "feeds", "optional", "place", "place_label", "place_note",
            "label", "group", "min_sec", "expect", "auto_stop", "text", "lines", "slots")
    return [{k: it[k] for k in keep if k in it} for it in ITEMS]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def do_GET(self):
        if not self.host_ok():
            return self.send_json({"error": "bad host"}, 403)
        path = self.path.split("?")[0]
        if path == "/":
            return self.send_file(HERE / "index.html", "text/html; charset=utf-8")
        if path == "/api/state":
            with lock:
                saved = playable_takes()
                count = len(REQUIRED & saved.keys())
                state = {
                    "title": CFG.get("title", ""), "intro": CFG.get("intro", ""), "done": CFG.get("done", ""),
                    "lang": LANG, "ui": CFG.get("ui", LANG), "out": str(OUT), "port": PORT,
                    "thresholds": TH, "places": PLACES, "asr": dict(asr_note), "next_url": A.next_url,
                    "items": public_items(), "takes": saved, "skipped": sorted(skipped),
                    "progress": {"saved": count, "required": len(REQUIRED), "complete": count == len(REQUIRED)},
                }
            return self.send_json(state)
        m = re.match(r"^/api/audio/([A-Za-z0-9_-]+)$", path)
        if m and m[1] in SLOTS:
            audio = recording_path(m[1])
            if is_playable(audio):
                try:
                    return self.send_file(audio, "audio/wav")
                except FileNotFoundError:
                    pass
        self.send_json({"error": "not found"}, 404)

    def read_body(self, limit):
        try:
            size = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            return None
        if not 0 < size <= limit:
            return None
        return self.rfile.read(size)

    def do_PUT(self):
        # 自定义请求头会触发跨域预检，这个服务从不放行预检，所以浏览器里别的网站写不进来
        if not self.host_ok() or self.headers.get("X-Recorder") != "1":
            return self.send_json({"error": "forbidden"}, 403)
        path, _, query = self.path.partition("?")
        if path == "/api/asr/retry":
            with lock:
                status = asr_note["status"]
                if status == "unavailable":
                    asr_note.update(status="loading")
                    asr_note.pop("reason", None)
                    retry_whisper.set()
                elif status == "ready":
                    queue_unchecked()
                note = dict(asr_note)
            return self.send_json(note)
        m = re.match(r"^/api/skip/([A-Za-z0-9-]+)$", path)
        if m:
            body = self.read_body(10_000)
            if m[1] not in {i["key"] for i in ITEMS} or body is None:
                return self.send_json({"error": "bad request"}, 400)
            try:
                change = json.loads(body)
            except ValueError:
                return self.send_json({"error": "bad request"}, 400)
            if not isinstance(change, dict) or not isinstance(change.get("skip"), bool):
                return self.send_json({"error": "bad request"}, 400)
            with lock:
                (skipped.add if change["skip"] else skipped.discard)(m[1])
                save_state()
            return self.send_json({"skipped": sorted(skipped)})
        m = re.match(r"^/api/(take|import)/([A-Za-z0-9_-]+)$", path)
        if not m or m[2] not in SLOTS:
            return self.send_json({"error": "bad request"}, 400)
        body = self.read_body(MAX_BODY)
        if body is None:
            return self.send_json({"error": "bad request"}, 400)
        name = m[2]
        try:
            with tempfile.TemporaryDirectory(prefix=f".{name}.", dir=OUT) as directory:
                tmp = Path(directory) / "recording.wav"
                orig = None
                if m[1] == "take":
                    tmp.write_bytes(body)
                else:
                    ext = re.search(r"(?:^|&)ext=([A-Za-z0-9]{1,5})(?:&|$)", query)
                    orig = Path(directory) / f"source.{(ext[1] if ext else 'bin').lower()}"
                    orig.write_bytes(body)
                    to_wav(orig, tmp)
                result = store(name, tmp, orig)
        except Exception as e:
            return self.send_json({"error": f"读不了这段音频：{str(e)[:160]}"}, 400)
        return self.send_json(result)


if __name__ == "__main__":
    for d in (OUT, OLD, ORIG):
        d.mkdir(parents=True, exist_ok=True)
    load_state()
    if not A.no_asr:
        threading.Thread(target=whisper_worker, daemon=True).start()
    n = len(SLOTS)
    print(f"清单：{A.list}（{len(ITEMS)} 组，{n} 条）", flush=True)
    print(f"保存到：{OUT}", flush=True)
    print(f"打开 http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
