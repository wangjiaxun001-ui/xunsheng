# 寻声 Xunsheng

嘉循基于 Yiyang 的「开口」调整的个人版。[原项目](https://github.com/syydaniel/kaikou)

**让克隆的声音，一开口就说人话。**

开源的声音克隆模型已经很强了，可同一个人、同一个模型，做出来的效果可以相差非常远。AI 味不光藏在字里，还藏在声音里：录音的环境、参考的讲法、挑哪一遍、稿子怎么写、后期怎么收，每一步都会留下痕迹。

寻声是一个给 AI 助手（Claude Code、Codex 等）用的 skill，把这一整条流程交给它：

1. **录音与预处理**：先空录 5 秒量底噪，环境不行先换环境；清理参考，回声重时去混响。
2. **分场景录参考**：讲解、聊天、讲故事、中英夹杂、有劲的开场，做什么内容用什么讲法。
3. **克隆**：本地运行三个没有情绪开关、允许商用的开源模型（Qwen3-TTS、VoxCPM1.5、LongCat-AudioDiT），一句一句生成，每句 4 遍。
4. **挑句**：另一个 AI 回听，先看念对，再看像不像，最后看和前后句协不协调。
5. **改文案**：配出来听，哪句一听就是 AI 就改哪句；句子说完整、多用双字词、长短穿插、语气词和口头禅挑着放、成语俗语点到为止。
6. **后期**：变速不变调、停顿按意思重排、逐句响度拉平、轻处理。
7. **音效设计**（可选）：空谷回响、老式录音机、水下说话。

和只改稿子的去 AI 味工具不同，寻声管的是从录音到成片的整条链。

## 安装

建议在苹果芯片 Mac 上安装 Python 3.12 和 FFmpeg。使用 Codex 时，把仓库放进个人 Skill 目录。

```bash
git clone https://github.com/wangjiaxun001-ui/xunsheng.git ~/.agents/skills/xunsheng
cd ~/.agents/skills/xunsheng
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r tools/requirements.txt
python tools/doctor.py
python tools/studio/server.py
```

打开终端显示的本机地址，即可录音、盲听和生成旁白。首次使用会下载数 GB 的模型。也可以在 Codex 中说「用寻声给这段稿子配音」。更多操作见 [工作台说明](docs/08_工作台.md)。

## 需要什么

- 苹果芯片的 Mac（三个克隆模型通过 mlx-audio 本地运行；其他平台见 `tools/doctor.py` 给的替代办法）。
- 大约 20 分钟的录音时间（手机语音备忘录就够）。
- 不需要联网调用任何付费接口。

## 目录

```
SKILL.md        给 AI 看的总说明
docs/           每一步的规矩和原因
tools/          录音页、参考清理、克隆、回听打分、稿子检查、停顿和变速、音效
```

## 和《卡字》的关系

原项目「开口」是《卡字》（让讲解动画卡在旁白的字上，https://github.com/syydaniel/kazi）的姊妹 skill。卡字管"画面跟着声音走"，寻声管"声音本身像个人"。两个可以一起用：先用寻声配出旁白，再交给卡字做画面。

## 许可

代码采用 MIT 许可，继承文档采用 CC BY 4.0。保留 Yiyang 的原始署名与许可全文。寻声在 [开口](https://github.com/syydaniel/kaikou) 的基础上加入了工作台、常用声音、数字读法和试听确认。详见 [LICENSE](LICENSE)。模型各自适用其发布页的许可。克隆别人的声音前，请先取得本人同意。
