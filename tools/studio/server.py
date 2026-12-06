#!/usr/bin/env python3
"""Local step-by-step workbench for 寻声."""
import argparse
import fcntl
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from pipeline import (
    BLIND_TEXT, EFFECTS, TOOLS, copy_voice, draft_check, finalize, playable,
    prepare_blind, read_json, render_preview, run_tool, valid_voice, write_json,
)

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / ".local" / "share" / "kaikou"
MAX_BODY = 80 * 1024 * 1024
CHILDREN = {"record": "recorder/server.py", "listen": "audition/server.py"}


def voice_name(value):
    if not isinstance(value, str):
        raise ValueError("请填写声音名字。")
    name = value.strip()
    if not name or len(name) > 50 or name.startswith(".") or re.search(r"[/\\\x00-\x1f]", name):
        raise ValueError("请填写一个好记的名字，名字里不用放斜线。")
    return name


def register_voice(source, voices, name, rhythm, scene=""):
    name = voice_name(name)
    voices.mkdir(parents=True, exist_ok=True)
    target = voices / name
    if target.exists():
        raise ValueError("这个名字已经有声音了，可以换个名字。")
    if not valid_voice(source):
        raise ValueError("这组声音的参考文件不完整。")
    with TemporaryDirectory(dir=voices) as temp:
        staged = Path(temp) / "voice"
        copy_voice(source, staged)
        write_json(staged / "profile.json", {"rhythm": rhythm, "scene": scene})
        staged.replace(target)
    write_json(voices / "default.json", {"name": name})
    return target


def local_request(port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type", "application/octet-stream"), response.read()
    finally:
        connection.close()


class Studio:
    def __init__(self, project, voices, recording_list):
        self.project = project
        self.voices = voices
        self.recording_list = recording_list
        self.state_file = project / ".studio.json"
        self.state = read_json(self.state_file, {"stage": "home"})
        self.lock = threading.RLock()
        self.children = {}
        self.job = None

    def save(self):
        write_json(self.state_file, self.state)

    def profile_list(self):
        preferred = read_json(self.voices / "default.json", {}).get("name")
        if not self.voices.is_dir():
            return []
        return sorted(
            ({"name": p.name, "default": p.name == preferred} for p in self.voices.iterdir()
             if not p.name.startswith(".") and valid_voice(p)),
            key=lambda entry: (not entry["default"], entry["name"]),
        )

    def voice_path(self):
        voice = self.state.get("voice")
        if not voice:
            raise ValueError("请选择一组声音。")
        if voice.get("saved"):
            path = self.voices / voice_name(voice["name"])
        else:
            path = (self.project / voice["source"]).resolve()
            if not path.is_relative_to(self.project):
                raise ValueError("找不到本次选中的声音。")
        if not valid_voice(path):
            raise ValueError("找不到这组声音的参考文件，可以重新选择。")
        return path

    def render_folder(self):
        revision = self.state.get("revision")
        return self.project / "renders" / revision if revision else None

    def clear_render(self):
        self.state.pop("revision", None)
        self.state.pop("confirmed", None)

    def blind_folder(self):
        version = self.state.get("blind_version")
        return self.project / "blind-rounds" / version if version else self.project / "blind"

    def stop_child(self, name):
        if name in self.children:
            _, child = self.children.pop(name)
            if child.poll() is None:
                child.terminate()

    def navigate(self, target):
        if target == "recording":
            self.start_child("record")
            self.state["stage"] = target
            return "/record/"
        if target == "blind":
            if not (self.blind_folder() / "voices.json").is_file():
                raise ValueError("先录好声音并准备盲听。已有常用声音可以直接去文稿页。")
            self.start_child("listen")
            self.state["stage"] = target
            return "/listen/"
        if target == "draft":
            if not self.state.get("voice"):
                raise ValueError("先在开始页选一个常用声音，或在盲听页选好声音。")
            self.voice_path()
        elif target == "preview":
            if not self.view()["sample"]:
                raise ValueError("先到文稿页检查稿子，再点「下一步，读一遍给我听」。")
        elif target == "final":
            if not self.view()["final"]:
                raise ValueError("先听一遍试听，合适后点「听着合适，确认定稿」。")
        elif target != "home":
            raise ValueError("找不到这一步，请选顶部的流程。")
        self.state["stage"] = target
        return None

    def view(self, go=None):
        folder = self.render_folder()
        sample = final = None
        voice = self.state.get("voice")
        if folder and (folder / "preview.json").is_file() and playable(folder / "sample.wav"):
            info = read_json(folder / "preview.json")
            sample = {"url": "/media/sample.wav", "seconds": info["seconds"], "warnings": info["warnings"]}
        if folder and self.state.get("confirmed") == self.state.get("revision") and playable(folder / "narration.wav"):
            info = read_json(folder / "导出检查.json", {})
            final = {
                "url": "/media/narration.wav", "seconds": round(wav_seconds(folder / "narration.wav"), 2),
                "loudness_lufs": info["loudness_lufs"], "true_peak_dbtp": info["true_peak_dbtp"],
                "effects": [{"name": title, "url": f"/media/{kind}.wav"} for kind, title in EFFECTS.items()
                            if playable(folder / "fx" / f"narration_{kind}.wav")],
            }
        return {
            "stage": self.state["stage"], "project": str(self.project), "voices": self.profile_list(),
            "voice": {k: voice.get(k) for k in ("name", "scene", "number", "saved")} if voice else None,
            "draft": self.state.get("draft", ""), "check": self.state.get("check"),
            "sample": sample, "final": final, "job": self.job.copy() if self.job else None,
            **({"go": go} if go else {}),
        }

    def start_child(self, name):
        with self.lock:
            if name in self.children:
                port, child = self.children[name]
                if child.poll() is None:
                    return port
            if name == "record":
                args = ["--list", str(self.recording_list), "--out", str(self.project / "ref" / "raw"),
                        "--next-url", "/?next=reference"]
            else:
                folder = self.blind_folder()
                if not (folder / "voices.json").is_file():
                    raise ValueError("先生成盲听版本。")
                args = [str(folder), "--next-url", "/?next=draft"]
            log = self.project / f"{name}-page.log"
            with socket.socket() as socket_handle:
                socket_handle.bind(("127.0.0.1", 0))
                port = socket_handle.getsockname()[1]
            with log.open("ab") as output:
                child = subprocess.Popen([sys.executable, "-u", str(TOOLS / CHILDREN[name]),
                                          *args, "--port", str(port)], stdout=output, stderr=subprocess.STDOUT)
            self.children[name] = port, child
            health = "/api/state" if name == "record" else "/api/round"
            for _ in range(65):
                if child.poll() is not None:
                    break
                try:
                    if local_request(port, "GET", health)[0] == 200:
                        return port
                except OSError:
                    pass
                time.sleep(.1)
            child.terminate()
            raise ValueError("录音或盲听页启动失败，可以重试。项目文件夹里有启动记录。")

    def stop_children(self):
        for _, child in self.children.values():
            if child.poll() is None:
                child.terminate()

    def child_state(self, name, path):
        status, _, body = local_request(self.start_child(name), "GET", path)
        if status != 200:
            raise ValueError("暂时读不到页面进度，请刷新后重试。")
        return json.loads(body)

    def record_state(self):
        data = self.child_state("record", "/api/state")
        if not data.get("progress", {}).get("complete"):
            raise ValueError("录音还没存齐。回录音页看看还有哪些条目。")
        return data

    def begin(self, label, work, next_stage, updates=None):
        self.job = {"label": label, "running": True, "error": None}

        def progress(message):
            with self.lock:
                self.job["label"] = message

        def run():
            try:
                work(progress)
                with self.lock:
                    if updates:
                        if "blind_version" in updates:
                            self.stop_child("listen")
                        self.state.update(updates)
                    self.state["stage"] = next_stage
                    if next_stage == "final":
                        self.state["confirmed"] = self.state["revision"]
                    self.save()
                    self.job = None
            except Exception as error:
                problem = (str(error) if isinstance(error, ValueError)
                           else "这一步没跑完。可以重试，项目文件夹里保留了日志。")
                print(f"{label}: {error}", file=sys.stderr, flush=True)
                with self.lock:
                    self.job = {"label": label, "running": False, "error": problem}

        threading.Thread(target=run, daemon=True).start()

    def action(self, body):
        if not isinstance(body, dict):
            raise ValueError("页面请求有误，请刷新后重试。")
        with self.lock:
            if self.job and self.job["running"]:
                raise ValueError("这一步正在处理，请稍等。")
            self.job = None
            action = body.get("action")
            step = self.state["stage"]
            go = None
            if action == "navigate":
                go = self.navigate(body.get("target"))
            elif action == "record" and step in ("home", "recording", "reference"):
                go = self.navigate("recording")
            elif action == "finished_recording":
                self.record_state()
                self.state["stage"] = "reference"
            elif action == "prepare" and step == "reference":
                text = body.get("text", "")
                if not isinstance(text, str):
                    raise ValueError("请填一小段试听文字。")
                text = text.strip() or BLIND_TEXT
                draft_check(text)
                data = self.record_state()
                checklist = self.recording_list.read_text(encoding="utf-8")
                # Keep saved blind rounds reusable across the default checklist's display-name change.
                if self.recording_list == TOOLS / "recorder/list_zh.json":
                    checklist = checklist.replace('"title": "寻声 · 参考录音"', '"title": "开口 · 参考录音"', 1)
                inputs = {"text": text, "list": checklist,
                          "takes": {key: value.get("stamp") for key, value in data["takes"].items()}}
                version = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True)
                                         .encode("utf-8")).hexdigest()[:20]
                target = self.project / "blind-rounds" / version
                if (target / "voices.json").is_file():
                    if target != self.blind_folder():
                        self.stop_child("listen")
                    self.state.update(stage="blind", blind_version=version)
                else:
                    self.begin("正在生成盲听版本",
                               lambda status: prepare_blind(self.project, data, text, status, version),
                               "blind", {"blind_version": version})
            elif action == "open_blind" and step == "blind":
                go = self.navigate("blind")
            elif action == "select_blind":
                choice = self.child_state("listen", "/api/round").get("picks", {})
                manifest = read_json(self.blind_folder() / "voices.json", {})
                selected = manifest.get(choice.get("chosen"))
                if not selected:
                    raise ValueError("先在盲听页选一个版本，再点下一步。")
                current = self.state.get("voice", {})
                if current.get("source") != selected["path"]:
                    path = (self.project / selected["path"]).resolve()
                    if not path.is_relative_to(self.project) or not valid_voice(path):
                        raise ValueError("找不到这组声音的参考文件，可以重新选择。")
                    self.state["voice"] = {"name": "本次声音", "source": selected["path"],
                                           "scene": selected["scene"], "number": choice["chosen_number"],
                                           "saved": False, "rhythm": "compact"}
                    self.clear_render()
                self.state["stage"] = "draft"
            elif action == "use_voice" and step in ("home", "draft"):
                name = voice_name(body.get("name"))
                path = self.voices / name
                if not valid_voice(path):
                    raise ValueError("找不到这组常用声音。")
                current = self.state.get("voice", {})
                if not current.get("saved") or current.get("name") != name:
                    settings = read_json(path / "profile.json", {})
                    self.state["voice"] = {"name": name, "scene": settings.get("scene", ""),
                                           "rhythm": settings.get("rhythm", "compact"), "saved": True}
                    self.clear_render()
                self.state["stage"] = "draft"
            elif action == "save_voice" and step in ("draft", "preview", "final"):
                voice = self.state.get("voice", {})
                name = voice_name(body.get("name"))
                register_voice(self.voice_path(), self.voices, name, voice["rhythm"], voice.get("scene", ""))
                voice.update(name=name, saved=True)
            elif action == "check" and step == "draft":
                text = body.get("text")
                if not isinstance(text, str):
                    raise ValueError("请先贴上文稿。")
                check = draft_check(text)
                if text != self.state.get("draft"):
                    self.clear_render()
                self.state.update(draft=text, check=check)
            elif action == "preview" and (step == "draft" or (step == "preview" and body.get("force") is True)):
                text = body.get("text")
                if not self.state.get("check") or text != self.state.get("draft"):
                    raise ValueError("文稿有更新。先点「检查文稿」，再生成试听。")
                voice = self.voice_path()
                rhythm = self.state["voice"]["rhythm"]
                reading_files = ("reading.wav", "reading.txt") if read_json(voice / "voice.json").get("reading") else ()
                revision = hashlib.sha256(text.encode("utf-8") + rhythm.encode()
                                          + (uuid4().bytes if body.get("force") is True else b"")
                                          + (voice / "ref.wav").read_bytes()
                                          + (voice / "ref.txt").read_bytes()
                                          + (voice / "voice.json").read_bytes()
                                          + b"".join((voice / f).read_bytes() for f in reading_files)).hexdigest()[:20]
                folder = self.project / "renders" / revision
                if (folder / "preview.json").is_file() and playable(folder / "sample.wav"):
                    self.state.update(stage="preview", revision=revision)
                else:
                    self.begin("正在生成试听",
                               lambda status: render_preview(text, folder, voice, rhythm, status), "preview",
                               {"revision": revision})
            elif action == "edit" and step in ("preview", "final"):
                self.state["stage"] = "draft"
            elif action == "confirm" and step == "preview" and self.view()["sample"]:
                folder = self.render_folder()
                self.begin("正在检查定稿音量", lambda _: finalize(folder), "final")
            elif action == "fx" and step == "final" and self.view()["final"]:
                folder = self.render_folder()
                self.begin("正在生成三种音效",
                           lambda _: run_tool("fx.py", ["all", folder / "narration.wav", folder / "fx"],
                                              folder / "音效日志.txt"), "final")
            else:
                raise ValueError("请按页面提示完成当前步骤。")
            self.save()
            return self.view(go)

    def media_path(self, name):
        with self.lock:
            folder = self.render_folder()
            if not folder:
                return None
            if name == "sample.wav":
                return folder / name
            if self.state.get("confirmed") != self.state.get("revision"):
                return None
            if name == "narration.wav":
                return folder / name
            if name.endswith(".wav") and name[:-4] in EFFECTS:
                return folder / "fx" / f"narration_{name}"
            return None


def wav_seconds(path):
    import soundfile as sf
    return sf.info(path).duration


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data, status=200):
        self.send_bytes(status, "application/json; charset=utf-8",
                        json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def local(self):
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            self.send_json({"error": "这个工作台只在本机打开。"}, 403)
            return False
        return True

    def media(self, filename):
        path = self.server.studio.media_path(filename)
        if not path or not path.is_file():
            self.send_json({"error": "还没有可播放的音频。"}, 404)
            return
        size = path.stat().st_size
        start, end = 0, size - 1
        byte_range = self.headers.get("Range")
        if byte_range:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", byte_range)
            if not match or not any(match.groups()):
                self.send_error(416)
                return
            lo, hi = match.groups()
            start = int(lo) if lo else max(0, size - int(hi))
            end = min(end, int(hi)) if lo and hi else end
            if start > end:
                self.send_error(416)
                return
        self.send_response(206 if byte_range else 200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        if byte_range:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with path.open("rb") as stream:
            stream.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = stream.read(min(remaining, 65536))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def proxy(self, method, body=None):
        path = urlsplit(self.path).path
        name, _, rest = path[1:].partition("/")
        if name not in CHILDREN or (rest and not rest.startswith("api/")):
            return False
        subpath = self.path[len(name) + 1:] or "/"
        port = self.server.studio.start_child(name)
        headers = {key: self.headers[key] for key in ("X-Recorder", "X-Audition", "Content-Type")
                   if key in self.headers}
        code, content_type, payload = local_request(port, method, subpath, body, headers)
        self.send_bytes(code, content_type, payload)
        return True

    def do_GET(self):
        if not self.local():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/":
                self.send_bytes(200, "text/html; charset=utf-8", (HERE / "index.html").read_bytes())
            elif path == "/api/state":
                with self.server.studio.lock:
                    self.send_json(self.server.studio.view())
            elif path.startswith("/media/"):
                self.media(path.rsplit("/", 1)[-1])
            elif path in ("/record", "/listen"):
                self.send_response(307)
                self.send_header("Location", path + "/")
                self.end_headers()
            elif not self.proxy("GET"):
                self.send_json({"error": "找不到这个页面。"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, ValueError) as error:
            self.send_json({"error": str(error)}, 400)

    def read_body(self, limit):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= limit:
            raise ValueError("提交的内容为空或太大。")
        return self.rfile.read(size)

    def do_POST(self):
        if not self.local():
            return
        if self.path != "/api/action" or self.headers.get("X-Kaikou") != "1":
            self.send_json({"error": "请通过工作台操作。"}, 403)
            return
        try:
            result = self.server.studio.action(json.loads(self.read_body(1024 * 1024)))
            self.send_json(result)
        except (OSError, ValueError) as error:
            self.send_json({"error": str(error)}, 400)

    def do_PUT(self):
        if not self.local():
            return
        headers = {"record": "X-Recorder", "listen": "X-Audition"}
        name = urlsplit(self.path).path.split("/")[1]
        if name not in headers or self.headers.get(headers[name]) != "1":
            self.send_json({"error": "请通过工作台操作。"}, 403)
            return
        try:
            if not self.proxy("PUT", self.read_body(MAX_BODY)):
                self.send_json({"error": "找不到这个页面。"}, 404)
        except (OSError, ValueError) as error:
            self.send_json({"error": str(error)}, 400)


def main():
    parser = argparse.ArgumentParser(description="寻声工作台")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--voices", type=Path, default=ROOT / "voices")
    parser.add_argument("--list", type=Path, default=TOOLS / "recorder/list_zh.json")
    parser.add_argument("--port", type=int, default=8768)
    args = parser.parse_args()
    project = (args.project or Path.home() / "Documents" / "ChatGPT" / "寻声项目"
               / datetime.now().strftime("%Y-%m-%d %H%M%S")).expanduser().resolve()
    project.mkdir(parents=True, exist_ok=True)
    with (project / ".studio.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, "这个项目已经在另一个寻声工作台里打开。\n")
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.studio = Studio(project, args.voices.expanduser().resolve(), args.list.expanduser().resolve())
            print(f"寻声工作台 http://127.0.0.1:{server.server_address[1]}/", flush=True)
            print(f"保存到 {project}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.studio.stop_children()


if __name__ == "__main__":
    main()
