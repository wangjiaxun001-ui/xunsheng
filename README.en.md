# Xunsheng · A voiceover workflow by Jiaxun Wang

I produce brand stories for 半吊牌. A script can read well on paper and still sound awkward aloud, especially around brand names, dates and prices. I designed this local recording and review workflow around the decisions I make before a voiceover goes into the edit.

1. Record a set of voice references, compare anonymous takes of the same passage and keep a preferred voice for the next episode.
2. Paste the script. Listen to names and numbers, check where each sentence lands, then adjust any awkward lines and listen again.
3. Listen to the full narration, confirm the take and export a WAV for editing. Recordings, voice profiles and previews stay on the user's computer.

## Install

On an Apple-silicon Mac, install Python 3.12 and FFmpeg. From the cloned repository, create and activate a virtual environment with `python3.12 -m venv .venv` and `source .venv/bin/activate`. Run `python -m pip install -r tools/requirements.txt`, then `python tools/studio/server.py` and open the local URL printed in the terminal. The first run downloads model weights. For Codex, clone the repository into `~/.agents/skills/xunsheng`. See the [Studio guide](docs/08_工作台.md) for the full workflow.

## Requirements

An Apple-silicon Mac (models run locally via mlx-audio; `tools/doctor.py` lists alternatives for other platforms), about 20 minutes of recording, no paid APIs.

[中文说明](README.md) · [Attribution and licences](LICENSE)
