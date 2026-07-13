"""简历处理 Agent — 读取 PDF 简历，调用 DeepSeek 提取结构化信息

用法:
    python read_resume.py

前置条件:
    - .env 文件中配置 DEEPSEEK_API_KEY
    - 原始简历/ 目录下存在 PDF 文件

输出:
    - resume_data.json（供影刀 RPA 读取）

注意:
    - 本脚本只负责数据提取，不操作文件
    - PDF 重命名和移动由影刀 RPA 完成
"""

import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pdfplumber
from dotenv import load_dotenv
from openai import OpenAI

# 加载 .env 文件（优先级低于已存在的环境变量）
load_dotenv()

# ---------------------------------------------------------------------------
# 配置常量
# ---------------------------------------------------------------------------

INPUT_DIR = Path(__file__).parent / "原始简历"
OUTPUT_JSON = Path(__file__).parent / "resume_data.json"

DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"
DEEPSEEK_MODEL = "deepseek-chat"

MAX_RETRIES = 3
RETRY_BASE_DELAY = 2  # 秒，指数退避基数

SYSTEM_PROMPT = """你是一个简历信息提取助手。请从以下简历文本中提取结构化信息，仅返回 JSON 格式，不要包含任何其他内容。

JSON 格式要求：
{
  "name": "姓名",
  "phone": "电话号码",
  "experience": "工作年限（如：3 年）",
  "skills": ["技能1", "技能2", ...]
}

规则：
- 如果某个字段找不到，填写"未提供"
- skills 必须是数组格式
- 只返回 JSON，不要包含 markdown 代码块标记
- 电话号码只保留数字"""

# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("resume-agent")


# ---------------------------------------------------------------------------
# 1. 扫描 PDF 文件
# ---------------------------------------------------------------------------

def scan_pdf_files(input_dir: Path) -> list[Path]:
    """扫描目录下所有 PDF 文件，按文件名排序"""
    if not input_dir.exists():
        logger.error("输入目录不存在: %s", input_dir)
        sys.exit(1)

    files = sorted(input_dir.glob("*.pdf"))
    logger.info("扫描到 %d 个 PDF 文件: %s", len(files), [f.name for f in files])
    return files


# ---------------------------------------------------------------------------
# 2. 提取 PDF 文本
# ---------------------------------------------------------------------------

def extract_text_from_pdf(pdf_path: Path) -> str:
    """用 pdfplumber 逐页提取 PDF 文本，合并返回"""
    logger.info("提取文本: %s", pdf_path.name)
    try:
        with pdfplumber.open(str(pdf_path)) as pdf:
            parts = []
            for i, page in enumerate(pdf.pages, 1):
                text = page.extract_text()
                if text:
                    parts.append(text)
                else:
                    logger.debug("第 %d 页无文本", i)
            full_text = "\n".join(parts)
            logger.info("提取到 %d 个字符", len(full_text))
            return full_text
    except Exception as e:
        logger.error("PDF 解析失败: %s - %s", pdf_path.name, e)
        raise


# ---------------------------------------------------------------------------
# 3. 调用 DeepSeek API
# ---------------------------------------------------------------------------

def call_deepseek_api(client: OpenAI, resume_text: str) -> dict:
    """调用 DeepSeek API，强制 JSON 输出，返回解析后的 dict"""
    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": resume_text},
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
        max_tokens=2048,
    )

    content = response.choices[0].message.content
    if content is None:
        raise ValueError("API 返回空内容")

    # 尝试直接解析 JSON
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # 回退：剥离可能的 markdown 代码块
        content = content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1]
            if content.endswith("```"):
                content = content[:-3]
            content = content.strip()
            # 去掉可能的 "json" 语言标记
            if content.startswith("json\n"):
                content = content[5:]
        return json.loads(content)


# ---------------------------------------------------------------------------
# 4. 带重试的提取
# ---------------------------------------------------------------------------

# 可重试的错误类型
RETRYABLE_ERRORS = (
    Exception,  # 基类兜底 — 对 DeepSeek 的 OpenAI SDK 可能映射到不同异常
)


def _is_retryable(error: Exception) -> bool:
    """判断错误是否应该重试"""
    # openai.RateLimitError / openai.APITimeoutError 等继承自 openai.APIStatusError
    # 使用类名检测更稳健，避免导入内部类
    name = type(error).__name__
    retryable = {"RateLimitError", "APITimeoutError", "InternalServerError",
                  "APIConnectionError", "ServiceUnavailableError"}
    if name in retryable:
        return True
    # 也匹配 HTTP 429 / 5xx
    msg = str(error).lower()
    if any(k in msg for k in ["429", "500", "502", "503", "504", "rate limit", "timeout"]):
        return True
    return False


def extract_resume_with_retry(client: OpenAI, pdf_path: Path) -> dict:
    """提取文本 + 调用 API，支持指数退避重试"""
    # 文本提取只做一次（PDF 不会变）
    resume_text = extract_text_from_pdf(pdf_path)

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            data = call_deepseek_api(client, resume_text)
            logger.info("API 调用成功 (第 %d 次)", attempt)
            return {
                "status": "success",
                "extraction_attempts": attempt,
                "data": data,
            }
        except Exception as e:
            if not _is_retryable(e):
                logger.error("不可重试的错误: %s", e)
                raise
            if attempt == MAX_RETRIES:
                logger.error("重试 %d 次后仍然失败: %s", MAX_RETRIES, e)
                return {
                    "status": "error",
                    "error_message": str(e),
                    "extraction_attempts": attempt,
                    "data": None,
                }
            delay = RETRY_BASE_DELAY ** attempt
            logger.warning("API 调用失败 (第 %d 次): %s — %d 秒后重试", attempt, e, delay)
            time.sleep(delay)

    # 不应到达这里
    return {"status": "error", "error_message": "未知错误", "extraction_attempts": MAX_RETRIES, "data": None}


# ---------------------------------------------------------------------------
# 5. 汇总输出
# ---------------------------------------------------------------------------

def aggregate_results(results: list[dict]) -> dict:
    """汇总所有简历的提取结果"""
    success = [r for r in results if r["status"] == "success"]
    failed = [r for r in results if r["status"] == "error"]

    return {
        "extraction_date": datetime.now(timezone.utc).isoformat(),
        "total_resumes": len(results),
        "success_count": len(success),
        "failure_count": len(failed),
        "resumes": results,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main():
    logger.info("===== 简历处理 Agent 启动 =====")

    # 0. 检查 API Key
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        logger.error("未设置 DEEPSEEK_API_KEY")
        logger.error("请在 .env 文件中配置: DEEPSEEK_API_KEY=你的Key")
        sys.exit(1)

    # 1. 初始化客户端
    client = OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)

    # 2. 扫描 PDF
    pdf_files = scan_pdf_files(INPUT_DIR)
    if not pdf_files:
        logger.warning("没有找到 PDF 文件，退出")
        sys.exit(0)

    # 3. 逐个处理
    results = []
    for pdf_path in pdf_files:
        logger.info("--- 处理: %s ---", pdf_path.name)
        try:
            result = extract_resume_with_retry(client, pdf_path)
        except Exception as e:
            logger.error("致命错误，停止处理: %s", e)
            result = {
                "source_file": pdf_path.name,
                "status": "error",
                "error_message": str(e),
                "extraction_attempts": 0,
                "data": None,
            }

        result["source_file"] = pdf_path.name
        results.append(result)

    # 4. 汇总与输出
    summary = aggregate_results(results)

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # 5. 打印摘要
    logger.info("===== 处理完成 =====")
    logger.info("总数: %d | 成功: %d | 失败: %d",
                summary["total_resumes"],
                summary["success_count"],
                summary["failure_count"])
    logger.info("结果已写入: %s", OUTPUT_JSON)

    # 打印每条记录
    for r in results:
        if r["status"] == "success":
            d = r["data"]
            logger.info("  [OK] %s -> 姓名:%s 电话:%s 经验:%s 技能:%s",
                        r["source_file"], d.get("name"), d.get("phone"),
                        d.get("experience"), d.get("skills"))
        else:
            logger.info("  [FAIL] %s -> %s", r["source_file"], r.get("error_message"))

    sys.exit(0 if summary["failure_count"] == 0 else 1)


if __name__ == "__main__":
    main()
