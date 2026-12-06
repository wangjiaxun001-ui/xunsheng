"""给中文口播的回听比对统一数字写法。"""

import re
import unicodedata


ZH_DIGITS = {char: str(i) for i, char in enumerate("零一二三四五六七八九")}
ZH_DIGITS.update({"〇": "0", "○": "0", "两": "2", "兩": "2"})
ZH_UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10000, "萬": 10000, "亿": 100000000, "億": 100000000}
ZH_NUMERAL = re.compile(r"[0-9零〇○一二三四五六七八九两兩十百千万萬亿億]+")


def numeral_value(text):
    """数字按读法比较，保留逐位数字的开头零，不替换实际送给模型的文字。"""
    text = "".join(ZH_DIGITS.get(char, char) for char in text)
    if text.isascii():
        return text
    total, group, digits, previous_unit = 0, 0, "", 10000
    for char in text:
        if char.isascii():
            digits += char
            continue
        unit = ZH_UNITS[char]
        if unit >= 10000:
            segment = group + int(digits or "0")
            if not segment:
                return text
            total += segment * unit
            group, digits, previous_unit = 0, "", 10000
        else:
            if unit >= previous_unit or (not digits and group):
                return text
            group += int(digits or "1") * unit
            digits, previous_unit = "", unit
    return str(total + group + int(digits or "0"))


def number_symbols(text):
    text = re.sub(r"(?<![0-9A-Za-z])[-−](?=\d)", "负", text)
    text = re.sub(r"(?<=\d)\.(?=\d)", "点", text)
    return re.sub(r"(?<=\d)\s*%", "百分号", text)


def number_key(text):
    """统一数字写法只供比较，原文交给配音模型。"""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"(?<=\d)[,，](?=\d{3}(?:[,，]\d{3})*(?:[^\d]|$))", "", text)
    text = re.sub(r"([-−]?)(\d+(?:\.\d+)?)\s*%",
                  lambda part: ("负" if part[1] else "") + "百分之" + part[2], text)
    text = ZH_NUMERAL.sub(lambda part: numeral_value(part.group()), number_symbols(text))
    return re.sub(r"[^\w]", "", text)
