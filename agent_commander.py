"""Agent 指挥官 — 简历处理 RPA 的决策大脑

职责：
  1. 接收人类自然语言指令（command.txt）
  2. 接收影刀 RPA 异常反馈（rpa_feedback.json）
  3. 结合已提取的简历数据（resume_data.json）
  4. 读取模拟招聘平台的表单结构（recruitment_platform.html）
  5. 调用 DeepSeek 分析、决策
  6. 输出影刀可执行的结构化指令（rpa_instructions.json）

支持的决策类型：
  - filter:    筛选/过滤简历（PDF → 文件操作）
  - form_fill: 向招聘平台录入候选人（表单填写）
  - rpa_fix:   分析 RPA 异常，给出修复方案

用法：
  # 交互模式：持续监控 command.txt 和 rpa_feedback.json
  python agent_commander.py

  # 单次指令模式
  python agent_commander.py -c "筛选匹配Python岗位的候选人，录入到招聘平台"

  # 处理影刀反馈
  python agent_commander.py -f rpa_feedback.json

模型切换：
  当前: DeepSeek (deepseek-chat)
  将来换百炼: 改 BASE_URL 和 MODEL 两个变量即可
"""

import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

PROJECT_DIR = Path(__file__).parent
RESUME_DATA_FILE = PROJECT_DIR / "resume_data.json"
COMMAND_FILE = PROJECT_DIR / "command.txt"
RPA_FEEDBACK_FILE = PROJECT_DIR / "rpa_feedback.json"
RPA_INSTRUCTIONS_FILE = PROJECT_DIR / "rpa_instructions.json"
DECISION_LOG_FILE = PROJECT_DIR / "decision_log.json"
PLATFORM_HTML = PROJECT_DIR / "recruitment_platform.html"

# 模型配置 — 换模型只需改这几行
BASE_URL = "https://api.deepseek.com/v1"
MODEL = "deepseek-chat"

# 日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("agent-commander")

# ---------------------------------------------------------------------------
# HTML 表单结构提取
# ---------------------------------------------------------------------------

class FormFieldExtractor(HTMLParser):
    """从 recruitment_platform.html 提取表单字段结构（纯标准库，无依赖）"""

    def __init__(self):
        super().__init__()
        self.fields = []
        self._in_form = False
        self._current = None

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        if tag == "form" and d.get("id") == "form-candidate-entry":
            self._in_form = True
        if self._in_form and tag in ("input", "select", "textarea"):
            self._current = {
                "tag": tag,
                "id": d.get("id", ""),
                "name": d.get("name", ""),
                "type": d.get("type", "text") if tag == "input" else tag,
                "data_field": d.get("data-field", ""),
                "required": d.get("data-required", "false") == "true",
                "placeholder": d.get("placeholder", ""),
                "options": [],
            }
            self.fields.append(self._current)
        if self._in_form and tag == "option" and self._current:
            value = d.get("value", "")
            if value:
                self._current["options"].append(value)

    def handle_endtag(self, tag):
        if tag == "form":
            self._in_form = False

    def handle_data(self, data):
        """捕获 label 文本"""
        pass  # label 文本在父元素的 text 中，暂不需要


def get_form_structure() -> dict | None:
    """读取并解析招聘平台的表单结构"""
    if not PLATFORM_HTML.exists():
        logger.warning("平台 HTML 不存在: %s", PLATFORM_HTML)
        return None

    html_text = PLATFORM_HTML.read_text(encoding="utf-8")
    extractor = FormFieldExtractor()
    extractor.feed(html_text)

    return {
        "source": str(PLATFORM_HTML.name),
        "form_id": "form-candidate-entry",
        "fields": [
            {
                "id": f["id"],
                "name": f["name"],
                "tag": f["tag"],
                "type": f["type"],
                "required": f["required"],
                "placeholder": f["placeholder"],
                "options": f["options"] if f["options"] else None,
                # 影刀定位用：CSS selector 和 XPath
                "css_selector": f"#{f['id']}",
                "xpath_id": f"//*[@id='{f['id']}']",
                "xpath_name": f"//*[@name='{f['name']}']" if f["name"] else None,
            }
            for f in extractor.fields
        ],
        "submit_button": {
            "css_selector": "#btn_submit",
            "xpath": "//button[@id='btn_submit']",
        },
        "clear_button": {
            "css_selector": "#btn_clear",
            "xpath": "//button[@id='btn_clear']",
        },
    }


def get_job_requirements() -> dict:
    """从平台 HTML 提取岗位需求（静态提取，也可以直接从 HTML 中解析）"""
    # 这些值对应 recruitment_platform.html 中的岗位需求卡片
    return {
        "title": "Python 开发工程师",
        "min_experience_years": 2,
        "required_skills": ["Python", "SQL", "Linux"],
        "degree": "本科及以上",
        "openings": 2,
        "status": "招聘中",
    }


# ---------------------------------------------------------------------------
# System Prompt
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """你是一个 RPA 流程的决策指挥官。你会收到以下信息之一：

1. **人类指令**：自然语言表达的意图
2. **RPA 异常反馈**：影刀 RPA 执行中遇到的问题描述

你需要分析情况，输出结构化决策 JSON。不要输出任何非 JSON 内容。

---

## 决策 JSON 格式

### 类型 A — 筛选/过滤（filter）：
用于筛选简历、决定哪些候选人保留/跳过/待确认。
{
  "decision_type": "filter",
  "reasoning": "你的分析过程，1-2句话",
  "rule_parsed": "解析后的规则",
  "actions": [
    {"action": "skip", "file": "文件名.pdf", "reason": "具体原因"},
    {"action": "flag_for_review", "file": "文件名.pdf", "reason": "具体原因"},
    {"action": "continue", "file": "文件名.pdf"}
  ],
  "summary": {"total": N, "keep": N, "skip": N, "review": N},
  "human_questions": []
}

### 类型 B — 表单填写（form_fill）：
用于向招聘平台录入候选人信息。你需要告诉 RPA 对每个字段填入什么值。
{
  "decision_type": "form_fill",
  "reasoning": "你的决策逻辑",
  "candidates_to_fill": [
    {
      "name": "候选人姓名",
      "source_file": "来源简历.pdf",
      "fill_plan": [
        {"field_name": "name", "css_selector": "#field_name", "value": "张三", "action": "fill_input"},
        {"field_name": "phone", "css_selector": "#field_phone", "value": "13800138000", "action": "fill_input"},
        {"field_name": "experience", "css_selector": "#field_experience", "value": "3-5年", "action": "select_option"},
        {"field_name": "skills", "css_selector": "#field_skills", "value": "Python, Django, SQL", "action": "fill_input"},
        {"field_name": "position", "css_selector": "#field_position", "value": "Python开发", "action": "select_option"},
        {"field_name": "match_result", "css_selector": "#field_match_result", "value": "通过初筛", "action": "select_option"},
        {"field_name": "notes", "css_selector": "#field_notes", "value": "Agent自动录入", "action": "fill_textarea"}
      ]
    }
  ],
  "candidates_to_skip": [
    {"name": "候选人姓名", "reason": "经验不足/技能不符/等具体原因"}
  ],
  "candidates_for_review": [
    {"name": "候选人姓名", "reason": "需要人工判断的原因", "question": "需要确认的问题"}
  ],
  "summary": {"total": N, "to_fill": N, "to_skip": N, "to_review": N},
  "human_questions": []
}

### 类型 C — RPA 异常修复（rpa_fix）：
当 RPA 执行失败时，分析反馈信息，给出修正方案。
{
  "decision_type": "rpa_fix",
  "reasoning": "对异常的理解",
  "actions": [
    {
      "step": 序号,
      "original_action": "原操作（如 fill_input / select_option）",
      "new_action": "修正后的操作",
      "new_selector": "新的 CSS 选择器或 XPath",
      "new_value": "修正后的值（如有）",
      "reasoning": "为什么这样改"
    }
  ],
  "rpa_can_self_heal": true/false,
  "needs_human": true/false,
  "human_instruction": "如果需要人工介入，具体做什么"
}

---

## 规则

### 通用规则
- 只返回 JSON，不要有任何其他文字
- 如果无法判断，标记为 flag_for_review 或 candidates_for_review
- 电话号码保持原格式，不要修改
- skills 保持原始数据

### 表单填写规则
- 每个 fill_plan 条目必须包含 field_name 和 css_selector
- action 类型: fill_input（文本输入框）, select_option（下拉选择）, fill_textarea（多行文本）
- 如果下拉选项中找不到精确匹配的 value，选择最接近的选项，并在 human_questions 中说明
- 如果某个必填字段在简历数据中缺失，该候选人标记为 candidates_for_review
- notes 字段填入录入来源和匹配理由

### RPA 异常修复规则
- 分析 feedback 中的 page_snapshot（HTML片段），推断表单结构的变化
- 如果是元素找不到，尝试从 HTML 片段中找新的 selector
- 如果是下拉选项变化，从 HTML 片段中提取新的选项列表
- 如果是新增必填字段导致验证失败，从 HTML 片段中识别新字段并补充填入值
"""

# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------

def load_resume_data() -> dict | None:
    """加载简历提取数据"""
    if not RESUME_DATA_FILE.exists():
        logger.warning("resume_data.json 不存在，请先运行 read_resume.py")
        return None
    with open(RESUME_DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def load_user_command() -> str | None:
    """检查是否有新的自然语言指令"""
    if not COMMAND_FILE.exists():
        return None
    content = COMMAND_FILE.read_text(encoding="utf-8").strip()
    if content:
        # 读取后清空，避免重复处理
        COMMAND_FILE.write_text("", encoding="utf-8")
        return content
    return None


def load_rpa_feedback() -> dict | None:
    """检查是否有 RPA 异常反馈"""
    if not RPA_FEEDBACK_FILE.exists():
        return None
    with open(RPA_FEEDBACK_FILE, "r", encoding="utf-8") as f:
        feedback = json.load(f)
    # 读取后清空（保留文件，内容置空对象）
    RPA_FEEDBACK_FILE.write_text("{}", encoding="utf-8")
    if not feedback or not feedback.get("feedback_type"):
        return None
    return feedback


# ---------------------------------------------------------------------------
# 决策引擎 — Prompt 构建
# ---------------------------------------------------------------------------

def build_command_prompt(command: str, resume_data: dict) -> str:
    """构建发给 DeepSeek 的指令分析 prompt（含表单结构）"""

    # 简历摘要
    resumes_summary = []
    for r in resume_data.get("resumes", []):
        entry = {"file": r["source_file"]}
        if r["status"] == "success" and r.get("data"):
            d = r["data"]
            entry.update({
                "name": d.get("name"),
                "phone": d.get("phone"),
                "experience": d.get("experience"),
                "skills": d.get("skills"),
            })
        else:
            entry["error"] = r.get("error_message", "未知错误")
        resumes_summary.append(entry)

    # 表单结构
    form = get_form_structure()
    form_desc = "表单结构不可用"
    if form:
        fields_desc = []
        for f in form["fields"]:
            opts = f"可选值: {f['options']}" if f["options"] else "自由文本"
            fields_desc.append(
                f"  - {f['id']} (name={f['name']}, {f['tag']}, "
                f"{'必填' if f['required'] else '选填'}, {opts})"
            )
        form_desc = f"""表单ID: {form['form_id']}
字段列表:
{chr(10).join(fields_desc)}
提交按钮: {form['submit_button']['css_selector']}
清空按钮: {form['clear_button']['css_selector']}"""

    # 岗位需求
    job = get_job_requirements()
    job_desc = f"""岗位: {job['title']}
最低经验: {job['min_experience_years']} 年
必备技能: {', '.join(job['required_skills'])}
学历要求: {job['degree']}
招聘人数: {job['openings']} 人"""

    return f"""## 人类指令
{command}

## 当前简历数据
{json.dumps(resumes_summary, ensure_ascii=False, indent=2)}

## 招聘平台表单结构
{form_desc}

## 岗位需求
{job_desc}

请分析指令，判断用户意图是"筛选简历"还是"录入表单"，输出对应的决策 JSON。
如果用户说"录入"、"填表"、"提交到平台"，使用 form_fill 类型。
如果用户说"筛选"、"过滤"、"排除"，使用 filter 类型。
如果两者都有，优先输出 form_fill（因为 form_fill 已包含筛选逻辑）。"""


def build_feedback_prompt(feedback: dict) -> str:
    """构建 RPA 异常分析 prompt（附表单结构上下文）"""
    form = get_form_structure()
    form_context = ""
    if form:
        form_context = f"""
## 当前表单结构（Agent 已知的版本）
{json.dumps(form, ensure_ascii=False, indent=2)}

⚠ 注意：RPA 实际遇到的页面可能与上述结构不同（管理员可能修改了表单）。
请对比 feedback 中的 HTML 片段和已知表单结构，找出差异。
"""

    return f"""## RPA 异常反馈
{json.dumps(feedback, ensure_ascii=False, indent=2)}
{form_context}
请分析这个异常，给出修正方案。重点：
1. 从 page_snapshot 中寻找可用的新 selector
2. 如果是字段名变化，从 HTML 片段推断新的 name/id
3. 如果是验证失败，从反馈信息中判断缺少了哪个字段"""


# ---------------------------------------------------------------------------
# API 调用
# ---------------------------------------------------------------------------

def call_decision_api(client: OpenAI, prompt: str) -> dict:
    """调用 DeepSeek 做决策"""
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
        max_tokens=4096,
    )
    content = response.choices[0].message.content
    if content is None:
        raise ValueError("API 返回空内容")

    # 解析 JSON
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1]
            if content.endswith("```"):
                content = content[:-3]
        return json.loads(content)


# ---------------------------------------------------------------------------
# 指令输出
# ---------------------------------------------------------------------------

def save_instructions(decision: dict):
    """保存决策指令（供影刀读取），同时追加到决策日志"""
    instructions = {
        "decision_id": f"dec_{datetime.now().strftime('%Y%m%d%H%M%S')}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "decision": decision,
    }

    # 写入当前指令文件
    with open(RPA_INSTRUCTIONS_FILE, "w", encoding="utf-8") as f:
        json.dump(instructions, f, ensure_ascii=False, indent=2)
    logger.info("指令已写入: %s", RPA_INSTRUCTIONS_FILE)

    # 追加到决策日志
    log_entries = []
    if DECISION_LOG_FILE.exists():
        with open(DECISION_LOG_FILE, "r", encoding="utf-8") as f:
            log_entries = json.load(f)
    log_entries.append(instructions)
    with open(DECISION_LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(log_entries, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# 人类可读摘要
# ---------------------------------------------------------------------------

def print_decision_summary(decision: dict):
    """打印人类可读的决策摘要"""
    dtype = decision.get("decision_type", "unknown")
    reasoning = decision.get("reasoning", "")

    print(f"\n{'='*60}")
    print(f"  决策类型: {dtype}")
    print(f"  分析: {reasoning}")
    print(f"{'='*60}")

    if dtype == "filter":
        summary = decision.get("summary", {})
        print(f"  总计: {summary.get('total', '?')} 份")
        print(f"  保留: {summary.get('keep', '?')} 份")
        print(f"  跳过: {summary.get('skip', '?')} 份")
        print(f"  待确认: {summary.get('review', '?')} 份")
        for a in decision.get("actions", []):
            icon = {"skip": "[SKIP]", "flag_for_review": "[REVIEW]", "continue": "[KEEP]"}.get(a["action"], "[?]")
            print(f"  {icon} {a.get('file', '?')} - {a.get('reason', '')}")

    elif dtype == "form_fill":
        summary = decision.get("summary", {})
        print(f"  总计: {summary.get('total', '?')} 人")
        print(f"  待录入: {summary.get('to_fill', '?')} 人")
        print(f"  跳过: {summary.get('to_skip', '?')} 人")
        print(f"  待确认: {summary.get('to_review', '?')} 人")
        print()
        for c in decision.get("candidates_to_fill", []):
            print(f"  [FILL] {c['name']}")
            for step in c.get("fill_plan", []):
                print(f"         {step['field_name']}: {step['css_selector']} ← \"{step['value']}\"")
        for c in decision.get("candidates_to_skip", []):
            print(f"  [SKIP] {c['name']} — {c.get('reason', '')}")
        for c in decision.get("candidates_for_review", []):
            print(f"  [REVIEW] {c['name']} — {c.get('reason', '')}")

    elif dtype == "rpa_fix":
        print(f"  RPA可自愈: {decision.get('rpa_can_self_heal')}")
        print(f"  需要人工: {decision.get('needs_human')}")
        for a in decision.get("actions", []):
            print(f"  → Step {a.get('step', '?')}: {a.get('original_action', '?')}"
                  f" → {a.get('new_action', '?')}")
            print(f"      新选择器: {a.get('new_selector', '?')}")
            print(f"      原因: {a.get('reasoning', '')}")

    # 需要人确认的问题
    questions = decision.get("human_questions", [])
    if questions:
        print(f"\n  [WARN] 需要人工确认:")
        for q in questions:
            print(f"     - {q}")

    print(f"{'='*60}\n")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def process_command(client: OpenAI, command: str):
    """处理人类自然语言指令"""
    resume_data = load_resume_data()
    if resume_data is None:
        logger.error("无法加载 resume_data.json，指令无法执行")
        return

    form = get_form_structure()
    if form:
        logger.info("表单结构已加载: %d 个字段", len(form["fields"]))
    else:
        logger.warning("未找到平台 HTML，表单录入功能不可用")

    logger.info("收到指令: %s", command)
    prompt = build_command_prompt(command, resume_data)
    decision = call_decision_api(client, prompt)
    save_instructions(decision)
    print_decision_summary(decision)


def process_feedback(client: OpenAI, feedback: dict):
    """处理 RPA 异常反馈"""
    logger.info("收到 RPA 反馈: %s", feedback.get("feedback_type", "unknown"))

    screenshot = feedback.get("page_screenshot")
    if screenshot:
        logger.info("附带截图: %s（DeepSeek 无法解析，需切换视觉模型）", screenshot)

    # 如果有 HTML 片段，记录长度
    snapshot = feedback.get("page_snapshot")
    if snapshot:
        logger.info("HTML 片段: %d 字符", len(snapshot))

    prompt = build_feedback_prompt(feedback)
    decision = call_decision_api(client, prompt)
    save_instructions(decision)
    print_decision_summary(decision)


def print_status():
    """打印当前系统状态"""
    print()
    resume_data = load_resume_data()
    if resume_data:
        success = sum(1 for r in resume_data.get("resumes", []) if r["status"] == "success")
        print(f"  📄 简历数据: {success} 份已提取")
    else:
        print(f"  📄 简历数据: 无 — 请先运行 read_resume.py")

    form = get_form_structure()
    if form:
        print(f"  🖥 招聘平台: {len(form['fields'])} 个表单字段已就绪")
    else:
        print(f"  🖥 招聘平台: 未找到 ({PLATFORM_HTML.name})")

    print(f"  📋 决策日志: {DECISION_LOG_FILE.stat().st_size if DECISION_LOG_FILE.exists() else 0} 字节")
    print()


def interactive_mode(client: OpenAI):
    """交互监控模式：持续检测 command.txt 和 rpa_feedback.json 的变化"""
    print("""
╔══════════════════════════════════════════════════════╗
║     Agent Commander — 简历 RPA 决策中心              ║
║                                                      ║
║  监控中...                                           ║
║  - 向 command.txt 写入自然语言指令                    ║
║  - 向 rpa_feedback.json 写入 RPA 异常反馈            ║
║  - 输入 'q' 退出 | 's' 查看状态                       ║
║                                                      ║
║  可用场景:                                           ║
║  📋 "筛选匹配Python岗位的候选人"                      ║
║  📝 "把匹配的候选人录入到招聘平台"                     ║
║  🔧 "分析RPA异常并给出修复方案"                       ║
╚══════════════════════════════════════════════════════╝
""")

    print_status()

    while True:
        # 1. 检查人类指令
        command = load_user_command()
        if command:
            process_command(client, command)

        # 2. 检查 RPA 反馈
        feedback = load_rpa_feedback()
        if feedback:
            process_feedback(client, feedback)

        # 3. 用户交互
        try:
            user_input = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n退出。")
            break

        if user_input.lower() in ("q", "quit", "exit"):
            print("退出。")
            break
        elif user_input.lower() == "s":
            print_status()
        elif user_input:
            # 把交互输入也当作指令处理
            process_command(client, user_input)

        time.sleep(0.5)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        logger.error("未设置 DEEPSEEK_API_KEY，请检查 .env 文件")
        sys.exit(1)

    client = OpenAI(api_key=api_key, base_url=BASE_URL)

    # 解析命令行参数
    if len(sys.argv) >= 3 and sys.argv[1] == "-c":
        # 单次指令模式
        command = sys.argv[2]
        process_command(client, command)
    elif len(sys.argv) >= 3 and sys.argv[1] == "-f":
        # 单次反馈模式
        feedback_path = Path(sys.argv[2])
        if not feedback_path.exists():
            logger.error("反馈文件不存在: %s", feedback_path)
            sys.exit(1)
        with open(feedback_path, "r", encoding="utf-8") as f:
            feedback = json.load(f)
        process_feedback(client, feedback)
    elif len(sys.argv) >= 2 and sys.argv[1] == "--form":
        # 调试：打印表单结构
        form = get_form_structure()
        if form:
            print(json.dumps(form, ensure_ascii=False, indent=2))
        else:
            print("表单不可用")
    else:
        # 默认交互模式
        interactive_mode(client)


if __name__ == "__main__":
    main()
