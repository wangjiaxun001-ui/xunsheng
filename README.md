# 王嘉循的编导作品《寻声》

我做「半吊牌」品牌故事时，旁白里经常有英文品牌名、年份和价格。稿子看着顺，念出来才会发现哪一句数字读错了，哪两句之间停得太久。我把自己反复用的挑声音、听读音、调停顿和确认定稿这几步，整理进了「寻声」。

**我在「半吊牌」里怎么用它**

1. 第一次录一组自己的声音，用同一小段稿子盲听几个版本，选出最像自己平时说话的一版，存起来给以后用。
2. 新一期直接贴口播稿，先听品牌名和数字，再听相邻两句是该接紧，还是该留个气口。哪一句不顺，就单独调整再听。
3. 整条听过、确认定稿后，导出 WAV 放进剪映。录音、声音包和试听音频都保存在本机。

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

[工作台操作说明](docs/08_工作台.md) · [English](README.en.md) · [署名与许可](LICENSE)
