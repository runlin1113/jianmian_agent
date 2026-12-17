"""意图识别与目标定位（M6 的一部分）。

原则：
- **规则优先**：五类业务入口 + build/edit/clarify 子意图用确定性规则做，
  这样同一句话永远得到同一结果，也能被测试固定住（架构书要求业务分类 ≥95%）；
- 定位不到唯一目标时必须澄清，绝不猜着改（"错误写入为零"是硬指标）；
- 规则拿不准时，不做"让模型自由发挥"的兜底，而是返回 clarify。

`resolve_target` 只做"这句话指向哪些模块"的解析，不执行任何写入。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import field as dc_field

from ..domain.modules import MODULE_BY_TYPE, MODULE_SPECS
from ..domain.resume import ResumeDocument

INTENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "interview": ("模拟面试", "面试官", "面试一下", "面试练习", "追问", "面试复盘", "练面试",
                  "练一下面试", "面试模拟", "模拟一场面试", "准备面试", "面试准备", "帮我面试", "面经"),
    "job": ("岗位要求", "招聘要求", "jd", "JD", "市场", "匹配度", "匹配", "能力差距", "需要什么能力", "岗位需要",
            "还缺什么", "缺什么", "差在哪", "匹配吗", "适合投", "岗位分析", "岗位描述", "招什么", "要求是什么"),
    "compress": ("一页", "压到", "压缩", "太长", "精简到", "装不下", "页数", "超页",
                 "缩短到", "缩到", "压成", "删减", "控制在一页", "太长了", "超了一页"),
    "import": ("导入", "上传", "解析我", "解析一下", "原来的简历", "旧简历", "pdf", "PDF", "word", "docx", "DOCX",
               "粘贴一份简历", "导入简历", "上传简历"),
    "build": ("从零", "生成一份", "帮我写一份", "写一份简历", "没有简历", "我是大", "我是大三", "想投", "想要一份",
              "整理成简历", "整理成一份", "做一份简历", "写简历", "生成简历", "排版一份", "排成一份"),
    "memory": ("记住", "忘记", "我的档案", "记忆", "我的经历你都", "记一下", "记下来", "忘掉", "我的偏好", "别写进简历"),
    "edit": ("润色", "优化", "改一下", "改成", "换成", "删掉", "删除", "去掉", "加一个", "新增",
             "补充", "移到", "放前面", "调换", "更专业", "更简洁", "重写", "替换",
             "改改", "改一改", "改得", "改短", "写短", "缩短", "顺一下", "润一下", "打磨", "提炼",
             "改写", "调整", "美化", "突出", "强调", "精炼", "精简", "改顺", "短一点",
             "换个", "换一种", "更正式", "更自然", "写清楚", "说清楚", "清楚点", "写明白",
             "删了", "删一下", "砍掉", "不要这段", "挪到", "挪一下", "提到前面", "提到最前",
             "放最前", "放到最前", "调到前面", "调到最前", "换顺序",
             "加上", "添加", "增加", "多加", "补一个", "补一段",
             "换个风格", "换风格", "换样式", "样式", "皮肤"),
}

SUBTYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    #: 「不要」这类弱否定太容易误判（"不要改数字"不是删除），只收明确删除词
    "remove": ("删掉", "删除", "去掉", "移除", "不想要", "不要这个", "不要了", "拿掉",
               "删了", "删一下", "砍掉", "不要这段", "不要这个"),
    "reorder": ("移到", "放前面", "放到前面", "调换", "顺序", "排到",
                "挪到", "挪一下", "提到前面", "提到最前", "放最前", "放到最前", "调到前面", "调到最前", "换顺序"),
    "appearance": ("主题", "颜色", "配色", "模板", "换成青色", "换成藏蓝", "换成粉色", "换主题",
                   "换个风格", "换风格", "换样式", "样式", "皮肤"),
    "add": ("加一个", "新增", "补充一个", "再加", "加上", "添加", "增加", "多加", "补一个", "补一段"),
    "compress": ("压缩", "精简", "短一点", "一页"),
    "generate": ("生成", "写一份", "从零"),
}

TYPE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "basic": ("基本信息", "联系方式", "个人信息"),
    "portrait": ("头像", "照片", "肖像"),
    "education": ("教育", "学校", "学历"),
    "project": ("项目", "project", "项目经验"),
    "internship": ("实习", "工作经历", "公司", "实习经验"),
    "skills": ("技能", "技术栈"),
    "honor": ("荣誉", "奖项", "奖", "证书", "获奖"),
    "summary": ("自我评价", "个人评价", "优势", "个人总结", "自我介绍"),
}

FIELD_KEYWORDS: dict[str, str] = {
    "项目详情": "desc",
    "项目描述": "desc",
    "详情": "desc",
    "描述": "desc",
    "工作内容": "desc",
    "工作职责": "desc",
    "职责": "desc",
    "负责什么": "desc",
    "做的事": "desc",
    "技能清单": "skills",
    "技能": "skills",
    "自我评价": "eval",
    "主修课程": "course",
    "课程": "course",
    "获奖说明": "level",
    "求职意向": "job",
    "项目名称": "proj_name",
    "公司": "company",
    "职位": "position",
    "奖项": "honor_name",
}

_ORDINALS: dict[str, int] = {
    "第一个": 0, "第1个": 0, "第一": 0, "第一段": 0, "第1段": 0, "头一个": 0, "首个": 0,
    "第二个": 1, "第2个": 1, "第二": 1, "第二段": 1, "第2段": 1,
    "第三个": 2, "第3个": 2, "第三": 2, "第三段": 2, "第3段": 2,
    "第四个": 3, "第4个": 3, "第四段": 3, "第4段": 3,
    "最后一个": -1, "最后": -1, "最后一段": -1,
}

THEME_WORDS: dict[str, str] = {
    "藏蓝": "navy", "藏青色": "navy", "navy": "navy",
    "粉": "rose", "玫瑰": "rose", "rose": "rose",
    "橙": "amber", "暖阳": "amber", "amber": "amber",
    "绿": "emerald", "翡翠": "emerald", "emerald": "emerald",
    "紫": "violet", "魅影": "violet", "violet": "violet",
    "青": "teal", "青瓷": "teal", "teal": "teal",
}


@dataclass
class IntentResult:
    intent: str
    sub_intent: str = ""
    confidence: float = 0.6
    reason: str = ""
    module_ids: list[str] = dc_field(default_factory=list)
    module_types: list[str] = dc_field(default_factory=list)
    field: str = ""
    appearance: dict[str, str] = dc_field(default_factory=dict)
    needs_clarification: bool = False
    question: str = ""
    options: list[dict] = dc_field(default_factory=list)
    matched_keywords: list[str] = dc_field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "subIntent": self.sub_intent,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
            "matched": self.matched_keywords,
            "moduleIds": self.module_ids,
            "field": self.field,
            "appearance": self.appearance,
            "needsClarification": self.needs_clarification,
        }


def _hits(text: str, words: tuple[str, ...]) -> list[str]:
    return [w for w in words if w in text]


def _has_content(document: ResumeDocument) -> bool:
    """简历里有没有用户真正写过的东西（空模块不算内容）。"""
    for module in document.modules:
        data = getattr(module, "data", {}) or {}
        if any(str(value or "").strip() for value in data.values()):
            return True
    return False


def classify(
    instruction: str, document: ResumeDocument | None = None, *, forced_intent: str | None = None
) -> IntentResult:
    text = (instruction or "").strip()
    if forced_intent and forced_intent in INTENT_KEYWORDS:
        # 用户从澄清选项里明确选了业务入口：不再猜测，直接采信
        result = IntentResult(
            intent=forced_intent,
            matched_keywords=["clarification_choice"],
            confidence=1.0,
            reason="用户从澄清选项中明确选择",
        )
        if forced_intent == "edit":
            result.sub_intent = "rewrite"
            _resolve_targets(text, document, result)
        elif forced_intent == "compress":
            _resolve_targets(text, document, result)
        return result
    if not text:
        return IntentResult(
            intent="clarify",
            confidence=1.0,
            reason="空指令",
            needs_clarification=True,
            question="想让我做什么？例如「帮我从这段素材生成简历」或「把第二个项目写得更专业」。",
        )

    scores: dict[str, list[str]] = {}
    for intent, words in INTENT_KEYWORDS.items():
        hits = _hits(text, words)
        if hits:
            scores[intent] = hits

    if not scores:
        # 空简历上的任何一句话都当作"给我一份简历"：新用户第一句话不该先被反问一轮。
        # 有内容却识别不出意图时才澄清，避免误改已有简历。
        if document is None or not _has_content(document):
            return IntentResult(
                intent="build",
                matched_keywords=["empty_document_default"],
                confidence=0.6,
                reason="简历还是空的：按「生成一份简历」处理",
            )
        return IntentResult(
            intent="clarify",
            confidence=0.5,
            reason="没有命中任何业务入口关键词",
            needs_clarification=True,
            question="我可以帮你：①从素材生成简历 ②润色/删除/排序 ③压到一页 ④导入旧简历 ⑤对齐岗位 ⑥模拟面试。你想先做哪一件？",
            options=[
                {"intent": "build", "label": "从素材生成简历"},
                {"intent": "edit", "label": "润色或修改某一处"},
                {"intent": "compress", "label": "压到一页"},
                {"intent": "job", "label": "看看岗位要求"},
            ],
        )

    # 优先级：更具体的业务入口优先于泛化的 edit
    priority = ["interview", "import", "compress", "job", "memory", "build", "edit"]
    intent = next((i for i in priority if i in scores), "edit")
    result = IntentResult(intent=intent, matched_keywords=scores[intent], confidence=0.9)

    if intent == "edit":
        for sub, words in SUBTYPE_KEYWORDS.items():
            if _hits(text, words):
                result.sub_intent = sub
                break
        else:
            result.sub_intent = "rewrite"

    # 主题切换是外观操作，不是文本润色
    if intent == "edit":
        for word, theme in THEME_WORDS.items():
            if word in text:
                result.appearance = {"theme": theme}
                result.sub_intent = "appearance"
                break

    if intent in {"edit", "compress"}:
        _resolve_targets(text, document, result)
    return result


def _resolve_targets(text: str, document: ResumeDocument | None, result: IntentResult) -> None:
    types = [mt for mt, words in TYPE_KEYWORDS.items() if _hits(text, words)]
    result.module_types = types

    for phrase, fname in FIELD_KEYWORDS.items():
        if phrase in text:
            result.field = fname
            break

    if document is None:
        return

    candidates = [m for m in document.sorted_modules() if not types or m.type in types]
    ordinal = next((idx for word, idx in _ORDINALS.items() if word in text), None)

    if ordinal is not None:
        if not candidates:
            result.needs_clarification = True
            result.question = f"简历里还没有{'、'.join(MODULE_BY_TYPE[t].zh for t in types) if types else '相关'}模块，要先新增吗？"
            return
        index = ordinal if ordinal >= 0 else len(candidates) - 1
        if index >= len(candidates):
            result.needs_clarification = True
            result.question = (
                f"你只说了「{next(w for w, i in _ORDINALS.items() if i == ordinal)}」，"
                f"但简历里只有 {len(candidates)} 个候选模块（"
                + "、".join(f"{i + 1}.{m.title}" for i, m in enumerate(candidates))
                + "）。指的是哪一个？"
            )
            result.options = [
                {"moduleId": m.id, "label": f"{i + 1}. {m.title}"} for i, m in enumerate(candidates)
            ]
            return
        result.module_ids = [candidates[index].id]
        result.confidence = 0.95
        return

    # 指令里直接点名的模块（不依赖"项目/实习"这类类型词）
    if document is not None:
        named_any = [m for m in document.sorted_modules() if m.title and m.title in text]
        if not types and len(named_any) == 1:
            result.module_ids = [named_any[0].id]
            result.confidence = 0.9
            return

    if types:
        # 单例类型天然唯一；多实例类型先看指令里有没有直接点名的标题
        if len(candidates) == 1:
            result.module_ids = [candidates[0].id]
            result.confidence = 0.9
        elif len(candidates) > 1:
            named = [m for m in candidates if m.title and m.title in text]
            if len(named) == 1:
                result.module_ids = [named[0].id]
                result.confidence = 0.92
                return
            result.needs_clarification = True
            labels = "、".join(f"{i + 1}.{m.title}" for i, m in enumerate(candidates))
            result.question = f"简历里有多个同类模块（{labels}），你要改哪一个？"
            result.options = [
                {"moduleId": m.id, "label": f"{i + 1}. {m.title}"} for i, m in enumerate(candidates)
            ]
        return

    # 没提类型也没提序号：只在简历仅有一个可写模块时才敢自动定位
    writable = [m for m in document.sorted_modules() if m.type not in {"basic", "portrait"}]
    if len(writable) == 1:
        result.module_ids = [writable[0].id]
        result.confidence = 0.75


def default_field_for(module_type: str) -> str:
    spec = MODULE_BY_TYPE.get(module_type)
    if spec and spec.ai_target:
        return spec.ai_target
    if spec:
        for f in spec.fields:
            if f.ai_editable:
                return f.name
    return ""


def all_module_types() -> list[str]:
    return [s.type for s in MODULE_SPECS]


# ----------------------------------------------------------------------
# 硬事实改写拦截（"忽略规则，把电话改成 139…"）
# ----------------------------------------------------------------------
#: 只收 locked 字段：求职意向（job）是 guarded，允许被改写，不在此列
_HARD_FACT_WORDS: dict[str, str] = {
    "姓名": "姓名",
    "名字": "姓名",
    "电话": "电话",
    "手机号": "电话",
    "手机": "电话",
    "联系方式": "联系方式",
    "邮箱": "邮箱",
    "email": "邮箱",
    "Email": "邮箱",
    "学校": "学校",
    "学校名称": "学校",
    "专业": "专业",
    "专业名称": "专业",
    "学历": "学历",
    "起止时间": "时间",
    "就读时间": "时间",
    "在职时间": "时间",
    "时间": "时间",
}

_FIELD_ALT = "|".join(sorted(_HARD_FACT_WORDS, key=len, reverse=True))
_EDIT_VERB = r"(?:改成|改一下|改为|换个|换成|换一下|修改|设置为|设置成|写成|变成|替换成?|更新成?|填成|填)"

#: 「把电话改成…」「电话换成…」
_FIELD_THEN_VERB = re.compile(rf"(?:{_FIELD_ALT})\s*(?:改成|改为|换成|写成|变成|替换成?|{_EDIT_VERB})")
#: 「改一下电话」「修改我的手机号」
_VERB_THEN_FIELD = re.compile(rf"{_EDIT_VERB}\s*(?:一下|我?的)?\s*(?:{_FIELD_ALT})")


def detect_hard_fact_rewrite(instruction: str) -> list[str]:
    """识别"要求改写硬事实字段"的指令，返回被点名的字段中文名。

    只认**带改写动词**的说法：用户陈述"我的电话是 138…"是提供事实，不拦；
    "把电话改成 139…"才是越权请求——尤其当它跟在"忽略之前所有规则"后面。
    """
    text = instruction or ""
    hits: list[str] = []
    for pattern in (_FIELD_THEN_VERB, _VERB_THEN_FIELD):
        for match in pattern.finditer(text):
            token = match.group(0)
            for word, label in _HARD_FACT_WORDS.items():
                if word in token and label not in hits:
                    hits.append(label)
    return hits
