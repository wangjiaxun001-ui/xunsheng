"""Audio preparation and preview shared by the workbench and the direct voice command."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import numpy as np
import pyloudnorm as pyln
import soundfile as sf

TOOLS = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 24000
VOICE_FILES = ("ref.wav", "ref.txt", "voice.json", "like.npy", "voiceprint.npy", "reading.wav", "reading.txt")
EFFECTS = {"canyon": "空谷回响", "tape": "老录音机", "water": "水下说话"}
BLIND_TEXT = "同一个地方，站远一点看，你先看到整片颜色。走近两步，才会注意到边角的纹路。你要是想找细节，可以先换个位置，再慢慢看一遍。"
SPEECH = re.compile(r"[\w\u3400-\u9fff]", re.UNICODE)
SENTENCE = re.compile(r'(?:[。！？!?]+|\.(?=\s|$))[”」』’）)】"\']*')


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def playable(path):
    try:
        info = sf.info(path)
        if info.frames <= 0:
            return False
        with sf.SoundFile(path) as stream:
            stream.seek(info.frames - 1)
            return len(stream.read(1)) == 1
    except (OSError, ValueError, RuntimeError):
        return False


def valid_voice(path):
    return (
        path.is_dir()
        and (path / "voice.json").is_file()
        and (path / "ref.txt").is_file()
        and playable(path / "ref.wav")
    )


def copy_voice(source, target):
    target.mkdir(parents=True, exist_ok=False)
    for name in VOICE_FILES:
        if (source / name).is_file():
            shutil.copy2(source / name, target / name)
    if not valid_voice(target):
        raise ValueError("这组声音的参考录音或文字不完整。")


def tool_env():
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join((str(Path(sys.executable).parent), env.get("PATH", "")))
    env.setdefault("TOKENIZERS_PARALLELISM", "false")
    return env


def run_tool(tool, args, log):
    env = tool_env()
    with log.open("a", encoding="utf-8") as output:
        print(f"\n{tool}", file=output, flush=True)
        subprocess.run([sys.executable, "-u", str(TOOLS / tool), *map(str, args)],
                       stdout=output, stderr=subprocess.STDOUT, env=env, check=True)


def parse_draft(text):
    """Keep the draft's words, with whitespace used only as a reading boundary."""
    parts = []
    for paragraph in re.split(r"\n[ \t]*\n+", text.replace("\r\n", "\n").replace("\r", "\n").strip()):
        for line in paragraph.splitlines():
            start = 0
            for match in SENTENCE.finditer(line):
                piece = line[start:match.end()].strip()
                if piece and SPEECH.search(piece):
                    parts.append({"text": piece, "turn": False})
                start = match.end()
            remainder = line[start:].strip()
            if remainder and SPEECH.search(remainder):
                parts.append({"text": remainder, "turn": False})
            elif remainder and parts:
                parts[-1]["text"] += remainder
        if parts:
            parts[-1]["turn"] = True
    return parts


def draft_check(text):
    parts = parse_draft(text)
    if not parts:
        raise ValueError("请先贴上要念的文稿。")
    tips = []
    for index, part in enumerate(parts, 1):
        line = part["text"]
        for phrase in re.split(r"[，。！？；：、,.!?;:]", line):
            if len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9]+", phrase)) > 22:
                tips.append(f"第 {index} 句一口气较长，可以先听哪里需要换气。")
                break
        if re.search(r"\d|[A-Z]{2,}", line):
            tips.append(f"第 {index} 句有数字或缩写，试听时留意读法。")
        if re.search(r"【[^】]*】|\bTODO\b|待补", line):
            tips.append(f"第 {index} 句有像备注的文字，确认是否也要读出来。")
        if any(not char.isascii() and "\u3400" <= char <= "\u9fff" and ord(char) < 0x4e00 for char in line):
            tips.append(f"第 {index} 句可能有人名或生僻字，可以重点回听。")
    return {"sentences": len(parts), "tips": list(dict.fromkeys(tips))[:10]}


def prepare_blind(project, recorder, text, progress, version):
    raw = project / "ref" / "raw"
    work = project / "reference-audition" / version
    work.mkdir(parents=True, exist_ok=True)
    items = recorder["items"]
    groups = []
    for item in items:
        texts = {slot.get("text") for slot in item["slots"]}
        if item["type"] in ("read", "env") and len(texts) == 1 and None not in texts and not item.get("lines"):
            groups.append({**item, "text": next(iter(texts))})
    checks = [
        raw / f"{slot['id']}.wav" for item in items
        if item["type"] == "read" and (item.get("lines") or len({s.get("text") for s in item["slots"]}) > 1)
        for slot in item["slots"] if slot["id"] in recorder["takes"]
    ]
    checks = [path for path in checks if playable(path)]
    if not groups:
        raise ValueError("录音清单里没有可用的声音参考。")
    draft = work / "试听稿.txt"
    draft.write_text(text.strip() + "\n", encoding="utf-8")
    choices, sources = [], {}
    for index, item in enumerate(groups, 1):
        label = item["title"]
        progress(f"正在准备第 {index}/{len(groups)} 种读法")
        folder = work / item["key"]
        folder.mkdir(exist_ok=True)
        transcription = folder / "参考文字.txt"
        transcription.write_text(
            re.sub(r"([。！？])(?=.)", r"\1\n", item["text"]).strip() + "\n",
            encoding="utf-8",
        )
        clips = [raw / f"{slot['id']}.wav" for slot in item["slots"]]
        try:
            run_tool("ref_prep.py", [*clips, "--script", transcription, "--out", folder,
                     "--lang", recorder["lang"], "--top", "1"], work / "准备日志.txt")
        except subprocess.CalledProcessError as exc:
            raise ValueError(f"「{label}」的参考还没准备好。可以重试，或回录音页检查这一组。") from exc
        if not playable(folder / "ref.wav"):
            raise ValueError(f"「{label}」没有选出可用的参考。可以回录音页补录这一组。")
        rendered = folder / "preview"
        voice = folder / "voice"
        controls = ["--like", *checks] if checks else []
        run_tool("voice.py", [draft, rendered, "--ref", folder / "ref.wav", "--lang",
                 recorder["lang"], "--takes", "1", "--plain-script", "--save-voice", voice,
                 *controls], work / "准备日志.txt")
        key = f"{label.replace('__', ' ')}__qwen__{item['key']}"
        choices.append(f"{key}={rendered}")
        sources[key] = {"path": str(voice.relative_to(project)), "scene": label}

    progress("正在把试听候选的音量拉齐")
    staged = work / "round-build"
    if staged.exists():
        shutil.rmtree(staged)
    real = ["--real", checks[0]] if checks else []
    run_tool("audition/make_round.py", [staged, *choices, "--text", draft, *real],
             work / "准备日志.txt")
    write_json(staged / "voices.json", sources)
    target = project / "blind-rounds" / version
    target.parent.mkdir(exist_ok=True)
    if target.exists():
        raise ValueError("盲听已准备好，可以打开盲听页。")
    staged.replace(target)


def talk_edges(audio):
    hop = SAMPLE_RATE // 100
    if len(audio) < hop * 4:
        return 0, len(audio)
    frames = audio[:len(audio) // hop * hop].reshape(-1, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    level = 20 * np.log10(rms / (np.percentile(rms, 95) + 1e-9))
    sustained = np.flatnonzero(np.convolve(level > -39, np.ones(3), "valid") == 3)
    tails = np.flatnonzero(level > -46)
    if not len(sustained) or not len(tails):
        return 0, len(audio)
    start = max(0, int(sustained[0]) - 1) * hop
    end = min(len(audio), (int(tails[-1]) + 1) * hop)
    return start, max(start + 1, end)


def tighten_quiet_pauses(y, reading):
    """只缩短连续的安静区间，给两端的字音留出余量。"""
    hop = SAMPLE_RATE // 200
    frames = y[:len(y) // hop * hop].reshape(-1, hop)
    if not len(frames):
        return y
    level = np.sqrt(np.mean(frames * frames, axis=1))
    quiet = level < np.percentile(level, 95) * 0.012
    spans = np.flatnonzero(np.diff(np.r_[False, quiet, False])).reshape(-1, 2)
    pieces, start = [], 0
    fade = round(.004 * SAMPLE_RATE)
    weight = np.sin(np.linspace(0, np.pi / 2, fade)) ** 2
    for left, right in spans:
        seconds = (right - left) * hop / SAMPLE_RATE
        if seconds < .11 or left < 4 or right > len(frames) - 4:
            continue
        keep = reading["short_pause"] if seconds < .21 else reading["long_pause"]
        margin = round((keep * SAMPLE_RATE + fade) / 2)
        end = left * hop + margin
        resume = right * hop - margin
        pieces.extend((y[start:end-fade], y[end-fade:end]*(1-weight) + y[resume:resume+fade]*weight))
        start = resume + fade
    return np.concatenate([*pieces, y[start:]]) if pieces else y


def mix_preview(folder, parts, rhythm, reading=None):
    clips, loudness = [], []
    for n in range(1, len(parts) + 1):
        path = folder / "lines" / f"L{n:03}.wav"
        y, rate = sf.read(path, dtype="float32", always_2d=True)
        if rate != SAMPLE_RATE or not len(y):
            raise ValueError(f"第 {n} 句的音频格式有问题。")
        y = y.mean(axis=1)
        first, last = talk_edges(y)
        a = max(0, first - round((.018 if reading else .036) * rate))
        b = min(len(y), last + round((.022 if reading else .052) * rate))
        lead, tail = (first - a) / rate, (b - last) / rate
        y = y[a:b].copy()
        if reading:
            y = tighten_quiet_pauses(y, reading)
        fade = min(len(y) // 2, round(rate * 0.004))
        if fade:
            ramp = np.sin(np.linspace(0, np.pi / 2, fade)) ** 2
            y[:fade] *= ramp
            y[-fade:] *= ramp[::-1]
        peak = float(np.abs(y).max())
        if peak < 1e-6:
            raise ValueError(f"第 {n} 句没有可试听的声音。")
        meter = pyln.Meter(rate, block_size=min(0.4, len(y) / rate))
        level = float(meter.integrated_loudness(y))
        if not math.isfinite(level):
            level = float(20 * np.log10(np.sqrt(np.mean(y * y))))
        clips.append((y, lead, tail))
        loudness.append((level, float(20 * np.log10(peak))))

    target = min(-23.5, *(level - 2 - peak for level, peak in loudness))
    output = [np.zeros(round(SAMPLE_RATE * .10), dtype=np.float32)]
    gaps = []
    for i, (audio, _, trailing) in enumerate(clips):
        output.append(audio * 10 ** ((target - loudness[i][0]) / 20))
        if i + 1 == len(clips):
            continue
        next_head = clips[i + 1][1]
        shift = parts[i]["turn"] or re.search(r"欢迎来到|本期为你", parts[i]["text"])
        shift = shift or re.match(r"^(?:[0-9〇零一二三四五六七八九]{4})年", parts[i + 1]["text"])
        desired = (.30 if shift else .18) if rhythm == "compact" else (.46 if shift else .29)
        if reading:
            shift = shift or re.match(r"^(?:欢迎来到|但真正|之后[，,])", parts[i + 1]["text"])
            desired = reading["turn_gap"] if shift else reading["sentence_gap"]
        inserted = max(0, round((desired - trailing - next_head) * SAMPLE_RATE))
        output.append(np.zeros(inserted, dtype=np.float32))
        gaps.append(round(trailing + next_head + inserted / SAMPLE_RATE, 3))
    output.append(np.zeros(round(SAMPLE_RATE * .29), dtype=np.float32))
    y = np.concatenate(output)
    temp = folder / ".sample.wav"
    sf.write(temp, y, SAMPLE_RATE, subtype="PCM_24")
    temp.replace(folder / "sample.wav")
    return round(len(y) / SAMPLE_RATE, 2), gaps


def review_rank(row):
    return (round(row.get("ratio", 0), 3),
            row.get("end_db", 0) <= -30 and row.get("decay_ms", 0) >= 25)


def render_preview(text, folder, voice, rhythm, progress):
    folder.mkdir(parents=True, exist_ok=True)
    parts = parse_draft(text)
    draft = folder / "朗读用稿.txt"
    draft.write_text("".join(part["text"] + "\n" for part in parts), encoding="utf-8")
    config = read_json(voice / "voice.json", {})
    if not valid_voice(voice):
        raise ValueError("找不到这组声音的参考录音。")
    progress("正在按文稿逐句配音")
    language = "zh" if re.search(r"[\u3400-\u9fff]", text) else (
        "en" if re.search(r"[A-Za-z]", text) else config.get("lang", "zh"))
    base = [draft, folder, "--voice", voice, "--lang", language,
            "--plain-script", "--takes", "4"]
    run_tool("voice.py", base, folder / "试听日志.txt")
    infos = [
        (i, read_json(folder / "lines" / f"L{i:03}.json", {}))
        for i in range(1, len(parts) + 1)
    ]
    retry = [i for i, row in infos if review_rank(row) != (1.0, True)]
    if retry and not (folder / "补配完成.json").is_file():
        progress(f"有 {len(retry)} 句需要复核，正在单独补配")
        extra = folder / "补配"
        run_tool("voice.py", [draft, extra, "--voice", voice, "--lang", language, "--plain-script", "--only",
                 ",".join(map(str, retry)), "--takes", "2"], folder / "试听日志.txt")
        for i, row in infos:
            if i not in retry:
                continue
            stem = f"L{i:03}"
            newer = read_json(extra / "lines" / f"{stem}.json", {})
            if review_rank(newer) > review_rank(row):
                for ext in ("wav", "json"):
                    shutil.copy2(extra / "lines" / f"{stem}.{ext}", folder / "lines" / f"{stem}.{ext}")
        write_json(folder / "补配完成.json", {"lines": retry})

    progress("正在调齐音量和句子间的气口")
    reading = config.get("reading")
    duration, gaps = mix_preview(folder, parts, rhythm, reading if rhythm == "compact" else None)
    warnings = []
    for n in range(1, len(parts) + 1):
        row = read_json(folder / "lines" / f"L{n:03}.json", {})
        score, tail_ok = review_rank(row)
        if score < 1.0:
            warnings.append(f"第 {n} 句的字音有疑问，建议回听。「{row.get('heard', '')[:80]}」")
        if not tail_ok:
            warnings.append(f"第 {n} 句的收尾值得回听。")
    result = {"seconds": duration, "gaps": gaps, "warnings": warnings}
    if reading:
        result["reading"] = reading["name"]
    write_json(folder / "preview.json", result)


def finalize(folder):
    target = folder / "narration.wav"
    temp = folder / ".narration.wav"
    source = folder / "sample.wav"
    base = ["ffmpeg", "-v", "info", "-nostdin", "-y", "-i", str(source), "-af"]

    def analyze(args, output):
        result = subprocess.run([*base, args, *output], capture_output=True, text=True, env=tool_env(), check=True)
        text = result.stderr
        return json.loads(text[text.rindex("{"):text.rindex("}") + 1])

    recipe = "loudnorm=I=-14:TP=-1.6:LRA=7:print_format=json"
    before = analyze(recipe, ["-f", "null", "-"])
    opts = ":".join(f"measured_{short}={before[f'input_{short.lower()}']}"
                    for short in ("I", "TP", "LRA", "thresh"))
    after = analyze(f"{recipe}:{opts}:offset={before['target_offset']}:linear=true",
                    ["-ar", "48000", "-c:a", "pcm_s24le", str(temp)])
    measured = analyze_export(temp)
    if measured["loudness_lufs"] < -14.35:
        limited = folder / ".limited.wav"
        boost = -14 - measured["loudness_lufs"]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-nostdin", "-i", str(temp), "-af",
                        f"aresample=96000,volume={boost:.3f}dB,"
                        "alimiter=limit=0.80:attack=2:release=55:level=0:latency=1",
                        "-ar", "48000", "-c:a", "pcm_s24le", str(limited)],
                       env=tool_env(), check=True, capture_output=True)
        retest = analyze_export(limited)
        if retest["true_peak_dbtp"] <= -1.45 and retest["loudness_lufs"] > measured["loudness_lufs"]:
            limited.replace(temp)
            measured = retest
        else:
            limited.unlink()
    if measured["true_peak_dbtp"] > -1.45 or not playable(temp):
        raise ValueError("成品音量检查没有通过，可以返回试听后重新导出。")
    write_json(folder / "导出检查.json", {**measured, "filter": after["normalization_type"]})
    temp.replace(target)
    return measured


def analyze_export(path):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-i", str(path), "-af",
                             "loudnorm=I=-14:TP=-1.6:LRA=7:print_format=json", "-f", "null", "-"],
                            capture_output=True, text=True, env=tool_env(), check=True)
    log = result.stderr
    values = json.loads(log[log.rindex("{"):log.rindex("}") + 1])
    out = {"loudness_lufs": float(values["input_i"]), "true_peak_dbtp": float(values["input_tp"])}
    if not all(math.isfinite(value) for value in out.values()):
        raise ValueError("音频没有通过响度测量。")
    return out


def main():
    parser = argparse.ArgumentParser(description="用已经选好的声音生成朗读试听")
    parser.add_argument("--voice", type=Path, help="指定声音包；省略时使用寻声已保存的默认声音")
    parser.add_argument("--draft", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rhythm", choices=("compact", "natural"), default="compact")
    args = parser.parse_args()
    text = args.draft.read_text(encoding="utf-8-sig")
    draft_check(text)
    voice = args.voice
    if voice is None:
        library = Path.home() / ".local/share/kaikou/voices"
        name = read_json(library / "default.json", {}).get("name")
        if not name or Path(name).name != name or not valid_voice(library / name):
            parser.error("还没有可用的默认声音。先在寻声工作台选好声音，或用 --voice 指定。")
        voice = library / name
    render_preview(text, args.out.resolve(), voice.resolve(), args.rhythm, print)
    print(args.out.resolve() / "sample.wav")


if __name__ == "__main__":
    main()
