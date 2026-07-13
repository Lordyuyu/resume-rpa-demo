"""生成测试用 PDF 简历（一次性工具）

用 fpdf2 + 微软雅黑字体生成 3 份包含中文内容的 PDF 简历，
供 read_resume.py 读取和 DeepSeek API 提取测试使用。
"""

import os
from pathlib import Path
from fpdf import FPDF

# 输出目录
OUTPUT_DIR = Path(__file__).parent / "原始简历"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# 微软雅黑字体路径（Windows 自带）
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"

# 测试简历数据
RESUMES = [
    {
        "filename": "张三.pdf",
        "name": "张三",
        "phone": "13800138000",
        "email": "zhangsan@example.com",
        "experience": "3 年",
        "education": "本科 · 计算机科学与技术",
        "skills": "Python, Vue, LangChain, Docker, Git",
        "summary": "3 年前端开发经验，熟练使用 Vue 和 React 框架，"
                   "具备 Python 后端开发能力，熟悉 LangChain 和 AI 应用开发。",
    },
    {
        "filename": "李四.pdf",
        "name": "李四",
        "phone": "13912345678",
        "email": "lisi@example.com",
        "experience": "5 年",
        "education": "硕士 · 软件工程",
        "skills": "Java, Spring Boot, MySQL, Redis, Kafka, Microservices",
        "summary": "5 年后端开发经验，精通 Java 和 Spring Boot 微服务架构，"
                   "有大规模分布式系统设计和开发经验。",
    },
    {
        "filename": "王五.pdf",
        "name": "王五",
        "phone": "13798765432",
        "email": "wangwu@example.com",
        "experience": "1 年",
        "education": "本科 · 信息与计算科学",
        "skills": "React, TypeScript, Node.js, Tailwind CSS, Prisma",
        "summary": "1 年全栈开发经验，专注于 React + TypeScript 前端开发，"
                   "同时具备 Node.js 后端开发能力。",
    },
]


def create_resume_pdf(resume: dict, output_path: Path):
    """生成一份中文简历 PDF"""
    pdf = FPDF()
    pdf.add_page()

    # 注册中文字体
    pdf.add_font("YaHei", "", FONT_PATH)
    pdf.set_font("YaHei", size=12)

    # === 标题 ===
    pdf.set_font("YaHei", size=20)
    pdf.cell(0, 15, text="个人简历", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)

    # === 基本信息 ===
    pdf.set_font("YaHei", size=14)
    pdf.cell(0, 10, text="基本信息", new_x="LMARGIN", new_y="NEXT")
    pdf.set_line_width(0.5)
    x, y = pdf.get_x(), pdf.get_y()
    pdf.line(x, y, x + 190, y)
    pdf.ln(4)

    pdf.set_font("YaHei", size=12)
    info_lines = [
        f"姓名：{resume['name']}",
        f"电话：{resume['phone']}",
        f"邮箱：{resume['email']}",
        f"学历：{resume['education']}",
        f"工作年限：{resume['experience']}",
    ]
    for line in info_lines:
        pdf.cell(0, 9, text=line, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(6)

    # === 技能 ===
    pdf.set_font("YaHei", size=14)
    pdf.cell(0, 10, text="专业技能", new_x="LMARGIN", new_y="NEXT")
    pdf.set_line_width(0.5)
    x, y = pdf.get_x(), pdf.get_y()
    pdf.line(x, y, x + 190, y)
    pdf.ln(4)

    pdf.set_font("YaHei", size=12)
    pdf.multi_cell(0, 9, text=f"技能：{resume['skills']}")
    pdf.ln(6)

    # === 个人简介 ===
    pdf.set_font("YaHei", size=14)
    pdf.cell(0, 10, text="个人简介", new_x="LMARGIN", new_y="NEXT")
    pdf.set_line_width(0.5)
    x, y = pdf.get_x(), pdf.get_y()
    pdf.line(x, y, x + 190, y)
    pdf.ln(4)

    pdf.set_font("YaHei", size=12)
    pdf.multi_cell(0, 9, text=resume["summary"])

    # 保存
    pdf.output(str(output_path))
    print(f"  [OK] Generated: {output_path.name}")


def main():
    print(f"Generating test PDF resumes to: {OUTPUT_DIR}\n")

    if not os.path.exists(FONT_PATH):
        print(f"[ERROR] Font not found: {FONT_PATH}")
        print("        Please confirm Microsoft YaHei font exists in Windows")
        return

    for resume in RESUMES:
        output_path = OUTPUT_DIR / resume["filename"]
        create_resume_pdf(resume, output_path)

    print(f"\n[DONE] Generated {len(RESUMES)} test PDF resumes")


if __name__ == "__main__":
    main()
