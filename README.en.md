# Xunsheng 寻声

Jiaxun’s personal edition of Yiyang’s [Kaikou](https://github.com/syydaniel/kaikou).

**Make a cloned voice sound like a person the moment it opens its mouth.**

Open-source voice cloning models are already strong, yet the same person with the same model can get wildly different results. The "AI flavour" is not only in the words; it is also in the sound: the room you recorded in, the style of the reference, which take you keep, how the script is written, how the audio is finished.

Xunsheng is a skill for AI coding assistants (Claude Code, Codex and others) that runs the whole chain:

1. **Record and prepare**: record 5 s of room tone first and measure the noise floor; clean the reference, de-reverb when the room rings.
2. **References by scene**: explaining, chatting, storytelling, mixed English and numbers, an energetic opener. Use the style that matches the content.
3. **Clone**: three open-source models with no emotion switch and commercial-friendly licences (Qwen3-TTS, VoxCPM1.5, LongCat-AudioDiT), run locally, one sentence at a time, four takes each.
4. **Pick takes**: another AI listens back. Accuracy first, then speaker similarity, then pitch consistency with the neighbouring lines.
5. **Rewrite the script**: listen to the voiced draft and fix the lines that sound machine-written: complete sentences, mostly two-character words instead of terse one-character written forms (but not all of them), varied sentence length, a few particles and catchphrases, idioms used sparingly. Mainly tuned for Chinese.
6. **Post**: tempo change without pitch change, pauses re-timed by meaning, per-line loudness matching, a light chain.
7. **Voice effects** (optional): canyon echo, old tape recorder, underwater.

Unlike tools that only rewrite text, Xunsheng covers everything from the microphone to the finished narration.

## Install

On an Apple-silicon Mac, install Python 3.12 and FFmpeg. From the cloned repository, create and activate a virtual environment with `python3.12 -m venv .venv` and `source .venv/bin/activate`. Run `python -m pip install -r tools/requirements.txt`, then `python tools/studio/server.py` and open the local URL printed in the terminal. The first run downloads model weights. For Codex, clone the repository into `~/.agents/skills/xunsheng`. See the [Studio guide](docs/08_工作台.md) for the full workflow.

## Requirements

An Apple-silicon Mac (models run locally via mlx-audio; `tools/doctor.py` lists alternatives for other platforms), about 20 minutes of recording, no paid APIs.

## Licence

Code is MIT-licensed. Documentation inherited from Kaikou is licensed under CC BY 4.0. Xunsheng adds the Studio, saved voices, spoken-number handling and preview confirmation to Yiyang’s [Kaikou](https://github.com/syydaniel/kaikou). See [LICENSE](LICENSE). Each model has its own licence. Get consent before cloning anyone else’s voice.
