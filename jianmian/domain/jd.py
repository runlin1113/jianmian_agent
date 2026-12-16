"""JD 对齐（M10 的「具体岗位描述」路径）。

和 `domain/jobs.py` 的样本匹配刻意分开：

- 样本匹配回答「这批课程样本里提到了什么」，样本少时只能说样本；
- JD 对齐回答「你贴的这份岗位要求，和当前简历文本逐条对得上吗」。

三条硬边界（不要为了显得聪明而放松）：

1. **引用只能来自简历原文**：每条证据都是某个模块字段里真实存在的句子片段，
   不是模型复述、也不是外部资料；找不到就返回空列表。
2. **「没写到」不等于「不具备」**：`missing` 的文案一律解释为这份简历没有对应表述，
   并提示「如果确实做过，补一条可核对的细节」；系统没有能力判断候选人会不会。
3. **模型只能帮忙切词，不能编要求**：模型返回的每条要求必须能在 JD 原文里定位，
   术语必须出现在那一行里；不满足就整条丢弃，全部丢弃时退回纯规则。

本模块不联网、不抓招聘网站、不保存 JD。报告只描述这一次对照。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import errors
from .evidence import positive_mention
from .modules import get_spec, module_title
from .resume import ResumeDocument

JD_MIN_CHARS = 20
JD_MAX_CHARS = 4000
MAX_JD_REQUIREMENTS = 12
MAX_TERMS_PER_REQUIREMENT = 8

JdStatus = Literal["matched", "partial", "missing"]
Confidence = Literal["high", "medium", "low"]

_BULLET_RE = re.compile(
    r"^\s*(?:[-*•·●▪◦–—]|\d{1,2}\s*[.、)）]|[（(]\s*\d{1,2}\s*[）)]|"
    r"[一二三四五六七八九十]{1,3}\s*[、.）)])\s*"
)
_SECTION_RE = re.compile(
    r"^(?:岗位职责|职位描述|工作职责|职位职责|任职要求|岗位要求|职位要求|工作要求|"
    r"加分项|优先条件|我们希望你|你需要|你将会|职责描述|要求)\s*[:：]\s*"
)
_LINE_SPLIT_RE = re.compile(r"[\n\r]+")
_SENT_SPLIT_RE = re.compile(r"[。；;！!？?\n]+")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#._/-]{1,24}")
_TERM_SPLIT_RE = re.compile(r"[、/／,，]|以及|或者|和|与|及|或")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

#: 招聘启事里不属于「要求」的行：薪资、地点、投递方式等。
_NON_REQUIREMENT_RE = re.compile(
    r"^(?:薪资|薪酬|工资|待遇|福利|工作地点|上班地点|办公地点|地址|简历投递|投递|联系方式|"
    r"联系电话|邮箱|公司介绍|关于我们|公司简介|上班时间|五险一金)"
)

_TERM_LEADS = (
    "熟练掌握", "熟练使用", "较强的", "良好的", "扎实的", "一定的", "相关的", "优秀的",
    "熟悉", "熟练", "掌握", "了解", "理解", "精通", "会用", "使用", "具备", "拥有", "具有",
    "能够", "善于", "愿意", "能", "有",
)
_TERM_TAILS = (
    "经验者优先", "经验优先", "优先考虑", "加分项", "优先", "加分", "能力", "相关", "等",
)
_NOISE_TERMS = frozenset(
    {
        "我们", "你们", "他们", "负责", "要求", "岗位", "工作", "相关", "优先", "熟悉", "具备",
        "能力", "经验", "以及", "或者", "能够", "公司", "团队", "任职", "职责", "加分", "以上",
        "左右", "进行", "参与", "完成", "使用", "了解", "掌握", "良好", "一定", "其他", "根据",
        "欢迎", "加入", "一起", "成长", "氛围", "我们是一家", "岗位职责", "任职要求",
    }
)

_MODULE_PREFERENCE = {
    "project": 4,
    "internship": 4,
    "skills": 3,
    "summary": 2,
    "education": 2,
    "honor": 1,
    "basic": 0,
}
#: 正文类字段比「技术栈 = Flask」这种标签更能支撑一条要求
_BODY_FIELDS = frozenset({"desc", "eval", "course", "skills", "level"})


class JdEvidence(BaseModel):
    """简历里的一条原文证据；`quote` 一定是该字段文本的子串。"""

    model_config = ConfigDict(extra="forbid")

    moduleId: str
    moduleType: str
    moduleZh: str = ""
    moduleTitle: str = ""
    field: str
    fieldLabel: str = ""
    quote: str


class JdRequirementItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    requirement: str
    terms: list[str] = Field(default_factory=list)
    status: JdStatus
    evidence: list[JdEvidence] = Field(default_factory=list)
    suggestion: str = ""
    #: 解释「这条结论说明什么、不说明什么」，避免把「没写到」读成「不具备」
    note: str = ""
    confidence: Confidence = "medium"
    #: 命中的术语占比；没有可抽取术语时为 0
    coverage: float = 0.0
    #: 偏描述性的要求，自动对照无法核验，需要人工判断
    manualCheck: bool = False


class JdMatchReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    targetJob: str = ""
    role: str = ""
    city: str = ""
    generatedAt: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    #: rules = 纯规则拆解；rules+model = 模型给出了通过校验的术语，规则负责对照
    method: Literal["rules", "rules+model"] = "rules"
    modelNote: str = ""
    items: list[JdRequirementItem] = Field(default_factory=list)
    jdChars: int = 0
    requirementCount: int = 0
    #: 说明分析对象：用户提供的 JD + 当前简历文本
    analysisBasis: str = ""
    disclaimer: str = ""
    limitations: list[str] = Field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out = {"matched": 0, "partial": 0, "missing": 0}
        for item in self.items:
            out[item.status] += 1
        return out


def normalize_jd(text: str) -> str:
    """去掉控制字符、统一换行；保留用户原排版（按行切要求时要用）。"""
    cleaned = _CONTROL_RE.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in cleaned.split("\n")).strip()


def _is_noise(line: str) -> bool:
    if _NON_REQUIREMENT_RE.match(line):
        return True
    if not re.search(r"[A-Za-z\u4e00-\u9fff]", line):
        return True
    # 只有「岗位职责」「任职要求」这类栏目名，没有实际要求
    return line.strip(" ：:") in {
        "岗位职责", "任职要求", "职位描述", "岗位要求", "职位要求", "工作职责", "加分项", "优先条件",
    }


def split_jd_requirements(jd: str) -> list[str]:
    """把 JD 切成一条条可对照的要求。

    规则保守：按行 + 句子切，去掉项目符号与「任职要求：」这类栏目名，
    丢掉薪资、地点、投递方式等与能力无关的行。宁可少切，也不把一段话硬拆成四条。
    """
    text = normalize_jd(jd)
    out: list[str] = []
    seen: set[str] = set()
    for raw in _LINE_SPLIT_RE.split(text):
        line = _BULLET_RE.sub("", raw.strip())
        line = _SECTION_RE.sub("", line).strip()
        if not line or _is_noise(line):
            continue
        for part in _SENT_SPLIT_RE.split(line):
            part = part.strip(" \t，,、；;。:：")
            if len(part) < 4 or len(part) > 160:
                continue
            if _is_noise(part):
                continue
            key = part.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(part)
            if len(out) >= MAX_JD_REQUIREMENTS:
                return out
    return out


def _strip_lead(chunk: str) -> str:
    changed = True
    while changed and chunk:
        changed = False
        for lead in _TERM_LEADS:
            if chunk.startswith(lead) and len(chunk) > len(lead) + 1:
                chunk = chunk[len(lead) :].strip()
                changed = True
                break
    return chunk


def _strip_tail(chunk: str) -> str:
    for tail in _TERM_TAILS:
        if chunk.endswith(tail) and len(chunk) > len(tail) + 1:
            return chunk[: -len(tail)].strip()
    return chunk


def extract_terms(requirement: str) -> list[str]:
    """从一条要求里抽出可检索的术语。

    - 英文/技术词原样保留（Python、Kubernetes、C++）；
    - 中文按「、/和与及或」切分成短语，再去掉「熟悉/掌握/优先」这类修饰；
    - 同一短语里同时有英文和中文时，只留英文（中文尾缀通常是「框架」这类泛词），
      避免用 `Flask 框架` 去搜简历造成假阴性。
    """
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        cleaned = term.strip(" 　:：·-—()（）[]【】")
        if len(cleaned) < 2 or len(cleaned) > 24:
            return
        key = cleaned.lower()
        if key in seen or cleaned in _NOISE_TERMS or key in _NOISE_TERMS:
            return
        seen.add(key)
        terms.append(cleaned)

    for token in _LATIN_RE.findall(requirement or ""):
        add(token)

    for chunk in _TERM_SPLIT_RE.split(requirement or ""):
        chunk = _strip_tail(_strip_lead(chunk.strip(" 　:：·-—()（）")))
        if not chunk:
            continue
        if re.search(r"[A-Za-z]", chunk):
            # 英文部分已经单独收录，中文残片多为「框架/工具」这类泛词
            continue
        if re.fullmatch(r"[\u4e00-\u9fff]{2,24}", chunk):
            add(chunk)

    return terms[:MAX_TERMS_PER_REQUIREMENT]


def _norm_for_grounding(text: str) -> str:
    compact = re.sub(r"\s+", "", text or "")
    for source, target in (("，", ","), ("、", ","), ("：", ":"), ("；", ";"), ("（", "("), ("）", ")")):
        compact = compact.replace(source, target)
    return compact.lower()


def validate_model_requirements(
    raw: Any,
    jd_text: str,
    *,
    lines: list[str] | None = None,
) -> list[dict]:
    """校验模型拆解结果：要求必须能在 JD 原文定位，术语必须出现在那一行。

    这里不做「宽容解析」：任何一条对不上原文的要求都直接丢弃。
    模型可以少给，不能编；全部无效时调用方退回规则拆解。
    """
    if not isinstance(raw, dict):
        return []
    entries = raw.get("requirements")
    if not isinstance(entries, list):
        return []
    base_lines = lines if lines is not None else split_jd_requirements(jd_text)
    by_norm = {_norm_for_grounding(line): line for line in base_lines}
    accepted: list[dict] = []
    seen: set[str] = set()
    for entry in entries[: MAX_JD_REQUIREMENTS * 2]:
        if not isinstance(entry, dict):
            continue
        raw_line = entry.get("line") or entry.get("text") or ""
        if not isinstance(raw_line, str):
            continue
        key = _norm_for_grounding(raw_line)
        line = by_norm.get(key)
        if not line or key in seen:
            continue
        raw_terms = entry.get("terms")
        if not isinstance(raw_terms, list):
            continue
        terms: list[str] = []
        seen_terms: set[str] = set()
        for term in raw_terms[: MAX_TERMS_PER_REQUIREMENT * 2]:
            if not isinstance(term, str):
                continue
            cleaned = term.strip()
            if len(cleaned) < 2 or len(cleaned) > 24:
                continue
            if _norm_for_grounding(cleaned) not in key:
                continue
            low = cleaned.lower()
            if low in seen_terms:
                continue
            seen_terms.add(low)
            terms.append(cleaned)
            if len(terms) >= MAX_TERMS_PER_REQUIREMENT:
                break
        if not terms:
            continue
        seen.add(key)
        accepted.append({"line": line, "terms": terms})
    return accepted


def merge_terms(lines: list[str], accepted: list[dict]) -> list[dict]:
    """模型术语只覆盖它认领的那几行，其余行仍走规则。"""
    by_norm = {_norm_for_grounding(item["line"]): item["terms"] for item in accepted}
    merged: list[dict] = []
    for line in lines:
        terms = by_norm.get(_norm_for_grounding(line)) or extract_terms(line)
        merged.append({"line": line, "terms": terms})
    return merged


def _clip(text: str, limit: int = 100) -> str:
    """截断但保持「原文子串」：不加省略号，避免引用与原文对不上。"""
    cleaned = text.strip(" ，,、\t")
    return cleaned[:limit].rstrip(" ，,、\t")


def _sentence_index(document: ResumeDocument) -> list[dict]:
    """把所有可检索的简历句子摊平，保留模块/字段出处。"""
    index: list[dict] = []
    for module_id, module_type, field, text in document.text_blocks():
        spec = get_spec(module_type)
        fspec = spec.field(field)
        if fspec is None or fspec.kind == "image":
            continue
        module = document.module(module_id)
        title = module_title(module_type, module.data) if module else spec.zh
        for raw in _SENT_SPLIT_RE.split(text or ""):
            sentence = raw.strip()
            if len(sentence) < 4:
                continue
            index.append(
                {
                    "moduleId": module_id,
                    "moduleType": module_type,
                    "moduleZh": spec.zh,
                    "moduleTitle": title,
                    "field": field,
                    "fieldLabel": fspec.label,
                    "sentence": sentence,
                    "lower": sentence.lower(),
                    "rank": _MODULE_PREFERENCE.get(module_type, 1),
                    #: 0 = 正文类字段（项目详情、技能清单…），1 = 标签类字段
                    "tag": 0 if field in _BODY_FIELDS else 1,
                }
            )
    return index


def _evidence_for(term: str, index: list[dict]) -> JdEvidence | None:
    """找一条能支撑该术语的简历原文；找不到就是没有，不做同义替换。"""
    low = term.lower()
    hits = [entry for entry in index if positive_mention(term, entry["sentence"])]
    if not hits:
        return None
    # 项目/实习优先于基本信息；同类里正文优先于标签，再取信息量更大的句子
    hits.sort(key=lambda entry: (-entry["rank"], entry["tag"], -len(entry["sentence"])))
    best = hits[0]
    text = best["sentence"]
    start = max(0, text.lower().find(low) - 35)
    quote = _clip(text[start:start + 90], 90)
    if not quote:
        return None
    return JdEvidence(
        moduleId=best["moduleId"],
        moduleType=best["moduleType"],
        moduleZh=best["moduleZh"],
        moduleTitle=best["moduleTitle"],
        field=best["field"],
        fieldLabel=best["fieldLabel"],
        quote=quote,
    )


def _status_note(status: JdStatus, missing_terms: list[str], terms: list[str]) -> tuple[str, str]:
    """返回 (suggestion, note)。措辞只描述简历文本，不评价能力。"""
    joined = "、".join(missing_terms[:3])
    if status == "matched":
        return (
            "这条已有简历原文支撑；面试时可以直接展开这段，不必再补材料。",
            "结论来自当前简历里的原文，只说明「写到了」，不代表项目质量或成果已被核实。",
        )
    if status == "partial":
        tail = f"「{joined}」在简历里还没有对应表述" if missing_terms else "部分要求还没有对应表述"
        return (
            f"已找到部分证据，但{tail}。如果确实做过，补一条具体做法与可核对的结果再写上。",
            "「还没有对应表述」指这份简历没写到，不代表你不具备这项能力。",
        )
    if not terms:
        return (
            "这条偏描述性，自动对照核验不了；请你自己确认简历是否覆盖了它的意思。",
            "自动对照只做关键词定位，读到这类描述性要求时会标成待人工确认。",
        )
    return (
        f"简历里没有找到与「{joined}」对应的表述。如果确实做过，补一条具体做法和结果再写进简历。",
        "这只说明这份简历没有写到，不代表你不具备这项能力；也不代表招聘方会因此淘汰你。",
    )


def match_requirements(
    requirements: list[dict],
    document: ResumeDocument,
) -> list[JdRequirementItem]:
    """逐条对照：术语定位到简历句子，状态只由命中情况决定。"""
    index = _sentence_index(document)
    items: list[JdRequirementItem] = []
    for position, entry in enumerate(requirements, start=1):
        line: str = entry["line"]
        terms: list[str] = entry["terms"]
        evidence: list[JdEvidence] = []
        matched_terms: list[str] = []
        seen_evidence: set[tuple[str, str, str]] = set()
        for term in terms:
            found = _evidence_for(term, index)
            if found is None:
                continue
            matched_terms.append(term)
            key = (found.moduleId, found.field, found.quote)
            if key not in seen_evidence:
                seen_evidence.add(key)
                evidence.append(found)
        total = len(terms)
        coverage = round(len(matched_terms) / total, 2) if total else 0.0
        if not terms:
            status: JdStatus = "partial"
            confidence: Confidence = "low"
        elif not matched_terms:
            status = "missing"
            confidence = "high"
        elif len(matched_terms) == total:
            status = "matched"
            confidence = "high"
        else:
            status = "partial"
            confidence = "medium"
        missing = [term for term in terms if term.lower() not in {m.lower() for m in matched_terms}]
        suggestion, note = _status_note(status, missing, terms)
        items.append(
            JdRequirementItem(
                id=f"req-{position}",
                requirement=line,
                terms=terms,
                status=status,
                evidence=evidence[:3],
                suggestion=suggestion,
                note=note,
                confidence=confidence,
                coverage=coverage,
                manualCheck=not terms,
            )
        )
    return items


def build_report(
    *,
    targetJob: str,
    role: str,
    city: str,
    jd_text: str,
    requirements: list[dict],
    document: ResumeDocument,
    method: Literal["rules", "rules+model"],
    model_note: str = "",
) -> JdMatchReport:
    items = match_requirements(requirements, document)
    return JdMatchReport(
        targetJob=targetJob[:80],
        role=role[:60],
        city=city[:40],
        method=method,
        modelNote=model_note,
        items=items,
        jdChars=len(normalize_jd(jd_text)),
        requirementCount=len(items),
        analysisBasis=(
            "对照对象是你在页面上粘贴的这份 JD 与浏览器里的当前简历文本；"
            "服务端只做本次计算，不抓取招聘网站、不建立职位库。"
        ),
        disclaimer=(
            "本报告只针对这份 JD 与当前简历文本做逐条文本对照，不代表录用概率，"
            "也不代表整个市场的普遍要求；「未发现证据」只说明简历没有写到，"
            "不代表你不具备该能力。"
        ),
        limitations=[
            "只做文本定位，不判断项目质量、成果真实性或面试表现。",
            "JD 之外的隐含要求（团队氛围、业务背景、软性偏好）不在对照范围内。",
            "未接入招聘网站或实时职位库；岗位样本路径是另一条能力，不代表市场统计。",
        ],
    )


def validate_jd_input(jd: str) -> str:
    """入口校验：给出能照着改的提示，而不是 pydantic 的字段报错。"""
    cleaned = normalize_jd(jd)
    if len(cleaned) < JD_MIN_CHARS:
        raise errors.contract_error(
            f"JD 太短了：至少贴 {JD_MIN_CHARS} 个字（一条岗位要求通常就有这么长），才能拆出可对照的条目",
            field="jd",
            minLength=JD_MIN_CHARS,
        )
    if len(cleaned) > JD_MAX_CHARS:
        raise errors.contract_error(
            f"JD 太长了：上限 {JD_MAX_CHARS} 字，请只贴你最想对照的那部分职责与要求",
            field="jd",
            maxLength=JD_MAX_CHARS,
        )
    return cleaned
